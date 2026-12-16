"""git по HTTPS: git http-backend за проверкой учётной записи, события и сборка после push."""

from __future__ import annotations

import asyncio
import os
import tempfile
from typing import Any

from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response, StreamingResponse

PRE_RECEIVE = """#!/bin/sh
# cadv: защита основной ветки (включается в настройках проекта)
[ -z "$CADV_PROTECT" ] && exit 0
while read old new ref; do
  if [ "$ref" = "refs/heads/$CADV_PROTECT" ]; then
    echo "cadv: ветка $CADV_PROTECT защищена. Отправьте изменения в свою ветку и создайте запрос на слияние."
    exit 1
  fi
done
exit 0
"""


def install_hooks(repo_path) -> None:
    hook = repo_path / "hooks" / "pre-receive"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text(PRE_RECEIVE)
    hook.chmod(0o755)


def _unauthorized() -> Response:
    return PlainTextResponse("Нужен вход: логин и пароль (или токен cadv)\n", 401,
                             headers={"WWW-Authenticate": 'Basic realm="cadv"'})


async def handle(request: Request, ctx: Any) -> Response:
    """ctx — сервер (app.Server): db, repos, auth, after_push."""
    from . import auth

    slug = request.path_params["slug"].lower()
    rest = request.path_params.get("rest", "")
    project = ctx.db.one("SELECT * FROM projects WHERE slug=?", slug)
    header = request.headers.get("authorization", "")
    user = None
    if header.lower().startswith("basic "):
        user = auth.basic_user(ctx.db, header)
    elif header.lower().startswith("bearer "):
        user = auth.user_by_token(ctx.db, header.split(" ", 1)[1])
    if not user:
        return _unauthorized()
    if not project:
        return PlainTextResponse(f"Нет проекта {slug}\n", 404)
    service = request.query_params.get("service") or rest.rsplit("/", 1)[-1]
    write = service == "git-receive-pack"
    role = auth.project_role(ctx.db, user, project)
    if not auth.can(role, "write" if write else "read"):
        return PlainTextResponse("Нет прав на этот проект\n", 403)
    repo_path = ctx.repo_path(slug)
    if not repo_path.exists():
        return PlainTextResponse("Хранилище проекта не найдено\n", 404)

    before = ctx.repo(slug).refs(["refs/heads", "refs/tags"]) if write and rest.endswith("git-receive-pack") else None
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "GIT_PROJECT_ROOT": str(ctx.repos_dir),
        "GIT_HTTP_EXPORT_ALL": "1",
        "PATH_INFO": f"/{slug}.git/{rest}",
        "REQUEST_METHOD": request.method,
        "QUERY_STRING": request.url.query,
        "CONTENT_TYPE": request.headers.get("content-type", ""),
        "REMOTE_USER": user["login"],
        "REMOTE_ADDR": request.client.host if request.client else "",
        "GIT_COMMITTER_NAME": user["name"],
        "GIT_COMMITTER_EMAIL": user["email"] or f"{user['login']}@cadv",
        "HOME": str(ctx.data),
    }
    if request.headers.get("content-encoding"):
        env["HTTP_CONTENT_ENCODING"] = request.headers["content-encoding"]
    if request.headers.get("git-protocol"):
        env["GIT_PROTOCOL"] = request.headers["git-protocol"]
    if project["protect_main"] and role != "admin":
        env["CADV_PROTECT"] = ctx.repo(slug).default_branch()

    # Тело запроса читаем целиком до запуска ответа: StreamingResponse слушает разрыв связи через receive()
    # и перехватывал бы куски большого push (pack обрывался, «early EOF»). Большое тело уходит во временный файл.
    spool = tempfile.SpooledTemporaryFile(max_size=8 << 20)
    async for chunk in request.stream():
        spool.write(chunk)
    spool.seek(0)
    env["CONTENT_LENGTH"] = str(spool.seek(0, 2))
    spool.seek(0)

    proc = await asyncio.create_subprocess_exec(
        "git", "http-backend", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=None, env=env)

    async def feed():
        try:
            while True:
                chunk = spool.read(1 << 16)
                if not chunk:
                    break
                proc.stdin.write(chunk)
                await proc.stdin.drain()
        finally:
            spool.close()
            try:
                proc.stdin.close()
            except Exception:  # noqa: BLE001
                pass

    feeder = asyncio.create_task(feed())
    # заголовки CGI
    head = b""
    while b"\r\n\r\n" not in head and b"\n\n" not in head:
        chunk = await proc.stdout.read(4096)
        if not chunk:
            break
        head += chunk
    sep = b"\r\n\r\n" if b"\r\n\r\n" in head else b"\n\n"
    raw_headers, _, first = head.partition(sep)
    status = 200
    headers: dict[str, str] = {}
    for line in raw_headers.decode("latin-1").splitlines():
        k, _, v = line.partition(":")
        if k.lower() == "status":
            status = int(v.strip().split()[0])
        elif k:
            headers[k.strip()] = v.strip()

    async def body():
        try:
            if first:
                yield first
            while True:
                chunk = await proc.stdout.read(65536)
                if not chunk:
                    break
                yield chunk
            await feeder
            await proc.wait()
        finally:
            if before is not None:
                try:
                    after = ctx.repo(slug).refs(["refs/heads", "refs/tags"])
                    if after != before:
                        await asyncio.get_running_loop().run_in_executor(
                            None, ctx.after_push, project, user, before, after)
                except Exception as e:  # noqa: BLE001
                    print("cadv: после push:", e, flush=True)

    media = headers.pop("Content-Type", None)
    return StreamingResponse(body(), status_code=status, headers=headers, media_type=media)

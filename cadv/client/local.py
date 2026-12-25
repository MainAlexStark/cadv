"""Программа на компьютере: локальный сайт http://127.0.0.1:7357 для работы с проектами.

Ветки, история, сохранение версий, синхронизация с сервером компании и открытие
любой версии в CAD — через тот же интерфейс, что и сайт компании.
"""

from __future__ import annotations

import asyncio
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .. import __version__, cadapps
from ..models import affected, compare, discover
from ..vcs import Conflict, Repo, VcsError
from .config import Config, ServerError, cache_dir, call, export_dir, normalize_server, project_id, slug_from_remote

WEB = Path(__file__).resolve().parent.parent / "web"
PORT = 7357
WORK = "WORK"


class ApiError(Exception):
    def __init__(self, msg: str, status: int = 400, **extra):
        super().__init__(msg)
        self.status = status
        self.extra = extra


class Local:
    def __init__(self, cfg: Config | None = None):
        self.cfg = cfg or Config()
        self.builds: dict[tuple[str, str], str] = {}  # (pid, ref) → queued|building|done|failed
        self.build_errors: dict[tuple[str, str], str] = {}
        self.progress: dict[tuple[str, str], dict[str, Any]] = {}  # ход сборки: что строится, сколько готово
        self.procs: dict[tuple[str, str], subprocess.Popen] = {}
        self.retrying: dict[tuple[str, str], bool] = {}
        self.rerun: set[tuple[str, str]] = set()
        self.work_stamps: dict[str, tuple] = {}  # отпечаток рабочей папки при последней сборке
        self.lock = threading.Lock()
        self.repo_locks: dict[str, threading.Lock] = {}

    # ------------------------------------------------------------ basics ----
    def repo(self, pid: str) -> Repo:
        path = self.cfg.find(pid)
        if not path:
            raise ApiError("Проект не найден на этом компьютере", 404)
        return Repo(path, auth=self.cfg.auth_header())

    def slug(self, repo: Repo) -> str | None:
        return slug_from_remote(repo.remote_url(), self.cfg.server)

    def author(self) -> tuple[str, str] | None:
        u = self.cfg.user
        if not u:
            return None
        return u["name"], u.get("email") or f"{u['login']}@cadv"

    def project_info(self, path: Path, quick: bool = False) -> dict[str, Any]:
        repo = Repo(path)
        info: dict[str, Any] = {"id": project_id(path), "path": str(path), "name": path.name}
        try:
            proj = _yaml(path / "project.yaml")
            readme = path / "README.md"
            if proj.get("name"):
                info["name"] = proj["name"]
            elif readme.exists():
                first = readme.read_text("utf-8", "replace").splitlines()[:1]
                if first and first[0].startswith("# "):
                    info["name"] = first[0][2:].strip()
            st = repo.status()
            info.update({"branch": st["branch"], "dirty": len(st["files"]), "ahead": st["ahead"],
                         "behind": st["behind"], "upstream": st["upstream"], "merging": st["merging"]})
            remote = repo.remote_url()
            info["remote"] = remote
            info["slug"] = slug_from_remote(remote, self.cfg.server)
            last = repo.log("HEAD", limit=1) if st["oid"] else []
            info["last"] = last[0] if last else None
        except VcsError as e:
            info["error"] = str(e)
        return info

    def server_call(self, path: str, method: str = "GET", data: Any = None, timeout: float = 20) -> Any:
        if not self.cfg.server or not self.cfg.token:
            raise ApiError("Войдите на сервер компании", 401)
        try:
            return call(self.cfg.server, path, method, data, self.cfg.token, timeout=timeout)
        except ServerError as e:
            raise ApiError(str(e), e.status if e.status in (401, 403, 404, 409) else 502) from None

    # ------------------------------------------------------------ models ----
    def store(self, pid: str) -> Path:
        return cache_dir() / pid / "store"

    def index_path(self, pid: str, ref: str) -> Path:
        return cache_dir() / pid / ("work.json" if ref == WORK else f"commits/{ref}.json")

    def index(self, pid: str, ref: str) -> dict[str, Any] | None:
        p = self.index_path(pid, ref)
        if p.exists():
            try:
                return json.loads(p.read_text("utf-8"))
            except Exception:  # noqa: BLE001
                return None
        return None

    def export(self, pid: str, ref: str, only: list[str] | None = None, formats: str | None = None,
               retry: bool = False, track: bool = False) -> None:
        """Выгрузить модели версии ref (WORK — рабочая папка) в отдельном процессе.
        track — показывать ход сборки (self.progress) и дать её остановить (cancel)."""
        repo = self.repo(pid)
        key = (pid, ref)
        lock = self.repo_locks.setdefault(pid, threading.Lock())
        if track:
            self.progress[key] = {"phase": "waiting", "started": time.time(), "total": None, "done": 0,
                                  "current": None, "failed": [], "log": []}
        with lock:
            tmp = None
            prog = self.progress.get(key) if track else None
            try:
                if prog is not None:
                    if prog.get("cancel"):
                        raise RuntimeError("Сборка остановлена")
                    prog.update(phase="preparing", started=time.time())
                if ref == WORK:
                    src = repo.path
                else:
                    tmp = tempfile.mkdtemp(prefix="cadv-")
                    src = Path(tmp) / "src"
                    repo.extract(ref, src)
                cmd = [sys.executable, "-m", "cadv.models", "export", str(src), str(self.store(pid)),
                       "--index", str(self.index_path(pid, ref)), "--progress"]
                for o in only or []:
                    cmd += ["--only", o]
                if formats:
                    cmd += ["--formats", formats]
                if retry:
                    cmd.append("--retry")
                env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "MPLBACKEND": "Agg", "PYTHONUNBUFFERED": "1"}
                if tmp:
                    env["GIT_CEILING_DIRECTORIES"] = tmp
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
                if track:
                    self.procs[key] = proc
                killer = threading.Timer(2 * 3600, proc.kill)  # зависший скрипт не держит программу вечно
                killer.daemon = True
                killer.start()
                tail: list[str] = []
                try:
                    assert proc.stdout is not None
                    for raw in proc.stdout:
                        line = raw.decode("utf-8", "replace").rstrip()
                        if line.startswith("@cadv "):
                            if prog is not None:
                                _apply_progress(prog, line[6:])
                            continue
                        if line.strip():
                            tail = (tail + [line])[-60:]
                            if prog is not None:
                                prog["log"] = tail[-12:]
                    rc = proc.wait()
                finally:
                    killer.cancel()
                    self.procs.pop(key, None)
                if prog is not None and prog.get("cancel"):
                    raise RuntimeError("Сборка остановлена")
                if rc != 0 and not only:
                    raise RuntimeError("\n".join(tail)[-1500:] or f"код выхода {rc}")
            finally:
                if prog is not None:
                    prog.update(phase="finished", current=None, seconds=round(time.time() - prog["started"], 1))
                if tmp:
                    shutil.rmtree(tmp, ignore_errors=True)

    def build_async(self, pid: str, ref: str, retry: bool = False) -> str:
        key = (pid, ref)
        with self.lock:
            if self.builds.get(key) in ("queued", "building"):
                if retry and not self.retrying.get(key):
                    self.rerun.add(key)  # идёт обычная сборка — после неё собрать ещё раз, с упавшими
                return self.builds[key]
            self.builds[key] = "building"
            self.build_errors.pop(key, None)
            self.retrying[key] = retry

        def run():
            again = retry
            while True:
                try:
                    self.export(pid, ref, retry=again, track=True)
                    self.builds[key] = "done"
                    self.build_errors.pop(key, None)
                except Exception as e:  # noqa: BLE001
                    self.builds[key] = "failed"
                    self.build_errors[key] = str(e)
                with self.lock:
                    cancelled = (self.progress.get(key) or {}).get("cancel")
                    if key in self.rerun and not cancelled:
                        self.rerun.discard(key)
                        self.builds[key] = "building"
                        self.retrying[key] = again = True
                        continue
                    self.rerun.discard(key)
                    return
        threading.Thread(target=run, daemon=True).start()
        return "building"

    def cancel(self, pid: str, ref: str) -> bool:
        prog = self.progress.get((pid, ref))
        if not prog or prog.get("phase") == "finished":
            return False
        prog["cancel"] = True
        proc = self.procs.get((pid, ref))
        if proc and proc.poll() is None:
            proc.kill()
        return True

    def error_details(self, pid: str, models: list[dict[str, Any]]) -> None:
        """Подробности ошибок сборки (traceback) — из meta.json рядом с выгрузкой."""
        for m in models:
            if m.get("error") and m.get("dir") and "trace" not in m:
                meta = self.store(pid) / m["dir"] / "meta.json"
                try:
                    m["trace"] = json.loads(meta.read_text("utf-8")).get("trace")
                except Exception:  # noqa: BLE001
                    pass

    def zip_models(self, pid: str, ref: str, fmt: str) -> Path:
        """Все готовые модели версии одним архивом (имена — обозначение и наименование)."""
        import zipfile
        idx = self.index(pid, ref)
        if not idx:
            raise ApiError("Модели ещё не собраны", 404)
        out = cache_dir() / pid / "zips" / f"{'work' if ref == WORK else ref[:12]}-{fmt}.zip"
        out.parent.mkdir(parents=True, exist_ok=True)
        used: set[str] = set()
        n = 0
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for m in idx.get("models", []):
                f = (m.get("files") or {}).get(fmt)
                p = self.store(pid) / m.get("dir", "") / f if f else None
                if not p or not p.exists():
                    continue
                base = _safe_name(f"{m.get('number') or ''} {m.get('name') or m['id']}".strip())
                name, k = base, 2
                while name.lower() in used:
                    name, k = f"{base} ({k})", k + 1
                used.add(name.lower())
                z.write(p, f"{name}{p.suffix}")
                n += 1
        if not n:
            raise ApiError(f"Нет готовых файлов {fmt.upper()}", 404)
        return out

    def model_file(self, pid: str, ref: str, model_id: str, fmt: str) -> tuple[Path, dict[str, Any]]:
        """Файл модели версии: готовый с сервера компании, иначе выгрузка на этом компьютере."""
        repo = self.repo(pid)
        if ref == WORK:
            m = next((x for x in discover(repo.path) if x["id"] == model_id), None)
            if m and m["kind"] == "file":
                p = repo.path / m["source"]
                ext = p.suffix.lower()[1:]
                if fmt in ("original", ext) or m.get("native") or (fmt == "step" and ext == "stp"):
                    return p, m  # файл в рабочей папке: открываем его самого — правки сохранятся в проект
        idx = self.index(pid, ref)
        m = next((x for x in (idx or {}).get("models", []) if x["id"] == model_id), None)
        if m and fmt in m.get("files", {}):
            p = self.store(pid) / m["dir"] / m["files"][fmt]
            if p.exists():
                return p, m
        # с сервера: версия уже там выгружена
        slug = self.slug(repo)
        if ref != WORK and slug and self.cfg.token:
            try:
                from urllib.parse import quote
                data = call(self.cfg.server, f"/api/projects/{slug}/models/{ref}/file?model={quote(model_id)}&fmt={fmt}",
                            token=self.cfg.token, raw=True, timeout=300)
                out = cache_dir() / pid / "server" / ref[:12]
                out.mkdir(parents=True, exist_ok=True)
                p = out / f"{re.sub(r'[^A-Za-z0-9._-]+', '_', model_id)}.{fmt}"
                p.write_bytes(data)
                srv_idx = call(self.cfg.server, f"/api/projects/{slug}/models?ref={ref}", token=self.cfg.token)
                sm = next((x for x in srv_idx.get("models") or [] if x["id"] == model_id), {"id": model_id,
                                                                                         "name": model_id})
                return p, sm
            except (ServerError, OSError):
                pass
        self.export(pid, ref, only=[model_id], formats=f"step,{fmt}" if fmt != "step" else "step")
        idx = self.index(pid, ref)
        m = next((x for x in (idx or {}).get("models", []) if x["id"] == model_id), None)
        if not m:
            raise ApiError("Нет такой модели", 404)
        if m.get("error"):
            raise ApiError(f"Модель не строится: {m['error']}")
        if fmt not in m.get("files", {}):
            raise ApiError(f"Формат {fmt} для этой модели недоступен")
        return self.store(pid) / m["dir"] / m["files"][fmt], m


def _work_stamp(root: Path) -> tuple:
    """Дешёвый отпечаток рабочей папки (файлы, размеры, время правки): изменилось ли что-то со сборки."""
    from ..models import SKIP_DIRS
    items = []
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for f in files:
            try:
                st = os.stat(os.path.join(dirpath, f))
            except OSError:
                continue
            items.append((os.path.relpath(os.path.join(dirpath, f), root), st.st_size, st.st_mtime_ns))
    items.sort()
    return (len(items), hash(tuple(items)))


def _apply_progress(prog: dict[str, Any], raw: str) -> None:
    try:
        ev = json.loads(raw)
    except ValueError:
        return
    kind = ev.get("event")
    if kind == "plan":
        prog.update(phase="building", total=ev.get("total", 0), done=0)
    elif kind == "start":
        prog["current"] = {"id": ev.get("id"), "name": ev.get("name"), "kind": ev.get("kind"), "since": time.time()}
    elif kind == "done":
        prog["done"] = ev.get("i", 0) + 1
        prog["current"] = None
        if ev.get("error"):
            prog["failed"].append({"id": ev.get("id"), "error": ev.get("error")})


def _yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    import yaml
    try:
        return yaml.safe_load(path.read_text("utf-8")) or {}
    except Exception:  # noqa: BLE001
        return {}


def _handedit(cmd: str, root: Path, *args: str) -> dict[str, Any]:
    """Геометрия — в отдельном процессе (cadv.handedit): зависший или упавший скрипт не уронит программу."""
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "MPLBACKEND": "Agg", "PYTHONIOENCODING": "utf-8"}
    try:
        r = subprocess.run([sys.executable, "-m", "cadv.handedit", cmd, str(root), *args],
                           capture_output=True, env=env, timeout=600)
    except subprocess.TimeoutExpired:
        raise ApiError("Деталь строится дольше 10 минут, остановлено") from None
    lines = r.stdout.decode("utf-8", "replace").strip().splitlines()
    try:
        res = json.loads(lines[-1])
    except (IndexError, ValueError):
        raise ApiError(r.stderr.decode("utf-8", "replace").strip()[-600:] or "Деталь не строится") from None
    if res.get("error"):
        raise ApiError(res["error"])
    return res


def _safe_name(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", s).strip() or "model"


def create_app(cfg: Config | None = None) -> Starlette:
    L = Local(cfg)
    cfg = L.cfg

    def j(data: Any, status: int = 200) -> JSONResponse:
        return JSONResponse(data, status_code=status)

    async def body(request: Request) -> dict[str, Any]:
        try:
            d = await request.json()
            return d if isinstance(d, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    def guard(request: Request) -> None:
        # локальный сайт: только с этого компьютера и только со своей страницы (защита от чужих сайтов)
        host = request.headers.get("host", "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            raise ApiError("Только с этого компьютера", 403)
        if request.method != "GET" and request.headers.get("x-cadv") != "1":
            raise ApiError("Запрос без заголовка X-Cadv", 403)

    def api(fn):
        async def wrapper(request: Request):
            try:
                guard(request)
                res = await fn(request)
                return res if isinstance(res, Response) else j(res)
            except ApiError as e:
                return j({"error": str(e), **e.extra}, e.status)
            except Conflict as e:
                return j({"error": str(e), "conflicts": e.files}, 409)
            except VcsError as e:
                return j({"error": str(e)}, 400)
            except ServerError as e:
                return j({"error": str(e)}, 502)
        wrapper.__name__ = fn.__name__
        return wrapper

    def bg(fn, *a, **k):
        return asyncio.get_running_loop().run_in_executor(None, lambda: fn(*a, **k))

    # -------------------------------------------------------------- meta ----
    @api
    async def meta(request: Request):
        return {"mode": "local", "version": __version__, "server": cfg.server, "user": cfg.user,
                "company": cfg.data.get("company") or {"name": "cadv", "accent": "#2f5fd0"},
                "workspace": str(cfg.workspace), "apps": cadapps.detect(), "os": platform.system(),
                "default_app": cfg.data.get("default_app")}

    @api
    async def login(request: Request):
        b = await body(request)
        server = normalize_server(b.get("server") or cfg.server or "")
        if not server or server == "https://":
            raise ApiError("Укажите адрес сайта компании")
        try:
            res = await bg(call, server, "/api/token", "POST",
                           {"login": b.get("login", ""), "password": b.get("password", ""),
                            "device": f"{platform.node()} ({platform.system()})"})
        except ServerError as e:
            raise ApiError(str(e), 401 if e.status == 401 else 502) from None
        cfg.data.update({"server": server, "token": res["token"], "user": res["user"], "company": res["company"]})
        cfg.save()
        return {"ok": True, "user": res["user"]}

    @api
    async def logout(request: Request):
        for k in ("token", "user"):
            cfg.data.pop(k, None)
        cfg.save()
        return {"ok": True}

    @api
    async def prefs(request: Request):
        b = await body(request)
        if "default_app" in b:
            cfg.data["default_app"] = b["default_app"]
        if b.get("workspace"):
            cfg.data["workspace"] = str(Path(b["workspace"]).expanduser())
        cfg.save()
        return {"ok": True}

    # ---------------------------------------------------------- projects ----
    @api
    async def projects(request: Request):
        res = await bg(lambda: [L.project_info(p) for p in cfg.projects()])
        return {"projects": res}

    @api
    async def remote_projects(request: Request):
        data = await bg(L.server_call, "/api/projects")
        local = {}
        for p in cfg.projects():
            s = slug_from_remote(Repo(p).remote_url(), cfg.server)
            if s:
                local[s] = project_id(p)
        for p in data["projects"]:
            p["local_id"] = local.get(p["slug"])
        return data

    @api
    async def server_proxy(request: Request):
        """Чтение с сервера компании (активность, люди) — для экранов программы."""
        path = request.path_params["path"]
        if not re.fullmatch(r"(activity|users|projects/[a-z0-9-]+(/(presence|merges|branches))?)", path):
            raise ApiError("Нельзя", 403)
        q = ("?" + request.url.query) if request.url.query else ""
        return await bg(L.server_call, f"/api/{path}{q}")

    def _clone(slug: str, folder: str | None) -> str:
        dest = Path(folder).expanduser() if folder else cfg.workspace / slug
        if dest.exists() and any(dest.iterdir()):
            if (dest / ".git").exists() and slug_from_remote(Repo(dest).remote_url(), cfg.server) == slug:
                return cfg.add_project(dest)
            raise ApiError(f"Папка {dest} уже занята")
        repo = Repo.clone(f"{cfg.server}/git/{slug}.git", dest, auth=cfg.auth_header())
        a = L.author()
        if a:
            repo.git("config", "user.name", a[0])
            repo.git("config", "user.email", a[1])
        _set_credential_helper(repo)
        return cfg.add_project(dest)

    @api
    async def clone(request: Request):
        b = await body(request)
        if not cfg.token:
            raise ApiError("Войдите на сервер компании", 401)
        pid = await bg(_clone, b.get("slug", ""), b.get("folder"))
        return {"id": pid}

    @api
    async def create(request: Request):
        b = await body(request)
        name = (b.get("name") or "").strip()
        slug = (b.get("slug") or "").strip().lower()
        if b.get("server", True) and cfg.token:
            await bg(L.server_call, "/api/projects", "POST", {"name": name, "slug": slug, "template": b.get("template"),
                                                              "description": b.get("description", "")})
            pid = await bg(_clone, slug, b.get("folder"))
            return {"id": pid}
        dest = Path(b.get("folder") or cfg.workspace / (slug or name)).expanduser()
        if dest.exists() and any(dest.iterdir()):
            raise ApiError(f"Папка {dest} уже занята")
        from ..server.templates import seed_files
        repo = Repo.init(dest)
        for rel, content in seed_files(b.get("template") or "empty", name, b.get("description", ""), slug).items():
            p = dest / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, "utf-8")
        repo.save(f"Проект «{name}» создан", author=L.author())
        return {"id": cfg.add_project(dest)}

    @api
    async def add_folder(request: Request):
        b = await body(request)
        path = Path(b.get("path", "")).expanduser().resolve()
        if not path.is_dir():
            raise ApiError("Нет такой папки")
        if not (path / ".git").exists():
            repo = Repo.init(path)
            gi = path / ".gitignore"
            if not gi.exists():
                from ..server.templates import GITIGNORE
                gi.write_text(GITIGNORE, "utf-8")
            if any(p for p in path.iterdir() if p.name != ".git"):
                repo.save("Первая версия", author=L.author())
        return {"id": cfg.add_project(path)}

    @api
    async def forget(request: Request):
        b = await body(request)
        p = cfg.find(b.get("id", ""))
        if p:
            cfg.remove_project(p)
        return {"ok": True}

    @api
    async def publish(request: Request):
        """Проект с этого компьютера — на сервер компании со всей историей."""
        pid = request.path_params["pid"]
        repo = L.repo(pid)
        b = await body(request)
        slug = (b.get("slug") or "").strip().lower()
        info = L.project_info(repo.path)
        await bg(L.server_call, "/api/projects", "POST", {"slug": slug, "name": b.get("name") or info["name"],
                                                          "template": "none", "description": b.get("description", "")})
        url = f"{cfg.server}/git/{slug}.git"
        if repo.remote_url():
            repo.git("remote", "set-url", "origin", url)
        else:
            repo.git("remote", "add", "origin", url)
        _set_credential_helper(repo)
        await bg(repo.net, "push", "-q", "-u", "origin", "--all")
        await bg(repo.net, "push", "-q", "origin", "--tags")
        return {"ok": True, "slug": slug}

    # ------------------------------------------------------- project: read ----
    @api
    async def status(request: Request):
        pid = request.path_params["pid"]
        repo = L.repo(pid)
        st = await bg(repo.status)
        info = await bg(L.project_info, repo.path)
        st.update({"id": pid, "name": info["name"], "path": str(repo.path), "slug": info.get("slug"),
                   "remote": info.get("remote"), "default_branch": repo.default_branch() if st["oid"] else
                   (st["branch"] or "main")})
        if info.get("slug") and cfg.server:
            st["web_url"] = f"{cfg.server}/p/{info['slug']}"
        return st

    @api
    async def graph(request: Request):
        repo = L.repo(request.path_params["pid"])
        q = request.query_params
        if not repo.resolve("HEAD") and not repo.refs():
            return {"commits": [], "has_more": False, "head": repo.head_branch()}
        refs = [b for b in q.getlist("branch")] or None
        g = await bg(repo.graph, min(int(q.get("limit", 300)), 2000), int(q.get("skip", 0)), refs)
        g["default_branch"] = repo.default_branch()
        return g

    @api
    async def branches(request: Request):
        repo = L.repo(request.path_params["pid"])
        if not repo.resolve("HEAD"):
            return {"branches": [], "default_branch": repo.head_branch() or "main"}
        res = await bg(repo.branches)
        saves = repo.autosaves()
        for r in res:
            r["autosaved"] = saves.get(r["name"], 0)
        return {"branches": res, "default_branch": repo.default_branch()}

    @api
    async def commit(request: Request):
        pid = request.path_params["pid"]
        repo = L.repo(pid)
        sha = repo.resolve(request.path_params["sha"])
        if not sha:
            raise ApiError("Нет такой версии", 404)
        c = await bg(repo.commit, sha)
        idx = L.index(pid, sha) or L.index(pid, WORK)
        models = (idx or {}).get("models") or await bg(discover, repo.path)
        c["affected"] = affected(models, [f["path"] for f in c["files"]])
        c["models"] = {"state": "done" if L.index(pid, sha) else "none"}
        parent = c["parents"][0] if c["parents"] else None
        if parent and L.index(pid, parent) and L.index(pid, sha):
            c["models"]["geometry"] = compare(L.index(pid, parent), L.index(pid, sha))
        c["pushed"] = bool(repo.git("branch", "-r", "--contains", sha, check=False).strip())
        return {"commit": c}

    @api
    async def diff(request: Request):
        repo = L.repo(request.path_params["pid"])
        q = request.query_params
        path = q["path"]
        if q.get("b", WORK) == WORK:
            if repo.resolve("HEAD"):
                d = repo.git("diff", "-U4", "HEAD", "--", path, check=False)
            else:
                d = ""
            if not d and (repo.path / path).exists():
                d = repo.git("diff", "-U4", "--no-index", "/dev/null", path, check=False)
            return {"diff": d}
        b_ = repo.resolve(q["b"])
        a_ = repo.resolve(q["a"]) if q.get("a") else ((repo.commit(b_)["parents"] or [None])[0])
        return {"diff": repo.file_diff(a_, b_, path)}

    @api
    async def tree(request: Request):
        repo = L.repo(request.path_params["pid"])
        q = request.query_params
        path = q.get("path", "").strip("/")
        ref = q.get("ref") or WORK
        if ref == WORK:
            base = repo.path / path
            entries = []
            for e in sorted(base.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower())):
                if e.name == ".git":
                    continue
                entries.append({"name": e.name, "path": f"{path}/{e.name}" if path else e.name,
                                "type": "tree" if e.is_dir() else "blob",
                                "size": e.stat().st_size if e.is_file() else None})
            readme = next((base / n for n in ("README.md", "readme.md") if (base / n).exists()), None)
            return {"entries": entries, "path": path, "readme": readme.read_text("utf-8", "replace") if readme else None}
        sha = repo.resolve(ref)
        entries = repo.tree(sha, path)
        return {"entries": entries, "path": path, "sha": sha}

    async def raw(request: Request):
        try:
            guard(request)
            repo = L.repo(request.path_params["pid"])
        except ApiError as e:
            return j({"error": str(e)}, e.status)
        q = request.query_params
        ref, path = q.get("ref") or WORK, q.get("path", "")
        if ref == WORK:
            p = (repo.path / path).resolve()
            if repo.path.resolve() not in p.parents or not p.is_file():
                return j({"error": "Нет файла"}, 404)
            data = p.read_bytes()
        else:
            data = repo.blob(repo.resolve(ref) or ref, path)
            if data is None:
                return j({"error": "Нет файла"}, 404)
        text = b"\0" not in data[:8000]
        return Response(data, media_type="text/plain; charset=utf-8" if text else "application/octet-stream")

    # ----------------------------------------------------- project: write ----
    def after_change(pid: str) -> None:
        L.builds.pop((pid, WORK), None)

    @api
    async def save(request: Request):
        pid = request.path_params["pid"]
        repo = L.repo(pid)
        b = await body(request)
        sha = await bg(repo.save, b.get("message", ""), b.get("paths") or None, L.author())
        res: dict[str, Any] = {"sha": sha}
        if b.get("push") and repo.remote_url():
            try:
                await bg(repo.sync)
                res["pushed"] = True
            except Conflict as e:
                res["push_error"] = str(e)
                res["conflicts"] = e.files
            except VcsError as e:
                res["push_error"] = str(e)
        after_change(pid)
        return res

    @api
    async def discard(request: Request):
        pid = request.path_params["pid"]
        repo = L.repo(pid)
        b = await body(request)
        await bg(repo.discard, b.get("paths") or [])
        after_change(pid)
        return {"ok": True}

    @api
    async def switch(request: Request):
        pid = request.path_params["pid"]
        repo = L.repo(pid)
        b = await body(request)
        res = await bg(repo.switch, b.get("branch", ""), bool(b.get("keep_changes")))
        after_change(pid)
        return res

    @api
    async def branch_create(request: Request):
        pid = request.path_params["pid"]
        repo = L.repo(pid)
        b = await body(request)
        res = await bg(repo.create_branch, b.get("name", ""), b.get("from") or None, b.get("switch", True),
                       bool(b.get("keep_changes", True)))
        if b.get("publish") and repo.remote_url():
            await bg(repo.push, res["branch"])
        after_change(pid)
        return res

    @api
    async def branch_delete(request: Request):
        repo = L.repo(request.path_params["pid"])
        b = await body(request)
        await bg(repo.delete_branch, b.get("name", ""), bool(b.get("force")), bool(b.get("remote")))
        return {"ok": True}

    @api
    async def branch_rename(request: Request):
        repo = L.repo(request.path_params["pid"])
        b = await body(request)
        await bg(repo.rename_branch, b.get("name", ""), b.get("new", ""))
        return {"ok": True}

    @api
    async def merge(request: Request):
        pid = request.path_params["pid"]
        repo = L.repo(pid)
        b = await body(request)
        res = await bg(repo.merge, b.get("source", ""), b.get("into") or None)
        if b.get("push") and repo.remote_url():
            await bg(repo.push)
            res["pushed"] = True
        after_change(pid)
        return res

    @api
    async def merge_resolve(request: Request):
        repo = L.repo(request.path_params["pid"])
        b = await body(request)
        await bg(repo.resolve_conflict, b.get("path", ""), b.get("side", "ours"))
        return {"ok": True}

    @api
    async def merge_finish(request: Request):
        pid = request.path_params["pid"]
        repo = L.repo(pid)
        sha = await bg(repo.finish_merge)
        after_change(pid)
        return {"sha": sha}

    @api
    async def merge_abort(request: Request):
        pid = request.path_params["pid"]
        repo = L.repo(pid)
        await bg(repo.abort_merge)
        after_change(pid)
        return {"ok": True}

    @api
    async def restore(request: Request):
        pid = request.path_params["pid"]
        repo = L.repo(pid)
        b = await body(request)
        sha = await bg(repo.restore_version, b.get("sha", ""), None, L.author())
        after_change(pid)
        return {"sha": sha}

    @api
    async def sync(request: Request):
        pid = request.path_params["pid"]
        repo = L.repo(pid)
        if not repo.remote_url():
            raise ApiError("Проект не связан с сервером компании")
        b = await body(request)
        what = b.get("what", "sync")
        if what == "pull":
            res = await bg(repo.pull)
        elif what == "push":
            res = await bg(repo.push)
        elif what == "fetch":
            await bg(repo.fetch)
            res = {"ok": True}
        else:
            res = await bg(repo.sync)
        after_change(pid)
        return res

    # ---------------------------------------------------------- models ----
    @api
    async def models(request: Request):
        pid = request.path_params["pid"]
        repo = L.repo(pid)
        ref = request.query_params.get("ref") or WORK
        if ref != WORK:
            ref = repo.resolve(ref) or ref
        key = (pid, ref)
        idx = L.index(pid, ref)
        state = L.builds.get(key)
        if ref == WORK and state != "building":
            stamp = await bg(_work_stamp, repo.path)
            if idx is None or L.work_stamps.get(pid) != stamp:
                L.work_stamps[pid] = stamp  # рабочая папка изменилась — пересобираем (готовое берётся из кэша)
                state = L.build_async(pid, ref)
        elif idx is None and state is None:
            state = L.build_async(pid, ref)
        res: dict[str, Any] = {"sha": ref, "state": "done" if idx and state != "building" else state or "none"}
        if idx:
            res["models"] = idx["models"]
            L.error_details(pid, res["models"])
        else:
            res["models"] = None
            res["fallback"] = {"models": await bg(discover, repo.path)} if ref == WORK else None
        if state == "failed":
            res["error"] = L.build_errors.get(key)
        prog = L.progress.get(key)
        if prog:
            res["progress"] = {k: v for k, v in prog.items() if k != "cancel"}
            res["progress"]["elapsed"] = round(time.time() - prog["started"], 1)
        return res

    @api
    async def build(request: Request):
        """Собрать STEP (и 3D) из кода: рабочая папка, в том числе несохранённые правки, или любая версия.
        Модели, которые раньше падали, строятся заново."""
        pid = request.path_params["pid"]
        repo = L.repo(pid)
        b = await body(request)
        ref = b.get("ref") or WORK
        if ref != WORK:
            ref = repo.resolve(ref) or ref
        if ref == WORK:
            L.work_stamps[pid] = await bg(_work_stamp, repo.path)
        state = L.build_async(pid, ref, retry=b.get("retry", True))
        return {"sha": ref, "state": state}

    @api
    async def build_cancel(request: Request):
        pid = request.path_params["pid"]
        repo = L.repo(pid)
        b = await body(request)
        ref = b.get("ref") or WORK
        if ref != WORK:
            ref = repo.resolve(ref) or ref
        return {"ok": L.cancel(pid, ref)}

    async def models_zip(request: Request):
        try:
            guard(request)
            pid = request.path_params["pid"]
            repo = L.repo(pid)
            ref = request.path_params["sha"]
            if ref != WORK:
                ref = repo.resolve(ref) or ref
            fmt = request.query_params.get("fmt", "step")
            if fmt not in ("step", "stl", "glb"):
                raise ApiError("Формат не поддерживается")
            path = await bg(L.zip_models, pid, ref, fmt)
            info = L.project_info(repo.path)
            label = f"{info.get('branch') or ''} рабочая" if ref == WORK else ref[:7]
        except ApiError as e:
            return j({"error": str(e)}, e.status)
        return FileResponse(path, filename=_safe_name(f"{info['name']} {label} {fmt.upper()}") + ".zip",
                            headers={"Cache-Control": "no-cache"})

    async def model_file(request: Request):
        try:
            guard(request)
            pid = request.path_params["pid"]
            q = request.query_params
            path, m = await bg(L.model_file, pid, request.path_params["sha"], q.get("model", ""), q.get("fmt", "glb"))
        except ApiError as e:
            return j({"error": str(e)}, e.status)
        if q.get("download"):
            name = _safe_name(f"{m.get('number') or ''} {m.get('name') or q.get('model')}".strip()) + path.suffix
            return FileResponse(path, filename=name, headers={"Cache-Control": "no-cache"})
        return FileResponse(path, headers={"Cache-Control": "no-cache"})

    @api
    async def open_model(request: Request):
        """Открыть модель версии в CAD: файл с понятным именем → программа."""
        pid = request.path_params["pid"]
        repo = L.repo(pid)
        b = await body(request)
        ref = b.get("ref") or WORK
        if ref != WORK:
            ref = repo.resolve(ref) or ref
        app_id = b.get("app") or cfg.data.get("default_app") or "default"
        fmt = b.get("fmt")
        if not fmt:
            app = next((a for a in cadapps.detect() if a["id"] == app_id), None)
            fmt = app["formats"][0] if app else "step"
        path, m = await bg(L.model_file, pid, ref, b.get("model", ""), fmt)
        if ref == WORK and repo.path in path.parents:
            target = path  # родной файл проекта — открываем на месте
        else:
            info = L.project_info(repo.path)
            label = ""
            if ref == WORK:
                label = f"{info.get('branch') or ''} рабочая"
            else:
                names = repo.branches_containing(ref)
                label = f"{names[0] + ' ' if names else ''}{ref[:7]}"
            base = _safe_name(f"{m.get('number') or ''} {m.get('name') or b.get('model')}".strip())
            out = export_dir() / _safe_name(info["name"])
            out.mkdir(parents=True, exist_ok=True)
            target = out / f"{base} ({_safe_name(label)}){path.suffix}"
            if ref == WORK and m.get("kind") == "part" and path.suffix == ".step":
                # деталь откроют, чтобы править: без выгравированного номера, он ставится при выпуске
                await bg(_handedit, "clean", repo.path, m["id"], str(target))
            else:
                shutil.copy2(path, target)
        if b.get("reveal_only"):
            await bg(cadapps.reveal, target)
            return {"ok": True, "path": str(target), "app": None}
        used = await bg(cadapps.open_with, target, app_id if app_id != "default" else None)
        if b.get("remember") and app_id:
            cfg.data["default_app"] = app_id
            cfg.save()
        return {"ok": True, "path": str(target), "app": used}

    # ------------------------------------------- правки детали человеком ----
    def part_dir(request: Request) -> tuple[Repo, Path]:
        repo = L.repo(request.path_params["pid"])
        d = repo.path / "parts" / request.path_params["part"]
        if not re.fullmatch(r"[A-Za-z0-9-]+", request.path_params["part"]) or not (d / "part.py").is_file():
            raise ApiError("Нет такой детали", 404)
        if repo.status()["merging"]:
            raise ApiError("Идёт слияние веток: сначала завершите или отмените его")
        return repo, d

    def save_part(repo: Repo, message: str, paths: list[str]) -> str:
        changed = [f["path"] for f in repo.status()["files"] if f["path"] in paths]
        return repo.save(message, changed, L.author())

    @api
    async def part_params(request: Request):
        """Числовые параметры из part.py; POST {values} — подставить, проверить сборкой и сохранить версию."""
        from .. import params
        from ..project import ProjectError
        repo, d = part_dir(request)
        script = d / "part.py"
        old = script.read_text("utf-8")
        edited = (d / "edited.step").exists()
        try:
            if request.method == "GET":
                return {"params": params.read(old), "cad_edit": edited}
            if edited:
                raise ApiError("Деталь поправлена в CAD, и правка ещё не в коде: параметры пока не действуют")
            new = params.write(old, (await body(request)).get("values") or {})
        except ProjectError as e:
            raise ApiError(str(e)) from None
        if new == old:
            raise ApiError("Ничего не изменилось")
        rel = script.relative_to(repo.path).as_posix()
        if any(f["path"] == rel for f in repo.status()["files"]):  # чужие несохранённые правки — своей версией
            await bg(save_part, repo, f"Правки в файлах: {d.name}", [rel])
        script.write_text(new, "utf-8")
        try:
            await bg(_handedit, "check", repo.path, d.name)
        except ApiError as e:
            if script.read_text("utf-8") == new:
                script.write_text(old, "utf-8")
            raise ApiError(f"С такими размерами деталь не строится: {e}") from None
        sha = await bg(save_part, repo, f"{d.name}: {params.describe(old, new)}", [rel])
        after_change(request.path_params["pid"])
        return {"sha": sha}

    @api
    async def cad_edit(request: Request):
        """Правленый STEP из CAD (тело запроса — сам файл) → форма детали и версия от имени человека."""
        repo, d = part_dir(request)
        name = _safe_name(Path(request.query_params.get("name") or "model.step").name)
        with tempfile.TemporaryDirectory(prefix="cadv-") as tmp:
            f = Path(tmp) / ("model" + Path(name).suffix.lower())
            f.write_bytes(await request.body())
            res = await bg(_handedit, "accept", repo.path, d.name, str(f), "--name", name)
        if res.get("message"):
            res["sha"] = await bg(save_part, repo, res["message"], res.pop("paths"))
            res["what"] = res["message"].partition(", ")[2]
            after_change(request.path_params["pid"])
        return res

    @api
    async def cad_edit_reject(request: Request):
        from .. import handedit
        repo, d = part_dir(request)
        names = [d / handedit.STEP, d / handedit.INFO]
        if not names[0].exists():
            raise ApiError("Правок из CAD нет")
        for p in names:
            p.unlink(missing_ok=True)
        sha = await bg(save_part, repo, f"Правка из CAD отклонена: {d.name}",
                       [p.relative_to(repo.path).as_posix() for p in names])
        after_change(request.path_params["pid"])
        return {"sha": sha}

    @api
    async def reveal(request: Request):
        repo = L.repo(request.path_params["pid"])
        b = await body(request)
        p = repo.path / b["path"] if b.get("path") else repo.path
        if b.get("exports"):
            p = export_dir()
            p.mkdir(parents=True, exist_ok=True)
        await bg(cadapps.reveal, p)
        return {"ok": True}

    @api
    async def apps(request: Request):
        return {"apps": cadapps.detect(refresh=True), "catalog": cadapps.catalog(),
                "default_app": cfg.data.get("default_app")}

    async def spa(request: Request):
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})

    P = "/api/l/{pid}"
    routes = [
        Route("/api/meta", meta),
        Route("/api/login", login, methods=["POST"]),
        Route("/api/logout", logout, methods=["POST"]),
        Route("/api/prefs", prefs, methods=["POST"]),
        Route("/api/apps", apps),
        Route("/api/local/projects", projects),
        Route("/api/local/clone", clone, methods=["POST"]),
        Route("/api/local/create", create, methods=["POST"]),
        Route("/api/local/add", add_folder, methods=["POST"]),
        Route("/api/local/forget", forget, methods=["POST"]),
        Route("/api/remote/projects", remote_projects),
        Route("/api/server/{path:path}", server_proxy),
        Route(P + "/status", status),
        Route(P + "/graph", graph),
        Route(P + "/branches", branches),
        Route(P + "/commits/{sha}", commit),
        Route(P + "/diff", diff),
        Route(P + "/tree", tree),
        Route(P + "/raw", raw),
        Route(P + "/save", save, methods=["POST"]),
        Route(P + "/discard", discard, methods=["POST"]),
        Route(P + "/switch", switch, methods=["POST"]),
        Route(P + "/branch", branch_create, methods=["POST"]),
        Route(P + "/branch/delete", branch_delete, methods=["POST"]),
        Route(P + "/branch/rename", branch_rename, methods=["POST"]),
        Route(P + "/merge", merge, methods=["POST"]),
        Route(P + "/merge/resolve", merge_resolve, methods=["POST"]),
        Route(P + "/merge/finish", merge_finish, methods=["POST"]),
        Route(P + "/merge/abort", merge_abort, methods=["POST"]),
        Route(P + "/restore", restore, methods=["POST"]),
        Route(P + "/sync", sync, methods=["POST"]),
        Route(P + "/publish", publish, methods=["POST"]),
        Route(P + "/models", models),
        Route(P + "/models/{sha}/file", model_file),
        Route(P + "/models/{sha}/zip", models_zip),
        Route(P + "/build", build, methods=["POST"]),
        Route(P + "/build/cancel", build_cancel, methods=["POST"]),
        Route(P + "/open", open_model, methods=["POST"]),
        Route(P + "/parts/{part}/params", part_params, methods=["GET", "POST"]),
        Route(P + "/parts/{part}/cad-edit", cad_edit, methods=["POST"]),
        Route(P + "/parts/{part}/cad-edit/reject", cad_edit_reject, methods=["POST"]),
        Route(P + "/reveal", reveal, methods=["POST"]),
        Mount("/static", StaticFiles(directory=str(WEB))),
        Route("/{path:path}", spa),
    ]
    app = Starlette(routes=routes)
    app.state.local = L
    start_presence(L)
    return app


def _set_credential_helper(repo: Repo) -> None:
    """Чтобы и обычный git (терминал, VS Code) ходил на сервер с токеном cadv."""
    exe = shutil.which("cadv")
    if exe:
        repo.git("config", "credential.helper", "", check=False)
        repo.git("config", "--add", "credential.helper", f"!'{exe}' credential", check=False)


def start_presence(L: Local) -> None:
    """Раз в 2 минуты сообщать серверу, кто в какой ветке работает (видно команде на сайте)."""
    def loop():
        last: dict[str, tuple] = {}
        while True:
            try:
                if L.cfg.token and L.cfg.server:
                    for p in L.cfg.projects():
                        repo = Repo(p)
                        slug = slug_from_remote(repo.remote_url(), L.cfg.server)
                        if not slug:
                            continue
                        st = repo.status()
                        cur = (st["branch"], len(st["files"]), st["oid"])
                        mtime = max((p / f["path"]).stat().st_mtime for f in st["files"]
                                    if (p / f["path"]).exists()) if st["files"] else 0
                        recent = time.time() - mtime < 30 * 60 if mtime else False
                        if cur != last.get(slug) or recent:
                            call(L.cfg.server, "/api/presence", "POST",
                                 {"project": slug, "branch": st["branch"], "dirty": len(st["files"]),
                                  "head": st["oid"]}, L.cfg.token, timeout=10)
                            last[slug] = cur
            except Exception:  # noqa: BLE001
                pass
            time.sleep(120)
    threading.Thread(target=loop, daemon=True).start()


def serve(port: int = PORT, open_browser: bool = True) -> None:
    import socket
    import webbrowser

    import uvicorn
    url = f"http://127.0.0.1:{port}/"
    with socket.socket() as s:
        busy = s.connect_ex(("127.0.0.1", port)) == 0
    if busy:  # уже запущено — просто открыть окно
        if open_browser:
            webbrowser.open(url)
        print(f"cadv уже работает: {url}")
        return
    app = create_app()
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    print(f"cadv {__version__}: {url}  (Ctrl+C — закрыть)", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")

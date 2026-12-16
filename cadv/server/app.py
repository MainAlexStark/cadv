"""Сервер компании cadv: сайт команды, хранилище проектов (git по HTTPS), учётные записи.

Запуск:  cadv server --data /var/lib/cadv --port 8000   (в Docker — docker compose up -d)
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .. import __version__
from ..models import affected, compare
from ..vcs import Repo, VcsError, check_branch_name
from . import auth, githttp
from .auth import AuthError
from .db import DB
from .worker import Builder

WEB = Path(__file__).resolve().parent.parent / "web"
COOKIE = "cadv_session"


class ApiError(Exception):
    def __init__(self, msg: str, status: int = 400, **extra):
        super().__init__(msg)
        self.status = status
        self.extra = extra


def j(data: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(data, status_code=status)


def _now() -> int:
    return int(time.time())


class Server:
    def __init__(self, data: Path, public_url: str | None = None):
        self.data = Path(data)
        self.data.mkdir(parents=True, exist_ok=True)
        self.repos_dir = self.data / "repos"
        self.repos_dir.mkdir(exist_ok=True)
        self.db = DB(self.data / "cadv.db")
        self.public_url = (public_url or os.environ.get("CADV_URL") or "").rstrip("/") or None
        self.builder = Builder(self.data / "cache", self.repo, self._build_status)
        self.dist = Path(os.environ.get("CADV_DIST", self.data / "dist"))

    # ---------------------------------------------------------- helpers ----
    def repo_path(self, slug: str) -> Path:
        return self.repos_dir / f"{slug.lower()}.git"

    def repo(self, slug: str) -> Repo:
        return Repo(self.repo_path(slug), bare=True)

    def base_url(self, request: Request | None) -> str:
        if self.public_url:
            return self.public_url
        if request is None:
            return ""
        proto = request.headers.get("x-forwarded-proto", request.url.scheme)
        host = request.headers.get("x-forwarded-host", request.headers.get("host", request.url.netloc))
        return f"{proto}://{host}"

    def _build_status(self, project_id: int, sha: str, status: str, error: str | None = None,
                      seconds: float | None = None) -> None:
        now = _now()
        if status == "queued":
            self.db.run("INSERT INTO builds(project_id, sha, status, queued) VALUES(?,?,?,?) "
                        "ON CONFLICT(project_id, sha) DO UPDATE SET status=excluded.status, queued=excluded.queued, "
                        "error=NULL", project_id, sha, status, now)
        elif status == "building":
            self.db.run("UPDATE builds SET status=?, started=? WHERE project_id=? AND sha=?", status, now,
                        project_id, sha)
        else:
            self.db.run("UPDATE builds SET status=?, finished=?, error=?, seconds=? WHERE project_id=? AND sha=?",
                        status, now, error, seconds, project_id, sha)

    def user_json(self, u: dict[str, Any] | None, full: bool = False) -> dict[str, Any] | None:
        if not u:
            return None
        d = {"login": u["login"], "name": u["name"], "color": u["color"] or self.db.user_color(u["id"]),
             "role": u["role"]}
        if full:
            d.update({"email": u["email"], "disabled": bool(u["disabled"]), "created": u["created"],
                      "last_seen": u["last_seen"], "has_password": bool(u["pw"])})
        return d

    def users_by_id(self) -> dict[int, dict[str, Any]]:
        return {u["id"]: u for u in self.db.all("SELECT * FROM users")}

    def users_by_email(self) -> dict[str, dict[str, Any]]:
        res = {}
        for u in self.db.all("SELECT * FROM users"):
            if u["email"]:
                res[u["email"].lower()] = u
            res[f"{u['login'].lower()}@cadv"] = u
        return res

    def project_json(self, p: dict[str, Any], user: dict[str, Any] | None, detail: bool = False) -> dict[str, Any]:
        users = self.users_by_id()
        repo = self.repo(p["slug"])
        d = {"slug": p["slug"], "name": p["name"], "description": p["description"] or "", "created": p["created"],
             "created_by": self.user_json(users.get(p["created_by"])), "archived": bool(p["archived"]),
             "open_write": bool(p["open_write"]), "protect_main": bool(p["protect_main"]),
             "last_push": p["last_push"], "role": auth.project_role(self.db, user, p)}
        try:
            d["default_branch"] = repo.default_branch()
            d["empty"] = not repo.refs(["refs/heads"])
        except VcsError:
            d["default_branch"], d["empty"] = "main", True
        if detail:
            heads = repo.refs(["refs/heads"]) if not d["empty"] else {}
            d["branches"] = len(heads)
            d["commits"] = int(repo.git("rev-list", "--count", "--all", check=False) or 0) if heads else 0
            d["open_merges"] = self.db.one("SELECT count(*) n FROM merges WHERE project_id=? AND state='open'",
                                           p["id"])["n"]
            d["members"] = [
                {**self.user_json(users[m["user_id"]]), "project_role": m["role"]}
                for m in self.db.all("SELECT * FROM members WHERE project_id=? ORDER BY added", p["id"])
                if m["user_id"] in users]
            contrib = self.db.all("SELECT user_id, count(*) n, max(ts) last FROM events WHERE project_id=? "
                                  "AND kind IN ('push','merge') GROUP BY user_id ORDER BY last DESC", p["id"])
            d["contributors"] = [{**self.user_json(users[c["user_id"]]), "events": c["n"], "last": c["last"]}
                                 for c in contrib if c["user_id"] in users]
        return d

    def event_json(self, e: dict[str, Any], users: dict[int, Any], projects: dict[int, Any]) -> dict[str, Any]:
        p = projects.get(e["project_id"])
        return {"id": e["id"], "ts": e["ts"], "kind": e["kind"], "data": json.loads(e["data"] or "{}"),
                "user": self.user_json(users.get(e["user_id"])),
                "project": {"slug": p["slug"], "name": p["name"]} if p else None}

    # ---------------------------------------------------------- push ----
    def after_push(self, project: dict[str, Any], user: dict[str, Any], before: dict[str, str],
                   after: dict[str, str]) -> None:
        repo = self.repo(project["slug"])
        old_shas = [s for s in before.values()]
        default = repo.default_branch()
        to_build = []
        for ref in sorted(set(before) | set(after)):
            a, b = before.get(ref), after.get(ref)
            if a == b:
                continue
            is_branch = ref.startswith("refs/heads/")
            name = ref.split("/", 2)[2]
            if not is_branch:
                if b and not a:
                    self.db.event("tag", user["id"], project["id"], name=name, sha=b)
                continue
            if b is None:
                self.db.event("branch_delete", user["id"], project["id"], branch=name, sha=a)
                continue
            excl = [f"^{s}" for s in old_shas if s != b] or []
            raw = repo.git("log", "--format=%H\x1f%an\x1f%ae\x1f%s", "--max-count=30", b, *excl, check=False)
            commits = []
            for line in raw.splitlines():
                f = line.split("\x1f")
                if len(f) == 4:
                    commits.append({"sha": f[0], "author": f[1], "email": f[2], "subject": f[3]})
            count = int(repo.git("rev-list", "--count", b, *excl, check=False) or len(commits))
            forced = bool(a) and repo.merge_base(a, b) != a
            if not a:
                self.db.event("branch_create", user["id"], project["id"], branch=name, sha=b)
            if commits or forced:
                self.db.event("push", user["id"], project["id"], branch=name, before=a, after=b,
                              commits=commits[:20], count=count, forced=forced)
            to_build.append((name != default, b))
        self.db.run("UPDATE projects SET last_push=? WHERE id=?", _now(), project["id"])
        # открытые запросы на слияние, чья ветка удалена — закрыть
        for name in [r.split("/", 2)[2] for r in before if r.startswith("refs/heads/") and r not in after]:
            self.db.run("UPDATE merges SET state='closed', updated=? WHERE project_id=? AND source=? AND state='open'",
                        _now(), project["id"], name)
        for _, sha in sorted(to_build):
            self.builder.enqueue(project["id"], project["slug"], sha)

    # ------------------------------------------------------- projects ----
    def create_project(self, user: dict[str, Any], slug: str, name: str, description: str = "",
                       template: str = "empty", code: str | None = None) -> dict[str, Any]:
        slug = (slug or "").strip().lower()
        if not auth.SLUG_RE.match(slug):
            raise ApiError("Адрес проекта: латиница, цифры и «-», например frezer-v2")
        if self.db.one("SELECT id FROM projects WHERE slug=?", slug) or self.repo_path(slug).exists():
            raise ApiError(f"Проект {slug} уже есть")
        name = (name or slug).strip()
        pid = self.db.run("INSERT INTO projects(slug, name, description, created, created_by) VALUES(?,?,?,?,?)",
                          slug, name, description, _now(), user["id"])
        self.db.run("INSERT OR IGNORE INTO members(project_id, user_id, role, added) VALUES(?,?,?,?)",
                    pid, user["id"], "admin", _now())
        repo = Repo.init_bare(self.repo_path(slug))
        githttp.install_hooks(self.repo_path(slug))
        if template != "none":
            self._seed(repo, user, name, description, template, code or slug)
        self.db.event("project_create", user["id"], pid, name=name, template=template)
        p = self.db.one("SELECT * FROM projects WHERE id=?", pid)
        if template != "none":
            sha = repo.resolve("refs/heads/main")
            if sha:
                self.builder.enqueue(pid, slug, sha)
        return p

    def _seed(self, repo: Repo, user: dict[str, Any], name: str, description: str, template: str,
              code: str) -> None:
        from .templates import seed_files
        with tempfile.TemporaryDirectory() as tmp:
            work = Repo.init(Path(tmp) / "w")
            for rel, content in seed_files(template, name, description, code).items():
                p = work.path / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8")
            email = user["email"] or f"{user['login']}@cadv"
            work.save(f"Проект «{name}» создан", author=(user["name"], email))
            work.git("push", "-q", str(repo.path), "main:main")

    def import_repo(self, user: dict[str, Any] | None, source: str, slug: str, name: str | None = None) -> dict:
        """Перенести готовый git-репозиторий (папку или bare) в cadv со всей историей."""
        slug = slug.lower()
        if self.db.one("SELECT id FROM projects WHERE slug=?", slug):
            raise ApiError(f"Проект {slug} уже есть")
        dst = self.repo_path(slug)
        subprocess.run(["git", "clone", "-q", "--mirror", source, str(dst)], check=True)
        r = Repo(dst, bare=True)
        r.git("remote", "remove", "origin", check=False)
        r.git("config", "http.receivepack", "true")
        githttp.install_hooks(dst)
        uid = user["id"] if user else None
        pid = self.db.run("INSERT INTO projects(slug, name, description, created, created_by, last_push) "
                          "VALUES(?,?,?,?,?,?)", slug, name or slug, "", _now(), uid, _now())
        self.db.event("project_import", uid, pid, name=name or slug, commits=int(r.git("rev-list", "--count", "--all")))
        head = r.resolve(r.default_branch())
        if head:
            self.builder.enqueue(pid, slug, head)
        return self.db.one("SELECT * FROM projects WHERE id=?", pid)


# =================================================================== API ====

def create_app(data: Path | str | None = None, public_url: str | None = None) -> Starlette:
    srv = Server(Path(data or os.environ.get("CADV_DATA", "/var/lib/cadv")), public_url)
    db = srv.db

    # ------------------------------------------------------- utilities ----
    def current_user(request: Request) -> dict[str, Any] | None:
        h = request.headers.get("authorization", "")
        if h.lower().startswith("bearer "):
            return auth.user_by_token(db, h.split(" ", 1)[1].strip())
        if h.lower().startswith("basic "):
            return auth.basic_user(db, h)
        tok = request.cookies.get(COOKIE)
        if tok:
            u = auth.user_by_token(db, tok)
            if u and request.method not in ("GET", "HEAD") and request.headers.get("x-cadv") != "1":
                raise ApiError("Запрос без заголовка X-Cadv", 403)
            return u
        return None

    def need_user(request: Request) -> dict[str, Any]:
        u = current_user(request)
        if not u:
            raise ApiError("Нужен вход", 401)
        return u

    def need_admin(request: Request) -> dict[str, Any]:
        u = need_user(request)
        if u["role"] != "admin":
            raise ApiError("Только для администратора", 403)
        return u

    def get_project(request: Request, need: str = "read") -> tuple[dict, dict, str]:
        u = need_user(request)
        p = db.one("SELECT * FROM projects WHERE slug=?", request.path_params["slug"].lower())
        if not p:
            raise ApiError("Нет такого проекта", 404)
        role = auth.project_role(db, u, p)
        if not auth.can(role, need):
            raise ApiError("Недостаточно прав для этого действия", 403)
        return p, u, role

    async def body(request: Request) -> dict[str, Any]:
        try:
            data = await request.json()
            return data if isinstance(data, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    def api(fn):
        async def wrapper(request: Request):
            try:
                res = await fn(request)
                return res if isinstance(res, Response) else j(res)
            except ApiError as e:
                return j({"error": str(e), **e.extra}, e.status)
            except AuthError as e:
                return j({"error": str(e)}, e.status)
            except VcsError as e:
                return j({"error": str(e)}, 400)
        wrapper.__name__ = fn.__name__
        return wrapper

    def resolve_ref(repo: Repo, ref: str | None) -> str:
        ref = ref or repo.default_branch()
        sha = repo.resolve(ref if re.fullmatch(r"[0-9a-f]{7,40}", ref) else f"refs/heads/{ref}") or repo.resolve(ref)
        if not sha:
            raise ApiError(f"Нет ветки или версии {ref}", 404)
        return sha

    def login_response(u: dict[str, Any], data: dict[str, Any]) -> JSONResponse:
        tok = auth.new_session(db, u["id"])
        resp = j(data)
        resp.set_cookie(COOKIE, tok, max_age=auth.SESSION_DAYS * 86400, httponly=True, samesite="lax",
                        secure=os.environ.get("CADV_SECURE_COOKIE", "auto") == "1")
        db.run("UPDATE users SET last_seen=? WHERE id=?", _now(), u["id"])
        return resp

    def company() -> dict[str, Any]:
        return {"name": db.setting("company", "cadv"), "accent": db.setting("accent", "#2f5fd0"),
                "allow_create": db.setting("members_create_projects", True)}

    # ------------------------------------------------------------ meta ----
    @api
    async def meta(request: Request):
        try:
            u = current_user(request)
        except ApiError:
            u = None
        setup = db.one("SELECT count(*) n FROM users")["n"] == 0
        return {"mode": "server", "version": __version__, "company": company(), "setup_needed": setup,
                "user": srv.user_json(u, full=True), "url": srv.base_url(request)}

    @api
    async def setup(request: Request):
        if db.one("SELECT count(*) n FROM users")["n"]:
            raise ApiError("Сервер уже настроен", 409)
        b = await body(request)
        login = (b.get("login") or "").strip()
        if not auth.LOGIN_RE.match(login):
            raise ApiError("Логин: латиница, цифры, «.», «-», «_», от 2 символов")
        auth.validate_password(b.get("password", ""))
        if b.get("company"):
            db.set_setting("company", b["company"].strip())
        uid = db.run("INSERT INTO users(login, name, email, pw, role, created, color) VALUES(?,?,?,?,?,?,?)",
                     login, (b.get("name") or login).strip(), (b.get("email") or "").strip() or None,
                     auth.hash_pw(b["password"]), "admin", _now(), db.user_color(0))
        db.event("server_setup", uid, None, company=b.get("company"))
        u = db.one("SELECT * FROM users WHERE id=?", uid)
        return login_response(u, {"ok": True, "user": srv.user_json(u, True)})

    @api
    async def login(request: Request):
        b = await body(request)
        u = auth.user_by_password(db, (b.get("login") or "").strip(), b.get("password") or "")
        if not u:
            time.sleep(0.5)
            raise ApiError("Неверный логин или пароль", 401)
        return login_response(u, {"ok": True, "user": srv.user_json(u, True)})

    @api
    async def logout(request: Request):
        tok = request.cookies.get(COOKIE)
        if tok:
            auth.drop_session(db, tok)
        resp = j({"ok": True})
        resp.delete_cookie(COOKIE)
        return resp

    @api
    async def token(request: Request):
        """Токен для клиента cadv (вход из программы на компьютере)."""
        b = await body(request)
        u = auth.user_by_password(db, (b.get("login") or "").strip(), b.get("password") or "")
        if not u:
            time.sleep(0.5)
            raise ApiError("Неверный логин или пароль", 401)
        tok = auth.new_session(db, u["id"], "token", (b.get("device") or "компьютер")[:80])
        db.event("client_login", u["id"], None, device=(b.get("device") or "")[:80])
        return {"token": tok, "user": srv.user_json(u, True), "company": company()}

    @api
    async def invite_get(request: Request):
        u = auth.invite_user(db, request.path_params["token"])
        if not u:
            raise ApiError("Приглашение устарело или уже использовано", 404)
        return {"user": srv.user_json(u, True), "company": company()}

    @api
    async def invite_accept(request: Request):
        tok = request.path_params["token"]
        u = auth.invite_user(db, tok)
        if not u:
            raise ApiError("Приглашение устарело или уже использовано", 404)
        b = await body(request)
        auth.validate_password(b.get("password", ""))
        db.run("UPDATE users SET pw=?, name=COALESCE(NULLIF(?, ''), name) WHERE id=?",
               auth.hash_pw(b["password"]), (b.get("name") or "").strip(), u["id"])
        auth.use_invite(db, tok)
        db.event("user_join", u["id"], None)
        u = db.one("SELECT * FROM users WHERE id=?", u["id"])
        return login_response(u, {"ok": True, "user": srv.user_json(u, True)})

    # ------------------------------------------------------------- me ----
    @api
    async def me(request: Request):
        u = need_user(request)
        return {"user": srv.user_json(u, True)}

    @api
    async def me_update(request: Request):
        u = need_user(request)
        b = await body(request)
        if "name" in b and b["name"].strip():
            db.run("UPDATE users SET name=? WHERE id=?", b["name"].strip()[:80], u["id"])
        if "email" in b:
            db.run("UPDATE users SET email=? WHERE id=?", (b["email"] or "").strip() or None, u["id"])
        if b.get("password"):
            if not auth.check_pw(b.get("old_password", ""), u["pw"]):
                raise ApiError("Текущий пароль неверный")
            auth.validate_password(b["password"])
            db.run("UPDATE users SET pw=? WHERE id=?", auth.hash_pw(b["password"]), u["id"])
        return {"user": srv.user_json(db.one("SELECT * FROM users WHERE id=?", u["id"]), True)}

    @api
    async def me_tokens(request: Request):
        u = need_user(request)
        if request.method == "DELETE":
            db.run("DELETE FROM sessions WHERE rowid=? AND user_id=?", int(request.path_params["id"]), u["id"])
            return {"ok": True}
        rows = db.all("SELECT rowid id, created, last_used, name, kind FROM sessions WHERE user_id=? AND kind='token' "
                      "ORDER BY created DESC", u["id"])
        return {"tokens": rows}

    # ---------------------------------------------------------- users ----
    @api
    async def users_list(request: Request):
        u = need_user(request)
        full = u["role"] == "admin"
        rows = db.all("SELECT * FROM users ORDER BY disabled, lower(name)")
        stats = {r["user_id"]: r for r in db.all(
            "SELECT user_id, count(*) n, max(ts) last FROM events WHERE kind IN ('push','merge','merge_request') "
            "AND ts > ? GROUP BY user_id", _now() - 30 * 86400)}
        pres = {r["user_id"]: r for r in db.all(
            "SELECT pr.user_id, pr.branch, pr.ts, p.slug, p.name FROM presence pr JOIN projects p ON p.id=pr.project_id "
            "WHERE pr.ts > ? ORDER BY pr.ts", _now() - 15 * 60)}
        res = []
        for r in rows:
            if r["disabled"] and not full:
                continue
            d = srv.user_json(r, full)
            d["last_seen"] = r["last_seen"]
            d["activity_30d"] = stats.get(r["id"], {}).get("n", 0)
            d["last_activity"] = stats.get(r["id"], {}).get("last")
            pr = pres.get(r["id"])
            if pr:
                d["now"] = {"project": pr["slug"], "project_name": pr["name"], "branch": pr["branch"], "ts": pr["ts"]}
            if full:
                d["invite_pending"] = not r["pw"]
            res.append(d)
        return {"users": res}

    @api
    async def users_create(request: Request):
        admin = need_admin(request)
        b = await body(request)
        login = (b.get("login") or "").strip()
        if not auth.LOGIN_RE.match(login):
            raise ApiError("Логин: латиница, цифры, «.», «-», «_», от 2 символов")
        if db.one("SELECT id FROM users WHERE login=?", login):
            raise ApiError(f"Пользователь {login} уже есть")
        role = "admin" if b.get("role") == "admin" else "member"
        pw = b.get("password") or None
        if pw:
            auth.validate_password(pw)
        n = db.one("SELECT count(*) n FROM users")["n"]
        uid = db.run("INSERT INTO users(login, name, email, pw, role, created, color) VALUES(?,?,?,?,?,?,?)",
                     login, (b.get("name") or login).strip(), (b.get("email") or "").strip() or None,
                     auth.hash_pw(pw) if pw else None, role, _now(), db.user_color(n))
        for slug in b.get("projects") or []:
            p = db.one("SELECT id FROM projects WHERE slug=?", slug)
            if p:
                db.run("INSERT OR IGNORE INTO members(project_id, user_id, role, added) VALUES(?,?,?,?)",
                       p["id"], uid, "write", _now())
        db.event("user_add", admin["id"], None, login=login, name=b.get("name") or login, role=role)
        res = {"user": srv.user_json(db.one("SELECT * FROM users WHERE id=?", uid), True)}
        if not pw:
            res["invite_url"] = f"{srv.base_url(request)}/invite/{auth.new_invite(db, uid, admin['id'])}"
        return res

    @api
    async def user_update(request: Request):
        admin = need_admin(request)
        u = db.one("SELECT * FROM users WHERE login=?", request.path_params["login"])
        if not u:
            raise ApiError("Нет такого пользователя", 404)
        b = await body(request)
        if "role" in b and b["role"] in ("admin", "member"):
            if u["id"] == admin["id"] and b["role"] != "admin":
                raise ApiError("Нельзя снять права администратора с себя")
            db.run("UPDATE users SET role=? WHERE id=?", b["role"], u["id"])
        if "disabled" in b:
            if u["id"] == admin["id"]:
                raise ApiError("Нельзя отключить себя")
            db.run("UPDATE users SET disabled=? WHERE id=?", 1 if b["disabled"] else 0, u["id"])
            if b["disabled"]:
                db.run("DELETE FROM sessions WHERE user_id=?", u["id"])
            db.event("user_disable" if b["disabled"] else "user_enable", admin["id"], None, login=u["login"])
        for k in ("name", "email"):
            if k in b:
                db.run(f"UPDATE users SET {k}=? WHERE id=?", (b[k] or "").strip() or (u["login"] if k == "name" else None), u["id"])
        res: dict[str, Any] = {}
        if b.get("password"):
            auth.validate_password(b["password"])
            db.run("UPDATE users SET pw=? WHERE id=?", auth.hash_pw(b["password"]), u["id"])
        if b.get("reset"):
            res["invite_url"] = f"{srv.base_url(request)}/invite/{auth.new_invite(db, u['id'], admin['id'])}"
        res["user"] = srv.user_json(db.one("SELECT * FROM users WHERE id=?", u["id"]), True)
        return res

    @api
    async def user_get(request: Request):
        me_ = need_user(request)
        u = db.one("SELECT * FROM users WHERE login=?", request.path_params["login"])
        if not u:
            raise ApiError("Нет такого пользователя", 404)
        projects = db.all("SELECT p.slug, p.name, count(*) n, max(e.ts) last FROM events e JOIN projects p "
                          "ON p.id=e.project_id WHERE e.user_id=? GROUP BY p.id ORDER BY last DESC LIMIT 12", u["id"])
        days = {}
        for r in db.all("SELECT ts, kind, data FROM events WHERE user_id=? AND ts>? AND kind IN "
                        "('push','merge','merge_request','project_create','comment')", u["id"], _now() - 371 * 86400):
            day = time.strftime("%Y-%m-%d", time.localtime(r["ts"]))
            n = json.loads(r["data"]).get("count", 1) if r["kind"] == "push" else 1
            days[day] = days.get(day, 0) + n
        return {"user": srv.user_json(u, me_["role"] == "admin" or me_["id"] == u["id"]),
                "projects": projects, "calendar": days, "last_seen": u["last_seen"]}

    # -------------------------------------------------------- projects ----
    @api
    async def projects_list(request: Request):
        u = need_user(request)
        rows = db.all("SELECT * FROM projects ORDER BY archived, COALESCE(last_push, created) DESC")
        mine = {r["project_id"] for r in db.all("SELECT project_id FROM members WHERE user_id=?", u["id"])}
        mine |= {r["project_id"] for r in db.all("SELECT DISTINCT project_id FROM events WHERE user_id=? "
                                                 "AND project_id IS NOT NULL", u["id"])}
        res = []
        for p in rows:
            d = srv.project_json(p, u)
            d["mine"] = p["id"] in mine
            d["contributors"] = [srv.user_json(x) for x in db.all(
                "SELECT u.* FROM users u JOIN (SELECT user_id, max(ts) t FROM events WHERE project_id=? AND kind IN "
                "('push','merge','project_create') GROUP BY user_id) e ON e.user_id=u.id ORDER BY e.t DESC LIMIT 5",
                p["id"])]
            res.append(d)
        return {"projects": res}

    @api
    async def projects_create(request: Request):
        u = need_user(request)
        if u["role"] != "admin" and not db.setting("members_create_projects", True):
            raise ApiError("Проекты создаёт администратор", 403)
        b = await body(request)
        p = srv.create_project(u, b.get("slug", ""), b.get("name", ""), (b.get("description") or "").strip(),
                               b.get("template") or "empty", b.get("code"))
        for login_ in b.get("members") or []:
            m = db.one("SELECT id FROM users WHERE login=?", login_)
            if m:
                db.run("INSERT OR IGNORE INTO members(project_id, user_id, role, added) VALUES(?,?,?,?)",
                       p["id"], m["id"], "write", _now())
        return {"project": srv.project_json(p, u), "clone_url": f"{srv.base_url(request)}/git/{p['slug']}.git"}

    @api
    async def project_get(request: Request):
        p, u, role = get_project(request)
        d = srv.project_json(p, u, detail=True)
        d["clone_url"] = f"{srv.base_url(request)}/git/{p['slug']}.git"
        return {"project": d}

    @api
    async def project_update(request: Request):
        p, u, role = get_project(request, "admin")
        if request.method == "DELETE":
            b = await body(request)
            if b.get("confirm") != p["slug"]:
                raise ApiError("Для удаления введите адрес проекта")
            db.run("DELETE FROM projects WHERE id=?", p["id"])
            shutil.rmtree(srv.repo_path(p["slug"]), ignore_errors=True)
            srv.builder.drop_project(p["slug"])
            db.event("project_delete", u["id"], None, slug=p["slug"], name=p["name"])
            return {"ok": True}
        b = await body(request)
        changes = {}
        for k in ("name", "description"):
            if k in b and (b[k] or "").strip() != (p[k] or ""):
                changes[k] = (b[k] or "").strip()
        for k in ("archived", "open_write", "protect_main"):
            if k in b and bool(b[k]) != bool(p[k]):
                changes[k] = 1 if b[k] else 0
        if "default_branch" in b:
            repo = srv.repo(p["slug"])
            if not repo.resolve(f"refs/heads/{b['default_branch']}"):
                raise ApiError("Нет такой ветки")
            repo.git("symbolic-ref", "HEAD", f"refs/heads/{b['default_branch']}")
        for k, v in changes.items():
            db.run(f"UPDATE projects SET {k}=? WHERE id=?", v, p["id"])
        if changes or "default_branch" in b:
            db.event("project_update", u["id"], p["id"], changes=list(changes) + (["default_branch"] if "default_branch" in b else []))
        return {"project": srv.project_json(db.one("SELECT * FROM projects WHERE id=?", p["id"]), u, True)}

    @api
    async def members(request: Request):
        p, u, role = get_project(request, "read" if request.method == "GET" else "admin")
        if request.method == "POST":
            b = await body(request)
            m = db.one("SELECT * FROM users WHERE login=?", b.get("login", ""))
            if not m:
                raise ApiError("Нет такого пользователя", 404)
            r = b.get("role") if b.get("role") in ("read", "write", "admin") else "write"
            db.run("INSERT INTO members(project_id, user_id, role, added) VALUES(?,?,?,?) ON CONFLICT(project_id, user_id) "
                   "DO UPDATE SET role=excluded.role", p["id"], m["id"], r, _now())
            db.event("member_add", u["id"], p["id"], login=m["login"], name=m["name"], role=r)
        elif request.method == "DELETE":
            m = db.one("SELECT * FROM users WHERE login=?", request.path_params["login"])
            if m:
                db.run("DELETE FROM members WHERE project_id=? AND user_id=?", p["id"], m["id"])
                db.event("member_remove", u["id"], p["id"], login=m["login"], name=m["name"])
        return {"members": srv.project_json(db.one("SELECT * FROM projects WHERE id=?", p["id"]), u, True)["members"]}

    # ---------------------------------------------------------- history ----
    def decorate(commits: list[dict[str, Any]]) -> list[dict[str, Any]]:
        by_email = srv.users_by_email()
        for c in commits:
            m = by_email.get((c.get("email") or "").lower())
            if m:
                c["user"] = srv.user_json(m)
        return commits

    @api
    async def graph(request: Request):
        p, u, role = get_project(request)
        repo = srv.repo(p["slug"])
        q = request.query_params
        refs = [f"refs/heads/{b}" for b in q.getlist("branch")] or None
        g = repo.graph(limit=min(int(q.get("limit", 300)), 2000), skip=int(q.get("skip", 0)), refs=refs)
        decorate(g["commits"])
        built = {}
        for c in g["commits"][:400]:
            st = srv.builder.state(p["slug"], c["sha"])
            if st != "none":
                built[c["sha"]] = st
        g["builds"] = built
        g["default_branch"] = repo.default_branch() if g["commits"] else "main"
        return g

    @api
    async def branches(request: Request):
        p, u, role = get_project(request, "read" if request.method == "GET" else "write")
        repo = srv.repo(p["slug"])
        if request.method == "DELETE":
            name = request.path_params["name"]
            if name == repo.default_branch():
                raise ApiError("Основную ветку удалить нельзя")
            sha = repo.resolve(f"refs/heads/{name}")
            if not sha:
                raise ApiError("Нет такой ветки", 404)
            repo.git("update-ref", "-d", f"refs/heads/{name}")
            db.event("branch_delete", u["id"], p["id"], branch=name, sha=sha)
            db.run("UPDATE merges SET state='closed', updated=? WHERE project_id=? AND source=? AND state='open'",
                   _now(), p["id"], name)
            return {"ok": True}
        if request.method == "POST":
            b = await body(request)
            name = check_branch_name(b.get("name", ""))
            start = resolve_ref(repo, b.get("from"))
            if repo.resolve(f"refs/heads/{name}"):
                raise ApiError("Такая ветка уже есть")
            repo.git("update-ref", f"refs/heads/{name}", start, "")
            db.event("branch_create", u["id"], p["id"], branch=name, sha=start)
            return {"ok": True}
        res = repo.branches() if repo.refs(["refs/heads"]) else []
        by_email = srv.users_by_email()
        mrs = {m["source"]: m for m in db.all("SELECT number, source, state, title FROM merges WHERE project_id=? "
                                              "AND state='open'", p["id"])}
        pres = db.all("SELECT pr.*, u.login FROM presence pr JOIN users u ON u.id=pr.user_id WHERE project_id=? AND ts>?",
                      p["id"], _now() - 15 * 60)
        users = srv.users_by_id()
        for r in res:
            m = by_email.get((r.get("email") or "").lower())
            if m:
                r["user"] = srv.user_json(m)
            if r["name"] in mrs:
                r["merge"] = mrs[r["name"]]
            r["working"] = [srv.user_json(users[x["user_id"]]) for x in pres if x["branch"] == r["name"]]
            last = db.one("SELECT user_id, ts FROM events WHERE project_id=? AND kind='push' AND "
                          "json_extract(data, '$.branch')=? ORDER BY ts DESC LIMIT 1", p["id"], r["name"])
            if last and last["user_id"] in users:
                r["pushed_by"] = srv.user_json(users[last["user_id"]])
                r["pushed_at"] = last["ts"]
            r["build"] = srv.builder.state(p["slug"], r["sha"])
        return {"branches": res, "default_branch": repo.default_branch()}

    def models_for(slug: str, sha: str, parent: str | None, project_id: int | None = None) -> dict[str, Any]:
        idx = srv.builder.index(slug, sha)
        res: dict[str, Any] = {"state": srv.builder.state(slug, sha)}
        if idx:
            res["models"] = idx["models"]
            if parent:
                pidx = srv.builder.index(slug, parent)
                if pidx:
                    res["geometry"] = compare(pidx, idx)
                elif project_id is not None:
                    # родитель ещё не выгружен — ставим в очередь, чтобы было с чем сравнить
                    srv.builder.enqueue(project_id, slug, parent)
        return res

    @api
    async def commit(request: Request):
        p, u, role = get_project(request)
        repo = srv.repo(p["slug"])
        sha = resolve_ref(repo, request.path_params["sha"])
        c = repo.commit(sha)
        decorate([c])
        parent = c["parents"][0] if c["parents"] else None
        mod = models_for(p["slug"], sha, parent, p["id"])
        known = mod.get("models")
        if not known:
            for s in [parent] if parent else []:
                idx = srv.builder.index(p["slug"], s)
                if idx:
                    known = idx["models"]
        c["affected"] = affected(known or [], [f["path"] for f in c["files"]]) if known else []
        c["models"] = mod
        c["comments"] = comments_for(p["id"], sha=sha)
        return {"commit": c}

    def comments_for(project_id: int, sha: str | None = None, merge_id: int | None = None) -> list[dict[str, Any]]:
        users = srv.users_by_id()
        rows = db.all("SELECT * FROM comments WHERE project_id=? AND " + ("sha=?" if sha else "merge_id=?") +
                      " ORDER BY ts", project_id, sha or merge_id)
        return [{"id": r["id"], "body": r["body"], "ts": r["ts"], "user": srv.user_json(users.get(r["user_id"]))}
                for r in rows]

    @api
    async def commit_comment(request: Request):
        p, u, role = get_project(request)
        repo = srv.repo(p["slug"])
        sha = resolve_ref(repo, request.path_params["sha"])
        b = await body(request)
        text = (b.get("body") or "").strip()
        if not text:
            raise ApiError("Пустой комментарий")
        db.run("INSERT INTO comments(project_id, sha, user_id, body, ts) VALUES(?,?,?,?,?)",
               p["id"], sha, u["id"], text[:5000], _now())
        db.event("comment", u["id"], p["id"], sha=sha, subject=repo.git("show", "-s", "--format=%s", sha),
                 text=text[:200])
        return {"comments": comments_for(p["id"], sha=sha)}

    @api
    async def diff(request: Request):
        p, u, role = get_project(request)
        repo = srv.repo(p["slug"])
        q = request.query_params
        b_ = resolve_ref(repo, q.get("b"))
        a_ = resolve_ref(repo, q["a"]) if q.get("a") else (repo.commit(b_)["parents"] or [None])[0]
        return {"diff": repo.file_diff(a_, b_, q["path"])}

    @api
    async def compare_view(request: Request):
        p, u, role = get_project(request)
        repo = srv.repo(p["slug"])
        q = request.query_params
        base = resolve_ref(repo, q.get("base"))
        head = resolve_ref(repo, q.get("head"))
        mb = repo.merge_base(base, head) or base
        commits = decorate(repo.commits_between(base, head))
        files = repo.changed_files(mb, head)
        mod = models_for(p["slug"], head, mb, p["id"])
        known = mod.get("models")
        return {"base": base, "head": head, "merge_base": mb, "commits": commits, "files": files,
                "behind": repo.ahead_behind(base, head)[0],
                "affected": affected(known or [], [f["path"] for f in files]) if known else [], "models": mod}

    @api
    async def tree(request: Request):
        p, u, role = get_project(request)
        repo = srv.repo(p["slug"])
        sha = resolve_ref(repo, request.query_params.get("ref"))
        path = request.query_params.get("path", "").strip("/")
        entries = repo.tree(sha, path)
        for e in entries[:200]:
            lc = repo.last_commit_for(sha, e["path"])
            if lc:
                e["last"] = lc
        decorate([e["last"] for e in entries if "last" in e])
        readme = None
        for e in entries:
            if e["type"] == "blob" and e["name"].lower() in ("readme.md", "readme.txt", "readme"):
                readme = (repo.blob(sha, e["path"]) or b"").decode("utf-8", "replace")[:100000]
        return {"sha": sha, "path": path, "entries": entries, "readme": readme}

    async def raw(request: Request):
        try:
            p, u, role = get_project(request)
        except ApiError as e:
            return j({"error": str(e)}, e.status)
        repo = srv.repo(p["slug"])
        sha = resolve_ref(repo, request.query_params.get("ref"))
        path = request.query_params.get("path", "")
        data = repo.blob(sha, path)
        if data is None:
            return j({"error": "Нет файла"}, 404)
        name = Path(path).name
        if request.query_params.get("download"):
            return Response(data, media_type="application/octet-stream",
                            headers={"Content-Disposition": _disp(name)})
        text = b"\0" not in data[:8000]
        return Response(data, media_type="text/plain; charset=utf-8" if text else "application/octet-stream")

    @api
    async def file_log(request: Request):
        p, u, role = get_project(request)
        repo = srv.repo(p["slug"])
        q = request.query_params
        sha = resolve_ref(repo, q.get("ref"))
        return {"log": decorate(repo.log(sha, q.get("path") or None, limit=int(q.get("limit", 50))))}

    async def archive(request: Request):
        try:
            p, u, role = get_project(request)
        except ApiError as e:
            return j({"error": str(e)}, e.status)
        repo = srv.repo(p["slug"])
        ref = request.query_params.get("ref") or repo.default_branch()
        sha = resolve_ref(repo, ref)
        data = repo.archive(sha, "zip", prefix=p["slug"])
        name = f"{p['slug']}-{re.sub(r'[^A-Za-z0-9._-]+', '-', ref)}-{sha[:7]}.zip"
        db.event("download", u["id"], p["id"], ref=ref, sha=sha, what="zip")
        return Response(data, media_type="application/zip", headers={"Content-Disposition": _disp(name)})

    # ----------------------------------------------------------- models ----
    @api
    async def models(request: Request):
        p, u, role = get_project(request)
        repo = srv.repo(p["slug"])
        if repo.is_empty():
            return {"sha": None, "state": "empty", "models": []}
        sha = resolve_ref(repo, request.query_params.get("ref"))
        if request.method == "POST" or request.query_params.get("build"):
            srv.builder.enqueue(p["id"], p["slug"], sha)
        res = models_for(p["slug"], sha, None)
        if res["state"] == "none":
            res["state"] = srv.builder.enqueue(p["id"], p["slug"], sha)
        b = db.one("SELECT * FROM builds WHERE project_id=? AND sha=?", p["id"], sha)
        if b and b["status"] == "failed":
            res["state"], res["error"] = "failed", b["error"]
        res["sha"] = sha
        if res.get("models") is None:
            # пока выгружается — показать модели последней готовой версии этой ветки
            for c in repo.log(sha, limit=30)[1:]:
                idx = srv.builder.index(p["slug"], c["sha"])
                if idx:
                    res["fallback"] = {"sha": c["sha"], "models": idx["models"]}
                    break
        return res

    async def model_file(request: Request):
        try:
            p, u, role = get_project(request)
        except ApiError as e:
            return j({"error": str(e)}, e.status)
        repo = srv.repo(p["slug"])
        sha = resolve_ref(repo, request.path_params["sha"])
        model_id = request.query_params.get("model", "")
        fmt = request.query_params.get("fmt", "step")
        import asyncio
        path = await asyncio.get_running_loop().run_in_executor(None, srv.builder.model_file, p["slug"], sha,
                                                                model_id, fmt)
        if not path or not path.exists():
            return j({"error": "Файл ещё не готов или модель не строится"}, 404)
        if fmt == "glb" or request.query_params.get("inline"):
            return FileResponse(path, media_type="model/gltf-binary" if fmt == "glb" else None,
                                headers={"Cache-Control": "private, max-age=31536000, immutable"})
        idx = srv.builder.index(p["slug"], sha) or {"models": []}
        m = next((x for x in idx["models"] if x["id"] == model_id), {"name": model_id})
        ext = path.suffix
        nice = re.sub(r'[\\/:*?"<>|]+', "_", f"{m.get('number') or ''} {m['name']}".strip())
        nice = f"{nice} ({p['slug']} {sha[:7]}){ext}"
        db.event("download", u["id"], p["id"], sha=sha, model=model_id, name=m["name"], fmt=fmt)
        return FileResponse(path, headers={"Content-Disposition": _disp(nice)})

    # ---------------------------------------------------------- merges ----
    def merge_json(m: dict[str, Any], users: dict[int, Any]) -> dict[str, Any]:
        return {"number": m["number"], "title": m["title"], "body": m["body"] or "", "source": m["source"],
                "target": m["target"], "state": m["state"], "created": m["created"], "updated": m["updated"],
                "author": srv.user_json(users.get(m["author_id"])),
                "merged_by": srv.user_json(users.get(m["merged_by"])), "merged_at": m["merged_at"],
                "merge_sha": m["merge_sha"]}

    @api
    async def merges(request: Request):
        p, u, role = get_project(request, "read" if request.method == "GET" else "write")
        users = srv.users_by_id()
        if request.method == "POST":
            b = await body(request)
            repo = srv.repo(p["slug"])
            src, dst = b.get("source", ""), b.get("target") or repo.default_branch()
            if not repo.resolve(f"refs/heads/{src}"):
                raise ApiError("Ветка не найдена на сервере — сначала отправьте её")
            if src == dst:
                raise ApiError("Выберите другую ветку")
            if db.one("SELECT number FROM merges WHERE project_id=? AND source=? AND target=? AND state='open'",
                      p["id"], src, dst):
                raise ApiError("Для этой ветки уже открыт запрос")
            n = (db.one("SELECT max(number) n FROM merges WHERE project_id=?", p["id"])["n"] or 0) + 1
            title = (b.get("title") or "").strip() or f"Слить «{src}» в «{dst}»"
            db.run("INSERT INTO merges(project_id, number, title, body, source, target, author_id, created, updated) "
                   "VALUES(?,?,?,?,?,?,?,?,?)", p["id"], n, title, (b.get("body") or "").strip(), src, dst, u["id"],
                   _now(), _now())
            db.event("merge_request", u["id"], p["id"], number=n, title=title, source=src, target=dst)
            return {"merge": merge_json(db.one("SELECT * FROM merges WHERE project_id=? AND number=?", p["id"], n), users)}
        st = request.query_params.get("state", "open")
        rows = db.all("SELECT * FROM merges WHERE project_id=? " + ("" if st == "all" else "AND state=? ") +
                      "ORDER BY number DESC", *([p["id"]] if st == "all" else [p["id"], st]))
        counts = {r["state"]: r["n"] for r in db.all("SELECT state, count(*) n FROM merges WHERE project_id=? "
                                                    "GROUP BY state", p["id"])}
        return {"merges": [merge_json(r, users) for r in rows], "counts": counts}

    def mergeability(repo: Repo, src: str, dst: str) -> dict[str, Any]:
        a, b = repo.resolve(f"refs/heads/{dst}"), repo.resolve(f"refs/heads/{src}")
        if not a or not b:
            return {"ok": False, "reason": "ветка удалена"}
        ahead, behind = repo.ahead_behind(b, a)
        if ahead == 0:
            return {"ok": False, "reason": "нечего сливать: всё уже в целевой ветке", "up_to_date": True}
        proc = repo.run("merge-tree", "--write-tree", "--name-only", "--no-messages", a, b, check=False)
        out = proc.stdout.decode().split("\n")
        if proc.returncode == 0:
            return {"ok": True, "tree": out[0], "ahead": ahead, "behind": behind}
        files = [x for x in out[1:] if x]
        return {"ok": False, "conflicts": files, "ahead": ahead, "behind": behind,
                "reason": "конфликт: одни и те же файлы изменены в обеих ветках"}

    @api
    async def merge_get(request: Request):
        p, u, role = get_project(request, "read" if request.method == "GET" else "write")
        m = db.one("SELECT * FROM merges WHERE project_id=? AND number=?", p["id"], int(request.path_params["n"]))
        if not m:
            raise ApiError("Нет такого запроса", 404)
        users = srv.users_by_id()
        repo = srv.repo(p["slug"])
        if request.method == "PATCH":
            b = await body(request)
            if u["id"] != m["author_id"] and not auth.can(role, "admin") and role != "write":
                raise ApiError("Нет прав", 403)
            for k in ("title", "body"):
                if k in b:
                    db.run(f"UPDATE merges SET {k}=?, updated=? WHERE id=?", (b[k] or "").strip(), _now(), m["id"])
            if b.get("state") in ("open", "closed") and m["state"] != "merged" and b["state"] != m["state"]:
                db.run("UPDATE merges SET state=?, updated=? WHERE id=?", b["state"], _now(), m["id"])
                db.event("merge_close" if b["state"] == "closed" else "merge_reopen", u["id"], p["id"],
                         number=m["number"], title=m["title"])
            m = db.one("SELECT * FROM merges WHERE id=?", m["id"])
        d = merge_json(m, users)
        if m["state"] == "open":
            d["mergeable"] = mergeability(repo, m["source"], m["target"])
            base = repo.resolve(f"refs/heads/{m['target']}")
            head = repo.resolve(f"refs/heads/{m['source']}")
        else:
            head = m["merge_sha"] and repo.resolve(f"{m['merge_sha']}^2")
            base = m["merge_sha"] and repo.resolve(f"{m['merge_sha']}^1")
        if base and head:
            mb = repo.merge_base(base, head) or base
            d["commits"] = decorate(repo.commits_between(mb, head))
            d["files"] = repo.changed_files(mb, head)
            mod = models_for(p["slug"], head, mb, p["id"])
            known = mod.get("models") or (srv.builder.index(p["slug"], mb) or {}).get("models")
            d["affected"] = affected(known or [], [f["path"] for f in d["files"]]) if known else []
            d["models"] = mod
            d["base_sha"], d["head_sha"] = mb, head
        d["comments"] = comments_for(p["id"], merge_id=m["id"])
        return {"merge": d}

    @api
    async def merge_do(request: Request):
        p, u, role = get_project(request, "write")
        m = db.one("SELECT * FROM merges WHERE project_id=? AND number=?", p["id"], int(request.path_params["n"]))
        if not m or m["state"] != "open":
            raise ApiError("Запрос закрыт или не найден", 404)
        repo = srv.repo(p["slug"])
        b = await body(request)
        chk = mergeability(repo, m["source"], m["target"])
        if not chk["ok"]:
            raise ApiError("Слить нельзя: " + chk["reason"], 409, conflicts=chk.get("conflicts", []))
        target_sha = repo.resolve(f"refs/heads/{m['target']}")
        source_sha = repo.resolve(f"refs/heads/{m['source']}")
        email = u["email"] or f"{u['login']}@cadv"
        env = {"GIT_AUTHOR_NAME": u["name"], "GIT_AUTHOR_EMAIL": email, "GIT_COMMITTER_NAME": u["name"],
               "GIT_COMMITTER_EMAIL": email}
        msg = f"Слияние запроса #{m['number']}: {m['title']}\n\nВетка «{m['source']}» → «{m['target']}»"
        new = repo.git("commit-tree", chk["tree"], "-p", target_sha, "-p", source_sha, "-m", msg, env=env)
        repo.git("update-ref", f"refs/heads/{m['target']}", new, target_sha)
        db.run("UPDATE merges SET state='merged', merged_by=?, merged_at=?, merge_sha=?, updated=? WHERE id=?",
               u["id"], _now(), new, _now(), m["id"])
        db.event("merge", u["id"], p["id"], number=m["number"], title=m["title"], source=m["source"],
                 target=m["target"], sha=new, count=chk.get("ahead", 0))
        db.run("UPDATE projects SET last_push=? WHERE id=?", _now(), p["id"])
        if b.get("delete_branch"):
            repo.git("update-ref", "-d", f"refs/heads/{m['source']}", source_sha, check=False)
            db.event("branch_delete", u["id"], p["id"], branch=m["source"], sha=source_sha)
        srv.builder.enqueue(p["id"], p["slug"], new)
        return {"ok": True, "sha": new}

    @api
    async def merge_comment(request: Request):
        p, u, role = get_project(request)
        m = db.one("SELECT * FROM merges WHERE project_id=? AND number=?", p["id"], int(request.path_params["n"]))
        if not m:
            raise ApiError("Нет такого запроса", 404)
        b = await body(request)
        text = (b.get("body") or "").strip()
        if not text:
            raise ApiError("Пустой комментарий")
        db.run("INSERT INTO comments(merge_id, project_id, user_id, body, ts) VALUES(?,?,?,?,?)",
               m["id"], p["id"], u["id"], text[:5000], _now())
        db.run("UPDATE merges SET updated=? WHERE id=?", _now(), m["id"])
        db.event("comment", u["id"], p["id"], number=m["number"], title=m["title"], text=text[:200])
        return {"comments": comments_for(p["id"], merge_id=m["id"])}

    # -------------------------------------------------------- activity ----
    @api
    async def activity(request: Request):
        need_user(request)
        q = request.query_params
        where, args = ["1=1"], []
        if q.get("project"):
            p = db.one("SELECT * FROM projects WHERE slug=?", q["project"])
            if not p:
                raise ApiError("Нет такого проекта", 404)
            where.append("e.project_id=?")
            args.append(p["id"])
        if q.get("user"):
            x = db.one("SELECT id FROM users WHERE login=?", q["user"])
            where.append("e.user_id=?")
            args.append(x["id"] if x else -1)
        if q.get("kind"):
            kinds = q["kind"].split(",")
            where.append(f"e.kind IN ({','.join('?' * len(kinds))})")
            args += kinds
        elif not q.get("all"):
            where.append("e.kind NOT IN ('download','client_login')")
        if q.get("before"):
            where.append("e.id<?")
            args.append(int(q["before"]))
        limit = min(int(q.get("limit", 50)), 300)
        rows = db.all(f"SELECT e.* FROM events e WHERE {' AND '.join(where)} ORDER BY e.id DESC LIMIT ?", *args, limit)
        users = srv.users_by_id()
        projects = {p["id"]: p for p in db.all("SELECT * FROM projects")}
        return {"events": [srv.event_json(e, users, projects) for e in rows], "has_more": len(rows) == limit}

    @api
    async def presence(request: Request):
        u = need_user(request)
        if request.method == "POST":
            b = await body(request)
            p = db.one("SELECT * FROM projects WHERE slug=?", (b.get("project") or "").lower())
            if not p:
                return {"ok": False}
            db.run("INSERT INTO presence(user_id, project_id, branch, dirty, head, ts) VALUES(?,?,?,?,?,?) "
                   "ON CONFLICT(user_id, project_id) DO UPDATE SET branch=excluded.branch, dirty=excluded.dirty, "
                   "head=excluded.head, ts=excluded.ts", u["id"], p["id"], b.get("branch"), int(b.get("dirty") or 0),
                   b.get("head"), _now())
            return {"ok": True}
        p, u, role = get_project(request)
        users = srv.users_by_id()
        rows = db.all("SELECT * FROM presence WHERE project_id=? AND ts>? ORDER BY ts DESC", p["id"], _now() - 15 * 60)
        return {"presence": [{"user": srv.user_json(users.get(r["user_id"])), "branch": r["branch"],
                              "dirty": r["dirty"], "head": r["head"], "ts": r["ts"]} for r in rows]}

    @api
    async def stats(request: Request):
        need_admin(request)
        day = _now() - 86400
        week = _now() - 7 * 86400
        size = sum(f.stat().st_size for f in srv.repos_dir.rglob("*") if f.is_file())
        cache = sum(f.stat().st_size for f in (srv.data / "cache").rglob("*") if f.is_file()) \
            if (srv.data / "cache").exists() else 0
        return {
            "users": db.one("SELECT count(*) n FROM users WHERE disabled=0")["n"],
            "projects": db.one("SELECT count(*) n FROM projects WHERE archived=0")["n"],
            "active_today": db.one("SELECT count(DISTINCT user_id) n FROM events WHERE ts>?", day)["n"],
            "pushes_week": db.one("SELECT count(*) n FROM events WHERE kind='push' AND ts>?", week)["n"],
            "storage": size, "cache": cache,
            "builds": db.all("SELECT b.*, p.slug FROM builds b JOIN projects p ON p.id=b.project_id "
                             "ORDER BY COALESCE(b.finished, b.started, b.queued) DESC LIMIT 15"),
            "version": __version__,
        }

    @api
    async def settings(request: Request):
        if request.method == "GET":
            need_user(request)
            return company()
        u = need_admin(request)
        b = await body(request)
        if b.get("name"):
            db.set_setting("company", b["name"].strip()[:60])
        if b.get("accent") and re.fullmatch(r"#[0-9a-fA-F]{6}", b["accent"]):
            db.set_setting("accent", b["accent"])
        if "allow_create" in b:
            db.set_setting("members_create_projects", bool(b["allow_create"]))
        db.event("settings", u["id"], None)
        return company()

    # ---------------------------------------------------- installation ----
    def wheel() -> Path | None:
        if srv.dist.exists():
            ws = sorted(srv.dist.glob("cadv-*.whl"))
            if ws:
                return ws[-1]
        return None

    def install_source(request: Request) -> str:
        w = wheel()
        if w:
            return f"cadv @ {srv.base_url(request)}/download/{w.name}"
        return os.environ.get("CADV_CLIENT_SOURCE", "git+https://github.com/MainAlexStark/cadv")

    async def install_sh(request: Request):
        from .templates import INSTALL_SH
        txt = INSTALL_SH.replace("@SERVER@", srv.base_url(request)).replace("@SOURCE@", install_source(request))
        return PlainTextResponse(txt, media_type="text/x-shellscript")

    async def install_ps1(request: Request):
        from .templates import INSTALL_PS1
        txt = INSTALL_PS1.replace("@SERVER@", srv.base_url(request)).replace("@SOURCE@", install_source(request))
        return PlainTextResponse(txt)

    # Программа cadv для двойного щелчка (app/launcher.py): собирается в GitHub Actions,
    # образ сервера кладёт её в CADV_DIST/app при сборке; если там пусто — отдаём с GitHub.
    APP_FILES = {"windows": "cadv-setup-windows.exe", "macos": "cadv-macos.dmg"}
    APP_RELEASE = os.environ.get("CADV_APP_RELEASE",
                                 "https://github.com/MainAlexStark/cadv/releases/download/app-latest")

    async def client_info(request: Request):
        """Что ставит программа cadv: она сверяет key с установленным и обновляется сама."""
        w = wheel()
        return JSONResponse({"version": __version__, "source": install_source(request),
                             "key": w.name if w else f"{__version__}:{install_source(request)}"})

    async def app_download(request: Request):
        name = APP_FILES.get(request.path_params["os"])
        if not name:
            return PlainTextResponse("Нет такой программы", 404)
        local = srv.dist / "app" / name
        if local.exists():
            return FileResponse(local, media_type="application/octet-stream", filename=name)
        return RedirectResponse(f"{APP_RELEASE}/{name}", 302)

    async def download(request: Request):
        w = wheel()
        name = request.path_params["name"]
        if not w or w.name != name:
            return PlainTextResponse("Нет файла", 404)
        return FileResponse(w, media_type="application/octet-stream")

    async def git_route(request: Request):
        return await githttp.handle(request, srv)

    async def spa(request: Request):
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})

    async def qr_part(request: Request):
        """Старые QR на деталях (/p/<код>/<деталь>/<ревизия>.html) → страница модели."""
        slug, part = request.path_params["slug"], request.path_params["part"]
        return RedirectResponse(f"/p/{slug}/models?model={part}", 302)

    async def health(request: Request):
        return PlainTextResponse("ok")

    routes = [
        Route("/healthz", health),
        Route("/api/meta", meta),
        Route("/api/setup", setup, methods=["POST"]),
        Route("/api/login", login, methods=["POST"]),
        Route("/api/logout", logout, methods=["POST"]),
        Route("/api/token", token, methods=["POST"]),
        Route("/api/invite/{token}", invite_get),
        Route("/api/invite/{token}", invite_accept, methods=["POST"]),
        Route("/api/me", me),
        Route("/api/me", me_update, methods=["PATCH"]),
        Route("/api/me/tokens", me_tokens),
        Route("/api/me/tokens/{id:int}", me_tokens, methods=["DELETE"]),
        Route("/api/users", users_list),
        Route("/api/users", users_create, methods=["POST"]),
        Route("/api/users/{login}", user_get),
        Route("/api/users/{login}", user_update, methods=["PATCH"]),
        Route("/api/projects", projects_list),
        Route("/api/projects", projects_create, methods=["POST"]),
        Route("/api/projects/{slug}", project_get),
        Route("/api/projects/{slug}", project_update, methods=["PATCH", "DELETE"]),
        Route("/api/projects/{slug}/members", members, methods=["GET", "POST"]),
        Route("/api/projects/{slug}/members/{login}", members, methods=["DELETE"]),
        Route("/api/projects/{slug}/graph", graph),
        Route("/api/projects/{slug}/branches", branches, methods=["GET", "POST"]),
        Route("/api/projects/{slug}/branches/{name:path}", branches, methods=["DELETE"]),
        Route("/api/projects/{slug}/commits/{sha}", commit),
        Route("/api/projects/{slug}/commits/{sha}/comments", commit_comment, methods=["POST"]),
        Route("/api/projects/{slug}/diff", diff),
        Route("/api/projects/{slug}/compare", compare_view),
        Route("/api/projects/{slug}/tree", tree),
        Route("/api/projects/{slug}/raw", raw),
        Route("/api/projects/{slug}/log", file_log),
        Route("/api/projects/{slug}/archive", archive),
        Route("/api/projects/{slug}/models", models, methods=["GET", "POST"]),
        Route("/api/projects/{slug}/models/{sha}/file", model_file),
        Route("/api/projects/{slug}/merges", merges, methods=["GET", "POST"]),
        Route("/api/projects/{slug}/merges/{n:int}", merge_get, methods=["GET", "PATCH"]),
        Route("/api/projects/{slug}/merges/{n:int}/merge", merge_do, methods=["POST"]),
        Route("/api/projects/{slug}/merges/{n:int}/comments", merge_comment, methods=["POST"]),
        Route("/api/projects/{slug}/presence", presence),
        Route("/api/presence", presence, methods=["POST"]),
        Route("/api/activity", activity),
        Route("/api/stats", stats),
        Route("/api/settings", settings, methods=["GET", "PATCH"]),
        Route("/install.sh", install_sh),
        Route("/install.ps1", install_ps1),
        Route("/download/{name}", download),
        Route("/api/client", client_info),
        Route("/app/{os}", app_download),
        Route("/git/{slug}.git/{rest:path}", git_route, methods=["GET", "POST"]),
        Route("/p/{slug}/{part}/{rev}.html", qr_part),
        Mount("/static", StaticFiles(directory=str(WEB))),
        Route("/{path:path}", spa),
    ]
    app = Starlette(routes=routes)
    app.state.server = srv
    return app


def _disp(name: str) -> str:
    from urllib.parse import quote
    ascii_name = re.sub(r"[^A-Za-z0-9._()-]+", "_", name)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"


def serve(data: str, host: str = "0.0.0.0", port: int = 8000, url: str | None = None) -> None:
    import uvicorn
    app = create_app(Path(data), url)
    print(f"cadv {__version__}: сервер на http://{host}:{port} (данные: {data})", flush=True)
    uvicorn.run(app, host=host, port=port, proxy_headers=True, forwarded_allow_ips="*", log_level="warning")


__all__ = ["create_app", "serve", "Server", "secrets"]

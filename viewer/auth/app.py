"""Учётные записи сайта cadv: вход, приглашения, управление пользователями.

Без зависимостей (только stdlib), чтобы контейнер был python:3.12-alpine
и ничего не скачивал при старте. Caddy просмотрщика спрашивает /check перед
каждой страницей (forward_auth): 200 — показать, 302 — на страницу входа.

    python app.py serve                 сервер (порт 8090)
    python app.py invite ИМЯ [--admin]  ссылка-приглашение (печатает CADV_INVITE=…)
    python app.py users                 список пользователей

Хранилище — /data/users.json; пароли — PBKDF2-SHA256, сессии — подписанная
кука на год: QR сканируют в цеху телефоном, и входить каждый раз никто не будет.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

DATA = Path(os.environ.get("CADV_DATA", "/data"))
PUBLIC_URL = os.environ.get("CADV_VIEWER_PUBLIC_URL", "").rstrip("/")
OWNER = os.environ.get("CADV_VIEWER_OWNER", "admin")
OWNER_PASSWORD = os.environ.get("CADV_VIEWER_OWNER_PASSWORD", "")
# Открытый сайт без входа (true): для публичных проектов; управление пользователями остаётся.
OPEN = os.environ.get("CADV_VIEWER_OPEN", "").lower() in ("1", "true", "yes")
COOKIE = "cadv_session"
SESSION_DAYS = 365
INVITE_DAYS = 7
_lock = threading.Lock()


# ── хранилище ──────────────────────────────────────────────────────────

def _load() -> dict:
    try:
        return json.loads((DATA / "users.json").read_text("utf-8"))
    except FileNotFoundError:
        return {"users": {}, "invites": {}}


def _save(db: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = DATA / "users.json.tmp"
    tmp.write_text(json.dumps(db, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(DATA / "users.json")  # атомарно: оборванная запись не теряет всех пользователей


def _secret() -> bytes:
    path = DATA / "secret"
    if not path.exists():
        DATA.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_hex(32))
        path.chmod(0o600)
    return path.read_text().strip().encode()


def hash_password(pw: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 200_000)
    return f"pbkdf2${salt}${dk.hex()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        _, salt, _ = stored.split("$")
    except ValueError:
        return False
    return hmac.compare_digest(hash_password(pw, salt), stored)


def ensure_owner() -> None:
    """Владелец из окружения (пароль открытым текстом, хэш считаем сами — как у MCP-серверов).
    Уже существующего владельца не трогаем: пароль, сменённый на сайте, не откатывается."""
    if not OWNER_PASSWORD:
        return
    with _lock:
        db = _load()
        if OWNER not in db["users"]:
            db["users"][OWNER] = {"hash": hash_password(OWNER_PASSWORD), "admin": True, "created": int(time.time())}
            _save(db)


def make_invite(name: str, admin: bool = False) -> str:
    name = name.strip()
    if not name or len(name) > 40 or any(c in name for c in "<>\"'&/\\ "):
        raise ValueError("имя: до 40 символов, без пробелов и знаков <>\"'&/\\")
    token = secrets.token_urlsafe(18)
    with _lock:
        db = _load()
        db["invites"] = {t: v for t, v in db["invites"].items() if v["expires"] > time.time()}
        db["invites"][token] = {"name": name, "admin": admin, "expires": time.time() + INVITE_DAYS * 86400}
        _save(db)
    return f"{PUBLIC_URL}/invite/{token}"


# ── сессии ─────────────────────────────────────────────────────────────

def _sign(payload: str) -> str:
    return hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()


def make_session(name: str) -> str:
    payload = f"{name}|{int(time.time()) + SESSION_DAYS * 86400}"
    return f"{payload}|{_sign(payload)}"


def session_user(cookie_header: str | None) -> dict | None:
    if not cookie_header:
        return None
    for part in cookie_header.split(";"):
        k, _, v = part.strip().partition("=")
        if k != COOKIE:
            continue
        try:
            name, exp, sig = v.split("|")
        except ValueError:
            return None
        if not hmac.compare_digest(_sign(f"{name}|{exp}"), sig) or int(exp) < time.time():
            return None
        user = _load()["users"].get(name)  # удалённый пользователь выходит сразу
        return {"name": name, **user} if user else None
    return None


# ── страницы ───────────────────────────────────────────────────────────

CSS = """body{margin:0;font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;color:#17202c;background:#f5f6f8}
main{max-width:720px;margin:0 auto;padding:40px 20px}.card{background:#fff;border:1px solid #e4e7ec;border-radius:12px;padding:22px;margin:0 0 18px}
h1{font-size:24px;margin:0 0 18px}h2{font-size:13px;text-transform:uppercase;letter-spacing:.06em;color:#687384;margin:0 0 12px}
input{font:inherit;padding:9px 12px;border:1px solid #d5d9df;border-radius:8px;width:100%;margin:0 0 12px;box-sizing:border-box}
button,.btn{font:inherit;padding:9px 16px;border:0;border-radius:8px;background:#17202c;color:#fff;cursor:pointer;text-decoration:none}
button.link{background:none;color:#b3261e;padding:0}table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:8px;border-bottom:1px solid #e4e7ec}
th{font-size:12px;color:#687384;text-transform:uppercase}.err{color:#b3261e}.mut{color:#687384}a{color:#2456d3}
.copy{display:flex;gap:8px}.copy input{margin:0}label{display:flex;gap:8px;align-items:center;margin:0 0 12px}label input{width:auto;margin:0}"""


def page(title: str, body: str) -> bytes:
    return (f"<!DOCTYPE html><html lang=ru><head><meta charset=utf-8><meta name=viewport "
            f"content='width=device-width,initial-scale=1'><title>{html.escape(title)}</title><style>{CSS}</style>"
            f"</head><body><main>{body}</main></body></html>").encode()


def e(x) -> str:
    return html.escape(str(x))


class Handler(BaseHTTPRequestHandler):
    server_version = "cadv-auth"

    def log_message(self, fmt, *args):  # в docker logs, без паролей из тела
        sys.stderr.write(f"{self.address_string()} {fmt % args}\n")

    def send(self, code: int, body: bytes = b"", headers: dict | None = None) -> None:
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        if body:
            self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def redirect(self, to: str, cookie: str | None = None) -> None:
        h = {"Location": to}
        if cookie is not None:
            h["Set-Cookie"] = cookie
        self.send(302, headers=h)

    def form(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return {k: v[0] for k, v in parse_qs(self.rfile.read(min(n, 10000)).decode()).items()}

    def cookie_for(self, name: str) -> str:
        return (f"{COOKIE}={make_session(name)}; Path=/; Max-Age={SESSION_DAYS * 86400}; "
                "HttpOnly; Secure; SameSite=Lax")

    def user(self) -> dict | None:
        return session_user(self.headers.get("Cookie"))

    # GET
    def do_GET(self):  # noqa: N802
        path = urlsplit(self.path).path
        q = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
        if path == "/check":
            u = self.user()
            if u or OPEN:
                return self.send(200, headers={"X-Cadv-User": u["name"] if u else ""})
            nxt = self.headers.get("X-Forwarded-Uri") or "/"
            return self.redirect("/login?next=" + quote(nxt, safe=""))
        if path == "/login":
            return self.login_page(q.get("next", "/"))
        if path == "/logout":
            return self.redirect("/login", f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax")
        if path.startswith("/invite/"):
            return self.invite_page(path.rsplit("/", 1)[-1])
        if path == "/admin":
            return self.admin_page()
        self.send(404, page("Нет страницы", "<h1>Нет такой страницы</h1>"))

    def login_page(self, nxt: str, err: str = ""):
        body = ("<h1>Вход</h1><form method=post action=/login class=card>"
                f"<input type=hidden name=next value='{e(nxt)}'>"
                "<input name=name placeholder='Имя' autocomplete=username autofocus>"
                "<input name=password type=password placeholder='Пароль' autocomplete=current-password>"
                + (f"<p class=err>{e(err)}</p>" if err else "") + "<button>Войти</button></form>"
                "<p class=mut>Нет учётной записи — попросите ссылку-приглашение у администратора.</p>")
        self.send(401 if err else 200, page("Вход", body))

    def invite_page(self, token: str, err: str = ""):
        inv = _load()["invites"].get(token)
        if not inv or inv["expires"] < time.time():
            return self.send(404, page("Приглашение", "<h1>Приглашение устарело</h1>"
                                       "<p>Попросите у администратора новое.</p>"))
        body = (f"<h1>Здравствуйте, {e(inv['name'])}</h1><form method=post class=card>"
                "<p>Придумайте пароль — с ним вы будете входить на сайт.</p>"
                "<input name=password type=password placeholder='Пароль, от 8 символов' autocomplete=new-password autofocus>"
                + (f"<p class=err>{e(err)}</p>" if err else "") + "<button>Готово</button></form>")
        self.send(200, page("Приглашение", body))

    def admin_page(self, link: str = "", err: str = ""):
        u = self.user()
        if not u:
            return self.redirect("/login?next=/admin")
        if not u.get("admin"):
            return self.send(403, page("Нет доступа", "<h1>Только для администраторов</h1><p><a href=/>На главную</a></p>"))
        db = _load()
        rows = "".join(
            f"<tr><td>{e(n)}</td><td>{'администратор' if v.get('admin') else ''}</td><td>"
            + ("" if n == u["name"] else
               f"<form method=post action=/admin/reset style=display:inline><input type=hidden name=name value='{e(n)}'>"
               f"<button class=link style='color:#2456d3'>новый пароль</button></form> · "
               f"<form method=post action=/admin/delete style=display:inline><input type=hidden name=name value='{e(n)}'>"
               "<button class=link>удалить</button></form>") + "</td></tr>"
            for n, v in sorted(db["users"].items()))
        got = ""
        if link:
            got = ("<div class=card><h2>Ссылка готова — отправьте её человеку</h2><div class=copy>"
                   f"<input id=l value='{e(link)}' readonly onclick=this.select()>"
                   "<button onclick=\"navigator.clipboard.writeText(document.getElementById('l').value);"
                   "this.textContent='Скопировано'\">Копировать</button></div>"
                   f"<p class=mut>Действует {INVITE_DAYS} дней. По ней человек сам задаст пароль.</p></div>")
        body = (f"<p><a href=/>← Проекты</a> · вы вошли как {e(u['name'])} · <a href=/logout>выйти</a></p>"
                "<h1>Пользователи</h1>" + got
                + "<form method=post action=/admin/invite class=card><h2>Добавить</h2>"
                "<input name=name placeholder='Имя (латиницей или кириллицей, без пробелов)'>"
                "<label><input type=checkbox name=admin value=1> администратор — может добавлять людей</label>"
                + (f"<p class=err>{e(err)}</p>" if err else "") + "<button>Получить ссылку-приглашение</button></form>"
                f"<div class=card><table><tr><th>имя</th><th>роль</th><th></th></tr>{rows}</table></div>")
        self.send(200, page("Пользователи", body))

    # POST
    def do_POST(self):  # noqa: N802
        path = urlsplit(self.path).path
        f = self.form()
        if path == "/login":
            user = _load()["users"].get(f.get("name", ""))
            if user and check_password(f.get("password", ""), user["hash"]):
                nxt = f.get("next") or "/"
                if not nxt.startswith("/") or nxt.startswith("//"):
                    nxt = "/"  # только свой сайт: иначе ссылка входа уводила бы куда угодно
                return self.redirect(nxt, self.cookie_for(f["name"]))
            time.sleep(1)  # подбор пароля — медленно
            return self.login_page(f.get("next", "/"), "Неверное имя или пароль")
        if path.startswith("/invite/"):
            token = path.rsplit("/", 1)[-1]
            pw = f.get("password", "")
            if len(pw) < 8:
                return self.invite_page(token, "Пароль — от 8 символов")
            with _lock:
                db = _load()
                inv = db["invites"].pop(token, None)
                if not inv or inv["expires"] < time.time():
                    return self.invite_page(token)
                old = db["users"].get(inv["name"], {})
                db["users"][inv["name"]] = {"hash": hash_password(pw), "admin": inv["admin"] or old.get("admin", False),
                                            "created": old.get("created", int(time.time()))}
                _save(db)
            return self.redirect("/", self.cookie_for(inv["name"]))
        u = self.user()
        if not u or not u.get("admin"):
            return self.send(403, page("Нет доступа", "<h1>Только для администраторов</h1>"))
        if path == "/admin/invite":
            try:
                return self.admin_page(link=make_invite(f.get("name", ""), f.get("admin") == "1"))
            except ValueError as ex:
                return self.admin_page(err=str(ex))
        if path == "/admin/reset":
            user = _load()["users"].get(f.get("name", ""))
            return self.admin_page(link=make_invite(f["name"], bool(user and user.get("admin"))))
        if path == "/admin/delete" and f.get("name") != u["name"]:
            with _lock:
                db = _load()
                db["users"].pop(f.get("name", ""), None)
                _save(db)
            return self.redirect("/admin")
        self.send(404, page("Нет страницы", "<h1>Нет такой страницы</h1>"))


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "serve"
    if cmd == "serve":
        _secret()
        ensure_owner()
        ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8090"))), Handler).serve_forever()
    elif cmd == "invite":
        if len(argv) < 3:
            print("python app.py invite ИМЯ [--admin]", file=sys.stderr)
            return 2
        print(f"CADV_INVITE={make_invite(argv[2], '--admin' in argv)}")
    elif cmd == "users":
        for n, v in sorted(_load()["users"].items()):
            print(f"{n}\t{'admin' if v.get('admin') else ''}")
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

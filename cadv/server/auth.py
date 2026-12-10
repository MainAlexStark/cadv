"""Пароли, сессии, токены клиента, права на проекты."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time
from typing import Any

from .db import DB

SESSION_DAYS = 30
TOKEN_DAYS = 3650
INVITE_DAYS = 7
LOGIN_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,38}$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,38}[a-z0-9]$|^[a-z0-9]$")


class AuthError(Exception):
    def __init__(self, msg: str, status: int = 401):
        super().__init__(msg)
        self.status = status


def hash_pw(pw: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()


def check_pw(pw: str, stored: str | None) -> bool:
    if not stored or not stored.startswith("scrypt$"):
        return False
    _, salt, h = stored.split("$")
    got = hashlib.scrypt(pw.encode(), salt=base64.b64decode(salt), n=2 ** 14, r=8, p=1, dklen=32)
    return hmac.compare_digest(got, base64.b64decode(h))


def _th(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def validate_password(pw: str) -> None:
    if len(pw or "") < 8:
        raise AuthError("Пароль — не короче 8 символов", 400)


def new_session(db: DB, user_id: int, kind: str = "web", name: str | None = None) -> str:
    token = ("cadv_" if kind == "token" else "") + secrets.token_urlsafe(32)
    days = TOKEN_DAYS if kind == "token" else SESSION_DAYS
    now = int(time.time())
    db.run("INSERT INTO sessions(token, user_id, created, expires, kind, name) VALUES(?,?,?,?,?,?)",
           _th(token), user_id, now, now + days * 86400, kind, name)
    return token


def drop_session(db: DB, token: str) -> None:
    db.run("DELETE FROM sessions WHERE token=?", _th(token))


def user_by_token(db: DB, token: str) -> dict[str, Any] | None:
    if not token:
        return None
    s = db.one("SELECT * FROM sessions WHERE token=?", _th(token))
    now = int(time.time())
    if not s or s["expires"] < now:
        return None
    u = db.one("SELECT * FROM users WHERE id=? AND disabled=0", s["user_id"])
    if u and (not s["last_used"] or now - s["last_used"] > 300):
        db.run("UPDATE sessions SET last_used=? WHERE token=?", now, s["token"])
        db.run("UPDATE users SET last_seen=? WHERE id=?", now, u["id"])
    return u


def user_by_password(db: DB, login: str, pw: str) -> dict[str, Any] | None:
    u = db.one("SELECT * FROM users WHERE (login=? OR lower(email)=lower(?)) AND disabled=0", login, login)
    if u and check_pw(pw, u["pw"]):
        return u
    return None


def basic_user(db: DB, header: str) -> dict[str, Any] | None:
    """Authorization: Basic логин:пароль|токен — для git и клиента."""
    try:
        login, _, secret = base64.b64decode(header.split(" ", 1)[1]).decode().partition(":")
    except Exception:  # noqa: BLE001
        return None
    if secret.startswith("cadv_"):
        u = user_by_token(db, secret)
        return u if u and u["login"].lower() == login.lower() else u
    return user_by_password(db, login, secret)


def new_invite(db: DB, user_id: int, by: int | None) -> str:
    token = secrets.token_urlsafe(24)
    now = int(time.time())
    db.run("DELETE FROM invites WHERE user_id=?", user_id)
    db.run("INSERT INTO invites(token, user_id, created, expires, created_by) VALUES(?,?,?,?,?)",
           _th(token), user_id, now, now + INVITE_DAYS * 86400, by)
    return token


def invite_user(db: DB, token: str) -> dict[str, Any] | None:
    inv = db.one("SELECT * FROM invites WHERE token=? AND expires>?", _th(token), int(time.time()))
    if not inv:
        return None
    return db.one("SELECT * FROM users WHERE id=?", inv["user_id"])


def use_invite(db: DB, token: str) -> None:
    db.run("DELETE FROM invites WHERE token=?", _th(token))


# ----------------------------------------------------------------- права ----

def project_role(db: DB, user: dict[str, Any] | None, project: dict[str, Any]) -> str | None:
    """None — нет доступа; read — смотреть и скачивать; write — отправлять версии; admin — настройки."""
    if not user:
        return None
    if user["role"] == "admin":
        return "admin"
    m = db.one("SELECT role FROM members WHERE project_id=? AND user_id=?", project["id"], user["id"])
    if m:
        return m["role"]
    if project.get("archived"):
        return "read"
    return "write" if project.get("open_write") else "read"


def can(role: str | None, need: str) -> bool:
    order = {"read": 1, "write": 2, "admin": 3}
    return bool(role) and order.get(role, 0) >= order[need]

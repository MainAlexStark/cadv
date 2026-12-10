"""База сервера: SQLite в папке данных. Пользователи, проекты, участники, события, запросы на слияние."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, login TEXT UNIQUE NOT NULL COLLATE NOCASE, name TEXT NOT NULL, email TEXT,
  pw TEXT, role TEXT NOT NULL DEFAULT 'member', disabled INTEGER NOT NULL DEFAULT 0,
  created INTEGER NOT NULL, last_seen INTEGER, color TEXT);
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created INTEGER NOT NULL, expires INTEGER NOT NULL, kind TEXT NOT NULL DEFAULT 'web', name TEXT,
  last_used INTEGER);
CREATE TABLE IF NOT EXISTS invites (
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created INTEGER NOT NULL, expires INTEGER NOT NULL, created_by INTEGER);
CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY, slug TEXT UNIQUE NOT NULL COLLATE NOCASE, name TEXT NOT NULL, description TEXT,
  created INTEGER NOT NULL, created_by INTEGER, archived INTEGER NOT NULL DEFAULT 0,
  open_write INTEGER NOT NULL DEFAULT 1, protect_main INTEGER NOT NULL DEFAULT 0, last_push INTEGER);
CREATE TABLE IF NOT EXISTS members (
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role TEXT NOT NULL DEFAULT 'write', added INTEGER NOT NULL, PRIMARY KEY (project_id, user_id));
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, user_id INTEGER, project_id INTEGER, kind TEXT NOT NULL,
  data TEXT NOT NULL DEFAULT '{}');
CREATE INDEX IF NOT EXISTS events_ts ON events(ts DESC);
CREATE INDEX IF NOT EXISTS events_project ON events(project_id, ts DESC);
CREATE INDEX IF NOT EXISTS events_user ON events(user_id, ts DESC);
CREATE TABLE IF NOT EXISTS merges (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  number INTEGER NOT NULL, title TEXT NOT NULL, body TEXT, source TEXT NOT NULL, target TEXT NOT NULL,
  author_id INTEGER, state TEXT NOT NULL DEFAULT 'open', created INTEGER NOT NULL, updated INTEGER NOT NULL,
  merged_by INTEGER, merged_at INTEGER, merge_sha TEXT, UNIQUE(project_id, number));
CREATE TABLE IF NOT EXISTS comments (
  id INTEGER PRIMARY KEY, merge_id INTEGER REFERENCES merges(id) ON DELETE CASCADE,
  project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE, sha TEXT,
  user_id INTEGER, body TEXT NOT NULL, ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS presence (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  branch TEXT, dirty INTEGER, head TEXT, ts INTEGER NOT NULL, PRIMARY KEY (user_id, project_id));
CREATE TABLE IF NOT EXISTS builds (
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE, sha TEXT NOT NULL,
  status TEXT NOT NULL, error TEXT, queued INTEGER, started INTEGER, finished INTEGER, seconds REAL,
  PRIMARY KEY (project_id, sha));
"""

COLORS = ["#6366f1", "#0ea5e9", "#10b981", "#f59e0b", "#ef4444", "#8b5cf6", "#ec4899", "#14b8a6",
          "#f97316", "#84cc16", "#06b6d4", "#a855f7"]


class DB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self.lock = threading.RLock()
        with self.lock:
            self.conn.executescript(SCHEMA)

    @property
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA busy_timeout=30000")
            self._local.conn = c
        return c

    class _Tx:
        def __init__(self, db: "DB"):
            self.db = db

        def __enter__(self):
            self.db.lock.acquire()
            self.db.conn.execute("BEGIN IMMEDIATE")
            return self.db.conn

        def __exit__(self, exc_type, *_):
            try:
                self.db.conn.execute("ROLLBACK" if exc_type else "COMMIT")
            finally:
                self.db.lock.release()

    def tx(self) -> "_Tx":
        return DB._Tx(self)

    def one(self, sql: str, *args) -> dict[str, Any] | None:
        r = self.conn.execute(sql, args).fetchone()
        return dict(r) if r else None

    def all(self, sql: str, *args) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def run(self, sql: str, *args) -> int:
        with self.tx() as c:
            cur = c.execute(sql, args)
            return cur.lastrowid or cur.rowcount

    # ------------------------------------------------------------ settings ----
    def setting(self, key: str, default: Any = None) -> Any:
        r = self.one("SELECT value FROM settings WHERE key=?", key)
        return json.loads(r["value"]) if r else default

    def set_setting(self, key: str, value: Any) -> None:
        self.run("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 key, json.dumps(value, ensure_ascii=False))

    # -------------------------------------------------------------- events ----
    def event(self, kind: str, user_id: int | None, project_id: int | None = None, **data) -> int:
        return self.run("INSERT INTO events(ts, user_id, project_id, kind, data) VALUES(?,?,?,?,?)",
                        int(time.time()), user_id, project_id, kind, json.dumps(data, ensure_ascii=False))

    def user_color(self, n: int) -> str:
        return COLORS[n % len(COLORS)]

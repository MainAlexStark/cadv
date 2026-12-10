"""Настройки клиента: сервер компании, токен, папка проектов, список проектов на этом компьютере."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def config_dir() -> Path:
    if os.environ.get("CADV_HOME"):
        return Path(os.environ["CADV_HOME"])
    if platform.system() == "Windows":
        return Path(os.environ.get("APPDATA", Path.home())) / "cadv"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "cadv"


def cache_dir() -> Path:
    if os.environ.get("CADV_HOME"):
        return Path(os.environ["CADV_HOME"]) / "cache"
    if platform.system() == "Windows":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "cadv" / "cache"
    if platform.system() == "Darwin":
        return Path.home() / "Library" / "Caches" / "cadv"
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "cadv"


def default_workspace() -> Path:
    docs = Path.home() / "Documents"
    return (docs if docs.is_dir() else Path.home()) / "cadv"


def export_dir() -> Path:
    return default_workspace() / "_Открытые версии"


class Config:
    def __init__(self, path: Path | None = None):
        self.path = path or config_dir() / "config.json"
        self.data: dict[str, Any] = {}
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text("utf-8"))
            except Exception:  # noqa: BLE001
                self.data = {}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), "utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(self.path)

    # ------------------------------------------------------------ server ----
    @property
    def server(self) -> str | None:
        return self.data.get("server")

    @property
    def token(self) -> str | None:
        return self.data.get("token")

    @property
    def user(self) -> dict[str, Any] | None:
        return self.data.get("user")

    @property
    def workspace(self) -> Path:
        return Path(self.data.get("workspace") or default_workspace()).expanduser()

    def auth_header(self) -> str | None:
        from ..vcs import basic_header
        if self.token and self.user:
            return basic_header(self.user["login"], self.token)
        return None

    # ---------------------------------------------------------- projects ----
    def projects(self) -> list[Path]:
        res = []
        for p in self.data.get("projects", []):
            pp = Path(p)
            if pp.exists() and pp not in res:
                res.append(pp)
        return res

    def add_project(self, path: Path) -> str:
        path = Path(path).resolve()
        lst = [str(p) for p in self.projects() if p != path]
        lst.insert(0, str(path))
        self.data["projects"] = lst
        self.save()
        return project_id(path)

    def remove_project(self, path: Path) -> None:
        self.data["projects"] = [str(p) for p in self.projects() if p != Path(path).resolve()]
        self.save()

    def find(self, pid: str) -> Path | None:
        for p in self.projects():
            if project_id(p) == pid:
                return p
        return None


def project_id(path: Path) -> str:
    return hashlib.sha1(str(Path(path).resolve()).encode()).hexdigest()[:10]


class ServerError(RuntimeError):
    def __init__(self, msg: str, status: int = 0):
        super().__init__(msg)
        self.status = status


def call(server: str, path: str, method: str = "GET", data: Any = None, token: str | None = None,
         timeout: float = 30, raw: bool = False) -> Any:
    """Запрос к API сервера компании."""
    url = server.rstrip("/") + path
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", "cadv-client")
    if body is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload = r.read()
            return payload if raw else json.loads(payload or b"{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error") or str(e)
        except Exception:  # noqa: BLE001
            msg = str(e)
        raise ServerError(msg, e.code) from None
    except urllib.error.URLError as e:
        raise ServerError(f"Сервер {server} недоступен: {e.reason}") from None


def normalize_server(url: str) -> str:
    url = url.strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def slug_from_remote(remote: str | None, server: str | None) -> str | None:
    if not remote or not server:
        return None
    base = server.rstrip("/") + "/git/"
    if remote.startswith(base) and remote.endswith(".git"):
        return remote[len(base):-4]
    return None

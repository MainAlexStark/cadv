"""Установщики программы cadv на сервере компании: свежие из выпуска app-latest на GitHub.

Раньше файлы клались в образ при сборке, и кэш Docker навсегда оставлял там первую версию.
Теперь сервер сам раз в несколько минут сверяется с выпуском (GitHub API), докачивает новые файлы
в /data/app и раздаёт их сотрудникам. Не отвечает github.com — берёт копию по частям с
raw.githubusercontent.com (app/mirror.py). Нет и её — раздаёт то, что уже скачано.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import urllib.request
from pathlib import Path

APP_FILES = {"windows": "cadv-setup-windows.exe", "macos": "cadv-macos.dmg"}


class AppMirror:
    def __init__(self, cache: Path, extra: list[Path] | None = None) -> None:
        self.cache = cache
        self.extra = extra or []  # файлы, положенные администратором вручную
        self.repo = os.environ.get("CADV_APP_REPO", "MainAlexStark/cadv")
        self.tag = os.environ.get("CADV_APP_TAG", "app-latest")
        self.enabled = os.environ.get("CADV_APP_MIRROR", "1") != "0"
        self.ttl = float(os.environ.get("CADV_APP_TTL", "300"))
        self.remote: dict[str, dict] | None = None  # name → {updated_at, size, url}; None — ещё не знаем
        self.checked = 0.0
        self.lock = threading.Lock()
        self.busy: set[str] = set()
        self.failed: set[str] = set()  # новое есть, но не скачалось ниоткуда

    @property
    def release_url(self) -> str:
        return os.environ.get("CADV_APP_RELEASE", f"https://github.com/{self.repo}/releases/download/{self.tag}")

    @property
    def fallback_url(self) -> str:
        return os.environ.get("CADV_APP_FALLBACK", f"https://raw.githubusercontent.com/{self.repo}/app-dist/app.json")

    # ------------------------------------------------------------ сверка ----
    def refresh(self, wait: bool = False) -> None:
        """Сверить с выпуском на GitHub (не чаще раза в ttl) и докачать новое — в фоне."""
        if not self.enabled or time.time() - self.checked < self.ttl:
            return
        self.checked = time.time()
        t = threading.Thread(target=self._check, daemon=True)
        t.start()
        if wait:
            t.join(30)

    def _check(self) -> None:
        remote = self._github()
        fallback = None
        if remote is None:
            remote = fallback = self._fallback()
        if remote is None:
            return  # работаем с тем, что скачано
        self.remote = remote
        for name, info in list(remote.items()):
            if self._fresh(name, info) or self._download(name, info) is not False:
                self.failed.discard(name)
                continue
            if fallback is None:
                fallback = self._fallback() or {}
            copy = fallback.get(name)
            if copy and copy is not info:
                remote[name] = copy
                if self._fresh(name, copy) or self._download(name, copy) is not False:
                    self.failed.discard(name)
                    continue
            self.failed.add(name)

    def _github(self) -> dict[str, dict] | None:
        try:
            data = self._json(f"https://api.github.com/repos/{self.repo}/releases/tags/{self.tag}")
        except Exception as e:  # noqa: BLE001
            print(f"cadv: выпуск программы не проверен: {e}", flush=True)
            return None
        return {a["name"]: {"updated_at": a.get("updated_at"), "size": a.get("size"),
                            "url": a.get("browser_download_url")}
                for a in data.get("assets", []) if a.get("name") in APP_FILES.values()}

    def _fallback(self) -> dict[str, dict] | None:
        """Копия на raw.githubusercontent.com. Она может отставать от скачанного — такое не берём."""
        try:
            data = self._json(self.fallback_url)
            return {n: i for n, i in data.items()
                    if n in APP_FILES.values() and i["updated_at"] >= (self._meta(n).get("updated_at") or "")}
        except Exception as e:  # noqa: BLE001
            print(f"cadv: копия программы не проверена: {e}", flush=True)
            return None

    @staticmethod
    def _json(url: str) -> dict:
        req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "cadv-server"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))

    def _meta(self, name: str) -> dict:
        try:
            return json.loads((self.cache / (name + ".json")).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _fresh(self, name: str, info: dict) -> bool:
        f = self.cache / name
        m = self._meta(name)
        return f.exists() and m.get("updated_at") == info["updated_at"] and f.stat().st_size == info["size"]

    def _download(self, name: str, info: dict) -> bool | None:
        """True — скачано, False — не вышло, None — уже качается."""
        with self.lock:
            if name in self.busy:
                return None
            self.busy.add(name)
        try:
            self.cache.mkdir(parents=True, exist_ok=True)
            tmp = self.cache / (name + ".part")
            with open(tmp, "wb") as out:
                for url in info.get("parts") or [info["url"]]:
                    self._fetch(url, out)
            if tmp.stat().st_size != info["size"]:
                raise OSError(f"скачано {tmp.stat().st_size} из {info['size']} байт")
            if info.get("sha256"):
                h = hashlib.sha256()
                with open(tmp, "rb") as f:
                    while chunk := f.read(1 << 20):
                        h.update(chunk)
                if h.hexdigest() != info["sha256"]:
                    raise OSError("не сошлась контрольная сумма")
            os.replace(tmp, self.cache / name)
            (self.cache / (name + ".json")).write_text(json.dumps({"updated_at": info["updated_at"]}), encoding="utf-8")
            print(f"cadv: программа {name} обновлена ({info['updated_at']})", flush=True)
            return True
        except Exception as e:  # noqa: BLE001
            print(f"cadv: программа {name} не скачана: {e}", flush=True)
            return False
        finally:
            with self.lock:
                self.busy.discard(name)

    @staticmethod
    def _fetch(url: str, out, tries: int = 3) -> None:
        """Дописать файл по адресу в out; оборвалось — начать этот кусок заново."""
        start = out.tell()
        for n in range(1, tries + 1):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "cadv-server"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    while chunk := r.read(1 << 20):
                        out.write(chunk)
                    left = getattr(r, "length", None)
                if left:
                    raise OSError(f"обрыв, не хватает {left} байт")
                return
            except OSError:
                out.seek(start)
                out.truncate()
                if n == tries:
                    raise

    # ----------------------------------------------------------- раздача ----
    def local(self, name: str) -> Path | None:
        """Файл для сотрудника, если он не старее выпуска; None — отправить на GitHub."""
        self.refresh()
        info = (self.remote or {}).get(name)
        if info is not None and self._fresh(name, info):
            return self.cache / name
        if info is not None and name not in self.failed:
            return None  # новое ещё качается — пока на GitHub
        if (self.cache / name).exists():
            return self.cache / name  # GitHub недоступен или ещё не проверен — то, что есть
        return next((d / name for d in self.extra if (d / name).exists()), None)

    def version(self, name: str) -> str | None:
        info = (self.remote or {}).get(name)
        return (info or self._meta(name)).get("updated_at")

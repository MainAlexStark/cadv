"""Установщики программы cadv на сервере компании: свежие из выпуска app-latest на GitHub.

Раньше файлы клались в образ при сборке, и кэш Docker навсегда оставлял там первую версию.
Теперь сервер сам раз в несколько минут сверяется с выпуском (GitHub API), докачивает новые файлы
в /data/app и раздаёт их сотрудникам. Нет связи с GitHub — раздаёт то, что уже скачано.
"""

from __future__ import annotations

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

    @property
    def release_url(self) -> str:
        return os.environ.get("CADV_APP_RELEASE", f"https://github.com/{self.repo}/releases/download/{self.tag}")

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
        try:
            req = urllib.request.Request(f"https://api.github.com/repos/{self.repo}/releases/tags/{self.tag}",
                                         headers={"Accept": "application/vnd.github+json", "User-Agent": "cadv-server"})
            with urllib.request.urlopen(req, timeout=15) as r:
                data = json.loads(r.read().decode("utf-8"))
        except Exception as e:  # noqa: BLE001 — нет GitHub: работаем с тем, что скачано
            print(f"cadv: выпуск программы не проверен: {e}", flush=True)
            return
        remote = {a["name"]: {"updated_at": a.get("updated_at"), "size": a.get("size"),
                              "url": a.get("browser_download_url")}
                  for a in data.get("assets", []) if a.get("name") in APP_FILES.values()}
        self.remote = remote
        for name, info in remote.items():
            if not self._fresh(name, info):
                self._download(name, info)

    def _meta(self, name: str) -> dict:
        try:
            return json.loads((self.cache / (name + ".json")).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _fresh(self, name: str, info: dict) -> bool:
        f = self.cache / name
        m = self._meta(name)
        return f.exists() and m.get("updated_at") == info["updated_at"] and f.stat().st_size == info["size"]

    def _download(self, name: str, info: dict) -> None:
        with self.lock:
            if name in self.busy:
                return
            self.busy.add(name)
        try:
            self.cache.mkdir(parents=True, exist_ok=True)
            tmp = self.cache / (name + ".part")
            req = urllib.request.Request(info["url"], headers={"User-Agent": "cadv-server"})
            with urllib.request.urlopen(req, timeout=600) as r, open(tmp, "wb") as out:
                while chunk := r.read(1 << 20):
                    out.write(chunk)
            if tmp.stat().st_size != info["size"]:
                raise OSError(f"скачано {tmp.stat().st_size} из {info['size']} байт")
            os.replace(tmp, self.cache / name)
            (self.cache / (name + ".json")).write_text(json.dumps({"updated_at": info["updated_at"]}), encoding="utf-8")
            print(f"cadv: программа {name} обновлена ({info['updated_at']})", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"cadv: программа {name} не скачана: {e}", flush=True)
        finally:
            with self.lock:
                self.busy.discard(name)

    # ----------------------------------------------------------- раздача ----
    def local(self, name: str) -> Path | None:
        """Файл для сотрудника, если он не старее выпуска; None — отправить на GitHub."""
        self.refresh()
        info = (self.remote or {}).get(name)
        if info is not None:
            return self.cache / name if self._fresh(name, info) else None  # новее на GitHub — пока туда
        if (self.cache / name).exists():
            return self.cache / name  # GitHub недоступен или ещё не проверен — то, что есть
        return next((d / name for d in self.extra if (d / name).exists()), None)

    def version(self, name: str) -> str | None:
        info = (self.remote or {}).get(name)
        return (info or self._meta(name)).get("updated_at")

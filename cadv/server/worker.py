"""Фоновая выгрузка моделей версий: STEP и 3D для сайта и быстрого открытия в CAD.

Каждая версия (коммит) выгружается в отдельном процессе (python -m cadv.models):
падение скрипта модели не роняет сервер. Неизменённые модели берутся готовыми
(ключ — хэш исходников), поэтому после правки одной детали пересобирается только она.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

TIMEOUT = int(os.environ.get("CADV_BUILD_TIMEOUT", "1800"))


class Builder:
    def __init__(self, cache_dir: Path, repo_for: Callable[[str], Any], on_status: Callable[..., None]):
        self.cache = Path(cache_dir)
        self.repo_for = repo_for
        self.on_status = on_status
        self.q: queue.Queue[tuple[int, str, str]] = queue.Queue()
        self.pending: set[tuple[str, str]] = set()
        self.current: tuple[str, str] | None = None
        self.lock = threading.Lock()
        self.fmt_lock = threading.Lock()
        self.enabled = os.environ.get("CADV_BUILD", "1") != "0"
        if self.enabled:
            for _ in range(max(1, int(os.environ.get("CADV_BUILD_WORKERS", "1")))):
                threading.Thread(target=self._loop, daemon=True).start()

    def store(self, slug: str) -> Path:
        return self.cache / slug / "store"

    def index_path(self, slug: str, sha: str) -> Path:
        return self.cache / slug / "commits" / f"{sha}.json"

    def index(self, slug: str, sha: str) -> dict[str, Any] | None:
        p = self.index_path(slug, sha)
        if p.exists():
            try:
                return json.loads(p.read_text("utf-8"))
            except Exception:  # noqa: BLE001
                return None
        return None

    def state(self, slug: str, sha: str) -> str:
        if self.index(slug, sha) is not None:
            return "done"
        with self.lock:
            if self.current == (slug, sha):
                return "building"
            if (slug, sha) in self.pending:
                return "queued"
        return "none"

    def enqueue(self, project_id: int, slug: str, sha: str) -> str:
        if not self.enabled:
            return "disabled"
        st = self.state(slug, sha)
        if st != "none":
            return st
        with self.lock:
            self.pending.add((slug, sha))
        self.on_status(project_id, sha, "queued")
        self.q.put((project_id, slug, sha))
        return "queued"

    def _loop(self) -> None:
        while True:
            pid, slug, sha = self.q.get()
            with self.lock:
                self.current = (slug, sha)
            t0 = time.time()
            try:
                self.on_status(pid, sha, "building")
                self._build(slug, sha)
                self.on_status(pid, sha, "done", seconds=time.time() - t0)
            except Exception as e:  # noqa: BLE001
                self.on_status(pid, sha, "failed", error=str(e)[-2000:], seconds=time.time() - t0)
            finally:
                with self.lock:
                    self.current = None
                    self.pending.discard((slug, sha))

    def _run_export(self, src: Path, slug: str, sha: str, only: list[str] | None = None,
                    formats: str | None = None) -> None:
        cmd = [sys.executable, "-m", "cadv.models", "export", str(src), str(self.store(slug)),
               "--index", str(self.index_path(slug, sha) if not only else src.parent / "partial.json")]
        for o in only or []:
            cmd += ["--only", o]
        if formats:
            cmd += ["--formats", formats]
        env = {**os.environ, "GIT_CEILING_DIRECTORIES": str(src.parent), "PYTHONDONTWRITEBYTECODE": "1",
               "MPLBACKEND": "Agg"}
        proc = subprocess.run(cmd, capture_output=True, timeout=TIMEOUT, env=env, cwd=str(src.parent))
        if proc.returncode != 0 and not only:
            raise RuntimeError((proc.stderr or proc.stdout).decode("utf-8", "replace")[-2000:])

    def _build(self, slug: str, sha: str) -> None:
        repo = self.repo_for(slug)
        with tempfile.TemporaryDirectory(prefix="cadv-build-") as tmp:
            src = Path(tmp) / "src"
            repo.extract(sha, src)
            self._run_export(src, slug, sha)

    def model_file(self, slug: str, sha: str, model_id: str, fmt: str) -> Path | None:
        """Файл модели версии; формат, которого ещё нет (STL, IGES), выгружается сейчас."""
        idx = self.index(slug, sha)
        if not idx:
            return None
        m = next((x for x in idx["models"] if x["id"] == model_id), None)
        if not m:
            return None
        mdir = self.store(slug) / m["dir"]
        meta = mdir / "meta.json"
        files = json.loads(meta.read_text("utf-8")).get("files", {}) if meta.exists() else m.get("files", {})
        if fmt in files:
            return mdir / files[fmt]
        if m.get("native") or fmt not in ("step", "stl", "glb", "iges", "brep"):
            return None
        with self.fmt_lock:
            repo = self.repo_for(slug)
            with tempfile.TemporaryDirectory(prefix="cadv-fmt-") as tmp:
                src = Path(tmp) / "src"
                repo.extract(sha, src)
                self._run_export(src, slug, sha, only=[model_id], formats=f"step,{fmt}")
        files = json.loads(meta.read_text("utf-8")).get("files", {}) if meta.exists() else {}
        return mdir / files[fmt] if fmt in files else None

    def drop_project(self, slug: str) -> None:
        shutil.rmtree(self.cache / slug, ignore_errors=True)

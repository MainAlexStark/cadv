import shutil
import subprocess
from pathlib import Path

import pytest

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "frezer"


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def frezer(tmp_path):
    """Копия примера «фрезер» в отдельном git-репозитории."""
    from cadv.project import Project

    root = tmp_path / "frezer"
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns("build", "__pycache__", "releases"))
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "test")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "init")
    return Project(root)


def write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


@pytest.fixture(autouse=True)
def _no_app_mirror(monkeypatch):
    """Сервер в тестах не ходит на GitHub за установщиками программы."""
    monkeypatch.setenv("CADV_APP_MIRROR", "0")

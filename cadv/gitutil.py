"""Тонкая обёртка над git: cadv хранит всё в обычном git-репозитории."""

from __future__ import annotations

import subprocess
from pathlib import Path


class GitError(RuntimeError):
    pass


def git(root: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc.stdout.strip()


def is_repo(root: Path) -> bool:
    return subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"], cwd=root, capture_output=True, text=True
    ).returncode == 0


def current_branch(root: Path) -> str:
    # symbolic-ref работает и в репозитории без коммитов
    return git(root, "symbolic-ref", "--short", "-q", "HEAD", check=False) or git(root, "rev-parse", "--abbrev-ref", "HEAD")


def head(root: Path) -> str | None:
    out = git(root, "rev-parse", "--short", "HEAD", check=False)
    return out or None


def branches(root: Path) -> list[str]:
    out = git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads/")
    return [b for b in out.splitlines() if b]


def list_tree(root: Path, ref: str, path: str) -> list[str]:
    out = git(root, "ls-tree", "--name-only", ref, path.rstrip("/") + "/", check=False)
    return [Path(p).name for p in out.splitlines() if p]


def show(root: Path, ref: str, path: str) -> str | None:
    proc = subprocess.run(["git", "show", f"{ref}:{path}"], cwd=root, capture_output=True, text=True)
    return proc.stdout if proc.returncode == 0 else None


def commit(root: Path, paths: list[str], message: str) -> str | None:
    git(root, "add", "--", *paths)
    if not git(root, "diff", "--cached", "--name-only"):
        return None
    git(root, "commit", "-q", "-m", message)
    return head(root)


def tag(root: Path, name: str, message: str) -> None:
    git(root, "tag", "-a", name, "-m", message)

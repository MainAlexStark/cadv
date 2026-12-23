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
    from .vcs import signed
    git(root, "commit", "-q", "-m", signed(message))
    return head(root)


def tag(root: Path, name: str, message: str) -> None:
    git(root, "tag", "-a", name, "-m", message)


# Для git и ssh из чата: без пароля (BatchMode — упасть сразу, а не ждать ввода,
# которого в чате не будет) и с принятием ключа нового сервера (accept-new —
# первое подключение не спрашивает «yes/no», а подмену ключа потом не пропустит).
SSH_OPTS = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", "ConnectTimeout=15"]


def remote_url(root: Path, name: str = "origin") -> str | None:
    return git(root, "remote", "get-url", name, check=False) or None


def push(root: Path, name: str = "origin", timeout: int = 120) -> str:
    """Отправить все ветки и теги на сервер проекта.

    Все ветки, а не только текущую: варианты (ветки cadv) — тоже история
    изготовления, и на сервере их должно быть видно. BatchMode — чтобы
    без ssh-ключа push падал сразу, а не ждал пароль, которого в чате
    с Claude ввести некому.
    """
    import os
    env = {**os.environ, "GIT_SSH_COMMAND": os.environ.get("GIT_SSH_COMMAND", " ".join(SSH_OPTS))}
    out = []
    for args in (["push", "--porcelain", name, "--all"], ["push", "--porcelain", name, "--tags"]):
        proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                              env=env, timeout=timeout)
        if proc.returncode != 0:
            raise GitError(f"git {' '.join(args)}: {proc.stderr.strip() or proc.stdout.strip()}")
        out.append(proc.stderr.strip())
    return "\n".join(o for o in out if o)

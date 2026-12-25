"""Git для людей: ветки, история, откат, слияние, синхронизация.

Общий модуль клиента и сервера. Клиент работает с рабочей копией, сервер — с голым
(bare) репозиторием; функции чтения работают в обоих случаях.

Пользователь не обязан знать git: переключение ветки само откладывает несохранённые
правки этой ветки (stash «cadv-autosave:<ветка>») и возвращает их, когда в ветку
вернулись; откат — новая версия с содержимым старой, история не теряется.
"""

from __future__ import annotations

import base64
import os
import re
import subprocess
import time
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

SEP = "\x1f"
REC = "\x1e"
AUTOSAVE = "cadv-autosave:"
BRANCH_RE = re.compile(r"^(?!/|.*([/.]\.|//|@\{|\\))[^\x00-\x20~^:?*\[\x7f]+(?<![/.])$")


# Метка в сообщении версии: правку сделала LLM. Автором git остаётся человек, от чьего имени она работает.
AGENT_KEY = "Cadv-Agent"
UNDO_KEY = "Cadv-Undo"
AGENT_FMT = f"%(trailers:key={AGENT_KEY},valueonly,separator=%x2C)"
AGENT: ContextVar[str | None] = ContextVar("cadv_agent", default=None)


def agent_name() -> str:
    return os.environ.get("CADV_AGENT", "").strip() or "Claude"


def signed(message: str) -> str:
    """Сообщение версии с меткой LLM, если сейчас действует она (edits.by_agent)."""
    agent = AGENT.get()
    if not agent:
        return message
    sep = "\n" if re.search(rf"\n\n{UNDO_KEY}: \S+$", message) else "\n\n"
    return f"{message}{sep}{AGENT_KEY}: {agent}"


class VcsError(RuntimeError):
    pass


class Conflict(VcsError):
    def __init__(self, msg: str, files: list[str]):
        super().__init__(msg)
        self.files = files


def auth_env(header: str | None) -> dict[str, str]:
    """Заголовок авторизации для git по HTTPS без записи токена в .git/config."""
    if not header:
        return {}
    return {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraHeader",
            "GIT_CONFIG_VALUE_0": f"Authorization: {header}"}


def basic_header(login: str, secret: str) -> str:
    return "Basic " + base64.b64encode(f"{login}:{secret}".encode()).decode()


def check_branch_name(name: str) -> str:
    name = name.strip().replace(" ", "-")
    if not name or not BRANCH_RE.match(name) or name.startswith("-") or name.endswith(".lock") or name == "HEAD" \
            or ".." in name or "//" in name or name.endswith("/") or name.endswith("."):
        raise VcsError(f"Недопустимое имя ветки: {name!r}. Буквы, цифры, «-», «_», «/»; без пробелов и точек в конце")
    return name


@dataclass
class Repo:
    path: Path
    bare: bool = False
    auth: str | None = None  # заголовок Authorization для fetch/push

    def __post_init__(self):
        self.path = Path(self.path)

    # ------------------------------------------------------------ запуск ----
    def run(self, *args: str, check: bool = True, input: bytes | None = None,
            env: dict[str, str] | None = None, timeout: float | None = None) -> subprocess.CompletedProcess:
        base = ["git", "-c", "core.quotepath=off", "-c", "color.ui=false"]
        base += ["--git-dir", str(self.path)] if self.bare else ["-C", str(self.path)]
        full_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C.UTF-8", **(env or {})}
        proc = subprocess.run(base + list(args), input=input, capture_output=True, env=full_env, timeout=timeout)
        if check and proc.returncode != 0:
            err = (proc.stderr or proc.stdout).decode("utf-8", "replace").strip()
            raise VcsError(f"git {args[0]}: {err}")
        return proc

    def git(self, *args: str, check: bool = True, env: dict[str, str] | None = None,
            timeout: float | None = None) -> str:
        return self.run(*args, check=check, env=env, timeout=timeout).stdout.decode("utf-8", "replace").rstrip("\n")

    def net(self, *args: str, timeout: float = 600) -> str:
        return self.git(*args, env=auth_env(self.auth), timeout=timeout)

    # --------------------------------------------------------- создание ----
    @classmethod
    def init_bare(cls, path: Path, default_branch: str = "main") -> "Repo":
        path.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", "--bare", "-b", default_branch, str(path)], check=True)
        r = cls(path, bare=True)
        r.git("config", "http.receivepack", "true")
        r.git("config", "uploadpack.allowFilter", "true")
        r.git("config", "receive.denyNonFastForwards", "false")
        return r

    @classmethod
    def init(cls, path: Path, default_branch: str = "main") -> "Repo":
        path.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", "-b", default_branch, str(path)], check=True)
        return cls(path)

    @classmethod
    def clone(cls, url: str, path: Path, auth: str | None = None) -> "Repo":
        path.parent.mkdir(parents=True, exist_ok=True)
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", **auth_env(auth)}
        proc = subprocess.run(["git", "clone", "-q", url, str(path)], capture_output=True, env=env, timeout=1800)
        if proc.returncode != 0:
            raise VcsError("git clone: " + proc.stderr.decode("utf-8", "replace").strip())
        return cls(path, auth=auth)

    # ------------------------------------------------------------ чтение ----
    def is_empty(self) -> bool:
        return not self.git("rev-parse", "--verify", "-q", "HEAD", check=False) and not self.refs()

    def head_branch(self) -> str | None:
        out = self.git("symbolic-ref", "--short", "-q", "HEAD", check=False)
        return out or None

    def resolve(self, ref: str) -> str | None:
        out = self.git("rev-parse", "--verify", "-q", f"{ref}^{{commit}}", check=False)
        return out or None

    def refs(self, patterns: Iterable[str] = ("refs/heads", "refs/remotes", "refs/tags")) -> dict[str, str]:
        out = self.git("for-each-ref", "--format=%(refname)%09%(objectname)", *patterns)
        res = {}
        for line in out.splitlines():
            name, _, sha = line.partition("\t")
            if name.endswith("/HEAD"):
                continue
            res[name] = sha
        return res

    def default_branch(self) -> str:
        head = self.head_branch()
        heads = [r[11:] for r in self.refs(["refs/heads"])]
        if head and (head in heads or not heads):
            return head
        for cand in ("main", "master"):
            if cand in heads:
                return cand
        return heads[0] if heads else (head or "main")

    def graph(self, limit: int = 400, skip: int = 0, refs: list[str] | None = None) -> dict[str, Any]:
        """Коммиты для дерева истории: родители, авторы, метки веток.

        refs — какие ветки показывать (по умолчанию все: локальные, удалённые, теги)."""
        all_refs = self.refs()
        if not all_refs:
            return {"commits": [], "has_more": False, "head": self.head_branch()}
        fmt = SEP.join(["%H", "%P", "%an", "%ae", "%at", "%s", "%cn", "%ct", AGENT_FMT]) + REC
        args = ["log", f"--format={fmt}", "--topo-order", "--date-order", f"--max-count={limit + 1}", f"--skip={skip}"]
        args += refs if refs else (["--branches", "--remotes", "--tags"] + (["HEAD"] if not self.bare and self.resolve("HEAD") else []))
        out = self.git(*args, "--")
        by_sha: dict[str, list[dict[str, str]]] = {}
        for name, sha in all_refs.items():
            kind, short = _ref_kind(name)
            if kind:
                by_sha.setdefault(sha, []).append({"name": short, "type": kind})
        head_sha = self.resolve("HEAD") if not self.bare else None
        commits = []
        for rec in out.split(REC):
            rec = rec.strip("\n")
            if not rec:
                continue
            f = rec.split(SEP)
            if len(f) < 9:
                continue
            c = {"sha": f[0], "parents": f[1].split() if f[1] else [], "author": f[2], "email": f[3],
                 "ts": int(f[4]), "subject": f[5], "committer": f[6], "cts": int(f[7]),
                 "refs": by_sha.get(f[0], [])}
            if f[8]:
                c["agent"] = f[8]
            if head_sha and f[0] == head_sha:
                c["head"] = True
            commits.append(c)
        more = len(commits) > limit
        return {"commits": commits[:limit], "has_more": more, "head": self.head_branch()}

    def branches(self, base: str | None = None) -> list[dict[str, Any]]:
        """Ветки с последней версией, автором и расхождением с основной."""
        fmt = SEP.join(["%(refname)", "%(objectname)", "%(upstream:short)", "%(upstream:track,nobracket)",
                        "%(authorname)", "%(authoremail)", "%(committerdate:unix)", "%(subject)"])
        out = self.git("for-each-ref", f"--format={fmt}", "refs/heads", "refs/remotes")
        base = base or self.default_branch()
        base_sha = self.resolve(base) or self.resolve(f"origin/{base}")
        head = None if self.bare else self.head_branch()
        local: dict[str, dict[str, Any]] = {}
        remote: dict[str, dict[str, Any]] = {}
        for line in out.splitlines():
            f = line.split(SEP)
            if len(f) < 8 or f[0].endswith("/HEAD"):
                continue
            kind, name = _ref_kind(f[0])
            rec = {"name": name, "sha": f[1], "author": f[4], "email": f[5].strip("<>"),
                   "ts": int(f[6] or 0), "subject": f[7]}
            if kind == "branch":
                rec.update({"upstream": f[2] or None, "current": name == head})
                ahead = behind = 0
                m = re.search(r"ahead (\d+)", f[3])
                ahead = int(m.group(1)) if m else 0
                m = re.search(r"behind (\d+)", f[3])
                behind = int(m.group(1)) if m else 0
                rec["sync"] = {"ahead": ahead, "behind": behind, "gone": "gone" in f[3]}
                local[name] = rec
            elif kind == "remote":
                remote[name] = rec
        res = []
        for name, rec in local.items():
            rec["published"] = bool(rec["upstream"]) and not rec["sync"]["gone"]
            res.append(rec)
        for name, rec in remote.items():
            short = name.split("/", 1)[1] if "/" in name else name
            if short in local:
                continue
            rec.update({"name": short, "remote_only": True, "remote": name, "current": False})
            res.append(rec)
        for rec in res:
            rec["default"] = rec["name"] == base
            if base_sha and not rec["default"]:
                ahead, behind = self.ahead_behind(rec.get("remote") or rec["name"], base_sha)
                rec["vs_base"] = {"ahead": ahead, "behind": behind}
            else:
                rec["vs_base"] = {"ahead": 0, "behind": 0}
        res.sort(key=lambda r: (not r["default"], not r.get("current"), -r["ts"]))
        return res

    def ahead_behind(self, a: str, b: str) -> tuple[int, int]:
        out = self.git("rev-list", "--left-right", "--count", f"{a}...{b}", check=False)
        try:
            x, y = out.split()
            return int(x), int(y)
        except ValueError:
            return 0, 0

    def commit(self, sha: str) -> dict[str, Any]:
        fmt = SEP.join(["%H", "%P", "%an", "%ae", "%at", "%cn", "%ce", "%ct", "%s", "%b", AGENT_FMT])
        out = self.git("show", "-s", f"--format={fmt}", sha)
        f = out.split(SEP)
        if len(f) < 11:
            raise VcsError(f"Нет версии {sha}")
        info = {"sha": f[0], "parents": f[1].split() if f[1] else [], "author": f[2], "email": f[3],
                "ts": int(f[4]), "committer": f[5], "committer_email": f[6], "cts": int(f[7]),
                "subject": f[8], "body": re.sub(rf"^({AGENT_KEY}|{UNDO_KEY}): .*$", "", f[9], flags=re.M).strip()}
        if f[10].strip():
            info["agent"] = f[10].strip()
        info["files"] = self.changed_files(info["parents"][0] if info["parents"] else None, sha)
        info["branches"] = self.branches_containing(sha)
        return info

    def branches_containing(self, sha: str) -> list[str]:
        out = self.git("for-each-ref", "--contains", sha, "--format=%(refname)", "refs/heads", "refs/remotes",
                       check=False)
        names = []
        for line in out.splitlines():
            kind, short = _ref_kind(line)
            if kind == "branch" or (kind == "remote" and not short.endswith("/HEAD")):
                n = short.split("/", 1)[1] if kind == "remote" else short
                if n not in names:
                    names.append(n)
        return names

    def changed_files(self, a: str | None, b: str) -> list[dict[str, Any]]:
        """Изменённые файлы между версиями: статус, строки +/-, двоичный ли файл."""
        base = a or self.empty_tree()
        stats: dict[str, tuple[int | None, int | None]] = {}
        num = self.git("diff", "--numstat", "-M", base, b)
        for line in num.splitlines():
            p = line.split("\t")
            if len(p) >= 3:
                path = p[2]
                if " => " in path:
                    path = _rename_target(path)
                stats[path] = (None if p[0] == "-" else int(p[0]), None if p[1] == "-" else int(p[1]))
        res = []
        for line in self.git("diff", "--name-status", "-M", base, b).splitlines():
            p = line.split("\t")
            if len(p) < 2:
                continue
            code = p[0][0]
            path = p[-1]
            st = {"A": "added", "D": "deleted", "M": "modified", "R": "renamed", "C": "copied",
                  "T": "modified"}.get(code, "modified")
            add, rem = stats.get(path, (None, None))
            rec = {"path": path, "status": st, "additions": add, "deletions": rem, "binary": add is None}
            if code == "R":
                rec["from"] = p[1]
            res.append(rec)
        return res

    def empty_tree(self) -> str:
        return "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # пустое дерево git

    def file_diff(self, a: str | None, b: str, path: str, context: int = 4) -> str:
        return self.git("diff", f"-U{context}", "-M", a or self.empty_tree(), b, "--", path, check=False)

    def tree(self, ref: str, path: str = "") -> list[dict[str, Any]]:
        spec = f"{ref}:{path}" if path else f"{ref}^{{tree}}"
        out = self.git("ls-tree", "-l", spec, check=False)
        res = []
        for line in out.splitlines():
            meta, _, name = line.partition("\t")
            mode, typ, sha, size = meta.split()
            res.append({"name": name, "path": f"{path}/{name}" if path else name, "type": typ,
                        "size": None if size == "-" else int(size), "sha": sha})
        res.sort(key=lambda e: (e["type"] != "tree", e["name"].lower()))
        return res

    def all_files(self, ref: str) -> list[str]:
        return [p for p in self.git("ls-tree", "-r", "--name-only", ref, check=False).splitlines() if p]

    def blob(self, ref: str, path: str) -> bytes | None:
        proc = self.run("show", f"{ref}:{path}", check=False)
        return proc.stdout if proc.returncode == 0 else None

    def last_commit_for(self, ref: str, path: str) -> dict[str, Any] | None:
        fmt = SEP.join(["%H", "%an", "%ae", "%at", "%s"])
        out = self.git("log", "-1", f"--format={fmt}", ref, "--", path, check=False)
        if not out:
            return None
        f = out.split(SEP)
        return {"sha": f[0], "author": f[1], "email": f[2], "ts": int(f[3]), "subject": f[4]}

    def log(self, ref: str, path: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        fmt = SEP.join(["%H", "%P", "%an", "%ae", "%at", "%s", AGENT_FMT]) + REC
        args = ["log", f"--format={fmt}", f"--max-count={limit}", ref]
        if path:
            args += ["--follow", "--", path]
        res = []
        for rec in self.git(*args, check=False).split(REC):
            rec = rec.strip("\n")
            if not rec:
                continue
            f = rec.split(SEP)
            res.append({"sha": f[0], "parents": f[1].split(), "author": f[2], "email": f[3],
                        "ts": int(f[4]), "subject": f[5], **({"agent": f[6]} if f[6] else {})})
        return res

    def commits_between(self, base: str, head: str, limit: int = 250) -> list[dict[str, Any]]:
        return self.log(f"{base}..{head}", limit=limit)

    def merge_base(self, a: str, b: str) -> str | None:
        out = self.git("merge-base", a, b, check=False)
        return out or None

    def archive(self, ref: str, fmt: str = "zip", prefix: str = "") -> bytes:
        args = ["archive", f"--format={fmt}"]
        if prefix:
            args.append(f"--prefix={prefix}/")
        return self.run(*args, ref).stdout

    def extract(self, ref: str, dest: Path) -> None:
        """Содержимое версии в папку (без .git) — для выгрузки моделей."""
        import io
        import tarfile
        dest.mkdir(parents=True, exist_ok=True)
        data = self.run("archive", "--format=tar", ref).stdout
        with tarfile.open(fileobj=io.BytesIO(data)) as tf:
            try:
                tf.extractall(dest, filter="data")
            except TypeError:  # Python < 3.12
                tf.extractall(dest)

    # ----------------------------------------------- рабочая копия: статус ----
    def status(self) -> dict[str, Any]:
        out = self.run("status", "--porcelain=v2", "--branch", "-z", "--untracked-files=all").stdout.decode(
            "utf-8", "replace")
        info: dict[str, Any] = {"branch": None, "upstream": None, "ahead": 0, "behind": 0, "files": [],
                                "oid": None}
        parts = out.split("\0")
        i = 0
        while i < len(parts):
            line = parts[i]
            i += 1
            if not line:
                continue
            if line.startswith("# branch.head "):
                b = line[14:]
                info["branch"] = None if b == "(detached)" else b
            elif line.startswith("# branch.oid "):
                info["oid"] = None if line[13:] == "(initial)" else line[13:]
            elif line.startswith("# branch.upstream "):
                info["upstream"] = line[18:]
            elif line.startswith("# branch.ab "):
                a, b = line[12:].split()
                info["ahead"], info["behind"] = int(a[1:]), int(b[1:])
            elif line[0] == "1":
                f = line.split(" ", 8)
                info["files"].append(_file_state(f[1], f[8]))
            elif line[0] == "2":
                f = line.split(" ", 9)
                orig = parts[i]
                i += 1
                rec = _file_state(f[1], f[9])
                rec.update({"status": "renamed", "from": orig})
                info["files"].append(rec)
            elif line[0] == "u":
                f = line.split(" ", 10)
                info["files"].append({"path": f[10], "status": "conflict", "staged": False})
            elif line[0] == "?":
                info["files"].append({"path": line[2:], "status": "added", "staged": False, "untracked": True})
        info["dirty"] = bool(info["files"])
        info["merging"] = (self.path / ".git" / "MERGE_HEAD").exists()
        info["conflicts"] = [f["path"] for f in info["files"] if f["status"] == "conflict"]
        if info["merging"]:
            mh = (self.path / ".git" / "MERGE_HEAD").read_text().strip()
            info["merge_from"] = self._name_for(mh)
        info["autosaves"] = self.autosaves()
        return info

    def _name_for(self, sha: str) -> str:
        msg = (self.path / ".git" / "MERGE_MSG")
        if msg.exists():
            text = msg.read_text("utf-8", "replace")
            m = re.search(r"Слияние ветки «([^»]+)»", text) or \
                re.search(r"Merge (?:remote-tracking )?branch '([^']+)'", text)
            if m:
                return m.group(1)
        return sha[:8]

    def autosaves(self) -> dict[str, int]:
        """Отложенные правки по веткам: {ветка: число файлов}."""
        out = self.git("stash", "list", "--format=%gd%x1f%gs", check=False)
        res: dict[str, int] = {}
        for line in out.splitlines():
            ref, _, msg = line.partition(SEP)
            m = re.search(re.escape(AUTOSAVE) + r"(\S+)", msg)
            if m:
                files = self.git("stash", "show", "--include-untracked", "--name-only", ref, check=False)
                res[m.group(1)] = len([x for x in files.splitlines() if x]) or 1
        return res

    # ------------------------------------------- рабочая копия: действия ----
    def save(self, message: str, paths: list[str] | None = None, author: tuple[str, str] | None = None) -> str:
        """Сохранить версию: все изменения (или выбранные файлы) одним коммитом."""
        message = message.strip()
        if not message:
            raise VcsError("Опишите версию: что изменилось")
        if paths:
            self.git("add", "-A", "--", *paths)
        else:
            self.git("add", "-A")
        if not self.git("diff", "--cached", "--name-only") and not (self.path / ".git" / "MERGE_HEAD").exists():
            raise VcsError("Нет изменений для сохранения")
        env = {}
        if author:
            env = {"GIT_AUTHOR_NAME": author[0], "GIT_AUTHOR_EMAIL": author[1],
                   "GIT_COMMITTER_NAME": author[0], "GIT_COMMITTER_EMAIL": author[1]}
        elif not os.environ.get("GIT_AUTHOR_EMAIL") and not self.git("config", "user.email", check=False):
            # git ещё не настроен: версия важнее подписи
            env = {f"GIT_{who}_{k}": v for who in ("AUTHOR", "COMMITTER")
                   for k, v in (("NAME", "cadv"), ("EMAIL", "cadv@localhost"))}
        self.git("commit", "-q", "--no-verify", "-m", signed(message), env=env)
        return self.git("rev-parse", "HEAD")

    def discard(self, paths: list[str]) -> None:
        """Отменить несохранённые правки файлов (новые файлы удаляются)."""
        st = {f["path"]: f for f in self.status()["files"]}
        tracked, untracked = [], []
        for p in paths:
            f = st.get(p)
            if not f:
                continue
            (untracked if f.get("untracked") else tracked).append(p)
        if tracked:
            if self.resolve("HEAD"):
                self.git("restore", "--source=HEAD", "--staged", "--worktree", "--", *tracked)
            else:
                self.git("rm", "-q", "--cached", "--", *tracked, check=False)
        for p in untracked:
            fp = self.path / p
            if fp.is_file() or fp.is_symlink():
                fp.unlink()

    def _autosave(self, branch: str) -> bool:
        if not self.status()["files"]:
            return False
        self.git("stash", "push", "--include-untracked", "-q", "-m", f"{AUTOSAVE}{branch} {time.strftime('%Y-%m-%d %H:%M')}")
        return True

    def _restore_autosave(self, branch: str) -> bool:
        out = self.git("stash", "list", "--format=%gd%x1f%gs", check=False)
        for line in out.splitlines():
            ref, _, msg = line.partition(SEP)
            if re.search(re.escape(AUTOSAVE) + re.escape(branch) + r"(\s|$)", msg):
                proc = self.run("stash", "pop", "-q", ref, check=False)
                if proc.returncode != 0:
                    raise VcsError("Не удалось вернуть отложенные правки ветки: " +
                                   proc.stderr.decode("utf-8", "replace").strip())
                return True
        return False

    def switch(self, branch: str, keep_changes: bool = False) -> dict[str, Any]:
        """Перейти в ветку. Несохранённые правки остаются в своей ветке (откладываются)
        или, если keep_changes, переезжают с вами в новую ветку."""
        st = self.status()
        if st["merging"]:
            raise VcsError("Идёт слияние: завершите или отмените его")
        cur = st["branch"] or "HEAD"
        if branch == cur:
            return {"branch": branch, "saved": False, "restored": False}
        saved = False if keep_changes else self._autosave(cur)
        local = self.resolve(f"refs/heads/{branch}")
        try:
            if local:
                self.git("switch", "-q", branch)
            elif self.resolve(f"refs/remotes/origin/{branch}"):
                self.git("switch", "-q", "--track", f"origin/{branch}")
            else:
                raise VcsError(f"Нет ветки {branch}")
        except VcsError:
            if saved:
                self._restore_autosave(cur)
            raise
        restored = False if keep_changes else self._restore_autosave(branch)
        return {"branch": branch, "saved": saved, "restored": restored}

    def create_branch(self, name: str, start: str | None = None, switch: bool = True,
                      keep_changes: bool = True) -> dict[str, Any]:
        name = check_branch_name(name)
        if self.resolve(f"refs/heads/{name}"):
            raise VcsError(f"Ветка {name} уже есть")
        if not self.resolve("HEAD"):
            raise VcsError("Сначала сохраните первую версию проекта")
        self.git("branch", name, start or "HEAD")
        if switch:
            return self.switch(name, keep_changes=keep_changes)
        return {"branch": name}

    def delete_branch(self, name: str, force: bool = False, remote: bool = False) -> None:
        if self.head_branch() == name:
            raise VcsError("Нельзя удалить ветку, в которой вы находитесь — перейдите в другую")
        if self.resolve(f"refs/heads/{name}"):
            self.git("branch", "-D" if force else "-d", name)
        if remote and self.resolve(f"refs/remotes/origin/{name}"):
            self.net("push", "origin", "--delete", name)

    def rename_branch(self, old: str, new: str) -> None:
        new = check_branch_name(new)
        self.git("branch", "-m", old, new)

    def merge(self, source: str, into: str | None = None, message: str | None = None) -> dict[str, Any]:
        """Слить ветку source в into (по умолчанию в текущую). Конфликты — Conflict с файлами."""
        cur = self.head_branch()
        switched = None
        if into and into != cur:
            switched = self.switch(into)
        st = self.status()
        if st["files"]:
            raise VcsError("Сначала сохраните или отложите изменения")
        src = source if self.resolve(source) else f"origin/{source}"
        if not self.resolve(src):
            raise VcsError(f"Нет ветки {source}")
        target = self.head_branch()
        msg = message or f"Слияние ветки «{source}» в «{target}»"
        proc = self.run("merge", "--no-ff", "-m", msg, src, check=False)
        if proc.returncode != 0:
            st = self.status()
            if st["conflicts"]:
                raise Conflict(f"Конфликт при слиянии {source} → {target}", st["conflicts"])
            raise VcsError("Слияние не удалось: " + (proc.stderr or proc.stdout).decode("utf-8", "replace").strip())
        out = (proc.stdout or b"").decode()
        return {"into": target, "from": source, "sha": self.resolve("HEAD"),
                "up_to_date": "Already up to date" in out, "switched": bool(switched)}

    def resolve_conflict(self, path: str, side: str) -> None:
        """Конфликт файла: оставить свою версию (ours) или из сливаемой ветки (theirs)."""
        if side not in ("ours", "theirs"):
            raise VcsError("side: ours или theirs")
        proc = self.run("checkout", f"--{side}", "--", path, check=False)
        if proc.returncode != 0:  # файл удалён на одной из сторон
            if (self.path / path).exists():
                self.git("rm", "-q", "--", path, check=False)
        else:
            self.git("add", "--", path)

    def finish_merge(self) -> str:
        st = self.status()
        if st["conflicts"]:
            raise VcsError("Остались конфликты: " + ", ".join(st["conflicts"]))
        self.git("commit", "-q", "--no-edit", "--no-verify")
        return self.git("rev-parse", "HEAD")

    def abort_merge(self) -> None:
        self.git("merge", "--abort")

    def restore_version(self, sha: str, message: str | None = None,
                        author: tuple[str, str] | None = None) -> str:
        """Откат: новая версия с содержимым старой. Ничего не теряется — откат тоже можно откатить."""
        if self.status()["files"]:
            raise VcsError("Сначала сохраните или отмените текущие изменения")
        full = self.resolve(sha)
        if not full:
            raise VcsError(f"Нет версии {sha}")
        self.git("read-tree", "-u", "--reset", full)
        subj = self.git("show", "-s", "--format=%s", full)
        if not self.git("diff", "--cached", "--name-only"):
            return self.git("rev-parse", "HEAD")
        return self.save(message or f"Откат к версии {full[:8]} «{subj}»", author=author)

    def reset_to(self, sha: str) -> None:
        """Жёсткий откат ветки (только для ещё не отправленных версий)."""
        self.git("reset", "-q", "--hard", sha)

    # ---------------------------------------------------- синхронизация ----
    def remote_url(self) -> str | None:
        return self.git("remote", "get-url", "origin", check=False) or None

    def fetch(self) -> None:
        self.net("fetch", "-q", "--prune", "origin")

    def pull(self) -> dict[str, Any]:
        """Получить изменения текущей ветки с сервера (слияние, без переписывания истории)."""
        self.fetch()
        br = self.head_branch()
        if not br or not self.resolve(f"refs/remotes/origin/{br}"):
            return {"merged": 0}
        behind = self.ahead_behind(f"origin/{br}", "HEAD")[0]
        if not behind:
            return {"merged": 0}
        stashed = self._autosave(br)
        try:
            proc = self.run("merge", "--no-edit", "-m", f"Слияние изменений с сервера в «{br}»",
                            f"origin/{br}", check=False)
            if proc.returncode != 0:
                st = self.status()
                if st["conflicts"]:
                    raise Conflict(f"Конфликт: на сервере изменили те же файлы в «{br}»", st["conflicts"])
                raise VcsError((proc.stderr or proc.stdout).decode("utf-8", "replace").strip())
        finally:
            if stashed and not (self.path / ".git" / "MERGE_HEAD").exists():
                self._restore_autosave(br)
        return {"merged": behind}

    def push(self, branch: str | None = None) -> dict[str, Any]:
        br = branch or self.head_branch()
        if not br:
            raise VcsError("Не выбрана ветка")
        self.net("push", "-q", "-u", "origin", f"refs/heads/{br}:refs/heads/{br}")
        return {"pushed": br}

    def sync(self) -> dict[str, Any]:
        """Получить и отправить: одна кнопка «Синхронизировать»."""
        got = self.pull()
        sent = self.push()
        return {**got, **sent}


def _rename_target(path: str) -> str:
    m = re.match(r"(.*)\{(.*) => (.*)\}(.*)", path)
    if m:
        return (m.group(1) + m.group(3) + m.group(4)).replace("//", "/")
    return path.split(" => ")[-1]


def _ref_kind(name: str) -> tuple[str | None, str]:
    if name.startswith("refs/heads/"):
        return "branch", name[11:]
    if name.startswith("refs/remotes/"):
        return "remote", name[13:]
    if name.startswith("refs/tags/"):
        return "tag", name[10:]
    return None, name


def _file_state(xy: str, path: str) -> dict[str, Any]:
    x, y = xy[0], xy[1]
    code = y if y != "." else x
    st = {"M": "modified", "A": "added", "D": "deleted", "R": "renamed", "C": "copied", "T": "modified"}.get(code,
                                                                                                            "modified")
    return {"path": path, "status": st, "staged": x != "."}

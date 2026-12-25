"""Одна история на двоих: правки LLM через MCP и правки человека в файлах — отдельные версии git.

Перед правкой LLM несохранённые изменения человека сохраняются своей версией, затем правка LLM
собирается, проверяется и сохраняется своей. Нерабочая правка на диск не попадает. Кто автор,
видно по метке «Cadv-Agent» в сообщении версии: git-автором остаётся человек, от чьего имени работает LLM.
"""

from __future__ import annotations

import contextlib
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterator

from . import gitutil
from .project import Project, ProjectError
from .vcs import AGENT, AGENT_KEY, UNDO_KEY, Repo, VcsError, agent_name

NUMBERING = ".cadv/numbering.yaml"  # номера не переиспользуются, поэтому счётчик не откатываем


def _repo(root: Path) -> Repo | None:
    return Repo(root) if gitutil.is_repo(root) else None


def save_manual(root: Path) -> str | None:
    """Сохранить то, что изменено в файлах мимо MCP, отдельной версией без метки LLM."""
    repo = _repo(root)
    if repo is None:
        return None
    st = repo.status()
    if st["merging"]:
        raise ProjectError("Идёт слияние веток: сначала завершите или отмените его в программе cadv")
    if not st["files"]:
        return None
    token = AGENT.set(None)
    try:
        return repo.save("Правки в файлах: " + _names([f["path"] for f in st["files"]]))
    finally:
        AGENT.reset(token)


def _names(paths: list[str]) -> str:
    out: list[str] = []
    for p in paths:
        bits = p.split("/")
        name = bits[1] if bits[0] in ("parts", "vendor", "releases") and len(bits) > 2 else Path(p).stem
        if name not in out:
            out.append(name)
    return ", ".join(out[:4]) + (f" и ещё {len(out) - 4}" if len(out) > 4 else "")


@contextlib.contextmanager
def by_agent(root: Path, message: str | None = None) -> Iterator[None]:
    """Действие LLM: до него сохраняются правки человека, после — всё изменённое одной версией (если есть message)."""
    save_manual(root)
    token = AGENT.set(agent_name())
    try:
        yield
        repo = _repo(root)
        if message and repo is not None and not repo.status()["merging"] and repo.status()["files"]:
            repo.save(message)
    finally:
        AGENT.reset(token)


def from_cad(project: Project, ref: str, path: Path) -> dict[str, Any]:
    """Принять STEP, который человек правил в CAD, и сохранить версией от его имени."""
    from . import handedit
    save_manual(project.root)
    res = handedit.accept(project, project.part(ref), path)
    repo = _repo(project.root)
    message, paths = res.pop("message", None), res.pop("paths", [])
    if repo is not None and message:
        res["sha"] = repo.save(message, _touched(repo, paths))[:8]
    return res


def _touched(repo: Repo, paths: list[str]) -> list[str]:
    return [f["path"] for f in repo.status()["files"] if f["path"] in paths]


# ------------------------------------------------------- правка текста ----

def version_of(root: Path, text: str) -> str | None:
    """Метка прочитанного текста. Сам текст кладётся в git, чтобы потом слить правки от него."""
    repo = _repo(root)
    if repo is None:
        return None
    return repo.run("hash-object", "-w", "--stdin", input=text.encode("utf-8")).stdout.decode().strip()


def _last_by_agent(repo: Repo, rel: str) -> bool:
    if not repo.resolve("HEAD"):
        return False
    return bool(repo.git("log", "-1", f"--format=%(trailers:key={AGENT_KEY},valueonly)", "--", rel).strip())


def _merge(repo: Repo, mine: str, base: str, theirs: str) -> tuple[str, bool]:
    with tempfile.TemporaryDirectory() as d:
        files = []
        for name, text in (("a", mine), ("b", base), ("c", theirs)):
            p = Path(d) / name
            p.write_bytes(text.encode("utf-8"))
            files.append(str(p))
        r = repo.run("merge-file", "-p", "-L", "сейчас в файле", "-L", "вы читали", "-L", "ваша правка",
                     *files, check=False)
        if r.returncode < 0 or r.returncode > 127:
            raise ProjectError("Не удалось слить правки: " + r.stderr.decode("utf-8", "replace").strip())
        return r.stdout.decode("utf-8"), r.returncode > 0


def apply_edits(text: str, edits: list[dict[str, str]]) -> str:
    """Замены «old → new» по порядку; old должен встречаться ровно один раз."""
    if not edits:
        raise ProjectError("Нет правок: передайте edits=[{\"old\": …, \"new\": …}]")
    for i, e in enumerate(edits, 1):
        if not isinstance(e, dict) or not e.get("old") or "new" not in e:
            raise ProjectError(f"Правка {i}: нужны непустой old и new")
        n = text.count(e["old"])
        if n != 1:
            raise ProjectError(f"Правка {i}: фрагмент встречается {n} раз, нужен ровно один. "
                               + ("Прочитайте код заново" if n == 0 else "Добавьте соседние строки"))
        text = text.replace(e["old"], e["new"])
    return text


def write_source(project: Project, path: Path, make: Callable[[str], str], check: Callable[[], dict[str, Any]],
                 why: str, base: str | None = None, whole: bool = True) -> dict[str, Any]:
    """Записать новый текст скрипта: слить с чужими правками, собрать, сохранить версией.

    make(текущий текст) → новый; whole — текст переписан целиком, тогда нужен base (метка прочитанного),
    если файл после LLM менял человек. check() собирает результат; при его ошибке файл остаётся прежним.
    В ответе check() поле paths — другие изменённые файлы, которые войдут в ту же версию."""
    root = project.root
    rel = path.relative_to(root).as_posix()
    repo = _repo(root)
    with by_agent(root, None):
        old = path.read_text("utf-8") if path.exists() else None
        new = make(old or "")
        merged = False
        if whole and old is not None and repo is not None:
            if base is None:
                if not _last_by_agent(repo, rel):
                    return {"written": False, "version": version_of(root, old),
                            "error": f"{rel} меняли не через эти инструменты. Прочитайте его заново и передайте base, "
                                     "чтобы не затереть чужую правку"}
            elif base != version_of(root, old):
                src = repo.run("cat-file", "blob", base, check=False)
                if src.returncode != 0:
                    return {"written": False, "version": version_of(root, old),
                            "error": "Неизвестный base: прочитайте код заново"}
                new, conflict = _merge(repo, old, src.stdout.decode("utf-8"), new)
                if conflict:
                    return {"written": False, "version": version_of(root, old), "conflict": new,
                            "error": "Пока вы правили, те же строки изменил человек. Покажите ему оба варианта "
                                     "и спросите, какой оставить; затем повторите правку от version"}
                merged = True
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(new, "utf-8")
        try:
            result = check()
        except Exception as e:  # noqa: BLE001 — что бы ни упало, рабочий файл возвращаем
            if path.exists() and path.read_text("utf-8") == new:  # иначе файл уже меняет человек
                if old is None:
                    path.unlink()
                else:
                    path.write_text(old, "utf-8")
            return {"written": False, "built": False, "error": str(e),
                    "note": "файл оставлен прежним, исправьте код и повторите"}
        out: dict[str, Any] = {"written": True, "version": version_of(root, new)}
        if merged:
            out["merged"] = "в файле были правки человека, они сохранены"
        paths = [rel, *result.pop("paths", [])]
        if repo is not None:
            paths = _touched(repo, paths)
            if paths:
                out["sha"] = repo.save(why.strip() or f"Правка {_names([rel])}", paths)[:8]
        return {**out, **result}


# -------------------------------------------------------------- отмена ----

def undo(project: Project) -> dict[str, Any]:
    """Отменить последнюю правку LLM новой версией. Правки человека, сделанные позже, остаются."""
    repo = _repo(project.root)
    if repo is None:
        raise ProjectError("Проект не в git: отменять нечего")
    save_manual(project.root)
    fmt = f"%H%x1f%P%x1f%s%x1f%(trailers:key={AGENT_KEY},valueonly,separator=%x2C)%x1f" \
          f"%(trailers:key={UNDO_KEY},valueonly,separator=%x2C)"
    undone: set[str] = set()
    for line in repo.git("log", "--first-parent", "--max-count=200", f"--format={fmt}").splitlines():
        sha, parents, subject, agent, back = line.split("\x1f")
        if back:
            undone.add(back.strip())
            continue
        if not agent or sha in undone:
            continue
        if len(parents.split()) != 1 or subject.startswith("cadv "):
            raise ProjectError(f"Последнее действие — «{subject}»: выпуски и ветки так не отменяются. "
                               "Можно откатить проект к версии: version_restore")
        break
    else:
        raise ProjectError("Нет правок, которые можно отменить")
    if repo.run("revert", "--no-commit", sha, check=False).returncode != 0:
        repo.git("revert", "--abort", check=False)
        raise ProjectError(f"«{subject}» нельзя отменить отдельно: те же строки меняли позже")
    if repo.git("ls-files", "--", NUMBERING) or (project.root / NUMBERING).exists():
        repo.git("checkout", "HEAD", "--", NUMBERING, check=False)
    token = AGENT.set(agent_name())
    try:
        new = repo.save(f"Отмена: {subject}\n\n{UNDO_KEY}: {sha}")
    except VcsError:
        repo.git("revert", "--quit", check=False)
        raise ProjectError(f"«{subject}» уже ничего не меняет") from None
    finally:
        AGENT.reset(token)
    return {"undone": subject, "sha": new[:8]}

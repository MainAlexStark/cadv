"""История изделия целиком: какие ревизии деталей стояли в каждой версии.

Версия изделия — серия выпусков подряд: каждый `cadv release` — коммит, и
коммиты с перерывом меньше SESSION_GAP (15 мин) считаются одной версией (так выпускают:
несколько деталей за один заход). Для каждой версии берём из дерева git
последнюю основную ревизию каждой детали.

Расстановка деталей — текущая (сборки проекта сейчас). Старые скрипты сборок
не перезапускаются: это минуты на версию, а положение детали меняется редко,
меняется сама деталь. Сайт так и пишет.

Просмотрщик (versions.html) грузит GLB каждой ревизии детали один раз и
расставляет их по матрицам из versions.json — так версии и сравнения ничего
не весят, а узлы отфильтровываются прямо в браузере.
"""

from __future__ import annotations

import re
import subprocess
from typing import Any

from .project import Project

SESSION_GAP = 15 * 60  # с, перерыв между выпусками, после которого начинается новая версия
_MAIN_REV = re.compile(r"^r(\d+)$")


def _git(project: Project, *args: str) -> str:
    return subprocess.run(["git", "-C", str(project.root), *args], capture_output=True, text=True,
                          check=True).stdout


def versions(project: Project) -> list[dict[str, Any]]:
    """[{n, time, commit, revs: {деталь: ревизия}, released: [«FRZ-Z-01.r2», …]}], старые первыми."""
    try:
        log = _git(project, "log", "--reverse", "--format=%H %ct %s", "--", "releases")
    except (subprocess.CalledProcessError, FileNotFoundError):
        return []
    commits = []
    for line in log.splitlines():
        h, t, *subj = line.split(" ", 2)
        commits.append((h, int(t), subj[0] if subj else ""))
    groups: list[list[tuple[str, int, str]]] = []
    for c in commits:
        if groups and abs(c[1] - groups[-1][-1][1]) < SESSION_GAP:
            groups[-1].append(c)
        else:
            groups.append([c])
    out: list[dict[str, Any]] = []
    prev: dict[str, str] = {}
    for g in groups:
        head = g[-1][0]
        revs: dict[str, str] = {}
        for path in _git(project, "ls-tree", "-r", "--name-only", head, "releases").splitlines():
            parts = path.split("/")
            if len(parts) >= 4 and parts[3] == "manifest.json":
                pid, rev = parts[1], parts[2]
                m = _MAIN_REV.match(rev)
                if m and (pid not in revs or int(m.group(1)) > int(revs[pid][1:])):
                    revs[pid] = rev
        released = [f"{p}.{r}" for p, r in sorted(revs.items()) if prev.get(p) != r]
        if not released:
            continue  # коммит в releases/ без новой ревизии (счётчики экземпляров)
        out.append({"n": len(out) + 1, "time": g[-1][1], "commit": head[:10], "revs": revs,
                    "released": released})
        prev = revs
    return out


def _matrix(loc) -> list[float]:
    """Location → 4×4 по столбцам (как Matrix4.fromArray в three.js), мм."""
    t = loc.wrapped.Transformation()
    m = [[t.Value(r, c) for c in range(1, 5)] for r in range(1, 4)] + [[0.0, 0.0, 0.0, 1.0]]
    return [round(m[r][c], 6) for c in range(4) for r in range(4)]


def placements(project: Project, roots: list[str]) -> list[dict[str, Any]]:
    """Все детали изделия на своих местах: [{p: деталь, pin: ревизия|None, m: матрица, name,
    a: путь сборок от корня}] — по пути строится дерево элементов рядом с 3D.

    Обход как у assembly_compound (ходы — верхние значения, вложенные сборки,
    одна деталь на одном месте — один раз), только без геометрии."""
    from .build import default_travel, load_assembly

    seen: set = set()
    out: list[dict[str, Any]] = []

    def walk(key: str, travel: dict[str, float], stack: tuple[str, ...]) -> None:
        if key in stack:
            return
        la = load_assembly(project, key)
        t = {**travel, **default_travel(la, travel)}
        for inst in la.assembly.instances:
            loc = inst.location(t)
            m = _matrix(loc)
            sig = (inst.part_id, tuple(round(x, 2) for x in m))
            if sig in seen:
                continue
            seen.add(sig)
            out.append({"p": inst.part_id, "pin": str(inst.pinned) if inst.pinned else None, "m": m,
                        "loc": inst.loc is not None, "name": inst.name or "", "a": list(stack + (key,))})
        for sub, n in la.assembly.subassemblies:
            for _ in range(n):
                walk(sub, t, stack + (key,))

    for k in roots:
        walk(k, {}, ())
    return out

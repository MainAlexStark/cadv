"""Параметры детали: числа в начале строк part.py («T = 6  # толщина»), которые человек меняет без Python."""

from __future__ import annotations

import ast
import math
from typing import Any

from .project import ProjectError


def _number(node: ast.AST) -> float | int | None:
    sign = 1
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        sign, node = -1, node.operand
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return sign * node.value
    return None


def _find(code: str) -> list[tuple[str, float | int, ast.AST]]:
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        raise ProjectError(f"part.py не читается: {e}") from e
    out: list[tuple[str, float | int, ast.AST]] = []
    count: dict[str, int] = {}
    for st in tree.body:
        if not isinstance(st, ast.Assign) or len(st.targets) != 1:
            continue
        t, v = st.targets[0], st.value
        pairs = (list(zip(t.elts, v.elts)) if isinstance(t, ast.Tuple) and isinstance(v, ast.Tuple)
                 and len(t.elts) == len(v.elts) else [(t, v)])
        for name, val in pairs:
            if isinstance(name, ast.Name):
                count[name.id] = count.get(name.id, 0) + 1
                num = _number(val)
                if num is not None:
                    out.append((name.id, num, val))
    return [x for x in out if count[x[0]] == 1]  # переприсвоенное имя — не параметр


def read(code: str) -> list[dict[str, Any]]:
    lines = code.splitlines()
    res = []
    for name, value, node in _find(code):
        line = lines[node.end_lineno - 1].encode("utf-8")[node.end_col_offset:].decode("utf-8")
        note = line.partition("#")[2].strip()
        res.append({"name": name, "value": value, "note": note, "line": node.lineno})
    return res


def write(code: str, values: dict[str, Any]) -> str:
    """Подставить новые числа, остальной текст не трогать."""
    found = {name: (value, node) for name, value, node in _find(code)}
    lines = code.splitlines(keepends=True)
    edits = []
    for name, raw in values.items():
        if name not in found:
            raise ProjectError(f"Нет параметра {name}")
        try:
            num = float(str(raw).strip().replace(",", "."))
        except ValueError:
            num = math.nan
        if not math.isfinite(num):
            raise ProjectError(f"{name}: нужно число, а не «{raw}»")
        old, node = found[name]
        if num != old:
            text = str(int(num)) if num == int(num) and isinstance(old, int) else repr(num)
            edits.append((node.lineno, node.col_offset, node.end_col_offset, text))
    for ln, a, b, text in sorted(edits, reverse=True):  # с конца: позиции левее не сдвигаются
        s = lines[ln - 1].encode("utf-8")
        lines[ln - 1] = (s[:a] + text.encode() + s[b:]).decode("utf-8")
    return "".join(lines)


def describe(before: str, after: str) -> str:
    old = {p["name"]: p["value"] for p in read(before)}
    return ", ".join(f"{p['name']} {old[p['name']]:g} → {p['value']:g}" for p in read(after)
                     if old.get(p["name"]) != p["value"])

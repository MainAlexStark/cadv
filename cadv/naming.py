"""Обозначения деталей: ПРОЕКТ-УЗЕЛ-НОМЕР.rРЕВИЗИЯ[-ветка].

Примеры: FRZ-Z-03, FRZ-Z-03.r2, FRZ-X-01.r4-z1610, FRZ-X-P01 (покупная).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

PROJECT_RE = re.compile(r"^[A-Z][A-Z0-9]{1,3}$")
NODE_RE = re.compile(r"^[A-Z]{1,2}$")
BRANCH_RE = re.compile(r"^[a-z0-9][a-z0-9_.]*$")

PART_RE = re.compile(
    r"^(?P<project>[A-Z][A-Z0-9]{1,3})-(?P<node>[A-Z]{1,2})-(?P<vendor>P?)(?P<num>\d{2,3})"
    r"(?:\.r(?P<rev>\d+)(?:-(?P<branch>[a-z0-9][a-z0-9_.]*))?)?$"
)
REV_RE = re.compile(r"^r(?P<rev>\d+)(?:-(?P<branch>[a-z0-9][a-z0-9_.]*))?$")


class NamingError(ValueError):
    pass


@dataclass(frozen=True, order=True)
class Rev:
    """Ревизия: номер и, если не main, суффикс ветки."""

    number: int
    branch: str | None = None

    def __str__(self) -> str:
        return f"r{self.number}" + (f"-{self.branch}" if self.branch else "")

    @classmethod
    def parse(cls, text: str) -> "Rev":
        m = REV_RE.match(text.strip())
        if not m:
            raise NamingError(f"Неверная ревизия: {text!r} (ожидается r3 или r3-ветка)")
        return cls(int(m["rev"]), m["branch"])


@dataclass(frozen=True)
class PartNumber:
    project: str
    node: str
    number: int
    vendor: bool = False

    @property
    def id(self) -> str:
        return f"{self.project}-{self.node}-{'P' if self.vendor else ''}{self.number:02d}"

    def __str__(self) -> str:
        return self.id

    def with_rev(self, rev: Rev | None) -> str:
        if rev is None or self.vendor:
            return self.id
        return f"{self.id}.{rev}"

    @classmethod
    def parse(cls, text: str) -> tuple["PartNumber", Rev | None]:
        m = PART_RE.match(text.strip())
        if not m:
            raise NamingError(
                f"Неверное обозначение: {text!r} (ожидается ПРОЕКТ-УЗЕЛ-НОМЕР, например FRZ-Z-03.r2)"
            )
        pn = cls(m["project"], m["node"], int(m["num"]), bool(m["vendor"]))
        rev = Rev(int(m["rev"]), m["branch"]) if m["rev"] else None
        if pn.vendor and rev is not None:
            raise NamingError(f"У покупной детали нет ревизии: {text!r}")
        return pn, rev


def check_project_code(code: str) -> str:
    if not PROJECT_RE.match(code):
        raise NamingError(f"Код проекта — 2–4 латинские заглавные буквы/цифры: {code!r}")
    return code


def check_node(node: str) -> str:
    if not NODE_RE.match(node):
        raise NamingError(f"Узел — 1–2 латинские заглавные буквы: {node!r}")
    return node


def branch_suffix(git_branch: str) -> str:
    """Имя git-ветки → суффикс ревизии (строчные, без слэшей)."""
    s = re.sub(r"[^a-z0-9_.]+", "", git_branch.lower().split("/")[-1])
    if not s or not BRANCH_RE.match(s):
        raise NamingError(f"Из имени ветки {git_branch!r} не получается суффикс ревизии")
    return s


def marking_text(pn: PartNumber, rev: Rev | None) -> str:
    """Текст, наносимый на деталь: «FRZ-Z-02 r3» (через пробел — читается лучше точки)."""
    return pn.id if rev is None or pn.vendor else f"{pn.id} {rev}"

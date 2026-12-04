"""Интерфейсы: именованные размеры, которые деталь отдаёт наружу.

В скрипте детали размеры чужих деталей берутся только через ``iface("HM12.axis_height")``.
Во время сборки cadv записывает, какие интерфейсы и с какими значениями прочитаны —
так строится граф зависимостей и отслеживается устаревание ревизий.

У покупной детали значение может быть задано двумя способами::

    axis_height: {catalog: 25.0, measured: 24.9}

Действующее значение — замер, если он есть, иначе каталог.
"""

from __future__ import annotations

import contextvars
import json
from dataclasses import dataclass, field
from typing import Any


class InterfaceError(KeyError):
    def __str__(self) -> str:  # KeyError по умолчанию добавляет кавычки
        return str(self.args[0]) if self.args else ""


def effective_value(raw: Any) -> Any:
    """Значение интерфейса с учётом пары каталог/замер."""
    if isinstance(raw, dict) and ("catalog" in raw or "measured" in raw):
        if raw.get("measured") is not None:
            return raw["measured"]
        return raw.get("catalog")
    return raw


def canonical(value: Any) -> str:
    """Каноническое представление значения для сравнения ревизий."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


@dataclass
class InterfaceSource:
    """Владелец интерфейсов: покупная или своя деталь."""

    key: str  # имя для iface(): HM12 или FRZ-Z-02
    part_id: str  # постоянный номер детали
    values: dict[str, Any] = field(default_factory=dict)  # сырые (каталог/замер)

    def get(self, name: str) -> Any:
        return effective_value(self.values[name])


class Resolver:
    """Разрешает ``iface("SRC.name")`` и запоминает прочитанное."""

    def __init__(self, sources: dict[str, InterfaceSource]):
        self.sources = sources
        self.reads: dict[str, Any] = {}

    def resolve(self, ref: str) -> Any:
        if "." not in ref:
            raise InterfaceError(f"Ссылка на интерфейс должна быть вида ДЕТАЛЬ.имя: {ref!r}")
        src_key, name = ref.split(".", 1)
        src = self.sources.get(src_key)
        if src is None:
            raise InterfaceError(f"Неизвестный источник интерфейса {src_key!r} в {ref!r}")
        if name not in src.values:
            known = ", ".join(sorted(src.values)) or "—"
            raise InterfaceError(f"У {src_key} нет интерфейса {name!r} (есть: {known})")
        value = src.get(name)
        self.reads[ref] = value
        return value


_current: contextvars.ContextVar[Resolver | None] = contextvars.ContextVar("cadv_resolver", default=None)


def iface(ref: str) -> Any:
    """Получить значение интерфейса другой детали, например ``iface("HM12.axis_height")``."""
    resolver = _current.get()
    if resolver is None:
        raise RuntimeError("iface() работает только при сборке детали через cadv (cadv build)")
    return resolver.resolve(ref)


class use_resolver:
    """Контекст, в котором iface() обращается к данному Resolver."""

    def __init__(self, resolver: Resolver):
        self.resolver = resolver
        self._token: contextvars.Token | None = None

    def __enter__(self) -> Resolver:
        self._token = _current.set(self.resolver)
        return self.resolver

    def __exit__(self, *exc) -> None:
        assert self._token is not None
        _current.reset(self._token)

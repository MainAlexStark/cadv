"""Ядро OpenCascade под build123d: до 0.14 оно ставится пакетом OCP, в новых версиях — nanocct.

Имена классов одинаковые, а объекты разных пакетов несовместимы, поэтому берём то, с которым работает build123d.
"""

from __future__ import annotations

import importlib
import sys
from types import ModuleType


def occ(module: str) -> ModuleType:
    """occ("BRep").BRep_Tool вместо from OCP.BRep import BRep_Tool."""
    import build123d  # noqa: F401 — загружает своё ядро
    return importlib.import_module(f"{'nanocct' if 'nanocct' in sys.modules else 'OCP'}.{module}")

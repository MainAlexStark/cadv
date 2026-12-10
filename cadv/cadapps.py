"""Открыть файл в установленной CAD-программе.

Ищем популярные программы по стандартным местам установки (macOS, Windows, Linux).
Нашли — открываем файл ею; нет — программой по умолчанию для этого типа файла.
"""

from __future__ import annotations

import glob
import os
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Any

SYSTEM = platform.system()  # Darwin, Windows, Linux

_PF = [os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")]
_LAD = os.environ.get("LOCALAPPDATA", "")
_HOME = str(Path.home())

# id, название, форматы (первый — предпочтительный), где искать
APPS: list[dict[str, Any]] = [
    {"id": "fusion", "name": "Autodesk Fusion", "formats": ["step", "iges", "stl"],
     "mac": ["/Applications/Autodesk Fusion.app", "/Applications/Autodesk Fusion 360.app",
             f"{_HOME}/Applications/Autodesk Fusion.app",
             f"{_HOME}/Library/Application Support/Autodesk/webdeploy/production/*/Autodesk Fusion.app",
             f"{_HOME}/Library/Application Support/Autodesk/webdeploy/production/*/Autodesk Fusion 360.app"],
     "win": [f"{_LAD}/Autodesk/webdeploy/production/*/Fusion360.exe", f"{_LAD}/Autodesk/webdeploy/production/*/FusionLauncher.exe"]},
    {"id": "solidworks", "name": "SolidWorks", "formats": ["step", "iges", "stl"],
     "win": [f"{pf}/SOLIDWORKS Corp*/SOLIDWORKS*/SLDWORKS.exe" for pf in _PF]},
    {"id": "kompas", "name": "КОМПАС-3D", "formats": ["step", "iges", "stl"],
     "win": [f"{pf}/ASCON/KOMPAS-3D*/Bin/kompas.exe" for pf in _PF] + [f"{pf}/ASCON/KOMPAS-3D*/Bin/KOMPAS.Exe" for pf in _PF]},
    {"id": "inventor", "name": "Autodesk Inventor", "formats": ["step", "iges", "stl"],
     "win": [f"{pf}/Autodesk/Inventor */Bin/Inventor.exe" for pf in _PF]},
    {"id": "solidedge", "name": "Solid Edge", "formats": ["step", "iges", "stl"],
     "win": [f"{pf}/Siemens/Solid Edge */Program/Edge.exe" for pf in _PF]},
    {"id": "nanocad", "name": "nanoCAD", "formats": ["step", "iges"],
     "win": [f"{pf}/Nanosoft/nanoCAD*/nCad.exe" for pf in _PF]},
    {"id": "tflex", "name": "T-FLEX CAD", "formats": ["step", "iges", "stl"],
     "win": [f"{pf}/Top Systems/T-FLEX CAD*/Program/TFlexCad.exe" for pf in _PF]},
    {"id": "creo", "name": "PTC Creo", "formats": ["step", "iges"],
     "win": [f"{pf}/PTC/Creo */Parametric/bin/parametric.exe" for pf in _PF]},
    {"id": "rhino", "name": "Rhino", "formats": ["step", "iges", "stl"],
     "mac": ["/Applications/Rhino 8.app", "/Applications/Rhino 7.app", "/Applications/Rhinoceros.app"],
     "win": [f"{pf}/Rhino */System/Rhino.exe" for pf in _PF]},
    {"id": "freecad", "name": "FreeCAD", "formats": ["step", "iges", "brep", "stl"],
     "mac": ["/Applications/FreeCAD.app", "/Applications/FreeCAD*.app"],
     "win": [f"{pf}/FreeCAD*/bin/FreeCAD.exe" for pf in _PF] + [f"{_LAD}/Programs/FreeCAD*/bin/FreeCAD.exe"],
     "linux": ["freecad", "FreeCAD", "/usr/bin/freecad", "/snap/bin/freecad"]},
    {"id": "shapr3d", "name": "Shapr3D", "formats": ["step", "stl"], "mac": ["/Applications/Shapr3D.app"]},
    {"id": "plasticity", "name": "Plasticity", "formats": ["step"], "mac": ["/Applications/Plasticity.app"],
     "win": [f"{_LAD}/Programs/plasticity/Plasticity.exe"]},
    {"id": "prusaslicer", "name": "PrusaSlicer", "formats": ["stl", "step"], "kind": "slicer",
     "mac": ["/Applications/PrusaSlicer.app", "/Applications/Original Prusa Drivers/PrusaSlicer.app"],
     "win": [f"{pf}/Prusa3D/PrusaSlicer/prusa-slicer.exe" for pf in _PF], "linux": ["prusa-slicer"]},
    {"id": "bambu", "name": "Bambu Studio", "formats": ["stl", "step"], "kind": "slicer",
     "mac": ["/Applications/BambuStudio.app"], "win": [f"{pf}/Bambu Studio/bambu-studio.exe" for pf in _PF]},
    {"id": "orca", "name": "OrcaSlicer", "formats": ["stl", "step"], "kind": "slicer",
     "mac": ["/Applications/OrcaSlicer.app"], "win": [f"{pf}/OrcaSlicer/orca-slicer.exe" for pf in _PF]},
    {"id": "cura", "name": "UltiMaker Cura", "formats": ["stl"], "kind": "slicer",
     "mac": ["/Applications/UltiMaker Cura.app", "/Applications/Ultimaker Cura.app"],
     "win": [f"{pf}/UltiMaker Cura */UltiMaker-Cura.exe" for pf in _PF]},
]

_cache: list[dict[str, Any]] | None = None


def _find(patterns: list[str]) -> str | None:
    for pat in patterns:
        if "/" not in pat and "\\" not in pat:
            p = shutil.which(pat)
            if p:
                return p
            continue
        hits = sorted(glob.glob(pat), reverse=True)  # свежая версия — последней по имени
        if hits:
            return hits[0]
    return None


def detect(refresh: bool = False) -> list[dict[str, Any]]:
    """Установленные CAD-программы: [{id, name, formats, path}]."""
    global _cache
    if _cache is not None and not refresh:
        return _cache
    key = {"Darwin": "mac", "Windows": "win"}.get(SYSTEM, "linux")
    found = []
    for app in APPS:
        path = _find(app.get(key, []))
        if path:
            found.append({"id": app["id"], "name": app["name"], "formats": app["formats"], "path": path,
                          "kind": app.get("kind", "cad")})
    _cache = found
    return found


def catalog() -> list[dict[str, Any]]:
    return [{"id": a["id"], "name": a["name"], "formats": a["formats"], "kind": a.get("kind", "cad")} for a in APPS]


def open_with(path: Path, app_id: str | None = None) -> str:
    """Открыть файл программой app_id (или программой по умолчанию). Вернуть, чем открыли."""
    path = Path(path)
    app = next((a for a in detect() if a["id"] == app_id), None) if app_id and app_id != "default" else None
    if app_id and app_id != "default" and app is None:
        raise RuntimeError(f"Программа {app_id} не найдена на этом компьютере")
    if SYSTEM == "Darwin":
        cmd = ["open", "-a", app["path"], str(path)] if app else ["open", str(path)]
        subprocess.Popen(cmd)
    elif SYSTEM == "Windows":
        if app:
            subprocess.Popen([app["path"], str(path)], close_fds=True)
        else:
            os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        if app:
            subprocess.Popen([app["path"], str(path)], start_new_session=True)
        else:
            subprocess.Popen(["xdg-open", str(path)], start_new_session=True)
    return app["name"] if app else "программа по умолчанию"


def reveal(path: Path) -> None:
    """Показать файл или папку в Finder / Проводнике."""
    path = Path(path)
    if SYSTEM == "Darwin":
        subprocess.Popen(["open", "-R", str(path)] if path.is_file() else ["open", str(path)])
    elif SYSTEM == "Windows":
        subprocess.Popen(["explorer", f"/select,{path}"] if path.is_file() else ["explorer", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path if path.is_dir() else path.parent)], start_new_session=True)

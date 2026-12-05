"""Операции cadv: status, release, diff, check, bom, where, history, branch, merge.

Одна библиотека для CLI и MCP-сервера.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from build123d import Edge, Shape, Vector, export_step, export_stl, import_step

from . import __version__, gitutil
from .build import (
    BuildError, BuildResult, GeometryCache, LoadedAssembly, build_part, load_assembly,
)
from .interfaces import canonical, effective_value
from .marking import (
    MarkingError, Placement, apply_marking, choose_placement, export_engrave_gcode, export_laser_dxf,
    laser_profile, resolve_font,
    VISIBLE_MAX, rays_blocked, _dir_name,
)
from .naming import Rev, marking_text
from .project import STATUS_RU, Project, ProjectError, Revision, _dump_yaml, _load_yaml


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


# ================================================================ status ====

@dataclass
class PartStatus:
    part_id: str
    name: str
    state: str  # new | changed | stale | refactor | ok | error | vendor
    latest: str | None = None
    current_hash: str | None = None
    released_hash: str | None = None
    stale: dict[str, tuple[Any, Any]] = field(default_factory=dict)
    error: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "part": self.part_id, "name": self.name, "state": self.state, "latest": self.latest,
            "current_hash": self.current_hash, "released_hash": self.released_hash,
            "stale": {k: {"released_with": a, "now": b} for k, (a, b) in self.stale.items()},
            "error": self.error,
        }


STATE_RU = {
    "new": "новая, не выпущена",
    "changed": "геометрия изменена — нужна новая ревизия",
    "stale": "устарела: изменились интерфейсы — требует проверки",
    "refactor": "скрипт изменён, геометрия та же — ревизия не растёт",
    "ok": "без изменений",
    "error": "ошибка сборки",
    "vendor": "покупная",
}


def current_iface_values(project: Project, refs: list[str]) -> dict[str, Any]:
    sources = project.interface_sources()
    out: dict[str, Any] = {}
    for ref in refs:
        key, _, name = ref.partition(".")
        src = sources.get(key)
        out[ref] = effective_value(src.values[name]) if src and name in src.values else "<удалён>"
    return out


def stale_interfaces(project: Project, rev: Revision) -> dict[str, tuple[Any, Any]]:
    """Интерфейсы, значения которых изменились с момента выпуска ревизии (с учётом «проверено»)."""
    used: dict[str, Any] = dict(rev.manifest.get("interfaces", {}))
    acked = project.instances(rev.part_id).get(str(rev.rev), {}).get("checked_interfaces") or {}
    used.update(acked)
    now = current_iface_values(project, list(used))
    return {k: (used[k], now[k]) for k in used if canonical(used[k]) != canonical(now[k])}


def part_status(project: Project, part_id: str, build: bool = True) -> PartStatus:
    part = project.part(part_id)
    if part.vendor:
        return PartStatus(part.id, part.name, "vendor")
    latest = project.latest(part.id)
    st = PartStatus(part.id, part.name, "ok", latest=str(latest.rev) if latest else None,
                    released_hash=latest.manifest.get("geom_hash") if latest else None)
    res: BuildResult | None = None
    if build:
        try:
            res = build_part(project, part)
            st.current_hash = res.geom_hash
        except (BuildError, ProjectError) as e:
            st.state, st.error = "error", str(e)
            return st
    if latest is None:
        st.state = "new"
        return st
    st.stale = stale_interfaces(project, latest)
    if res is not None and res.geom_hash != st.released_hash:
        st.state = "changed"
    elif st.stale:
        st.state = "stale"
    elif res is not None and res.script_hash != latest.manifest.get("script_hash"):
        st.state = "refactor"
    return st


@dataclass
class AssemblyStatus:
    key: str
    name: str
    state: str  # ok | unchecked | stale | error
    reasons: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {"assembly": self.key, "name": self.name, "state": self.state, "reasons": self.reasons}


def _snapshot_path(project: Project, key: str) -> Path:
    return project.root / ".cadv" / "checked" / f"{key}.json"


def assembly_status(project: Project, key: str, part_states: dict[str, PartStatus]) -> AssemblyStatus:
    try:
        la = load_assembly(project, key)
    except (BuildError, ProjectError) as e:
        return AssemblyStatus(key, key, "error", [str(e)])
    reasons = []
    for inst in la.assembly.instances:
        ps = part_states.get(inst.part_id)
        if ps and ps.state in ("changed", "stale", "error") and inst.pinned is None:
            reasons.append(f"{inst.part_id}: {STATE_RU[ps.state]}")
    snap_p = _snapshot_path(project, key)
    if not snap_p.exists():
        return AssemblyStatus(key, la.assembly.name, "unchecked", reasons + ["ещё не проверялась (cadv check)"])
    snap = json.loads(snap_p.read_text("utf-8"))
    now = current_iface_values(project, list(snap.get("interfaces", {})))
    for ref, old in snap.get("interfaces", {}).items():
        if canonical(old) != canonical(now[ref]):
            reasons.append(f"{ref}: {old} → {now[ref]}")
    for pid, h in snap.get("parts", {}).items():
        ps = part_states.get(pid)
        if ps and ps.current_hash and h and ps.current_hash != h:
            reasons.append(f"{pid}: геометрия изменилась после проверки")
    return AssemblyStatus(key, la.assembly.name, "stale" if reasons else "ok", reasons)


def status(project: Project, build: bool = True) -> dict[str, Any]:
    parts = {pid: part_status(project, pid, build) for pid, p in project.parts().items() if not p.vendor}
    asms = {k: assembly_status(project, k, parts) for k in project.assemblies()}
    return {"branch": project.branch(), "parts": parts, "assemblies": asms}


# =============================================================== release ====

def assembly_neighbours(project: Project, part_id: str) -> tuple[list[str], list[list[Shape]]]:
    """Соседи каждого экземпляра детали во всех сборках (во всех крайних положениях ходов),
    в системе координат самой детали — для выбора грани маркировки, видимой везде."""
    cache = GeometryCache(project)
    used: list[str] = []
    sets: list[list[Shape]] = []
    for key in project.assemblies():
        try:
            la = load_assembly(project, key)
        except (BuildError, ProjectError):
            continue
        mine = [i for i in la.assembly.instances if i.part_id == part_id]
        if not mine:
            continue
        used.append(key)
        for inst in mine:
            st: list[Shape] = []
            for travel in la.assembly.travel_corners():
                inv = inst.location(travel).inverse()
                for other in la.assembly.instances:
                    if other is inst:
                        continue
                    try:
                        shape = cache.get(other.part_id, other.pinned)
                    except (BuildError, ProjectError):
                        continue
                    if shape is not None:
                        st.append(shape.moved(other.location(travel)).moved(inv))
            sets.append(st)
    return used, sets


@dataclass
class ReleaseResult:
    part_id: str
    rev: Rev | None
    created: bool
    message: str
    path: Path | None = None
    manifest: dict[str, Any] | None = None


def refresh_assemblies(project: Project, part_id: str) -> str:
    """Перевыгрузить STEP сборок с этой деталью (build/assemblies/), строка для отчёта."""
    from .build import DisplayCache, assemblies_using, export_assembly

    keys = assemblies_using(Project(project.root), part_id)
    if not keys:
        return ""
    cache, done, failed = DisplayCache(Project(project.root)), [], []
    for k in keys:
        try:
            export_assembly(cache.project, k, cache=cache)
            done.append(k)
        except Exception as e:  # noqa: BLE001 — сборка не должна ломать выпуск детали
            failed.append(f"{k}: {e}")
    names = done[0] if len(done) == 1 else "{" + ",".join(done) + "}"
    out = f"\n  сборки обновлены: build/assemblies/{names}.step" if done else ""
    return out + "".join(f"\n  ! сборка не выгрузилась — {f}" for f in failed)


def release(project: Project, part_id: str, force: bool = False, commit: bool = True,
            marking: bool = True, use_assemblies: bool = True,
            export_assemblies: bool = True, push: bool = True) -> ReleaseResult:
    part = project.part(part_id)
    if part.vendor:
        raise ProjectError(f"{part.id} покупная: ревизий нет, внесите замеры (cadv measure)")
    res = build_part(project, part)
    latest = project.latest(part.id)
    if latest and latest.manifest.get("geom_hash") == res.geom_hash and not force:
        stale = stale_interfaces(project, latest)
        if stale:  # геометрия та же при новых интерфейсах: фиксируем, что ревизия проверена
            data = project.instances(part.id)
            rec = data.setdefault(str(latest.rev), {"status": "released"})
            rec.setdefault("checked_interfaces", {}).update({k: v[1] for k, v in stale.items()})
            _dump_yaml(project._instances_path(part.id), data)
            if commit and gitutil.is_repo(project.root):
                gitutil.commit(project.root, [str(project.releases_dir(part.id).relative_to(project.root))],
                               f"cadv: {latest.label} проверена с новыми интерфейсами")
            return ReleaseResult(part.id, latest.rev, False,
                                 f"Геометрия не изменилась: {latest.label} остаётся, отмечена как проверенная "
                                 f"с новыми значениями интерфейсов ({', '.join(stale)})", latest.path, latest.manifest)
        return ReleaseResult(part.id, latest.rev, False,
                             f"Геометрический хэш тот же ({res.geom_hash}): ревизия не растёт, актуальна {latest.label}",
                             latest.path, latest.manifest)

    suffix = project.branch_suffix()
    rev = project.next_rev(part.id, suffix)
    out = project.releases_dir(part.id) / str(rev)
    out.mkdir(parents=True, exist_ok=False)
    text = marking_text(part.pn, rev)
    files: dict[str, str] = {}

    assert res.shape is not None
    export_step(res.shape, str(out / "model_raw.step"))
    files["model_raw.step"] = "геометрия без маркировки"

    placement: Placement | None = None
    cfg = {k: v for k, v in (part.marking or {}).items() if k != "chosen"}
    by_marker = cfg.get("method") == "marker"  # номер пишут маркером: места на детали нет
    if marking and cfg.get("enabled", True) and not by_marker:
        if part.tech == "laser" and cfg.get("face", "auto") == "auto":
            plane, _ = laser_profile(res.shape)
            top = _dir_name(plane.z_dir)
            # лист можно гравировать с любой стороны: обратная идёт в слой ENGRAVE_BACK
            cfg["face"] = f"{top}|{_dir_name(-plane.z_dir)}" if top != "auto" else "auto"
        asm_keys, neighbours = assembly_neighbours(project, part.id) if use_assemblies else ([], [])
        from .site import qr_target
        qr_url = qr_target(project, part.id, rev) if part.tech in ("laser", "print") and cfg.get("qr", True) else None
        try:
            placement = None
            if qr_url:  # с QR; не влезло или место закрыто — без QR
                try:
                    placement = choose_placement(res.shape, text, part.tech, cfg, neighbours, qr_url=qr_url)
                except MarkingError:
                    placement = None
            if placement is None:
                placement = choose_placement(res.shape, text, part.tech, cfg, neighbours)
        except MarkingError as e:
            shutil.rmtree(out)
            raise ProjectError(f"{part.id}: {e}. Задайте marking.face/height в part.yaml или enabled: false") from e
    marked = apply_marking(res.shape, placement, part.tech, cfg) if placement else res.shape
    export_step(marked, str(out / "model.step"))
    files["model.step"] = ("деталь; номер 0,1 мм только для вида, резать по part.dxf" if part.tech == "laser"
                           else "деталь с маркировкой" if placement else "деталь")
    if part.tech == "laser":
        export_laser_dxf(res.shape, placement, str(out / "part.dxf"), cfg)
        files["part.dxf"] = "контур CUT + слой ENGRAVE"
    if part.tech == "print":
        export_stl(marked, str(out / "model.stl"))
        files["model.stl"] = "для слайсера"
    if part.tech == "mill" and placement and resolve_font("mill", cfg) == "stroke":
        g = export_engrave_gcode(placement, str(out / "engrave.nc"), cfg, part.pn.with_rev(rev))
        files["engrave.nc"] = (f"G-код гравировки номера V-фрезой: {g['strokes']} штрихов, "
                               f"~{g['minutes']} мин")

    manifest = {
        "part": part.id,
        "rev": str(rev),
        "label": part.pn.with_rev(rev),
        "name": part.name,
        "tech": part.tech,
        "material": part.material,
        "thickness": part.thickness,
        "fit": part.fit,
        "geom_hash": res.geom_hash,
        "script_hash": res.script_hash,
        "summary": res.summary,
        "interfaces": res.reads,
        "marking": placement.to_json() if placement else (
            {"method": "marker", "text": text} if by_marker and marking else None),
        "branch": project.branch(),
        "source_commit": gitutil.head(project.root) if gitutil.is_repo(project.root) else None,
        "alias_of": None,
        "created": _now(),
        "cadv": __version__,
        "files": {name: {"sha256": _sha(out / name), "what": what} for name, what in files.items()},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), "utf-8")
    shutil.copy2(part.script, out / "part.py")
    data = project.instances(part.id)
    data[str(rev)] = {"status": "released", "ordered": 0, "made": 0, "installed": 0, "removed": 0}
    _dump_yaml(project._instances_path(part.id), data)

    if by_marker and "chosen" in (part.marking or {}):  # старый выбор грани больше не действует
        pyaml = part.path / "part.yaml"
        meta = _load_yaml(pyaml)
        meta.get("marking", {}).pop("chosen", None)
        _dump_yaml(pyaml, meta)
    if placement:  # выбор грани записывается в part.yaml, его можно переопределить
        pyaml = part.path / "part.yaml"
        meta = _load_yaml(pyaml)
        meta.setdefault("marking", {})["chosen"] = placement.to_json()
        _dump_yaml(pyaml, meta)

    if commit and gitutil.is_repo(project.root):
        rel = lambda p: str(p.relative_to(project.root))  # noqa: E731
        sources = project.interface_sources()
        deps = set()
        for r in res.reads:
            pid = sources[r.split(".")[0]].part_id
            deps.add("project.yaml" if pid == project.code else rel(project.part(pid).path))
        gitutil.commit(project.root, [rel(part.path), rel(project.releases_dir(part.id)), *sorted(deps)],
                       f"cadv release {manifest['label']}")
        gitutil.tag(project.root, f"{part.id}/{rev}", f"{manifest['label']} {part.name}")
    msg = f"Выпущена {manifest['label']} (хэш {res.geom_hash})"
    if export_assemblies:
        msg += refresh_assemblies(project, part.id)
    if commit and push:
        msg += push_quiet(project)
    if placement and part.tech == "laser" and placement.normal_vec.dot(laser_profile(res.shape)[0].z_dir) < 0:
        msg += "\n  номер на обратной стороне листа: слой ENGRAVE_BACK в part.dxf"
    return ReleaseResult(part.id, rev, True, msg, out, manifest)


# ================================================================== diff ====

def _summary_for(project: Project, part_id: str, rev: str) -> tuple[str, dict[str, Any], dict[str, Any]]:
    if rev in ("work", "working", "@"):
        res = build_part(project, project.part(part_id), write=False)
        return "рабочая", res.summary or {}, res.reads
    r = project.revision(part_id, rev)
    return str(r.rev), r.manifest["summary"], r.manifest.get("interfaces", {})


def _bbox_size(s: dict[str, Any]) -> list[float]:
    return [round(b - a, 2) for a, b in zip(s["bbox_min"], s["bbox_max"])]


def diff(project: Project, part_id: str, a: str, b: str = "work", svg: Path | None = None) -> dict[str, Any]:
    part = project.part(part_id)
    la, sa, ia = _summary_for(project, part.id, a)
    lb, sb, ib = _summary_for(project, part.id, b)
    key = lambda h: json.dumps(h, sort_keys=True)  # noqa: E731
    ha, hb = {key(h): h for h in sa["holes"]}, {key(h): h for h in sb["holes"]}
    out = {
        "part": part.id, "a": la, "b": lb,
        "volume": {"a": sa["volume"], "b": sb["volume"], "delta": round(sb["volume"] - sa["volume"], 2)},
        "bbox": {"a": _bbox_size(sa), "b": _bbox_size(sb)},
        "center_of_mass": {"a": sa["center_of_mass"], "b": sb["center_of_mass"]},
        "holes_added": [hb[k] for k in hb if k not in ha],
        "holes_removed": [ha[k] for k in ha if k not in hb],
        "interfaces": {k: {"a": ia.get(k), "b": ib.get(k)}
                       for k in sorted(set(ia) | set(ib)) if canonical(ia.get(k)) != canonical(ib.get(k))},
    }
    if svg is not None:
        out["svg"] = str(diff_svg(project, part.id, a, b, svg))
    return out


def _shape_for(project: Project, part_id: str, rev: str) -> Shape:
    if rev in ("work", "working", "@"):
        shape = build_part(project, project.part(part_id), write=False).shape
        assert shape is not None
        return shape
    return import_step(str(project.revision(part_id, rev).path / "model_raw.step"))


def diff_svg(project: Project, part_id: str, a: str, b: str, path: Path) -> Path:
    """Картинка наложения: общее серым, добавленное зелёным, удалённое красным (изометрия)."""
    from build123d import ColorIndex, ExportSVG, LineType

    sa, sb = _shape_for(project, part_id, a), _shape_for(project, part_id, b)
    layers = {"common": (sa & sb, ColorIndex.GRAY), "added": (sb - sa, ColorIndex.GREEN),
              "removed": (sa - sb, ColorIndex.RED)}
    bb = sa.bounding_box().add(sb.bounding_box())
    c = bb.center()
    origin = (c.X + bb.diagonal * 2, c.Y - bb.diagonal * 2, c.Z + bb.diagonal * 2)
    svg = ExportSVG(margin=5, line_weight=0.3)
    for name, (shape, color) in layers.items():
        svg.add_layer(name, line_color=color, line_type=LineType.CONTINUOUS)
        if shape is None or not shape.faces():
            continue
        visible, _hidden = shape.project_to_viewport(origin, viewport_up=(0, 0, 1), look_at=(c.X, c.Y, c.Z))
        if visible:
            svg.add_shape(visible, layer=name)
    path.parent.mkdir(parents=True, exist_ok=True)
    svg.write(str(path))
    return path


# ================================================================= check ====

@dataclass
class CheckIssue:
    level: str  # error | warning
    where: str
    message: str

    def to_json(self) -> dict[str, str]:
        return {"level": self.level, "where": self.where, "message": self.message}


def check_assembly(project: Project, key: str, cache: GeometryCache | None = None,
                   write_snapshot: bool = True) -> list[CheckIssue]:
    issues: list[CheckIssue] = []
    try:
        la = load_assembly(project, key)
    except (BuildError, ProjectError) as e:
        return [CheckIssue("error", key, str(e))]
    cache = cache or GeometryCache(project)
    try:
        corners = la.assembly.travel_corners()
        def allowed(ia, ib, vol):
            keys_a, keys_b = {ia.part_id, ia.name}, {ib.part_id, ib.name}
            for a, b, vmax, _why in la.assembly.allowed:
                if ((a in keys_a and b in keys_b) or (a in keys_b and b in keys_a)) and vol <= vmax:
                    return True
            return False

        for travel in corners:
            placed = []
            for inst in la.assembly.instances:
                shape = cache.get(inst.part_id, inst.pinned)
                if shape is not None:
                    placed.append((inst, inst.name or inst.part_id, shape.moved(inst.location(travel))))
            pos = ", ".join(f"{k}={v}" for k, v in travel.items()) or "положение по умолчанию"
            for i in range(len(placed)):
                for j in range(i + 1, len(placed)):
                    (ia, na, a), (ib, nb, b) = placed[i], placed[j]
                    if a.bounding_box().disjoint(b.bounding_box()):
                        continue
                    common = a & b
                    vol = common.volume if common is not None else 0.0
                    if vol > 0.01 and not allowed(ia, ib, vol):
                        issues.append(CheckIssue("error", key, f"пересечение {na} и {nb}: {vol:.2f} мм³ ({pos})"))
        issues += _check_marking_visibility(project, la, cache)
    except (BuildError, ProjectError) as e:
        issues.append(CheckIssue("error", key, str(e)))
    if write_snapshot and not any(i.level == "error" for i in issues):
        hashes = {}
        for inst in la.assembly.instances:
            part = project.part(inst.part_id)
            if not part.vendor and inst.pinned is None:
                hashes[inst.part_id] = build_part(project, part, write=False).geom_hash
        snap = {"checked": _now(), "interfaces": la.reads, "parts": hashes}
        p = _snapshot_path(project, key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(snap, ensure_ascii=False, indent=2), "utf-8")
    return issues


def _check_marking_visibility(project: Project, la: LoadedAssembly, cache: GeometryCache) -> list[CheckIssue]:
    """Видна ли надпись каждого экземпляра во всех крайних положениях ходов."""
    issues = []
    worst: dict[int, float] = {}
    for travel in la.assembly.travel_corners():
        placed = []
        for idx, inst in enumerate(la.assembly.instances):
            shape = cache.get(inst.part_id, inst.pinned)
            if shape is not None:
                placed.append((idx, inst, shape.moved(inst.location(travel)), inst.location(travel)))
        for idx, inst, _shape, loc in placed:
            part = project.part(inst.part_id)
            if part.vendor:
                continue
            rev = project.revision(part.id, inst.pinned) if inst.pinned else project.latest(part.id)
            mk = (rev.manifest.get("marking") if rev else None) or (part.marking or {}).get("chosen")
            if not mk or "origin" not in mk:  # нет надписи или номер маркером
                continue
            origin = (loc * _pos_loc(mk["origin"])).position  # координаты надписи — в системе детали
            normal = _rot(loc, Vector(*mk["normal"]))
            others = [s for j, _i, s, _l in placed if j != idx]
            worst[idx] = max(worst.get(idx, 0.0), rays_blocked(origin, normal, others))
    for idx, share in worst.items():
        limit = float((project.part(la.assembly.instances[idx].part_id).marking or {}).get("max_hidden", VISIBLE_MAX))
        if share > limit:
            inst = la.assembly.instances[idx]
            part = project.part(inst.part_id)
            mk = (project.latest(part.id).manifest.get("marking") if project.latest(part.id) else None) or {}
            label = part.id + (f" ({inst.name})" if inst.name else "")
            issues.append(CheckIssue("warning", la.key,
                                     f"маркировка {label} на грани {mk.get('face')} закрыта другими деталями "
                                     f"({share:.0%} лучей): номер не виден, перевыпустите деталь (cadv release --force) "
                                     "или задайте marking.face в part.yaml"))
    return issues


def _pos_loc(xyz):
    from build123d import Location
    return Location(tuple(xyz))


def _rot(loc, vec: Vector) -> Vector:
    from build123d import Location
    p0 = (loc * Location((0, 0, 0))).position
    p1 = (loc * Location((vec.X, vec.Y, vec.Z))).position
    return (p1 - p0).normalized()


def check(project: Project, assembly: str | None = None) -> list[CheckIssue]:
    issues: list[CheckIssue] = []
    cache = GeometryCache(project)
    if assembly is None:  # все детали собираются, интерфейсы находятся
        for pid, part in project.parts().items():
            if part.vendor:
                continue
            try:
                build_part(project, part, write=False)
            except (BuildError, ProjectError) as e:
                issues.append(CheckIssue("error", pid, str(e)))
        keys = list(project.assemblies())
    else:
        keys = [assembly]
    for k in keys:
        issues += check_assembly(project, k, cache)
    return issues


# =================================================================== bom ====

def bom(project: Project, assembly: str | None = None) -> list[dict[str, Any]]:
    counts: dict[tuple[str, str | None], int] = {}

    def walk(key: str, mult: int, seen: tuple[str, ...]) -> None:
        if key in seen:
            raise ProjectError(f"Циклическое включение сборок: {' → '.join(seen + (key,))}")
        la = load_assembly(project, key)
        for inst in la.assembly.instances:
            if not inst.bom:
                continue
            k = (inst.part_id, str(inst.pinned) if inst.pinned else None)
            counts[k] = counts.get(k, 0) + inst.count * mult
        for sub, n in la.assembly.subassemblies:
            walk(sub, mult * n, seen + (key,))

    if assembly:
        walk(assembly, 1, ())
    else:  # только верхние сборки, не входящие в другие
        included = set()
        for k in project.assemblies():
            included |= {sub for sub, _ in load_assembly(project, k).assembly.subassemblies}
        for k in project.assemblies():
            if k not in included:
                walk(k, 1, ())
    rows = []
    for (pid, pinned), qty in sorted(counts.items()):
        part = project.part(pid)
        if part.vendor:
            rev_label, state = "—", "покупная"
        elif pinned:
            rev_label, state = pinned, STATUS_RU.get(project.rev_status(pid, Rev.parse(pinned)), "")
        else:
            latest = project.latest(pid)
            rev_label = str(latest.rev) if latest else "не выпущена"
            state = STATUS_RU.get(project.rev_status(pid, latest.rev), "") if latest else "черновик"
        rows.append({
            "part": pid, "label": part.pn.with_rev(Rev.parse(rev_label)) if rev_label.startswith("r") else pid,
            "name": part.name, "rev": rev_label, "qty": qty, "tech": part.tech,
            "material": part.material or "", "article": part.article or "", "seller": part.seller or "",
            "status": state,
        })
    return rows


# ========================================================= where/history ====

def history(project: Project, part_id: str) -> list[dict[str, Any]]:
    part = project.part(part_id)
    inst = project.instances(part.id)
    out = []
    for r in project.revisions(part.id):
        rec = inst.get(str(r.rev), {})
        out.append({
            "rev": str(r.rev), "label": r.manifest.get("label"), "created": r.manifest.get("created"),
            "geom_hash": r.manifest.get("geom_hash"), "branch": r.manifest.get("branch"),
            "alias_of": r.manifest.get("alias_of"), "status": rec.get("status", "released"),
            "counts": {k: rec.get(k, 0) for k in ("ordered", "made", "installed", "removed")},
            "interfaces": r.manifest.get("interfaces", {}),
        })
    return out


def branches_meta(project: Project) -> dict[str, Any]:
    return _load_yaml(project.root / ".cadv" / "branches.yaml")


def where(project: Project, part_id: str) -> dict[str, Any]:
    part = project.part(part_id)
    used_in = []
    for key in project.assemblies():
        try:
            la = load_assembly(project, key)
        except (BuildError, ProjectError):
            continue
        for inst in la.assembly.instances:
            if inst.part_id == part.id:
                used_in.append({"assembly": key, "name": la.assembly.name, "qty": inst.count,
                                "pinned": str(inst.pinned) if inst.pinned else None})
    in_branches = {}
    if gitutil.is_repo(project.root):
        for br in gitutil.branches(project.root):
            revs = gitutil.list_tree(project.root, br, f"releases/{part.id}")
            revs = [r for r in revs if r.startswith("r")]
            if revs:
                in_branches[br] = sorted(revs)
    meta = branches_meta(project)
    hist = history(project, part.id)
    for h in hist:
        suffix = Rev.parse(h["rev"]).branch
        if suffix:
            h["branch_state"] = (meta.get(suffix) or {}).get("state", "open")
    physical = [h for h in hist if h["counts"]["made"] or h["status"] in ("made", "installed")]
    return {
        "part": part.id, "name": part.name, "used_in": used_in, "branches": in_branches,
        "revisions": hist, "physically_made": [h["rev"] for h in physical],
        "status": part_status(project, part.id, build=False).to_json() if not part.vendor else None,
    }


# ======================================================== branch / merge ====

def _save_branches(project: Project, data: dict[str, Any]) -> None:
    _dump_yaml(project.root / ".cadv" / "branches.yaml", data)


def branch_create(project: Project, name: str, goal: str = "") -> dict[str, Any]:
    from .naming import branch_suffix
    suffix = branch_suffix(name)
    if project.branch() != project.main_branch:
        raise ProjectError(f"Ветку создают от {project.main_branch}; сейчас {project.branch()}")
    data = branches_meta(project)
    if suffix in data:
        raise ProjectError(f"Ветка {suffix} уже была ({data[suffix].get('state')})")
    data[suffix] = {"git_branch": name, "goal": goal, "base": gitutil.head(project.root),
                    "created": _now(), "state": "open"}
    _save_branches(project, data)
    gitutil.commit(project.root, [".cadv/branches.yaml"], f"cadv branch {name}: {goal}")
    gitutil.git(project.root, "checkout", "-q", "-b", name)
    return data[suffix]


def branch_close(project: Project, name: str) -> dict[str, Any]:
    from .naming import branch_suffix
    suffix = branch_suffix(name)
    if project.branch() != project.main_branch:
        gitutil.git(project.root, "checkout", "-q", project.main_branch)
    data = branches_meta(project)
    rec = data.setdefault(suffix, {"git_branch": name})
    rec.update({"state": "closed", "closed": _now()})
    _save_branches(project, data)
    gitutil.commit(project.root, [".cadv/branches.yaml"], f"cadv: ветка {name} закрыта без слияния")
    return rec


def merge(project: Project, name: str) -> dict[str, Any]:
    """Слить ветку в main: перенумеровать ревизии r4-ветка → следующая свободная rN, пересобрать, проверить."""
    from .naming import branch_suffix
    suffix = branch_suffix(name)
    if project.branch() != project.main_branch:
        raise ProjectError(f"Сливать нужно, находясь в {project.main_branch}")
    proc = gitutil.git(project.root, "merge", "--no-ff", "--no-edit", name, check=False)
    conflicts = gitutil.git(project.root, "diff", "--name-only", "--diff-filter=U", check=False)
    if conflicts:
        raise ProjectError(f"Конфликт git при слиянии ({conflicts.replace(chr(10), ', ')}). "
                           "Разрешите, закоммитьте и повторите cadv merge.")
    del proc
    project._parts = None
    renumbered = []
    tags = []
    for pdir in sorted((project.root / "releases").iterdir()) if (project.root / "releases").exists() else []:
        if not pdir.is_dir():
            continue
        branch_revs = [r for r in project.revisions(pdir.name) if r.rev.branch == suffix]
        main_aliases = {r.manifest.get("alias_of") for r in project.revisions(pdir.name) if r.rev.branch is None}
        for r in branch_revs:
            if str(r.rev) in main_aliases:
                continue
            new = project.next_rev(pdir.name, None)
            dst = project.releases_dir(pdir.name) / str(new)
            shutil.copytree(r.path, dst)
            m = dict(r.manifest)
            m.update({"rev": str(new), "label": f"{pdir.name}.{new}", "alias_of": str(r.rev),
                      "merged_from": name, "created": _now(),
                      "note": f"маркировка на детали остаётся «{r.manifest.get('label')}»"})
            (dst / "manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), "utf-8")
            inst = project.instances(pdir.name)
            inst[str(new)] = dict(inst.get(str(r.rev), {"status": "released"}))
            _dump_yaml(project._instances_path(pdir.name), inst)
            renumbered.append({"part": pdir.name, "from": str(r.rev), "to": str(new)})
            tags.append((f"{pdir.name}/{new}", f"{pdir.name}.{new} = {r.rev}"))
    data = branches_meta(project)
    data.setdefault(suffix, {"git_branch": name}).update({"state": "merged", "merged": _now()})
    _save_branches(project, data)
    gitutil.commit(project.root, ["releases", ".cadv/branches.yaml"], f"cadv merge {name}: перенумерация ревизий")
    for t, msg in tags:
        gitutil.tag(project.root, t, msg)
    # после слияния — обязательная пересборка и проверка: текст сливается, геометрия может пересечься
    issues = check(project)
    return {"renumbered": renumbered, "issues": [i.to_json() for i in issues]}


def measure(project: Project, ref: str, value: Any) -> dict[str, Any]:
    old, new = project.set_measured(ref, value)
    affected = []
    for pid, part in project.parts().items():
        latest = project.latest(pid) if not part.vendor else None
        if latest and ref in latest.manifest.get("interfaces", {}) and stale_interfaces(project, latest):
            affected.append(latest.label)
    return {"interface": ref, "old": old, "new": new, "stale": affected}


def to_jsonable(obj: Any) -> Any:
    if hasattr(obj, "to_json"):
        return obj.to_json()
    if isinstance(obj, dict):
        return {k: to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, Path):
        return str(obj)
    return obj


__all__ = [
    "status", "part_status", "release", "diff", "check", "bom", "where", "history",
    "branch_create", "branch_close", "merge", "measure", "STATE_RU",
]


# ── сервер проекта (git-remote origin, см. viewer/deploy.sh new-project) ──

def sync(project: Project) -> str:
    """Отправить ветки и теги на сервер проекта; там хук пересоберёт сайт."""
    url = gitutil.remote_url(project.root)
    if not url:
        raise ProjectError("у проекта нет сервера: подключите его (cadv remote ssh://…), "
                           "адрес печатает ./deploy.sh new-project КОД на VPS")
    gitutil.push(project.root)
    site = project.config.get("viewer_url")
    return f"Отправлено на {url}" + (f"; сайт обновится через пару минут: {site}/" if site else "")


def push_quiet(project: Project) -> str:
    """После выпуска: отправить, если сервер есть. Нет сети — выпуск всё равно состоялся."""
    if not gitutil.is_repo(project.root) or not gitutil.remote_url(project.root):
        return ""
    try:
        gitutil.push(project.root)
        return "\n  отправлено на сервер проекта"
    except Exception as e:  # noqa: BLE001 — выпуск важнее отправки
        return f"\n  ! на сервер не отправлено ({str(e).splitlines()[-1][:200]}); повторите: cadv push"


def set_remote(project: Project, url: str, viewer_url: str | None = None, push: bool = True) -> str:
    """Подключить проект к серверу: origin = url, viewer_url в project.yaml, первый push."""
    if gitutil.remote_url(project.root):
        gitutil.git(project.root, "remote", "set-url", "origin", url)
    else:
        gitutil.git(project.root, "remote", "add", "origin", url)
    msg = [f"origin → {url}"]
    if viewer_url:
        viewer_url = viewer_url.rstrip("/")
        path = project.root / "project.yaml"
        lines = path.read_text(encoding="utf-8").splitlines()
        # Правка строкой, а не через YAML: перезапись словаря потеряла бы
        # комментарии в project.yaml, а там их пишет человек.
        for i, line in enumerate(lines):
            if line.lstrip("# ").startswith("viewer_url:"):
                lines[i] = f"viewer_url: {viewer_url}"
                break
        else:
            lines.append(f"viewer_url: {viewer_url}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        gitutil.commit(project.root, ["project.yaml"], f"cadv: сайт проекта {viewer_url}")
        msg.append(f"viewer_url: {viewer_url} (QR на деталях со следующего выпуска)")
    if push:
        gitutil.push(project.root)
        msg.append("ветки и теги отправлены, сайт соберётся на сервере")
    return "\n".join(msg)


INSTALL_URL = "https://raw.githubusercontent.com/MainAlexStark/cadv/master/viewer/install.sh"


def _ssh_key_hint(host: str) -> str:
    home = Path.home() / ".ssh"
    have = any((home / k).exists() for k in ("id_ed25519.pub", "id_ecdsa.pub", "id_rsa.pub"))
    gen = "" if have else "ssh-keygen -t ed25519 -N '' -f ~/.ssh/id_ed25519 && "
    return (f"сервер {host} не пускает по ssh-ключу. Один раз в терминале: {gen}ssh-copy-id {host} "
            "(спросит пароль от VPS из письма хостинга), затем повторите подключение")


def server_connect(project: Project, host: str, domain: str | None = None, run=None) -> str:
    """Подключить проект к своему серверу одним действием.

    host — то, чем вы заходите на VPS по ssh (root@1.2.3.4). Если cadv на нём ещё нет,
    сервер ставится (Docker, Caddy, просмотрщик; без domain — адрес <ip>.sslip.io).
    Затем на сервере создаётся репозиторий проекта и сайт, у проекта появляется origin
    и viewer_url, ветки и теги отправляются. Повторный вызов безопасен.
    """
    import re
    import shlex
    import subprocess

    run = run or subprocess.run
    host = host.strip().removeprefix("ssh://").rstrip("/")
    if "@" not in host:
        host = f"root@{host}"
    ssh = [*gitutil.SSH_OPTS, host]

    def remote(cmd: str, timeout: int) -> str:
        proc = run([*ssh, cmd], capture_output=True, text=True, timeout=timeout)
        if proc.returncode == 255 and ("Permission denied" in proc.stderr or "publickey" in proc.stderr):
            raise ProjectError(_ssh_key_hint(host))
        if proc.returncode != 0:
            tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-8:])
            raise ProjectError(f"на сервере {host} не получилось:\n{tail}")
        return proc.stdout

    steps = []
    deploy = "/opt/cadv/viewer/deploy.sh"
    if remote(f"test -x {deploy} && echo yes || echo no", 60).strip() != "yes":
        # Docker и образ с build123d ставятся минут пять-десять.
        arg = f" -s -- {shlex.quote(domain)}" if domain else ""
        out = remote(f"curl -fsSL {INSTALL_URL} | sh{arg}", 1800)
        steps.append(f"сервер установлен на {host}")
        login = re.search(r"Вход владельца:\s*(.+)", out)
        if login:  # сообщить человеку один раз; потом — ./deploy.sh secrets на сервере
            steps.append(f"вход на сайт: {login.group(1).strip()} (имя / пароль); людей — «пригласи Ивана на сайт»")
    elif domain:
        remote(f"{deploy} {shlex.quote(domain)}", 1800)
        steps.append(f"сервер перенастроен на {domain}")
    out = remote(f"{deploy} new-project {shlex.quote(project.code)}", 600)
    repo = re.search(r"^CADV_REPO=(\S+)", out, re.M)
    site = re.search(r"^CADV_SITE=(\S+)", out, re.M)
    if not repo or not site:
        raise ProjectError("сервер не вернул адрес репозитория — обновите его: ssh "
                           f"{host} {deploy} update")
    # ssh-адрес — тот же, по которому мы зашли: имя из sslip.io или домена
    # дало бы второй вопрос о ключе хоста и лишнюю зависимость от DNS.
    steps.append(set_remote(project, f"ssh://{host}{repo.group(1)}", site.group(1)))
    steps.append(f"сайт проекта: {site.group(1)}/ (первая сборка — несколько минут)")
    return "\n".join(steps)


def _server_host(project: Project) -> str:
    """Сервер проекта — из git-адреса origin (ssh://root@host/…)."""
    import re
    url = gitutil.remote_url(project.root) or ""
    m = re.match(r"ssh://([^/]+)/", url) or re.match(r"([^:/]+@[^:/]+):", url)
    if not m:
        raise ProjectError("проект не подключён к серверу: «подключи проект к серверу 1.2.3.4» (cadv connect)")
    return m.group(1)


def _server_run(project: Project, args: str, run=None, timeout: int = 120) -> str:
    import subprocess
    run = run or subprocess.run
    host = _server_host(project)
    proc = run([*gitutil.SSH_OPTS, host, f"/opt/cadv/viewer/deploy.sh {args}"],
               capture_output=True, text=True, timeout=timeout)
    if proc.returncode == 255 and ("Permission denied" in proc.stderr or "publickey" in proc.stderr):
        raise ProjectError(_ssh_key_hint(host))
    if proc.returncode != 0:
        tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-6:])
        raise ProjectError(f"на сервере {host} не получилось:\n{tail}")
    return proc.stdout


def user_invite(project: Project, name: str, admin: bool = False, run=None) -> str:
    """Пригласить человека на сайт организации: ссылка, по которой он сам задаёт пароль."""
    import re
    import shlex
    out = _server_run(project, f"user-add {shlex.quote(name)}" + (" --admin" if admin else ""), run)
    m = re.search(r"CADV_INVITE=(\S+)", out)
    if not m:
        raise ProjectError("сервер не вернул ссылку: обновите его (ssh … /opt/cadv/viewer/deploy.sh update)")
    return (f"Ссылка для {name}{' (администратор)' if admin else ''}: {m.group(1)}\n"
            "Действует 7 дней; по ней человек сам задаёт пароль. Список людей — на сайте, /admin.")


def users_list(project: Project, run=None) -> list[dict[str, Any]]:
    out = _server_run(project, "users", run)
    return [{"name": n, "admin": rest.strip() == "admin"}
            for n, _, rest in (line.partition("\t") for line in out.splitlines() if line.strip())]

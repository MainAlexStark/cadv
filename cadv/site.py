"""cadv site: статический веб-просмотрщик проекта.

Страница на каждую ревизию (на неё ведёт QR с детали), история детали, дерево узлов,
сборки со спецификацией. Плашка сверху сразу говорит, актуальна ли ревизия.
Только файлы: можно открыть локально, выложить на GitHub Pages или любой хостинг.
"""

from __future__ import annotations

import base64
import datetime as dt
import html
import json
import shutil
from pathlib import Path
from typing import Any

from .naming import Rev
from .project import STATUS_RU, Project, Revision

CSS = """
:root{--fg:#17202c;--mut:#687384;--line:#e4e7ec;--bg:#f5f6f8;--acc:#2456d3;--ok:#1d7a40;--warn:#9a5a00;--bad:#b3261e}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;color:var(--fg);background:var(--bg)}
a{color:var(--acc);text-decoration:none}a:hover{text-decoration:underline}
header{position:sticky;top:0;z-index:5;display:flex;gap:18px;align-items:center;padding:10px 24px;background:#fff;border-bottom:1px solid var(--line)}
header .brand{font-weight:700;color:var(--fg)}header nav a{color:var(--mut);margin-right:14px}
main{max-width:1080px;margin:0 auto;padding:24px}
h1{font-size:26px;line-height:1.2;margin:0}h1 small{font-size:15px;font-weight:400;color:var(--mut);margin-left:8px}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.06em;color:var(--mut);margin:0 0 10px}
.card{background:#fff;border:1px solid var(--line);border-radius:12px;padding:18px 20px;margin:0 0 18px}
.sub{color:var(--mut);margin:6px 0 18px}.mut{color:var(--mut)}
table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top}
tr:last-child td{border-bottom:0}th{font-weight:600;color:var(--mut);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
td.k{color:var(--mut);width:38%}
.banner{padding:14px 18px;border-radius:12px;margin:0 0 18px;font-weight:600}.banner p{margin:4px 0 0;font-weight:400}
.b-ok{background:#e5f4ea;color:var(--ok)}.b-warn{background:#fff3df;color:var(--warn)}.b-bad{background:#fde8e6;color:var(--bad)}
.tag{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:600;background:var(--bg)}
.t-ok{color:var(--ok)}.t-warn{color:var(--warn)}.t-bad{color:var(--bad)}
.tag.t-ok{background:#e5f4ea}.tag.t-warn{background:#fff3df}.tag.t-bad{background:#fde8e6}
.viewer{position:relative;background:linear-gradient(#fbfbfc,#eef0f3);border:1px solid var(--line);border-radius:12px;overflow:hidden;margin:0 0 18px}
model-viewer{display:block;width:100%;height:min(55vh,460px);--poster-color:transparent}
.sw{display:flex;flex-wrap:wrap;gap:6px;padding:10px 12px;border-bottom:1px solid var(--line);background:#fff}
.sw button{font:inherit;font-size:13px;padding:5px 12px;border:1px solid var(--line);border-radius:999px;background:#fff;cursor:pointer;color:var(--fg)}
.sw button.on{background:var(--fg);border-color:var(--fg);color:#fff}
.legend{padding:8px 12px;font-size:13px;color:var(--mut);background:#fff;border-top:1px solid var(--line)}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:18px}@media(max-width:760px){.grid{grid-template-columns:1fr}main{padding:14px}}
.files a{display:inline-block;margin:0 8px 8px 0;padding:7px 14px;border:1px solid var(--line);border-radius:8px;background:#fff;color:var(--fg)}
.files a:hover{border-color:var(--acc);text-decoration:none}
.qr{float:right;width:120px;margin:0 0 8px 16px;text-align:center;font-size:12px;color:var(--mut)}.qr svg{width:100%;height:auto}
details summary{cursor:pointer;color:var(--mut)}details table{margin-top:8px}
img.iso{display:block;max-width:100%;max-height:360px;margin:auto}
code{font:13px ui-monospace,SFMono-Regular,Menlo,monospace}
"""

TECH_RU = {"mill": "фрезер", "laser": "лазер", "print": "3D-печать"}

STATE_TAG = {
    "ok": ("актуальна", "t-ok"), "changed": ("изменена, не выпущена", "t-warn"),
    "stale": ("интерфейсы устарели", "t-bad"), "refactor": ("скрипт переписан", "t-ok"),
    "new": ("не выпущена", "t-warn"), "error": ("ошибка сборки", "t-bad"),
    "unchecked": ("не проверялась", "t-warn"),
}


def _e(x: Any) -> str:
    return html.escape("" if x is None else str(x))


_BRAND = ""
_ORG = ""  # сайт организации (viewer_url …/p/<код>): ссылки «все проекты» и «выйти»


def _page(title: str, body: str, depth: int, extra_head: str = "") -> str:
    up = "../" * depth
    return (f"<!DOCTYPE html><html lang=ru><head><meta charset=utf-8>"
            f"<meta name=viewport content='width=device-width,initial-scale=1'><title>{_e(title)}</title>"
            f"<style>{CSS}</style>{extra_head}</head><body>"
            f"<header><a class=brand href='{up}index.html'>{_e(_BRAND) or 'cadv'}</a>"
            f"<nav><a href='{up}index.html#model'>3D</a><a href='{up}index.html#parts'>Детали</a>"
            f"<a href='{up}index.html#asm'>Сборки</a>"
            + (f"<a href='{_e(_ORG)}'>Все проекты</a><a href='{_e(_ORG)}logout'>Выйти</a>" if _ORG else "")
            + f"</nav></header><main>{body}</main></body></html>")


def _card(title: str, inner: str, anchor: str = "") -> str:
    return f"<section class=card{f' id={anchor}' if anchor else ''}>" + \
        (f"<h2>{title}</h2>" if title else "") + inner + "</section>"


def _kv(rows: list[list[str]]) -> str:
    return "<table>" + "".join(f"<tr><td class=k>{k}</td><td>{v}</td></tr>" for k, v in rows) + "</table>"


def _viewer(views: list[tuple[str, str]], legend: str = "", mv_id: str = "mv") -> str:
    """3D с переключателем: views — (подпись, src). Одна модель — без кнопок."""
    if not views:
        return ""
    sw = ""
    if len(views) > 1:
        sw = "<div class=sw>" + "".join(
            f"<button data-mv={mv_id} data-src='{src}'{' class=on' if i == 0 else ''}>{_e(lbl)}</button>"
            for i, (lbl, src) in enumerate(views)) + "</div>"
    return (f"<div class=viewer>{sw}<model-viewer id={mv_id} src='{views[0][1]}' camera-controls "
            "camera-orbit='-35deg 65deg 70%' shadow-intensity=0.7 exposure=1.05 interaction-prompt=none>"
            "</model-viewer>" + (f"<div class=legend>{legend}</div>" if legend else "") + "</div>")


def _table(header: list[str], rows: list[list[str]]) -> str:
    th = "".join(f"<th>{h}</th>" for h in header)
    tr = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><tr>{th}</tr>{tr}</table>"


def revision_verdict(project: Project, rev: Revision, revs: list[Revision],
                     branches: dict[str, Any]) -> tuple[str, str, list[str]]:
    """(класс плашки, заголовок, пояснения) — актуальна ли ревизия."""
    from .ops import stale_interfaces

    notes: list[str] = []
    m = rev.manifest
    st = project.rev_status(rev.part_id, rev.rev)
    if st == "scrapped":
        return "b-bad", "Ревизия забракована", notes
    alias = m.get("alias_of")
    if rev.rev.branch:
        meta = branches.get(rev.rev.branch) or {}
        state = meta.get("state", "open")
        merged_to = next((r for r in revs if r.manifest.get("alias_of") == str(rev.rev)), None)
        if merged_to:
            return "b-bad", f"Ветка слита: эта ревизия теперь {merged_to.rev}", \
                [f"<a href='{merged_to.rev}.html'>{_e(merged_to.label)}</a>"]
        if state != "open":
            return "b-bad", f"Ветка {rev.rev.branch} закрыта: ревизия не пошла в работу", notes
        notes.append(f"Ревизия ветки-альтернативы {_e(rev.rev.branch)}"
                     + (f": {_e(meta.get('goal'))}" if meta.get("goal") else ""))
    line = [r for r in revs if r.rev.branch == rev.rev.branch]
    newer = [r for r in line if r.rev.number > rev.rev.number]
    if newer:
        last = newer[-1]
        return "b-bad", f"Устарела: актуальна {last.rev}", \
            [f"Новая ревизия: <a href='{last.rev}.html'>{_e(last.label)}</a>"] + notes
    stale = stale_interfaces(project, rev)
    if stale:
        notes += [f"<code>{_e(k)}</code>: при выпуске {_e(a)}, сейчас {_e(b)}" for k, (a, b) in stale.items()]
        return "b-warn", "Последняя, но интерфейсы соседей изменились: нужна проверка", notes
    if alias:
        notes.append(f"Перенесена из ветки ({_e(alias)})")
    return "b-ok", "Актуальная ревизия", notes


def _marking_note(mk: dict[str, Any] | None) -> str:
    if not mk:
        return "нет"
    if mk.get("method") == "marker":
        return f"«{mk.get('text')}» маркером"
    note = f"«{mk.get('text')}» на грани {mk.get('face')}, {mk.get('height')} мм"
    if mk.get("qr"):
        note += f" + QR {mk['qr']['size']} мм"
    return note


def _export_views(src: Path | Any, out_dir: Path, name: str, decal: Any = None,
                  color: Any = None) -> dict[str, str]:
    """GLB для 3D (деталь в своём цвете, номер тёмной «краской») и SVG-изометрия (работает без интернета)."""
    from build123d import Compound, ExportSVG, LineType, export_gltf, import_step

    got: dict[str, str] = {}
    try:
        shape = import_step(str(src)) if isinstance(src, (str, Path)) else src
    except Exception:  # noqa: BLE001
        return got
    try:
        if color is not None:
            shape.color = color
        glb_obj = Compound(children=[shape, decal]) if decal is not None else shape
        export_gltf(glb_obj, str(out_dir / f"{name}.glb"), binary=True,
                    linear_deflection=0.05, angular_deflection=0.3)
        got["glb"] = f"{name}.glb"
    except Exception:  # noqa: BLE001
        pass
    try:
        bb = shape.bounding_box()
        c = bb.center()
        origin = (c.X + bb.diagonal * 2, c.Y - bb.diagonal * 2, c.Z + bb.diagonal * 2)
        visible, hidden = shape.project_to_viewport(origin, viewport_up=(0, 0, 1), look_at=(c.X, c.Y, c.Z))
        svg = ExportSVG(margin=5, line_weight=0.25)
        svg.add_layer("hidden", line_color=(0.75, 0.75, 0.75), line_type=LineType.ISO_DOT)
        svg.add_layer("visible")
        if hidden:
            svg.add_shape(hidden, layer="hidden")
        if visible:
            svg.add_shape(visible, layer="visible")
        svg.write(str(out_dir / f"{name}.svg"))
        got["svg"] = f"{name}.svg"
    except Exception:  # noqa: BLE001
        pass
    return got


def _glb_src(path: Path) -> str:
    """GLB до 3 МБ встраивается в страницу: она открывается и как локальный файл."""
    if path.stat().st_size < 3_000_000:
        return "data:model/gltf-binary;base64," + base64.b64encode(path.read_bytes()).decode()
    return path.name


def _diff_glb(prev: Revision, cur: Revision, out: Path) -> bool:
    """3D-разница ревизий: общее серым, добавленное зелёным, снятое красным."""
    from build123d import Color, Compound, export_gltf, import_step

    try:
        sa = import_step(str(prev.path / "model_raw.step"))
        sb = import_step(str(cur.path / "model_raw.step"))
        kids = []
        for shape, color, label in ((sa & sb, (0.72, 0.74, 0.77, 0.55), "общее"),
                                    (sb - sa, (0.13, 0.65, 0.3, 1.0), "добавлено"),
                                    (sa - sb, (0.85, 0.2, 0.18, 1.0), "снято")):
            if shape is not None and shape.solids():
                shape.color, shape.label = Color(*color), label
                kids.append(shape)
        if not kids:
            return False
        export_gltf(Compound(children=kids), str(out), binary=True,
                    linear_deflection=0.05, angular_deflection=0.3)
        return True
    except Exception:  # noqa: BLE001 — без 3D-разницы страница всё равно полезна
        return False


def _diff_rows(project: Project, pid: str, prev: Revision, cur: Revision) -> list[list[str]]:
    from .ops import diff

    d = diff(project, pid, str(prev.rev), str(cur.rev))
    rows = []
    v = d["volume"]
    if abs(v["delta"]) > 0.01:
        rows.append(["объём, мм³", f"{v['a']:.1f} → {v['b']:.1f} ({v['delta']:+.1f})"])
    if d["bbox"]["a"] != d["bbox"]["b"]:
        rows.append(["габарит, мм", f"{' × '.join(map(str, d['bbox']['a']))} → {' × '.join(map(str, d['bbox']['b']))}"])
    if d["holes_added"] or d["holes_removed"]:
        rows.append(["отверстия", f"+{len(d['holes_added'])} / −{len(d['holes_removed'])}"])
    for k, ab in d["interfaces"].items():
        rows.append([f"<code>{_e(k)}</code>", f"{_e(ab['a'])} → {_e(ab['b'])}"])
    for key, name in (("material", "материал"), ("thickness", "толщина"), ("fit", "посадка")):
        a, b = prev.manifest.get(key), cur.manifest.get(key)
        if a != b:
            rows.append([name, f"{_e(a or '—')} → {_e(b or '—')}"])
    return [[_e(a) if not a.startswith("<") else a, b if "<" in b else _e(b)] for a, b in rows]


SWITCH_JS = """<script>
document.querySelectorAll('[data-mv]').forEach(b=>b.onclick=()=>{
 const mv=document.getElementById(b.dataset.mv); mv.src=b.dataset.src;
 b.parentElement.querySelectorAll('button').forEach(x=>x.classList.toggle('on',x===b));});
</script>"""


def _qr_svg(url: str) -> str:
    import io

    import segno
    # segno пишет SVG байтами (encoding по умолчанию utf-8): в StringIO это TypeError
    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="svg", scale=4, border=2, xmldecl=False, svgns=True)
    return buf.getvalue().decode("utf-8")


MODEL_VIEWER = ("<script type=module "
                "src='https://ajax.googleapis.com/ajax/libs/model-viewer/4.0.0/model-viewer.min.js'></script>")


_PN = __import__("re").compile(r"^[A-Z0-9]+-([A-Z0-9]+)-")


def _part_nodes(comp) -> dict[str, list]:
    """Детали сборки по узлам проекта (буква в номере: SLD-R-01 → R), уже на своих местах."""
    out: dict[str, list] = {}

    def walk(c):
        m = _PN.match(getattr(c, "label", "") or "")
        if m:
            out.setdefault(m.group(1), []).append(c)
            return
        for ch in getattr(c, "children", ()) or ():
            walk(ch)
    walk(comp)
    return out


def _num(x: Any) -> str:
    return f"{x:g}" if isinstance(x, float) else _e(x)


def _iface_value(v: Any) -> str:
    """{catalog: 25, measured: 24.9} → «24.9 замер (каталог 25)»: человеку важно, откуда число."""
    if not isinstance(v, dict):
        return _num(v)
    if v.get("measured") is not None:
        cat = f" <span class=mut>(каталог {_num(v['catalog'])})</span>" if v.get("catalog") is not None else ""
        return f"{_num(v['measured'])} замер{cat}"
    return f"{_num(v.get('catalog'))} <span class=mut>по каталогу</span>"


def _glb(shape, path: Path) -> str | None:
    from build123d import export_gltf
    try:
        export_gltf(shape, str(path), binary=True, linear_deflection=0.1, angular_deflection=0.4)
        return _glb_src(path)
    except Exception:  # noqa: BLE001 — без 3D страница всё равно полезна
        return None


def _root_assemblies(project: Project) -> list[str]:
    from .build import load_assembly
    keys = list(project.assemblies())
    inner: set[str] = set()
    for k in keys:
        try:
            inner |= {sub for sub, _ in load_assembly(project, k).assembly.subassemblies}
        except Exception:  # noqa: BLE001
            pass
    return [k for k in keys if k not in inner]


def _assembly_views(project: Project, key: str, disp: Any, out_dir: Path) -> tuple[list, Any]:
    """GLB сборки в крайних положениях ходов (кнопки «x мин / x макс») и STEP для скачивания."""
    from build123d import export_step

    from .build import assembly_compound, load_assembly, step_utf8_fix
    la = load_assembly(project, key)
    variants = [("", None)]
    if la.assembly.travels:
        hi = {k: r[1] for k, r in la.assembly.travels.items()}
        lo = {k: r[0] for k, r in la.assembly.travels.items()}
        names = ", ".join(la.assembly.travels)
        variants = [(f"{names}: макс.", hi), (f"{names}: мин.", lo)]
    views, main = [], None
    for i, (lbl, t) in enumerate(variants):
        comp = assembly_compound(project, key, t, cache=disp)
        if i == 0:
            main = comp
            try:
                export_step(comp, str(out_dir / f"{key}.step"))
                step_utf8_fix(out_dir / f"{key}.step")
            except Exception:  # noqa: BLE001
                pass
        src = _glb(comp, out_dir / f"{key}{'' if i == 0 else '.lo'}.glb")
        if src:
            views.append((lbl or "сборка", src))
    return views, main


def build_site(project: Project, out: Path | str = "site", build: bool = True,
               models: bool = True) -> dict[str, Any]:
    """Собрать сайт в out. build=False — не пересобирать детали (статус по манифестам)."""
    global _BRAND, _ORG
    from .ops import bom, branches_meta, status, where

    out = Path(out)
    if not out.is_absolute():
        out = project.root / out
    out.mkdir(parents=True, exist_ok=True)
    from .build import DisplayCache, part_color

    _BRAND = f"{project.code} · {project.name}"
    vu = str(project.config.get("viewer_url") or "")
    _ORG = vu.split("/p/")[0] + "/" if "/p/" in vu else ""
    disp = DisplayCache(project)
    st = status(project, build=build)
    branches = branches_meta(project)
    parts = project.parts()
    pages = 0
    summary: dict[str, Any] = {"project": project.code, "generated": dt.datetime.now(dt.timezone.utc)
                               .replace(microsecond=0).isoformat(), "parts": {}, "assemblies": {}}

    def used_in(pid: str) -> str:
        w = where(project, pid)
        rows = [[f"<a href='../assemblies/{_e(u['assembly'])}.html'>{_e(u['name'])}</a>", _e(u["qty"]),
                 _e(u["pinned"] or "последняя")] for u in w["used_in"]]
        return _table(["сборка", "шт.", "ревизия"], rows) if rows else "<p class=mut>не входит в сборки</p>"

    # ---- детали и ревизии -------------------------------------------------
    for pid, part in parts.items():
        d = out / pid
        d.mkdir(exist_ok=True)
        if part.vendor:
            views = {}
            if models:
                try:
                    shape, _ = disp.get(pid)
                    views = _export_views(shape, d, "model", None, part_color(part, project))
                except Exception:  # noqa: BLE001
                    views = {}
            ifs = [[f"<code>{_e(part.key)}.{_e(k)}</code>", _iface_value(v)] for k, v in (part.interfaces or {}).items()]
            buy = [["артикул", _e(part.article or "—")], ["продавец", _e(part.seller or "—")]]
            body = (f"<h1>{_e(pid)}<small>{_e(part.name)}</small></h1><p class=sub>Покупная деталь</p>"
                    + (_viewer([("", _glb_src(d / views["glb"]))]) if views.get("glb") else "")
                    + "<div class=grid>" + _card("Покупка", _kv(buy))
                    + _card("Размеры для соседних деталей", _table(["интерфейс", "значение"], ifs) if ifs
                            else "<p class=mut>нет</p>") + "</div>"
                    + _card("Где стоит", used_in(pid)))
            (d / "index.html").write_text(_page(pid, body + SWITCH_JS, 1, MODEL_VIEWER if views.get("glb") else ""),
                                          "utf-8")
            summary["parts"][pid] = {"vendor": True, "name": part.name}
            pages += 1
            continue
        revs = project.revisions(pid)
        used_html = used_in(pid)
        rows = []
        for r in revs:
            cls, head, _ = revision_verdict(project, r, revs, branches)
            rec = project.instances(pid).get(str(r.rev), {})
            rows.append([f"<a href='{r.rev}.html'>{_e(r.rev)}</a>", _e((r.manifest.get("created") or "")[:10]),
                         _e(STATUS_RU.get(rec.get("status", "released"))), _e(rec.get("made", 0)),
                         f"<span class='{cls.replace('b-', 't-')}'>{_e(head)}</span>"])
        for r in revs:
            cls, head, notes = revision_verdict(project, r, revs, branches)
            m = r.manifest
            views = {}
            if models:
                try:
                    shown, _ = disp.get(pid, r.rev)
                    views = _export_views(shown, d, str(r.rev), disp.decal(pid, r.rev), part_color(part, project))
                except Exception:  # noqa: BLE001
                    views = _export_views(r.path / "model.step", d, str(r.rev))
            for f in m.get("files", {}):
                if (r.path / f).exists() and f != "model_raw.step":
                    shutil.copy2(r.path / f, d / f"{r.rev}.{f}")
            ifs = [[f"<code>{_e(k)}</code>", _e(v)] for k, v in (m.get("interfaces") or {}).items()]
            s = m.get("summary") or {}
            size = " × ".join(f"{b - a:.1f}" for a, b in zip(s.get("bbox_min", []), s.get("bbox_max", [])))
            rec = project.instances(pid).get(str(r.rev), {})
            props = [["изготовление", _e(TECH_RU.get(m.get("tech"), m.get("tech")))],
                     ["материал", _e(m.get("material") or "не задан")
                      + (f", {_e(m.get('thickness'))} мм" if m.get("thickness") else "")],
                     ["габарит, мм", _e(size)], ["номер на детали", _e(_marking_note(m.get("marking")))],
                     ["статус", _e(STATUS_RU.get(rec.get("status", "released")))],
                     ["изготовлено / установлено", f"{_e(rec.get('made', 0))} / {_e(rec.get('installed', 0))}"],
                     ["выпущена", _e((m.get("created") or "")[:16].replace("T", " "))]]
            tech = [["объём, мм³", _e(round(s["volume"], 1) if "volume" in s else "")],
                    ["геометрический хэш", f"<code>{_e(m.get('geom_hash'))}</code>"],
                    ["коммит", f"<code>{_e((m.get('source_commit') or '')[:10])}</code>"]] + ifs
            files = "".join(f"<a href='{r.rev}.{_e(f)}' download title='{_e(v.get('what'))}'>{_e(f)}</a>"
                            for f, v in m.get("files", {}).items() if f != "model_raw.step")
            # что изменилось относительно предыдущей ревизии той же линии (main или ветки)
            line = [x for x in revs if x.rev.branch == r.rev.branch and x.rev.number < r.rev.number]
            prev = line[-1] if line else (revs[revs.index(r) - 1] if revs.index(r) > 0 else None)
            mv, legend, changes = [], "", ""
            if views.get("glb"):
                mv.append((str(r.rev), _glb_src(d / views["glb"])))
            if prev is not None:
                rows_d = []
                try:
                    rows_d = _diff_rows(project, pid, prev, r)
                except Exception:  # noqa: BLE001
                    pass
                if models and mv and (d / f"{prev.rev}.glb").exists() and \
                        _diff_glb(prev, r, d / f"{r.rev}.diff.glb"):
                    mv = [(f"что изменилось с {prev.rev}", _glb_src(d / f"{r.rev}.diff.glb")), mv[0],
                          (str(prev.rev), _glb_src(d / f"{prev.rev}.glb"))]
                    legend = "серое — без изменений, зелёное — добавлено, красное — снято"
                changes = _card(f"Изменения с <a href='{prev.rev}.html'>{prev.rev}</a>",
                                _table(["", f"{prev.rev} → {r.rev}"], rows_d) if rows_d else
                                "<p class=mut>форма та же: ревизия из-за номера, материала или ветки</p>")
            qr = ""
            if project.config.get("viewer_url"):
                url = f"{str(project.config['viewer_url']).rstrip('/')}/{pid}/{r.rev}.html"
                qr = f"<div class=qr>{_qr_svg(url)}QR этой страницы</div>"
            nav = " · ".join(f"<a href='{x.rev}.html'>{x.rev}</a>" if x is not r else f"<b>{x.rev}</b>" for x in revs)
            body = (f"<div class='banner {cls}'>{_e(head)}" + "".join(f"<p>{n}</p>" for n in notes) + "</div>"
                    + qr + f"<h1>{_e(m.get('label'))}<small>{_e(m.get('name'))}</small></h1>"
                    + f"<p class=sub>ревизии: {nav} · <a href='index.html'>история</a></p>"
                    + _viewer(mv, legend)
                    + (f"<section class='card files'><h2>Файлы для изготовления</h2>{files}</section>" if files else "")
                    + "<div class=grid>" + _card("Деталь", _kv(props)) + (changes or _card("Где стоит", used_html))
                    + "</div>" + (_card("Где стоит", used_html) if changes else "")
                    + _card("", "<details><summary>Технические подробности</summary>" + _kv(tech) + "</details>"))
            (d / f"{r.rev}.html").write_text(_page(m.get("label", pid), body + SWITCH_JS, 1,
                                                   MODEL_VIEWER if mv else ""), "utf-8")
            pages += 1
        ps = st["parts"].get(pid)
        tag, tcls = STATE_TAG.get(ps.state if ps else "new", ("", ""))
        latest = project.latest(pid, suffix=None)
        head_mv = [("", _glb_src(d / f"{latest.rev}.glb"))] if latest and (d / f"{latest.rev}.glb").exists() else []
        body = (f"<h1>{_e(pid)}<small>{_e(part.name)}</small></h1>"
                f"<p class=sub><span class='tag {tcls}'>{_e(tag)}</span> · {_e(TECH_RU.get(part.tech, part.tech))} · "
                f"{_e(part.material or 'материал не задан')}"
                + (f" · <a href='{latest.rev}.html'>последняя ревизия {latest.rev}</a>" if latest else "") + "</p>"
                + (f"<div class='banner b-bad'>{_e(ps.error)}</div>" if ps and ps.error else "")
                + _viewer(head_mv)
                + _card("Ревизии", _table(["ревизия", "дата", "статус", "изготовлено", ""], rows) if rows
                        else "<p class=mut>ещё не выпускалась</p>")
                + _card("Где стоит", used_html))
        (d / "index.html").write_text(_page(pid, body + SWITCH_JS, 1, MODEL_VIEWER if head_mv else ""), "utf-8")
        pages += 1
        summary["parts"][pid] = {**(ps.to_json() if ps else {}), "revisions": [str(r.rev) for r in revs]}

    # ---- сборки -----------------------------------------------------------
    ad = out / "assemblies"
    ad.mkdir(exist_ok=True)
    asm_rows, comps = [], {}
    for key, ast in st["assemblies"].items():
        tag, tcls = STATE_TAG.get(ast.state, (ast.state, ""))
        try:
            rows = bom(project, key)
        except Exception as e:  # noqa: BLE001
            rows, ast.reasons = [], ast.reasons + [str(e)]
        brows = [[f"<a href='../{_e(r['part'])}/{_e(r['rev']) + '.html' if r['rev'].startswith('r') else 'index.html'}'>"
                  f"{_e(r['label'])}</a>", _e(r["name"]), _e(r["qty"]), _e(r["material"] or r["article"]),
                  _e(r["status"])] for r in rows]
        views = []
        if models:
            try:
                views, comps[key] = _assembly_views(project, key, disp, ad)
            except Exception as e:  # noqa: BLE001
                ast.reasons = ast.reasons + [f"3D не собралась: {e}"]
        step = f"<a href='{key}.step' download>{_e(key)}.step</a>" if (ad / f"{key}.step").exists() else ""
        body = (f"<h1>{_e(ast.name)}<small>сборка {_e(key)}</small></h1>"
                f"<p class=sub><span class='tag {tcls}'>{_e(tag)}</span></p>"
                + "".join(f"<div class='banner b-warn'>{_e(x)}</div>" for x in ast.reasons)
                + _viewer(views, "номера деталей видны на самих деталях")
                + (f"<section class='card files'><h2>Скачать</h2>{step}</section>" if step else "")
                + _card("Спецификация", _table(["обозначение", "наименование", "шт.", "материал / артикул", "статус"],
                                               brows)))
        (ad / f"{key}.html").write_text(_page(ast.name, body + SWITCH_JS, 1, MODEL_VIEWER if views else ""), "utf-8")
        pages += 1
        asm_rows.append([f"<a href='assemblies/{_e(key)}.html'>{_e(ast.name)}</a>", _e(len(rows)),
                         f"<span class='tag {tcls}'>{_e(tag)}</span>"])
        summary["assemblies"][key] = ast.to_json()

    # ---- главная: 3D проекта целиком и по узлам, все детали одной таблицей --
    hero = []
    roots = [k for k in _root_assemblies(project) if k in comps]
    if models and roots:
        from build123d import Compound
        whole = comps[roots[0]] if len(roots) == 1 else Compound(children=[comps[k] for k in roots])
        src = _glb(whole, out / "project.glb")
        if src:
            hero.append(("весь проект", src))
        for node, shapes in sorted(_part_nodes(whole).items()):
            src = _glb(Compound(children=shapes), out / f"node-{node}.glb")
            if src:
                hero.append((f"{node} · {project.nodes.get(node, '')}", src))
    prow = []
    for pid in sorted(parts, key=lambda x: (parts[x].pn.node, parts[x].vendor, x)):
        part = parts[pid]
        node = f"{_e(part.pn.node)} <span class=mut>{_e(project.nodes.get(part.pn.node, ''))}</span>"
        if part.vendor:
            prow.append([f"<a href='{pid}/index.html'>{_e(pid)}</a>", _e(part.name), node,
                         f"покупная{' · ' + _e(part.article) if part.article else ''}", "", ""])
            continue
        ps = st["parts"].get(pid)
        tag, tcls = STATE_TAG.get(ps.state if ps else "new", ("", ""))
        latest = project.latest(pid, suffix=None)
        prow.append([f"<a href='{pid}/index.html'>{_e(pid)}</a>", _e(part.name), node,
                     f"{_e(TECH_RU.get(part.tech, part.tech))} · {_e(part.material or '—')}",
                     f"<a href='{pid}/{latest.rev}.html'>{latest.rev}</a>" if latest else "—",
                     f"<span class='tag {tcls}'>{_e(tag)}</span>"])
    body = (f"<h1>{_e(project.name)}<small>{_e(project.code)}</small></h1>"
            f"<p class=sub>{len(parts)} деталей · ветка {_e(st['branch'])} · обновлено "
            f"{_e(summary['generated'][:16].replace('T', ' '))} UTC</p>"
            + (f"<div id=model>{_viewer(hero, 'вращать — мышью или пальцем, узлы — кнопками сверху')}</div>" if hero else "")
            + _card("Детали", _table(["обозначение", "наименование", "узел", "изготовление", "ревизия", "состояние"],
                                     prow), "parts")
            + (_card("Сборки", _table(["сборка", "позиций", "состояние"], asm_rows), "asm") if asm_rows else ""))
    (out / "index.html").write_text(_page(project.name, body + SWITCH_JS, 0, MODEL_VIEWER if hero else ""), "utf-8")
    pages += 1
    from .ops import to_jsonable
    (out / "status.json").write_text(json.dumps(to_jsonable(summary), ensure_ascii=False, indent=2), "utf-8")
    return {"out": str(out), "pages": pages, "parts": len(parts), "assemblies": len(asm_rows)}


def qr_target(project: Project, part_id: str, rev: Rev | str) -> str | None:
    viewer = project.config.get("viewer_url")
    return f"{str(viewer).rstrip('/')}/{part_id}/{rev}.html" if viewer else None


def publish(project: Project, target: str | None = None, build: bool = True,
            out: Path | str = "build/site") -> dict[str, Any]:
    """Собрать сайт и залить на VPS просмотрщика (viewer/deploy.sh) по ssh.

    target — project.yaml → viewer_publish: user@host:/opt/cadv/viewer/sites/frz
    (печатает ./deploy.sh secrets на VPS). rsync --delete: на сервере ровно то,
    что собрано, без страниц удалённых деталей."""
    import shutil
    import subprocess

    target = target or project.config.get("viewer_publish")
    if not target or ":" not in str(target):
        raise ValueError("Куда заливать: viewer_publish: user@host:/путь/sites/<код> в project.yaml "
                         "(адрес печатает ./deploy.sh secrets на VPS) или cadv publish --to …")
    res = build_site(project, out, build=build)
    src = res["out"].rstrip("/") + "/"
    dest = str(target).rstrip("/") + "/"
    host, _, path = dest.partition(":")
    subprocess.run(["ssh", host, "mkdir", "-p", path], check=True)
    if shutil.which("rsync"):
        cmd = ["rsync", "-az", "--delete", "--chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r", src, dest]
    else:  # без rsync: scp не удаляет лишнее, но заливает
        cmd = ["scp", "-rq", src + ".", dest]
    subprocess.run(cmd, check=True)
    url = project.config.get("viewer_url")
    return {**res, "published": dest, "url": url}

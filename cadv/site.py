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
:root{--fg:#1d2430;--mut:#6b7380;--line:#e3e6ea;--bg:#f7f8fa;--ok:#1f7a3f;--warn:#a35c00;--bad:#b3261e}
*{box-sizing:border-box}body{margin:0;font:15px/1.45 -apple-system,Segoe UI,Roboto,sans-serif;color:var(--fg);background:#fff}
header{padding:10px 20px;border-bottom:1px solid var(--line);background:var(--bg)}header a{color:var(--fg);text-decoration:none;font-weight:600}
main{max-width:1000px;margin:0 auto;padding:20px}h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:28px 0 8px}
.mut{color:var(--mut)}table{border-collapse:collapse;width:100%;margin:6px 0}td,th{text-align:left;padding:5px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-weight:600;color:var(--mut);font-size:13px}a{color:#0b57d0}
.banner{padding:14px 18px;border-radius:8px;margin:0 0 18px;font-weight:600}.banner p{margin:4px 0 0;font-weight:400}
.b-ok{background:#e6f4ea;color:var(--ok)}.b-warn{background:#fff4e0;color:var(--warn)}.b-bad{background:#fde7e6;color:var(--bad)}
.tag{display:inline-block;padding:1px 7px;border-radius:10px;font-size:12px;background:var(--bg);border:1px solid var(--line)}
.t-ok{color:var(--ok)}.t-warn{color:var(--warn)}.t-bad{color:var(--bad)}
.view{display:flex;gap:16px;flex-wrap:wrap}.view>*{flex:1 1 300px;min-height:300px;border:1px solid var(--line);border-radius:8px;background:var(--bg)}
.view img{object-fit:contain;padding:8px;max-height:420px}model-viewer{width:100%;height:420px}
.sw button{font:inherit;padding:4px 12px;margin:0 6px 8px 0;border:1px solid var(--line);border-radius:6px;background:#fff;cursor:pointer}
.sw button.on{background:var(--fg);color:#fff}.qr{float:right;margin:0 0 10px 16px;text-align:center;font-size:12px;color:var(--mut)}
code{font-size:13px}
"""

STATE_TAG = {
    "ok": ("актуальна", "t-ok"), "changed": ("изменена, не выпущена", "t-warn"),
    "stale": ("интерфейсы устарели", "t-bad"), "refactor": ("скрипт переписан", "t-ok"),
    "new": ("не выпущена", "t-warn"), "error": ("ошибка сборки", "t-bad"),
    "unchecked": ("не проверялась", "t-warn"),
}


def _e(x: Any) -> str:
    return html.escape("" if x is None else str(x))


def _page(title: str, body: str, depth: int, extra_head: str = "") -> str:
    up = "../" * depth
    return (f"<!DOCTYPE html><html lang=ru><head><meta charset=utf-8>"
            f"<meta name=viewport content='width=device-width,initial-scale=1'><title>{_e(title)}</title>"
            f"<style>{CSS}</style>{extra_head}</head><body>"
            f"<header><a href='{up}index.html'>cadv</a></header><main>{body}</main></body></html>")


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


def build_site(project: Project, out: Path | str = "site", build: bool = True,
               models: bool = True) -> dict[str, Any]:
    """Собрать сайт в out. build=False — не пересобирать детали (статус по манифестам)."""
    from .ops import bom, branches_meta, status, where

    out = Path(out)
    if not out.is_absolute():
        out = project.root / out
    out.mkdir(parents=True, exist_ok=True)
    from .build import DisplayCache, part_color

    disp = DisplayCache(project)
    st = status(project, build=build)
    branches = branches_meta(project)
    parts = project.parts()
    pages = 0
    summary: dict[str, Any] = {"project": project.code, "generated": dt.datetime.now(dt.timezone.utc)
                               .replace(microsecond=0).isoformat(), "parts": {}, "assemblies": {}}

    # ---- детали и ревизии -------------------------------------------------
    for pid, part in parts.items():
        d = out / pid
        d.mkdir(exist_ok=True)
        if part.vendor:
            ifs = [[f"<code>{_e(part.key)}.{_e(k)}</code>", _e(v)] for k, v in (part.interfaces or {}).items()]
            body = (f"<h1>{_e(pid)} <span class=mut>{_e(part.name)}</span></h1><p class=mut>Покупная"
                    f"{' · арт. ' + _e(part.article) if part.article else ''}"
                    f"{' · ' + _e(part.seller) if part.seller else ''}</p>"
                    f"<h2>Интерфейсы</h2>{_table(['имя', 'значение'], ifs) if ifs else '<p class=mut>нет</p>'}")
            (d / "index.html").write_text(_page(pid, body, 1), "utf-8")
            summary["parts"][pid] = {"vendor": True, "name": part.name}
            pages += 1
            continue
        revs = project.revisions(pid)
        w = where(project, pid)
        used = [[f"<a href='../assemblies/{_e(u['assembly'])}.html'>{_e(u['name'])}</a>", _e(u["qty"]),
                 _e(u["pinned"] or "последняя")] for u in w["used_in"]]
        used_html = _table(["сборка", "шт.", "ревизия"], used) if used else "<p class=mut>не входит в сборки</p>"
        rows = []
        for r in revs:
            cls, head, _ = revision_verdict(project, r, revs, branches)
            rec = project.instances(pid).get(str(r.rev), {})
            rows.append([f"<a href='{r.rev}.html'>{_e(r.rev)}</a>", _e((r.manifest.get("created") or "")[:10]),
                         f"<span class=tag>{_e(STATUS_RU.get(rec.get('status', 'released')))}</span>",
                         _e(rec.get("made", 0)), f"<span class='{cls.replace('b-', 't-')}'>{_e(head)}</span>"])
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
            props = [["технология", _e(m.get("tech"))], ["материал", _e(m.get("material") or "не задан")],
                     ["толщина", _e(m.get("thickness") or "—")], ["габарит, мм", _e(size)],
                     ["объём, мм³", _e(round(s["volume"], 1) if "volume" in s else "")],
                     ["маркировка", _e(_marking_note(m.get("marking")))],
                     ["геом. хэш", f"<code>{_e(m.get('geom_hash'))}</code>"],
                     ["статус", _e(STATUS_RU.get(rec.get("status", "released")))],
                     ["изготовлено / установлено", f"{_e(rec.get('made', 0))} / {_e(rec.get('installed', 0))}"],
                     ["выпущена", _e((m.get("created") or "")[:16].replace("T", " "))],
                     ["коммит", f"<code>{_e((m.get('source_commit') or '')[:10])}</code>"]]
            files = [[f"<a href='{r.rev}.{_e(f)}' download>{_e(f)}</a>", _e(v.get("what"))]
                     for f, v in m.get("files", {}).items() if f != "model_raw.step"]
            view = ""
            if views.get("glb"):
                src = _glb_src(d / views["glb"])
                view += (f"<model-viewer src='{src}' camera-controls camera-orbit='-35deg 60deg auto' shadow-intensity=0.6 "
                         f"alt='{_e(m.get('label'))}'></model-viewer>")
            if views.get("svg"):
                view += f"<img src='{views['svg']}' alt='изометрия'>"
            # что изменилось относительно предыдущей ревизии той же линии (main или ветки)
            line = [x for x in revs if x.rev.branch == r.rev.branch and x.rev.number < r.rev.number]
            prev = line[-1] if line else (revs[revs.index(r) - 1] if revs.index(r) > 0 else None)
            changes = ""
            if prev is not None:
                rows_d = []
                try:
                    rows_d = _diff_rows(project, pid, prev, r)
                except Exception:  # noqa: BLE001
                    pass
                sw = ""
                if models and views.get("glb") and (d / f"{prev.rev}.glb").exists() and \
                        _diff_glb(prev, r, d / f"{r.rev}.diff.glb"):
                    sw = (f"<div class=sw><button data-mv=mvd data-src='{_glb_src(d / f'{r.rev}.diff.glb')}' class=on>"
                          f"разница</button><button data-mv=mvd data-src='{_glb_src(d / f'{prev.rev}.glb')}'>"
                          f"{prev.rev}</button><button data-mv=mvd data-src='{_glb_src(d / f'{r.rev}.glb')}'>"
                          f"{r.rev}</button></div><model-viewer id=mvd src='{_glb_src(d / f'{r.rev}.diff.glb')}' "
                          "camera-controls camera-orbit='-35deg 60deg auto'></model-viewer>"
                          "<p class=mut>серое — общее, зелёное — добавлено, красное — снято</p>")
                changes = (f"<h2>Что изменилось относительно <a href='{prev.rev}.html'>{prev.rev}</a></h2>" + sw
                           + (_table(["", f"{prev.rev} → {r.rev}"], rows_d) if rows_d else
                              "<p class=mut>геометрия та же (ревизия из-за маркировки, материала или ветки)</p>"))
            qr = ""
            if project.config.get("viewer_url"):
                url = f"{str(project.config['viewer_url']).rstrip('/')}/{pid}/{r.rev}.html"
                qr = f"<div class=qr>{_qr_svg(url)}<br>QR этой страницы</div>"
            nav = " · ".join(f"<a href='{x.rev}.html'>{x.rev}</a>" if x is not r else f"<b>{x.rev}</b>" for x in revs)
            body = (f"<div class='banner {cls}'>{_e(head)}"
                    + "".join(f"<p>{n}</p>" for n in notes) + "</div>" + qr
                    + f"<h1>{_e(m.get('label'))}</h1><p class=mut>{_e(m.get('name'))} · ревизии: {nav}</p>"
                    + (f"<div class=view>{view}</div>" if view else "") + changes
                    + f"<h2>Свойства</h2>{_table(['', ''], props)}"
                    f"<h2>Интерфейсы при выпуске</h2>{_table(['имя', 'значение'], ifs) if ifs else '<p class=mut>нет</p>'}"
                    f"<h2>Где стоит</h2>{used_html}"
                    f"<h2>Файлы</h2>{_table(['файл', ''], files)}")
            (d / f"{r.rev}.html").write_text(_page(m.get("label", pid), body + SWITCH_JS, 1,
                                                   MODEL_VIEWER if views.get('glb') else ""), "utf-8")
            pages += 1
        ps = st["parts"].get(pid)
        tag, tcls = STATE_TAG.get(ps.state if ps else "new", ("", ""))
        latest = project.latest(pid, suffix=None)
        body = (f"<h1>{_e(pid)} <span class=mut>{_e(part.name)}</span></h1>"
                f"<p><span class='tag {tcls}'>{_e(tag)}</span> {_e(part.tech)} · {_e(part.material or 'материал не задан')}"
                + (f" · <a href='{latest.rev}.html'>последняя {latest.rev}</a>" if latest else "") + "</p>"
                + (f"<p class=t-bad>{_e(ps.error)}</p>" if ps and ps.error else "")
                + f"<h2>История</h2>{_table(['ревизия', 'дата', 'статус', 'изг.', ''], rows) if rows else '<p class=mut>ещё не выпускалась</p>'}"
                f"<h2>Где стоит</h2>{used_html}")
        (d / "index.html").write_text(_page(pid, body, 1), "utf-8")
        pages += 1
        summary["parts"][pid] = {**(ps.to_json() if ps else {}), "revisions": [str(r.rev) for r in revs]}

    # ---- сборки -----------------------------------------------------------
    ad = out / "assemblies"
    ad.mkdir(exist_ok=True)
    asm_rows = []
    for key, ast in st["assemblies"].items():
        tag, tcls = STATE_TAG.get(ast.state, (ast.state, ""))
        try:
            rows = bom(project, key)
        except Exception as e:  # noqa: BLE001
            rows, ast.reasons = [], ast.reasons + [str(e)]
        brows = [[f"<a href='../{_e(r['part'])}/{_e(r['rev']) + '.html' if r['rev'].startswith('r') else 'index.html'}'>"
                  f"{_e(r['label'])}</a>", _e(r["name"]), _e(r["qty"]), _e(r["material"] or r["article"]),
                  _e(r["status"])] for r in rows]
        body = (f"<h1>{_e(ast.name)} <span class=mut>{_e(key)}</span></h1><p><span class='tag {tcls}'>{_e(tag)}</span></p>"
                + "".join(f"<p class=t-warn>{_e(x)}</p>" for x in ast.reasons)
                + f"<h2>Спецификация</h2>{_table(['обозначение', 'наименование', 'шт.', 'материал / артикул', 'статус'], brows)}")
        (ad / f"{key}.html").write_text(_page(ast.name, body, 1), "utf-8")
        pages += 1
        asm_rows.append([f"<a href='assemblies/{_e(key)}.html'>{_e(ast.name)}</a>",
                         f"<span class='{tcls}'>{_e(tag)}</span>"])
        summary["assemblies"][key] = ast.to_json()

    # ---- главная ----------------------------------------------------------
    by_node: dict[str, list[str]] = {}
    for pid, part in parts.items():
        by_node.setdefault(part.pn.node, []).append(pid)
    tree = ""
    for node in sorted(by_node):
        rows = []
        for pid in sorted(by_node[node]):
            part = parts[pid]
            if part.vendor:
                rows.append([f"<a href='{pid}/index.html'>{_e(pid)}</a>", _e(part.name), "<span class=mut>покупная</span>", ""])
                continue
            ps = st["parts"].get(pid)
            tag, tcls = STATE_TAG.get(ps.state if ps else "new", ("", ""))
            latest = project.latest(pid, suffix=None)
            rows.append([f"<a href='{pid}/index.html'>{_e(pid)}</a>", _e(part.name),
                         f"<a href='{pid}/{latest.rev}.html'>{latest.rev}</a>" if latest else "—",
                         f"<span class='{tcls}'>{_e(tag)}</span>"])
        tree += f"<h2>{_e(node)} · {_e(project.nodes.get(node, ''))}</h2>" + _table(["деталь", "", "ревизия", "состояние"], rows)
    body = (f"<h1>{_e(project.name)} <span class=mut>{_e(project.code)}</span></h1>"
            f"<p class=mut>ветка {_e(st['branch'])} · собрано {_e(summary['generated'][:16].replace('T', ' '))} UTC</p>"
            + (f"<h2>Сборки</h2>{_table(['сборка', 'состояние'], asm_rows)}" if asm_rows else "") + tree)
    (out / "index.html").write_text(_page(project.name, body, 0), "utf-8")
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

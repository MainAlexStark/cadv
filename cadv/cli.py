"""Командная строка cadv."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

import yaml

from . import __version__


def _print_json(obj: Any) -> None:
    from .ops import to_jsonable
    print(json.dumps(to_jsonable(obj), ensure_ascii=False, indent=2))


def _table(rows: list[list[str]], header: list[str]) -> str:
    cols = [header, *rows]
    widths = [max(len(str(r[i])) for r in cols) for i in range(len(header))]
    line = lambda r: "  ".join(str(c).ljust(w) for c, w in zip(r, widths))  # noqa: E731
    return "\n".join([line(header), line(["─" * w for w in widths]), *map(line, rows)])


def _kv(items: list[str]) -> dict[str, Any]:
    out = {}
    for it in items or []:
        k, _, v = it.partition("=")
        if not k or not _:
            raise SystemExit(f"Ожидается ключ=значение: {it!r}")
        out[k] = yaml.safe_load(v)
    return out


def _split_ref(ref: str) -> tuple[str, str | None]:
    """FRZ-Z-02.r3 → (FRZ-Z-02, r3)."""
    from .naming import PartNumber
    try:
        pn, rev = PartNumber.parse(ref)
        return pn.id, (str(rev) if rev else None)
    except ValueError:
        return ref, None


def cmd_init(a, _p):
    from .project import Project
    proj = Project.init(Path(a.dir), a.code, a.name, _kv(a.node) if a.node else None)
    print(f"Создан проект {proj.code} в {proj.root}")


def cmd_new(a, p):
    part = p.new_part(a.node, a.name, a.tech, a.material, a.thickness)
    print(f"{part.id}  {part.name}  → {part.path.relative_to(p.root)}/part.py")


def cmd_vendor(a, p):
    part = p.new_vendor(a.key, a.node, a.name, a.article, a.seller, _kv(a.iface))
    print(f"{part.id}  {part.name} (покупная {a.key}) → {part.path.relative_to(p.root)}/interface.yaml")


def cmd_measure(a, p):
    from .ops import measure
    res = measure(p, a.ref, yaml.safe_load(a.value))
    if a.json:
        return _print_json(res)
    print(f"{res['interface']}: {res['old']} → {res['new']}")
    if res["stale"]:
        print("Устарели (требуют проверки): " + ", ".join(res["stale"]))


def cmd_build(a, p):
    from .build import DisplayCache, build_part, export_assembly
    travel = {k: float(v) for k, v in _kv(a.travel).items()} if a.travel else None
    targets = [a.target] if a.target else [pid for pid, x in p.parts().items() if not x.vendor] + list(p.assemblies())
    cache = DisplayCache(p)
    for t in targets:
        if t in p.assemblies():
            path = export_assembly(p, t, travel, cache)
            print(f"сборка {t} → {path.relative_to(p.root)}")
            continue
        res = build_part(p, p.part(t))
        if res.geom_hash:
            deps = ", ".join(res.reads) or "—"
            print(f"{res.part.id}  хэш {res.geom_hash}  объём {res.summary['volume']} мм³  интерфейсы: {deps}")


def cmd_from_cad(a, p):
    from . import edits, handedit
    if not a.part:
        for pid in handedit.pending(p):
            print(f"{pid}  {p.part(pid).name}: правка из CAD ещё не в коде")
        return
    if not a.file:
        return _print_json(handedit.status(p, p.part(a.part)))
    res = edits.from_cad(p, a.part, Path(a.file))
    if a.json:
        return _print_json(res)
    if not res["changed"]:
        print(f"{res['part']}: {res['note']}")
        return
    print(f"{res['part']}: правка принята" + (f", версия {res['sha']}" if res.get("sha") else ""))


def cmd_view(a, p):
    from .render import picture
    pic = picture(p, a.target, a.views.split(",") if a.views else None, a.highlight, section=a.section)
    out = Path(a.output or f"{a.target.replace('@', '-')}.png")
    out.write_bytes(pic.png)
    print(f"{out}\n{pic.text}")


def cmd_review(a, p):
    from .review import review
    res = review(p, a.target)
    if a.json:
        return _print_json(res)
    print("\n".join(f"• {x}" for x in res["findings"]) or "Замечаний нет")
    print("\nПроверьте сами:\n" + "\n".join(f"  {x}" for x in res["ask_yourself"]))


def cmd_status(a, p):
    from .ops import STATE_RU, status
    st = status(p, build=not a.no_build)
    if a.json:
        return _print_json(st)
    print(f"Ветка: {st['branch']}")
    rows = []
    for s in st["parts"].values():
        note = STATE_RU[s.state]
        if s.stale:
            note += ": " + "; ".join(f"{k} {o}→{n}" for k, (o, n) in s.stale.items())
        if s.error:
            note += ": " + s.error
        rows.append([s.part_id, s.latest or "—", s.name, note])
    if rows:
        print(_table(rows, ["Деталь", "Ревизия", "Название", "Состояние"]))
    for s in st["assemblies"].values():
        mark = {"ok": "✓", "stale": "!", "unchecked": "?", "error": "✗"}[s.state]
        print(f"{mark} сборка {s.key} ({s.name})" + ("".join(f"\n    {r}" for r in s.reasons)))


def cmd_diff(a, p):
    from .ops import diff
    pid, rev = _split_ref(a.part)
    ra = a.a or rev
    if ra is None:
        raise SystemExit("Укажите ревизию: cadv diff FRZ-Z-02 r2 [r3]")
    d = diff(p, pid, ra, a.b or "work", Path(a.svg) if a.svg else None)
    if a.json:
        return _print_json(d)
    print(f"{d['part']}: {d['a']} → {d['b']}")
    v = d["volume"]
    print(f"  объём: {v['a']} → {v['b']} мм³ (Δ {v['delta']:+})")
    print(f"  габариты: {d['bbox']['a']} → {d['bbox']['b']}")
    for h in d["holes_added"]:
        print(f"  + отверстие Ø{h['d']} в {h['center']} глубина {h['depth']}")
    for h in d["holes_removed"]:
        print(f"  − отверстие Ø{h['d']} в {h['center']} глубина {h['depth']}")
    for k, v in d["interfaces"].items():
        print(f"  интерфейс {k}: {v['a']} → {v['b']}")
    if "svg" in d:
        print(f"  картинка: {d['svg']} (добавлено зелёным, удалено красным)")


def cmd_check(a, p):
    from .ops import check
    issues = check(p, a.assembly)
    if a.json:
        _print_json(issues)
    elif not issues:
        print("✓ проверка пройдена")
    for i in issues if not a.json else []:
        print(f"{'✗' if i.level == 'error' else '!'} {i.where}: {i.message}")
    return 1 if any(i.level == "error" for i in issues) else 0


def cmd_joints(a, p):
    from .ops import joints
    rows = joints(p, a.assembly)
    if a.json:
        return _print_json(rows)
    for r in rows:
        print(f"{r['assembly']}:")
        for j in r["joints"]:
            kinds = ", ".join(f"{k} — {n} шт." for k, n in j["screws"].items()) or "винтов нет"
            print(f"  {'✗' if j['issues'] else '✓'} {j['joint']}: {kinds}")
            for t in j["issues"]:
                print(f"      {t}")
        for t in r["blocked_holes"]:
            print(f"  ! {t}")
        if r["suggested"]:
            print("  не описаны, можно добавить в сборку:")
            for s in r["suggested"]:
                print(f"    {s['code']}")
        if not (r["joints"] or r["blocked_holes"] or r["suggested"]):
            print("  соединений не найдено")


def cmd_release(a, p):
    from .ops import release
    pid, _ = _split_ref(a.part)
    res = release(p, pid, force=a.force, commit=not a.no_commit, marking=not a.no_marking)
    if a.json:
        return _print_json({"part": res.part_id, "rev": str(res.rev) if res.rev else None,
                            "created": res.created, "message": res.message, "path": res.path})
    print(res.message)
    if res.created and res.path:
        print(f"  файлы: {res.path.relative_to(p.root)}/ ({', '.join(res.manifest['files'])})")
        if res.manifest.get("marking"):
            mk = res.manifest["marking"]
            if mk.get("method") == "marker":
                print(f"  номер «{mk['text']}» пишется маркером")
            else:
                print(f"  маркировка «{mk['text']}» на грани {mk['face']}, высота {mk['height']} мм")


def cmd_bom(a, p):
    from .ops import bom
    rows = bom(p, a.assembly)
    if a.json:
        return _print_json(rows)
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["part"])
            w.writeheader()
            w.writerows(rows)
        print(f"BOM → {a.csv}")
        return
    print(_table([[r["label"], r["name"], str(r["qty"]), r["tech"], r["material"] or r["article"], r["status"]]
                  for r in rows], ["Обозначение", "Название", "Кол.", "Техн.", "Материал/артикул", "Статус"]))


def cmd_where(a, p):
    from .ops import where
    pid, _ = _split_ref(a.part)
    w = where(p, pid)
    if a.json:
        return _print_json(w)
    print(f"{w['part']} {w['name']}")
    for u in w["used_in"]:
        print(f"  в сборке {u['assembly']} ({u['name']}) ×{u['qty']}" + (f" @{u['pinned']}" if u["pinned"] else ""))
    for br, revs in w["branches"].items():
        print(f"  ветка {br}: {', '.join(revs)}")
    for h in w["revisions"]:
        extra = f" = {h['alias_of']}" if h["alias_of"] else ""
        if h.get("branch_state") and h["branch_state"] != "open":
            extra += f" (ветка {h['branch_state']})"
        c = h["counts"]
        print(f"  {h['rev']}{extra}: {h['status']}, заказано {c['ordered']}, сделано {c['made']}, "
              f"установлено {c['installed']}, снято {c['removed']}")
    if w["status"]:
        print(f"  состояние: {w['status']['state']}")


def cmd_log(a, p):
    from .ops import history
    pid, _ = _split_ref(a.part)
    h = history(p, pid)
    if a.json:
        return _print_json(h)
    for r in h:
        print(f"{r['label']}  {r['created']}  хэш {r['geom_hash']}  {r['status']}"
              + (f"  (= {r['alias_of']})" if r["alias_of"] else ""))


def cmd_mark(a, p):
    pid, rev = _split_ref(a.part)
    if rev is None:
        raise SystemExit("Укажите ревизию: cadv mark FRZ-Z-02.r3 made --made 2")
    rec = p.set_instance(pid, rev, a.status, ordered=a.ordered, made=a.made,
                         installed=a.installed, removed=a.removed)
    print(f"{pid}.{rev}: {rec}")


def cmd_branch(a, p):
    from .ops import branch_close, branch_create, branches_meta
    if a.close:
        rec = branch_close(p, a.name)
        print(f"Ветка {a.name} закрыта без слияния; история и ревизии сохранены")
    elif a.name:
        rec = branch_create(p, a.name, a.goal or "")
        print(f"Ветка {a.name} создана от {p.main_branch}: {rec['goal']}")
    else:
        for k, v in branches_meta(p).items():
            print(f"{k}: {v.get('state')} — {v.get('goal', '')}")


def cmd_merge(a, p):
    from .ops import merge
    res = merge(p, a.name)
    if a.json:
        return _print_json(res)
    for r in res["renumbered"]:
        print(f"{r['part']}: {r['from']} → {r['to']}")
    for i in res["issues"]:
        print(f"{'✗' if i['level'] == 'error' else '!'} {i['where']}: {i['message']}")
    if not res["issues"]:
        print("✓ после слияния всё собирается, проверка пройдена")


def cmd_mcp(a, _p):
    from .mcp_server import serve
    serve(Path(a.root))


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="cadv", description="cadv — версии CAD-проектов для команды: программа (cadv ui), "
                                 "сервер компании (cadv server), детали build123d с номерами и ревизиями")
    ap.add_argument("--version", action="version", version=f"cadv {__version__}")
    ap.add_argument("-C", dest="root", default=".", help="папка проекта (по умолчанию текущая)")
    ap.add_argument("--json", action="store_true", help="вывод в JSON")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="создать проект")
    s.add_argument("code", help="код проекта: FRZ")
    s.add_argument("--name")
    s.add_argument("--dir", default=".")
    s.add_argument("--node", nargs="*", help='узлы: Z="Ось Z" X="Ось X"')
    s.set_defaults(fn=cmd_init, needs_project=False)

    s = sub.add_parser("new", help="новая деталь с автономером")
    s.add_argument("node")
    s.add_argument("name")
    s.add_argument("--tech", required=True, help="laser / mill / print")
    s.add_argument("--material")
    s.add_argument("--thickness", type=float)
    s.set_defaults(fn=cmd_new)

    s = sub.add_parser("vendor", help="добавить покупную деталь")
    s.add_argument("key", help="имя для iface(): HM12")
    s.add_argument("node")
    s.add_argument("name")
    s.add_argument("--article")
    s.add_argument("--seller")
    s.add_argument("--iface", nargs="*", help="интерфейсы по каталогу: axis_height=25")
    s.set_defaults(fn=cmd_vendor)

    s = sub.add_parser("measure", help="внести замер интерфейса покупной: HM12.axis_height 24.9")
    s.add_argument("ref")
    s.add_argument("value")
    s.set_defaults(fn=cmd_measure)

    s = sub.add_parser("build", help="собрать деталь/сборку в build/ (без аргумента — все детали и сборки)")
    s.add_argument("target", nargs="?")
    s.add_argument("--travel", nargs="*", help="положение ходов для сборки: z=230 (по умолчанию — верх)")
    s.set_defaults(fn=cmd_build)

    s = sub.add_parser("status", help="что изменилось и что устарело")
    s.add_argument("--no-build", action="store_true", help="не пересобирать (только интерфейсы)")
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("diff", help="разница ревизий: cadv diff FRZ-Z-02 r2 r3")
    s.add_argument("part")
    s.add_argument("a", nargs="?")
    s.add_argument("b", nargs="?", help="по умолчанию рабочая версия")
    s.add_argument("--svg", help="картинка наложения")
    s.set_defaults(fn=cmd_diff)

    s = sub.add_parser("check", help="пересечения в крайних положениях, интерфейсы, видимость маркировки")
    s.add_argument("assembly", nargs="?")
    s.set_defaults(fn=cmd_check)

    s = sub.add_parser("view", help="картинка детали или сборки: cadv view axis_z --section y=0")
    s.add_argument("target")
    s.add_argument("--views", help="через запятую: iso,front,top,right,back,left,bottom,iso_back,iso_below")
    s.add_argument("--highlight", action="append", help="выделить деталь (можно несколько раз)")
    s.add_argument("--section", help="разрез плоскостью: x=12.5")
    s.add_argument("-o", "--output", help="файл PNG")
    s.set_defaults(fn=cmd_view)

    s = sub.add_parser("review", help="чек-лист конструктора для детали или сборки")
    s.add_argument("target")
    s.set_defaults(fn=cmd_review)

    s = sub.add_parser("from-cad", help="принять деталь, поправленную в CAD: cadv from-cad FRZ-Z-01 плита.step")
    s.add_argument("part", nargs="?", help="без номера — детали, правки которых ещё не в коде")
    s.add_argument("file", nargs="?", help="без файла — что осталось перенести")
    s.set_defaults(fn=cmd_from_cad)

    s = sub.add_parser("joints", help="крепёж: соединения, ошибки, готовые строки для сборки")
    s.add_argument("assembly", nargs="?")
    s.set_defaults(fn=cmd_joints)

    s = sub.add_parser("release", help="выпустить ревизию (если изменилась геометрия)")
    s.add_argument("part")
    s.add_argument("--force", action="store_true")
    s.add_argument("--no-commit", action="store_true")
    s.add_argument("--no-marking", action="store_true")
    s.set_defaults(fn=cmd_release)

    s = sub.add_parser("bom", help="спецификация с ревизиями")
    s.add_argument("assembly", nargs="?")
    s.add_argument("--csv")
    s.set_defaults(fn=cmd_bom)

    s = sub.add_parser("where", help="где стоит деталь, какие ревизии изготовлены")
    s.add_argument("part")
    s.set_defaults(fn=cmd_where)

    s = sub.add_parser("log", help="история ревизий детали")
    s.add_argument("part")
    s.set_defaults(fn=cmd_log)

    s = sub.add_parser("mark", help="статус и счётчики физических экземпляров ревизии")
    s.add_argument("part", help="FRZ-Z-02.r3")
    s.add_argument("status", nargs="?", help="ordered / made / installed / removed / scrapped")
    for c in ("ordered", "made", "installed", "removed"):
        s.add_argument(f"--{c}", type=int)
    s.set_defaults(fn=cmd_mark)

    s = sub.add_parser("branch", help="ветка-альтернатива выпусков: cadv branch z1610 \"винт 1610\"")
    s.add_argument("name", nargs="?")
    s.add_argument("goal", nargs="?")
    s.add_argument("--close", action="store_true", help="закрыть без слияния")
    s.set_defaults(fn=cmd_branch)

    s = sub.add_parser("merge", help="слить ветку-альтернативу с перенумерацией ревизий")
    s.add_argument("name")
    s.set_defaults(fn=cmd_merge)

    s = sub.add_parser("mcp", help="запустить MCP-сервер (stdio) для Claude")
    s.set_defaults(fn=cmd_mcp, needs_project=False)  # проект может создать сам Claude (project_init)

    from .client.commands import register
    register(sub)
    return ap


def use_system_certificates() -> None:
    """HTTPS к серверу компании — по сертификатам системы (Связка ключей macOS, хранилище Windows),
    а не по файлу OpenSSL, которого у Python из uv на macOS может не быть."""
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception:  # noqa: BLE001 — нет truststore: остаётся обычная проверка Python
        pass


def main(argv: list[str] | None = None) -> int:
    use_system_certificates()
    from .build import BuildError
    from .gitutil import GitError
    from .naming import NamingError
    from .project import Project, ProjectError

    ap = build_parser()
    a = ap.parse_args(argv)
    try:
        p = Project.find(a.root) if getattr(a, "needs_project", True) else None
        rc = a.fn(a, p)
        return rc if isinstance(rc, int) else 0
    except (ProjectError, BuildError, NamingError, GitError) as e:
        print(f"cadv: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

"""MCP-сервер cadv — главный интерфейс: человек говорит с LLM, LLM ведёт проект через эти инструменты.

    claude mcp add cadv -- uvx --python 3.12 --from git+https://github.com/MainAlexStark/cadv cadv mcp

Сервер ищет project.yaml от папки запуска вверх, а если проекта ещё нет — его создаёт project_init.
Изменяющие инструменты помечены в описании «ИЗМЕНЯЕТ»; ответы обрезаются до разумного размера.
"""

from __future__ import annotations

import functools
import inspect
import json
import re
from pathlib import Path
from typing import Any

MAX_CHARS = 20000
INSTRUCTIONS = """cadv ведёт CAD-проект на build123d: детали, сборки, крепёж, версии.
Порядок работы:
1. Незнакомая сборка: assembly_overview (что с чем соединено), затем view. Координаты в коде — не замена картинке.
2. Размеры не считайте в уме: dims (деталь) и gap (зазор в сборке).
3. Правьте небольшими шагами: part_edit, assembly_edit. Винты не ставьте по одному: assembly.bolt(...).
4. После правки посмотрите поля changed и findings, затем view с нужной стороны или в разрезе.
5. Прежде чем сказать «готово»: review детали и сборки. Исправьте найденное и честно ответьте на ask_yourself;
   что проверить не можете, скажите человеку.
Правки человека не затирайте: cad_edits и ответы с conflict решает он."""


def _clip(obj: Any) -> str:
    from .ops import to_jsonable
    text = json.dumps(to_jsonable(obj), ensure_ascii=False, indent=1)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + f"\n… обрезано ({len(text)} символов)"
    return text


def make_tools(root: Path) -> dict[str, Any]:
    """Функции-инструменты без зависимости от SDK — их же вызывают тесты."""
    from . import edits, handedit, ops
    from . import review as review_mod
    from .project import Project, ProjectError

    def proj() -> Project:
        # Ищем project.yaml от папки запуска вверх: Claude Code запускает сервер в папке проекта,
        # а проект может появиться уже после старта (project_init).
        return Project.find(root)

    def parts_list() -> str:
        """Все детали проекта: номер, название, технология, последняя ревизия."""
        p = proj()
        rows = []
        for pid, part in p.parts().items():
            latest = None if part.vendor else p.latest(pid)
            rows.append({"part": pid, "name": part.name, "tech": part.tech,
                         "latest": str(latest.rev) if latest else None, "article": part.article})
        return _clip(rows)

    def part_history(part: str) -> str:
        """История ревизий детали: даты, хэши, статусы, счётчики экземпляров."""
        return _clip(ops.history(proj(), part))

    def part_diff(part: str, a: str, b: str = "work") -> str:
        """Разница двух ревизий (b='work' — рабочая версия): объём, габариты, отверстия, интерфейсы."""
        return _clip(ops.diff(proj(), part, a, b))

    def stale_check(build: bool = True) -> str:
        """Что изменилось по геометрии и какие детали/сборки устарели из-за интерфейсов."""
        return _clip(ops.status(proj(), build=build))

    def where_used(part: str) -> str:
        """В каких сборках и ветках стоит деталь, какие ревизии изготовлены физически."""
        return _clip(ops.where(proj(), part))

    def bom(assembly: str | None = None) -> str:
        """Спецификация с ревизиями (по сборке или по всему проекту)."""
        return _clip(ops.bom(proj(), assembly))

    def check(assembly: str | None = None) -> str:
        """Пересечения в крайних положениях ходов, сборка всех деталей, крепёж, видимость маркировки."""
        return _clip(ops.check(proj(), assembly))

    def joints(assembly: str | None = None) -> str:
        """Крепёж сводкой: соединения сборки, сколько каких винтов, ошибки (нет отверстия, оси не совпали,
        винт короток) и suggested — готовые строки assembly.bolt(...) для ещё не описанных соединений.
        Винты по одному с координатами не добавляйте: одна строка bolt() на соединение."""
        return _clip(ops.joints(proj(), assembly))

    def assembly_source(assembly: str) -> str:
        """Код сборки и version — метка прочитанного для assembly_write(base=…)."""
        path = _assembly_path(proj(), assembly)
        text = path.read_text("utf-8")
        return _clip({"assembly": assembly, "code": text, "version": edits.version_of(proj().root, text)})

    def _assembly_path(pr: Project, key: str, new: bool = False) -> Path:
        asms = pr.assemblies()
        if key in asms:
            return asms[key]
        if not new:
            raise ProjectError(f"Нет сборки {key!r}; есть: {', '.join(asms) or '—'}")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", key):
            raise ProjectError("Имя сборки — латиница, цифры и _: axis_z")
        return pr.root / "assemblies" / f"{key}.py"

    def _assembly_save(key: str, make, why: str, base: str | None, whole: bool) -> str:
        from .build import load_assembly
        pr = proj()

        def verify() -> dict[str, Any]:
            load_assembly(pr, key)
            return {}
        res = edits.write_source(pr, _assembly_path(pr, key, new=whole), make, verify, why, base, whole)
        if res["written"]:
            res["joints"] = ops.joints(pr, key)
        return _clip({"assembly": key, **res})

    def assembly_write(assembly: str, code: str, why: str = "", base: str | None = None) -> str:
        """ИЗМЕНЯЕТ репозиторий: новая сборка или полная замена assemblies/<имя>.py (assembly = Assembly(...),
        детали — add(), крепёж — bolt("M5", "ДЕТАЛЬ", "ДЕТАЛЬ С РЕЗЬБОЙ", count=4)); проверяет крепёж и сохраняет
        версию. Для небольшой правки берите assembly_edit. base — version из assembly_source."""
        return _assembly_save(assembly, lambda _old: code, why, base, True)

    def assembly_edit(assembly: str, changes: list[dict[str, str]], why: str = "") -> str:
        """ИЗМЕНЯЕТ репозиторий: точечная правка сборки: changes=[{"old": "фрагмент", "new": "замена"}], old встречается
        в файле один раз. why — зачем, словами человека: это описание версии."""
        return _assembly_save(assembly, lambda old: edits.apply_edits(old, changes), why, None, False)

    def release(part: str, force: bool = False) -> str:
        """ИЗМЕНЯЕТ репозиторий: выпускает ревизию детали, если изменилась геометрия (коммит + тег)."""
        r = ops.release(proj(), part, force=force)
        return _clip({"part": r.part_id, "rev": str(r.rev) if r.rev else None,
                      "created": r.created, "message": r.message})

    def branch_create(name: str, goal: str = "") -> str:
        """ИЗМЕНЯЕТ репозиторий: создаёт ветку-альтернативу от main."""
        return _clip(ops.branch_create(proj(), name, goal))

    def measure(ref: str, value: float) -> str:
        """ИЗМЕНЯЕТ репозиторий: вносит замер интерфейса покупной (HM12.axis_height) и показывает устаревшие."""
        return _clip(ops.measure(proj(), ref, value))

    def project_init(code: str, name: str, nodes: dict[str, str]) -> str:
        """ИЗМЕНЯЕТ папку: создаёт проект cadv в папке запуска сервера (project.yaml, git).
        code — 2–4 латинские буквы (SLD); nodes — узлы изделия: {"R": "Рельс", "E": "Торцы"}."""
        p = Project.init(Path(root), code, name, nodes)
        return _clip({"project": p.code, "root": str(p.root), "nodes": p.nodes})

    def part_new(node: str, name: str, tech: str, material: str | None = None,
                 thickness: float | None = None) -> str:
        """ИЗМЕНЯЕТ репозиторий: новая деталь с автономером (SLD-R-02) и заготовкой part.py.
        tech: laser | mill | print. Дальше — part_write с кодом build123d, затем release."""
        part = proj().new_part(node, name, tech, material, thickness)
        return _clip({"part": part.id, "script": str(part.script), "yaml": str(part.path / "part.yaml")})

    def vendor_new(key: str, node: str, name: str, interfaces: dict[str, float],
                   article: str | None = None, seller: str | None = None) -> str:
        """ИЗМЕНЯЕТ репозиторий: покупная деталь (без ревизий) с размерами по каталогу.
        key — имя для iface(): MGN12H; interfaces — {"hole_dx": 20, "height": 13}."""
        part = proj().new_vendor(key, node, name, article, seller,
                                 {k: {"catalog": v} for k, v in interfaces.items()})
        return _clip({"part": part.id, "key": key, "path": str(part.path)})

    def part_source(part: str) -> str:
        """Код детали (part.py), её настройки (part.yaml) и version — метка прочитанного для part_write(base=…)."""
        pr = proj()
        p = pr.part(part)
        yaml_path = p.path / ("interface.yaml" if p.vendor else "part.yaml")
        code = p.script.read_text("utf-8") if p.script.exists() else None
        note = ({"cad_edit": "человек поправил деталь в CAD, правка ещё не в коде: cad_edits(part) покажет разницу"}
                if not p.vendor and handedit.step_path(p).exists() else {})
        return _clip({"part": p.id, "part.py": code, "yaml": yaml_path.read_text("utf-8"),
                      "version": edits.version_of(pr.root, code) if code is not None else None, **note})

    def _part_save(ref: str, make, why: str, base: str | None, whole: bool) -> str:
        from .build import BuildError, build_part
        pr = proj()
        p = pr.part(ref)
        try:
            before = build_part(pr, p, write=False, source="code").summary if p.script.exists() else None
        except (BuildError, ProjectError):
            before = None

        def verify() -> dict[str, Any]:
            res = build_part(pr, p, write=False, source="code")
            out = {"built": True, "geom_hash": res.geom_hash, "summary": res.summary, "interfaces": res.reads,
                   "changed": ops.summary_change(before, res.summary),
                   "findings": review_mod.part_findings(pr, p, res.shape)}
            if not p.vendor and handedit.step_path(p).exists():
                edited = build_part(pr, p, write=False)
                if handedit.same(res.summary, edited.summary):
                    handedit.drop(p)
                    out["cad_edit"] = {"done": True, "note": "код дал ту же форму, что в CAD: деталь снова живёт в коде"}
                    out["paths"] = handedit.files(pr, p)
                else:
                    out["cad_edit"] = {"done": False, "left": handedit.difference(res.shape, edited.shape),
                                       "note": "форма ещё не как в CAD, в сборке остаётся правленый STEP"}
            return out
        return _clip({"part": p.id, **edits.write_source(pr, p.script, make, verify, why, base, whole)})

    def part_write(part: str, code: str, why: str = "", base: str | None = None) -> str:
        """ИЗМЕНЯЕТ репозиторий: новый код детали целиком (build123d; результат — переменная part, размеры покупных —
        через iface("KEY.name")); собирает и сохраняет версию. Для правки готовой детали берите part_edit.
        base — version из part_source: если человек тем временем менял файл, правки сольются, а не затрутся.
        Код, который не собирается, не записывается."""
        return _part_save(part, lambda _old: code, why, base, True)

    def part_edit(part: str, changes: list[dict[str, str]], why: str = "") -> str:
        """ИЗМЕНЯЕТ репозиторий: точечная правка детали: changes=[{"old": "фрагмент кода", "new": "замена"}], old встречается
        в файле один раз. Собирает, показывает, что изменилось в геометрии (changed), и сохраняет версию.
        why — зачем, словами человека: это описание версии."""
        return _part_save(part, lambda old: edits.apply_edits(old, changes), why, None, False)

    def cad_accept(part: str, file: str) -> str:
        """ИЗМЕНЯЕТ репозиторий: человек поправил деталь в Fusion, SolidWorks или КОМПАС и дал файл STEP (file — путь).
        Новая форма сразу действует в сборке, версия сохраняется от имени человека. Дальше перенесите правку
        в код через part_edit по полю diff."""
        res = edits.from_cad(proj(), part, Path(file).expanduser())
        if res["changed"] and res.get("diff"):
            res["next"] = "перенесите разницу в part.py (part_edit), параметрами, а не голыми числами, где это уместно"
        return _clip(res)

    def cad_edits(part: str | None = None) -> str:
        """Правки человека из CAD, которых ещё нет в коде. Без part — список деталей; с part — чем форма отличается
        от кода: отверстия, габарит, где добавлен (material_added) и срезан (material_removed) материал, мм.
        Перенос закончен, когда part_edit ответит cad_edit.done = true."""
        pr = proj()
        if part is None:
            return _clip([{"part": i, "name": pr.part(i).name, "file": handedit.info(pr.part(i)).get("file")}
                          for i in handedit.pending(pr)])
        return _clip(handedit.status(pr, pr.part(part)))

    def cad_reject(part: str) -> str:
        """ИЗМЕНЯЕТ репозиторий: отказаться от правки из CAD, деталь снова как в коде. Только если человек так решил;
        правка остаётся в истории."""
        p = proj().part(part)
        if p.vendor or not handedit.step_path(p).exists():
            raise ProjectError(f"{p.id}: правок из CAD нет")
        handedit.drop(p)
        return _clip({"part": p.id, "dropped": True})

    def view(target: str, views: list[str] | None = None, highlight: list[str] | None = None,
             only: list[str] | None = None, hide: list[str] | None = None, section: str | None = None,
             center: list[float] | None = None, radius: float | None = None) -> Any:
        """Картинка детали (SLD-D-01, SLD-D-01@r2) или сборки: по умолчанию iso, front, top, right на одном листе.
        views: iso, iso_back, iso_below, front, back, left, right, top, bottom. highlight — выделить детали оранжевым,
        only / hide — показать только их или скрыть (номер, имя покупной или экземпляра; «Крепёж» отдельно: Винт, Гайка).
        section="x=12.5" — разрез плоскостью. center=[x, y, z] и radius — приблизить место, мм."""
        from .render import picture
        return picture(proj(), target, views, highlight, only, hide, section, center, radius)

    def dims(part: str) -> str:
        """Размеры детали по геометрии, мм: габарит, координаты плоских граней по осям (толщины, уступы),
        отверстия с диаметрами, глубиной, центрами и межосевыми расстояниями."""
        return _clip(review_mod.dims(proj(), part))

    def gap(assembly: str, a: str, b: str) -> str:
        """Зазор между двумя деталями сборки в крайних положениях ходов и точки, где он наименьший, мм;
        если детали пересекаются — объём пересечения. a и b — номер, имя покупной или экземпляра."""
        return _clip(review_mod.gap(proj(), assembly, a, b))

    def assembly_overview(assembly: str) -> str:
        """Сборка коротко: детали (где стоят, какого размера, чего касаются), соединения и группы, не связанные
        между собой. Начинайте с этого, прежде чем читать или менять код сборки."""
        return _clip(review_mod.overview(proj(), assembly))

    def review(target: str) -> str:
        """Чек-лист конструктора для детали или сборки перед тем, как сказать «готово». findings — что нашла программа:
        тонкие стенки, острые внутренние углы, пересечения, крепёж, доступ ключа, висящие детали.
        ask_yourself — вопросы, на которые программа ответить не может: ответьте на каждый."""
        return _clip(review_mod.review(proj(), target))

    def undo() -> str:
        """ИЗМЕНЯЕТ репозиторий: отменить последнюю правку Claude новой версией. Повторный вызов отменяет предыдущую.
        Правки человека не трогает; выпуски ревизий не отменяет."""
        return _clip(edits.undo(proj()))

    def release_all(force: bool = False) -> str:
        """ИЗМЕНЯЕТ репозиторий: выпускает все изменённые детали (коммит + тег на каждую),
        в конце отправляет на сервер проекта, если он подключён."""
        pr = proj()
        out: list[Any] = []
        for pid, p in pr.parts().items():
            if p.vendor:
                continue
            r = ops.release(Project(pr.root), pid, force=force, push=False)
            out.append({"part": pid, "rev": str(r.rev) if r.rev else None, "created": r.created,
                        "message": r.message})
        if any(o["created"] for o in out):
            sent = ops.push_quiet(Project(pr.root)).strip()
            if sent:
                out.append({"server": sent})
        return _clip(out)

    def part_link(part: str, rev: str | None = None) -> str:
        """Ссылка на деталь на сайте компании (3D, STEP, история) — давайте её человеку, когда он хочет посмотреть."""
        from .ops import qr_target
        pr = proj()
        p = pr.part(part)
        if not rev and not p.vendor:
            latest = pr.latest(p.id)
            rev = str(latest.rev) if latest else "work"
        url = qr_target(pr, p.id, rev or "work")
        return url or "Проект не связан с сервером компании: откройте его в программе cadv и нажмите «На сервер»"

    def assembly_export(assembly: str, travel: dict[str, float] | None = None) -> str:
        """STEP сборки (build/assemblies/<имя>.step): дерево, цвета, номера; travel — положение ходов {"x": 100}."""
        from .build import export_assembly
        return _clip({"step": str(export_assembly(proj(), assembly, travel))})

    def team_status() -> str:
        """Состояние проекта для команды: ветка, несохранённые файлы, расхождение с сервером компании."""
        from .vcs import Repo
        r = Repo(proj().root)
        st = r.status()
        return _clip({k: st[k] for k in ("branch", "upstream", "ahead", "behind", "files", "merging", "conflicts",
                                         "autosaves")})

    def version_save(message: str, push: bool = True) -> str:
        """ИЗМЕНЯЕТ репозиторий: сохранить все изменения версией с описанием и (push) отправить на сервер компании."""
        from .vcs import Repo
        r = Repo(proj().root)
        dirty = bool(r.status()["files"])  # правки через инструменты уже сохранены версиями
        res = {"sha": r.save(message) if dirty else r.resolve("HEAD")}
        if not dirty:
            res["note"] = "несохранённых правок нет"
        if push and r.remote_url():
            res.update(r.sync())
        return _clip(res)

    def team_sync() -> str:
        """ИЗМЕНЯЕТ репозиторий: получить изменения коллег и отправить свои (текущая ветка)."""
        from .vcs import Repo
        return _clip(Repo(proj().root).sync())

    def branches_list() -> str:
        """Ветки проекта: последняя версия, автор, на сколько впереди/позади основной, отправлена ли."""
        from .vcs import Repo
        return _clip(Repo(proj().root).branches())

    def branch_switch(name: str, create: bool = False) -> str:
        """ИЗМЕНЯЕТ рабочую папку: перейти в ветку (create=True — создать от текущей версии).
        Несохранённые правки остаются в прежней ветке и вернутся, когда в неё вернутся."""
        from .vcs import Repo
        r = Repo(proj().root)
        return _clip(r.create_branch(name) if create else r.switch(name))

    def history(limit: int = 30) -> str:
        """Последние версии всех веток: кто, когда, что, родители (дерево истории)."""
        from .vcs import Repo
        g = Repo(proj().root).graph(limit=limit)
        return _clip([{k: c[k] for k in ("sha", "parents", "author", "ts", "subject", "refs", "agent") if k in c} for c in g["commits"]])

    def version_restore(sha: str) -> str:
        """ИЗМЕНЯЕТ репозиторий: откатить проект к версии sha — новой версией, история не теряется."""
        from .vcs import Repo
        return _clip({"sha": Repo(proj().root).restore_version(sha)})

    def mark(part: str, rev: str, status: str | None = None, ordered: int | None = None,
             made: int | None = None, installed: int | None = None, removed: int | None = None) -> str:
        """ИЗМЕНЯЕТ репозиторий: физические экземпляры ревизии — status (ordered/made/installed/removed/scrapped)
        и счётчики. «Заказал 2 площадки r2» → mark(part, "r2", "ordered", ordered=2)."""
        return _clip(proj().set_instance(part, rev, status, ordered=ordered, made=made,
                                         installed=installed, removed=removed))

    def branch_merge(name: str) -> str:
        """ИЗМЕНЯЕТ репозиторий: сливает ветку-альтернативу в main с перенумерацией ревизий и проверкой."""
        return _clip(ops.merge(proj(), name))

    tools = {f.__name__: f for f in (
        parts_list, part_history, part_source, part_diff, stale_check, where_used, bom, check, joints,
        project_init, part_new, vendor_new, part_write, part_edit,
        assembly_source, assembly_write, assembly_edit, cad_accept, cad_edits, cad_reject, undo,
        view, dims, gap, assembly_overview, review, release, release_all, measure, mark,
        branch_create, branch_merge, assembly_export, team_status, version_save, team_sync, branches_list,
        branch_switch, history, version_restore, part_link)}

    # Остальные изменяющие инструменты тоже оставляют версию с меткой LLM. {0} — первый аргумент.
    messages = {"project_init": "Проект {0} создан", "part_new": "Новая деталь: {name}", "vendor_new": "Покупная {0}",
                "measure": "Размер {0} = {value}", "mark": "Экземпляры {0}.{rev}", "release": None, "release_all": None,
                "branch_create": None, "version_restore": None,
                "cad_reject": "Правка из CAD отклонена: {0}"}

    def versioned(fn, message: str | None):
        sig = inspect.signature(fn)

        @functools.wraps(fn)
        def run(*args, **kw):
            named = sig.bind(*args, **kw).arguments
            text = message.format(*named.values(), **named) if message else None
            try:
                where = proj().root
            except ProjectError:  # проекта ещё нет: project_init
                where = Path(root)
            with edits.by_agent(where, text):
                return fn(*args, **kw)
        return run

    return {name: versioned(f, messages[name]) if name in messages else f for name, f in tools.items()}


def _with_reason(fn, tool_error: type[Exception]):
    """Причина отказа должна дойти до LLM: mcp 2 текст обычных исключений скрывает («Error executing tool»)."""
    @functools.wraps(fn)
    def run(*args, **kw):
        try:
            return fn(*args, **kw)
        except Exception as e:  # noqa: BLE001
            raise tool_error(str(e) or type(e).__name__) from e
    return run


def _with_image(fn):
    """Картинка в ответе MCP: изображение и подпись к нему."""
    from mcp.types import ImageContent, TextContent

    @functools.wraps(fn)
    def run(*args, **kw):
        import base64
        pic = fn(*args, **kw)
        return [ImageContent(type="image", data=base64.b64encode(pic.png).decode(), mimeType="image/png"),
                TextContent(type="text", text=pic.text)]
    run.__annotations__ = {k: v for k, v in fn.__annotations__.items() if k != "return"}
    run.__signature__ = inspect.signature(fn).replace(return_annotation=inspect.Signature.empty)
    return run


def serve(root: Path) -> None:
    try:
        from mcp.server.mcpserver import MCPServer as Server  # mcp >= 2
        from mcp.server.mcpserver.exceptions import ToolError
    except ImportError:
        try:
            from mcp.server.fastmcp import FastMCP as Server  # mcp 1.x
            from mcp.server.fastmcp.exceptions import ToolError
        except ImportError as e:
            raise SystemExit("Нужен пакет mcp: pip install 'cadv[mcp]'") from e
    server = Server("cadv", instructions=INSTRUCTIONS)
    tools = make_tools(Path(root))
    tools["view"] = _with_image(tools["view"])
    for fn in tools.values():
        server.tool()(_with_reason(fn, ToolError))
    server.run()

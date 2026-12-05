import json

import ezdxf
from build123d import import_step

from cadv import ops
from cadv.mcp_server import make_tools
from cadv.project import Project
from conftest import git, write


def test_release_and_no_bump_on_refactor(frezer):
    r1 = ops.release(frezer, "FRZ-Z-01")
    assert r1.created and str(r1.rev) == "r1"
    m = json.loads((r1.path / "manifest.json").read_text())
    assert m["label"] == "FRZ-Z-01.r1" and m["marking"]["text"] == "FRZ-Z-01 r1"
    # над серединой плиты в сборке axis_z ездит корпус гайки → надпись только на видимом месте
    assert m["marking"]["hidden"] <= 0.2
    assert "FRZ-Z-01/r1" in git(frezer.root, "tag")
    # гравировка сняла материал, а «сырая» модель — нет
    raw = import_step(str(r1.path / "model_raw.step"))
    marked = import_step(str(r1.path / "model.step"))
    assert raw.volume - marked.volume > 1
    # выбор грани записан в part.yaml
    assert "chosen" in (frezer.part("FRZ-Z-01").path / "part.yaml").read_text()

    # переписали скрипт иначе, геометрия та же → ревизия не растёт
    script = frezer.part("FRZ-Z-01").script
    write(script, script.read_text().replace("plate = Box(L, W, T)", "plate = Box(W, L, T).rotate(Axis.Z, 90)"))
    st = ops.part_status(Project(frezer.root), "FRZ-Z-01")
    assert st.state == "refactor"
    r = ops.release(Project(frezer.root), "FRZ-Z-01")
    assert not r.created and str(r.rev) == "r1"

    # геометрия изменилась → r2
    write(script, script.read_text().replace("L, W, T = 200, 120, 15", "L, W, T = 210, 120, 15"))
    p = Project(frezer.root)
    assert ops.part_status(p, "FRZ-Z-01").state == "changed"
    r2 = ops.release(p, "FRZ-Z-01")
    assert str(r2.rev) == "r2"
    d = ops.diff(p, "FRZ-Z-01", "r1", "r2")
    assert d["bbox"]["a"][0] == 200 and d["bbox"]["b"][0] == 210


def test_laser_and_print_outputs(frezer):
    rx = ops.release(frezer, "FRZ-X-01")
    doc = ezdxf.readfile(rx.path / "part.dxf")
    layers = {e.dxf.layer for e in doc.modelspace()}
    assert {"CUT", "ENGRAVE"} <= layers
    rz = ops.release(frezer, "FRZ-Z-02")
    assert (rz.path / "model.stl").exists()
    assert rz.manifest["marking"]["normal"][2] > -0.9  # не на нижней грани (стол принтера)


def test_measure_makes_dependents_stale(frezer):
    for pid in ("FRZ-Z-01", "FRZ-Z-02", "FRZ-X-01"):
        ops.release(frezer, pid)
    res = ops.measure(frezer, "SFU1605.nut_length", 57)
    assert sorted(res["stale"]) == ["FRZ-X-01.r1", "FRZ-Z-02.r1"]
    st = ops.status(Project(frezer.root), build=False)
    assert st["parts"]["FRZ-Z-02"].state == "stale"
    assert st["parts"]["FRZ-Z-01"].state == "ok"
    # замер, который не меняет геометрию: release отмечает ревизию проверенной без роста номера
    ops.measure(frezer, "HM12.axis_height", 24.9)  # Плита Z его не читает
    p = Project(frezer.root)
    assert ops.part_status(p, "FRZ-Z-01").state == "ok"


def test_ack_without_geometry_change(frezer):
    # скрипт читает hole_d, но геометрия от него не зависит: новый замер → «устарела», выпуск → только отметка «проверена»
    ops.release(frezer, "FRZ-Z-01")
    write(frezer.part("FRZ-Z-01").script,
          frezer.part("FRZ-Z-01").script.read_text().replace('d = iface(f"{key}.hole_d")', 'd = 6.6 if key == "HM12" else 5.5\n    iface(f"{key}.hole_d")'))
    ops.measure(frezer, "HM12.hole_d", 6.8)
    p = Project(frezer.root)
    assert ops.part_status(p, "FRZ-Z-01").state == "stale"
    r = ops.release(p, "FRZ-Z-01")
    assert not r.created and "проверенная" in r.message
    assert ops.part_status(Project(frezer.root), "FRZ-Z-01").state in ("ok", "refactor")


def test_check_collision_and_snapshot(frezer):
    assert ops.check(frezer, "axis_z") == []
    assert ops.status(Project(frezer.root), build=False)["assemblies"]["axis_z"].state == "ok"
    asm = frezer.root / "assemblies" / "axis_z.py"
    write(asm, asm.read_text().replace("T / 2 + h / 2 + 0.5", "T / 2 + h / 2 - 3"))
    issues = ops.check(Project(frezer.root), "axis_z")
    assert issues and issues[0].level == "error" and "пересечение" in issues[0].message
    assert len(issues) == 2  # в обоих крайних положениях хода z
    # задуманное пересечение: allow с пределом объёма
    write(asm, asm.read_text() + 'assembly.allow("FRZ-Z-01", "FRZ-Z-02", 1e6, "натяг")\n')
    assert ops.check(Project(frezer.root), "axis_z") == []


def test_marking_visibility_warning(frezer):
    r = ops.release(frezer, "FRZ-Z-01", use_assemblies=False)  # без учёта сборок: сверху (+Z) по центру
    assert r.manifest["marking"]["face"] == "+Z"
    write(frezer.root / "assemblies" / "cover.py",
          "from build123d import Pos\nfrom cadv import Assembly\n"
          "assembly = Assembly('Крышка')\n"
          "assembly.add('FRZ-Z-01')\n"
          "assembly.add('FRZ-X-01', loc=Pos(0, 0, 30))\n")
    issues = ops.check(Project(frezer.root), "cover")
    assert any(i.level == "warning" and "маркировка FRZ-Z-01" in i.message for i in issues)


def test_release_avoids_covered_face(frezer):
    """Деталь накрыта сверху в сборке: release выбирает видимую грань."""
    write(frezer.root / "assemblies" / "cover.py",
          "from build123d import Pos\nfrom cadv import Assembly\n"
          "assembly = Assembly('Крышка')\n"
          "assembly.add('FRZ-Z-01')\n"
          "assembly.add('FRZ-X-01', loc=Pos(0, 0, 30))\n")
    r = ops.release(Project(frezer.root), "FRZ-Z-01")
    mk = r.manifest["marking"]
    assert mk["hidden"] <= 0.2
    if mk["face"] == "+Z":  # сверху видно только через окно 55×30 в плите X (центр 0, 40)
        assert abs(mk["origin"][1] - 40) < 15 and abs(mk["origin"][0]) < 27
    assert not any("маркировка" in i.message for i in ops.check(Project(frezer.root), "cover"))


def test_bom(frezer):
    ops.release(frezer, "FRZ-Z-01")
    rows = {r["part"]: r for r in ops.bom(frezer)}
    assert rows["FRZ-Z-01"]["qty"] == 1 and rows["FRZ-Z-01"]["rev"] == "r1"
    assert rows["FRZ-Z-02"]["rev"] == "не выпущена"
    assert rows["FRZ-Z-P01"]["article"] == "HM12-SFU1605"
    # bom=False: деталь видна проверкам, но в спецификацию не идёт
    asm = frezer.root / "assemblies" / "axis_z.py"
    write(asm, asm.read_text() + 'assembly.add("FRZ-X-01", bom=False)\n')
    rows = {r["part"]: r for r in ops.bom(Project(frezer.root))}
    assert rows["FRZ-X-01"]["qty"] == 1


def test_branch_merge_renumbers(frezer):
    ops.release(frezer, "FRZ-X-01")
    git(frezer.root, "add", "-A"); git(frezer.root, "commit", "-qm", "wip", "--allow-empty")
    ops.branch_create(frezer, "z1610", "винт Z 1610")
    p = Project(frezer.root)
    ops.measure(p, "SFU1605.nut_length", 57)
    r = ops.release(Project(frezer.root), "FRZ-X-01")
    assert str(r.rev) == "r2-z1610" and r.manifest["marking"]["text"] == "FRZ-X-01 r2-z1610"
    git(frezer.root, "checkout", "-q", "main")
    p = Project(frezer.root)
    assert p.latest("FRZ-X-01").rev.branch is None  # в main ветка не видна
    res = ops.merge(p, "z1610")
    assert res["renumbered"] == [{"part": "FRZ-X-01", "from": "r2-z1610", "to": "r3"}]
    assert res["issues"] == []
    p = Project(frezer.root)
    r3 = p.revision("FRZ-X-01", "r3")
    assert r3.manifest["alias_of"] == "r2-z1610"
    assert ops.branches_meta(p)["z1610"]["state"] == "merged"
    w = ops.where(p, "FRZ-X-01")
    assert any(h["rev"] == "r2-z1610" and h["branch_state"] == "merged" for h in w["revisions"])


def test_branch_close(frezer):
    ops.branch_create(frezer, "alt", "вариант B")
    ops.branch_close(Project(frezer.root), "alt")
    p = Project(frezer.root)
    assert p.branch() == "main" and ops.branches_meta(p)["alt"]["state"] == "closed"


def test_project_interfaces(frezer):
    """Общие размеры компоновки: iface("FRZ.имя") из project.yaml, замер помечает зависимых."""
    import yaml as _y
    cfg = _y.safe_load((frezer.root / "project.yaml").read_text())
    cfg["interfaces"] = {"wall": 6}
    (frezer.root / "project.yaml").write_text(_y.safe_dump(cfg, allow_unicode=True))
    script = frezer.root / "parts" / "FRZ-Z-02" / "part.py"
    write(script, script.read_text().replace("wall = 6", 'wall = iface("FRZ.wall")'))
    p = Project(frezer.root)
    r = ops.release(p, "FRZ-Z-02")
    assert r.manifest["interfaces"]["FRZ.wall"] == 6
    res = ops.measure(Project(frezer.root), "FRZ.wall", 7)
    assert res["stale"] == ["FRZ-Z-02.r1"]


def test_instances(frezer):
    ops.release(frezer, "FRZ-Z-01")
    frezer.set_instance("FRZ-Z-01", "r1", "made", ordered=2, made=2)
    h = ops.history(frezer, "FRZ-Z-01")[0]
    assert h["status"] == "made" and h["counts"]["made"] == 2
    assert ops.where(frezer, "FRZ-Z-01")["physically_made"] == ["r1"]


def test_mcp_tools(frezer):
    tools = make_tools(frezer.root)
    assert {"parts_list", "part_history", "part_diff", "stale_check", "release", "branch_create",
            "where_used"} <= set(tools)
    parts = json.loads(tools["parts_list"]())
    assert {r["part"] for r in parts} >= {"FRZ-Z-01", "FRZ-Z-P01"}
    out = json.loads(tools["release"]("FRZ-Z-02"))
    assert out["created"] and out["rev"] == "r1"
    assert json.loads(tools["part_history"]("FRZ-Z-02"))[0]["rev"] == "r1"


def test_mill_gcode_and_marker(frezer):
    r1 = ops.release(frezer, "FRZ-Z-01")
    assert "engrave.nc" in r1.manifest["files"] and (r1.path / "engrave.nc").exists()
    y = frezer.part("FRZ-Z-01").path / "part.yaml"
    write(y, y.read_text().replace("marking:", "marking:\n  method: marker", 1))
    p = Project(frezer.root)
    r2 = ops.release(p, "FRZ-Z-01", force=True)
    assert r2.manifest["marking"] == {"method": "marker", "text": "FRZ-Z-01 r2"}
    assert "engrave.nc" not in r2.manifest["files"] and "chosen" not in y.read_text()
    assert not any("маркировка" in i.message for i in ops.check(Project(frezer.root)))


def test_assembly_step_tree_colors_numbers(frezer):
    from build123d import import_step

    r = ops.release(frezer, "FRZ-Z-01")
    assert "сборки обновлены" in r.message  # выгрузка сама после выпуска
    step = frezer.root / "build" / "assemblies" / "frame.step"
    assert step.exists()
    txt = step.read_text("ascii")
    assert "COLOUR_RGB" in txt and "\\X2\\" in txt  # цвета и кириллица по стандарту STEP
    assert "'FRZ-Z-01.r1 " in txt  # выпущенная — с ревизией
    assert "'FRZ-X-01 (\\X2\\043D0435\\X0\\ " in txt  # «не выпущена»
    assert "\\X2\\041E0441044C\\X0\\ Z" in txt  # вложенная сборка «Ось Z» — узел дерева
    top = import_step(str(step))
    # плита с номером: в сборке стоит model.step с гравировкой
    z01 = next(s for s in top.solids() if abs(s.volume - r.manifest["summary"]["volume"]) < 30)
    assert z01.volume < r.manifest["summary"]["volume"]


def test_mcp_chat_flow_from_empty_folder(tmp_path):
    """Главный сценарий: человек говорит с LLM, а LLM ведёт проект с нуля только через MCP."""
    from conftest import git

    tools = make_tools(tmp_path)
    json.loads(tools["project_init"]("DMO", "Демо", {"A": "Корпус"}))
    git(tmp_path, "config", "user.email", "test@example.com")
    git(tmp_path, "config", "user.name", "test")
    v = json.loads(tools["vendor_new"]("M5", "A", "Винт M5", {"hole_d": 5.5}))
    assert v["part"] == "DMO-A-P01"
    p = json.loads(tools["part_new"]("A", "Пластина", "laser", "Сталь 3", 3))
    assert p["part"] == "DMO-A-01"
    bad = json.loads(tools["part_write"]("DMO-A-01", "part = Box(1, 2)"))
    assert not bad["built"] and "Box" in bad["error"]
    ok = json.loads(tools["part_write"]("DMO-A-01", (
        "from build123d import *\nfrom cadv import iface\n"
        "part = Box(80, 50, 3) - Cylinder(iface('M5.hole_d') / 2, 3)\n")))
    assert ok["built"] and ok["interfaces"] == {"M5.hole_d": 5.5}
    rel = json.loads(tools["release_all"]())
    assert rel[0]["rev"] == "r1" and rel[0]["created"]
    assert "viewer_url не задан" in tools["viewer_link"]("DMO-A-01")
    assert json.loads(tools["mark"]("DMO-A-01", "r1", "ordered", ordered=2))["ordered"] == 2
    assert "part = Box(80, 50, 3)" in json.loads(tools["part_source"]("DMO-A-01"))["part.py"]

"""Крепёж: соединения одной строкой, проверка отверстий, BOM и 3D."""
import json

import pytest

from cadv import ops
from cadv.build import assembly_compound
from cadv.fasteners import parse_size
from cadv.mcp_server import make_tools
from cadv.project import Project
from conftest import write

PLATE = """from build123d import *
part = Pos(0, 0, {t} / 2) * Box(60, 40, {t})
for x in (-20, 20):
    part -= Pos(x + {dx}, 0, {t} / 2) * Cylinder({d} / 2, {t})
"""
ASM = """from build123d import Pos
from cadv import Assembly
assembly = Assembly("Стык")
assembly.add("JNT-A-01")
assembly.add("JNT-A-02", loc=Pos(0, 0, 10))
assembly.add("JNT-A-03", loc=Pos(0, 0, 13))
{bolts}
"""
BOLT = 'assembly.bolt("M5", "JNT-A-03", "JNT-A-02", "JNT-A-01", count=2)'


@pytest.fixture
def stack(tmp_path):
    """Основание 10 мм с резьбой M5, прокладка 3 мм, крышка 6 мм."""
    p = Project.init(tmp_path, "JNT", "Стык", {"A": "Стык"})
    for name, t, d in (("Основание", 10, 4.2), ("Прокладка", 3, 5.5), ("Крышка", 6, 5.5)):
        part = p.new_part("A", name, "mill", "Д16Т")
        write(part.script, PLATE.format(t=t, d=d, dx=0))
    write(tmp_path / "assemblies" / "asm.py", ASM.format(bolts=BOLT))
    return Project(tmp_path)


def set_plate(p, pid, t, d, dx=0):
    write(p.part(pid).script, PLATE.format(t=t, d=d, dx=dx))


def joint(p):
    return ops.joints(Project(p.root), "asm")[0]["joints"][0]


def errors(p):
    return [i.message for i in ops.check(Project(p.root), "asm") if i.level == "error"]


def test_good_joint(stack):
    j = joint(stack)
    assert j["issues"] == []
    assert j["screws"] == {"Винт M5×16 DIN 912": 2}  # пакет 9 мм + 1,5d резьбы, ближайшая длина
    assert errors(stack) == []


def test_missing_hole_is_error(stack):
    write(stack.part("JNT-A-02").script, "from build123d import *\npart = Pos(0, 0, 1.5) * Box(60, 40, 3)\n")
    assert any("в «JNT-A-02» нет отверстия под винт — 2 из 2" in e for e in errors(stack))


def test_shifted_and_wrong_diameter(stack):
    set_plate(stack, "JNT-A-03", 6, 5.5, dx=2)
    assert any("смещено на 2.0 мм" in e for e in errors(stack))
    set_plate(stack, "JNT-A-03", 6, 4.5)
    assert any("M5 не пройдёт через Ø4.5" in e for e in errors(stack))
    set_plate(stack, "JNT-A-03", 6, 5.5)
    set_plate(stack, "JNT-A-01", 10, 5.5)
    assert any("резьбы M5 не будет" in e for e in errors(stack))


def test_hole_moved_far_is_not_silent(stack):
    set_plate(stack, "JNT-A-02", 3, 5.5, dx=8)
    assert any("не на оси винта: ближайшее в 8.0 мм" in e for e in errors(stack))


def test_length_and_count(stack):
    asm = stack.root / "assemblies" / "asm.py"
    write(asm, ASM.format(bolts=BOLT.replace('"M5"', '"M5x8"')))
    assert any("не достаёт до резьбы" in e for e in errors(stack))
    write(asm, ASM.format(bolts=BOLT.replace('"M5"', '"M5x12"')))
    assert any("на 3.0 мм" in t for t in joint(stack)["issues"])
    write(asm, ASM.format(bolts=BOLT.replace("count=2", "count=4")))
    assert any("нашлось осей: 2" in e for e in errors(stack))


def test_blind_hole_limits_length(stack):
    write(stack.part("JNT-A-01").script, """from build123d import *
part = Pos(0, 0, 5) * Box(60, 40, 10)
for x in (-20, 20):
    part -= Pos(x, 0, 7) * Cylinder(2.1, 6)
""")
    assert joint(stack)["screws"] == {"Винт M5×12 DIN 912": 2}  # ×16 упёрся бы в дно
    write(stack.root / "assemblies" / "asm.py", ASM.format(bolts=BOLT.replace('"M5"', '"M5x16"')))
    assert any("упрётся в дно" in e for e in errors(stack))


def test_nut_washer_bom_and_3d(stack):
    set_plate(stack, "JNT-A-01", 10, 5.5)
    write(stack.root / "assemblies" / "asm.py", ASM.format(
        bolts=BOLT.replace("count=2", "count=2, nut=True, washer=True")))
    p = Project(stack.root)
    assert errors(p) == []
    qty = {r["name"]: r["qty"] for r in ops.bom(p) if r["tech"] == "крепёж"}
    assert qty == {"Винт M5×30 DIN 912": 2, "Гайка M5 ISO 4032": 2, "Шайба 5 ISO 7089": 4}
    fast = next(c for c in assembly_compound(p, "asm").children if c.label == "Крепёж")
    assert len(fast.children) == 8
    bb = fast.bounding_box()
    assert bb.max.Z == pytest.approx(19 + 1 + 5, abs=0.01)   # крышка + шайба + головка
    nut = next(c for c in fast.children if c.label.startswith("Гайка"))
    assert nut.bounding_box().max.Z == pytest.approx(-1, abs=0.01)  # под основанием, за шайбой


def test_undescribed_holes_are_reported_and_suggested(stack):
    asm = stack.root / "assemblies" / "asm.py"
    write(asm, ASM.format(bolts=""))
    got = ops.joints(Project(stack.root), "asm")[0]
    assert [s["code"] for s in got["suggested"]] == [BOLT]
    write(stack.part("JNT-A-02").script, "from build123d import *\npart = Pos(0, 0, 1.5) * Box(60, 40, 3)\n")
    warn = [i.message for i in ops.check(Project(stack.root), "asm") if i.level == "warning"]
    assert any("упираются в сплошную «JNT-A-02»" in w for w in warn)
    # забытая прокладка попадает и в подсказку
    assert ops.joints(Project(stack.root), "asm")[0]["suggested"][0]["code"] == BOLT


def test_rotated_assembly(stack):
    text = ASM.format(bolts=BOLT).replace("import Pos", "import Pos, Rot")
    for loc in ("Pos(0, 0, 10)", "Pos(0, 0, 13)"):
        text = text.replace(f"loc={loc}", f"loc=Rot(0, 90, 30) * {loc}")
    text = text.replace('add("JNT-A-01")', 'add("JNT-A-01", loc=Rot(0, 90, 30))')
    write(stack.root / "assemblies" / "asm.py", text)
    assert joint(stack) == {"joint": "M5 JNT-A-03 → JNT-A-02 → JNT-A-01",
                            "screws": {"Винт M5×16 DIN 912": 2}, "issues": []}


def test_parse_size():
    assert parse_size("М5х20") == (5.0, 20.0)  # кириллица
    assert parse_size("M2.5") == (2.5, None)
    with pytest.raises(ValueError):
        parse_size("M7")


def test_mcp_assembly_write_keeps_working_file(stack):
    tools = make_tools(stack.root)
    good = tools["assembly_source"]("asm")
    src = json.loads(good)
    base = src["version"]
    bad = json.loads(tools["assembly_write"]("asm", "assembly = 1/0", base=base))
    assert not bad["written"] and "ZeroDivisionError" in bad["error"]
    assert tools["assembly_source"]("asm") == good
    ok = json.loads(tools["assembly_write"]("asm", src["code"] + "\n# ок\n", base=base))
    assert ok["written"] and ok["joints"][0]["joints"][0]["issues"] == []

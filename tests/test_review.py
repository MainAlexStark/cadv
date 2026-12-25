"""Глаза и чек-лист для LLM: картинки, замеры, сводка сборки, замечания конструктора."""
import asyncio
import io
import sys

import numpy as np
import pytest
from build123d import Box, Cylinder, Pos, fillet, Axis

from cadv import review
from cadv.project import Project, ProjectError
from cadv.render import picture
from conftest import write

BLOCK = "from build123d import *\npart = Pos(0, 0, {z}) * Box({w}, {d}, {h})\n"
BORED = """from build123d import *
part = Pos(0, 0, {h} / 2) * Box(60, 40, {h})
for x in (-20, 20):
    part -= Pos(x, 0, {h} / 2) * Cylinder({r}, {h})
"""


@pytest.fixture
def proj(tmp_path):
    """Плита на двух винтах к основанию, над одним винтом нависает козырёк; ещё одна деталь висит в воздухе."""
    p = Project.init(tmp_path, "RVW", "Проверка", {"A": "Стык"})
    codes = [("Основание", BORED.format(h=20, r=2.1)), ("Плита", BORED.format(h=6, r=2.75)),
             ("Козырёк", BLOCK.format(z=5, w=20, d=40, h=10)), ("Лишняя", BLOCK.format(z=0, w=10, d=10, h=10))]
    for name, code in codes:
        write(p.new_part("A", name, "mill", "Д16Т").script, code)
    write(tmp_path / "assemblies" / "asm.py", """from build123d import Pos
from cadv import Assembly
assembly = Assembly("Стык")
assembly.add("RVW-A-01")
assembly.add("RVW-A-02", loc=Pos(0, 0, 20))
assembly.add("RVW-A-03", loc=Pos(20, 0, 34), name="козырёк")
assembly.add("RVW-A-04", loc=Pos(0, 0, 200))
assembly.bolt("M5", "RVW-A-02", "RVW-A-01", count=2)
""")
    return Project(tmp_path)


def pixels(pic):
    from PIL import Image
    return np.asarray(Image.open(io.BytesIO(pic.png)).convert("RGB")).astype(int)


def reddish(a):
    return int(((a[..., 0] > 150) & (a[..., 1] < 110) & (a[..., 2] < 110)).sum())


def orange(a):
    return int(((a[..., 0] > 150) & (a[..., 1] > 80) & (a[..., 1] < 170) & (a[..., 2] < 70)).sum())


def test_picture(proj):
    one = picture(proj, "RVW-A-02", ["top"])
    a = pixels(one)
    dark = (a.sum(2) < 740)
    ys, xs = np.nonzero(dark[40:-40])
    assert abs((xs.max() - xs.min()) / (ys.max() - ys.min()) - 60 / 40) < 0.02  # пропорции вида сверху
    assert "сверху" in one.text
    # отверстие просвечивает: белая точка на месте оси
    cx, cy = (xs.max() + xs.min()) // 2, (ys.max() + ys.min()) // 2 + 40
    step = (xs.max() - xs.min()) / 60
    assert a[cy, int(cx + 20 * step)].min() > 240 and a[cy, cx].min() < 240
    assert reddish(pixels(picture(proj, "RVW-A-01", ["front"]))) == 0
    assert reddish(pixels(picture(proj, "RVW-A-01", ["front"], section="y=0"))) > 1000
    hot = picture(proj, "asm", ["iso"], highlight=["козырёк"])
    assert orange(pixels(hot)) > 200 and "Козырёк" in hot.text.split("Оранжевым")[1]
    assert "Винт M5" in hot.text and "Винт" not in picture(proj, "asm", ["iso"], hide=["Винт"]).text
    near = picture(proj, "asm", center=[20, 0, 26], radius=10)
    assert "front" in near.text
    for bad in (dict(views=["сбоку"]), dict(section="z"), dict(only=["НЕТ"])):
        with pytest.raises(ProjectError):
            picture(proj, "asm", **bad)


def test_dims_and_gap(proj):
    d = review.dims(proj, "RVW-A-02")
    assert d["size"] == [60, 40, 6] and d["flat_faces_at"]["Z"] == [0, 6]
    assert d["holes"][0]["d"] == 5.5 and d["holes"][0]["between_centers"] == [40]
    g = review.gap(proj, "asm", "RVW-A-02", "козырёк")["positions"][0]
    assert g["gap"] == 8 and g["parts"] == ["RVW-A-02", "козырёк"]
    assert review.gap(proj, "asm", "RVW-A-01", "RVW-A-02")["positions"][0]["note"] == "касаются"
    with pytest.raises(ProjectError, match="В сборке нет"):
        review.gap(proj, "asm", "RVW-A-01", "нет")


def test_overview_and_review(proj):
    o = review.overview(proj, "asm")
    assert next(p for p in o["parts"] if p["name"] == "RVW-A-01")["touches"] == ["RVW-A-02"]
    assert o["joints"] == ["RVW-A-02 → RVW-A-01: 2× Винт M5×16 DIN 912"] and len(o["separate_groups"]) == 3
    r = review.review(proj, "asm")
    text = "\n".join(r["findings"])
    assert "не подлезть ключом: мешает «козырёк» — 1 из 2" in text
    assert "ни с чем не соприкасается: RVW-A-04" in text
    assert "ни в одном соединении bolt(): RVW-A-03, RVW-A-04" in text
    assert r["ask_yourself"]


@pytest.mark.parametrize("tech,shape,words", [
    ("mill", lambda: Box(40, 40, 10) - Pos(0, 0, 3) * Box(20, 20, 4), "острых внутренних углов: 4"),
    ("mill", lambda: Box(40, 40, 10) - Pos(0, 0, 3) * fillet(Box(20, 20, 4).edges().filter_by(Axis.Z), 3), None),
    ("mill", lambda: Box(40, 40, 10) + Pos(0, 0, 7) * Box(20, 20, 4), None),  # бобышка — углы наружные
    ("mill", lambda: Box(40, 40, 10) - Pos(17, 0, 0) * Cylinder(2.5, 10), "стенка тоньше 1 мм"),
    ("mill", lambda: Box(40, 40, 60) - Cylinder(2, 60), "глубже 10 диаметров"),
    ("mill", lambda: Box(10, 10, 10) + Pos(30, 0, 0) * Box(10, 10, 10), "распалась на 2"),
    ("laser", lambda: Box(40, 40, 8) - Cylinder(2, 8), "меньше толщины листа"),
    ("laser", lambda: Box(40, 40, 3) - Cylinder(2, 3), None),
])
def test_part_findings(tmp_path, tech, shape, words):
    p = Project.init(tmp_path, "FND", "Замечания", {"A": "Узел"})
    found = review.part_findings(p, p.new_part("A", "Деталь", tech, "Д16Т"), shape())
    assert (found == []) if words is None else any(words in f for f in found), found


def test_mcp_server_gives_picture_and_reason(proj):
    """Настоящий сервер: картинка приходит картинкой, а текст ошибки доходит до LLM."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def talk():
        params = StdioServerParameters(command=sys.executable, args=["-m", "cadv.cli", "mcp"], cwd=str(proj.root))
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            return (await s.call_tool("view", {"target": "RVW-A-02", "views": ["iso"]}),
                    await s.call_tool("part_source", {"part": "НЕТ"}))
    pic, err = asyncio.run(talk())
    assert [c.type for c in pic.content] == ["image", "text"]
    assert "НЕТ" in err.content[0].text


def test_iges_roundtrip(tmp_path):
    """Прямые обращения к ядру работают и с OCP, и с nanocct."""
    from cadv.models import _import_file, _write
    path = _write(Box(10, 20, 30) - Cylinder(2, 30), tmp_path, "iges")
    assert np.allclose(tuple(_import_file(path).bounding_box().size), (10, 20, 30), atol=0.05)

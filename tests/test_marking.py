import ezdxf
import pytest
from build123d import Box, Pos

from cadv.marking import MarkingError, choose_placement, export_laser_dxf


def test_hidden_face_is_never_chosen():
    plate = Box(120, 80, 3)
    cover = Pos(0, 0, 30) * Box(200, 200, 10)  # сверху всё закрыто
    with pytest.raises(MarkingError, match="видно в сборке"):
        choose_placement(plate, "FRZ-X-09 r1", "laser", {"face": "+Z"}, [cover])


def test_laser_falls_back_to_back_side(tmp_path):
    plate = Box(120, 80, 3)
    cover = Pos(0, 0, 30) * Box(200, 200, 10)
    pl = choose_placement(plate, "FRZ-X-09 r1", "laser", {"face": "+Z|-Z"}, [cover])
    assert pl.normal[2] < -0.99 and pl.hidden == 0
    export_laser_dxf(plate, pl, str(tmp_path / "p.dxf"))
    layers = {e.dxf.layer for e in ezdxf.readfile(tmp_path / "p.dxf").modelspace()}
    assert layers == {"CUT", "ENGRAVE_BACK"}


def test_mill_part_chooses_visible_side_face():
    block = Box(100, 60, 20)
    cover = Pos(0, 0, 20) * Box(100, 60, 20)  # на блок сверху поставили другую деталь
    pl = choose_placement(block, "FRZ-Z-09 r1", "mill", {}, [cover])
    assert pl.normal[2] < 0.9 and pl.hidden <= 0.2


def test_stroke_font_and_gcode(tmp_path):
    from cadv.marking import apply_marking, export_engrave_gcode
    from cadv.stroke import StrokeFontError, stroke_paths

    block = Box(100, 60, 20)
    pl = choose_placement(block, "FRZ-Z-09 r12", "mill", {})
    marked = apply_marking(block, pl, "mill", {})
    assert 2 < block.volume - marked.volume < 30  # тонкие канавки, а не контурные буквы
    g = export_engrave_gcode(pl, str(tmp_path / "e.nc"), {}, "FRZ-Z-09.r12")
    nc = (tmp_path / "e.nc").read_text()
    assert g["strokes"] >= 15 and "G1 Z-0.25" in nc and nc.rstrip().endswith("M30")
    xs = [float(t[1:]) for line in nc.splitlines() if line.startswith("G") for t in line.split() if t[0] == "X"]
    assert max(map(abs, xs)) < 40  # координаты от центра надписи
    with pytest.raises(StrokeFontError):
        stroke_paths("Ж", 5)

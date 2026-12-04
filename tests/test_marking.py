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

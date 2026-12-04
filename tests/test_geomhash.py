from build123d import Align, Box, BuildPart, BuildSketch, Circle, Cylinder, Locations, Mode, Pos, Rectangle, extrude

from cadv.geomhash import geometry_hash, geometry_summary, holes


def plate_algebra():
    return Box(100, 60, 10) - Pos(20, 0, 0) * Cylinder(4, 10)


def plate_builder():
    with BuildPart() as bp:
        with BuildSketch():
            Rectangle(100, 60)
            with Locations((20, 0)):
                Circle(4, mode=Mode.SUBTRACT)
        extrude(amount=10)
    return Pos(0, 0, -5) * bp.part


def test_hash_independent_of_script_style():
    assert geometry_hash(plate_algebra()) == geometry_hash(plate_builder())


def test_hash_changes_with_hole():
    moved = Box(100, 60, 10) - Pos(21, 0, 0) * Cylinder(4, 10)
    bigger = Box(100, 60, 10) - Pos(20, 0, 0) * Cylinder(4.5, 10)
    h = geometry_hash(plate_algebra())
    assert geometry_hash(moved) != h
    assert geometry_hash(bigger) != h


def test_hash_includes_material():
    s = plate_algebra()
    assert geometry_hash(s, {"material": "Д16Т"}) != geometry_hash(s, {"material": "PETG"})


def test_holes_detected_not_bosses():
    s = Box(100, 60, 10) - Pos(20, 0, 0) * Cylinder(4, 10)
    s += Pos(-20, 0, 5) * Cylinder(6, 8, align=(Align.CENTER, Align.CENTER, Align.MIN))  # бобышка
    hs = holes(s)
    assert len(hs) == 1
    assert hs[0]["d"] == 8.0 and hs[0]["center"] == [20.0, 0.0, 0.0] and hs[0]["depth"] == 10.0


def test_summary_fields():
    s = geometry_summary(plate_algebra())
    assert s["bbox_max"] == [50.0, 30.0, 5.0]
    assert len(s["inertia"]) == 6

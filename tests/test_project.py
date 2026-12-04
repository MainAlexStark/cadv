import shutil

import pytest

from cadv.build import BuildError, build_part
from cadv.interfaces import InterfaceError, Resolver, iface, use_resolver
from cadv.project import Project, ProjectError
from conftest import write


def test_init_and_autonumber(tmp_path):
    p = Project.init(tmp_path / "laser", "LSR2", "Лазер", {"B": "Основание"})
    a = p.new_part("B", "Стенка", "лазер", "Сталь", 3)
    b = p.new_part("B", "Дно", "laser")
    assert (a.id, b.id) == ("LSR2-B-01", "LSR2-B-02")
    shutil.rmtree(b.path)  # номер не переиспользуется после удаления
    p = Project(p.root)
    assert p.new_part("B", "Крышка", "print").id == "LSR2-B-03"
    v = p.new_vendor("M5", "B", "Винт M5", interfaces={"d": 5})
    assert v.id == "LSR2-B-P01"
    with pytest.raises(ProjectError):
        p.new_part("Q", "нет узла", "mill")
    assert (p.root / ".git").exists()


def test_iface_records_reads(frezer):
    res = build_part(frezer, frezer.part("FRZ-Z-01"))
    assert res.reads == {"BF12.holes_dx": 46.0, "BF12.hole_d": 5.5, "HM12.holes_dx": 52.0, "HM12.hole_d": 6.6}
    assert res.geom_hash and (frezer.root / "build" / "FRZ-Z-01" / "model.step").exists()


def test_measured_wins(frezer):
    frezer.set_measured("HM12.holes_dx", 50)
    r = Resolver(frezer.interface_sources())
    with use_resolver(r):
        assert iface("HM12.holes_dx") == 50
        assert iface("FRZ-Z-P01.holes_dx") == 50  # по номеру тоже
    with pytest.raises(InterfaceError):
        r.resolve("HM12.nope")


def test_iface_outside_build():
    with pytest.raises(RuntimeError):
        iface("HM12.axis_height")


def test_unknown_iface_is_build_error(frezer):
    write(frezer.part("FRZ-Z-01").script, "from build123d import *\nfrom cadv import iface\npart = Box(1, 1, iface('HM12.zzz'))\n")
    with pytest.raises(BuildError, match="zzz"):
        build_part(frezer, frezer.part("FRZ-Z-01"))

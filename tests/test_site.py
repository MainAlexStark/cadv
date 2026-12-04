import ezdxf

from cadv import ops
from cadv.project import Project
from cadv.site import build_site
from conftest import write


def _with_viewer(p: Project) -> Project:
    y = p.root / "project.yaml"
    write(y, y.read_text() + "\nviewer_url: https://example.org/frz/\n")
    return Project(p.root)


def test_qr_on_laser_and_print(frezer):
    p = _with_viewer(frezer)
    rx = ops.release(p, "FRZ-X-01")
    assert rx.manifest["marking"]["qr"]["url"] == "https://example.org/frz/FRZ-X-01/r1.html"
    doc = ezdxf.readfile(rx.path / "part.dxf")
    engrave = [e for e in doc.modelspace() if e.dxf.layer == "ENGRAVE"]
    assert len(engrave) > 30  # текст + модули QR
    # фрезерная деталь — без QR
    rz = ops.release(p, "FRZ-Z-01")
    assert rz.manifest["marking"]["qr"] is None


def test_site_pages_and_banners(frezer):
    ops.release(frezer, "FRZ-Z-01")
    script = frezer.part("FRZ-Z-01").script
    write(script, script.read_text().replace("L, W, T = 200, 120, 15", "L, W, T = 210, 120, 15"))
    p = Project(frezer.root)
    ops.release(p, "FRZ-Z-01")
    res = build_site(p, "site", build=False)
    out = p.root / "site"
    assert (out / "index.html").exists() and (out / "status.json").exists()
    r1 = (out / "FRZ-Z-01" / "r1.html").read_text()
    r2 = (out / "FRZ-Z-01" / "r2.html").read_text()
    assert "Устарела: актуальна r2" in r1 and "b-bad" in r1
    assert "Актуальная ревизия" in r2 and "model-viewer" in r2
    assert (out / "FRZ-Z-01" / "r2.glb").exists() and (out / "FRZ-Z-01" / "r2.svg").exists()
    assert any((out / "assemblies").glob("*.html"))
    assert res["pages"] >= 4

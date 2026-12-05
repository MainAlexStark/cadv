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


def test_publish_rsyncs_built_site(frezer, monkeypatch):
    import subprocess

    import pytest

    from cadv.site import publish

    with pytest.raises(ValueError, match="viewer_publish"):
        publish(frezer, build=False)
    calls, real_run = [], subprocess.run

    def fake_run(cmd, *a, **kw):  # git оставляем настоящим, ssh/rsync — перехватываем
        if cmd[0] in ("ssh", "rsync", "scp"):
            calls.append(cmd)
            return None
        return real_run(cmd, *a, **kw)
    monkeypatch.setattr(subprocess, "run", fake_run)
    res = publish(frezer, "deploy@vps:/opt/cadv/viewer/sites/frz", build=False)
    assert calls[0] == ["ssh", "deploy@vps", "mkdir", "-p", "/opt/cadv/viewer/sites/frz/"]
    assert calls[1][-1] == "deploy@vps:/opt/cadv/viewer/sites/frz/" and calls[1][0] in ("rsync", "scp")
    assert (frezer.root / "build" / "site" / "index.html").exists() and res["pages"] > 1


def test_viewer_deploy_script_is_valid_bash():
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "viewer"
    subprocess.run(["bash", "-n", str(root / "deploy.sh")], check=True)
    for f in ("docker-compose.yaml", "Caddyfile", "deploy/cadv-viewer.env.example"):
        assert (root / f).exists()

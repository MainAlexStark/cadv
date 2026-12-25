"""Правки человека: STEP из CAD и параметры."""
import json

import pytest
from build123d import Box, Cylinder, Pos, export_step, import_step

from cadv import handedit, ops, params
from cadv.build import build_part
from cadv.mcp_server import make_tools
from cadv.models import discover
from cadv.project import Project, ProjectError
from cadv.vcs import Repo
from conftest import git, write

CODE = """from build123d import *

W, H = 80, 50  # размеры плиты
T = 8  # толщина
D = 5.5
part = Box(W, H, T)
for x in (-25, 25):
    part -= Pos(x, 0, 0) * Cylinder(D / 2, T)
"""
PID = "HND-A-01"


@pytest.fixture
def proj(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    tools = make_tools(root)
    t = {k: (lambda f: lambda *a, **kw: json.loads(f(*a, **kw)))(f) for k, f in tools.items()}
    t["project_init"]("HND", "Правки", {"A": "Корпус"})
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "test")
    t["part_new"]("A", "Плита", "mill", "Д16Т")
    assert t["part_write"](PID, CODE, "Плита")["written"]
    return root, t


def human(root, path, change):
    """Правка в CAD: берём геометрию детали, меняем, сохраняем STEP."""
    pr = Project(root)
    export_step(change(build_part(pr, pr.part(PID), write=False).shape), str(path))
    return str(path)


def move_hole(shape):
    shape = shape + Pos(25, 0, 0) * Cylinder(2.75, 8)
    return (shape - Pos(28, 0, 0) * Cylinder(3, 8)).clean()


def log(root):
    return [(c["subject"], c.get("agent")) for c in Repo(root).graph()["commits"]]


def test_cad_edit_goes_to_code(proj, tmp_path):
    root, t = proj
    r = t["cad_accept"](PID, human(root, tmp_path / "плита.step", move_hole))
    assert len(r["diff"]["holes_added"]) == 1 and len(r["diff"]["holes_removed"]) == 1
    assert r["diff"]["material_added"] and r["diff"]["material_removed"]
    assert log(root)[0] == (f"Правка в CAD: {PID}, отверстия +1, отверстия −1", None)
    # форма из CAD действует сразу
    pr = Project(root)
    res = build_part(pr, pr.part(PID), write=False)
    assert res.edited and 6.0 in [h["d"] for h in res.summary["holes"]]
    assert [i.level for i in ops.check(pr) if i.where == PID] == ["warning"]
    assert [m for m in discover(root) if m["id"] == PID][0]["cad_edit"]
    assert t["cad_edits"]()[0]["part"] == PID and "cad_edit" in t["part_source"](PID)
    # первая попытка не точна, вторая сходится
    half = t["part_edit"](PID, [{"old": "(-25, 25)", "new": "(-25, 28)"}], "Отверстие правее")
    assert half["written"] and not half["cad_edit"]["done"] and half["cad_edit"]["left"]
    full = t["part_edit"](PID, [{"old": "for x in (-25, 28):\n    part -= Pos(x, 0, 0) * Cylinder(D / 2, T)",
                                 "new": "for x, d in ((-25, D), (28, 6)):\n    part -= Pos(x, 0, 0) * Cylinder(d / 2, T)"}],
                          "Отверстие Ø6, как в CAD")
    assert full["cad_edit"]["done"]
    assert not handedit.step_path(pr.part(PID)).exists() and t["cad_edits"]() == []
    assert Repo(root).status()["files"] == [] and log(root)[0][1] == "Claude"
    # отмена переноса возвращает правленый STEP
    t["undo"]()
    assert handedit.step_path(pr.part(PID)).exists()


def test_same_shape_and_shift(proj, tmp_path):
    root, t = proj
    before = log(root)
    assert not t["cad_accept"](PID, human(root, tmp_path / "a.step", lambda s: s))["changed"]
    with pytest.raises(ProjectError, match="сдвинута"):
        t["cad_accept"](PID, human(root, tmp_path / "b.step", lambda s: Pos(0, 0, 4) * s))
    write(tmp_path / "c.f3d", "x")
    with pytest.raises(ProjectError, match="STEP"):
        t["cad_accept"](PID, str(tmp_path / "c.f3d"))
    assert log(root) == before


def test_reject_and_back_to_code(proj, tmp_path):
    root, t = proj
    f = human(root, tmp_path / "a.step", move_hole)
    plain = human(root, tmp_path / "b.step", lambda s: s)
    t["cad_accept"](PID, f)
    t["cad_reject"](PID)
    assert t["cad_edits"]() == [] and log(root)[0] == (f"Правка из CAD отклонена: {PID}", "Claude")
    t["cad_accept"](PID, f)
    assert t["cad_accept"](PID, plain)["changed"] and t["cad_edits"]() == []


def test_engraved_number_is_not_an_edit(proj, tmp_path):
    root, t = proj
    assert t["release"](PID)["rev"] == "r1"
    marked = Project(root).latest(PID).path / "model.step"
    assert not t["cad_accept"](PID, str(marked))["changed"]
    edited = tmp_path / "m.step"
    export_step(import_step(str(marked)) - Pos(0, 18, 0) * Cylinder(2, 8), str(edited))
    r = t["cad_accept"](PID, str(edited))
    assert len(r["diff"]["holes_added"]) == 1 and len(r["diff"]["material_removed"]) == 1
    done = t["part_edit"](PID, [{"old": "for x in", "new": "part -= Pos(0, 18, 0) * Cylinder(2, T)\nfor x in"}], "Ø4")
    assert done["cad_edit"]["done"]


def test_release_from_cad(proj, tmp_path):
    root, t = proj
    t["cad_accept"](PID, human(root, tmp_path / "a.step", lambda s: s - Pos(0, 25, 4) * Box(10, 6, 4)))
    r = t["release"](PID)
    rev = Project(root).latest(PID)
    assert r["rev"] == "r1" and rev.manifest["from_cad"]


def test_params():
    code = 'Ш, T = -5, 2.5  # ширина\nN = 4\nN = 5\nbad = "x"\nname = N * 2\nК = 3  # шаг\npart = 1 if T else 2\n'
    assert [(p["name"], p["value"], p["note"]) for p in params.read(code)] == [
        ("Ш", -5, ", 2.5  # ширина".partition("#")[2].strip()), ("T", 2.5, "ширина"), ("К", 3, "шаг")]
    new = params.write(code, {"T": "3,25", "Ш": 7, "К": 3})
    assert new == code.replace("-5, 2.5", "7, 3.25")
    assert params.describe(code, new) == "Ш -5 → 7, T 2.5 → 3.25"
    for bad in ({"T": "abc"}, {"T": "nan"}, {"Z": 1}):
        with pytest.raises(ProjectError):
            params.write(code, bad)


def test_program(proj, tmp_path, monkeypatch):
    """Программа на компьютере: размеры без Python и приём STEP из CAD."""
    from starlette.testclient import TestClient

    from cadv.client.config import Config, project_id
    from cadv.client.local import create_app
    root, _t = proj
    monkeypatch.setenv("CADV_HOME", str(tmp_path / "home"))
    step = human(root, tmp_path / "a.step", move_hole)
    with TestClient(create_app(Config()), base_url="http://127.0.0.1:7357", headers={"X-Cadv": "1"}) as c:
        assert c.post("/api/local/add", json={"path": str(root)}).status_code == 200
        base = f"/api/l/{project_id(root)}/parts/{PID}"
        assert [p["name"] for p in c.get(f"{base}/params").json()["params"]] == ["W", "H", "T", "D"]
        assert c.post(f"{base}/params", json={"values": {"T": "10", "D": "6,5"}}).status_code == 200
        assert log(root)[0] == (f"{PID}: T 8 → 10, D 5.5 → 6.5", None)
        bad = c.post(f"{base}/params", json={"values": {"W": 0}})
        assert bad.status_code == 400 and "не строится" in bad.json()["error"]
        assert "W, H = 80, 50" in Project(root).part(PID).script.read_text("utf-8")
        with open(step, "rb") as f:
            r = c.post(f"{base}/cad-edit?name=плита.step", content=f.read())
        assert r.status_code == 200 and r.json()["changed"], r.text
        assert log(root)[0][0].startswith(f"Правка в CAD: {PID}") and handedit.pending(Project(root)) == [PID]
        assert handedit.info(Project(root).part(PID)) == {"file": "плита.step"}
        assert c.post(f"{base}/params", json={"values": {"T": 9}}).status_code == 400
        assert c.post(f"{base}/cad-edit/reject", json={}).status_code == 200
        assert handedit.pending(Project(root)) == []
        assert c.get(f"/api/l/{project_id(root)}/parts/HND-A-99/params").status_code == 404

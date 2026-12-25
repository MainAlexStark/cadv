"""Одна история на двоих: версии LLM и человека, слияние правок, отмена."""
import json

import pytest

from cadv import edits
from cadv.mcp_server import make_tools
from cadv.project import Project
from cadv.vcs import Repo
from conftest import git, write

CODE = """from build123d import *

width = 60
height = 40

thick = 5

part = Box(width, height, thick)
"""


@pytest.fixture
def proj(tmp_path):
    tools = make_tools(tmp_path)
    raw = {k: (lambda f: lambda *a, **kw: json.loads(f(*a, **kw)))(f) for k, f in tools.items()}
    raw["project_init"]("EDT", "Правки", {"A": "Корпус"})
    git(tmp_path, "config", "user.email", "test@example.com")
    git(tmp_path, "config", "user.name", "test")
    raw["part_new"]("A", "Плита", "mill", "Д16Т")
    assert raw["part_write"]("EDT-A-01", CODE, "Плита 60×40×5")["written"]
    return tmp_path, raw


def log(root):
    """[(описание, кто)] от новых к старым."""
    return [(c["subject"], c.get("agent")) for c in Repo(root).graph()["commits"]]


def script(root):
    return Project(root).part("EDT-A-01").script


def test_every_edit_is_a_version(proj):
    root, t = proj
    assert log(root)[0] == ("Плита 60×40×5", "Claude")
    r = t["part_edit"]("EDT-A-01", [{"old": "thick = 5", "new": "thick = 8"}], "Толще: прогибалась")
    assert r["written"] and r["changed"]["size"] == [[60, 40, 5], [60, 40, 8]]
    assert log(root)[0] == ("Толще: прогибалась", "Claude")
    assert Repo(root).status()["files"] == []
    info = Repo(root).commit(r["sha"])
    assert info["agent"] == "Claude" and "Cadv-Agent" not in info["body"] and info["author"] == "test"


def test_manual_edit_saved_separately(proj):
    root, t = proj
    write(script(root), CODE.replace("width = 60", "width = 70"))
    r = t["part_edit"]("EDT-A-01", [{"old": "thick = 5", "new": "thick = 6"}], "Толщина 6")
    assert r["written"]
    assert log(root)[:2] == [("Толщина 6", "Claude"), ("Правки в файлах: EDT-A-01", None)]
    assert "width = 70" in script(root).read_text("utf-8")


def test_whole_rewrite_does_not_overwrite_human(proj):
    root, t = proj
    base = t["part_source"]("EDT-A-01")["version"]
    write(script(root), CODE.replace("width = 60", "width = 70"))
    mine = CODE.replace("thick = 5", "thick = 6")
    r = t["part_write"]("EDT-A-01", mine)
    assert not r["written"] and "base" in r["error"]
    r = t["part_write"]("EDT-A-01", mine, "Толщина 6", base)
    assert r["written"] and r["merged"]
    text = script(root).read_text("utf-8")
    assert "width = 70" in text and "thick = 6" in text


def test_conflict_keeps_human_version(proj):
    root, t = proj
    base = t["part_source"]("EDT-A-01")["version"]
    human = CODE.replace("width = 60", "width = 70")
    write(script(root), human)
    r = t["part_write"]("EDT-A-01", CODE.replace("width = 60", "width = 80"), "Шире", base)
    assert not r["written"] and "width = 70" in r["conflict"] and "width = 80" in r["conflict"]
    assert script(root).read_text("utf-8") == human


def test_broken_or_ambiguous_edit_changes_nothing(proj):
    root, t = proj
    before = log(root)
    r = t["part_edit"]("EDT-A-01", [{"old": "thick = 5", "new": "thick = oops"}])
    assert not r["written"] and "oops" in r["error"]
    from cadv.project import ProjectError
    with pytest.raises(ProjectError, match="встречается 2 раз"):
        t["part_edit"]("EDT-A-01", [{"old": "thick", "new": "t"}])
    assert script(root).read_text("utf-8") == CODE and log(root) == before


def test_undo_skips_human_edits(proj):
    root, t = proj
    t["part_edit"]("EDT-A-01", [{"old": "thick = 5", "new": "thick = 8"}], "Толще")
    write(script(root), script(root).read_text("utf-8").replace("width = 60", "width = 70"))
    assert t["undo"]()["undone"] == "Толще"
    text = script(root).read_text("utf-8")
    assert "thick = 5" in text and "width = 70" in text
    assert log(root)[0] == ("Отмена: Толще", "Claude")
    # следующая отмена берёт предыдущую правку Claude, её строку человек уже менял
    from cadv.project import ProjectError
    with pytest.raises(ProjectError, match="Плита 60×40×5"):
        t["undo"]()
    st = Repo(root).status()
    assert st["files"] == [] and not st["merging"]


def test_undo_new_part_keeps_number(proj):
    root, t = proj
    assert t["part_new"]("A", "Лишняя", "mill", "Д16Т")["part"] == "EDT-A-02"
    t["undo"]()
    assert "EDT-A-02" not in Project(root).parts()
    assert t["part_new"]("A", "Нужная", "mill", "Д16Т")["part"] == "EDT-A-03"


def test_release_and_branch(proj):
    root, t = proj
    write(script(root), CODE.replace("width = 60", "width = 70"))
    assert t["release"]("EDT-A-01")["rev"] == "r1"
    h = log(root)
    assert h[0][1] == "Claude" and ("Правки в файлах: EDT-A-01", None) in h


def test_assembly_edit(proj):
    root, t = proj
    code = 'from cadv import Assembly\nassembly = Assembly("Узел")\nassembly.add("EDT-A-01")\n'
    assert t["assembly_write"]("unit", code, "Сборка узла")["written"]
    r = t["assembly_edit"]("unit", [{"old": '"Узел"', "new": '"Узел А"'}], "Имя")
    assert r["written"] and log(root)[0] == ("Имя", "Claude")
    r = t["assembly_edit"]("unit", [{"old": "EDT-A-01", "new": "EDT-A-77"}])
    assert not r["written"] and "EDT-A-01" in (root / "assemblies/unit.py").read_text("utf-8")


def test_agent_name_from_env(proj, monkeypatch):
    root, t = proj
    monkeypatch.setenv("CADV_AGENT", "Codex")
    t["part_edit"]("EDT-A-01", [{"old": "thick = 5", "new": "thick = 7"}])
    assert log(root)[0] == ("Правка EDT-A-01", "Codex")


def test_without_git(tmp_path):
    p = Project.init(tmp_path, "EDT", "Правки", {"A": "Корпус"})
    assert edits.save_manual(p.root) is None or Repo(p.root).status()["files"] == []

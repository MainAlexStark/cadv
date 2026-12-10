"""Ядро работы с версиями: ветки, отложенные правки, слияние с конфликтом, откат."""
from pathlib import Path

import pytest

from cadv.vcs import Conflict, Repo, VcsError, check_branch_name


def make(tmp_path: Path) -> Repo:
    r = Repo.init(tmp_path / "p")
    r.git("config", "user.email", "t@example.com")
    r.git("config", "user.name", "t")
    (r.path / "a.txt").write_text("1\n", encoding="utf-8")
    r.save("первая")
    return r


def test_save_and_graph(tmp_path):
    r = make(tmp_path)
    (r.path / "a.txt").write_text("2\n", encoding="utf-8")
    st = r.status()
    assert st["dirty"] and st["files"][0]["path"] == "a.txt"
    r.save("вторая")
    g = r.graph(limit=10)
    assert [c["subject"] for c in g["commits"]] == ["вторая", "первая"]
    assert g["commits"][0]["head"]


def test_switch_keeps_unsaved_changes_per_branch(tmp_path):
    r = make(tmp_path)
    main = r.head_branch()
    r.create_branch("idea", switch=False)
    (r.path / "a.txt").write_text("черновик\n", encoding="utf-8")
    res = r.switch("idea")
    assert res["saved"] and not r.status()["dirty"]
    assert (r.path / "a.txt").read_text(encoding="utf-8") == "1\n"
    assert r.status()["autosaves"] == {main: 1}
    res = r.switch(main)
    assert res["restored"]
    assert (r.path / "a.txt").read_text(encoding="utf-8") == "черновик\n"


def test_merge_conflict_resolve_and_restore(tmp_path):
    r = make(tmp_path)
    main = r.head_branch()
    r.create_branch("b")
    (r.path / "a.txt").write_text("из ветки\n", encoding="utf-8")
    r.save("в ветке")
    r.switch(main)
    (r.path / "a.txt").write_text("из main\n", encoding="utf-8")
    first = r.save("в main")
    with pytest.raises(Conflict) as e:
        r.merge("b")
    assert e.value.files == ["a.txt"]
    st = r.status()
    assert st["merging"] and st["merge_from"] == "b" and st["conflicts"] == ["a.txt"]
    r.resolve_conflict("a.txt", "theirs")
    r.finish_merge()
    assert (r.path / "a.txt").read_text(encoding="utf-8") == "из ветки\n"
    # откат — новая версия с содержимым старой, история не теряется
    r.restore_version(first)
    assert (r.path / "a.txt").read_text(encoding="utf-8") == "из main\n"
    assert len(r.graph(limit=50)["commits"]) == 5


def test_branch_names():
    check_branch_name("plita-z-18")
    check_branch_name("стол/т-паз")
    assert check_branch_name("новая ветка") == "новая-ветка"
    for bad in ("", "x..y", "-x", "a~1", "a:b"):
        with pytest.raises(VcsError):
            check_branch_name(bad)

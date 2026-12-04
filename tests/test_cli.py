from cadv.cli import main


def test_cli_smoke(frezer, capsys):
    root = str(frezer.root)
    assert main(["-C", root, "release", "FRZ-Z-01"]) == 0
    assert "FRZ-Z-01.r1" in capsys.readouterr().out
    assert main(["-C", root, "status", "--no-build"]) == 0
    assert main(["-C", root, "bom"]) == 0
    assert "FRZ-Z-01.r1" in capsys.readouterr().out
    assert main(["-C", root, "where", "FRZ-Z-01"]) == 0
    assert main(["-C", root, "measure", "HM12.holes_dx", "50"]) == 0
    assert "FRZ-Z-01.r1" in capsys.readouterr().out
    assert main(["-C", root, "check", "axis_z"]) == 0
    assert main(["-C", root, "release", "NOPE-1"]) == 2


def test_cli_init_new(tmp_path, capsys):
    assert main(["init", "WNG", "--dir", str(tmp_path / "w"), "--node", "A=Крыло"]) == 0
    assert main(["-C", str(tmp_path / "w"), "new", "A", "Нервюра", "--tech", "laser"]) == 0
    assert "WNG-A-01" in capsys.readouterr().out

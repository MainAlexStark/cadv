import json
from pathlib import Path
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
    # 3D: покупные, каждая сборка (со STEP), проект целиком и каждый узел
    assert any((out / "assemblies").glob("*.glb")) and any((out / "assemblies").glob("*.step"))
    index = (out / "index.html").read_text()
    data = json.loads(index.split("id=cadv-data>")[1].split("</script>")[0])
    assert data["placements"] and "Z" in data["nodes"] and "_cadv/viewer.js" in index
    assert data["current"]["FRZ-Z-01"] == "r2" and all(len(pl["m"]) == 16 for pl in data["placements"])
    assert (out / "_cadv" / "three" / "three.module.min.js").exists()
    hist = (out / "versions.html").read_text()
    assert "История изделия" in hist and "vv-base" in hist


def test_history_versions(frezer, monkeypatch):
    from cadv import history
    p = Project(frezer.root)
    ops.release(p, "FRZ-Z-01")
    script = p.part("FRZ-Z-01").script
    write(script, script.read_text().replace("L, W, T = 200, 120, 15", "L, W, T = 210, 120, 15"))
    ops.release(Project(frezer.root), "FRZ-Z-01")
    assert len(history.versions(p)) == 1  # выпуски подряд — одна версия
    monkeypatch.setattr(history, "SESSION_GAP", 0)
    vs = history.versions(p)
    assert [v["released"] for v in vs][-2:] == [["FRZ-Z-01.r1"], ["FRZ-Z-01.r2"]]
    assert vs[-1]["revs"]["FRZ-Z-01"] == "r2"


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


def test_project_server_remote_and_site_hook(frezer, tmp_path):
    """Проект на сервере пользователя: remote + viewer_url, push, хук собирает сайт в sites/<код>."""
    import os
    import shutil
    import stat
    import subprocess
    import time
    from pathlib import Path

    from cadv import gitutil
    from cadv.ops import push_quiet, set_remote, sync
    from cadv.project import Project, ProjectError

    import pytest

    with pytest.raises(ProjectError, match="нет сервера"):
        sync(frezer)
    assert push_quiet(frezer) == ""

    # Как делает ./deploy.sh new-project: голый репозиторий с конфигом и хуками.
    hooks = Path(__file__).resolve().parent.parent / "viewer" / "hooks"
    sites = tmp_path / "sites"
    sites.mkdir()
    repo = tmp_path / "repos" / "frz.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(repo)], check=True)
    for k, v in (("cadv.code", "frz"), ("cadv.sites", str(sites)), ("cadv.branch", "main")):
        subprocess.run(["git", "-C", str(repo), "config", k, v], check=True)
    for h in ("post-receive", "cadv-build-site"):
        shutil.copy(hooks / h, repo / "hooks" / h)

    # docker подменён: «сборщик» кладёт страницу, отмечая, какой коммит собрал.
    fakebin = tmp_path / "bin"
    fakebin.mkdir()
    docker = fakebin / "docker"
    docker.write_text("#!/usr/bin/env bash\n[ \"$1\" = info ] && exit 0\n"
                      "out=\"${@: -1}\"; out=\"${out#/sites/}\"; src=\"\"\n"
                      "for a in \"$@\"; do case \"$a\" in *:/p) src=\"${a%:/p}\";; esac; done\n"
                      f"mkdir -p {sites}/$out && git -C \"$src\" log -1 --format=%s > {sites}/$out/index.html\n")
    docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
    os.environ["PATH"] = f"{fakebin}{os.pathsep}{os.environ['PATH']}"
    try:
        msg = set_remote(frezer, str(repo), "https://frz.cad.example.com/")
        assert "viewer_url: https://frz.cad.example.com" in msg
        assert Project(frezer.root).config["viewer_url"] == "https://frz.cad.example.com"
        assert gitutil.git(repo, "rev-parse", "main") == gitutil.git(frezer.root, "rev-parse", "HEAD")
        page = sites / "frz" / "index.html"
        for _ in range(100):
            if page.exists():
                break
            time.sleep(0.1)
        assert page.read_text().strip() == "cadv: сайт проекта https://frz.cad.example.com"
        assert not (sites / ".frz.new").exists()
        assert "frz.cad.example.com" in sync(Project(frezer.root))
    finally:
        os.environ["PATH"] = os.environ["PATH"].split(os.pathsep, 1)[1]


def test_viewer_hooks_are_valid_bash():
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "viewer"
    for f in ("hooks/post-receive", "hooks/cadv-build-site"):
        subprocess.run(["bash", "-n", str(root / f)], check=True)
    assert (root / "builder" / "Dockerfile").exists()


def test_server_connect_installs_and_wires_project(frezer, monkeypatch):
    """cadv connect: нет сервера → ставит, создаёт проект, подключает origin и viewer_url."""
    from types import SimpleNamespace

    import pytest

    from cadv import ops
    from cadv.project import ProjectError

    calls, wired = [], {}

    def fake_run(cmd, **kw):
        line = cmd[-1]
        calls.append((cmd[-2], line))
        if line.startswith("test -x"):
            return SimpleNamespace(returncode=0, stdout="no\n", stderr="")
        if "new-project" in line:
            return SimpleNamespace(returncode=0, stderr="", stdout="...\nCADV_REPO=/opt/cadv/viewer/repos/frz.git\n"
                                   "CADV_SITE=https://5-6-7-8.sslip.io/p/frz\n...")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(ops, "set_remote", lambda p, url, site: wired.update(url=url, site=site) or "ok")
    out = ops.server_connect(frezer, "5.6.7.8", run=fake_run)
    assert calls[0][0] == "root@5.6.7.8"
    assert "install.sh | sh" in calls[1][1] and calls[2][1].endswith("new-project FRZ")
    assert wired == {"url": "ssh://root@5.6.7.8/opt/cadv/viewer/repos/frz.git",
                     "site": "https://5-6-7-8.sslip.io/p/frz"}
    assert "сервер установлен" in out

    def denied(cmd, **kw):
        return SimpleNamespace(returncode=255, stdout="", stderr="root@5.6.7.8: Permission denied (publickey).")
    with pytest.raises(ProjectError, match="ssh-copy-id root@5.6.7.8"):
        ops.server_connect(frezer, "root@5.6.7.8", run=denied)


def test_deploy_default_domain_is_sslip_without_terminal(tmp_path):
    import os
    import shutil
    import subprocess
    from pathlib import Path

    viewer = Path(__file__).resolve().parent.parent / "viewer"
    subprocess.run(["sh", "-n", str(viewer / "install.sh")], check=True)
    work = tmp_path / "viewer"
    shutil.copytree(viewer, work, ignore=shutil.ignore_patterns("sites", "repos", "*.env"))
    fb = tmp_path / "bin"
    fb.mkdir()
    (fb / "curl").write_text("#!/bin/sh\necho 5.6.7.8\n")
    (fb / "curl").chmod(0o755)
    # Только функция выбора домена: запуск целиком требует Docker.
    script = (work / "deploy.sh").read_text().split('case "${1:-}" in')[0]
    (work / "probe.sh").write_text(script + '\nask_domain </dev/null; echo "DOMAIN=$DOMAIN"\n')
    env = {**os.environ, "PATH": f"{fb}{os.pathsep}{os.environ['PATH']}"}
    out = subprocess.run(["bash", str(work / "probe.sh")], capture_output=True, text=True, env=env, check=True)
    assert "DOMAIN=5-6-7-8.sslip.io" in out.stdout
    (work / "deploy").mkdir(exist_ok=True)
    (work / "deploy" / "cadv-viewer.env").write_text("CADV_VIEWER_PUBLIC_URL=https://cad.example.com\n")
    out = subprocess.run(["bash", str(work / "probe.sh")], capture_output=True, text=True, env=env, check=True)
    assert "DOMAIN=cad.example.com" in out.stdout


def test_site_vendor_parts_in_3d(tmp_path):
    """Покупные с моделью (vendor/<KEY>/part.py) видны в 3D и сами по себе, и в изделии."""
    import shutil
    import subprocess

    root = tmp_path / "slider"
    shutil.copytree(Path(__file__).resolve().parent.parent / "examples" / "slider", root)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    p = Project(root)
    build_site(p, "site", build=False)
    out = root / "site"
    for pid in ("SLD-R-P01", "SLD-R-P02", "SLD-D-P01"):
        assert (out / pid / "model.glb").exists(), pid
        assert "model-viewer" in (out / pid / "index.html").read_text()
    assert "по каталогу" in (out / "SLD-R-P01" / "index.html").read_text()
    assert (out / "assemblies" / "slider.lo.glb").exists() and "cadv-data" in (out / "index.html").read_text()


def test_user_invite_over_ssh(frezer):
    from types import SimpleNamespace

    import pytest

    from cadv import gitutil, ops
    from cadv.project import ProjectError

    with pytest.raises(ProjectError, match="не подключён"):
        ops.user_invite(frezer, "ivan")
    gitutil.git(frezer.root, "remote", "add", "origin", "ssh://root@5.6.7.8/var/lib/cadv/repos/frz.git")
    seen = []

    def fake(cmd, **kw):
        seen.append(cmd[-2:])
        if "users" in cmd[-1]:
            return SimpleNamespace(returncode=0, stdout="admin\tadmin\nivan\t\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="CADV_INVITE=https://cad.example.com/invite/abc\n", stderr="")
    out = ops.user_invite(frezer, "ivan", admin=True, run=fake)
    assert seen[0] == ["root@5.6.7.8", "/opt/cadv/viewer/deploy.sh user-add ivan --admin"]
    assert "https://cad.example.com/invite/abc" in out
    assert ops.users_list(frezer, run=fake) == [{"name": "admin", "admin": True}, {"name": "ivan", "admin": False}]


def test_auth_login_invite_and_admin(tmp_path, monkeypatch):
    """Учётки сайта: без входа — на /login, вход владельца, приглашение, права администратора."""
    import importlib.util
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    monkeypatch.setenv("CADV_DATA", str(tmp_path))
    monkeypatch.setenv("CADV_VIEWER_PUBLIC_URL", "https://cad.example.com")
    monkeypatch.setenv("CADV_VIEWER_OWNER_PASSWORD", "owner-pw-1")
    spec = importlib.util.spec_from_file_location(
        "cadv_auth", Path(__file__).resolve().parent.parent / "viewer" / "auth" / "app.py")
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    app.ensure_owner()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    opener = urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({}))

    def call(path, data=None, cookie=None, headers=None):
        req = urllib.request.Request(base + path, data=data.encode() if data else None,
                                     headers={**({"Cookie": cookie} if cookie else {}), **(headers or {})})
        try:
            r = opener.open(req)
            return r.status, r.headers, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read().decode()
    try:
        code, h, _ = call("/check", headers={"X-Forwarded-Uri": "/p/frz/SLD-R-01/r2.html"})
        assert code == 302 and h["Location"] == "/login?next=%2Fp%2Ffrz%2FSLD-R-01%2Fr2.html"
        assert call("/login", "name=admin&password=wrong")[0] == 401
        code, h, _ = call("/login", "name=admin&password=owner-pw-1&next=/p/frz/")
        assert code == 302 and h["Location"] == "/p/frz/"
        owner = h["Set-Cookie"].split(";")[0]
        assert call("/check", cookie=owner)[0] == 200
        _, _, body = call("/admin/invite", "name=ivan", cookie=owner)
        token = body.split("/invite/")[1].split("'")[0]
        assert call(f"/invite/{token}", "password=short")[0] == 200  # слишком короткий — форма снова
        code, h, _ = call(f"/invite/{token}", "password=ivan-pass-1")
        ivan = h["Set-Cookie"].split(";")[0]
        assert code == 302 and call("/check", cookie=ivan)[0] == 200
        assert call("/admin", cookie=ivan)[0] == 403
        assert call(f"/invite/{token}", "password=again-123")[0] == 404  # ссылка одноразовая
        call("/admin/delete", "name=ivan", cookie=owner)
        assert call("/check", cookie=ivan)[0] == 302  # удалённый выходит сразу
        code, h, _ = call("/login", "name=admin&password=owner-pw-1&next=//evil.example")
        assert h["Location"] == "/"
    finally:
        srv.shutdown()


def test_catalog_vendor_models():
    """Покупная без STEP и part.py получает габаритную модель по артикулу."""
    from cadv.catalog import shape_for
    cases = {("BF12", "BF12", "Опора фиксированная BF12"): (25, 60, 43),
             ("SFU1605", "SFU1605-400", "ШВП SFU1605 с гайкой"): (400, 48, 48),
             ("MGN12", "MGN12-300", "Рельс MGN12"): (300, 12, 8),
             ("M", "17HS4401", "Шаговый двигатель NEMA17"): (64, 42.3, 42.3)}
    for args, size in cases.items():
        bb = shape_for(*args, {}).bounding_box().size
        assert [round(v, 1) for v in (bb.X, bb.Y, bb.Z)] == list(size), args
    assert shape_for("PSU", "S-350-24", "Блок питания") is None
    # размеры из интерфейсов важнее таблицы
    bb = shape_for("BF12", "BF12", "Опора", {"axis_height": {"catalog": 30.0}}).bounding_box()
    assert bb.size.Z >= 30 + 12


def test_site_vendor_catalog_and_local_viewer(frezer, tmp_path):
    from cadv.site import build_site
    build_site(frezer, tmp_path / "s", build=False)
    vendor = (tmp_path / "s" / "FRZ-Z-P02" / "index.html").read_text("utf-8")
    assert "<model-viewer" in vendor and "упрощённая" in vendor
    assert "../_cadv/model-viewer.min.js" in vendor and "googleapis" not in vendor
    assert (tmp_path / "s" / "_cadv" / "model-viewer.min.js").stat().st_size > 500_000
    index = (tmp_path / "s" / "index.html").read_text("utf-8")
    assert "class=tile" in index and "FRZ-Z-P02/model.svg" in index

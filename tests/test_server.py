"""Сервер компании: первый запуск, сотрудники, проекты, git по HTTP, защита main, запрос на слияние,
и программа на компьютере поверх него."""
import json
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip("uvicorn")
pytest.importorskip("httpx")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def server(tmp_path, monkeypatch):
    import uvicorn

    from cadv.server.app import create_app

    monkeypatch.setenv("CADV_BUILD", "0")  # выгрузка моделей в фоне здесь не нужна
    port = free_port()
    app = create_app(tmp_path / "data", None)
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    t.join(5)


class Client:
    """Браузер с cookie-сессией."""

    def __init__(self, base: str):
        import http.cookiejar
        self.base = base
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def __call__(self, method: str, path: str, body=None, expect: int = 200):
        req = urllib.request.Request(self.base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json", "X-Cadv": "1"})
        try:
            with self.op.open(req) as r:
                code, data = r.status, r.read()
        except urllib.error.HTTPError as e:
            code, data = e.code, e.read()
        assert code == expect, (code, data[:300])
        return json.loads(data) if data and data[:1] in b"{[" else data


def git(cwd, *args, check=True):
    return subprocess.run(["git", *args], cwd=cwd, check=check, capture_output=True, text=True)


def test_team_flow(server, tmp_path):
    admin = Client(server)
    assert admin("GET", "/api/meta")["setup_needed"]
    admin("POST", "/api/setup", {"login": "alex", "password": "secret123", "company": "Станкострой"})
    assert not admin("GET", "/api/meta")["setup_needed"]

    # сотрудник по приглашению и сотрудник с паролем
    inv = admin("POST", "/api/users", {"login": "oleg", "name": "Олег"})
    token = inv["invite_url"].rsplit("/", 1)[1]
    oleg = Client(server)
    oleg("POST", f"/api/invite/{token}", {"password": "olegpass1"})
    assert oleg("GET", "/api/me")["user"]["login"] == "oleg"
    admin("POST", "/api/users", {"login": "ivan", "name": "Иван", "password": "ivanpass1"})

    # проект из шаблона, сотрудники могут писать
    p = admin("POST", "/api/projects", {"name": "Кронштейн", "slug": "bracket", "template": "build123d"})
    url = p["clone_url"]
    users = {u["login"] for u in admin("GET", "/api/users")["users"]}
    assert users == {"alex", "oleg", "ivan"}

    # git по HTTP с паролем сотрудника
    auth_url = url.replace("http://", "http://ivan:ivanpass1@")
    work = tmp_path / "work"
    git(tmp_path, "clone", "-q", auth_url, str(work))
    git(work, "config", "user.email", "ivan@example.com")
    git(work, "config", "user.name", "Иван")
    (work / "note.md").write_text("заметка\n", encoding="utf-8")
    git(work, "add", "-A")
    git(work, "commit", "-qm", "заметка")
    git(work, "push", "-q", "origin", "HEAD:refs/heads/ivan-note")

    # без пароля — нельзя
    anon = git(tmp_path, "clone", "-q", url, str(tmp_path / "anon"), check=False)
    assert anon.returncode != 0

    # лента: кто и что отправил
    feed = admin("GET", "/api/activity")["events"]
    push = [e for e in feed if e["kind"] in ("push", "branch_create")]
    assert push and push[0]["user"]["login"] == "ivan"

    br = {b["name"]: b for b in admin("GET", "/api/projects/bracket/branches")["branches"]}
    assert br["ivan-note"]["vs_base"]["ahead"] == 1

    # защищённая main: прямой push запрещён, только через запрос на слияние
    admin("PATCH", "/api/projects/bracket", {"protect_main": True})
    bad = git(work, "push", "origin", "HEAD:refs/heads/main", check=False)
    assert bad.returncode != 0 and "защищена" in bad.stderr

    mr = admin("POST", "/api/projects/bracket/merges", {"source": "ivan-note", "title": "Заметка"})["merge"]
    got = admin("GET", f"/api/projects/bracket/merges/{mr['number']}")
    assert got["merge"]["mergeable"]["ok"]
    admin("POST", f"/api/projects/bracket/merges/{mr['number']}/merge", {"delete_branch": True})
    tree = admin("GET", "/api/projects/bracket/tree?ref=main")
    assert "note.md" in {e["name"] for e in tree["entries"]}
    names = {b["name"] for b in admin("GET", "/api/projects/bracket/branches")["branches"]}
    assert "ivan-note" not in names


def test_local_app_clone_branch_push(server, tmp_path, monkeypatch):
    """Программа на компьютере: вход, скачать проект, новая ветка, сохранить и отправить."""
    from starlette.testclient import TestClient

    from cadv.client.config import Config
    from cadv.client.local import create_app

    admin = Client(server)
    admin("POST", "/api/setup", {"login": "alex", "password": "secret123"})
    admin("POST", "/api/projects", {"name": "Пустой", "slug": "empty", "template": "empty"})

    monkeypatch.setenv("CADV_HOME", str(tmp_path / "home"))
    cfg = Config()
    cfg.data["workspace"] = str(tmp_path / "ws")
    app = create_app(cfg)
    with TestClient(app, base_url="http://127.0.0.1:7357", headers={"X-Cadv": "1"}) as c:
        r = c.post("/api/login", json={"server": server, "login": "alex", "password": "secret123"})
        assert r.status_code == 200, r.text
        pid = c.post("/api/local/clone", json={"slug": "empty"}).json()["id"]
        path = Path(c.get(f"/api/l/{pid}/status").json()["path"])
        assert c.post(f"/api/l/{pid}/branch", json={"name": "proba"}).status_code == 200
        (path / "plate.step").write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")
        st = c.get(f"/api/l/{pid}/status").json()
        assert st["branch"] == "proba" and st["dirty"]
        assert c.post(f"/api/l/{pid}/save", json={"message": "плита"}).status_code == 200
        assert c.post(f"/api/l/{pid}/sync", json={"what": "push"}).status_code == 200
        # чужой хост не пускаем (защита от сайтов в браузере)
        assert TestClient(app, base_url="http://evil.example").get("/api/meta").status_code in (400, 403)

    names = {b["name"] for b in admin("GET", "/api/projects/empty/branches")["branches"]}
    assert "proba" in names


def test_big_push(server, tmp_path):
    """Большой push (git шлёт тело кусками): pack не должен обрываться («early EOF»)."""
    import os
    admin = Client(server)
    admin("POST", "/api/setup", {"login": "alex", "password": "secret123", "company": "Станкострой"})
    url = admin("POST", "/api/projects", {"name": "Большой", "slug": "big", "template": "none"})["clone_url"]
    work = tmp_path / "big"
    git(tmp_path, "init", "-q", "-b", "main", str(work))
    git(work, "config", "user.email", "a@b.c")
    git(work, "config", "user.name", "A")
    (work / "model.step").write_bytes(os.urandom(6 << 20))
    git(work, "add", "-A")
    git(work, "commit", "-qm", "большая модель")
    r = git(work, "push", "-q", url.replace("http://", "http://alex:secret123@"), "main:main", check=False)
    assert r.returncode == 0, r.stderr
    assert admin("GET", "/api/projects/big")["project"]["commits"] == 1


def test_desktop_app_download_and_client_info(tmp_path, monkeypatch):
    """Программа cadv для двойного щелчка: что ставить (/api/client) и откуда скачать (/app/<ос>)."""
    from starlette.testclient import TestClient

    from cadv.server.app import create_app
    monkeypatch.setenv("CADV_BUILD", "0")
    dist = tmp_path / "dist"
    monkeypatch.setenv("CADV_DIST", str(dist))
    c = TestClient(create_app(tmp_path / "data", "https://cad.example.ru"), follow_redirects=False)

    info = c.get("/api/client").json()
    assert info["source"].startswith("git+") and info["key"]
    r = c.get("/app/windows")  # в образе нет файла — на выпуск GitHub
    assert r.status_code == 302 and r.headers["location"].endswith("/app-latest/cadv-setup-windows.exe")
    assert c.get("/app/linux").status_code == 404

    (dist / "app").mkdir(parents=True)
    (dist / "app" / "cadv-macos.dmg").write_bytes(b"dmg")
    (dist / "cadv-0.6.0-py3-none-any.whl").write_bytes(b"whl")
    r = c.get("/app/macos")
    assert r.status_code == 200 and r.content == b"dmg" and "cadv-macos.dmg" in r.headers["content-disposition"]
    info = c.get("/api/client").json()
    assert info == {"version": info["version"], "key": "cadv-0.6.0-py3-none-any.whl",
                    "source": "cadv @ https://cad.example.ru/download/cadv-0.6.0-py3-none-any.whl"}



def test_local_build_step_from_code(tmp_path, monkeypatch):
    """Программа: «Собрать STEP» из кода рабочей папки (и несохранённых правок) — ход, ошибки, скачивание."""
    import time
    import zipfile

    from starlette.testclient import TestClient

    from cadv.client.config import Config
    from cadv.client.local import create_app

    monkeypatch.setenv("CADV_HOME", str(tmp_path / "home"))
    cfg = Config()
    cfg.data["workspace"] = str(tmp_path / "ws")
    proj = tmp_path / "box"
    proj.mkdir()
    (proj / "box.py").write_text("from build123d import *\nresult = Box(10, 20, 30)\n", encoding="utf-8")
    (proj / "bad.py").write_text("from build123d import *\nresult = Box(1, 1, 1) + nope\n", encoding="utf-8")
    app = create_app(cfg)

    def wait(c, pid):
        for _ in range(240):
            r = c.get(f"/api/l/{pid}/models?ref=WORK").json()
            if r["state"] not in ("building", "queued"):
                return r
            time.sleep(0.5)
        raise AssertionError("сборка не закончилась")

    with TestClient(app, base_url="http://127.0.0.1:7357", headers={"X-Cadv": "1"}) as c:
        pid = c.post("/api/local/add", json={"path": str(proj)}).json()["id"]
        # несохранённая правка: размер 40 вместо 30
        (proj / "box.py").write_text("from build123d import *\nresult = Box(10, 20, 40)\n", encoding="utf-8")
        assert c.post(f"/api/l/{pid}/build", json={}).json()["state"] == "building"
        r = wait(c, pid)
        by = {m["id"]: m for m in r["models"]}
        box, bad = by["script:box.py"], by["script:bad.py"]
        assert sorted(box["summary"]["bbox"]) == [10, 20, 40]
        assert "step" in box["files"] and "glb" in box["files"]
        assert "NameError" in bad["error"] and "nope" in (bad.get("trace") or "")
        p = r["progress"]
        assert p["phase"] == "finished" and p["total"] == 2 and p["done"] == 2
        assert [f["id"] for f in p["failed"]] == ["script:bad.py"]

        f = c.get(f"/api/l/{pid}/models/WORK/file?model=script:box.py&fmt=step&download=1")
        assert f.status_code == 200 and b"ISO-10303-21" in f.content[:200]
        assert "attachment" in f.headers["content-disposition"]
        z = c.get(f"/api/l/{pid}/models/WORK/zip?fmt=step")
        assert z.status_code == 200
        import io
        assert zipfile.ZipFile(io.BytesIO(z.content)).namelist() == ["box.step"]

        # без правок: показ не пересобирает, «Собрать» пробует заново только упавшую
        assert c.get(f"/api/l/{pid}/models?ref=WORK").json()["state"] == "done"
        c.post(f"/api/l/{pid}/build", json={})
        r = wait(c, pid)
        assert r["progress"]["total"] == 1 and len(r["progress"]["failed"]) == 1
        # исправили ошибку — собирается
        (proj / "bad.py").write_text("from build123d import *\nresult = Box(1, 1, 1)\n", encoding="utf-8")
        c.post(f"/api/l/{pid}/build", json={})
        r = wait(c, pid)
        assert not any(m.get("error") for m in r["models"])


def test_app_mirror_keeps_installers_fresh(tmp_path, monkeypatch):
    """Сервер докачивает новые установщики из выпуска и не раздаёт устаревшие."""
    from cadv.server.appdist import AppMirror
    monkeypatch.setenv("CADV_APP_MIRROR", "1")
    src = tmp_path / "gh"
    src.mkdir()
    (src / "cadv-setup-windows.exe").write_bytes(b"v1")
    m = AppMirror(tmp_path / "cache")
    m.checked = time.time()  # без настоящего GitHub
    url = (src / "cadv-setup-windows.exe").as_uri()

    assert m.local("cadv-setup-windows.exe") is None  # ещё ничего нет
    m.remote = {"cadv-setup-windows.exe": {"updated_at": "t1", "size": 2, "url": url}}
    assert m.local("cadv-setup-windows.exe") is None  # есть на GitHub, но не скачан — туда
    m._download("cadv-setup-windows.exe", m.remote["cadv-setup-windows.exe"])
    assert m.local("cadv-setup-windows.exe").read_bytes() == b"v1"

    (src / "cadv-setup-windows.exe").write_bytes(b"v2!")  # в выпуске новая сборка
    m.remote = {"cadv-setup-windows.exe": {"updated_at": "t2", "size": 3, "url": url}}
    assert m.local("cadv-setup-windows.exe") is None  # старую не отдаём
    m._download("cadv-setup-windows.exe", m.remote["cadv-setup-windows.exe"])
    assert m.local("cadv-setup-windows.exe").read_bytes() == b"v2!"

    m.remote = None  # GitHub недоступен — раздаём скачанное
    assert m.local("cadv-setup-windows.exe").read_bytes() == b"v2!"


def _app_copy(tmp_path, monkeypatch, data, updated_at="2026-01-02T00:00:00Z"):
    """Копия установщика, как её публикует app.yml (app/mirror.py), по адресам file://."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("app_mirror", Path(__file__).parents[1] / "app/mirror.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    name = "cadv-setup-windows.exe"
    files, out = tmp_path / "files", tmp_path / "out"
    files.mkdir(exist_ok=True)
    (files / name).write_bytes(data)
    mod.split(files, [{"name": name, "size": len(data), "updated_at": updated_at}], out, part=4)
    mod.set_base(out / "app.json", (out / "parts").as_uri())
    monkeypatch.setenv("CADV_APP_FALLBACK", (out / "app.json").as_uri())
    return name, out


def test_app_mirror_without_github(tmp_path, monkeypatch):
    from cadv.server.appdist import AppMirror
    name, out = _app_copy(tmp_path, monkeypatch, b"0123456789")
    m = AppMirror(tmp_path / "cache")
    m.checked = time.time()

    monkeypatch.setattr(m, "_github", lambda: None)  # не отвечает и API
    m._check()
    assert m.local(name).read_bytes() == b"0123456789"

    # API отвечает, а сам файл с github.com не скачивается
    _app_copy(tmp_path, monkeypatch, b"abcdefghijk", "2026-01-03T00:00:00Z")
    gone = {"updated_at": "2026-01-03T00:00:00Z", "size": 11, "url": (tmp_path / "нет").as_uri()}
    monkeypatch.setattr(m, "_github", lambda: {name: dict(gone)})
    m._check()
    assert m.local(name).read_bytes() == b"abcdefghijk"

    # копия отстала от скачанного — назад не откатываемся
    _app_copy(tmp_path, monkeypatch, b"0123456789")
    monkeypatch.setattr(m, "_github", lambda: None)
    m._check()
    assert m.local(name).read_bytes() == b"abcdefghijk"


def test_app_mirror_rejects_broken_copy(tmp_path, monkeypatch):
    from cadv.server.appdist import AppMirror
    name, out = _app_copy(tmp_path, monkeypatch, b"0123456789")
    m = AppMirror(tmp_path / "cache")
    m.checked = time.time()
    monkeypatch.setattr(m, "_github", lambda: None)
    m._check()

    _app_copy(tmp_path, monkeypatch, b"abcdefghij", "2026-01-03T00:00:00Z")
    (out / "parts" / f"{name}.01").write_bytes(b"XXXX")
    m._check()
    assert m.local(name).read_bytes() == b"0123456789"  # испорченное не берём, раздаём прежнее

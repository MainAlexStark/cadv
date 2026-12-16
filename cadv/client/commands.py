"""Команды cadv для работы в команде: программа, вход, скачать, сохранить, ветки, сервер."""

from __future__ import annotations

import getpass
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from ..vcs import Conflict, Repo, VcsError
from .config import Config, ServerError, call, export_dir, normalize_server, project_id, slug_from_remote


def _repo(root: str) -> Repo:
    cfg = Config()
    path = Path(root).resolve()
    for d in [path, *path.parents]:
        if (d / ".git").exists():
            return Repo(d, auth=cfg.auth_header())
    raise SystemExit(f"cadv: {path} — не проект (нет истории версий). Скачайте: cadv clone <проект>")


def _when(ts: int) -> str:
    import time
    return time.strftime("%d.%m %H:%M", time.localtime(ts))


# ------------------------------------------------------------ программа ----
def cmd_ui(a, _p):
    from .local import serve
    serve(a.port, open_browser=not a.no_browser)


def cmd_server(a, _p):
    from ..server.app import serve
    serve(a.data, a.host, a.port, a.url)


def cmd_server_import(a, _p):
    from ..server.app import Server
    srv = Server(Path(a.data))
    admin = srv.db.one("SELECT * FROM users WHERE role='admin' ORDER BY id LIMIT 1")
    p = srv.import_repo(admin, a.source, a.slug, a.name)
    print(f"Проект {p['slug']} перенесён со всей историей")


def cmd_server_admin(a, _p):
    """Добавить администратора или сменить пароль из консоли сервера (если забыли пароль)."""
    import time

    from ..server import auth
    from ..server.app import Server
    srv = Server(Path(a.data))
    pw = a.password or getpass.getpass("Новый пароль: ")
    auth.validate_password(pw)
    u = srv.db.one("SELECT * FROM users WHERE login=?", a.login)
    if u:
        srv.db.run("UPDATE users SET pw=?, role='admin', disabled=0 WHERE id=?", auth.hash_pw(pw), u["id"])
        print(f"{a.login}: пароль обновлён, права администратора")
    else:
        srv.db.run("INSERT INTO users(login, name, pw, role, created) VALUES(?,?,?,?,?)", a.login, a.login,
                   auth.hash_pw(pw), "admin", int(time.time()))
        print(f"{a.login}: администратор создан")


# --------------------------------------------------------------- вход ----
def cmd_login(a, _p):
    cfg = Config()
    server = normalize_server(a.server or cfg.server or input("Сайт компании (cad.company.ru): "))
    login = a.user or input("Логин: ")
    pw = getpass.getpass("Пароль: ")
    try:
        res = call(server, "/api/token", "POST", {"login": login, "password": pw,
                                                  "device": f"{platform.node()} ({platform.system()})"})
    except ServerError as e:
        raise SystemExit(f"cadv: {e}")
    cfg.data.update({"server": server, "token": res["token"], "user": res["user"], "company": res["company"]})
    cfg.save()
    print(f"Вы вошли как {res['user']['name']} на {server}")


def cmd_setup(a, _p):
    """После установки: запомнить сервер, ярлык программы и ссылки cadv://, открыть программу."""
    cfg = Config()
    if a.server:
        cfg.data["server"] = normalize_server(a.server)
        cfg.save()
    try:
        made = install_launcher(app=a.app)
        if made:
            print(f"Ярлык программы: {made}")
    except Exception as e:  # noqa: BLE001 — ярлык не главное
        print(f"(ярлык не создан: {e})")
    if not a.no_open:
        print("Открываю cadv в браузере. Окно терминала можно закрыть только после работы — или запускайте ярлыком.")
        from .local import serve
        serve(open_browser=True)


def install_launcher(app: str | None = None) -> str | None:
    """Ярлык «cadv» (запуск программы) и обработчик ссылок cadv:// для кнопки «Открыть в CAD» на сайте.

    app — путь к программе cadv (установщик с сайта): ярлык у неё свой, здесь только ссылки cadv://.
    """
    exe = shutil.which("cadv") or str(Path.home() / ".local" / "bin" / "cadv")
    system = platform.system()
    if system == "Darwin":
        if app:  # служебный обработчик ссылок; сама программа уже лежит в «Программах»
            bundle = Path.home() / "Library" / "Application Support" / "cadv-app" / "cadv-links.app"
        else:
            bundle = Path.home() / "Applications" / "cadv.app"
        script = f'''on run
  do shell script "nohup '{exe}' ui > /dev/null 2>&1 &"
end run
on open location theURL
  do shell script "nohup '{exe}' open-url " & quoted form of theURL & " > /dev/null 2>&1 &"
end open location
'''
        bundle.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path.home() / ".config" / "cadv" / "launcher.applescript"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(script)
        if bundle.exists():
            shutil.rmtree(bundle)
        subprocess.run(["osacompile", "-o", str(bundle), str(tmp)], check=True, capture_output=True)
        plist = bundle / "Contents" / "Info.plist"
        pb = "/usr/libexec/PlistBuddy"
        for cmd in ("Add :CFBundleIdentifier string su.cadv.launcher",
                    "Add :CFBundleURLTypes array", "Add :CFBundleURLTypes:0 dict",
                    "Add :CFBundleURLTypes:0:CFBundleURLName string cadv",
                    "Add :CFBundleURLTypes:0:CFBundleURLSchemes array",
                    "Add :CFBundleURLTypes:0:CFBundleURLSchemes:0 string cadv"):
            subprocess.run([pb, "-c", cmd, str(plist)], capture_output=True)
        subprocess.run(["/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/"
                        "Support/lsregister", "-f", str(bundle)], capture_output=True)
        return None if app else str(bundle)
    if system == "Windows":
        import winreg  # type: ignore[import-not-found]
        # программа с сайта сама передаёт ссылку cadv без окна консоли
        cmd = f'"{app}" open-url "%1"' if app else f'"{exe}" open-url "%1"'
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\cadv") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "URL:cadv")
            winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\cadv\shell\open\command") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, cmd)
        if app:  # ярлыки делает установщик программы
            return None
        desktop = Path(os.environ.get("USERPROFILE", Path.home())) / "Desktop"
        bat = desktop / "cadv.bat"
        bat.write_text(f'@echo off\r\nstart "" /min "{exe}" ui\r\n', encoding="utf-8")
        return str(bat)
    apps = Path.home() / ".local" / "share" / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    (apps / "cadv.desktop").write_text(
        f"[Desktop Entry]\nName=cadv\nComment=Версии CAD-проектов\nExec={exe} ui\nTerminal=false\nType=Application\n"
        f"Categories=Graphics;Engineering;\n")
    (apps / "cadv-url.desktop").write_text(
        f"[Desktop Entry]\nName=cadv (ссылки)\nExec={exe} open-url %u\nTerminal=false\nType=Application\n"
        "NoDisplay=true\nMimeType=x-scheme-handler/cadv;\n")
    subprocess.run(["xdg-mime", "default", "cadv-url.desktop", "x-scheme-handler/cadv"], capture_output=True)
    return str(apps / "cadv.desktop")


def cmd_open_url(a, _p):
    """cadv://open?server=…&project=…&sha=…&model=… — кнопка «Открыть в программе» на сайте."""
    from .. import cadapps
    u = urlparse(a.url)
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    cfg = Config()
    server = normalize_server(q.get("server") or cfg.server or "")
    if not cfg.token or normalize_server(cfg.server or "") != server:
        _notify(f"cadv: войдите на {server} в программе cadv")
        return 1
    slug, sha, model = q.get("project", ""), q.get("sha", ""), q.get("model", "")
    app = cfg.data.get("default_app")
    fmt = "step"
    if app:
        hit = next((x for x in cadapps.detect() if x["id"] == app), None)
        fmt = hit["formats"][0] if hit else "step"
    try:
        idx = call(server, f"/api/projects/{slug}/models?ref={sha}", token=cfg.token)
        m = next((x for x in idx.get("models") or [] if x["id"] == model), {"name": model, "id": model})
        if m.get("native"):
            fmt = "original"
        data = call(server, f"/api/projects/{slug}/models/{sha}/file?model={quote(model)}&fmt={fmt}", token=cfg.token,
                    raw=True, timeout=600)
    except ServerError as e:
        _notify(f"cadv: {e}")
        return 1
    ext = "." + (m.get("ext") if fmt == "original" else fmt)
    out = export_dir() / slug
    out.mkdir(parents=True, exist_ok=True)
    name = f"{(m.get('number') or '')} {m['name']} ({sha[:7]})".strip()
    path = out / (name.replace("/", "_") + ext)
    path.write_bytes(data)
    cadapps.open_with(path, app)
    return 0


def _notify(msg: str) -> None:
    print(msg, file=sys.stderr)
    if platform.system() == "Darwin":
        subprocess.run(["osascript", "-e", f'display notification "{msg}" with title "cadv"'], capture_output=True)


def cmd_credential(a, _p):
    """git credential helper: git на этом компьютере ходит на сервер компании с токеном cadv."""
    if a.action != "get":
        return 0
    req = dict(line.split("=", 1) for line in sys.stdin.read().splitlines() if "=" in line)
    cfg = Config()
    if not cfg.token or not cfg.server:
        return 0
    s = urlparse(cfg.server)
    if req.get("host") == s.netloc:
        print(f"username={cfg.user['login']}\npassword={cfg.token}\n")
    return 0


# --------------------------------------------------------- проекты ----
def cmd_clone(a, _p):
    cfg = Config()
    if not cfg.token:
        raise SystemExit("cadv: сначала войдите: cadv login")
    dest = Path(a.dir) if a.dir else cfg.workspace / a.slug
    try:
        repo = Repo.clone(f"{cfg.server}/git/{a.slug}.git", dest, auth=cfg.auth_header())
    except VcsError as e:
        raise SystemExit(f"cadv: {e}")
    u = cfg.user
    repo.git("config", "user.name", u["name"])
    repo.git("config", "user.email", u.get("email") or f"{u['login']}@cadv")
    from .local import _set_credential_helper
    _set_credential_helper(repo)
    cfg.add_project(dest)
    print(f"Скачано в {dest}")


def cmd_projects(a, _p):
    cfg = Config()
    for p in cfg.projects():
        r = Repo(p)
        st = r.status()
        print(f"{p.name:24} {st['branch'] or '-':20} {'изменено ' + str(len(st['files'])) if st['files'] else 'сохранено':14} {p}")
    if cfg.token:
        try:
            data = call(cfg.server, "/api/projects", token=cfg.token)
            local = {slug_from_remote(Repo(p).remote_url(), cfg.server) for p in cfg.projects()}
            rest = [x for x in data["projects"] if x["slug"] not in local]
            if rest:
                print("\nНа сервере (cadv clone <адрес>):")
                for x in rest:
                    print(f"  {x['slug']:24} {x['name']}")
        except ServerError as e:
            print(f"(сервер: {e})")


def cmd_save(a, _p):
    r = _repo(a.root)
    cfg = Config()
    author = None
    if cfg.user:
        author = (cfg.user["name"], cfg.user.get("email") or f"{cfg.user['login']}@cadv")
    try:
        sha = r.save(a.message, a.paths or None, author)
        print(f"Версия {sha[:7]} сохранена в «{r.head_branch()}»")
        if not a.local and r.remote_url():
            r.sync()
            print("Отправлено на сервер")
    except Conflict as e:
        raise SystemExit(f"cadv: {e}: {', '.join(e.files)}. Откройте проект в программе cadv, чтобы выбрать версии файлов")
    except VcsError as e:
        raise SystemExit(f"cadv: {e}")


def cmd_sync(a, _p):
    r = _repo(a.root)
    try:
        res = r.sync()
    except Conflict as e:
        raise SystemExit(f"cadv: {e}: {', '.join(e.files)}. Откройте проект в программе cadv, чтобы выбрать версии файлов")
    except VcsError as e:
        raise SystemExit(f"cadv: {e}")
    print(f"Получено версий: {res.get('merged', 0)}; ветка «{res.get('pushed')}» отправлена")


def cmd_switch(a, _p):
    r = _repo(a.root)
    try:
        res = r.create_branch(a.branch) if a.create else r.switch(a.branch)
    except VcsError as e:
        raise SystemExit(f"cadv: {e}")
    msg = f"Вы в ветке «{res['branch']}»"
    if res.get("saved"):
        msg += "; несохранённые правки отложены в прежней ветке"
    if res.get("restored"):
        msg += "; отложенные правки этой ветки возвращены"
    print(msg)


def cmd_branches(a, _p):
    r = _repo(a.root)
    for b in r.branches():
        mark = "*" if b.get("current") else " "
        vs = b.get("vs_base") or {}
        extra = "основная" if b["default"] else f"+{vs.get('ahead', 0)} −{vs.get('behind', 0)} к основной"
        where = "на сервере" if b.get("remote_only") else ("не отправлена" if not b.get("published") else "")
        print(f"{mark} {b['name']:28} {extra:22} {b['author']:18} {_when(b['ts'])}  {where}")


def cmd_history(a, _p):
    r = _repo(a.root)
    args = ["log", "--graph", "--all", f"--max-count={a.limit}", "--format=%h %C(auto)%d%Creset %s — %an, %ar"]
    print(r.git(*args, "--color=always" if sys.stdout.isatty() else "--color=never"))


def cmd_rollback(a, _p):
    r = _repo(a.root)
    try:
        sha = r.restore_version(a.sha)
    except VcsError as e:
        raise SystemExit(f"cadv: {e}")
    print(f"Откат готов: новая версия {sha[:7]} с содержимым {a.sha}")


def cmd_models(a, _p):
    from ..models import discover
    r = _repo(a.root)
    for m in discover(r.path):
        print(f"{m['id']:36} {m['kind']:9} {m['name']}")


def cmd_open(a, _p):
    """Открыть модель (любой версии) в CAD: cadv open FRZ-Z-01 --ref main --app fusion."""
    from .local import Local, _safe_name
    from .. import cadapps
    r = _repo(a.root)
    cfg = Config()
    pid = cfg.add_project(r.path)
    L = Local(cfg)
    ref = "WORK" if a.ref in (None, "work", "WORK") else (r.resolve(a.ref) or a.ref)
    app = a.app or cfg.data.get("default_app")
    fmt = a.format or "step"
    try:
        path, m = L.model_file(pid, ref, a.model, fmt)
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"cadv: {e}")
    if ref != "WORK" or r.path not in path.parents:
        out = export_dir() / _safe_name(r.path.name)
        out.mkdir(parents=True, exist_ok=True)
        target = out / f"{_safe_name(m.get('name') or a.model)} ({'рабочая' if ref == 'WORK' else ref[:7]}){path.suffix}"
        shutil.copy2(path, target)
        path = target
    if a.no_open:
        print(path)
        return
    used = cadapps.open_with(path, app)
    print(f"{path} → {used}")


def register(sub) -> None:
    s = sub.add_parser("ui", help="программа cadv на компьютере (откроется в браузере)")
    s.add_argument("--port", type=int, default=7357)
    s.add_argument("--no-browser", action="store_true")
    s.set_defaults(fn=cmd_ui, needs_project=False)

    s = sub.add_parser("setup", help="после установки: сервер компании, ярлык, запуск программы")
    s.add_argument("--server")
    s.add_argument("--no-open", action="store_true")
    s.add_argument("--app", help="служебный: путь к программе cadv (установщик с сайта) — ссылки cadv:// через неё")
    s.set_defaults(fn=cmd_setup, needs_project=False)

    s = sub.add_parser("login", help="войти на сервер компании")
    s.add_argument("server", nargs="?")
    s.add_argument("--user")
    s.set_defaults(fn=cmd_login, needs_project=False)

    s = sub.add_parser("projects", help="проекты на этом компьютере и на сервере")
    s.set_defaults(fn=cmd_projects, needs_project=False)

    s = sub.add_parser("clone", help="скачать проект с сервера компании: cadv clone frezer")
    s.add_argument("slug")
    s.add_argument("dir", nargs="?")
    s.set_defaults(fn=cmd_clone, needs_project=False)

    s = sub.add_parser("save", help='сохранить версию и отправить: cadv save "Плита толще"')
    s.add_argument("message")
    s.add_argument("paths", nargs="*", help="только эти файлы")
    s.add_argument("--local", action="store_true", help="не отправлять на сервер")
    s.set_defaults(fn=cmd_save, needs_project=False)

    s = sub.add_parser("sync", help="получить изменения коллег и отправить свои")
    s.set_defaults(fn=cmd_sync, needs_project=False)

    s = sub.add_parser("push", help="то же, что sync")
    s.set_defaults(fn=cmd_sync, needs_project=False)

    s = sub.add_parser("switch", help="перейти в ветку (-c — создать); правки остаются в своей ветке")
    s.add_argument("branch")
    s.add_argument("-c", "--create", action="store_true")
    s.set_defaults(fn=cmd_switch, needs_project=False)

    s = sub.add_parser("branches", help="ветки: впереди/позади основной, автор, отправлена ли")
    s.set_defaults(fn=cmd_branches, needs_project=False)

    s = sub.add_parser("history", help="дерево истории всех веток")
    s.add_argument("-n", "--limit", type=int, default=40)
    s.set_defaults(fn=cmd_history, needs_project=False)

    s = sub.add_parser("rollback", help="откатить проект к версии (новой версией)")
    s.add_argument("sha")
    s.set_defaults(fn=cmd_rollback, needs_project=False)

    s = sub.add_parser("models", help="модели проекта: детали, сборки, скрипты, файлы CAD")
    s.set_defaults(fn=cmd_models, needs_project=False)

    s = sub.add_parser("open", help="открыть модель любой версии в CAD: cadv open FRZ-Z-01 --ref main --app fusion")
    s.add_argument("model")
    s.add_argument("--ref", help="ветка или версия (по умолчанию — рабочая папка)")
    s.add_argument("--app", help="fusion, solidworks, kompas, freecad… (по умолчанию — из настроек)")
    s.add_argument("--format", help="step (по умолчанию), stl, iges, brep")
    s.add_argument("--no-open", action="store_true", help="только выгрузить и напечатать путь")
    s.set_defaults(fn=cmd_open, needs_project=False)

    s = sub.add_parser("open-url", help="служебная: ссылки cadv:// с сайта компании")
    s.add_argument("url")
    s.set_defaults(fn=cmd_open_url, needs_project=False)

    s = sub.add_parser("credential", help="служебная: вход git на сервер компании токеном cadv")
    s.add_argument("action")
    s.set_defaults(fn=cmd_credential, needs_project=False)

    s = sub.add_parser("server", help="сервер компании (обычно в Docker: docker compose up -d)")
    s.add_argument("--data", default=os.environ.get("CADV_DATA", "/var/lib/cadv"))
    s.add_argument("--host", default="0.0.0.0")
    s.add_argument("--port", type=int, default=int(os.environ.get("CADV_PORT", "8000")))
    s.add_argument("--url", default=os.environ.get("CADV_URL"), help="внешний адрес сайта, если за прокси")
    s.set_defaults(fn=cmd_server, needs_project=False)

    s = sub.add_parser("server-import", help="перенести готовый git-репозиторий на сервер со всей историей")
    s.add_argument("source", help="папка или адрес репозитория")
    s.add_argument("slug", help="адрес проекта на сайте")
    s.add_argument("--name")
    s.add_argument("--data", default=os.environ.get("CADV_DATA", "/var/lib/cadv"))
    s.set_defaults(fn=cmd_server_import, needs_project=False)

    s = sub.add_parser("server-admin", help="создать администратора или сменить его пароль (на сервере)")
    s.add_argument("login")
    s.add_argument("--password")
    s.add_argument("--data", default=os.environ.get("CADV_DATA", "/var/lib/cadv"))
    s.set_defaults(fn=cmd_server_admin, needs_project=False)


__all__ = ["register", "project_id"]

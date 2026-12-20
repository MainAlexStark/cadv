"""Программа cadv для двойного щелчка: без консоли, сама ставит и обновляет cadv.

Собирается PyInstaller в cadv.exe (Windows) и cadv.app (macOS). Только стандартная библиотека и tkinter.

Что делает при запуске:
1. Спрашивает адрес сервера компании (один раз; подставляет адрес из буфера обмена — кнопка
   «Скачать» на сайте кладёт его туда).
2. Берёт с сервера /api/client, какой пакет cadv ставить, и если он новее установленного —
   ставит его встроенным uv в свою папку (Python 3.12, build123d и OCP скачиваются один раз).
3. Запускает `cadv ui` без окна консоли и открывает программу в браузере.
Окно лаунчера показывает состояние; закрыли окно — cadv выключился.

`cadv open-url cadv://…` (ссылки «Открыть в CAD» с сайта) на Windows идут через этот же файл,
чтобы не мигало окно консоли.
"""

from __future__ import annotations

import json
import os
import platform
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

APP_VERSION = "0.6.0"
PORT = 7357
WIN = platform.system() == "Windows"
MAC = platform.system() == "Darwin"
NO_WINDOW = 0x08000000 if WIN else 0  # CREATE_NO_WINDOW: дочерние git и python тоже без окон


# ------------------------------------------------------------- пути ----
def data_dir() -> Path:
    if WIN:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif MAC:
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    d = base / "cadv-app"
    d.mkdir(parents=True, exist_ok=True)
    return d


def bundle_dir() -> Path:
    """Папка с файлами, положенными рядом при сборке (uv, MinGit)."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent


def self_exe() -> str:
    return sys.executable if getattr(sys, "frozen", False) else f"{sys.executable} {Path(__file__).resolve()}"


DATA = data_dir()
STATE = DATA / "state.json"
LOG = DATA / "cadv.log"
BIN = DATA / "bin"


def cadv_exe() -> Path:
    return BIN / ("cadv.exe" if WIN else "cadv")


def tool_python() -> Path:
    """Python окружения cadv: запускаем через него, чтобы «Закрыть» точно гасило процесс."""
    env = DATA / "tools" / "cadv"
    return env / "Scripts" / "python.exe" if WIN else env / "bin" / "python"


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(st: dict) -> None:
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def find_uv() -> str | None:
    name = "uv.exe" if WIN else "uv"
    for p in (bundle_dir() / name, bundle_dir() / "uv" / name, Path(sys.executable).parent / name):
        if p.exists():
            return str(p)
    return shutil.which("uv")


def env_home() -> Path | None:
    """Папка базового Python, на котором построено окружение cadv (строка home в pyvenv.cfg)."""
    try:
        for line in (DATA / "tools" / "cadv" / "pyvenv.cfg").read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            if k.strip() == "home":
                return Path(v.strip())
    except OSError:
        pass
    return None


def env_ok() -> bool:
    """Окружение cadv живое: его Python на месте, и это Python программы, если он в ней есть.

    Иначе («No Python at …» после переустановки или удалённой папки) окружение надо пересоздать.
    """
    home = env_home()
    if not cadv_exe().exists() or not home:
        return False
    base = home / ("python.exe" if WIN else "python3")
    if not base.exists():
        return False
    py = bundled_python()
    if py:
        try:
            return os.path.samefile(home, py.parent)
        except OSError:
            return False
    return True


def bundled_python() -> Path | None:
    """Python 3.12, положенный в программу при сборке (Windows).

    Свой Python uv на Windows ставит со связью-junction «cpython-3.12-…» → «cpython-3.12.N-…»; на части
    компьютеров её нельзя ни создать, ни пройти («недоверенная точка подключения», os error 448).
    Готовый python.exe из программы обходится без ссылок и без скачивания.
    """
    exe = bundle_dir() / "python" / ("python.exe" if WIN else "bin/python3")
    return exe if exe.exists() else None


def child_env() -> dict:
    """Окружение для uv и cadv: своя папка инструментов, наш bin и git впереди в PATH."""
    env = dict(os.environ)
    env.update({
        "UV_TOOL_DIR": str(DATA / "tools"),
        "UV_TOOL_BIN_DIR": str(BIN),
        "UV_PYTHON_INSTALL_DIR": str(DATA / "python"),
        "UV_NO_MODIFY_PATH": "1",
        "PYTHONUTF8": "1",
        "CADV_APP": self_exe(),
    })
    extra = [str(BIN)]
    git = bundle_dir() / "git" / "cmd"
    if WIN and git.exists() and not shutil.which("git"):
        extra.append(str(git))
    if MAC:  # Finder запускает программы с урезанным PATH
        extra += ["/opt/homebrew/bin", "/usr/local/bin"]
    env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
    if bundled_python():
        env["UV_PYTHON_DOWNLOADS"] = "never"
        env.pop("UV_PYTHON_PREFERENCE", None)
    else:
        env["UV_PYTHON_PREFERENCE"] = "only-managed"
    return env


def run_hidden(cmd: list[str], **kw) -> subprocess.Popen:
    return subprocess.Popen(cmd, env=child_env(), creationflags=NO_WINDOW, stdin=subprocess.DEVNULL, **kw)


# ------------------------------------------------------------ сервер ----
def normalize(url: str) -> str:
    url = url.strip().rstrip("/")
    if url and "://" not in url:
        url = "https://" + url
    for tail in ("/install.sh", "/install.ps1", "/login"):
        if url.endswith(tail):
            url = url[: -len(tail)]
    return url


def client_info(server: str) -> dict:
    """Что ставить: {"version", "source", "key"} — с сервера компании."""
    req = urllib.request.Request(server + "/api/client", headers={"User-Agent": f"cadv-app/{APP_VERSION}"})
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.loads(r.read().decode("utf-8"))
    if not data.get("source"):
        raise ValueError("сервер не сообщил, откуда ставить cadv")
    return data


def ui_running() -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def git_ok() -> bool:
    try:
        r = subprocess.run(["git", "--version"], env=child_env(), capture_output=True, timeout=20,
                           creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _remove_tree(path: Path) -> None:
    """Удалить папку, не заходя в ссылки и junction (их удаляем как ссылку). Ошибки — в журнал."""
    def rm(p: str) -> None:
        try:
            st = os.lstat(p)
        except OSError:
            return
        link = os.path.islink(p) or (WIN and os.path.isjunction(p))
        is_dir = os.path.isdir(p) if not link else False
        if link:
            try:
                os.rmdir(p)  # junction и ссылка на папку
            except OSError:
                os.unlink(p)
        elif is_dir:
            with os.scandir(p) as it:
                for e in list(it):
                    rm(e.path)
            os.rmdir(p)
        else:
            if WIN and st.st_file_attributes & 1:  # только чтение
                os.chmod(p, 0o666)
            os.unlink(p)
    try:
        rm(str(path))
    except OSError as e:
        with open(LOG, "a", encoding="utf-8") as log:
            log.write(f"не удалось убрать {path}: {e}\n")


def install_cadv(source: str, on_line=lambda _l: None) -> int:
    """uv tool install cadv (с build123d) в свою папку программы. Возвращает код uv."""
    uv = find_uv()
    if not uv:
        with open(LOG, "a", encoding="utf-8") as log:
            log.write("uv не найден внутри программы\n")
        return 127
    py = bundled_python()
    if py:
        # прежняя попытка могла оставить в cadv-app\python битую ссылку — она больше не нужна
        managed = DATA / "python"
        if managed.exists() or managed.is_symlink():
            _remove_tree(managed)
    if not env_ok():  # окружение на чужом или удалённом Python: uv --force его не пересоздаёт
        for p in (DATA / "tools" / "cadv", cadv_exe()):
            if p.exists() or p.is_symlink():
                _remove_tree(p)
    cmd = [uv, "tool", "install", "--force", "--python", str(py) if py else "3.12", source]
    with open(LOG, "a", encoding="utf-8") as log:
        log.write(f"\n== {time.ctime()} программа cadv {APP_VERSION}\n{' '.join(cmd)}\n")
        log.flush()
        p = run_hidden(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                       errors="replace")
        assert p.stdout
        for line in p.stdout:
            log.write(line)
            if line.strip():
                on_line(line.strip())
        return p.wait()


def setup_cadv(server: str) -> int:
    """Сервер компании и ссылки cadv:// (через эту программу); ярлыки — у самой программы."""
    r = subprocess.run([str(cadv_exe()), "setup", "--server", server, "--no-open", "--app", self_exe()],
                       env=child_env(), creationflags=NO_WINDOW, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL)
    with open(LOG, "a", encoding="utf-8") as log:
        log.write(f"cadv setup: {r.returncode} {r.stdout}{r.stderr}\n")
    return r.returncode


def ui_command() -> list[str]:
    py = tool_python()
    cmd = [str(py), "-m", "cadv.cli"] if py.exists() else [str(cadv_exe())]
    return [*cmd, "ui", "--no-browser", "--port", str(PORT)]


def selftest(source: str) -> int:
    """Проверка в CI без окон: поставить cadv из source, запустить cadv ui, дождаться ответа, выключить."""
    def say(msg):
        with open(LOG, "a", encoding="utf-8") as log:
            log.write(f"[selftest] {msg}\n")
    code = install_cadv(source)
    if code != 0 or not env_ok():
        say(f"установка не удалась: {code}")
        return 1
    if setup_cadv("https://cad.example.ru") != 0:
        say("cadv setup не удался")
        return 1
    # HTTPS: и сама программа, и cadv в своём окружении проверяют сертификаты по системе
    try:
        with urllib.request.urlopen("https://github.com", timeout=20) as r:
            say(f"HTTPS из программы: {r.status}")
    except urllib.error.HTTPError as e:  # сертификат проверен, сайт просто ответил ошибкой
        say(f"HTTPS из программы: {e.code}")
    except Exception as e:  # noqa: BLE001
        say(f"HTTPS из программы не работает: {e}")
        return 1
    r = subprocess.run([str(tool_python()), "-c", "import urllib.request, cadv.cli as c; c.use_system_certificates(); "
                        "import urllib.error\ntry: print(urllib.request.urlopen('https://github.com', timeout=20).status)\n"
                        "except urllib.error.HTTPError as e: print(e.code)"],
                       env=child_env(), capture_output=True, text=True, creationflags=NO_WINDOW,
                       stdin=subprocess.DEVNULL)
    say(f"HTTPS из cadv: {r.returncode} {r.stdout.strip()} {r.stderr.strip()[-300:]}")
    if r.returncode != 0:
        return 1
    with open(LOG, "a", encoding="utf-8") as log:
        p = run_hidden(ui_command(), stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(240):
                if ui_running():
                    with urllib.request.urlopen(urllib.request.Request(
                            f"http://127.0.0.1:{PORT}/api/meta", headers={"X-Cadv": "1"}), timeout=10) as r:
                        say("cadv ui отвечает: " + r.read().decode("utf-8")[:200])
                    return 0
                if p.poll() is not None:
                    say(f"cadv ui закрылся: {p.returncode}")
                    return 1
                time.sleep(0.5)
            say("cadv ui не ответил за 2 минуты")
            return 1
        finally:
            p.terminate()
            p.wait(10)


# ------------------------------------------------------------- окно ----
class App:
    PAPER, INK, MUTED, ACCENT = "#f4efe3", "#1d1b17", "#6b655a", "#9b2c1f"

    def __init__(self) -> None:
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk = tk, ttk
        self.st = load_state()
        self.proc: subprocess.Popen | None = None
        self.events: queue.Queue = queue.Queue()
        self.root = tk.Tk()
        self.root.title("cadv")
        self.root.configure(bg=self.PAPER)
        self.root.geometry("460x250")
        self.root.minsize(420, 230)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        try:
            icon = bundle_dir() / "icon-256.png"
            if icon.exists():
                self.root.iconphoto(True, tk.PhotoImage(file=str(icon)))
        except tk.TclError:
            pass
        if MAC:
            self.root.createcommand("::tk::mac::ReopenApplication", self.reopen)
            self.root.createcommand("::tk::mac::Quit", self.quit)
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TProgressbar", troughcolor="#e6dfcc", background=self.INK, bordercolor=self.MUTED)
        self.font = ("Georgia", 13 if MAC else 10)  # есть и на Windows, и на macOS
        self.body = tk.Frame(self.root, bg=self.PAPER, padx=22, pady=18)
        self.body.pack(fill="both", expand=True)
        self.root.after(100, self.pump)

    # --- простые кирпичики
    def clear(self):
        for w in self.body.winfo_children():
            w.destroy()

    def label(self, text, size=0, color=None, bold=False, wrap=410):
        f = (self.font[0], self.font[1] + size, "bold" if bold else "normal")
        w = self.tk.Label(self.body, text=text, bg=self.PAPER, fg=color or self.INK, font=f, justify="left",
                          wraplength=wrap, anchor="w")
        w.pack(fill="x", anchor="w")
        return w

    def button(self, parent, text, cmd, primary=False):
        dark = primary and not MAC  # кнопки macOS не красятся фоном — светлый текст на них не виден
        b = self.tk.Button(parent, text=text, command=cmd, relief="solid", bd=1, padx=12, pady=4,
                           bg=self.INK if dark else self.PAPER, fg=self.PAPER if dark else self.INK,
                           activebackground=self.MUTED if dark else self.PAPER,
                           activeforeground=self.PAPER if dark else self.INK, font=self.font,
                           highlightbackground=self.PAPER, cursor="hand2")
        return b

    def row(self):
        f = self.tk.Frame(self.body, bg=self.PAPER)
        f.pack(fill="x", anchor="w", pady=(14, 0))
        return f

    def post(self, kind, *args):  # из фоновых потоков — только через очередь
        self.events.put((kind, args))

    def pump(self):
        try:
            while True:
                kind, args = self.events.get_nowait()
                getattr(self, "on_" + kind)(*args)
        except queue.Empty:
            pass
        self.root.after(120, self.pump)

    # --- шаг 1: адрес сервера
    def ask_server(self, error: str | None = None):
        self.clear()
        self.label("cadv", 8, bold=True)
        self.label("Версии CAD-проектов компании", 0, self.MUTED)
        self.tk.Frame(self.body, height=12, bg=self.PAPER).pack()
        self.label("Адрес сервера компании — тот, что открываете в браузере:")
        var = self.tk.StringVar(value=self.st.get("server") or self.clipboard_server() or "")
        e = self.tk.Entry(self.body, textvariable=var, font=self.font, relief="solid", bd=1, bg="#fffdf7")
        e.pack(fill="x", pady=(6, 0), ipady=3)
        e.focus_set()
        e.icursor("end")
        if error:
            self.label(error, -1, self.ACCENT)
        r = self.row()
        go = self.button(r, "Подключить", lambda: self.check_server(var.get()), primary=True)
        go.pack(side="left")
        e.bind("<Return>", lambda _e: self.check_server(var.get()))

    def clipboard_server(self) -> str | None:
        try:
            t = self.root.clipboard_get().strip()
        except self.tk.TclError:
            return None
        if t.startswith(("http://", "https://")) and " " not in t and len(t) < 200:
            return normalize(t)
        return None

    def check_server(self, raw: str):
        server = normalize(raw)
        if not server:
            return
        self.busy("Проверяю сервер…", server)

        def work():
            try:
                info = client_info(server)
            except (urllib.error.URLError, OSError, ValueError) as e:
                self.post("server_bad", f"Не получилось связаться с {server}: {getattr(e, 'reason', e)}")
                return
            self.post("server_ok", server, info)
        threading.Thread(target=work, daemon=True).start()

    def on_server_bad(self, msg):
        self.ask_server(msg)

    def on_server_ok(self, server, info):
        self.st["server"] = server
        save_state(self.st)
        self.ensure(info)

    # --- шаг 2: установка или обновление
    def busy(self, title, detail=""):
        self.clear()
        self.label(title, 3, bold=True)
        self.detail = self.label(detail, -1, self.MUTED)
        bar = self.ttk.Progressbar(self.body, mode="indeterminate")
        bar.pack(fill="x", pady=(14, 0))
        bar.start(12)
        self.tail = self.label("", -2, self.MUTED)

    def start(self):
        """Обычный запуск: проверить обновление на сервере (если доступен), затем открыть."""
        if ui_running():
            self.on_running(already=True)
            return
        server = self.st.get("server")
        if not server:
            self.ask_server()
            return
        self.busy("Запускаю cadv…", server)

        def work():
            try:
                info = client_info(server)
            except (urllib.error.URLError, OSError, ValueError) as e:
                if env_ok():  # сервер недоступен — работаем на том, что стоит
                    self.post("launch")
                else:
                    self.post("server_bad", f"Сервер {server} недоступен: {getattr(e, 'reason', e)}")
                return
            self.post("ensure", info)
        threading.Thread(target=work, daemon=True).start()

    def on_ensure(self, info):
        self.ensure(info)

    def ensure(self, info: dict):
        if MAC and not git_ok():
            self.need_git()
            return
        key = info.get("key") or info.get("source")
        if env_ok() and self.st.get("installed") == key:
            self.on_launch()
            return
        first = not env_ok()
        self.busy("Устанавливаю cadv" if first else "Обновляю cadv до " + str(info.get("version", "")),
                  "Первый раз скачивается Python и build123d (~400 МБ), это займёт несколько минут."
                  if first else "Пара минут — дальше программа откроется сама.")
        threading.Thread(target=self.install, args=(info, key), daemon=True).start()

    def install(self, info: dict, key: str):
        code = install_cadv(info["source"], lambda line: self.post("progress", line[:90]))
        if code != 0 or not env_ok():
            self.post("failed", f"Установка не удалась (код {code}). Подробности: {LOG}")
            return
        self.post("installed", key)

    def on_progress(self, line):
        self.tail.configure(text=line)

    def on_installed(self, key):
        self.st["installed"] = key
        save_state(self.st)
        setup_cadv(self.st["server"])
        self.on_launch()

    def need_git(self):
        self.clear()
        self.label("Нужны инструменты разработчика Apple", 3, bold=True)
        self.label("cadv хранит версии в git, а он входит в бесплатные инструменты Apple. "
                   "Нажмите «Установить» в окне, которое откроется, дождитесь конца установки и нажмите «Готово» здесь.")
        subprocess.run(["xcode-select", "--install"], capture_output=True)
        r = self.row()
        self.button(r, "Готово", self.start, primary=True).pack(side="left")

    def on_failed(self, msg):
        self.clear()
        self.label("Не получилось", 3, color=self.ACCENT, bold=True)
        self.label(msg, -1)
        r = self.row()
        self.button(r, "Ещё раз", self.start, primary=True).pack(side="left")
        self.button(r, "Сменить сервер", self.ask_server).pack(side="left", padx=(8, 0))

    # --- шаг 3: работа
    def on_launch(self):
        if not ui_running():
            log = open(LOG, "a", encoding="utf-8")  # noqa: SIM115 — живёт вместе с процессом
            log.write(f"\n== {time.ctime()} cadv ui (программа cadv {APP_VERSION}, {tool_python()})\n")
            log.flush()
            self.proc = run_hidden(ui_command(),
                                   stdout=log, stderr=subprocess.STDOUT)
        self.busy("Запускаю cadv…", self.st.get("server", ""))

        def wait():
            for _ in range(240):
                if ui_running():
                    self.post("running")
                    return
                if self.proc and self.proc.poll() is not None:
                    self.post("failed", f"cadv закрылся при запуске. Подробности: {LOG}")
                    return
                time.sleep(0.5)
            self.post("failed", f"cadv не ответил за 2 минуты. Подробности: {LOG}")
        threading.Thread(target=wait, daemon=True).start()

    def on_running(self, already=False):
        self.clear()
        self.label("cadv работает", 4, bold=True)
        self.label(f"Программа открыта в браузере: http://127.0.0.1:{PORT}", -1, self.MUTED)
        self.label(f"Сервер компании: {self.st.get('server', '—')}", -1, self.MUTED)
        self.label(f"Версия программы: {APP_VERSION}", -2, self.MUTED)
        if self.proc:
            self.label("Пока это окно открыто, cadv работает. Закроете его — cadv выключится "
                       "(сохранённые версии останутся).", -1)
        r = self.row()
        self.button(r, "Открыть cadv", self.open_browser, primary=True).pack(side="left")
        self.button(r, "Сменить сервер", self.ask_server).pack(side="left", padx=(8, 0))
        self.open_browser()
        if already and not self.proc:  # работает другой экземпляр — этот не нужен
            self.root.after(1500, self.root.destroy)

    def open_browser(self):
        webbrowser.open(f"http://127.0.0.1:{PORT}/")

    def reopen(self):
        self.root.deiconify()
        if ui_running():
            self.open_browser()

    def quit(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.root.destroy()

    def run(self):
        self.root.after(50, self.start)
        self.root.mainloop()


def open_url(url: str) -> int:
    """cadv://… с сайта: передать установленному cadv без окна консоли."""
    if not cadv_exe().exists():
        return 1
    return run_hidden([str(cadv_exe()), "open-url", url]).wait()


def use_system_certificates() -> None:
    """Python внутри программы на macOS не видит корневые сертификаты системы
    (CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate). truststore берёт их из
    Связки ключей macOS и хранилища Windows, в том числе корпоративные; запасной вариант — certifi."""
    try:
        import truststore
        truststore.inject_into_ssl()
        return
    except Exception:  # noqa: BLE001
        pass
    try:
        import certifi
        os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    except Exception:  # noqa: BLE001
        pass


def main() -> int:
    use_system_certificates()
    args = [a for a in sys.argv[1:] if not a.startswith("-psn_")]  # macOS добавляет -psn_… при запуске из Finder
    if len(args) >= 2 and args[0] == "open-url":
        return open_url(args[1])
    if args and args[0].startswith("cadv://"):
        return open_url(args[0])
    if len(args) >= 2 and args[0] == "--selftest":
        return selftest(args[1])
    if args and args[0] == "--version":
        print(APP_VERSION)
        return 0
    if ui_running() and not os.environ.get("CADV_APP_FORCE_WINDOW"):
        webbrowser.open(f"http://127.0.0.1:{PORT}/")  # уже работает — просто показать
        return 0
    App().run()
    return 0


if __name__ == "__main__":
    sys.exit(main())

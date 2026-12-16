"""Шаблоны новых проектов и скрипты установки клиента."""

from __future__ import annotations

import re

GITIGNORE = """# cadv: выгрузки и временные файлы CAD-программ
build/
__pycache__/
.cadv/checked/
*.pyc
~$*
.~lock*
*.bak
*.tmp
*.f3d.lock
.DS_Store
Thumbs.db
"""

BRACKET = '''"""Пример модели build123d: кронштейн. Меняйте размеры — cadv покажет, что изменилось."""
from build123d import *

width, height, thickness = 60, 40, 5
hole = 6.5

with BuildPart() as bracket:
    with BuildSketch(Plane.XZ):
        with BuildLine():
            Polyline((0, 0), (width, 0), (width, thickness), (thickness, thickness),
                     (thickness, height), (0, height), close=True)
        make_face()
    extrude(amount=30)
    with Locations(Plane.XY.offset(thickness)):
        with GridLocations(width / 2, 15, 2, 1):
            Hole(hole / 2)
    fillet(bracket.edges().filter_by(Axis.Y).group_by(Axis.X)[-1], radius=1)

result = bracket.part
show(result)
'''


def seed_files(template: str, name: str, description: str, code: str) -> dict[str, str]:
    readme = f"# {name}\n\n{description or 'Проект в cadv.'}\n"
    files = {"README.md": readme, ".gitignore": GITIGNORE}
    if template == "build123d":
        files["model.py"] = BRACKET
        files["README.md"] += "\nМодель — `model.py` (build123d). Откройте проект в cadv и нажмите «Открыть в CAD».\n"
    elif template == "cadv":
        pcode = re.sub(r"[^A-Z]", "", code.upper())[:4] or "PRJ"
        if len(pcode) < 2:
            pcode = (pcode + "XX")[:3]
        files["project.yaml"] = (f"code: {pcode}\nname: {name}\nunits: mm\nmain_branch: main\n"
                                 "nodes:\n  A: Основной узел\nmaterials: {}\ninterfaces: {}\n")
        for d in ("parts", "vendor", "assemblies", "releases"):
            files[f"{d}/.gitkeep"] = ""
        files[".cadv/numbering.yaml"] = "{}\n"
        files["README.md"] += (f"\nПроект cadv с номерами деталей `{pcode}-A-01`, ревизиями и выпусками. "
                               "Детали создаёт Claude (MCP) или `cadv new A \"Название\" --tech laser`.\n")
    return files


INSTALL_SH = r"""#!/bin/sh
# Установка клиента cadv для сервера @SERVER@
#   curl -fsSL @SERVER@/install.sh | sh
set -e
SERVER="@SERVER@"
SOURCE="@SOURCE@"
say() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
say "cadv: установка клиента для $SERVER"
if ! command -v git >/dev/null 2>&1; then
  if [ "$(uname)" = "Darwin" ]; then
    say "Нужен git: сейчас откроется установка инструментов разработчика Apple. После неё запустите команду ещё раз."
    xcode-select --install || true
    exit 1
  elif command -v apt-get >/dev/null 2>&1; then
    sudo apt-get update -q && sudo apt-get install -yq git
  elif command -v dnf >/dev/null 2>&1; then
    sudo dnf install -yq git
  else
    echo "Установите git и запустите команду ещё раз"; exit 1
  fi
fi
if ! command -v uv >/dev/null 2>&1; then
  say "Ставлю uv (менеджер Python, ~20 МБ)"
  curl -LsSf https://astral.sh/uv/install.sh | sh >/dev/null
fi
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
say "Ставлю cadv и build123d (первый раз — пару минут)"
uv tool install --force --python 3.12 "$SOURCE"
say "Готово. Открываю cadv…"
"$HOME/.local/bin/cadv" setup --server "$SERVER"
"""

INSTALL_PS1 = r"""# Установка клиента cadv для сервера @SERVER@
#   powershell -c "[Net.ServicePointManager]::SecurityProtocol='Tls12'; irm @SERVER@/install.ps1 | iex"
$ErrorActionPreference = "Stop"
# Windows PowerShell 5.1 по умолчанию не включает TLS 1.2, а без него не скачать ни uv, ни колесо
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$server = "@SERVER@"
$source = "@SOURCE@"
Write-Host "==> cadv: установка клиента для $server" -ForegroundColor Cyan
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
  Write-Host "==> Ставлю git" -ForegroundColor Cyan
  winget install --id Git.Git -e --source winget --accept-package-agreements --accept-source-agreements
  $env:Path = "$env:ProgramFiles\Git\cmd;$env:Path"
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
  Write-Host "==> Ставлю uv (менеджер Python)" -ForegroundColor Cyan
  powershell -ExecutionPolicy ByPass -c "[Net.ServicePointManager]::SecurityProtocol='Tls12'; irm https://astral.sh/uv/install.ps1 | iex"
  $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}
Write-Host "==> Ставлю cadv и build123d (первый раз — пару минут)" -ForegroundColor Cyan
uv tool install --force --python 3.12 "$source"
$env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
cadv setup --server $server
"""

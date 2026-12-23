"""Копия установщиков программы для серверов без доступа к github.com (её публикует .github/workflows/app.yml).

    python app/mirror.py split ПАПКА_С_ФАЙЛАМИ assets.json КУДА   # куски по 20 МБ и заготовка app.json
    python app/mirror.py manifest КУДА/app.json БАЗОВЫЙ_АДРЕС     # вписать адреса кусков

Сервер (cadv/server/appdist.py) читает app.json, скачивает куски, склеивает их и сверяет sha256.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

PART = 20 * 1024 * 1024


def split(files: Path, assets: list[dict], out: Path, part: int = PART) -> dict:
    (out / "parts").mkdir(parents=True, exist_ok=True)
    manifest = {}
    for a in assets:
        f = files / a["name"]
        if not f.exists():
            continue
        data = f.read_bytes()
        if len(data) != a["size"]:
            raise SystemExit(f"{f.name}: {len(data)} байт, в выпуске {a['size']} — выпуск меняется, повторите")
        names = []
        for i in range(0, len(data), part):
            names.append(f"{f.name}.{i // part:02d}")
            (out / "parts" / names[-1]).write_bytes(data[i:i + part])
        manifest[f.name] = {"updated_at": a["updated_at"], "size": len(data),
                            "sha256": hashlib.sha256(data).hexdigest(), "parts": names}
    if not manifest:
        raise SystemExit("В выпуске нет установщиков")
    (out / "app.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return manifest


def set_base(path: Path, base: str) -> None:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    for info in manifest.values():
        info["parts"] = [f"{base.rstrip('/')}/{n}" for n in info["parts"]]
    path.write_text(json.dumps(manifest, indent=1), encoding="utf-8")


if __name__ == "__main__":
    if sys.argv[1] == "split":
        split(Path(sys.argv[2]), json.loads(Path(sys.argv[3]).read_text(encoding="utf-8")), Path(sys.argv[4]))
    else:
        set_base(Path(sys.argv[2]), sys.argv[3])

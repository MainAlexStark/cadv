"""deploy/install.sh при сбоях сети: docker, curl и id подменены, git настоящий."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux") or not shutil.which("timeout"),
                                reason="установщик сервера — только Linux")

DOCKER = r"""#!/bin/sh
echo "$*" >> "$T/docker.log"
case "$1 $2" in
  "pull -q")
    if [ -n "${HUB_FLAKY:-}" ] && [ ! -f "$T/flaky" ]; then touch "$T/flaky"; echo "TLS handshake timeout" >&2; exit 1; fi
    case " $PULL_OK " in *" $3 "*) exit 0 ;; esac
    echo "TLS handshake timeout" >&2; exit 1 ;;
  "image inspect") case " $LOCAL " in *" $3 "*) exit 0 ;; esac; exit 1 ;;
  "compose build") [ -z "${BUILD_FAIL:-}" ] || exit 1 ;;
  "ps --format") echo "cadv-cadv-1" ;;
esac
exit 0
"""
# github.com не отвечает; копия кода отдаётся, если есть файл $T/raw.bundle
CURL = r"""#!/bin/sh
out=""; url=""
while [ $# -gt 0 ]; do
  case "$1" in -o) out="$2"; shift ;; http*) url="$1" ;; esac
  shift
done
case "$url" in
  https://raw.example/dist/cadv-master.bundle) [ -f "$T/raw.bundle" ] && cp "$T/raw.bundle" "$out" ;;
  https://*/v2/) h=${url#https://}; case " $DEAD " in *" ${h%%/*} "*) exit 28 ;; esac ;;
  *) exit 28 ;;
esac
"""


def git(cwd, *a, date=None):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    if date:
        env["GIT_COMMITTER_DATE"] = env["GIT_AUTHOR_DATE"] = date
    return subprocess.run(["git", *a], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout.strip()


class Box:
    def __init__(self, tmp: Path):
        self.tmp, self.src, self.dir = tmp, tmp / "src", tmp / "opt"
        bin_ = tmp / "bin"
        bin_.mkdir()
        for name, body in (("docker", DOCKER), ("curl", CURL), ("id", "#!/bin/sh\necho 0\n")):
            (bin_ / name).write_text(body)
            (bin_ / name).chmod(0o755)
        (self.src / "deploy").mkdir(parents=True)
        shutil.copy(ROOT / "deploy/install.sh", self.src / "deploy/install.sh")
        git(self.src, "init", "-q", "-b", "master")
        self.commit("1.0", "2026-01-01T00:00:00Z")

    def commit(self, version, date):
        (self.src / "pyproject.toml").write_text(f'version = "{version}"\n')
        git(self.src, "add", ".")
        git(self.src, "commit", "-qm", version, date=date)

    def installed(self):
        git(self.tmp, "clone", "-q", "--depth", "1", f"file://{self.src}", str(self.dir))

    def bundle(self):
        git(self.src, "bundle", "create", str(self.tmp / "raw.bundle"), "master")

    def run(self, repo="https://git.example/cadv", **env):
        e = dict(os.environ, PATH=f"{self.tmp / 'bin'}:{os.environ['PATH']}", T=str(self.tmp), CADV_DIR=str(self.dir),
                 CADV_REPO=repo, CADV_RAW="https://raw.example", CADV_DOMAIN="cad.example", CADV_PROXY="port",
                 CADV_INFRA=str(self.tmp / "none"), CADV_OLD_REPOS=str(self.tmp / "none"),
                 PULL_OK="python:3.12-slim", LOCAL="", DEAD="", CADV_RETRY_PAUSE="0")
        e.update(env)
        r = subprocess.run(["sh", str(ROOT / "deploy/install.sh"), "update"], env=e, capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=60)
        return r.returncode, r.stdout + r.stderr

    def docker(self):
        f = self.tmp / "docker.log"
        return f.read_text() if f.exists() else ""

    def head(self):
        return git(self.dir, "log", "-1", "--format=%s")


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


def test_update_normal(box):
    box.installed()
    box.commit("2.0", "2026-01-02T00:00:00Z")
    code, out = box.run(repo=f"file://{box.src}")
    assert code == 0, out
    assert "cadv 1.0" in out and "→ cadv 2.0" in out
    assert box.head() == "2.0"


def test_no_github_no_copy_changes_nothing(box):
    box.installed()
    code, out = box.run()
    assert code != 0
    assert "Новую версию скачать не удалось" in out and "уже последняя" not in out
    assert "build" not in box.docker() and not (box.dir / ".env").exists()


def test_no_github_takes_copy(box):
    box.installed()
    box.commit("2.0", "2026-01-02T00:00:00Z")
    box.bundle()
    code, out = box.run()
    assert code == 0, out
    assert "→ cadv 2.0" in out and box.head() == "2.0"


def test_stale_copy_does_not_downgrade(box):
    box.bundle()
    box.commit("2.0", "2026-01-02T00:00:00Z")
    box.installed()
    code, out = box.run()
    assert code == 0, out
    assert box.head() == "2.0"


def test_first_install_from_copy(box):
    box.bundle()
    code, out = box.run()
    assert code == 0, out
    assert git(box.dir, "remote", "get-url", "origin") == "https://git.example/cadv"


def test_docker_hub_down_uses_mirror(box):
    box.installed()
    mirror = "mirror.gcr.io/library/python:3.12-slim"
    code, out = box.run(repo=f"file://{box.src}", PULL_OK=mirror)
    assert code == 0, out
    assert f"CADV_BASE={mirror}\n" in (box.dir / ".env").read_text()


def test_docker_hub_flaky_is_retried(box):
    box.installed()
    code, out = box.run(repo=f"file://{box.src}", HUB_FLAKY="1", CADV_PIP_INDEX="https://pypi.example/simple")
    assert code == 0, out
    env = (box.dir / ".env").read_text()
    assert "CADV_BASE=python:3.12-slim\n" in env and "CADV_PIP_INDEX=https://pypi.example/simple\n" in env


def test_dead_mirror_is_skipped(box):
    box.installed()
    code, out = box.run(repo=f"file://{box.src}", PULL_OK="", DEAD="mirror.gcr.io", LOCAL="python:3.12-slim")
    assert code == 0, out
    assert "mirror.gcr.io не отвечает" in out and "pull -q mirror.gcr.io" not in box.docker()


def test_no_registry_uses_local_image(box):
    box.installed()
    code, out = box.run(repo=f"file://{box.src}", PULL_OK="", LOCAL="python:3.12-slim")
    assert code == 0, out
    assert "скачанный раньше" in out


@pytest.mark.parametrize("env", [{"PULL_OK": ""}, {"BUILD_FAIL": "1"}])
def test_failed_build_keeps_site(box, env):
    box.installed()
    code, out = box.run(repo=f"file://{box.src}", **env)
    assert code != 0
    assert "Сайт работает на прежней версии" in out
    assert "compose up" not in box.docker() and "rm -f" not in box.docker()

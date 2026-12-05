#!/bin/sh
#
# Сервер cadv на чистом VPS одной строкой:
#
#   curl -fsSL https://raw.githubusercontent.com/MainAlexStark/cadv/master/viewer/install.sh | sh
#   curl -fsSL …/install.sh | sh -s -- cad.example.com      со своим доменом
#
# Ставит недостающее (git, curl, Docker), кладёт cadv в /opt/cadv и запускает
# viewer/deploy.sh. Без домена сервер получает адрес вида 1-2-3-4.sslip.io:
# sslip.io отвечает IP-адресом, зашитым в имя, так что DNS заводить не нужно.
# Повторный запуск обновляет cadv и ничего не перевыпускает.
#
# Тот же скрипт по ssh запускает `cadv connect` с рабочей машины.
set -eu

DIR="${CADV_DIR:-/opt/cadv}"
REPO="${CADV_REPO:-https://github.com/MainAlexStark/cadv}"

SUDO=""
if [ "$(id -u)" != "0" ]; then
  command -v sudo >/dev/null 2>&1 || { echo "cadv: нужен root или sudo" >&2; exit 1; }
  SUDO="sudo"
fi

need() { command -v "$1" >/dev/null 2>&1; }

if ! need git || ! need curl; then
  echo "== ставлю git и curl"
  if need apt-get; then
    $SUDO env DEBIAN_FRONTEND=noninteractive apt-get update -q >/dev/null
    $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y -q git curl ca-certificates >/dev/null
  elif need dnf; then $SUDO dnf install -y -q git curl
  elif need yum; then $SUDO yum install -y -q git curl
  elif need apk; then $SUDO apk add -q git curl bash
  else echo "cadv: поставьте git и curl вручную" >&2; exit 1
  fi
fi
need bash || { echo "cadv: нужен bash" >&2; exit 1; }

if ! need docker; then
  echo "== ставлю Docker (get.docker.com)"
  curl -fsSL https://get.docker.com | $SUDO sh >/dev/null
fi

if [ -d "$DIR/.git" ]; then
  echo "== обновляю $DIR"
  $SUDO git -C "$DIR" pull -q --ff-only
else
  echo "== скачиваю cadv в $DIR"
  $SUDO git clone -q "$REPO" "$DIR"
fi

exec $SUDO bash "$DIR/viewer/deploy.sh" "$@"

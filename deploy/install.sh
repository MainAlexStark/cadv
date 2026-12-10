#!/bin/sh
# Сервер cadv для компании одной командой (Ubuntu/Debian/любой Linux с root):
#   curl -fsSL https://raw.githubusercontent.com/MainAlexStark/cadv/master/deploy/install.sh | sudo sh
# Свой домен:   ... | sudo CADV_DOMAIN=cad.example.ru sh
# Обновить:     sudo sh /opt/cadv/deploy/install.sh update
set -eu

REPO="${CADV_REPO:-https://github.com/MainAlexStark/cadv}"
BRANCH="${CADV_BRANCH:-master}"
DIR="${CADV_DIR:-/opt/cadv}"

say() { printf '\033[1;34m▸\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "Запустите от root: curl -fsSL … | sudo sh"

# 1. Docker и git
if ! command -v docker >/dev/null 2>&1; then
  say "Ставлю Docker…"
  curl -fsSL https://get.docker.com | sh >/dev/null
fi
docker compose version >/dev/null 2>&1 || die "Нужен docker compose v2 (пакет docker-compose-plugin)"
if ! command -v git >/dev/null 2>&1; then
  say "Ставлю git…"
  (apt-get update -qq && apt-get install -y -qq git) >/dev/null 2>&1 || (dnf install -y git || yum install -y git) >/dev/null 2>&1 \
    || die "Не удалось поставить git"
fi

# 2. Исходники
if [ -d "$DIR/.git" ]; then
  say "Обновляю $DIR…"
  git -C "$DIR" fetch -q origin "$BRANCH" && git -C "$DIR" checkout -q -f -B "$BRANCH" FETCH_HEAD
else
  say "Скачиваю cadv в $DIR…"
  git clone -q --depth 1 -b "$BRANCH" "$REPO" "$DIR"
fi
cd "$DIR"

# 3. Домен: из переменной, из прошлой установки, спросить или <ip>.sslip.io
[ -f .env ] && . ./.env 2>/dev/null || true
DOMAIN="${CADV_DOMAIN:-}"
if [ -z "$DOMAIN" ]; then
  IP=$(curl -fsS4 --max-time 5 https://api.ipify.org 2>/dev/null || hostname -I | awk '{print $1}')
  DEF="$(echo "$IP" | tr . -).sslip.io"
  if [ "${1:-}" != "update" ] && [ -r /dev/tty ]; then
    printf 'Домен сайта (A-запись на %s) или Enter — %s: ' "$IP" "$DEF" > /dev/tty
    read -r DOMAIN < /dev/tty || DOMAIN=""
  fi
  DOMAIN="${DOMAIN:-$DEF}"
fi
DOMAIN=$(echo "$DOMAIN" | sed -e 's#^https\?://##' -e 's#/.*##')
printf 'CADV_DOMAIN=%s\n' "$DOMAIN" > .env

# 4. Запуск. Старый просмотрщик cadv (viewer/, до 0.6) занимает порты 80/443 — останавливаем, данные не трогаем.
if docker ps --format '{{.Names}}' | grep -q '^cadv-viewer'; then
  say "Останавливаю старый просмотрщик cadv (его хранилища перенесу)…"
  docker compose -p cadv-viewer down >/dev/null 2>&1 || docker rm -f cadv-viewer cadv-auth >/dev/null 2>&1 || true
fi
say "Собираю и запускаю (первый раз — несколько минут)…"
docker compose up -d --build --remove-orphans

say "Жду сервер…"
i=0
until docker compose exec -T cadv python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/meta')" >/dev/null 2>&1; do
  i=$((i+1)); [ $i -gt 60 ] && die "Сервер не ответил. Логи: cd $DIR && docker compose logs cadv"
  sleep 2
done

# 5. Хранилища старого просмотрщика → проекты нового сервера (со всей историей)
OLD="${CADV_OLD_REPOS:-/var/lib/cadv/repos}"
if [ -d "$OLD" ]; then
  for r in "$OLD"/*.git; do
    [ -d "$r" ] || continue
    slug=$(basename "$r" .git)
    docker compose exec -T cadv test -d "/data/repos/$slug.git" && continue
    say "Переношу проект $slug со всей историей…"
    docker compose cp "$r" "cadv:/data/import-$slug.git" >/dev/null \
      && docker compose exec -T cadv cadv server-import "/data/import-$slug.git" "$slug" \
      ; docker compose exec -T cadv rm -rf "/data/import-$slug.git"
  done
fi

cat <<EOF

  ✓ cadv работает: https://$DOMAIN

  Откройте адрес в браузере и создайте администратора.
  Сотрудников добавляйте в «Управление → Сотрудники» — им придёт ссылка-приглашение.

  Обновить:  sudo sh $DIR/deploy/install.sh update
  Логи:      cd $DIR && docker compose logs -f cadv
  Данные:    том docker «cadv_cadv-data» (резервная копия: docker compose exec cadv tar c /data > cadv-backup.tar)

EOF

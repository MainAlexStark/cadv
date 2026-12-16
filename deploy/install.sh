#!/bin/sh
# Сервер cadv для компании одной командой (Ubuntu/Debian/любой Linux с root):
#   curl -fsSL https://raw.githubusercontent.com/MainAlexStark/cadv/master/deploy/install.sh | sudo sh
# Свой домен:   ... | sudo CADV_DOMAIN=cad.example.ru sh
# Обновить:     sudo sh /opt/cadv/deploy/install.sh update
#
# Порты 80/443 установщик выбирает сам:
#   свободны                          → свой Caddy с HTTPS (CADV_PROXY=caddy)
#   общий Caddy MCP-серверов          → блок в /opt/infrastructure/Caddyfile, сеть mcp-network (CADV_PROXY=shared)
#   заняты другим (nginx, Apache…)    → cadv на 127.0.0.1:8100 и готовый блок для вашего прокси (CADV_PROXY=port)
# Принудительно: ... | sudo CADV_PROXY=port CADV_HTTP_PORT=8100 sh
set -eu

# Всё внутри main: sh читает файл целиком до запуска, и git, обновляя этот же файл, не сломает выполнение.
main() {

REPO="${CADV_REPO:-https://github.com/MainAlexStark/cadv}"
BRANCH="${CADV_BRANCH:-master}"
DIR="${CADV_DIR:-/opt/cadv}"
INFRA="${CADV_INFRA:-/opt/infrastructure}"
OLD="${CADV_OLD_REPOS:-/var/lib/cadv/repos}"

say() { printf '\033[1;34m▸\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m! %s\033[0m\n' "$*"; }
die() { printf '\033[1;31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "Запустите от root: curl -fsSL … | sudo sh"

# Что задали окружением — главнее сохранённого в .env
ARG_DOMAIN="${CADV_DOMAIN:-}"
ARG_PROXY="${CADV_PROXY:-}"
ARG_PORT="${CADV_HTTP_PORT:-}"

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

# 2. Исходники (что стояло до обновления — запоминаем, чтобы показать «было → стало»)
rev() { git -C "$DIR" log -1 --format='%h от %cd' --date=format:'%d.%m.%Y %H:%M' 2>/dev/null || true; }
ver() { sed -n 's/^version *= *"\(.*\)"/\1/p' "$DIR/pyproject.toml" 2>/dev/null | head -1; }
OLD_REV="${CADV_OLD_REV:-}"; OLD_SHA="${CADV_OLD_SHA:-}"; OLD_VER="${CADV_OLD_VER:-}"
if [ -z "${CADV_INSTALL_FRESH:-}" ] && [ -d "$DIR/.git" ]; then
  OLD_REV=$(rev); OLD_SHA=$(git -C "$DIR" rev-parse HEAD 2>/dev/null || true); OLD_VER=$(ver)
fi
if [ -n "${CADV_INSTALL_FRESH:-}" ]; then
  :  # код уже обновлён запустившей нас копией
elif [ -d "$DIR/.git" ]; then
  say "Обновляю $DIR…"
  git -C "$DIR" fetch -q origin "$BRANCH" && git -C "$DIR" checkout -q -f -B "$BRANCH" FETCH_HEAD
else
  say "Скачиваю cadv в $DIR…"
  git clone -q --depth 1 -b "$BRANCH" "$REPO" "$DIR"
fi
cd "$DIR"

# Дальше — свежая версия установщика из только что обновлённого кода (а не та, что была запущена)
if [ -z "${CADV_INSTALL_FRESH:-}" ]; then
  fresh=$(mktemp)
  cp "$DIR/deploy/install.sh" "$fresh"
  CADV_INSTALL_FRESH=1 CADV_DOMAIN="$ARG_DOMAIN" CADV_PROXY="$ARG_PROXY" CADV_HTTP_PORT="$ARG_PORT" \
    CADV_OLD_REV="$OLD_REV" CADV_OLD_SHA="$OLD_SHA" CADV_OLD_VER="$OLD_VER" exec sh "$fresh" "$@"
fi

NEW_REV=$(rev); NEW_VER=$(ver)
if [ -z "$OLD_SHA" ] && [ -n "${CADV_INSTALL_FRESH:-}" ]; then  # запустила старая копия без «было»: берём из журнала git
  OLD_SHA=$(git rev-parse -q --verify 'HEAD@{1}' 2>/dev/null || true)
  if [ -n "$OLD_SHA" ]; then
    OLD_REV=$(git log -1 --format='%h от %cd' --date=format:'%d.%m.%Y %H:%M' "$OLD_SHA" 2>/dev/null || true)
    OLD_VER=$(git show "$OLD_SHA:pyproject.toml" 2>/dev/null | sed -n 's/^version *= *"\(.*\)"/\1/p' | head -1)
  fi
fi
if [ -n "$OLD_SHA" ]; then
  if [ "$OLD_SHA" = "$(git rev-parse HEAD)" ]; then
    say "Версия: cadv $NEW_VER ($NEW_REV) — уже последняя, пересобираю"
  else
    say "Версия: cadv ${OLD_VER:-?} ($OLD_REV) → cadv $NEW_VER ($NEW_REV)"
    git log --format='    %h %s' "$OLD_SHA..HEAD" 2>/dev/null | head -20 || true
  fi
else
  say "Версия: cadv $NEW_VER ($NEW_REV)"
fi

CADV_DOMAIN=""; CADV_PROXY=""; CADV_HTTP_PORT=""
[ -f .env ] && . ./.env 2>/dev/null || true

# Домен прежнего просмотрщика cadv (он уже выгравирован в QR на деталях) — из общего Caddyfile
old_domain() {
  [ -f "$INFRA/Caddyfile" ] || return 0
  awk '$0 == "# >>> cadv-viewer" { f = 1; next } f && /\{[ \t]*$/ { sub(/[ \t]*\{.*/, ""); print; exit }' "$INFRA/Caddyfile"
}

# 3. Домен: окружение → прежний просмотрщик → прошлая установка → спросить → <ip>.sslip.io
DOMAIN="$ARG_DOMAIN"
[ -n "$DOMAIN" ] || DOMAIN="$(old_domain)"
[ -n "$DOMAIN" ] || DOMAIN="$CADV_DOMAIN"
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

# 4. Кто держит порты 80/443
port_busy() {
  if command -v ss >/dev/null 2>&1; then
    ss -Hltn "sport = :$1" 2>/dev/null | grep -q .
  else
    hex=$(printf '%04X' "$1")
    cat /proc/net/tcp /proc/net/tcp6 2>/dev/null | awk -v p=":$hex" '$4 == "0A" && substr($2, length($2) - 4) == p { f = 1 } END { exit !f }'
  fi
}
port_owner() {
  docker ps --format '{{.Names}} {{.Ports}}' | grep -E "(0\.0\.0\.0|\[::\]|:::):$1->" | awk '{print "контейнер " $1}' | head -1
  if command -v ss >/dev/null 2>&1; then
    ss -Hltnp "sport = :$1" 2>/dev/null | sed -n 's/.*users:(("\([^"]*\)".*/процесс \1/p' | head -1
  fi
  return 0
}
shared_caddy() {
  [ -f "$INFRA/Caddyfile" ] && docker ps --format '{{.Names}}' | grep -qx caddy
}
OURS="cadv-caddy-1"

PROXY="${ARG_PROXY:-$CADV_PROXY}"
if [ -z "$PROXY" ]; then
  if shared_caddy; then
    PROXY=shared
  elif { port_busy 80 || port_busy 443; } && ! docker ps --format '{{.Names}}' | grep -qx "$OURS"; then
    PROXY=port
  else
    PROXY=caddy
  fi
fi
HTTP_PORT="${ARG_PORT:-${CADV_HTTP_PORT:-8100}}"

case "$PROXY" in
  caddy)  FILES="docker-compose.yml";                              PROFILES="caddy" ;;
  shared) FILES="docker-compose.yml:deploy/compose.shared.yml";    PROFILES="" ;;
  port)   FILES="docker-compose.yml:deploy/compose.port.yml";      PROFILES="" ;;
  *) die "CADV_PROXY: caddy, shared или port" ;;
esac
cat > .env <<EOF
CADV_DOMAIN=$DOMAIN
CADV_PROXY=$PROXY
CADV_HTTP_PORT=$HTTP_PORT
COMPOSE_FILE=$FILES
COMPOSE_PROFILES=$PROFILES
EOF

case "$PROXY" in
  caddy)  say "Порты 80/443 свободны — ставлю свой HTTPS (Caddy)" ;;
  shared) say "На сервере общий Caddy ($INFRA) — подключаю cadv к нему, соседние сайты не трогаю" ;;
  port)   owner="$(port_owner 80) $(port_owner 443)"
          owner=$(echo "$owner" | sed 's/^ *//; s/ *$//')
          warn "Порты 80/443 заняты: ${owner:-другой программой}" ;;
esac
case "$PROXY" in
  port)
          say "cadv будет на 127.0.0.1:$HTTP_PORT, HTTPS — через ваш веб-сервер (блок покажу в конце)" ;;
esac

# 5. Запуск
if [ "$PROXY" = shared ]; then
  docker network inspect mcp-network >/dev/null 2>&1 || docker network create mcp-network >/dev/null
fi
if [ "$PROXY" != caddy ]; then
  docker rm -f "$OURS" >/dev/null 2>&1 || true
fi
say "Собираю и запускаю (первый раз — несколько минут)…"
docker compose up -d --build --remove-orphans

say "Жду сервер…"
i=0
until docker compose exec -T cadv python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/meta')" >/dev/null 2>&1; do
  i=$((i+1)); [ $i -gt 60 ] && die "Сервер не ответил. Логи: cd $DIR && docker compose logs cadv"
  sleep 2
done

RUN_VER=$(docker compose exec -T cadv python -c "import cadv; print(cadv.__version__)" 2>/dev/null | tr -d '\r' || true)
[ -n "$RUN_VER" ] || RUN_VER="$NEW_VER"

# 6. Общий Caddy: блок «cadv» вместо прежнего «cadv-viewer» (тот же домен; старые поддомены проектов → /p/<код>/)
if [ "$PROXY" = shared ]; then
  tmp=$(mktemp)
  awk '$0 == "# >>> cadv" || $0 == "# >>> cadv-viewer" { skip = 1 }
       skip != 1 { print }
       $0 == "# <<< cadv" || $0 == "# <<< cadv-viewer" { skip = 0 }' "$INFRA/Caddyfile" > "$tmp"
  {
    echo "# >>> cadv"
    echo "$DOMAIN {"
    echo "    reverse_proxy cadv-server:8000 {"
    echo "        flush_interval -1"
    echo "        transport http {"
    echo "            response_header_timeout 6m"
    echo "        }"
    echo "    }"
    echo "}"
    if [ -d "$OLD" ]; then
      for r in "$OLD"/*.git; do
        [ -d "$r" ] || continue
        code=$(basename "$r" .git)
        echo "$code.$DOMAIN {"
        echo "    redir https://$DOMAIN/p/$code{uri} permanent"
        echo "}"
      done
    fi
    echo "# <<< cadv"
  } >> "$tmp"
  cp "$INFRA/Caddyfile" "$INFRA/Caddyfile.bak-cadv"
  cat "$tmp" > "$INFRA/Caddyfile"; rm -f "$tmp"
  if ! docker exec caddy caddy reload --config /etc/caddy/Caddyfile >/dev/null 2>&1; then
    cat "$INFRA/Caddyfile.bak-cadv" > "$INFRA/Caddyfile"
    docker exec caddy caddy reload --config /etc/caddy/Caddyfile >/dev/null 2>&1 || true
    die "Общий Caddy не принял блок cadv — вернул прежний Caddyfile. Проверка: docker exec caddy caddy validate --config /etc/caddy/Caddyfile"
  fi
fi

# 7. Прежний просмотрщик cadv (viewer/, до 0.6): останавливаем, его хранилища переносим со всей историей
if docker ps -a --format '{{.Names}}' | grep -qE '^cadv-(viewer|auth)$'; then
  say "Останавливаю прежний просмотрщик cadv…"
  docker rm -f cadv-viewer cadv-auth >/dev/null 2>&1 || true
fi
if [ -d "$OLD" ]; then
  for r in "$OLD"/*.git; do
    [ -d "$r" ] || continue
    slug=$(basename "$r" .git)
    if docker compose exec -T cadv test -d "/data/repos/$slug.git"; then continue; fi
    say "Переношу проект $slug со всей историей…"
    docker compose cp "$r" "cadv:/data/import-$slug.git" >/dev/null \
      && docker compose exec -T cadv cadv server-import "/data/import-$slug.git" "$slug" || warn "Проект $slug не перенёсся"
    docker compose exec -T cadv rm -rf "/data/import-$slug.git" || true
  done
fi

cat <<EOF

  ✓ cadv $RUN_VER работает: https://$DOMAIN  (код $NEW_REV)

  Откройте адрес в браузере и создайте администратора.
  Сотрудников добавляйте в «Управление → Сотрудники» — им придёт ссылка-приглашение.

  Обновить:  sudo sh $DIR/deploy/install.sh update
  Логи:      cd $DIR && docker compose logs -f cadv
  Данные:    том docker «cadv_cadv-data» (резервная копия: docker compose exec cadv tar c /data > cadv-backup.tar)
EOF

if [ "$PROXY" = port ]; then
  cat <<EOF

  ! Сайт пока открыт только на этом сервере: 127.0.0.1:$HTTP_PORT.
    Добавьте блок в ваш веб-сервер (сертификат для nginx: certbot --nginx -d $DOMAIN):

    # nginx
    server {
        server_name $DOMAIN;
        client_max_body_size 0;
        location / {
            proxy_pass http://127.0.0.1:$HTTP_PORT;
            proxy_set_header Host \$host;
            proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto \$scheme;
            proxy_buffering off;
            proxy_request_buffering off;
            proxy_read_timeout 600s;
        }
    }

    # Caddy
    $DOMAIN {
        reverse_proxy 127.0.0.1:$HTTP_PORT
    }
EOF
fi
}

main "$@"

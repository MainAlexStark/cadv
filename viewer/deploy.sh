#!/usr/bin/env bash
#
# Развёртывание веб-просмотрщика cadv на VPS и его обновление — так же,
# как MCP-серверы (ozon-seller-mcp, k8s-mcp): общий Caddy, сеть mcp-network,
# блок в Caddyfile по маркерам, ожидание /healthz, откат при неудачном обновлении.
#
#   ./deploy.sh cad.example.com     развернуть
#   ./deploy.sh                     то же, домен спросит
#   ./deploy.sh new-project FRZ     git-репозиторий проекта + сайт на frz.cad.example.com
#   ./deploy.sh update              обновить
#
# Проекты хранятся здесь же: ./repos/<код>.git — обычный git-remote по ssh.
# После push в main хук собирает сайт проекта (образ cadv-builder) в
# ./sites/<код>/, и он открывается на <код>.<домен>. Нужна wildcard
# DNS-запись: A  *.cad.example.com → IP этого VPS (см. README).

APP="cadv-viewer"
PREFIX="CADV_VIEWER"
PORT="8080"
APP_DNS_HINT="(например cad.example.com)"

USAGE_EXTRA='
Без своего домена: ./deploy.sh и Enter — адрес <ip>.sslip.io, DNS не нужен.
Свой домен — DNS: две A-записи на IP этого VPS — сам домен (cad.example.com) и wildcard
для проектов (*.cad.example.com). Есть IPv6 — ещё две AAAA так же.
Пароль на просмотр (по умолчанию открыт): CADV_VIEWER_PASSWORD=… ./deploy.sh <домен>'

# prepare_extra — то, без чего именно этот сервер не поднимется.
#
# Папка сайтов должна существовать до старта: иначе docker создаст её
# от root, и rsync от обычного пользователя не сможет в неё писать.
# auth.caddy — пустой или с basic_auth: Caddyfile не умеет условий,
# а держать два Caddyfile значило бы править оба при каждом изменении.
prepare_extra() {
  mkdir -p sites repos
  write_index
  local pw
  pw="$(env_get "${PREFIX}_PASSWORD")"
  [ -n "$pw" ] || pw="$(printenv "${PREFIX}_PASSWORD" || true)"
  if [ -n "$pw" ]; then
    env_set "${PREFIX}_PASSWORD" "$pw"
    local hash
    hash="$($SUDO docker run --rm caddy:2-alpine caddy hash-password --plaintext "$pw")"
    printf 'basic_auth {\n\tcadv %s\n}\n' "$hash" > deploy/auth.caddy
    say "просмотр по паролю (пользователь cadv)"
  else
    printf '# без пароля: просмотрщик открыт\n' > deploy/auth.caddy
  fi
}

# ── проекты: git-репозиторий на этом VPS + сайт на поддомене ──────────
#
# Почему отдельные блоки на каждый поддомен, а не один wildcard-сертификат:
# wildcard у Let's Encrypt выдаётся только через DNS-challenge, а для него
# общий Caddy пришлось бы пересобрать с плагином DNS-провайдера и отдать
# ему API-токен регистратора — ради одного сервера менять прокси всех.
# Обычный сертификат на frz.cad.example.com Caddy получает сам (HTTP-01),
# а wildcard-запись в DNS избавляет от похода к регистратору на каждый проект.

projects() { env_get "${PREFIX}_PROJECTS"; }

# caddy_extra — блоки поддоменов проектов внутри маркеров этого сервера.
caddy_extra() {
  local code
  for code in $(projects); do
    printf '%s.%s {\n' "$code" "$DOMAIN"
    printf '    reverse_proxy %s:%s {\n' "$APP" "$PORT"
    printf '        header_up X-Cadv-Project %s\n' "$code"
    printf '    }\n'
    printf '}\n'
  done
}

# write_index — главная страница домена: список проектов.
write_index() {
  local code
  {
    printf '<!DOCTYPE html><meta charset=utf-8><meta name=viewport content="width=device-width">'
    printf '<title>cadv</title><body style="font:16px sans-serif;margin:40px">'
    printf '<h1>Проекты cadv</h1><ul>'
    for code in $(projects); do
      printf '<li><a href="https://%s.%s/">%s</a>' "$code" "$DOMAIN" "$(echo "$code" | tr a-z A-Z)"
    done
    printf '</ul>'
    [ -n "$(projects)" ] || printf '<p>Проектов пока нет: ./deploy.sh new-project КОД на сервере.'
  } > sites/index.html
}

install_hooks() {
  local repo
  for repo in repos/*.git; do
    [ -d "$repo" ] || continue
    cp hooks/post-receive hooks/cadv-build-site "$repo/hooks/"
    git -C "$repo" config cadv.sites "$(pwd)/sites"
  done
}

git_remote_url() {
  printf 'ssh://%s@%s%s/repos/%s.git' "$(id -un)" "$DOMAIN" "$(pwd)" "$1"
}

cmd_new_project() {
  [ -f "$ENV_FILE" ] || die "сначала разверните просмотрщик: ./deploy.sh <домен>"
  DOMAIN="$(env_get "${PREFIX}_PUBLIC_URL" | sed 's#^https\?://##')"
  local code="${1:-}"
  [ -n "$code" ] || die "укажите код проекта: ./deploy.sh new-project FRZ"
  code="$(echo "$code" | tr A-Z a-z)"
  case "$code" in
    *[!a-z0-9-]*|-*) die "код проекта — латиница, цифры и дефис: «$1»" ;;
  esac

  local repo="repos/${code}.git"
  if [ -d "$repo" ]; then
    say "репозиторий $repo уже есть — оставляю как есть"
  else
    step "репозиторий ${repo}"
    git init -q --bare -b main "$repo"
    git -C "$repo" config cadv.code "$code"
    git -C "$repo" config cadv.branch main
    # Ревизии — история изготовления: переписанный main означал бы,
    # что выгравированный на детали номер указывает в никуда.
    git -C "$repo" config receive.denyNonFastForwards true
  fi
  install_hooks
  mkdir -p "sites/${code}"
  [ -f "sites/${code}/index.html" ] || printf '<!DOCTYPE html><meta charset=utf-8><p style="font:16px sans-serif;margin:40px">Сайт появится после первого push в main.\n' > "sites/${code}/index.html"

  case " $(projects) " in
    *" ${code} "*) ;;
    *) env_set "${PREFIX}_PROJECTS" "$(echo "$(projects) ${code}" | xargs)" ;;
  esac
  write_index

  step "поддомен ${code}.${DOMAIN}"
  caddy_vhost
  DOMAIN="${code}.${DOMAIN}" wait_health || say "поддомен не ответил: проверьте wildcard-запись *.${DOMAIN} → IP этого VPS (dig +short ${code}.${DOMAIN})"

  cat <<NEWPROJ

CADV_REPO=$(pwd)/repos/${code}.git
CADV_SITE=https://${code}.${DOMAIN}

Проект ${code} готов. На рабочей машине, в папке проекта, скажите Claude:
  «подключи проект к серверу $(git_remote_url "$code"), сайт https://${code}.${DOMAIN}»
или вручную:
  git remote add origin $(git_remote_url "$code") && git push -u origin --all && git push origin --tags
  и в project.yaml: viewer_url: https://${code}.${DOMAIN}

Доступ — по ssh-ключу пользователя $(id -un): ssh-copy-id $(id -un)@${DOMAIN}
NEWPROJ
}

cmd_projects() {
  [ -f "$ENV_FILE" ] || die "сервер здесь не развёрнут"
  DOMAIN="$(env_get "${PREFIX}_PUBLIC_URL" | sed 's#^https\?://##')"
  local code
  for code in $(projects); do
    printf '%-8s https://%s.%s/   %s\n' "$code" "$code" "$DOMAIN" "$(git_remote_url "$code")"
  done
}

# publish_target печатает адрес для project.yaml → viewer_publish.
publish_target() {
  local ip
  ip="$(curl -fsS -m 5 https://api.ipify.org 2>/dev/null || hostname -I 2>/dev/null | awk '{print $1}')"
  printf '%s@%s:%s/sites\n' "$(id -un)" "${ip:-<адрес VPS>}" "$(pwd)"
}

# ── общая часть: одинакова во всех MCP-серверах стандарта ────────────

set -euo pipefail

cd "$(dirname "$0")"

ENV_FILE="deploy/${APP}.env"
INFRA_DIR="/opt/infrastructure"
CADDYFILE="${INFRA_DIR}/Caddyfile"

# Docker почти всегда требует root. Разбираемся один раз здесь, чтобы
# дальше не гадать: без этого половина команд молча падает на правах.
SUDO=""
if [ "$(id -u)" != "0" ] && ! docker info >/dev/null 2>&1; then
  SUDO="sudo"
fi

die()  { printf '\n%s: %s\n' "$APP" "$1" >&2; exit 1; }
say()  { printf '%s\n' "$1"; }
step() { printf '\n== %s\n' "$1"; }

# gen_secret печатает случайную строку из букв и цифр.
#
# Без символов пунктуации намеренно: значение уходит в env-файл, откуда
# его читает docker compose, и кавычки с долларами там ведут себя
# по-разному в зависимости от версии.
gen_secret() {
  local n="${1:-32}"
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex "$n" | cut -c "1-$((n * 2))"
  else
    LC_ALL=C tr -dc 'A-Za-z0-9' < /dev/urandom | head -c "$((n * 2))"
  fi
}

# env_get читает значение из env-файла, env_set — записывает,
# не трогая остальные строки и комментарии.
env_get() {
  [ -f "$ENV_FILE" ] || return 0
  sed -n "s/^$1=//p" "$ENV_FILE" | tail -1
}

env_set() {
  local key="$1" value="$2"
  touch "$ENV_FILE"
  if grep -q "^${key}=" "$ENV_FILE"; then
    # Значение может содержать слэши, поэтому разделитель не /.
    sed -i "s|^${key}=.*|${key}=${value}|" "$ENV_FILE"
  else
    printf '%s=%s\n' "$key" "$value" >> "$ENV_FILE"
  fi
}

require_tools() {
  command -v docker >/dev/null 2>&1 || die \
    "docker не установлен. На Debian/Ubuntu: curl -fsSL https://get.docker.com | sh"
  $SUDO docker compose version >/dev/null 2>&1 || die \
    "нет плагина docker compose (docker-compose-plugin)"
  command -v curl >/dev/null 2>&1 || die "нужен curl"
  command -v git  >/dev/null 2>&1 || die "нужен git"
}

ensure_network() {
  if ! $SUDO docker network inspect mcp-network >/dev/null 2>&1; then
    say "создаю сеть mcp-network"
    $SUDO docker network create mcp-network >/dev/null
  fi
}

# ensure_caddy поднимает общий обратный прокси, если его ещё нет.
#
# Он общий на всю машину намеренно: порты 80 и 443 одни, а MCP-серверов
# на VPS обычно несколько. Каждый вписывает в его Caddyfile свой блок
# и ходит к нему по имени контейнера внутри mcp-network.
ensure_caddy() {
  if [ ! -f "${INFRA_DIR}/docker-compose.yml" ]; then
    say "поднимаю общий Caddy в ${INFRA_DIR}"
    $SUDO mkdir -p "$INFRA_DIR"
    $SUDO tee "${INFRA_DIR}/docker-compose.yml" >/dev/null <<'CADDY_COMPOSE'
# Общий обратный прокси для всех MCP-серверов этой машины.
# Создан автоматически скриптом deploy.sh одного из них.
services:
  caddy:
    image: caddy:2-alpine
    container_name: caddy
    restart: unless-stopped

    ports:
      - "80:80"
      - "443:443"

    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - caddy-data:/data
      - caddy-config:/config

    networks:
      - mcp-network

    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"

networks:
  mcp-network:
    external: true

volumes:
  caddy-data:
  caddy-config:
CADDY_COMPOSE
  fi

  [ -f "$CADDYFILE" ] || $SUDO tee "$CADDYFILE" >/dev/null <<'CADDYFILE_HEAD'
# Общий Caddyfile MCP-серверов. Блоки между маркерами
# «# >>> имя» и «# <<< имя» пишет deploy.sh соответствующего сервера —
# правьте их там, иначе следующее развёртывание перезапишет правку.
CADDYFILE_HEAD
}

# caddy_vhost вписывает блок этого сервера, заменяя прежний.
#
# По маркерам, а не поиском по домену: домен может смениться, и тогда
# без маркеров в файле осталось бы два блока, из которых работал бы
# первый — а чинить это пришлось бы в три часа ночи.
caddy_vhost() {
  local tmp
  tmp="$(mktemp)"

  if [ -f "$CADDYFILE" ]; then
    $SUDO awk -v app="$APP" '
      $0 == "# >>> " app { skip = 1 }
      skip != 1 { print }
      $0 == "# <<< " app { skip = 0 }
    ' "$CADDYFILE" > "$tmp"
  fi

  {
    printf '# >>> %s\n' "$APP"
    printf '%s {\n' "$DOMAIN"
    printf '    reverse_proxy %s:%s {\n' "$APP" "$PORT"
    printf '        transport http {\n'
    # Как у MCP-серверов: один шаблон блока на машину.
    printf '            response_header_timeout 6m\n'
    printf '        }\n'
    printf '    }\n'
    printf '}\n'
    # Блоки, которые у этого сервера свои (у cadv — поддомены проектов).
    if declare -F caddy_extra >/dev/null; then caddy_extra; fi
    printf '# <<< %s\n' "$APP"
  } >> "$tmp"

  $SUDO cp "$tmp" "$CADDYFILE"
  rm -f "$tmp"

  $SUDO docker compose -f "${INFRA_DIR}/docker-compose.yml" up -d >/dev/null
  # reload вместо restart: перезапуск прокси рвёт соединения соседних
  # серверов, которые к этому развёртыванию отношения не имеют.
  $SUDO docker exec caddy caddy reload --config /etc/caddy/Caddyfile >/dev/null 2>&1 \
    || $SUDO docker restart caddy >/dev/null
}

# ask_secret спрашивает значение, которого нет в env-файле.
ask_secret() {
  local key="$1" prompt="$2" current value
  current="$(env_get "$key")"
  [ -n "$current" ] && return 0

  # Значение могли передать окружением: так разворачивают без диалога.
  value="$(printenv "$key" || true)"
  if [ -z "$value" ]; then
    [ -t 0 ] || die "не задан $key. Передайте его окружением: $key=… ./deploy.sh $DOMAIN"
    printf '%s: ' "$prompt"
    read -r value
  fi
  [ -n "$value" ] || die "$key не может быть пустым"
  env_set "$key" "$value"
}

wait_health() {
  local i code
  printf 'жду ответа по https://%s/healthz ' "$DOMAIN"
  for i in $(seq 1 45); do
    code="$(curl -fsS -m 5 -o /dev/null -w '%{http_code}' "https://${DOMAIN}/healthz" 2>/dev/null || true)"
    if [ "$code" = "200" ]; then
      printf ' есть\n'
      return 0
    fi
    printf '.'
    sleep 2
  done
  printf ' нет\n'
  return 1
}

# compose_up собирает и поднимает сервер.
#
# Просмотрщик — caddy:2-alpine с нашим Caddyfile (--force-recreate, чтобы
# новый Caddyfile после update точно подхватился). Собирается только образ
# cadv-builder, которым хуки проектов строят сайты: после update хуки
# переставляются, иначе репозитории остались бы со старыми.
compose_up() {
  local version
  version="$(git describe --tags --always --dirty 2>/dev/null || echo docker)"
  $SUDO docker compose --profile builder build cadv-builder
  install_hooks
  if [ -n "$SUDO" ]; then
    sudo VERSION="$version" docker compose up -d --force-recreate
  else
    VERSION="$version" docker compose up -d --force-recreate
  fi
}

print_secrets() {
  local pw
  pw="$(env_get "${PREFIX}_PASSWORD")"
  cat <<SECRETS

  Просмотрщик:        https://${DOMAIN}/
  Пароль на просмотр: ${pw:-нет, просмотрщик открыт} ${pw:+(пользователь cadv)}
  Проекты:            ./deploy.sh new-project КОД  → git-репозиторий и https://код.${DOMAIN}
$(cmd_projects 2>/dev/null | sed 's/^/    /')

Всё это печатается снова по ./deploy.sh secrets
SECRETS
}

cmd_install() {
  require_tools

  step "окружение"
  [ -f "$ENV_FILE" ] || {
    mkdir -p deploy
    cp "deploy/${APP}.env.example" "$ENV_FILE"
    say "создан $ENV_FILE из примера"
  }
  chmod 600 "$ENV_FILE"

  env_set "${PREFIX}_PUBLIC_URL" "https://${DOMAIN}"

  prepare_extra

  step "инфраструктура"
  ensure_network
  ensure_caddy
  caddy_vhost
  say "домен ${DOMAIN} → ${APP}:${PORT}"

  step "сервер"
  compose_up

  step "проверка"
  if ! wait_health; then
    say ""
    say "Сервер не ответил. Частые причины, по убыванию:"
    say "  1. DNS: ${DOMAIN} ещё не указывает на этот VPS (проверьте: dig +short ${DOMAIN})"
    say "  2. порты 80 и 443 закрыты — Let's Encrypt не смог выдать сертификат"
    say "  3. сервер упал на старте — смотрите ./deploy.sh logs"
    exit 1
  fi

  print_secrets
}

cmd_update() {
  require_tools
  [ -f "$ENV_FILE" ] || die "сервер здесь не развёрнут: сначала ./deploy.sh <домен>"

  DOMAIN="$(env_get "${PREFIX}_PUBLIC_URL" | sed 's#^https\?://##')"
  [ -n "$DOMAIN" ] || die "в $ENV_FILE не задан ${PREFIX}_PUBLIC_URL"

  local before
  before="$(git rev-parse HEAD)"

  step "обновление исходников"
  git pull --ff-only

  if [ "$(git rev-parse HEAD)" = "$before" ]; then
    say "уже последняя версия — пересобираю на всякий случай"
  fi

  step "пересборка"
  compose_up

  step "проверка"
  if wait_health; then
    say ""
    say "Обновлено до $(git rev-parse --short HEAD): $(git log -1 --pretty=%s)"
    return 0
  fi

  # Откат — обязательная часть обновления, а не удобство: без него
  # неудачный git pull оставляет сервер лежать до ручного разбора,
  # и узнаёте вы об этом от того, кто им пользуется.
  say ""
  say "Новая версия не отвечает — откатываюсь на ${before:0:12}"
  git reset --hard "$before" >/dev/null
  compose_up
  if wait_health; then
    die "обновление не удалось, вернулся прежний сервер. Смотрите ./deploy.sh logs"
  fi
  die "не отвечает и прежняя версия — дело не в коде. Смотрите ./deploy.sh logs"
}

cmd_status() {
  $SUDO docker compose ps
  DOMAIN="$(env_get "${PREFIX}_PUBLIC_URL" | sed 's#^https\?://##')"
  if [ -n "$DOMAIN" ]; then
    printf '\nhttps://%s/healthz → %s\n' "$DOMAIN" \
      "$(curl -fsS -m 5 -o /dev/null -w '%{http_code}' "https://${DOMAIN}/healthz" 2>/dev/null || echo "нет ответа")"
  fi
}

cmd_logs()    { $SUDO docker compose logs -f --tail 200; }
cmd_restart() { $SUDO docker compose restart; }
cmd_down()    { $SUDO docker compose down; }

cmd_secrets() {
  [ -f "$ENV_FILE" ] || die "сервер здесь не развёрнут"
  DOMAIN="$(env_get "${PREFIX}_PUBLIC_URL" | sed 's#^https\?://##')"
  print_secrets
}

usage() {
  cat <<USAGE
${APP} — развёртывание на VPS

  ./deploy.sh [домен]     развернуть или перенастроить на этот домен
                          (без домена — спросит; по умолчанию текущий или <ip>.sslip.io)
  ./deploy.sh update      обновить до свежего коммита (с откатом при неудаче)
  ./deploy.sh status      что запущено и отвечает ли сервер
  ./deploy.sh logs        журнал сервера
  ./deploy.sh secrets     адреса для project.yaml и пароль на просмотр
  ./deploy.sh new-project КОД  git-репозиторий проекта и сайт на код.<домен>
  ./deploy.sh projects    проекты: сайт и адрес git-remote
  ./deploy.sh publish-target  куда cadv publish заливает сайт без git (запасной путь)
  ./deploy.sh restart     перезапустить
  ./deploy.sh down        остановить

Перед первым запуском заведите DNS-записи (ниже) на адрес этого VPS.
${USAGE_EXTRA}
USAGE
}

# ask_domain — запуск без аргумента: домен спрашивается, а не выводится справка.
# По умолчанию — уже настроенный домен (Enter перенастраивает тот же сервер),
# а на новом сервере — <ip>.sslip.io: он сам указывает на этот VPS, и вместе
# с поддоменами проектов работает без единой DNS-записи. Без терминала
# (curl | sh, cadv connect по ssh) спросить некого — берётся то же значение.
default_domain() {
  local current="" ip=""
  [ -f "$ENV_FILE" ] && current="$(env_get "${PREFIX}_PUBLIC_URL" | sed 's#^https\?://##')"
  if [ -n "$current" ]; then
    printf '%s' "$current"
    return
  fi
  ip="$(curl -4 -fsS -m 5 https://api.ipify.org 2>/dev/null || true)"
  [ -n "$ip" ] || ip="$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^[0-9]+(\.[0-9]+){3}$' | head -1)"
  [ -n "$ip" ] || die "не удалось узнать IP сервера: укажите домен, ./deploy.sh cad.example.com"
  printf '%s.sslip.io' "$(printf '%s' "$ip" | tr . -)"
}

ask_domain() {
  local def
  def="$(default_domain)"
  if [ ! -t 0 ]; then
    DOMAIN="$def"
    say "домен: ${DOMAIN}"
    return 0
  fi
  while :; do
    read -r -p "Домен ${APP_DNS_HINT}, Enter — ${def}: " DOMAIN
    DOMAIN="${DOMAIN:-$def}"
    DOMAIN="$(printf '%s' "$DOMAIN" | sed 's#^https\?://##; s#/.*$##; s/[[:space:]]//g')"
    case "$DOMAIN" in
      *.*) return 0 ;;
      *)   echo "«${DOMAIN}» не похоже на домен, нужен вид cad.example.com" >&2 ;;
    esac
  done
}

case "${1:-}" in
  "")      ask_domain; cmd_install ;;
  -h|--help|help) usage ;;
  update)  cmd_update ;;
  status)  cmd_status ;;
  logs)    cmd_logs ;;
  secrets) cmd_secrets ;;
  publish-target) publish_target ;;
  new-project) shift; cmd_new_project "${1:-}" ;;
  projects) cmd_projects ;;
  restart) cmd_restart ;;
  down)    cmd_down ;;
  *)
    case "$1" in
      *.*) DOMAIN="$1" ;;
      *)   die "«$1» не похоже на домен и не является командой. ./deploy.sh --help" ;;
    esac
    cmd_install
    ;;
esac

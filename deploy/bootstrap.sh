#!/usr/bin/env bash
# Первый деплой на чистый VPS (Ubuntu 22.04/24.04): Docker, Caddy с TLS, сервис деплоя и (если образы уже
# опубликованы) приложение. Скрипт идемпотентный: повторный запуск ничего не ломает и секреты не меняет.
#
#   sudo ./deploy/bootstrap.sh --env ./bootstrap.env [--tag v0.1.0] [--skip-app]
#
# Пошаговый гайд: deploy-service/README.md
set -euo pipefail

D=/opt/sre                 # каталог установки (пути зашиты в compose-файлах)
ENV_SRC="./bootstrap.env"
TAG="latest"
SKIP_APP=0
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

die()  { echo "ОШИБКА: $*" >&2; exit 1; }
info() { echo "==> $*"; }
warn() { echo "ВНИМАНИЕ: $*" >&2; }
# ensure_kv ФАЙЛ КЛЮЧ ЗНАЧЕНИЕ: добавляет ключ, только если его там ещё нет (повторный запуск ничего не перезаписывает)
ensure_kv() { grep -qE "^$2=" "$1" 2>/dev/null || echo "$2=$3" >> "$1"; }

usage() {
  cat <<'EOF'
Использование: sudo ./deploy/bootstrap.sh [--env ФАЙЛ] [--tag ТЕГ] [--skip-app]
  --env ФАЙЛ   файл с настройками (по умолчанию ./bootstrap.env, шаблон: deploy/.env.example)
  --tag ТЕГ    версия образов для первого запуска (по умолчанию latest)
  --skip-app   поднять только Caddy и сервис деплоя, приложение выкатить потом из панели
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --env) ENV_SRC="${2:?нужен файл}"; shift 2 ;;
    --tag) TAG="${2:?нужен тег}"; shift 2 ;;
    --skip-app) SKIP_APP=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage; die "неизвестный аргумент: $1" ;;
  esac
done

[ "$(id -u)" -eq 0 ] || die "запустите от root: sudo ./deploy/bootstrap.sh"
[ -f "$ENV_SRC" ] || die "нет файла настроек $ENV_SRC (скопируйте deploy/.env.example и заполните)"
[[ "$TAG" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$ ]] || die "недопустимый тег: $TAG"

# ---------- 1. настройки
set -a
# shellcheck disable=SC1090
. "$ENV_SRC"
set +a
: "${DEPLOY_SUBDOMAIN:=diploy}"
: "${STATUS_SUBDOMAIN:=status}"
: "${GHCR_USER:=max-it-ya}"
: "${GHCR_OWNER:=max-it-ya}"
: "${DEPLOY_IMAGE:=ghcr.io/max-it-ya/sre-agent-private/deploy-service}"

for v in BASE_DOMAIN TELEGRAM_BOT_TOKEN TELEGRAM_BOT_USERNAME DEPLOY_ADMIN_TG_IDS GHCR_TOKEN; do
  [ -n "${!v:-}" ] || die "в $ENV_SRC не задано $v"
done
[[ "$BASE_DOMAIN" =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?\.[a-z]{2,}$ ]] || die "BASE_DOMAIN выглядит неверно: $BASE_DOMAIN"
[[ "$DEPLOY_SUBDOMAIN" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?$ ]] || die "DEPLOY_SUBDOMAIN выглядит неверно: $DEPLOY_SUBDOMAIN"
[[ "$STATUS_SUBDOMAIN" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?$ ]] || die "STATUS_SUBDOMAIN выглядит неверно: $STATUS_SUBDOMAIN"
[[ "$DEPLOY_ADMIN_TG_IDS" =~ ^[0-9]+(,[0-9]+)*$ ]] || die "DEPLOY_ADMIN_TG_IDS: нужны числовые Telegram id админов через запятую"
for v in TELEGRAM_BOT_TOKEN TELEGRAM_BOT_USERNAME GHCR_TOKEN; do
  [[ "${!v}" != *[[:space:]]* ]] || die "$v не должен содержать пробелов"
done

# ---------- 2. Docker
if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
  info "ставим Docker и плагин compose (apt)"
  command -v apt-get >/dev/null 2>&1 || die "автоустановка Docker поддерживается только на Ubuntu/Debian. Поставьте Docker Engine с плагином compose по официальной инструкции и запустите скрипт снова"
  apt-get update -y
  apt-get install -y docker.io docker-compose-v2 curl openssl ca-certificates
  systemctl enable --now docker
fi
docker compose version >/dev/null 2>&1 || die "docker compose недоступен: нужен плагин compose v2"
command -v openssl >/dev/null 2>&1 || die "нужен openssl"

# ---------- 3. каталоги и файлы
info "готовим $D"
umask 077
mkdir -p "$D/data/state" "$D/backups" "$D/deploy/app"
if [ "$SRC" != "$D/deploy" ]; then
  cp -r "$SRC"/. "$D/deploy/"
fi
chmod 700 "$D/data"

existing_key=""
if [ -f "$D/.env" ]; then
  existing_key="$(grep -E '^DEPLOY_SECRET_KEY=' "$D/.env" | head -1 | cut -d= -f2- || true)"
fi
SECRET_KEY="${existing_key:-${DEPLOY_SECRET_KEY:-}}"
[ -n "$SECRET_KEY" ] || SECRET_KEY="$(openssl rand -hex 32)"

existing_svc=""
if [ -f "$D/.env" ]; then
  existing_svc="$(grep -E '^APP_SERVICE_TOKEN=' "$D/.env" | head -1 | cut -d= -f2- || true)"
fi
SVC_TOKEN="${existing_svc:-$(openssl rand -hex 24)}"       # служебный токен: панель ↔ приложение (вкладка «Юзеры»)

existing_hook=""
if [ -f "$D/.env" ]; then
  existing_hook="$(grep -E '^RELEASE_WEBHOOK_SECRET=' "$D/.env" | head -1 | cut -d= -f2- || true)"
fi
HOOK_SECRET="${existing_hook:-${RELEASE_WEBHOOK_SECRET:-$(openssl rand -hex 32)}}"   # общий секрет с CI: уведомление о новой сборке

# Токены публичной страницы статуса: отдельные для панели и приложения, только чтение.
existing_status_deploy=""
if [ -f "$D/.env" ]; then
  existing_status_deploy="$(grep -E '^STATUS_DEPLOY_TOKEN=' "$D/.env" | head -1 | cut -d= -f2- || true)"
fi
STATUS_DEPLOY_TOKEN="${existing_status_deploy:-${STATUS_DEPLOY_TOKEN:-$(openssl rand -hex 24)}}"

existing_status_app=""
if [ -f "$D/.env" ]; then
  existing_status_app="$(grep -E '^STATUS_APP_TOKEN=' "$D/.env" | head -1 | cut -d= -f2- || true)"
fi
STATUS_APP_TOKEN="${existing_status_app:-${STATUS_APP_TOKEN:-$(openssl rand -hex 24)}}"

# Бот: по умолчанию один на оба сервиса (слушает панель и пересылает вход приложению). Отдельный бот приложения — по желанию.
SHARED_BOT=1
if [ -n "${APP_TELEGRAM_BOT_TOKEN:-}" ] && [ "$APP_TELEGRAM_BOT_TOKEN" != "$TELEGRAM_BOT_TOKEN" ]; then
  SHARED_BOT=0
fi

info "пишем $D/.env (права 600)"
{
  echo "BASE_DOMAIN=$BASE_DOMAIN"
  echo "DEPLOY_SUBDOMAIN=$DEPLOY_SUBDOMAIN"
  echo "STATUS_SUBDOMAIN=$STATUS_SUBDOMAIN"
  echo "TELEGRAM_BOT_TOKEN=$TELEGRAM_BOT_TOKEN"
  echo "TELEGRAM_BOT_USERNAME=$TELEGRAM_BOT_USERNAME"
  echo "DEPLOY_ADMIN_TG_IDS=$DEPLOY_ADMIN_TG_IDS"
  echo "DEPLOY_SECRET_KEY=$SECRET_KEY"
  echo "GHCR_TOKEN=$GHCR_TOKEN"
  echo "GHCR_USER=$GHCR_USER"
  echo "GHCR_OWNER=$GHCR_OWNER"
  echo "DEPLOY_IMAGE=$DEPLOY_IMAGE"
  echo "STATUS_IMAGE=${STATUS_IMAGE:-ghcr.io/max-it-ya/sre-agent-private/status}"
  echo "GHCR_VERSION_PACKAGE=${GHCR_VERSION_PACKAGE:-sre-agent-private/backend}"
  echo "GHCR_DEPLOY_PACKAGE=${GHCR_DEPLOY_PACKAGE:-sre-agent-private/deploy-service}"
  echo "GHCR_STATUS_PACKAGE=${GHCR_STATUS_PACKAGE:-sre-agent-private/status}"
  echo "STATUS_DEPLOY_TOKEN=$STATUS_DEPLOY_TOKEN"
  echo "STATUS_APP_TOKEN=$STATUS_APP_TOKEN"
  echo "APP_PROJECT=${APP_PROJECT:-app}"
  echo "APP_COMPOSE_FILE=$D/deploy/app/docker-compose.yml"
  echo "APP_ENV_FILE=$D/app.env"
  echo "APP_SERVICES=${APP_SERVICES:-backend,frontend,postgres}"
  echo "APP_HEALTH_URL=${APP_HEALTH_URL:-http://backend:8000/health}"
  echo "APP_UPSTREAM=${APP_UPSTREAM:-frontend:8080}"
  echo "POSTGRES_SERVICE=${POSTGRES_SERVICE:-postgres}"
  echo "POSTGRES_USER=${POSTGRES_USER:-sre}"
  echo "POSTGRES_DB=${POSTGRES_DB:-sre}"
  echo "DEPLOY_HOST_DIR=$D"
  echo "APP_INTERNAL_URL=http://backend:8000"
  echo "APP_SERVICE_TOKEN=$SVC_TOKEN"
  echo "RELEASE_WEBHOOK_SECRET=$HOOK_SECRET"
  [ -z "${DEPLOY_CONFIRMATIONS:-}" ] || echo "DEPLOY_CONFIRMATIONS=$DEPLOY_CONFIRMATIONS"
  echo "TELEGRAM_SHARED_BOT=$SHARED_BOT"
  [ -z "${SMOKE_URLS:-}" ] || echo "SMOKE_URLS=$SMOKE_URLS"
  if [ "${STAND_ENABLED:-0}" = 1 ]; then       # вкладка «Стенд» в панели и сайт stend.<домен>
    echo "STAND_ENABLED=1"
    echo "STAND_SUBDOMAIN=${STAND_SUBDOMAIN:-stend}"
    echo "STAND_REPO_URL=${STAND_REPO_URL:-https://github.com/Goshaloveu/oguxkorndoc}"
    echo "STAND_REF=${STAND_REF:-main}"
    [ -z "${STAND_REPO_TOKEN:-}" ] || echo "STAND_REPO_TOKEN=$STAND_REPO_TOKEN"
    echo "STAND_AUTH_USER=${STAND_AUTH_USER:-stand}"
  fi
} > "$D/.env.new"
mv "$D/.env.new" "$D/.env"
chmod 600 "$D/.env"

if [ ! -f "$D/app.env" ]; then
  info "создаём $D/app.env с новыми секретами (потом правится в панели, раздел «Окружение»)"
  {
    echo "POSTGRES_USER=${POSTGRES_USER:-sre}"
    echo "POSTGRES_DB=${POSTGRES_DB:-sre}"
    echo "POSTGRES_PASSWORD=$(openssl rand -hex 24)"
    echo "BASE_DOMAIN=$BASE_DOMAIN"
    echo "SECRETS_ENCRYPTION_KEY=$(openssl rand -hex 32)"
    echo "CONFIRM_HMAC_SECRET=$(openssl rand -hex 32)"
    echo "YANDEX_API_KEY="
    echo "YANDEX_FOLDER_ID="
  } > "$D/app.env"
  chmod 600 "$D/app.env"
fi
# Ключи, без которых приложение не работает (добавляются и в уже существующий app.env, ничего не затирая)
ensure_kv "$D/app.env" APP_SERVICE_TOKEN "$SVC_TOKEN"
ensure_kv "$D/app.env" STATUS_APP_TOKEN "$STATUS_APP_TOKEN"
ensure_kv "$D/app.env" BOOTSTRAP_ADMIN_TG_IDS "$DEPLOY_ADMIN_TG_IDS"
if [ "$SHARED_BOT" = 1 ]; then
  # общий бот: приложение отправляет сообщения тем же токеном, но Telegram не слушает: обновления пересылает панель
  ensure_kv "$D/app.env" TELEGRAM_BOT_TOKEN "$TELEGRAM_BOT_TOKEN"
  ensure_kv "$D/app.env" TELEGRAM_BOT_USERNAME "$TELEGRAM_BOT_USERNAME"
  ensure_kv "$D/app.env" TELEGRAM_POLLING "0"
else
  ensure_kv "$D/app.env" TELEGRAM_BOT_TOKEN "$APP_TELEGRAM_BOT_TOKEN"
  ensure_kv "$D/app.env" TELEGRAM_BOT_USERNAME "${APP_TELEGRAM_BOT_USERNAME:-}"
fi

printf 'DEPLOY_TAG=%s\n' "$TAG" > "$D/data/state/deploy.env"

# ---------- 4. сеть, вход в реестр, DNS
docker network inspect sre_edge >/dev/null 2>&1 || docker network create sre_edge >/dev/null
info "входим в ghcr.io"
printf '%s' "$GHCR_TOKEN" | docker login ghcr.io -u "$GHCR_USER" --password-stdin >/dev/null

for h in "$BASE_DOMAIN" "$DEPLOY_SUBDOMAIN.$BASE_DOMAIN" "$STATUS_SUBDOMAIN.$BASE_DOMAIN"; do
  getent hosts "$h" >/dev/null 2>&1 || warn "DNS: $h пока не резолвится. Создайте A-запись на IP этого сервера, иначе TLS-сертификат не выдадут"
done

# ---------- 4b. стенд Гоши (только при STAND_ENABLED=1)
mkdir -p "$D/deploy/caddy.d"
if [ "${STAND_ENABLED:-0}" = 1 ]; then
  [[ "${STAND_SUBDOMAIN:-stend}" =~ ^[a-z0-9_-]+$ ]] || die "STAND_SUBDOMAIN: строчные буквы, цифры, - и _"
  info "готовим стенд: override-файл, пароль на входе, каталог $D/stand"
  mkdir -p "$D/deploy/stand" "$D/stand"
  OVR="$SRC/../profiles/oguxkorndoc.override.compose.yml"
  [ -f "$OVR" ] || OVR="$D/deploy/stand/oguxkorndoc.override.compose.yml"
  [ -f "$OVR" ] || die "нет profiles/oguxkorndoc.override.compose.yml: запускайте bootstrap.sh из полного клона репозитория"
  [ "$OVR" -ef "$D/deploy/stand/oguxkorndoc.override.compose.yml" ] || cp "$OVR" "$D/deploy/stand/oguxkorndoc.override.compose.yml"
  SRE_DIR="$D" "$SRC/stand-password.sh"
  getent hosts "${STAND_SUBDOMAIN:-stend}.$BASE_DOMAIN" >/dev/null 2>&1 || warn "DNS: ${STAND_SUBDOMAIN:-stend}.$BASE_DOMAIN не резолвится. Создайте A-запись на IP сервера"
fi

# ---------- 5. Caddy и сервис деплоя
EDGE=(docker compose -p edge -f "$D/deploy/docker-compose.yml" --env-file "$D/.env" --env-file "$D/data/state/deploy.env")
info "запускаем Caddy, сервис деплоя и страницу статуса ($DEPLOY_IMAGE:$TAG)"
"${EDGE[@]}" up -d --pull always

# up -d не перечитывает смонтированный Caddyfile: контейнер пересоздаётся, только если поменялось его описание
# в compose. Без reload правки сайтов (например, поддомена статуса) на сервере не появятся, хотя файл уже новый.
info "перечитываем конфиг Caddy"
"${EDGE[@]}" exec -T caddy caddy reload --config /etc/caddy/Caddyfile || "${EDGE[@]}" restart caddy

info "ждём готовности сервиса деплоя"
cid="$("${EDGE[@]}" ps -q deploy-service)"
healthy=0
for _ in $(seq 1 60); do
  st="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$cid" 2>/dev/null || true)"
  if [ "$st" = "healthy" ]; then healthy=1; break; fi
  sleep 2
done
if [ "$healthy" != 1 ]; then
  "${EDGE[@]}" logs --tail 40 deploy-service || true
  die "сервис деплоя не стал healthy за 2 минуты (логи выше)"
fi

# ---------- 6. первое приложение
if [ "$SKIP_APP" = 1 ]; then
  info "приложение пропущено (--skip-app): выкатите его из панели"
else
  APP_IMAGE="ghcr.io/max-it-ya/sre-agent-private/backend:$TAG"
  if docker manifest inspect "$APP_IMAGE" >/dev/null 2>&1; then
    info "первая выкладка приложения, версия $TAG"
    printf 'APP_TAG=%s\n' "$TAG" > "$D/data/state/app.env"
    APP=(docker compose -p "${APP_PROJECT:-app}" -f "$D/deploy/app/docker-compose.yml" --env-file "$D/data/state/app.env" --env-file "$D/app.env")
    "${APP[@]}" pull
    "${APP[@]}" up -d
    "${APP[@]}" ps
  else
    warn "образ $APP_IMAGE не найден (приложение ещё не опубликовано или тег другой). Приложение выкатите из панели, когда образы появятся"
  fi
fi

cat <<EOF

Готово.
  Сервис деплоя: https://$DEPLOY_SUBDOMAIN.$BASE_DOMAIN
  Приложение:    https://$BASE_DOMAIN
  Страница статуса: https://$STATUS_SUBDOMAIN.$BASE_DOMAIN  (публичная, без входа)
  Новая сборка:  в GitHub добавьте секрет RELEASE_WEBHOOK_SECRET (значение: sudo grep RELEASE_WEBHOOK_SECRET $D/.env)
                 и переменную DEPLOY_PANEL_URL=https://${DEPLOY_SUBDOMAIN:-diploy}.$BASE_DOMAIN: после слияния в main панель сама предложит выкатить
$( [ "${STAND_ENABLED:-0}" = 1 ] && echo "  Стенд:         https://${STAND_SUBDOMAIN:-stend}.$BASE_DOMAIN  (пароль выдан выше; запуск стенда: панель, вкладка «Стенд»)" )
  Вход: откройте сервис деплоя, нажмите «Открыть в Telegram» и выберите в боте код с экрана.
  Админы: $DEPLOY_ADMIN_TG_IDS
  Файлы: $D/.env, $D/app.env (права 600), журнал обновлений: $D/data/state/self-update.log
EOF

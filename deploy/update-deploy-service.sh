#!/bin/sh
# Обновление самого сервиса деплоя до тега $1: предпроверка нового образа рядом, затем пересоздание контейнера.
# Если предпроверка не пройдена, ничего не меняется и старая версия продолжает работать.
# Запускается контейнером-помощником из панели (раздел «Выкладка») или вручную по SSH:
#   sudo sh /opt/sre/deploy/update-deploy-service.sh v0.2.0
# Каталог установки задаёт SRE_DIR (по умолчанию /opt/sre); внутри помощника он смонтирован по тому же пути, что и на хосте.
set -eu

TAG="${1:-}"
D="${SRE_DIR:-/opt/sre}"
LOG="$D/data/state/self-update.log"

mkdir -p "$D/data/state"
log() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" | tee -a "$LOG"; }

case "$TAG" in
  "" | *[!A-Za-z0-9_.-]*) echo "использование: update-deploy-service.sh <тег>  (буквы, цифры, . _ -)" >&2; exit 2 ;;
esac

set -a
# shellcheck disable=SC1091
. "$D/.env"
set +a

IMAGE="${DEPLOY_IMAGE:-ghcr.io/max-it-ya/sre-agent-private/deploy-service}:$TAG"
NET="${DEPLOY_NETWORK:-sre_edge}"
COMPOSE="docker compose -p edge -f $D/deploy/docker-compose.yml --env-file $D/.env --env-file $D/data/state/deploy.env"

if [ -n "${GHCR_TOKEN:-}" ]; then
  printf '%s' "$GHCR_TOKEN" | docker login ghcr.io -u "${GHCR_USER:-max-it-ya}" --password-stdin >/dev/null
fi

log "загружаем $IMAGE"
docker pull "$IMAGE" >/dev/null

log "предпроверка: запускаем новый образ рядом (без доступа к данным и боту)"
docker rm -f deploy-service-next >/dev/null 2>&1 || true
docker run -d --name deploy-service-next --network "$NET" --env-file "$D/.env" \
  -e DEPLOY_PREFLIGHT=1 -e DEPLOY_DATA_DIR=/tmp/preflight "$IMAGE" >/dev/null

ok=0
i=0
while [ "$i" -lt 30 ]; do
  if docker exec deploy-service-next python -c \
    "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3).status == 200 else 1)" \
    >/dev/null 2>&1; then
    ok=1
    break
  fi
  i=$((i + 1))
  sleep 2
done
docker rm -f deploy-service-next >/dev/null 2>&1 || true

if [ "$ok" != 1 ]; then
  log "предпроверка не пройдена: обновление отменено, прежняя версия продолжает работать"
  exit 1
fi

log "предпроверка пройдена, пересоздаём сервис деплоя"
printf 'DEPLOY_TAG=%s\n' "$TAG" > "$D/data/state/deploy.env"
$COMPOSE up -d --no-deps deploy-service
log "готово: сервис деплоя обновлён до $TAG"

#!/bin/sh
# Обновление публичной страницы статуса до тега $1: предпроверка нового образа рядом, затем пересоздание контейнера.
# Запускается контейнером-помощником из панели (раздел «Выкладка») или вручную по SSH:
#   sudo sh /opt/sre/deploy/update-status-service.sh v0.2.0
set -eu

TAG="${1:-}"
D="${SRE_DIR:-/opt/sre}"
LOG="$D/data/state/status-update.log"

mkdir -p "$D/data/state"
log() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" | tee -a "$LOG"; }

case "$TAG" in
  "" | *[!A-Za-z0-9_.-]*) echo "использование: update-status-service.sh <тег>  (буквы, цифры, . _ -)" >&2; exit 2 ;;
esac

set -a
# shellcheck disable=SC1091
. "$D/.env"
set +a

IMAGE="${STATUS_IMAGE:-ghcr.io/max-it-ya/sre-agent-private/status}:$TAG"
NET="${DEPLOY_NETWORK:-sre_edge}"
[ -f "$D/data/state/status.env" ] || printf 'STATUS_TAG=%s\n' "latest" > "$D/data/state/status.env"
COMPOSE="docker compose -p edge -f $D/deploy/docker-compose.yml --env-file $D/.env --env-file $D/data/state/status.env"

if [ -n "${GHCR_TOKEN:-}" ]; then
  printf '%s' "$GHCR_TOKEN" | docker login ghcr.io -u "${GHCR_USER:-max-it-ya}" --password-stdin >/dev/null
fi

log "загружаем $IMAGE"
docker pull "$IMAGE" >/dev/null

log "предпроверка: запускаем новый образ рядом (с временной базой, без боевой истории)"
docker rm -f status-next >/dev/null 2>&1 || true
docker run -d --name status-next --network "$NET" --env-file "$D/.env" \
  -e STATUS_PREFLIGHT=1 -e STATUS_DB_PATH=/tmp/status.db "$IMAGE" >/dev/null

ok=0
i=0
while [ "$i" -lt 30 ]; do
  if docker exec status-next python -c \
    "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3).status == 200 else 1)" \
    >/dev/null 2>&1; then
    ok=1
    break
  fi
  i=$((i + 1))
  sleep 2
done
docker rm -f status-next >/dev/null 2>&1 || true

if [ "$ok" != 1 ]; then
  log "предпроверка не пройдена: обновление отменено, прежняя страница продолжает работать"
  exit 1
fi

log "предпроверка пройдена, пересоздаём страницу статуса"
printf 'STATUS_TAG=%s\n' "$TAG" > "$D/data/state/status.env"
$COMPOSE up -d --no-deps status
# Caddyfile монтируется файлом: правки маршрута /status не применятся без reload.
log "перечитываем конфиг Caddy"
$COMPOSE exec -T caddy caddy reload --config /etc/caddy/Caddyfile \
  || log "Caddy не перечитал конфиг: перезапустите вручную: docker compose -p edge restart caddy"
log "готово: страница статуса обновлена до $TAG"

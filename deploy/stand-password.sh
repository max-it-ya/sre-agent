#!/usr/bin/env bash
# Пароль на входе в стенд Гоши (https://stend.<домен>): basic-авторизация в Caddy.
#   sudo ./deploy/stand-password.sh            создать пароль, если его ещё нет (иначе ничего не менять)
#   sudo ./deploy/stand-password.sh --rotate   выпустить новый пароль (старый перестаёт работать)
#   sudo ./deploy/stand-password.sh --off      убрать пароль на входе (останется только вход в само приложение стенда)
# Пароль печатается один раз и нигде не хранится: в Caddy лежит только bcrypt-хеш.
set -euo pipefail

D="${SRE_DIR:-/opt/sre}"
ROTATE=0; OFF=0
[ "${1:-}" = "--rotate" ] && ROTATE=1
[ "${1:-}" = "--off" ] && OFF=1
die() { echo "ОШИБКА: $*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "запустите от root"
[ -f "$D/.env" ] || die "нет $D/.env: сначала bootstrap.sh"
BASE_DOMAIN="$(grep -E '^BASE_DOMAIN=' "$D/.env" | head -1 | cut -d= -f2-)"
SUB="$(grep -E '^STAND_SUBDOMAIN=' "$D/.env" | head -1 | cut -d= -f2- || true)"; SUB="${SUB:-stend}"
USER_NAME="$(grep -E '^STAND_AUTH_USER=' "$D/.env" | head -1 | cut -d= -f2- || true)"; USER_NAME="${USER_NAME:-stand}"
[[ "$BASE_DOMAIN" =~ ^[a-z0-9.-]+$ && "$SUB" =~ ^[a-z0-9_-]+$ && "$USER_NAME" =~ ^[A-Za-z0-9_.-]+$ ]] || die "недопустимые значения в $D/.env"

SNIP="$D/deploy/caddy.d/stand.caddy"
mkdir -p "$D/deploy/caddy.d"
if [ -f "$SNIP" ] && [ "$ROTATE" = 0 ] && [ "$OFF" = 0 ]; then
  echo "Пароль уже создан. Новый: sudo ./deploy/stand-password.sh --rotate"
  exit 0
fi

HEAD="$SUB.$BASE_DOMAIN {
	encode zstd gzip
	header {
		Strict-Transport-Security \"max-age=31536000\"
		X-Content-Type-Options \"nosniff\"
		Referrer-Policy \"no-referrer\"
		-Server
	}"
umask 077
if [ "$OFF" = 1 ]; then
  printf '%s\n\treverse_proxy stand-nginx:80\n}\n' "$HEAD" > "$SNIP.new"
else
  PASS="$(openssl rand -base64 24 | tr -d '/+=\n' | cut -c1-20)"
  HASH="$(docker run --rm caddy:2.8-alpine caddy hash-password --plaintext "$PASS")"
  printf '%s\n\tbasic_auth {\n\t\t%s %s\n\t}\n\treverse_proxy stand-nginx:80\n}\n' "$HEAD" "$USER_NAME" "$HASH" > "$SNIP.new"
fi
chmod 644 "$SNIP.new"        # читает Caddy в контейнере; в файле только хеш
mv "$SNIP.new" "$SNIP"

# применить без простоя, если Caddy уже запущен
if docker ps --format '{{.Names}}' | grep -qx 'edge-caddy-1'; then
  docker exec edge-caddy-1 caddy reload --config /etc/caddy/Caddyfile >/dev/null 2>&1 || echo "ВНИМАНИЕ: Caddy не перечитал конфиг, перезапустите: docker restart edge-caddy-1" >&2
fi

echo "Стенд: https://$SUB.$BASE_DOMAIN"
if [ "$OFF" = 1 ]; then
  echo "Пароль на входе убран: доступ только через вход в приложение стенда. Вернуть: sudo ./deploy/stand-password.sh --rotate"
else
  echo "Логин:  $USER_NAME"
  echo "Пароль: $PASS   (показан один раз, сохраните в менеджере паролей)"
fi

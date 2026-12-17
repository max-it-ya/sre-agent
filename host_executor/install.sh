#!/usr/bin/env bash
# Установка host_executor на хост (от root): ./host_executor/install.sh [каталог клона, по умолчанию — текущий репозиторий]
# Код копируется в /opt/sre/src (юнит закрывает /root через ProtectHome). После обновления клона запустите скрипт ещё раз.
# Нужен /opt/sre/host_executor.env с CONFIRM_HMAC_SECRET (см. комментарии в sre-host-executor.service).
set -euo pipefail
REPO="$(cd "${1:-$(dirname "$0")/..}" && pwd)"
[ -f "$REPO/host_executor/server.py" ] || { echo "не найден $REPO/host_executor/server.py" >&2; exit 1; }
[ -f /opt/sre/host_executor.env ] || { echo "нет /opt/sre/host_executor.env" >&2; exit 1; }
mkdir -p /opt/sre /var/lib/sre
[ -L /opt/sre/src ] && rm -f /opt/sre/src          # старая ссылка на клон
rm -rf /opt/sre/src/backend /opt/sre/src/host_executor
mkdir -p /opt/sre/src/backend
cp -a "$REPO/backend/app" /opt/sre/src/backend/app
cp -a "$REPO/host_executor" /opt/sre/src/host_executor
find /opt/sre/src -name __pycache__ -type d -prune -exec rm -rf {} +
install -m 644 "$REPO/host_executor/sre-host-executor.service" /etc/systemd/system/sre-host-executor.service
systemctl daemon-reload
systemctl enable sre-host-executor
systemctl reset-failed sre-host-executor 2>/dev/null || true
systemctl restart sre-host-executor
sleep 1
systemctl is-active sre-host-executor && ls -l /run/sre/host_executor.sock

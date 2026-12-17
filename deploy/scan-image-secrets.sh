#!/usr/bin/env bash
# Проверка Docker-архива на секреты: gitleaks по слоям образа.
# Запускается из корня репозитория: bash deploy/scan-image-secrets.sh IMAGE.tar
set -euo pipefail

archive="${1:?usage: scan-image-secrets.sh IMAGE_ARCHIVE.tar}"
if [[ ! -f "$archive" ]]; then
  echo "Docker archive not found: $archive" >&2
  exit 2
fi

# Pin both the gitleaks release and the linux/amd64 image digest used by GitHub-hosted runners.
scanner='ghcr.io/gitleaks/gitleaks:v8.30.1@sha256:b109bc5f8f76a38196a3e413704fc5b9e3c32360bce4e4b603bd6f45b3721dbb'
archive="$(realpath "$archive")"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

echo "Проверка Docker-архива gitleaks (слои образа): $archive"
# Отчёт пишем без --redact: нужно сравнить найденное с разрешённым значением,
# сам отчёт остаётся во временном каталоге и в логи не попадает.
set +e
docker run --rm --network none \
  -v "$archive:/image.tar:ro" \
  -v "$work:/out" \
  "$scanner" dir --report-format json --report-path /out/leaks.json \
  --max-archive-depth 2 /image.tar >/dev/null 2>&1
status=$?
set -e

if [ "$status" -eq 0 ]; then
  echo "no leaks found"
  exit 0
fi

# Разрешено одно публичное значение: GPG-ключ подписи релизов python из ENV базы
# python:3.12-slim. Он виден на Docker Hub и секретом не является. Если базовый
# тег обновится и ключ изменится, добавьте новое значение в ALLOWED.
python3 - "$work/leaks.json" <<'PY'
import json
import sys

ALLOWED = {"7169605F62C751356D054A26A821E680E5FA6305"}
try:
    findings = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    print("gitleaks: не удалось прочитать отчёт", file=sys.stderr)
    sys.exit(1)

bad = [f for f in findings if f.get("Secret", "") not in ALLOWED]
for f in bad:
    secret = f.get("Secret", "") or ""
    masked = f"{secret[:4]}***" if len(secret) > 8 else "***"
    print(f"{f.get('RuleID', '?')} {f.get('File', '?')}: {masked}")
sys.exit(1 if bad else 0)
PY

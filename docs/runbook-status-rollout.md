# Runbook: выкладка публичной страницы статуса

Когда нужен: `https://<STATUS_SUBDOMAIN>.<BASE_DOMAIN>` (по умолчанию `status.<домен>`) не открывается —
отдаёт вход в приложение, ошибку TLS или 502. Решения — [ADR-027](adr/027-status-page.md),
[ADR-028](adr/028-edge-files-with-panel.md), обзор — [`status/README.md`](../status/README.md).

## Как это устроено и что было сломано

Страница статуса — **отдельный контейнер `status` и отдельный сайт в Caddy**, это часть edge-стека
(`deploy/docker-compose.yml`, `deploy/Caddyfile`, проект `edge`). Edge-файлы — не только код панели:
Caddyfile и compose.

Раньше свежие edge-файлы на сервер попадали **только через `bootstrap.sh`** (он копирует `deploy/` в
`/opt/sre/deploy`): ни `git pull`, ни выкладка приложения, ни кнопка `update_status` их не трогали. Поэтому
сервер мог сутками держать старый `Caddyfile`, Caddy не выпускал сертификат для поддомена
(`ERR_SSL_PROTOCOL_ERROR`), контейнера `status` не было, а кнопка обновления страницы статуса не могла его
создать — `docker compose up -d status` не находил сервис в старом compose.

**Теперь (ADR-028) свежие edge-файлы едут в образе панели** (`/app/edge`), и панель умеет их разложить:

- **«Выкладка» → «Edge-стек (Caddy и страница статуса)» → «Обновить edge»** (`update_edge`): раскладывает
  Caddyfile и compose в `/opt/sre/deploy`, поднимает `caddy` и `status`, перечитывает конфиг.
- **«Выкладка» → «Публичная страница статуса» → тег** (`update_status`): сначала делает то же самое, потом
  меняет образ страницы. Кнопка работает и без первичного `bootstrap.sh`.

`Caddyfile` монтируется в контейнер **файлом**, поэтому после обновления обязателен `caddy reload`;
`update_edge` и `update_status` делают его сами.

## Быстрая починка из панели

1. «Выкладка» → «Сервис деплоя» → обновите панель до свежей версии: в ней лежат актуальные edge-файлы.
2. «Выкладка» → «Edge-стек» → **«Обновить edge»**.
3. Проверьте результат: `curl -s https://$STATUS_SUBDOMAIN.$BASE_DOMAIN/api/summary | head -c 80` — ждём JSON.

## Проверка одним взглядом

```bash
curl -s https://$STATUS_SUBDOMAIN.$BASE_DOMAIN/api/summary | head -c 80   # ждём JSON
```

| Что видно | Значит |
|---|---|
| `{"overall": ...}` | всё применилось |
| `TLS alert internal error` или ошибка сертификата | в Caddy нет сайта для поддомена: обновите edge (кнопкой или скриптом); проверьте DNS (`getent hosts $STATUS_SUBDOMAIN.$BASE_DOMAIN`) |
| `<!doctype html>` с `<title>Дежурный SRE-агент` | поддомен попал в приложение: в Caddy нет отдельного сайта статуса |
| `<!doctype html>` с `<title>Сервис деплоя` | запрос попал в панель: проверьте имя поддомена |
| 502 | сайт есть, но контейнер `status` не поднялся: `docker compose -p edge ... logs status` |

## Если панель старая или недоступна — руками

На машине с репозиторием — скопировать свежий `deploy/`:

```bash
scp -r deploy root@SERVER_IP:/root/deploy
```

На сервере — запустить обновлённый `bootstrap.sh`. Он заново скопирует `deploy/` в `/opt/sre/deploy`, добавит
недостающие переменные (`STATUS_SUBDOMAIN` и токены `STATUS_DEPLOY_TOKEN`, `STATUS_APP_TOKEN` в `/opt/sre/.env`,
`STATUS_APP_TOKEN` — в `/opt/sre/app.env`), поднимет edge-стек `--pull always` и перечитает конфиг Caddy:

```bash
cd /root
sudo ./deploy/bootstrap.sh --env ./bootstrap.env --skip-app
```

Уже существующие секреты повторным запуском не меняются. `--skip-app` — чтобы не трогать приложение из скрипта.

> Если на сервере всё-таки клон репозитория, вместо `scp` сделайте `git pull` и запустите
> `sudo ./deploy/bootstrap.sh --env ./bootstrap.env --skip-app` из корня клона.

Если обновляете edge вручную, без `bootstrap.sh`, шаги такие:

```bash
docker compose -p edge -f /opt/sre/deploy/docker-compose.yml \
  --env-file /opt/sre/.env --env-file /opt/sre/data/state/deploy.env up -d --pull always
docker compose -p edge -f /opt/sre/deploy/docker-compose.yml \
  --env-file /opt/sre/.env --env-file /opt/sre/data/state/deploy.env \
  exec caddy caddy reload --config /etc/caddy/Caddyfile
```

DNS: подойдёт wildcard `*.<домен>`; если его нет — заведите A-запись для `$STATUS_SUBDOMAIN.$BASE_DOMAIN`.
Сертификат Caddy получит сам после появления сайта.

## Обновить приложение (в нём `/internal/readiness`)

Без этого «База знаний» будет недоступна. Выкладка — из панели (вкладка «Выкладка») или:

```bash
docker compose -p app -f /opt/sre/deploy/app/docker-compose.yml \
  --env-file /opt/sre/data/state/app.env --env-file /opt/sre/app.env up -d --pull always
```

Панель при выкладке пересоздаёт `backend`, поэтому новый `STATUS_APP_TOKEN` из `app.env` подхватится.
Панель (`deploy-service`) тоже нужно обновить, иначе не будет `/internal/status` и вкладки
«Публичная страница статуса».

## Обновить образ самой страницы статуса

Панель, вкладка «Выкладка» → «Публичная страница статуса», или вручную:

```bash
sudo sh /opt/sre/deploy/update-status-service.sh <тег>   # предпроверка образа + пересоздание + reload Caddy
```

Если `STATUS_TAG` в `data/state/status.env` закреплён на старом теге, простой `up -d` новый образ не подтянет —
используйте этот скрипт или панель. Он обновляет **образ**, а не edge-файлы: если сервер долго не обновлялся,
сначала нажмите «Обновить edge» в панели (или прогоните `bootstrap.sh`).

## Финальная проверка

```bash
curl -sI https://$STATUS_SUBDOMAIN.$BASE_DOMAIN | head -1                 # HTTP/2 200
curl -s  https://$STATUS_SUBDOMAIN.$BASE_DOMAIN/api/summary | head -c 80  # JSON
curl -s  https://$STATUS_SUBDOMAIN.$BASE_DOMAIN/api/incidents | head -c 80
docker compose -p edge -f /opt/sre/deploy/docker-compose.yml \
  --env-file /opt/sre/.env --env-file /opt/sre/data/state/deploy.env ps   # status: running (healthy)
```

## Откат

Остановить страницу, не трогая остальное: `docker compose -p edge ... stop status`. Убрать сайт из Caddy —
вернуть прежний `deploy/Caddyfile` и перезапустить Caddy (`docker compose -p edge ... restart caddy`).
Приложение и панель от страницы статуса не зависят.

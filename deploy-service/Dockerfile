# Образ сервиса деплоя: интерфейс (Vite) + API (FastAPI) + docker CLI с плагином compose.
# Контекст сборки — корень репозитория: образ везёт и файлы edge-стека (deploy/), которые панель
# раскладывает в /opt/sre/deploy (см. docs/adr/028-edge-files-with-panel.md):
#   docker build -f deploy-service/Dockerfile -t deploy-service .
FROM node:22-alpine AS ui
WORKDIR /ui
COPY deploy-service/ui/package.json deploy-service/ui/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY deploy-service/ui/ ./
RUN npm run build

FROM docker:27-cli AS dockercli

FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY --from=dockercli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=dockercli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose
COPY deploy-service/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY deploy-service/deploy_service/ ./deploy_service/
COPY --from=ui /ui/dist ./ui/dist
# Файлы edge-стека в образе: панель раскладывает их в /opt/sre/deploy и поднимает Caddy/страницу статуса
# без ручного bootstrap, который раньше был единственным источником свежего Caddyfile.
COPY deploy/ /app/edge/
ENV DEPLOY_UI_DIR=/app/ui/dist DEPLOY_DATA_DIR=/data DEPLOY_EDGE_SRC=/app/edge
EXPOSE 8080
# Сервис привилегирован по замыслу (docker.sock), поэтому ограничен кодом: только проект приложения и белый список операций.
CMD ["uvicorn", "deploy_service.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080"]

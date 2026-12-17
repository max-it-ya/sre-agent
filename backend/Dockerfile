# Образ бэкенда. Контекст сборки — корень репозитория:  docker build -f backend/Dockerfile -t backend .
FROM docker:27-cli AS dockercli

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv
# systemd — только ради journalctl (коннектор journald читает журнал хоста). kubernetes-client — ради kubectl (коннектор kubernetes).
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends systemd kubernetes-client \
 && rm -rf /var/lib/apt/lists/*
COPY --from=dockercli /usr/local/bin/docker /usr/local/bin/docker
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/ ./backend/
COPY connectors/ ./connectors/
COPY host_executor/ ./host_executor/
COPY mcp_server/ ./mcp_server/
COPY rag/runbooks/generic/ ./rag/builtin/
WORKDIR /srv/backend
ENV PYTHONPATH=/srv/backend:/srv SRE_WORK_DIR=/var/lib/sre
EXPOSE 8000
# Миграции выполняются при старте: alembic upgrade head (идемпотентно), затем сервер.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000"]

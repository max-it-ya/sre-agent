# ADR-003: Бэкенд и хранилища
**Решение.** Python 3.12, FastAPI, SQLAlchemy+Alembic, Postgres 16 с `pgvector` для RAG; фоновые задачи на `asyncio`.
**Альтернативы.** Qdrant, Celery+Redis (лишние сервисы при 8 ГБ RAM); Vector Store API платформы (привязка к провайдеру).
**Последствия.** Индекс RAG пересобираем скриптом; при росте корпуса можно вынести в Qdrant за интерфейсом `VectorStore`.

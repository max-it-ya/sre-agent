"""Схема БД (SQLAlchemy Core). Миграции — Alembic. RAG-индекс — pgvector в том же Postgres."""
from __future__ import annotations

import os

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy import Column, ForeignKey, Index, Integer, MetaData, Table, Text
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()
EMBED_DIM = int(os.environ.get("EMBED_DIM", "384"))
TS = sa.DateTime(timezone=True)
NOW = sa.func.now()


def normalize_url(url: str) -> str:
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    return url


def make_engine(url: str) -> sa.Engine:
    return sa.create_engine(normalize_url(url), pool_pre_ping=True, pool_size=5, max_overflow=5)


users = Table("users", metadata,
    Column("tg_id", sa.BigInteger, primary_key=True), Column("name", Text, nullable=False, server_default=""),
    Column("role", Text, nullable=False), Column("expires_at", TS), Column("invited_by", sa.BigInteger),
    Column("created_at", TS, nullable=False, server_default=NOW), Column("link_id", Text),
    sa.CheckConstraint("role in ('admin','user','guest')", name="users_role_chk"))

# Открытая гостевая ссылка (ADR-061): в базе только хеш токена; посетители — строки users с link_id и отрицательным tg_id.
guest_links = Table("guest_links", metadata,
    Column("id", Text, primary_key=True), Column("token_hash", Text, nullable=False, index=True), Column("status", Text, nullable=False),
    Column("created_by", sa.BigInteger), Column("created_at", TS, nullable=False, server_default=NOW), Column("closed_at", TS))

login_attempts = Table("login_attempts", metadata,
    Column("id", Text, primary_key=True), Column("token_hash", Text, nullable=False, index=True), Column("code", Text, nullable=False),
    Column("status", Text, nullable=False), Column("tg_id", sa.BigInteger), Column("created", TS, nullable=False, server_default=NOW),
    Column("expires", TS, nullable=False))

sessions = Table("sessions", metadata,
    Column("hash", Text, primary_key=True), Column("tg_id", sa.BigInteger, ForeignKey("users.tg_id", ondelete="CASCADE"), nullable=False),
    Column("expires", TS, nullable=False))

confirm_requests = Table("confirm_requests", metadata,
    Column("id", Text, primary_key=True), Column("action", Text, nullable=False), Column("params", JSONB, nullable=False),
    Column("summary", Text, nullable=False), Column("requester", sa.BigInteger), Column("status", Text, nullable=False),
    Column("required", Integer, nullable=False), Column("created", TS, nullable=False, server_default=NOW),
    Column("expires", TS, nullable=False), Column("result", Text, nullable=False, server_default=""), Column("finished", TS),
    Column("conversation_id", Text))

confirm_signatures = Table("confirm_signatures", metadata,
    Column("request_id", Text, ForeignKey("confirm_requests.id", ondelete="CASCADE"), primary_key=True),
    Column("tg_id", sa.BigInteger, primary_key=True), Column("role", Text, nullable=False),
    Column("signed_at", TS, nullable=False, server_default=NOW))

confirm_tokens = Table("confirm_tokens", metadata,
    Column("request_id", Text, ForeignKey("confirm_requests.id", ondelete="CASCADE"), primary_key=True),
    Column("expires", TS, nullable=False), Column("used", sa.Boolean, nullable=False, server_default=sa.false()))

audit_log = Table("audit_log", metadata,
    Column("id", sa.BigInteger, primary_key=True, autoincrement=True), Column("ts", TS, nullable=False, server_default=NOW),
    Column("kind", Text, nullable=False), Column("name", Text, nullable=False), Column("status", Text, nullable=False),
    Column("actor", sa.BigInteger), Column("request_id", Text), Column("duration_ms", Integer),
    Column("tokens_in", Integer), Column("tokens_out", Integer), Column("cost", sa.Numeric(12, 4)), Column("detail", JSONB))
Index("audit_ts_idx", audit_log.c.ts)

memory = Table("memory", metadata,
    Column("id", sa.BigInteger, primary_key=True, autoincrement=True), Column("scope", Text, nullable=False),
    Column("owner", sa.BigInteger), Column("kind", Text, nullable=False), Column("text", Text, nullable=False),
    Column("author", sa.BigInteger), Column("version", Integer, nullable=False, server_default="1"),
    Column("ttl_days", Integer, server_default="30"),  # NULL — бессрочно (ADR-058)
    sa.CheckConstraint("ttl_days BETWEEN 1 AND 365", name="memory_ttl_days_chk"),
    Column("created_at", TS, nullable=False, server_default=NOW), Column("updated_at", TS, nullable=False, server_default=NOW),
    sa.CheckConstraint("scope in ('user','shared')", name="memory_scope_chk"))

conversations = Table("conversations", metadata,
    Column("id", Text, primary_key=True), Column("owner", sa.BigInteger, ForeignKey("users.tg_id"), nullable=False),
    Column("title", Text, nullable=False, server_default="Новый диалог"), Column("created_at", TS, nullable=False, server_default=NOW),
    Column("updated_at", TS, nullable=False, server_default=NOW), Column("pinned", sa.Boolean, nullable=False, server_default=sa.false()),
    Column("archived", sa.Boolean, nullable=False, server_default=sa.false()), Column("deleted_at", TS),
    Column("incident_id", Text, index=True),                                                       # чат инцидента (ADR-039): общий диалог, в личном списке не виден
    Column("purged", sa.Boolean, nullable=False, server_default=sa.false()),                      # сообщения удалены, расход сохранён
    Column("purged_cost", sa.Numeric(12, 4), nullable=False, server_default="0"), Column("purged_tokens", Integer, nullable=False, server_default="0"))

Index("conversations_incident_uq", conversations.c.incident_id, unique=True, postgresql_where=conversations.c.incident_id.is_not(None))      # один диалог на инцидент

messages = Table("messages", metadata,
    Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
    Column("conversation_id", Text, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("role", Text, nullable=False), Column("content", Text, nullable=False), Column("sources", JSONB),
    Column("tokens_in", Integer, server_default="0"), Column("tokens_out", Integer, server_default="0"),
    Column("cost", sa.Numeric(12, 4), server_default="0"), Column("created_at", TS, nullable=False, server_default=NOW),
    Column("meta", JSONB))                       # трасса действий агента (assistant) или исход заявки (event); ADR-037

investigations = Table("investigations", metadata,
    Column("id", Text, primary_key=True), Column("conversation_id", Text), Column("owner", sa.BigInteger),
    Column("status", Text, nullable=False), Column("report", JSONB), Column("investigation_md", Text, nullable=False, server_default=""),
    Column("tokens", Integer, server_default="0"), Column("cost", sa.Numeric(12, 4), server_default="0"),
    Column("created_at", TS, nullable=False, server_default=NOW))

connectors = Table("connectors", metadata,
    Column("id", Text, primary_key=True), Column("kind", Text, nullable=False), Column("settings", JSONB, nullable=False, server_default="{}"),
    Column("secrets_enc", JSONB, nullable=False, server_default="{}"), Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
    Column("connector", Text, nullable=False, server_default=""), Column("status", Text, nullable=False, server_default="active"),   # active | pending
    Column("staged", JSONB), Column("created_by", sa.BigInteger), Column("created_at", TS, nullable=False, server_default=NOW))

policy_history = Table("policy_history", metadata,
    Column("id", sa.BigInteger, primary_key=True, autoincrement=True), Column("ts", TS, nullable=False, server_default=NOW),
    Column("author", sa.BigInteger), Column("note", Text, nullable=False, server_default=""), Column("data", JSONB, nullable=False))

projects = Table("projects", metadata,
    Column("id", Text, primary_key=True), Column("profile", JSONB, nullable=False), Column("created_at", TS, nullable=False, server_default=NOW))

rag_documents = Table("rag_documents", metadata,
    Column("id", sa.BigInteger, primary_key=True, autoincrement=True), Column("title", Text, nullable=False, unique=True),
    Column("source", Text, nullable=False, server_default=""), Column("pages", Integer, nullable=False, server_default="0"),
    Column("filename", Text, nullable=False, server_default=""), Column("uploaded_by", sa.BigInteger),
    Column("uploaded_at", TS, nullable=False, server_default=NOW), Column("flagged", sa.Boolean, nullable=False, server_default=sa.false()),
    Column("flags", JSONB, nullable=False, server_default="[]"), Column("builtin", sa.Boolean, nullable=False, server_default=sa.false()),
    Column("size", Integer, nullable=False, server_default="0"),
    Column("category", Text, nullable=False, server_default=""), Column("tags", JSONB, nullable=False, server_default="[]"))

rag_pages = Table("rag_pages", metadata,
    Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
    Column("doc_id", sa.BigInteger, ForeignKey("rag_documents.id", ondelete="CASCADE"), nullable=False),
    Column("page", Integer, nullable=False), Column("section", Text, nullable=False, server_default=""), Column("text", Text, nullable=False),
    sa.UniqueConstraint("doc_id", "page", name="rag_pages_doc_page_uq"))

rag_files = Table("rag_files", metadata,
    Column("doc_id", sa.BigInteger, ForeignKey("rag_documents.id", ondelete="CASCADE"), primary_key=True),
    Column("filename", Text, nullable=False), Column("mime", Text, nullable=False, server_default=""), Column("content", sa.LargeBinary, nullable=False))

rag_staged = Table("rag_staged", metadata,           # загруженный файл до подтверждения
    Column("id", Text, primary_key=True), Column("filename", Text, nullable=False), Column("mime", Text, nullable=False, server_default=""),
    Column("content", sa.LargeBinary, nullable=False), Column("title", Text, nullable=False), Column("text", Text, nullable=False),
    Column("uploaded_by", sa.BigInteger), Column("created_at", TS, nullable=False, server_default=NOW))

rag_chunks = Table("rag_chunks", metadata,
    Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
    Column("doc_id", sa.BigInteger, ForeignKey("rag_documents.id", ondelete="CASCADE"), nullable=False),
    Column("page", Integer, nullable=False), Column("section", Text, nullable=False, server_default=""), Column("text", Text, nullable=False),
    Column("embedding", Vector(EMBED_DIM)))

telegram_outbox = Table("telegram_outbox", metadata,
    Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
    Column("recipient", sa.BigInteger, nullable=False), Column("text", Text, nullable=False),
    Column("buttons", JSONB), Column("conversation_id", Text), Column("request_id", Text),
    Column("status", Text, nullable=False, server_default="queued"), Column("attempts", Integer, nullable=False, server_default="0"),
    Column("retry_at", TS, nullable=False, server_default=NOW), Column("created_at", TS, nullable=False, server_default=NOW),
    Column("sent_at", TS), Column("error", Text, nullable=False, server_default=""),
    Column("kind", Text, nullable=False, server_default="send"), Column("message_id", sa.BigInteger))    # send | edit; id сообщения Telegram (ADR-037)
Index("telegram_outbox_ready_idx", telegram_outbox.c.status, telegram_outbox.c.retry_at)
Index("telegram_outbox_request_idx", telegram_outbox.c.request_id)
incident_rules = Table("incident_rules", metadata,
    Column("id", Text, primary_key=True), Column("title", Text, nullable=False), Column("kind", Text, nullable=False),
    Column("params", JSONB, nullable=False, server_default="{}"), Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
    Column("created_by", sa.BigInteger), Column("created_at", TS, nullable=False, server_default=NOW))

incidents = Table("incidents", metadata,
    Column("id", Text, primary_key=True), Column("rule_id", Text), Column("title", Text, nullable=False), Column("service", Text, nullable=False, server_default=""),
    Column("status", Text, nullable=False), Column("detail", Text, nullable=False, server_default=""),
    Column("opened_at", TS, nullable=False, server_default=NOW), Column("last_seen", TS, nullable=False, server_default=NOW), Column("resolved_at", TS),
    Column("hits", Integer, nullable=False, server_default="1"), Column("investigation_id", Text), Column("investigations", Integer, nullable=False, server_default="0"),
    Column("note", Text, nullable=False, server_default=""), Column("merged_into", Text),
    Column("severity", Text, nullable=False, server_default=""), Column("severity_reason", Text, nullable=False, server_default=""),   # ADR-055: оценка агента
    sa.CheckConstraint("status in ('open','resolved','closed')", name="incidents_status_chk"))
Index("incidents_status_idx", incidents.c.status, incidents.c.last_seen)

incident_messages = Table("incident_messages", metadata,
    Column("id", sa.BigInteger, primary_key=True, autoincrement=True), Column("incident_id", Text, nullable=False),
    Column("role", Text, nullable=False), Column("text", Text, nullable=False), Column("author", sa.BigInteger),
    Column("ts", TS, nullable=False, server_default=NOW),
    sa.CheckConstraint("role in ('user','assistant','system')", name="incident_messages_role_chk"))
Index("incident_messages_idx", incident_messages.c.incident_id, incident_messages.c.id)

model_tariffs = Table("model_tariffs", metadata,
    Column("id", sa.BigInteger, primary_key=True, autoincrement=True), Column("model", Text, nullable=False),
    Column("price_in", sa.Numeric(12, 6), nullable=False), Column("price_out", sa.Numeric(12, 6), nullable=False),
    Column("price_cache", sa.Numeric(12, 6)), Column("valid_from", sa.Date, nullable=False),
    sa.UniqueConstraint("model", "valid_from", name="model_tariffs_uq"))     # ADR-046: руб. за 1000 токенов по названию модели

grant_topups = Table("grant_topups", metadata,
    Column("id", sa.BigInteger, primary_key=True, autoincrement=True), Column("day", sa.Date, nullable=False),
    Column("amount", sa.Numeric(14, 2), nullable=False), Column("note", Text, nullable=False, server_default=""), Column("author", sa.BigInteger),
    Column("account_id", sa.BigInteger, nullable=False, server_default="1"))

grant_accounts = Table("grant_accounts", metadata,          # ADR-051: счета гранта со своими ключами
    Column("id", sa.BigInteger, primary_key=True, autoincrement=True), Column("name", Text, nullable=False),
    Column("api_key_enc", Text), Column("key_mask", Text, nullable=False, server_default=""), Column("folder_id", Text, nullable=False, server_default=""),
    Column("position", sa.Integer, nullable=False, server_default="0"), Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
    Column("adjustment", sa.Numeric(14, 2), nullable=False, server_default="0"), Column("created", sa.DateTime(timezone=True), server_default=sa.func.now()))

kv = Table("kv", metadata, Column("key", Text, primary_key=True), Column("value", JSONB, nullable=False))

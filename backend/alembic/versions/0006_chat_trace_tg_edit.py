"""Трасса действий в сообщениях чата и правка сообщений Telegram (ADR-037)."""
from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("ALTER TABLE messages ADD COLUMN IF NOT EXISTS meta JSONB")
    conn.exec_driver_sql("ALTER TABLE telegram_outbox ADD COLUMN IF NOT EXISTS kind TEXT NOT NULL DEFAULT 'send'")
    conn.exec_driver_sql("ALTER TABLE telegram_outbox ADD COLUMN IF NOT EXISTS message_id BIGINT")


def downgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("ALTER TABLE telegram_outbox DROP COLUMN IF EXISTS message_id")
    conn.exec_driver_sql("ALTER TABLE telegram_outbox DROP COLUMN IF EXISTS kind")
    conn.exec_driver_sql("ALTER TABLE messages DROP COLUMN IF EXISTS meta")

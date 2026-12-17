"""Состояние Telegram-уведомлений и ограниченный повтор 429 (T-31)."""
from alembic import op

from app.db import metadata

revision = "0005"
down_revision = "0004"


def upgrade() -> None:
    metadata.create_all(op.get_bind())


def downgrade() -> None:
    op.get_bind().exec_driver_sql("DROP TABLE IF EXISTS telegram_outbox")

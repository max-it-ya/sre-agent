"""Один диалог на инцидент: уникальный частичный индекс (ADR-039)."""
from alembic import op

revision = "0008"
down_revision = "0007"


def upgrade() -> None:
    op.get_bind().exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS conversations_incident_uq ON conversations (incident_id) WHERE incident_id IS NOT NULL")


def downgrade() -> None:
    op.get_bind().exec_driver_sql("DROP INDEX IF EXISTS conversations_incident_uq")

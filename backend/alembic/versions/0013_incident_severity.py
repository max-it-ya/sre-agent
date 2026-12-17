"""Критичность инцидента: оценка агента и пояснение (ADR-055, T-64)."""
from alembic import op

revision = "0013"
down_revision = "0012"


def upgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("ALTER TABLE incidents ADD COLUMN IF NOT EXISTS severity TEXT NOT NULL DEFAULT ''")
    conn.exec_driver_sql("ALTER TABLE incidents ADD COLUMN IF NOT EXISTS severity_reason TEXT NOT NULL DEFAULT ''")


def downgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("ALTER TABLE incidents DROP COLUMN IF EXISTS severity_reason")
    conn.exec_driver_sql("ALTER TABLE incidents DROP COLUMN IF EXISTS severity")

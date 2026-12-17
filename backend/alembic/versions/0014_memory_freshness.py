"""Срок действия записей памяти (ADR-058, T-68)."""
from alembic import op

revision = "0014"
down_revision = "0013"


def upgrade() -> None:
    # На чистой базе 0001 уже создаёт актуальную схему через metadata.
    op.get_bind().exec_driver_sql(
        "ALTER TABLE memory ADD COLUMN IF NOT EXISTS ttl_days INTEGER DEFAULT 30 "
        "CONSTRAINT memory_ttl_days_chk CHECK (ttl_days BETWEEN 1 AND 365)"
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql("ALTER TABLE memory DROP COLUMN IF EXISTS ttl_days")

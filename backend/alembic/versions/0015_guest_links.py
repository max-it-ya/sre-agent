"""Открытая гостевая ссылка (ADR-061)."""
from alembic import op

revision = "0015"
down_revision = "0014"


def upgrade() -> None:
    # На чистой базе 0001 уже создаёт актуальную схему через metadata.
    b = op.get_bind()
    b.exec_driver_sql("ALTER TABLE users ADD COLUMN IF NOT EXISTS link_id TEXT")
    b.exec_driver_sql("CREATE TABLE IF NOT EXISTS guest_links (id TEXT PRIMARY KEY, token_hash TEXT NOT NULL, status TEXT NOT NULL, "
                      "created_by BIGINT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), closed_at TIMESTAMPTZ)")
    b.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_guest_links_token_hash ON guest_links (token_hash)")


def downgrade() -> None:
    b = op.get_bind()
    b.exec_driver_sql("DROP TABLE IF EXISTS guest_links")
    b.exec_driver_sql("ALTER TABLE users DROP COLUMN IF EXISTS link_id")

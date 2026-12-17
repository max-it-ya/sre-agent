"""Счета гранта: свои ключи, пополнения и корректировка (ADR-051)."""
from alembic import op

revision = "0011"
down_revision = "0010"


def upgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("""CREATE TABLE IF NOT EXISTS grant_accounts (
        id BIGSERIAL PRIMARY KEY, name TEXT NOT NULL, api_key_enc TEXT, key_mask TEXT NOT NULL DEFAULT '',
        position INTEGER NOT NULL DEFAULT 0, enabled BOOLEAN NOT NULL DEFAULT TRUE, adjustment NUMERIC(14,2) NOT NULL DEFAULT 0,
        created TIMESTAMPTZ NOT NULL DEFAULT now())""")
    conn.exec_driver_sql("""INSERT INTO grant_accounts (id, name, position, adjustment)
        SELECT 1, 'Основной', 0, coalesce((SELECT (value->>'value')::numeric FROM kv WHERE key='grant_adjustment'), 0)
        WHERE NOT EXISTS (SELECT 1 FROM grant_accounts)""")
    conn.exec_driver_sql("SELECT setval(pg_get_serial_sequence('grant_accounts','id'), greatest((SELECT max(id) FROM grant_accounts), 1))")
    conn.exec_driver_sql("ALTER TABLE grant_topups ADD COLUMN IF NOT EXISTS account_id BIGINT NOT NULL DEFAULT 1")


def downgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("ALTER TABLE grant_topups DROP COLUMN IF EXISTS account_id")
    conn.exec_driver_sql("DROP TABLE IF EXISTS grant_accounts")

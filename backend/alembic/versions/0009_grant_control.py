"""Контроль гранта: тарифы по моделям и пополнения (ADR-046, T-71)."""
from alembic import op

revision = "0009"
down_revision = "0008"


def upgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("""CREATE TABLE IF NOT EXISTS model_tariffs (
        id BIGSERIAL PRIMARY KEY, model TEXT NOT NULL, price_in NUMERIC(12,6) NOT NULL, price_out NUMERIC(12,6) NOT NULL,
        price_cache NUMERIC(12,6), valid_from DATE NOT NULL, CONSTRAINT model_tariffs_uq UNIQUE (model, valid_from))""")
    conn.exec_driver_sql("""CREATE TABLE IF NOT EXISTS grant_topups (
        id BIGSERIAL PRIMARY KEY, day DATE NOT NULL, amount NUMERIC(14,2) NOT NULL, note TEXT NOT NULL DEFAULT '', author BIGINT)""")


def downgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("DROP TABLE IF EXISTS grant_topups")
    conn.exec_driver_sql("DROP TABLE IF EXISTS model_tariffs")

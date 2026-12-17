"""вкладка «Инциденты» (ADR-030): правила и инциденты"""
from alembic import op

from app.db import metadata

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    metadata.create_all(op.get_bind())             # создаёт только недостающие таблицы


def downgrade() -> None:
    pass

"""начальная схема: пользователи, сессии, подтверждения, журнал, память, чаты, RAG, коннекторы, проекты"""
from alembic import op
import sqlalchemy as sa

from app.db import metadata

revision = "0001"
down_revision = None


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
    metadata.create_all(bind)


def downgrade() -> None:
    metadata.drop_all(op.get_bind())

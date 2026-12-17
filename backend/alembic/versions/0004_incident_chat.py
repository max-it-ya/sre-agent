"""чат инцидента и слияние инцидентов (ADR-032)"""
import sqlalchemy as sa
from alembic import op

from app.db import metadata

revision = "0004"
down_revision = "0003"


def upgrade() -> None:
    op.execute("ALTER TABLE incidents ADD COLUMN IF NOT EXISTS merged_into text")
    metadata.create_all(op.get_bind())             # создаёт incident_messages


def downgrade() -> None:
    pass

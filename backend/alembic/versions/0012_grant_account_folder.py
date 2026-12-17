"""grant_accounts.folder_id: свой каталог Yandex Cloud у каждого счёта гранта (ADR-051)"""
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql("ALTER TABLE grant_accounts ADD COLUMN IF NOT EXISTS folder_id TEXT NOT NULL DEFAULT ''")


def downgrade() -> None:
    op.get_bind().exec_driver_sql("ALTER TABLE grant_accounts DROP COLUMN IF EXISTS folder_id")

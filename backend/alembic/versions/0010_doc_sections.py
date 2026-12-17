"""Документы: раздел и плашки (теги)."""
from alembic import op

revision = "0010"
down_revision = "0009"


def upgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("ALTER TABLE rag_documents ADD COLUMN IF NOT EXISTS category TEXT NOT NULL DEFAULT ''")
    conn.exec_driver_sql("ALTER TABLE rag_documents ADD COLUMN IF NOT EXISTS tags JSONB NOT NULL DEFAULT '[]'")
    conn.exec_driver_sql("""UPDATE rag_documents SET category = CASE
        WHEN source LIKE 'incident/%%' THEN 'Отчёты инцидентов'
        WHEN builtin AND (source ILIKE '%%postmortem%%' OR title ILIKE '%%постмортем%%') THEN 'Постмортемы'
        WHEN builtin THEN 'Ранбуки' ELSE 'Загруженные' END WHERE category = ''""")


def downgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("ALTER TABLE rag_documents DROP COLUMN IF EXISTS tags")
    conn.exec_driver_sql("ALTER TABLE rag_documents DROP COLUMN IF EXISTS category")

"""Чат инцидента на общем движке чата (ADR-039): поле conversations.incident_id и перенос incident_messages."""
from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS incident_id TEXT")
    conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_conversations_incident_id ON conversations (incident_id)")
    # Перенос один раз: диалог на инцидент, владелец — первый админ; без админов переносить нечему и некому.
    conn.exec_driver_sql("""
        INSERT INTO conversations (id, owner, title, incident_id)
        SELECT md5('incident:' || m.incident_id), (SELECT tg_id FROM users WHERE role = 'admin' ORDER BY tg_id LIMIT 1),
               'Инцидент ' || m.incident_id, m.incident_id
        FROM (SELECT DISTINCT incident_id FROM incident_messages) m
        WHERE EXISTS (SELECT 1 FROM users WHERE role = 'admin')
          AND NOT EXISTS (SELECT 1 FROM conversations c WHERE c.incident_id = m.incident_id)
    """)
    conn.exec_driver_sql("""
        INSERT INTO messages (conversation_id, role, content, created_at, meta)
        SELECT c.id, CASE WHEN m.role = 'system' THEN 'event' ELSE m.role END, m.text, m.ts,
               CASE WHEN m.role = 'system' THEN '{"kind": "incident"}'::jsonb WHEN m.role = 'user' AND m.author IS NOT NULL THEN jsonb_build_object('author', m.author) ELSE NULL END
        FROM incident_messages m JOIN conversations c ON c.incident_id = m.incident_id
        WHERE NOT EXISTS (SELECT 1 FROM messages x WHERE x.conversation_id = c.id)
        ORDER BY m.id
    """)


def downgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("DROP INDEX IF EXISTS ix_conversations_incident_id")
    conn.exec_driver_sql("ALTER TABLE conversations DROP COLUMN IF EXISTS incident_id")

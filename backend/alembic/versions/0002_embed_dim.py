"""размерность вектора под выбранную модель эмбеддингов (EMBED_DIM); при смене — векторы обнуляются, нужна переиндексация"""
from alembic import op
import sqlalchemy as sa

from app.db import EMBED_DIM, metadata

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    bind = op.get_bind()
    metadata.create_all(bind)                      # новые таблицы; существующие не трогает
    for col in ("filename text NOT NULL DEFAULT ''", "uploaded_by bigint", "uploaded_at timestamptz NOT NULL DEFAULT now()", "flagged boolean NOT NULL DEFAULT false",
                "flags jsonb NOT NULL DEFAULT '[]'::jsonb", "builtin boolean NOT NULL DEFAULT false", "size integer NOT NULL DEFAULT 0"):
        bind.execute(sa.text(f"ALTER TABLE rag_documents ADD COLUMN IF NOT EXISTS {col}"))
    for col in ("connector text NOT NULL DEFAULT ''", "status text NOT NULL DEFAULT 'active'", "staged jsonb", "created_by bigint", "created_at timestamptz NOT NULL DEFAULT now()"):
        bind.execute(sa.text(f"ALTER TABLE connectors ADD COLUMN IF NOT EXISTS {col}"))
    for col in ("updated_at timestamptz NOT NULL DEFAULT now()", "pinned boolean NOT NULL DEFAULT false", "archived boolean NOT NULL DEFAULT false", "deleted_at timestamptz",
                "purged boolean NOT NULL DEFAULT false", "purged_cost numeric(12,4) NOT NULL DEFAULT 0", "purged_tokens integer NOT NULL DEFAULT 0"):
        bind.execute(sa.text(f"ALTER TABLE conversations ADD COLUMN IF NOT EXISTS {col}"))
    cur = bind.execute(sa.text("SELECT atttypmod FROM pg_attribute WHERE attrelid = 'rag_chunks'::regclass AND attname = 'embedding'")).scalar()
    if cur is not None and cur != EMBED_DIM:
        bind.execute(sa.text("DROP INDEX IF EXISTS rag_chunks_embedding_idx"))
        bind.execute(sa.text(f"ALTER TABLE rag_chunks ALTER COLUMN embedding TYPE vector({EMBED_DIM}) USING NULL"))


def downgrade() -> None:
    pass

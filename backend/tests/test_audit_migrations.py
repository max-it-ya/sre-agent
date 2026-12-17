import os
import subprocess
import sys

import sqlalchemy as sa

from app.audit import Audit, scrub
from conftest import DB_URL


def test_scrub_masks_secrets_in_keys_and_text():
    out = scrub({"api_key": "AQVNsecretvalue123", "note": "token=abcdef123456 и Authorization: Bearer zzzzzzzz", "n": 5,
                 "nested": {"password": "hunter2hunter2"}})
    assert out["api_key"] == "***" and out["nested"]["password"] == "***" and out["n"] == 5
    assert "abcdef123456" not in out["note"] and "zzzzzzzz" not in out["note"]


def test_audit_writes_row_without_secrets(db):
    Audit(db).log("tool", "read_logs", "ok", actor=1, duration_ms=12, tokens_in=10, tokens_out=5, cost=0.12,
                  detail={"query": "password=supersecret99", "GITHUB_TOKEN": "ghp_xxxxxxxxxxxxxxxxxxxx"})
    with db.connect() as c:
        row = c.execute(sa.text("select detail::text as d, tokens_in from audit_log")).one()
    assert "supersecret99" not in row.d and "ghp_" not in row.d and row.tokens_in == 10


def test_alembic_migration_creates_schema_on_clean_db(engine):
    base = DB_URL.rsplit("/", 1)[0]
    admin = sa.create_engine(DB_URL.replace("postgresql://", "postgresql+psycopg://", 1), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(sa.text("DROP DATABASE IF EXISTS sre_mig"))
        c.execute(sa.text("CREATE DATABASE sre_mig"))
    env = {**os.environ, "DATABASE_URL": f"{base}/sre_mig", "PYTHONPATH": "."}
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], capture_output=True, text=True, env=env,
                       cwd=os.path.dirname(os.path.dirname(__file__)))
    assert r.returncode == 0, r.stderr[-800:]
    e2 = sa.create_engine(f"{base}/sre_mig".replace("postgresql://", "postgresql+psycopg://", 1))
    tables = set(sa.inspect(e2).get_table_names())
    assert {"users", "confirm_requests", "audit_log", "memory", "rag_chunks", "sessions", "conversations"} <= tables
    # 0001 использует текущую metadata. Отдельно проверяем обновление базы без ttl_days.
    with e2.begin() as c:
        c.execute(sa.text("ALTER TABLE memory DROP COLUMN ttl_days"))
        c.execute(sa.text("UPDATE alembic_version SET version_num = '0013'"))
        old = c.execute(sa.text("INSERT INTO memory(scope, kind, text, updated_at) VALUES "
                                "('shared', 'fact', 'запись', now() - interval '40 days') RETURNING updated_at")).scalar_one()
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], capture_output=True, text=True, env=env,
                       cwd=os.path.dirname(os.path.dirname(__file__)))
    assert r.returncode == 0, r.stderr[-800:]
    with e2.connect() as c:
        assert c.execute(sa.text("SELECT ttl_days, updated_at FROM memory")).one() == (30, old)
    e2.dispose()
    with admin.connect() as c:
        c.execute(sa.text("DROP DATABASE sre_mig"))

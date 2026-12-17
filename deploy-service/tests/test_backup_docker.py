"""Пробное восстановление на синтетических данных. Для запуска: RUN_BACKUP_DOCKER=1 pytest tests/test_backup_docker.py."""
import os
import secrets
import subprocess
import time

import pytest

from deploy_service.backups import Backups
from deploy_service.dockerops import ComposeOps, OpsError


@pytest.mark.skipif(os.getenv("RUN_BACKUP_DOCKER") != "1", reason="нужен Docker с pgvector/pgvector:pg16")
def test_restore_disposable_postgres(env, tmp_path):
    project = "t38-" + secrets.token_hex(8)
    compose = tmp_path / "compose.yml"
    compose.write_text("""services:
  postgres:
    image: pgvector/pgvector:pg16
    network_mode: none
    environment:
      POSTGRES_HOST_AUTH_METHOD: trust
      POSTGRES_USER: sre
      POSTGRES_DB: sre
""")
    env.cfg.app_project = project
    env.cfg.app_compose_file = str(compose)
    ops = ComposeOps(env.cfg)
    copies = Backups(env.cfg, env.store, ops, env.gw)
    sql = ops._source() + ["psql", "-XAt", "-U", "sre", "-d", "sre", "-v", "ON_ERROR_STOP=1", "-c"]
    try:
        assert ops.database_absent()
        ops._run(ops._base() + ["up", "-d"])
        for _ in range(60):
            try:
                ops._run(ops._source() + ["pg_isready", "-h", "127.0.0.1", "-U", "sre"])
                break
            except OpsError:
                time.sleep(1)
        assert not ops.database_absent()
        ops._run(sql + ["CREATE EXTENSION vector; CREATE TABLE alembic_version(version_num text); "
                        "INSERT INTO alembic_version VALUES ('0010'); CREATE TABLE users(id int); "
                        "CREATE TABLE messages(body text); INSERT INTO messages VALUES ('demo'); "
                        "CREATE TABLE rag_chunks(embedding vector(3));"])
        copies.create("manual")
        row = copies.overview()["items"][0]
        assert row["state"] == "ok" and row["version"] == "0010"
        path = copies._path(row["id"])
        path.write_bytes(path.read_bytes()[:-8])
        with pytest.raises(OpsError):
            copies.verify(row["id"])
        assert ops._run(sql + ["SELECT body FROM messages"]) == "demo"
        assert not ops._run(["docker", "ps", "-aq", "--filter", "label=sre.backup=" + row["id"]])
    finally:
        subprocess.run(ops._base() + ["down", "-v"], timeout=60, check=True)

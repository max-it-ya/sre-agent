import json
import os

import pytest
import sqlalchemy as sa

from app.audit import Audit
from app.config import Settings
from app.confirm import Confirm
from app.db import make_engine, metadata

DB_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@127.0.0.1:5544/sretest")
SECRET = "s" * 40


@pytest.fixture(scope="session")
def engine():
    e = make_engine(DB_URL)
    try:
        with e.begin() as c:
            c.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
    except sa.exc.OperationalError:
        pytest.skip("нужен Postgres с pgvector (TEST_DATABASE_URL); в CI он поднимается сервис-контейнером")
    metadata.drop_all(e)
    metadata.create_all(e)
    yield e
    e.dispose()


@pytest.fixture
def db(engine):
    with engine.begin() as c:
        c.execute(sa.text("TRUNCATE " + ",".join(t.name for t in metadata.sorted_tables) + " RESTART IDENTITY CASCADE"))
    return engine


# Строгий режим (два подписанта на изменяющие действия): так его включает админ в «Настройки → Сколько нужно подтверждений».
# По умолчанию в коде везде 1 (ADR-025); тесты многоподписных сценариев проверяют именно строгий режим.
STRICT = {"restart": 2, "restore": 2, "publish": 2, "enable_auto": 2, "role_change": 2, "policy_set": 2,
          "memory_shared": 2, "connector_change": 2, "profile_change": 2}


@pytest.fixture
def cfg(tmp_path):
    (tmp_path / "policy.json").write_text(json.dumps({"signers": STRICT}))
    return Settings(confirm_hmac_secret=SECRET, policy_file=tmp_path / "policy.json", work_dir=tmp_path, cookie_secure=False,
                    telegram_bot_username="testbot", shell_enabled=True, offender_enabled=True, allowed_restart_targets=["stand-api", "stand-worker"], embed_dim=256)


def add_user(engine, tg_id, role="user", name="", hours=None):
    from datetime import datetime, timedelta, timezone
    exp = datetime.now(timezone.utc) + timedelta(hours=hours) if hours is not None else None
    with engine.begin() as c:
        c.execute(sa.text("INSERT INTO users(tg_id,name,role,expires_at) VALUES(:i,:n,:r,:e) ON CONFLICT (tg_id) DO UPDATE SET role=:r, expires_at=:e"),
                  {"i": tg_id, "n": name, "r": role, "e": exp})


@pytest.fixture
def people(db):
    for i, (r, n) in {1: ("admin", "Аня"), 2: ("admin", "Максим"), 3: ("user", "Олег"), 4: ("user", "Ира"), 5: ("guest", "Проверяющий")}.items():
        add_user(db, i, r, n)
    return db


@pytest.fixture
def confirm(people, cfg):
    return Confirm(people, cfg, Audit(people))

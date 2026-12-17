import json
from pathlib import Path

import pytest

from deploy_service.appapi import FakeAppApi
from deploy_service.config import Settings
from deploy_service.core import Core
from deploy_service.deployer import Deployer
from deploy_service.dockerops import FakeOps
from deploy_service.registry import FakeRegistry
from deploy_service.store import Store
from deploy_service.telegram import FakeGateway

ADMINS = {111, 222, 333}


@pytest.fixture
def env(tmp_path):
    cfg = Settings(secret_key="k" * 40, admin_tg_ids=set(ADMINS), data_dir=tmp_path / "data", app_env_file=str(tmp_path / "app.env"),
                   backup_dir=tmp_path / "bk", cookie_secure=False, confirmations=1, telegram_bot_username="testbot", health_timeout_seconds=9)
    Path(cfg.app_env_file).write_text("# app\nAPP_NAME=sre\nPOSTGRES_PASSWORD=supersecretpassword123\nSHORT_TOKEN=abc\n")
    store = Store(":memory:")
    ops, reg, api, gw = FakeOps(), FakeRegistry(), FakeAppApi(), FakeGateway()
    clock = {"t": 1000.0}
    health = {"ok": True}
    deployer = Deployer(cfg, store, ops, get=lambda url: health["ok"], sleep=lambda s: clock.__setitem__("t", clock["t"] + s),
                        now=lambda: clock["t"])
    core = Core(cfg, store, ops, reg, api, gw, deployer=deployer, background=False)
    return type("E", (), dict(cfg=cfg, store=store, ops=ops, reg=reg, api=api, gw=gw, core=core, health=health, clock=clock))


def approve(core, action, params, a=111, b=None):
    """Запускает действие админом a и подтверждает его другим админом b (по умолчанию 222); синхронно в тестах."""
    r = core.propose(action, params, a)
    return core.sign(r["id"], b or 222) if r["status"] == "pending" else r

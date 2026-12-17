import pytest

from deploy_service.confirm import ConfirmError
from deploy_service.config import ConfigError, Settings
from conftest import approve


def test_admins_can_be_removed_but_never_the_last_one(env):
    approve(env.core, "admin_remove", {"tg_id": 333})
    approve(env.core, "admin_remove", {"tg_id": 222})
    assert env.store.admin_ids() == {111}
    with pytest.raises(ConfirmError, match="последнего"):
        env.core.propose("admin_remove", {"tg_id": 111}, 111)


def test_add_admin_and_sessions_dropped_on_removal(env):
    approve(env.core, "admin_add", {"tg_id": 444, "name": "Новый"})
    assert env.store.is_admin(444)
    raw = env.core.sessions.create(444)
    assert env.core.sessions.lookup(raw) == 444
    approve(env.core, "admin_remove", {"tg_id": 444})
    assert env.core.sessions.lookup(raw) is None


def test_app_users_and_unavailable_app(env):
    r = approve(env.core, "app_user", {"op": "invite", "tg_id": 555, "role": "user", "hours": 48})
    assert r["status"] == "done" and ("invite", 555, "user", 48) in env.api.calls
    with pytest.raises(ConfirmError):
        env.core.propose("app_user", {"op": "invite", "tg_id": 555, "role": "user", "hours": 99999}, 111)
    with pytest.raises(ConfirmError):
        env.core.propose("app_user", {"op": "set_role", "tg_id": 555, "role": "root"}, 111)
    env.api.up = False
    r = approve(env.core, "app_user", {"op": "revoke", "tg_id": 555})
    assert r["status"] == "failed" and "недоступно" in r["result"]


def test_service_needs_at_least_one_admin(tmp_path):
    base = {"DEPLOY_SECRET_KEY": "k" * 40}
    with pytest.raises(ConfigError, match="хотя бы один"):
        Settings.from_env({**base, "DEPLOY_ADMIN_TG_IDS": ""})
    assert Settings.from_env({**base, "DEPLOY_ADMIN_TG_IDS": "1"}).admin_tg_ids == {1}
    with pytest.raises(ConfigError, match="32"):
        Settings.from_env({"DEPLOY_SECRET_KEY": "short", "DEPLOY_ADMIN_TG_IDS": "1"})
    Settings.from_env({**base, "DEPLOY_PREFLIGHT": "1"})


def test_domains_from_env():
    s = Settings.from_env({"DEPLOY_SECRET_KEY": "k" * 40, "DEPLOY_ADMIN_TG_IDS": "1", "BASE_DOMAIN": "ping2ing.ru"})
    assert s.deploy_host == "diploy.ping2ing.ru"
    s = Settings.from_env({"DEPLOY_SECRET_KEY": "k" * 40, "DEPLOY_ADMIN_TG_IDS": "1", "BASE_DOMAIN": "example.org", "DEPLOY_SUBDOMAIN": "ops"})
    assert s.deploy_host == "ops.example.org"


def test_host_dir_validated():
    base = {"DEPLOY_SECRET_KEY": "k" * 40, "DEPLOY_ADMIN_TG_IDS": "1"}
    with pytest.raises(ConfigError, match="DEPLOY_HOST_DIR"):
        Settings.from_env({**base, "DEPLOY_HOST_DIR": "/opt/sre; rm -rf /"})
    assert Settings.from_env({**base, "DEPLOY_HOST_DIR": "/opt/sre"}).deploy_host_dir == "/opt/sre"

import pytest

from deploy_service import envfile
from conftest import approve


def test_mask_rules():
    assert envfile.mask("API_TOKEN", "abcdefghijklmnopqrstuvwxyz") == "abcd••••••yz"
    assert envfile.mask("API_TOKEN", "short") == "••••"            # короче 16 — целиком скрыт
    assert envfile.mask("APP_NAME", "sre") == "sre"
    assert envfile.mask("DATABASE_URL", "postgres://u:pa55w0rd-long-enough@db/x") != "postgres://u:pa55w0rd-long-enough@db/x"
    assert "supersecret" not in envfile.mask("POSTGRES_PASSWORD", "supersecretpassword123")


def test_read_masked_never_returns_secret(env):
    items = {i["key"]: i for i in envfile.read_masked(env.cfg.app_env_file)}
    assert items["POSTGRES_PASSWORD"]["value"] == "supe••••••23" and items["POSTGRES_PASSWORD"]["secret"]
    assert items["SHORT_TOKEN"]["value"] == "••••"
    assert items["APP_NAME"]["value"] == "sre"


def test_validation():
    for bad in ("lower", "1A", "A B", "A;B", "A" * 80):
        with pytest.raises(envfile.EnvError):
            envfile.validate(bad)
    with pytest.raises(envfile.EnvError):
        envfile.validate("OK", "line1\nline2")


def test_env_set_flow_does_not_leak_value(env):
    secret = "ghp_THIS_IS_A_VERY_SECRET_VALUE_12345"
    r = approve(env.core, "env_set", {"key": "GHCR_TOKEN", "value": secret})
    assert secret not in str(r) and "ghp_" in r["summary"] and "THIS_IS_A_VERY" not in r["summary"]
    row = env.store.one("SELECT params FROM requests WHERE id=?", (r["id"],))
    assert secret not in row["params"]                          # в БД значение не хранится открыто
    assert r["status"] == "done"
    assert f"GHCR_TOKEN={secret}" in open(env.cfg.app_env_file).read()
    assert "value_enc" not in env.store.one("SELECT params FROM requests WHERE id=?", (r["id"],))["params"]
    journal = " ".join(f"{j['detail']}" for j in env.store.all("SELECT detail FROM journal"))
    assert secret not in journal


def test_env_delete_and_missing_key(env):
    r = approve(env.core, "env_delete", {"key": "APP_NAME"})
    assert r["status"] == "done" and "APP_NAME" not in open(env.cfg.app_env_file).read()
    from deploy_service.confirm import ConfirmError
    with pytest.raises(ConfirmError):
        env.core.propose("env_delete", {"key": "NOPE"}, 111)

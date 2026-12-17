import pytest

from deploy_service.confirm import ConfirmError
from conftest import approve


def test_successful_deploy(env):
    r = approve(env.core, "deploy", {"tag": "v0.2.0"})
    assert r["status"] == "done", r["result"]
    names = [c[0] for c in env.ops.calls]
    assert names.index("backup") < names.index("pull") < names.index("up")
    assert env.core.deployer.current_tag() == "v0.2.0"
    assert env.cfg.state_env_file.read_text().strip() == "APP_TAG=v0.2.0"


def test_failed_health_does_not_roll_back(env):
    approve(env.core, "deploy", {"tag": "v0.1.0"})
    env.health["ok"] = False
    r = approve(env.core, "deploy", {"tag": "v0.2.0"})
    assert r["status"] == "failed" and "Откат не выполняется" in r["result"]
    assert env.core.deployer.current_tag() == "v0.1.0"
    # никаких действий «назад»: после провала не было ни одного дополнительного pull/up
    assert [c[0] for c in env.ops.calls].count("up") == 2


def test_deploy_blocked_when_frozen_until_unfrozen(env):
    approve(env.core, "freeze", {})
    r = approve(env.core, "deploy", {"tag": "v0.2.0"})
    assert r["status"] == "failed" and "заморожен" in r["result"]
    assert approve(env.core, "unfreeze", {}, 111)["status"] == "done" and not env.core.deployer.frozen()
    assert approve(env.core, "deploy", {"tag": "v0.2.0"})["status"] == "done"


def test_backup_failure_stops_non_first_deploy(env):
    approve(env.core, "deploy", {"tag": "v0.1.0"})
    env.ops.fail_on.add("backup")
    r = approve(env.core, "deploy", {"tag": "v0.2.0"})
    assert r["status"] == "failed" and "резервная копия" in r["result"]
    assert env.core.deployer.current_tag() == "v0.1.0"


def test_first_deploy_tolerates_missing_db(env):
    env.ops.missing_db = True
    r = approve(env.core, "deploy", {"tag": "v0.1.0"})
    assert r["status"] == "done" and "пропущена" in r["result"]


def test_older_tag_allowed_with_warning(env):
    approve(env.core, "deploy", {"tag": "v0.2.0"})
    r = env.core.propose("deploy", {"tag": "v0.1.0"}, 111)
    assert "старше текущей" in r["summary"]


def test_unknown_tag_and_registry_down(env):
    with pytest.raises(ConfirmError, match="нет в реестре"):
        env.core.propose("deploy", {"tag": "v9.9.9"}, 111)
    with pytest.raises(ConfirmError):
        env.core.propose("deploy", {"tag": "bad tag; rm -rf /"}, 111)
    env.reg.fail = True
    with pytest.raises(ConfirmError, match="недоступен"):
        env.core.propose("deploy", {"tag": "v0.1.0"}, 111)


def test_tests_run_and_failure_reported(env):
    r = approve(env.core, "run_tests", {})
    assert r["status"] == "done"
    env.ops.pg_ok = False
    r = approve(env.core, "run_tests", {})
    assert r["status"] == "failed" and "Postgres" in r["result"]


def test_update_self_uses_helper(env):
    r = approve(env.core, "update_self", {"tag": "v0.2.0"})
    assert r["status"] == "done" and ("self_update", "v0.2.0") in env.ops.calls


def test_current_tag_from_bootstrap_state_file(env):
    env.cfg.state_env_file.parent.mkdir(parents=True, exist_ok=True)
    env.cfg.state_env_file.write_text("APP_TAG=v0.1.0\n")
    assert env.core.deployer.current_tag() == "v0.1.0"
    env.cfg.state_env_file.write_text("APP_TAG=bad tag;rm\n")
    assert env.core.deployer.current_tag() is None

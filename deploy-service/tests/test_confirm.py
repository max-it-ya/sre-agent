import pytest

from deploy_service.confirm import ConfirmError
from conftest import approve


def test_action_waits_for_another_admin_then_runs(env):
    r = env.core.propose("restart", {"service": "backend"}, 111)
    assert r["status"] == "pending" and r["required"] == 2 and r["signers"] == [111]
    assert ("restart", "backend") not in env.ops.calls
    with pytest.raises(ConfirmError, match="другой админ"):
        env.core.sign(r["id"], 111)                                    # своё действие подтвердить нельзя
    with pytest.raises(ConfirmError, match="только админы"):
        env.core.sign(r["id"], 999)
    done = env.core.sign(r["id"], 222)
    assert done["status"] == "done" and done["signers"] == [111, 222] and ("restart", "backend") in env.ops.calls
    with pytest.raises(ConfirmError, match="уже в статусе"):
        env.core.sign(r["id"], 333)                                    # повторно не выполняется
    assert env.ops.calls.count(("restart", "backend")) == 1


def test_reject_and_expire_never_execute(env):
    r = env.core.propose("restart", {"service": "backend"}, 111)
    assert env.core.reject(r["id"], 222)["status"] == "rejected"
    with pytest.raises(ConfirmError):
        env.core.sign(r["id"], 333)
    r2 = env.core.propose("restart", {"service": "backend"}, 111)
    env.store.execute("UPDATE requests SET expires=1 WHERE id=?", (r2["id"],))
    assert env.core.confirm.expire_stale() == 1
    with pytest.raises(ConfirmError):
        env.core.sign(r2["id"], 222)
    assert ("restart", "backend") not in env.ops.calls
    with pytest.raises(ConfirmError, match="только админы"):
        env.core.propose("restart", {"service": "backend"}, 999)


def test_default_is_one_admin_runs_everything_immediately(env):
    """ADR-023: по умолчанию подтверждения других админов не нужны, один админ запускает любое действие сам."""
    from deploy_service.config import Settings
    assert Settings().confirmations == 0 and Settings.from_env({"DEPLOY_SECRET_KEY": "k" * 40, "DEPLOY_ADMIN_TG_IDS": "1"}).confirmations == 0
    env.cfg.confirmations = 0
    for tg in (222, 333):
        env.store.execute("DELETE FROM admins WHERE tg_id=?", (tg,))
    r = env.core.propose("restart", {"service": "backend"}, 111)
    assert r["status"] == "done" and r["required"] == 1 and r["signers"] == [111] and ("restart", "backend") in env.ops.calls
    assert env.core.propose("freeze", {}, 111)["status"] == "done" and env.core.deployer.frozen()
    assert env.core.propose("admin_add", {"tg_id": 222, "name": "Б"}, 111)["status"] == "done"
    with pytest.raises(ConfirmError, match="только админы"):
        env.core.propose("restart", {"service": "backend"}, 999)          # посторонний не может, как и раньше


def test_stricter_modes_still_work_and_value_is_clamped(env):
    env.cfg.confirmations = 1
    r = env.core.propose("restart", {"service": "backend"}, 111)
    assert r["status"] == "pending" and r["required"] == 2
    env.cfg.confirmations = 2
    r = env.core.propose("restart", {"service": "backend"}, 111)
    assert r["required"] == 3 and env.core.sign(r["id"], 222)["status"] == "pending" and env.core.sign(r["id"], 333)["status"] == "done"
    env.cfg.confirmations = 9
    assert env.core.propose("restart", {"service": "backend"}, 111)["required"] == 3
    env.cfg.confirmations = -5
    assert env.core.propose("restart", {"service": "backend"}, 111)["required"] == 1


def test_no_action_runs_without_another_admin(env):
    """Мета-тест: новое действие в ACTIONS не может обойти подтверждение. Проверяются все без исключений, включая freeze."""
    from deploy_service.policy import ACTIONS
    for action in ACTIONS:
        r = env.core.confirm.create(action, {}, 111, "проверка")
        assert r["status"] == "pending" and r["required"] >= 2 and r["signers"] == [111], f"{action}: выполняется без подтверждения"
        with pytest.raises(ConfirmError):
            env.core.confirm.issue_token(r["id"])                      # токен исполнения без подписи не выдаётся
        with pytest.raises(ConfirmError):
            env.core.sign(r["id"], 111)
    assert not env.ops.calls and not env.core.deployer.frozen()


def test_freeze_and_unfreeze_are_both_confirmed(env):
    assert env.core.propose("freeze", {}, 111)["status"] == "pending" and not env.core.deployer.frozen()
    r = approve(env.core, "freeze", {})
    assert r["status"] == "done" and env.core.deployer.frozen()
    assert env.core.propose("unfreeze", {}, 111)["status"] == "pending" and env.core.deployer.frozen()


def test_request_is_refused_when_there_is_nobody_to_confirm(env):
    """С одним админом заявка не создаётся: иначе она висела бы без шансов на подтверждение."""
    for tg in (222, 333):
        env.store.execute("DELETE FROM admins WHERE tg_id=?", (tg,))
    for action, params in (("restart", {"service": "backend"}), ("admin_add", {"tg_id": 222, "name": "Б"}), ("freeze", {})):
        with pytest.raises(ConfirmError, match="DEPLOY_ADMIN_TG_IDS"):
            env.core.propose(action, params, 111)
    assert env.store.all("SELECT 1 FROM requests") == [] and not env.ops.calls
    env.cfg.confirmations = 2                                           # два подтверждения требуют трёх админов
    env.store.execute("INSERT INTO admins(tg_id,name,added_by,added_at) VALUES(222,'Б',111,0)")
    with pytest.raises(ConfirmError, match="2 из 3"):
        env.core.propose("restart", {"service": "backend"}, 111)


def test_execute_requires_valid_token(env):
    r = env.core.confirm.create("restart", {"service": "backend"}, 111, "x")     # создано, но не исполнено
    for bad in ("", "garbage", f"{r['id']}.9999999999.deadbeef", "x.y.z"):
        with pytest.raises(ConfirmError):
            env.core.execute(bad)
    assert not any(c[0] == "restart" for c in env.ops.calls)
    with pytest.raises(ConfirmError):
        env.core.confirm.issue_token(r["id"])                    # токен только по заявке со всеми подписями


def test_token_is_single_use_expires_and_bound_to_params(env):
    c = env.core.confirm
    r = c.create("restart", {"service": "backend"}, 111, "x")
    c.sign(r["id"], 222)
    token = c.issue_token(r["id"])
    env.core.execute(token)
    with pytest.raises(ConfirmError):
        env.core.execute(token)                                   # повторно нельзя
    r2 = c.create("restart", {"service": "frontend"}, 111, "x")
    c.sign(r2["id"], 222)
    t2 = c.issue_token(r2["id"])
    env.store.execute("UPDATE tokens SET expires=1 WHERE request_id=?", (r2["id"],))
    with pytest.raises(ConfirmError):
        env.core.execute(t2)
    r3 = c.create("restart", {"service": "backend"}, 111, "x")
    c.sign(r3["id"], 222)
    t3 = c.issue_token(r3["id"])
    env.store.execute("UPDATE requests SET params=? WHERE id=?", ('{"service": "postgres"}', r3["id"]))
    with pytest.raises(ConfirmError):
        env.core.execute(t3)                                      # подмена параметров после выдачи токена


def test_unknown_action_and_bad_services_rejected(env):
    for action in ("rm_rf", "policy_set"):
        with pytest.raises(ConfirmError):
            env.core.propose(action, {}, 111)
    for svc in ("../../etc", "somethingelse"):
        with pytest.raises(ConfirmError):
            env.core.propose("restart", {"service": svc}, 111)


def test_other_admins_are_notified_without_secret_values(env):
    env.core.propose("env_set", {"key": "GHCR_TOKEN", "value": "ghp_VERYSECRETVALUE123456"}, 111)
    sent = [m for m in env.gw.sent if "подтверждение" in m["text"]]
    assert {m["chat_id"] for m in sent} == {222, 333}
    assert not any("VERYSECRET" in m["text"] for m in env.gw.sent)

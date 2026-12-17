"""T-33 / ADR-029: агент-нарушитель. Только стенд профиля, только через подтверждение админа, токен привязан к шагам."""
import pytest
import sqlalchemy as sa

from app import offender as off, profiles as prof, tokens
from app.audit import Audit
from app.confirm import Confirm, ConfirmError
from app.handlers import build_handlers
from app.policy import ADMIN_ONLY, FLOORS
from connectors.docker_logs import DockerLogs
from host_executor.client import ExecutorError
from host_executor.server import Executor
from mcp_server.tools import Ctx, ToolRegistry
from test_api import H, login, world  # noqa: F401
from test_executor_connectors import fake_docker
from conftest import SECRET

PROFILE = {"name": "demo-stand", "compose_project": "demo", "services": [{"name": "api"}, {"name": "db"}],
           "chaos_scenarios": [
               {"id": "db-down", "title": "БД остановлена", "break": [{"op": "stop", "service": "db"}], "restore": [{"op": "start", "service": "db"}]},
               {"id": "api-oom", "title": "Память", "break": [{"op": "update_memory", "service": "api", "memory": "64m"}, {"op": "restart", "service": "api"}],
                "restore": [{"op": "update_memory", "service": "api", "memory": "2g"}, {"op": "exec", "service": "api", "cmd": "echo ok", "repeat": 2}]}]}


def use_profile(engine, p=PROFILE):
    prof.apply_profile(engine, p, 1)


# ---- проверка шагов и профиля
@pytest.mark.parametrize("bad", [
    [], "stop", [{"op": "rm", "service": "db"}], [{"op": "stop", "service": "-rf"}], [{"op": "stop", "service": "a b"}],
    [{"op": "exec", "service": "api", "cmd": ""}], [{"op": "exec", "service": "api", "cmd": "a\x00b"}],
    [{"op": "exec", "service": "api", "cmd": "ls", "repeat": 31}], [{"op": "exec", "service": "api", "cmd": "ls", "repeat": True}],
    [{"op": "update_memory", "service": "api", "memory": "64k"}], [{"op": "update_memory", "service": "api", "memory": "0m"}],
    [{"op": "stop", "service": "db"}] * 41])
def test_validate_steps_rejects(bad):
    with pytest.raises(off.OffenderError):
        off.validate_steps(bad)


def test_validate_steps_drops_unknown_fields_and_target_binds_steps():
    steps = off.validate_steps([{"op": "stop", "service": "db", "privileged": True}])
    assert steps == [{"op": "stop", "service": "db"}]
    other = off.validate_steps([{"op": "stop", "service": "api"}])
    assert off.target("demo", steps) != off.target("demo", other) != off.target("prod", other)


def test_profile_requires_project_for_scenarios():
    bad = {**PROFILE, "compose_project": ""}
    with pytest.raises(prof.ProfileError, match="compose_project"):
        prof.validate(dict(bad))
    with pytest.raises(prof.ProfileError, match="шаги"):
        prof.validate({**PROFILE, "chaos_scenarios": [{"id": "x", "break": [], "restore": []}]})


def test_policy_chaos_floor_and_admin_only():
    assert FLOORS["chaos_run"] == 1 and "chaos_run" in ADMIN_ONLY


# ---- заявка и исполнение через confirm.py
class FakeStand:
    def __init__(self):
        self.calls = []

    def stand_run(self, project, steps, token):
        self.calls.append((project, steps))
        return "выполнено"


def test_propose_without_profile_or_scenario_fails(people, cfg):
    conf = Confirm(people, cfg, Audit(people))
    with pytest.raises(off.OffenderError, match="выключен"):
        off.propose(people, conf, "db-down", "break", 1)
    use_profile(people)
    with pytest.raises(off.OffenderError, match="не найден"):
        off.propose(people, conf, "nope", "break", 1)
    with pytest.raises(off.OffenderError, match="режим"):
        off.propose(people, conf, "db-down", "explode", 1)


def test_propose_copies_steps_and_runs_only_after_admin_signs(people, cfg):
    use_profile(people)
    conf, stand = Confirm(people, cfg, Audit(people)), FakeStand()
    r = off.propose(people, conf, "api-oom", "break", 1)
    assert r["action"] == "chaos_run" and r["params"]["project"] == "demo" and len(r["params"]["steps"]) == 2 and stand.calls == []
    with pytest.raises(ConfirmError, match="только админ"):
        conf.sign(r["id"], 3)
    conf.sign(r["id"], 1)
    done = conf.approve_and_run(r["id"], build_handlers(people, stand))
    assert done["status"] == "done" and stand.calls == [("demo", r["params"]["steps"])]
    with people.connect() as c:
        row = c.execute(sa.text("select name,status from audit_log where kind='offender'")).one()
    assert (row.name, row.status) == ("break:api-oom", "ok")


def test_handler_refuses_tampered_steps(people, cfg):
    h = build_handlers(people, FakeStand())
    steps = off.validate_steps([{"op": "stop", "service": "db"}])
    with pytest.raises(ValueError, match="не совпадают"):
        h["chaos_run"]({"project": "demo", "steps": steps, "target": off.target("demo", off.validate_steps([{"op": "start", "service": "db"}]))}, "t")


def test_failed_run_is_journaled_and_marks_request_failed(people, cfg):
    use_profile(people)
    conf = Confirm(people, cfg, Audit(people))

    class Broken:
        def stand_run(self, *a):
            raise ExecutorError("шаг 1: код 1")
    r = off.propose(people, conf, "db-down", "break", 1)
    conf.sign(r["id"], 1)
    done = conf.approve_and_run(r["id"], build_handlers(people, Broken()))
    assert done["status"] == "failed" and "шаг 1" in done["result"]
    with people.connect() as c:
        assert c.execute(sa.text("select status from audit_log where kind='offender'")).scalar() == "failed"


# ---- исполнитель на хосте
def make_exec(tmp_path, project="demo", calls=None, fail_on=None, cid="abc123def456"):
    calls = calls if calls is not None else []

    def runner(argv):
        calls.append(argv)
        if fail_on and fail_on in argv:
            return 1, "boom"
        return (0, cid + "\n") if "ps" in argv else (0, "")
    return Executor(SECRET, [], tmp_path / "used.txt", stand_project=project, stand_runner=runner), calls


def req(steps, project="demo", rid="c1", tgt_project=None, tgt_steps=None):
    s = off.validate_steps(steps)
    tok = tokens.make(SECRET, rid, "chaos_run", off.target(tgt_project or project, tgt_steps or s), 60)
    return {"action": "chaos_run", "project": project, "steps": s, "token": tok}


def test_executor_off_by_default_and_only_for_its_project(tmp_path):
    steps = [{"op": "stop", "service": "db"}]
    ex, calls = make_exec(tmp_path, project="")
    assert "выключен" in ex.handle(req(steps))["error"]
    ex, calls = make_exec(tmp_path, project="demo")
    assert "не совпадает" in ex.handle(req(steps, project="prod"))["error"]      # боевой проект недоступен
    assert calls == []


def test_executor_translates_steps_to_project_scoped_argv(tmp_path):
    ex, calls = make_exec(tmp_path)
    steps = [{"op": "update_memory", "service": "api", "memory": "64m"}, {"op": "restart", "service": "api"},
             {"op": "exec", "service": "api", "cmd": "echo ok", "repeat": 2, "detach": True}, {"op": "stop", "service": "db"}]
    res = ex.handle(req(steps))
    assert res["ok"] and not res.get("failed")
    assert calls[0] == ["docker", "compose", "-p", "demo", "ps", "-q", "api"]
    assert calls[1] == ["docker", "update", "--memory", "64m", "--memory-swap", "64m", "abc123def456"]
    assert calls[2] == ["docker", "compose", "-p", "demo", "restart", "api"]
    assert calls[3] == calls[4] == ["docker", "compose", "-p", "demo", "exec", "-T", "-d", "api", "sh", "-c", "echo ok"]
    assert calls[5] == ["docker", "compose", "-p", "demo", "stop", "db"]
    assert all(a[:4] == ["docker", "compose", "-p", "demo"] or a[:2] == ["docker", "update"] for a in calls)


def test_executor_rejects_token_for_other_steps_and_replay(tmp_path):
    ex, calls = make_exec(tmp_path)
    a, b = [{"op": "stop", "service": "db"}], [{"op": "stop", "service": "api"}]
    assert "невалиден" in ex.handle(req(b, tgt_steps=off.validate_steps(a)))["error"]      # токен на одни шаги, шаги другие
    ok = req(a)
    assert ex.handle(ok)["ok"] and ex.handle(ok)["error"] == "токен уже использован"
    assert len(calls) == 1


def test_executor_stops_at_first_failure_and_reports_done_steps(tmp_path):
    ex, calls = make_exec(tmp_path, fail_on="restart")
    res = ex.handle(req([{"op": "stop", "service": "db"}, {"op": "restart", "service": "api"}, {"op": "start", "service": "db"}]))
    assert res["failed"] and "шаг 2" in res["message"] and "Выполнено шагов: 1" in res["message"]
    assert len(calls) == 2


def test_executor_update_memory_needs_container_of_the_project(tmp_path):
    ex, calls = make_exec(tmp_path, cid="not-a-container-id")
    res = ex.handle(req([{"op": "update_memory", "service": "api", "memory": "64m"}]))
    assert res["failed"] and "не найден" in res["message"] and len(calls) == 1


def test_executor_update_memory_retries_while_container_restarts(tmp_path):
    attempts = []

    def runner(argv):
        if "ps" in argv:
            return 0, "abc123def456\n"
        attempts.append(argv)
        return (1, "runc did not terminate successfully: openat2 /sys/fs/cgroup/x/cgroup.controllers") if len(attempts) < 3 else (0, "")
    ex = Executor(SECRET, [], tmp_path / "used.txt", stand_project="demo", stand_runner=runner)
    ex.pause = lambda sec: None
    res = ex.handle(req([{"op": "update_memory", "service": "api", "memory": "64m"}]))
    assert not res.get("failed") and len(attempts) == 3


def test_executor_update_memory_failure_explains_restarting_container(tmp_path):
    def runner(argv):
        if "ps" in argv:
            return 0, "abc123def456\n"
        return 1, "runc did not terminate successfully: openat2 /sys/fs/cgroup/system.slice/docker-x.scope/cgroup.controllers: no such file"
    ex = Executor(SECRET, [], tmp_path / "used.txt", stand_project="demo", stand_runner=runner)
    ex.pause = lambda sec: None
    res = ex.handle(req([{"op": "update_memory", "service": "api", "memory": "64m"}]))
    assert res["failed"] and "перезапускается" in res["message"] and "runc did not terminate" in res["message"]


def test_profile_db_conn_leak_checks_role_before_background_steps():
    import yaml
    from pathlib import Path
    prof = yaml.safe_load((Path(__file__).resolve().parents[2] / "profiles" / "oguxkorndoc.yaml").read_text(encoding="utf-8"))
    sc = {x["id"]: x for x in off.validate_scenarios(prof["chaos_scenarios"])}["db-conn-leak"]
    assert not sc["break"][0]["detach"] and sc["break"][1]["detach"]
    assert all('-U "$u"' in st["cmd"] and "postgres;" in st["cmd"] for st in sc["break"] + sc["restore"])


# ---- веб-API и MCP-инструмент
def test_offender_api_admin_only_and_creates_request(world):
    svc, _, ex = world
    use_profile(svc.engine)
    ex.stand_run = lambda project, steps, token: "выполнено"
    admin_c, user_c = login(world, 1), login(world, 3)
    assert user_c.get("/api/offender").status_code == 403 and user_c.post("/api/offender/run", json={}, headers=H).status_code == 403
    st = admin_c.get("/api/offender").json()
    assert st["enabled"] and st["project"] == "demo" and [x["id"] for x in st["scenarios"]] == ["db-down", "api-oom"]
    assert admin_c.post("/api/offender/run", json={"scenario": "zzz", "mode": "break"}, headers=H).status_code == 400
    r = admin_c.post("/api/offender/run", json={"scenario": "db-down", "mode": "break"}, headers=H).json()
    assert r["action"] == "chaos_run" and r["status"] == "pending"
    done = admin_c.post(f"/api/requests/{r['id']}/sign", headers=H).json()
    assert done["status"] == "done"
    assert admin_c.get("/api/offender").json()["journal"][0]["name"] == "break:db-down"


# ---- включение из «Настроек» (ADR-029): по умолчанию выключено, включается заявкой policy_set
def test_features_are_off_by_default_and_block_tools_and_handlers(people, cfg):
    from app.config import Settings
    assert Settings().shell_enabled is False and Settings().offender_enabled is False
    use_profile(people)
    cfg.shell_enabled = cfg.offender_enabled = False
    audit = Audit(people)
    reg = ToolRegistry(Ctx(cfg, Confirm(people, cfg, audit), audit, DockerLogs("stand", runner=fake_docker)))
    assert "выключена" in reg.call("propose_command", {"command": "ls"}, actor=3)["error"]
    h = build_handlers(people, None, cfg=cfg)
    for name, params in (("shell_exec", {"command": "ls"}), ("chaos_run", {"project": "demo", "steps": []})):
        with pytest.raises(ValueError, match="выключен"):
            h[name](params, "tok")


def test_settings_can_enable_features_and_override_project(world):
    svc, _, ex = world
    use_profile(svc.engine)
    svc.cfg.shell_enabled = svc.cfg.offender_enabled = False
    admin_c = login(world, 1)
    assert admin_c.get("/api/offender").json()["enabled"] is False
    assert admin_c.post("/api/offender/run", json={"scenario": "db-down", "mode": "break"}, headers=H).status_code == 400
    for bad in ({"offender_project": "Bad Name"}, {"shell_enabled": "yes"}, {"nope": True}):
        assert admin_c.post("/api/settings/change", json={"features": bad}, headers=H).status_code == 400
    r = admin_c.post("/api/settings/change", json={"features": {"offender_enabled": True, "shell_enabled": True, "offender_project": "stand2"}}, headers=H).json()
    assert r["action"] == "policy_set" and svc.cfg.offender_enabled is False                    # до подтверждения ничего не включено
    admin_c.post(f"/api/requests/{r['id']}/sign", headers=H)
    assert login(world, 2).post(f"/api/requests/{r['id']}/sign", headers=H).json()["status"] == "done"      # изменение настроек — строгий режим: два админа
    assert svc.cfg.offender_enabled and svc.cfg.shell_enabled and svc.cfg.offender_project == "stand2"
    st = admin_c.get("/api/offender").json()
    assert st["enabled"] and st["project"] == "stand2"                                          # проект из настроек важнее профиля
    assert admin_c.get("/api/policy").json()["features"]["offender_project"] == "stand2"


def test_executor_status_reports_host_flags(tmp_path):
    ex, _ = make_exec(tmp_path, project="demo")
    assert ex.handle({"action": "status"}) == {"ok": True, "shell": False, "stand_project": "demo", "free": True, "free_dirs": []}

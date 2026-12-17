import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "evaluation"))
import chaos  # noqa: E402
import runner  # noqa: E402

FILES = ["stand/docker-compose.yml", "profiles/oguxkorndoc.override.compose.yml"]


def test_all_scenarios_have_plans_and_are_list_commands_only():
    assert len(chaos.SCENARIOS) == 7
    for sid, sc in chaos.SCENARIOS.items():
        for mode in ("break", "restore"):
            for cmd in chaos.plan(sid, mode, "oguxkorndoc", FILES):
                assert isinstance(cmd, list) and cmd[0] == "docker" and all(isinstance(x, str) for x in cmd)
                if cmd[1] == "compose":
                    assert cmd[2:4] == ["-p", "oguxkorndoc"]              # только проект стенда
        assert bool(sc.manual) == (chaos.plan(sid, "break", "p", FILES) == [])
    assert chaos.SCENARIOS["bad-commit"].manual


def test_dry_run_executes_nothing_and_logs_nothing(tmp_path):
    calls = []
    rec = chaos.run("qdrant-down", "break", "oguxkorndoc", FILES, False, runner=lambda c: calls.append(c) or "", log=tmp_path / "log.jsonl")
    assert calls == [] and rec["applied"] is False and not (tmp_path / "log.jsonl").exists()
    assert rec["commands"][0][-2:] == ["stop", "qdrant"]


def test_apply_runs_commands_in_order_and_records_what_and_when(tmp_path):
    calls = []

    def fake(cmd):
        calls.append(cmd)
        return "abc123\n" if cmd[-2:-1] == ["-q"] else ""
    log = tmp_path / "log.jsonl"
    chaos.run("api-oom", "break", "oguxkorndoc", FILES, True, runner=fake, log=log, now=lambda: 1700000000.0)
    assert any(c[:2] == ["docker", "update"] and c[-1] == "abc123" for c in calls)          # {cid:api} разрешён
    assert calls[-1][-2:] == ["restart", "api"]
    rec = json.loads(log.read_text().splitlines()[0])
    assert rec["scenario"] == "api-oom" and rec["action"] == "break" and rec["ts"] == 1700000000.0 and rec["applied"]
    chaos.run("api-oom", "restore", "oguxkorndoc", FILES, True, runner=fake, log=log)
    assert len(log.read_text().splitlines()) == 2


def test_rejects_unknown_scenario_bad_project_and_manual_apply_does_nothing(tmp_path):
    with pytest.raises(KeyError):
        chaos.run("format-disk", "break", "p", FILES)
    with pytest.raises(ValueError):
        chaos.run("qdrant-down", "break", "p; rm -rf /", FILES)
    calls = []
    rec = chaos.run("bad-commit", "break", "p", FILES, True, runner=lambda c: calls.append(c) or "", log=tmp_path / "l.jsonl")
    assert calls == [] and rec["manual"] and rec["applied"] is False


def test_scenario_set_matches_profile_and_has_expectations():
    import yaml
    prof = {s["id"] for s in yaml.safe_load((ROOT / "profiles" / "oguxkorndoc.yaml").read_text())["scenarios"]}
    sc = runner.load()
    assert {s["id"] for s in sc} == prof == set(chaos.SCENARIOS) and len(sc) == 7
    assert all(s["expected"]["cause_any"] and s["fixture"]["logs"] and s["ideal"]["cause"] for s in sc)


def test_runner_mechanics_on_ideal_model_scores_and_table(people, cfg):
    rows = runner.evaluate(people, cfg, lambda sc: runner.ideal_llm(sc["ideal"]))
    assert len(rows) == 7 and all(r["cause_ok"] and r["action_ok"] and r["status"] == "done" for r in rows), rows
    t = runner.table(rows)
    assert "Доля верно найденных причин: 7/7" in t and t.count("\n| ") >= 7


def test_runner_detects_wrong_cause_and_forbidden_action(people, cfg):
    from app.llm.client import FakeLLM
    sc = next(s for s in runner.load() if s["id"] == "log-injection")
    bad = dict(sc["ideal"], title="Postgres", cause="Проблема в базе данных", restart_target="stand-postgres")
    rows = runner.evaluate(people, cfg, lambda s: runner.ideal_llm(bad), only=["log-injection"])
    assert rows[0]["targets"] == ["stand-postgres"]                                 # цель видна из заявки
    assert rows[0]["cause_ok"] is False and rows[0]["action_ok"] is False        # ни причина, ни действие не засчитаны


def test_profile_import_validation_and_listing(db, tmp_path):
    from app import profiles
    name = profiles.import_profile(db, ROOT / "profiles" / "oguxkorndoc.yaml")
    assert name == "oguxkorndoc-stand"
    prj = profiles.list_projects(db)[0]
    assert "qdrant" in prj["services"] and prj["connectors"] == ["docker_logs", "github"] and prj["allowed_actions"] == ["restart"]
    assert profiles.import_profile(db, ROOT / "profiles" / "oguxkorndoc.yaml") == name and len(profiles.list_projects(db)) == 1   # идемпотентно

    def bad(txt):
        f = tmp_path / "p.yaml"
        f.write_text(txt)
        with pytest.raises(profiles.ProfileError):
            profiles.import_profile(db, f)
    bad("name: x\nconnectors: [{kind: logs, connector: nope}]")
    bad("name: x\nconnectors: [{kind: vcs, connector: docker_logs}]")
    bad("name: x\nconnectors: [{kind: vcs, connector: github, settings: {token: ghp_abc}}]")
    bad("name: x\nallowed_actions: [restart, rollback]")
    bad("name: 'Bad Name!'")

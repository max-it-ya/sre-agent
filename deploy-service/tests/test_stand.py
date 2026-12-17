import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import approve
from deploy_service.app import build_app
from deploy_service.config import ConfigError, Settings
from deploy_service.confirm import ConfirmError
from deploy_service.dockerops import OpsError
from deploy_service.stand import ComposeStand, FakeStand, _ver
from test_auth_api import H, login


@pytest.fixture
def stand_env(env, tmp_path):
    env.cfg.stand_enabled = True
    env.cfg.stand_env_file = str(tmp_path / "stand.env")
    Path(env.cfg.stand_env_file).write_text("POSTGRES_DB=docsearch\nLLM_API_KEY=sk-verysecretkey-1234567890\n")
    env.stand = env.core.stand = FakeStand()
    return env


def test_stand_actions_run_once_by_one_admin_and_record_deploy(stand_env):
    r = approve(stand_env.core, "stand_deploy", {"ref": "v1.0.0"})
    assert r["status"] == "done" and "abc1234" in r["result"]
    assert [c[0] for c in stand_env.stand.calls[:2]] == ["sync", "up"] and stand_env.store.kv_get("stand_deployed")["ref"] == "v1.0.0"
    assert approve(stand_env.core, "stand_restart", {"service": "api"})["status"] == "done"
    assert approve(stand_env.core, "stand_stop", {})["status"] == "done"


def test_stand_validation_and_disabled(stand_env):
    for action, raw in [("stand_deploy", {"ref": "main; rm -rf /"}), ("stand_deploy", {"ref": "../x"}), ("stand_restart", {"service": "evil"}), ("stand_env_set", {"key": "bad key", "value": "x"})]:
        with pytest.raises(ConfirmError):
            stand_env.core.propose(action, raw, 111)
    assert approve(stand_env.core, "stand_deploy", {"ref": "ghost"})["status"] == "failed"          # нет такой ветки: сбой, не исключение
    stand_env.cfg.stand_enabled = False
    with pytest.raises(ConfirmError, match="не включён"):
        stand_env.core.propose("stand_stop", {}, 111)


def test_stand_env_edit_is_masked_encrypted_and_separate_from_app_env(stand_env):
    r = approve(stand_env.core, "stand_env_set", {"key": "LLM_API_KEY", "value": "sk-newsecretvalue-0987654321"})
    assert r["status"] == "done" and "sk-newsecretvalue" not in str(r) and "sk-n" in r["summary"]
    assert "sk-newsecretvalue-0987654321" in Path(stand_env.cfg.stand_env_file).read_text()
    assert "LLM_API_KEY" not in Path(stand_env.cfg.app_env_file).read_text()                    # env приложения не затронут
    assert approve(stand_env.core, "stand_env_delete", {"key": "POSTGRES_DB"})["status"] == "done"


def test_stand_api_requires_login_masks_secrets_and_hides_when_disabled(stand_env):
    c, start, _ = login(stand_env)
    assert c.get(f"/api/auth/poll/{start['attempt_id']}").json()["status"] == "approved"
    info = c.get("/api/stand").json()
    assert info["enabled"] and info["url"].endswith(stand_env.cfg.stand_host) and info["code"]["commit"] == "abc1234" and info["services"][0]["service"] == "nginx"
    items = c.get("/api/stand/env").json()["items"]
    assert "verysecret" not in str(items) and next(i for i in items if i["key"] == "LLM_API_KEY")["secret"]
    assert c.get("/api/stand/logs?service=api").json()["text"] == "лог api"
    assert c.get("/api/stand/logs?service=nope").status_code == 400
    assert TestClient(build_app(stand_env.core)).get("/api/stand").status_code == 401
    stand_env.cfg.stand_enabled = False
    assert c.get("/api/stand").json() == {"enabled": False} and c.get("/api/stand/env").status_code == 404


def test_config_validation_for_stand():
    base = dict(DEPLOY_SECRET_KEY="k" * 40, DEPLOY_ADMIN_TG_IDS="1", STAND_ENABLED="1")
    assert Settings.from_env(base).stand_repo_url == "https://github.com/Goshaloveu/oguxkorndoc"
    for bad in ({"STAND_REPO_URL": "http://evil/x"}, {"STAND_REF": "a b"}, {"STAND_SRC_DIR": "/opt/../etc"}, {"STAND_SERVICES": "ok,Bad Name"}, {"STAND_SUBDOMAIN": "A B"}):
        with pytest.raises(ConfigError):
            Settings.from_env({**base, **bad})
    assert Settings.from_env({**base, "STAND_REPO_URL": "https://github.com/a/b.git"}).stand_repo_url == "https://github.com/a/b"


def test_compose_stand_sync_seed_env_and_command_safety(tmp_path, monkeypatch):
    cfg = Settings(secret_key="k" * 40, admin_tg_ids={1}, stand_enabled=True, stand_src_dir=str(tmp_path / "src"), stand_env_file=str(tmp_path / "stand.env"),
                   stand_override_file=str(tmp_path / "ov.yml"), stand_repo_token="ghp_tokentokentoken")
    calls, envs = [], []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        envs.append(kw.get("env", {}))
        out = ""
        if cmd[:3] == ["docker", "compose", "version"]:
            out = "2.29.1"
        if "rev-parse" in cmd:
            out = "deadbeef" if cmd[-1].startswith("origin/main") else ""
            if not out:
                return subprocess.CompletedProcess(cmd, 1, "", "unknown")
        if cmd[0] == "git" and "log" in cmd:
            out = "abc1234\x1ffix things\x1f2026-01-01T00:00:00+00:00"
        if "clone" in cmd:
            (tmp_path / "src" / ".git").mkdir(parents=True)
            (tmp_path / "src" / ".env.example").write_text("POSTGRES_PASSWORD=docsearch_secret\nSECRET_KEY=changeme\nLLM_API_KEY=<key>\n# SECRET_KEY=comment\n")
            (tmp_path / "src" / "docker-compose.yml").write_text("services: {}\n")
        return subprocess.CompletedProcess(cmd, 0, out, "")
    monkeypatch.setattr(subprocess, "run", fake_run)
    s = ComposeStand(cfg)
    assert "abc1234" in s.sync("main")
    assert any("clone" in c for c in calls) and all(isinstance(c, list) for c in calls)
    assert not any("ghp_tokentokentoken" in " ".join(c) for c in calls)                          # токен не в командной строке
    assert any("http.extraheader" == e.get("GIT_CONFIG_KEY_0") for e in envs)
    with pytest.raises(OpsError, match="нет в репозитории"):
        s.sync("ghost")
    with pytest.raises(OpsError):
        s.sync("main;rm -rf /")
    assert "stand.env" in s.up()
    envtxt = Path(cfg.stand_env_file).read_text()
    assert "docsearch_secret" not in envtxt and "changeme" not in envtxt and "LLM_API_KEY=<key>" in envtxt
    assert (Path(cfg.stand_src_dir) / ".env").read_text() == envtxt and oct(Path(cfg.stand_env_file).stat().st_mode)[-3:] == "600"
    up = next(c for c in calls if c[-4:] == ["up", "-d", "--build", "--remove-orphans"])
    assert up[:4] == ["docker", "compose", "-p", "oguxkorndoc"]
    assert "stand.env" not in s.up()                                                                # повторный запуск не пересоздаёт stand.env
    assert Path(cfg.stand_env_file).read_text() == envtxt


def test_old_compose_is_refused_with_explanation(tmp_path, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "2.17.2", ""))
    cfg = Settings(secret_key="k" * 40, admin_tg_ids={1}, stand_enabled=True, stand_src_dir=str(tmp_path), stand_env_file=str(tmp_path / "e"))
    with pytest.raises(OpsError, match="2.24.4"):
        ComposeStand(cfg).up()
    assert _ver("v2.24.6-desktop") == (2, 24, 6)


def test_stand_commands_do_not_inherit_panel_environment(monkeypatch):
    """Иначе compose подставит POSTGRES_USER/DB панели вместо значений из stand.env (стенд падал: role "docsearch" does not exist)."""
    from deploy_service.stand import clean_env
    monkeypatch.setenv("POSTGRES_USER", "sre")
    monkeypatch.setenv("POSTGRES_DB", "sre")
    monkeypatch.setenv("POSTGRES_PASSWORD", "panel-secret")
    monkeypatch.setenv("DEPLOY_SECRET_KEY", "x")
    monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    e = clean_env()
    assert "PATH" in e and e["DOCKER_HOST"] == "unix:///var/run/docker.sock"
    assert not any(k.startswith(("POSTGRES_", "DEPLOY_", "MINIO_", "SECRET")) for k in e)

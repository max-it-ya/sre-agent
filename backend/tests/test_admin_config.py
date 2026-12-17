import httpx
import pytest

from app.connector_hub import ConnectorHub
from app.secretbox import SecretBox, SecretError, mask
from test_api import H, login, world  # noqa: F401

KEY = "k" * 32
PROFILE = """name: demo-stand
compose_project: demo
connectors:
  - {kind: logs, connector: docker_logs, settings: {project_filter: demo}}
services:
  - {name: api, port: 8000}
  - {name: db}
allowed_actions: [restart]
"""


def sign_all(clients, rid):
    out = None
    for c in clients:
        out = c.post(f"/api/requests/{rid}/sign", headers=H).json()
    return out


def test_secretbox_roundtrip_mask_and_bad_key():
    b = SecretBox(KEY)
    tok = b.encrypt("ghp_supersecrettoken")
    assert "supersecret" not in tok and b.decrypt(tok) == "ghp_supersecrettoken"
    assert mask("ghp_supersecrettoken") == "ghp_…" and mask("short") == "задан"
    with pytest.raises(SecretError):
        SecretBox("short")
    with pytest.raises(SecretError):
        SecretBox("z" * 32).decrypt(tok)


def test_connector_create_two_signers_secret_never_leaks_and_tools_use_it(world):
    svc = world[0]
    svc.cfg.secrets_encryption_key = KEY
    a1, a2, user = login(world, 1), login(world, 2), login(world, 3)
    assert user.post("/api/connectors", json={"id": "gh", "connector": "github"}, headers=H).status_code == 403
    r = a1.post("/api/connectors", json={"id": "gh-main", "connector": "github", "settings": {"repo": "own/repo"}, "secrets": {"token": "ghp_supersecrettoken"}}, headers=H).json()
    assert r["action"] == "connector_change" and r["required"] == 2 and r["params"]["secrets_set"] == ["token"]
    assert "supersecret" not in str(r) and "supersecret" not in str(a1.get("/api/requests").json())
    assert a1.get("/api/connectors").json()["instances"][0]["status"] == "pending"
    # юзер подписать не может (только админ); админ+админ — можно
    assert user.post(f"/api/requests/{r['id']}/sign", headers=H).status_code == 400
    done = sign_all([a1, a2], r["id"])
    assert done["status"] == "done"
    inst = a1.get("/api/connectors").json()["instances"][0]
    assert inst["enabled"] and inst["status"] == "active" and inst["secrets"] == {"token": "ghp_…"} and "supersecret" not in str(inst)
    with svc.engine.connect() as c:
        import sqlalchemy as sa
        assert "supersecret" not in str(c.execute(sa.text("select secrets_enc::text from connectors")).scalar())
    # агент получает GitHub из базы, а не из окружения
    hub = ConnectorHub(svc.engine, svc.cfg)
    g = hub.github()
    assert g and g.repo == "own/repo" and g.token == "ghp_supersecrettoken"


def test_connector_toggle_delete_test_and_validation(world):
    svc = world[0]
    svc.cfg.secrets_encryption_key = KEY
    a1, a2 = login(world, 1), login(world, 2)
    assert a1.post("/api/connectors", json={"id": "Bad Name", "connector": "github"}, headers=H).status_code == 400
    assert a1.post("/api/connectors", json={"id": "x", "connector": "nope"}, headers=H).status_code == 400
    assert a1.post("/api/connectors", json={"id": "x", "connector": "github", "settings": {"evil": "1"}}, headers=H).status_code == 400
    svc.cfg.secrets_encryption_key = ""
    assert "SECRETS_ENCRYPTION_KEY" in a1.post("/api/connectors", json={"id": "x", "connector": "github", "secrets": {"token": "t" * 20}}, headers=H).json()["detail"]
    svc.cfg.secrets_encryption_key = KEY
    r = a1.post("/api/connectors", json={"id": "logs1", "connector": "docker_logs", "settings": {"project_filter": "demo"}}, headers=H).json()
    sign_all([a1, a2], r["id"])
    t = a1.post("/api/connectors/logs1/test", headers=H).json()
    assert "ok" in t and "message" in t
    r = a1.post("/api/connectors/logs1/toggle", json={"enabled": False}, headers=H).json()
    sign_all([a1, a2], r["id"])
    assert a1.get("/api/connectors").json()["instances"][0]["enabled"] is False
    r = a1.delete("/api/connectors/logs1", headers=H).json()
    sign_all([a1, a2], r["id"])
    assert a1.get("/api/connectors").json()["instances"] == []


def test_rejected_new_connector_leaves_no_pending_row(world):
    world[0].cfg.secrets_encryption_key = KEY
    a1 = login(world, 1)
    r = a1.post("/api/connectors", json={"id": "tmp", "connector": "github", "settings": {"repo": "a/b"}, "secrets": {"token": "x" * 20}}, headers=H).json()
    a1.post(f"/api/requests/{r['id']}/reject", headers=H)
    assert a1.get("/api/connectors").json()["instances"] == []


def test_profile_import_preview_validation_apply_and_delete(world):
    a1, a2 = login(world, 1), login(world, 2)
    assert a1.post("/api/profiles/preview", json={"text": PROFILE}, headers=H).json()["summary"]["services"] == ["api", "db"]
    for bad, msg in [("name: X Y", "name"), ("name: ok\nallowed_actions: [rm]", "недопустимые"), ("name: ok\nconnectors:\n - {kind: vcs, connector: github, settings: {token: abc}}", "секреты"), (": : :", "YAML")]:
        r = a1.post("/api/profiles/preview", json={"text": bad}, headers=H)
        assert r.status_code == 400 and msg in r.json()["detail"]
    r = a1.post("/api/profiles", json={"text": PROFILE}, headers=H).json()
    assert r["action"] == "profile_change" and r["required"] == 2
    assert sign_all([a1, a2], r["id"])["status"] == "done"
    items = a1.get("/api/profiles").json()["items"]
    assert items[0]["id"] == "demo-stand" and items[0]["active"]
    inst = a1.get("/api/connectors").json()["instances"]
    assert inst[0]["id"] == "demo-stand-docker_logs" and inst[0]["settings"] == {"project_filter": "demo"}
    assert "services:" in a1.get("/api/profiles/demo-stand/yaml").json()["text"]
    d = a1.delete("/api/profiles/demo-stand", headers=H).json()
    sign_all([a1, a2], d["id"])
    assert a1.get("/api/profiles").json()["items"] == []


def test_settings_change_needs_two_admins_floors_hold_and_history_restore(world):
    svc = world[0]
    a1, a2, user = login(world, 1), login(world, 2), login(world, 3)
    assert user.post("/api/settings/change", json={"limits": {"guest_daily_tokens": 5000}}, headers=H).status_code == 403
    low = a1.post("/api/settings/change", json={"policy": {"signers": {"restart": 0}}}, headers=H)
    assert low.status_code == 400 and "не ниже 1" in low.json()["detail"]                       # без подтверждения нельзя вообще
    assert a1.post("/api/settings/change", json={"limits": {"guest_daily_tokens": 5}}, headers=H).status_code == 400
    assert a1.post("/api/settings/change", json={"models": {"embed": "x"}}, headers=H).status_code == 400
    r = a1.post("/api/settings/change", json={"limits": {"guest_daily_tokens": 7000, "max_investigation_steps": 6}, "models": {"cheap": "yandexgpt-lite/latest", "vision": "qwen3.6-35b-a3b"},
                                              "policy": {"signers": {"memory_shared": 3}, "request_ttl_seconds": 600}}, headers=H).json()
    assert r["action"] == "policy_set" and r["required"] == 2
    assert sign_all([a1, a2], r["id"])["status"] == "done"
    assert svc.cfg.guest_daily_tokens == 7000 and svc.cfg.max_investigation_steps == 6 and svc.cfg.model_cheap == "yandexgpt-lite/latest" and svc.cfg.model_vision == "qwen3.6-35b-a3b"
    pol = a1.get("/api/policy").json()
    assert pol["policy"]["signers"]["memory_shared"] == 3 and pol["policy"]["request_ttl_seconds"] == 600 and pol["policy"]["signers"]["restart"] == 2
    assert pol["history"] and pol["history"][0]["data"]["limits"]["guest_daily_tokens"] == 7000
    # возврат к прежней версии — снова заявка
    rr = a1.post(f"/api/settings/restore/{pol['history'][0]['id']}", headers=H).json()
    assert rr["action"] == "policy_set"


def test_runtime_settings_survive_restart(world):
    from app import settings_store
    svc = world[0]
    a1, a2 = login(world, 1), login(world, 2)
    r = a1.post("/api/settings/change", json={"limits": {"guest_daily_tokens": 9000}}, headers=H).json()
    sign_all([a1, a2], r["id"])
    svc.cfg.guest_daily_tokens = 1
    settings_store.load_runtime(svc.engine, svc.cfg)
    assert svc.cfg.guest_daily_tokens == 9000


def test_settings_view_embeddings_and_reindex(world):
    import time
    a1, user = login(world, 1), login(world, 3)
    assert user.get("/api/settings").status_code == 403
    v = a1.get("/api/settings").json()
    assert v["embeddings"]["ok"] and v["rag"]["documents"] >= 1 and v["reindex"]["state"] == "idle"
    assert a1.post("/api/settings/reindex", headers=H).json()["state"] == "running"
    for _ in range(50):
        st = a1.get("/api/settings").json()["reindex"]
        if st["state"] != "running":
            break
        time.sleep(0.1)
    assert st["state"] == "done" and st["chunks"] >= 1

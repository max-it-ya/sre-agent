from fastapi.testclient import TestClient

from conftest import approve
from deploy_service.app import build_app


def test_internal_status_requires_its_own_token(env):
    env.cfg.status_deploy_token = "status-token"
    c = TestClient(build_app(env.core))
    assert c.get("/internal/status").status_code == 401
    assert c.get("/internal/status", headers={"Authorization": "Bearer nope"}).status_code == 401
    r = c.get("/internal/status", headers={"Authorization": "Bearer status-token"})
    assert r.status_code == 200
    body = r.json()
    assert body["frozen"] is False and body["deploying"] is False
    assert body["services"][0]["service"] == "backend"
    assert "ops_error" in body


def test_internal_status_reports_maintenance_window(env):
    env.cfg.status_deploy_token = "status-token"
    env.store.kv_set("deploying_at", env.clock["t"])
    c = TestClient(build_app(env.core))
    body = c.get("/internal/status", headers={"Authorization": "Bearer status-token"}).json()
    assert body["deploying"] is True
    env.store.kv_set("deploying_at", env.clock["t"] - 3600)
    assert c.get("/internal/status", headers={"Authorization": "Bearer status-token"}).json()["deploying"] is False


def test_update_status_uses_status_package_and_helper(env):
    r = approve(env.core, "update_status", {"tag": "v0.2.0"})
    assert r["status"] == "done", r["result"]
    assert ("update_status", "v0.2.0") in env.ops.calls
    assert r["summary"] == "Обновить страницу статуса до v0.2.0"

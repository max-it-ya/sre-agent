import hashlib, hmac, json, time

from fastapi.testclient import TestClient

from deploy_service.app import build_app
from conftest import approve
from test_auth_api import login


def sign(secret, body, ts=None):
    ts = str(int(time.time()) if ts is None else ts)
    return {"X-Release-Timestamp": ts, "X-Release-Signature": "sha256=" + hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()}


def client(env, secret="s3cret"):
    env.cfg.release_webhook_secret = secret
    return TestClient(build_app(env.core))


def body(kind="self", sha="a" * 40):
    return json.dumps({"kind": kind, "sha": sha}).encode()


def test_hook_off_without_secret(env):
    assert client(env, "").post("/hooks/release", content=body()).status_code == 404


def test_hook_rejects_bad_signature_and_stale(env):
    c = client(env)
    b = body()
    assert c.post("/hooks/release", content=b).status_code == 401
    h = sign("wrong", b)
    assert c.post("/hooks/release", content=b, headers=h).status_code == 401
    assert c.post("/hooks/release", content=b, headers=sign("s3cret", b, ts=time.time() - 3600)).status_code == 401
    assert env.store.kv_get("release_notice") is None


def test_hook_records_notice_and_validates_body(env):
    c = client(env)
    b = body("self")
    assert c.post("/hooks/release", content=b, headers=sign("s3cret", b)).status_code == 202
    assert env.store.kv_get("release_notice")["self"]["sha"] == "a" * 40
    bad = body("evil", "zz")
    assert c.post("/hooks/release", content=bad, headers=sign("s3cret", bad)).status_code == 400


def test_release_banner_state_for_app_and_self(env):
    c, start, _ = login(env)
    assert c.get(f"/api/auth/poll/{start['attempt_id']}").json()["status"] == "approved"
    env.cfg.release_webhook_secret = "s3cret"
    r = c.get("/api/release").json()
    assert "app" in r and r["self"] is None                      # приложение ещё не выкатывали, вебхука не было
    approve(env.core, "deploy", {"tag": "v0.2.0"})
    assert c.get("/api/release").json()["app"] is None                       # установлена актуальная
    b = body("self")
    assert c.post("/hooks/release", content=b, headers=sign("s3cret", b)).status_code == 202
    assert c.get("/api/release").json()["self"]["short"]                      # после вебхука предлагается обновить сервис
    approve(env.core, "update_self", {"tag": "v0.2.0"})
    assert c.get("/api/release").json()["self"] is None                      # после обновления баннер уходит


def test_release_requires_login(env):
    assert client(env).get("/api/release").status_code == 401

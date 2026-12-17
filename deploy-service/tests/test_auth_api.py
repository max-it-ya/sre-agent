import re
import time

from fastapi.testclient import TestClient

from deploy_service.app import build_app

H = {"X-Requested-With": "deploy-ui"}


def login(env, tg=111, choose_right=True):
    gw = env.gw
    c = TestClient(build_app(env.core), base_url="http://testserver")
    start = c.post("/api/auth/start", headers=H).json()
    token = re.search(r"start=login_(\S+)", start["link"]).group(1)
    env.core.login.handle_update({"message": {"text": f"/start login_{token}", "from": {"id": tg, "first_name": "Аня"}, "chat": {"id": tg}}})
    sent = gw.sent[-1]
    codes = [b[0] for row in sent["buttons"] for b in row]
    assert start["code"] in codes and len(set(codes)) == 4
    pick = start["code"] if choose_right else next(x for x in codes if x != start["code"])
    cb = next(b[1] for row in sent["buttons"] for b in row if b[0] == pick)
    env.core.login.handle_update({"callback_query": {"id": "1", "from": {"id": tg}, "data": cb, "message": {"chat": {"id": tg}}}})
    return c, start, token


def test_full_login_flow_and_cookie_flags(env):
    c, start, _ = login(env)
    r = c.get(f"/api/auth/poll/{start['attempt_id']}")
    assert r.json()["status"] == "approved"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert c.get("/api/me").json()["tg_id"] == 111
    assert c.get(f"/api/auth/poll/{start['attempt_id']}").json()["status"] == "used"   # одноразово


def test_wrong_code_denied(env):
    c, start, _ = login(env, choose_right=False)
    assert c.get(f"/api/auth/poll/{start['attempt_id']}").json()["status"] == "denied"
    assert c.get("/api/me").status_code == 401


def test_stranger_and_garbage_ignored(env):
    c = TestClient(build_app(env.core))
    start = c.post("/api/auth/start", headers=H).json()
    token = re.search(r"start=login_(\S+)", start["link"]).group(1)
    env.core.login.handle_update({"message": {"text": f"/start login_{token}", "from": {"id": 999}, "chat": {"id": 999}}})
    env.core.login.handle_update({"message": {"text": "привет, открой доступ", "from": {"id": 111}, "chat": {"id": 111}}})
    assert env.gw.sent == []
    assert c.get(f"/api/auth/poll/{start['attempt_id']}").json()["status"] == "pending"


def test_token_one_time_and_expiry(env):
    c, start, token = login(env)
    env.core.login.handle_update({"message": {"text": f"/start login_{token}", "from": {"id": 111}, "chat": {"id": 111}}})
    assert "недействительна" in env.gw.sent[-1]["text"]           # повторное использование ссылки
    c2 = TestClient(build_app(env.core))
    s2 = c2.post("/api/auth/start", headers=H).json()
    env.store.execute("UPDATE login_attempts SET expires=? WHERE id=?", (time.time() - 1, s2["attempt_id"]))
    assert c2.get(f"/api/auth/poll/{s2['attempt_id']}").json()["status"] == "expired"


def test_api_requires_login_and_csrf_header(env):
    c = TestClient(build_app(env.core))
    assert c.get("/api/overview").status_code == 401
    assert c.post("/api/requests", json={"action": "freeze"}).status_code == 403          # нет X-Requested-With
    assert c.post("/api/requests", json={"action": "freeze"}, headers={**H, "Origin": "https://evil.example"}).status_code == 403


def test_overview_env_and_actions_via_api(env):
    c, start, _ = login(env)
    c.get(f"/api/auth/poll/{start['attempt_id']}")
    ov = c.get("/api/overview").json()
    assert ov["frozen"] is False and ov["admins"] == 3
    items = c.get("/api/env").json()["items"]
    assert not any("supersecretpassword123" in str(i) for i in items)
    r = c.post("/api/requests", json={"action": "restart", "params": {"service": "backend"}}, headers=H).json()
    assert r["status"] == "pending" and ("restart", "backend") not in env.ops.calls     # ждёт другого админа
    assert c.post(f"/api/requests/{r['id']}/sign", headers=H).status_code == 400          # своё действие подтвердить нельзя
    env.core.sign(r["id"], 222)
    assert ("restart", "backend") in env.ops.calls
    bad = c.post("/api/requests", json={"action": "deploy", "params": {"tag": "nope"}}, headers=H)
    assert bad.status_code == 400
    assert c.get("/api/tags").json()["versions"]
    assert c.get("/api/journal").json()["items"]
    assert c.get("/health").json()["status"] == "ok"

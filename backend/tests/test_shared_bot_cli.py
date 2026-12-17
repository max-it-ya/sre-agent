"""Общий бот: приложение не слушает Telegram, обновления приходят от панели. Вход по одноразовой ссылке из командной строки."""
import io
import re
import sys
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from app import cli
from app.api import build_app
from conftest import DB_URL, SECRET
from test_api import H, world  # noqa: F401  (фикстура world)

SVC = {"Authorization": "Bearer svc-token-123"}


def test_internal_telegram_update_needs_service_token_and_completes_a_login(world):
    svc, gw, _ = world
    c = TestClient(build_app(svc), base_url="http://testserver")
    upd = {"message": {"text": "/start login_x", "from": {"id": 3}, "chat": {"id": 3}}}
    assert c.post("/internal/telegram/update", json=upd).status_code == 401
    assert c.post("/internal/telegram/update", json=upd, headers={"Authorization": "Bearer nope"}).status_code == 401
    s = c.post("/api/auth/start", headers=H).json()
    token = re.search(r"login_(\S+)", s["link"]).group(1)
    msg = {"message": {"text": f"/start login_{token}", "from": {"id": 3, "first_name": "Олег"}, "chat": {"id": 3}}}
    assert c.post("/internal/telegram/update", json=msg, headers=SVC).json() == {"result": "handled"}       # так пересылает панель
    pick = next(d for row in gw.sent[-1]["buttons"] for t, d in row if t == s["code"])
    cb = {"callback_query": {"id": "1", "from": {"id": 3}, "data": pick, "message": {"chat": {"id": 3}}}}
    c.post("/internal/telegram/update", json=cb, headers=SVC)
    r = c.get(f"/api/auth/poll/{s['attempt_id']}")
    assert r.json()["status"] == "approved" and c.get("/api/me").json()["tg_id"] == 3
    assert c.post("/internal/telegram/update", json={"edited_message": {}}, headers=SVC).json() == {"result": "ignored"}


def test_stranger_via_forwarded_update_gets_nothing(world):
    svc, gw, _ = world
    c = TestClient(build_app(svc))
    s = c.post("/api/auth/start", headers=H).json()
    token = re.search(r"login_(\S+)", s["link"]).group(1)
    before = len(gw.sent)
    c.post("/internal/telegram/update", json={"message": {"text": f"/start login_{token}", "from": {"id": 999}, "chat": {"id": 999}}}, headers=SVC)
    assert len(gw.sent) == before and c.get(f"/api/auth/poll/{s['attempt_id']}").json()["status"] == "pending"


def test_polling_can_be_disabled_for_shared_bot(db, tmp_path, monkeypatch):
    from app import main
    started = []

    class FakeRunner:
        def __init__(self, gw, handle): pass
        def start(self): started.append(1)
    monkeypatch.setattr(main, "BotRunner", FakeRunner)
    monkeypatch.setattr(main, "HttpGateway", lambda tok: __import__("app.auth.telegram", fromlist=["FakeGateway"]).FakeGateway())
    env = {"DATABASE_URL": DB_URL, "CONFIRM_HMAC_SECRET": SECRET, "BOOTSTRAP_ADMIN_TG_IDS": "99", "SRE_WORK_DIR": str(tmp_path), "TELEGRAM_BOT_TOKEN": "123:abc"}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    main.create_app()
    assert started == [1]                                          # по умолчанию приложение слушает бота само
    monkeypatch.setenv("TELEGRAM_POLLING", "0")
    main.create_app()
    assert started == [1]                                          # при общем боте не слушает: слушает панель


# ---------- вход по ссылке из командной строки
def test_cli_link_one_time_expiry_and_active_users_only(world):
    svc, _, _ = world
    a = svc.auth
    t = a.create_cli_link(3)
    assert a.redeem_cli(t) == 3 and a.redeem_cli(t) is None
    with pytest.raises(ValueError):
        a.create_cli_link(999)
    t2 = a.create_cli_link(4)
    with svc.engine.begin() as c:
        c.execute(sa.text("UPDATE users SET expires_at = now() - interval '1 minute' WHERE tg_id=4"))
    assert a.redeem_cli(t2) is None                                # срок доступа истёк до входа
    t3 = a.create_cli_link(1)
    with svc.engine.begin() as c:
        c.execute(sa.text("UPDATE login_attempts SET expires = now() - interval '1 second' WHERE status='cli'"))
    assert a.redeem_cli(t3) is None and a.redeem_cli("garbage") is None


def test_cli_login_endpoint_cookie_and_no_token_in_journal(world):
    svc, _, _ = world
    token = svc.auth.create_cli_link(1)
    c = TestClient(build_app(svc), base_url="http://testserver")
    assert c.post("/api/auth/cli-login", json={"token": "nope"}, headers=H).status_code == 400
    r = c.post("/api/auth/cli-login", json={"token": token}, headers=H)
    cookie = r.headers["set-cookie"].lower()
    assert r.status_code == 200 and "httponly" in cookie and "samesite=strict" in cookie
    assert c.get("/api/me").json() == {**c.get("/api/me").json(), "tg_id": 1, "role": "admin"}
    assert TestClient(build_app(svc)).post("/api/auth/cli-login", json={"token": token}, headers=H).status_code == 400
    with svc.engine.connect() as conn:
        assert token not in " ".join(str(x) for x in conn.execute(sa.text("select detail::text from audit_log")).scalars())


def test_cli_prints_url_and_rejects_unknown_user(people, monkeypatch, tmp_path):
    for k, v in {"DATABASE_URL": DB_URL, "CONFIRM_HMAC_SECRET": SECRET, "BASE_DOMAIN": "ping2ing.ru"}.items():
        monkeypatch.setenv(k, v)
    out = io.StringIO()
    assert cli.main(["login-link", "1"], out=out) == 0
    assert re.fullmatch(r"https://ping2ing\.ru/#/cli-login\?token=[A-Za-z0-9_-]{20,}", out.getvalue().strip())
    assert cli.main(["login-link", "999"], out=io.StringIO()) == 2

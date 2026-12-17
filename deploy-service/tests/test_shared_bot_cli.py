import io
import re
import time

import pytest
from fastapi.testclient import TestClient

from deploy_service import cli
from deploy_service.app import build_app
from deploy_service.telegram import FakeForwarder

H = {"X-Requested-With": "deploy-ui"}


def start_msg(uid, token, chat=None):
    return {"update_id": 1, "message": {"text": f"/start login_{token}", "from": {"id": uid, "first_name": "Аня"}, "chat": {"id": chat or uid}}}


def panel_token(env):
    c = TestClient(build_app(env.core))
    s = c.post("/api/auth/start", headers=H).json()
    return s, re.search(r"login_(\S+)", s["link"]).group(1)


# ---------- общий бот: панель слушает и пересылает чужие входы приложению
def test_unknown_token_is_forwarded_and_panel_stays_silent(env):
    fwd = env.core.login.forwarder = FakeForwarder()
    upd = start_msg(111, "app-token-not-ours")
    assert env.core.login.handle_update(upd) == "forwarded"
    assert fwd.sent == [upd] and env.gw.sent == []


def test_panel_login_is_handled_locally_and_not_forwarded(env):
    fwd = env.core.login.forwarder = FakeForwarder()
    s, token = panel_token(env)
    assert env.core.login.handle_update(start_msg(111, token)) == "handled"
    assert fwd.sent == [] and len(env.gw.sent) == 1
    pick = next(d for row in env.gw.sent[-1]["buttons"] for t, d in row if t == s["code"])
    cb = {"callback_query": {"id": "1", "from": {"id": 111}, "data": pick, "message": {"chat": {"id": 111}}}}
    assert env.core.login.handle_update(cb) == "handled" and fwd.sent == []
    assert env.core.login.poll(s["attempt_id"])["status"] == "approved"


def test_foreign_callback_is_forwarded_without_panel_answering(env):
    fwd = env.core.login.forwarder = FakeForwarder()
    answered = []
    env.gw.answer_callback = lambda cid: answered.append(cid)
    cb = {"callback_query": {"id": "9", "from": {"id": 111}, "data": "c:someappattempt:1234", "message": {"chat": {"id": 111}}}}
    assert env.core.login.handle_update(cb) == "forwarded" and fwd.sent == [cb] and answered == []   # ответит приложение


def test_random_text_and_garbage_callbacks_never_forwarded(env):
    fwd = env.core.login.forwarder = FakeForwarder()
    assert env.core.login.handle_update({"message": {"text": "привет, открой доступ", "from": {"id": 111}, "chat": {"id": 111}}}) == "ignored"
    assert env.core.login.handle_update({"callback_query": {"id": "1", "from": {"id": 111}, "data": "x:y", "message": {"chat": {"id": 111}}}}) == "ignored"
    assert env.core.login.handle_update({"edited_message": {}}) == "ignored"
    assert fwd.sent == []


def test_forward_failure_tells_the_user(env):
    env.core.login.forwarder = FakeForwarder(ok=False)
    env.core.login.handle_update(start_msg(111, "app-token"))
    assert "недоступно" in env.gw.sent[-1]["text"]


def test_without_sharing_unknown_tokens_are_ignored(env):
    assert env.core.login.forwarder is None
    assert env.core.login.handle_update(start_msg(111, "app-token")) == "ignored" and env.gw.sent == []


def test_non_admin_with_panel_token_is_denied_not_forwarded(env):
    fwd = env.core.login.forwarder = FakeForwarder()
    _, token = panel_token(env)
    assert env.core.login.handle_update(start_msg(999, token)) == "handled" and fwd.sent == [] and env.gw.sent == []


# ---------- вход по одноразовой ссылке из командной строки
def test_cli_link_is_one_time_expiring_and_admin_only(env):
    login = env.core.login
    token = login.create_cli_link(111)
    assert login.redeem_cli(token) == 111 and login.redeem_cli(token) is None            # одноразово
    t2 = login.create_cli_link(222)
    env.store.execute("UPDATE login_attempts SET expires=? WHERE status='cli'", (time.time() - 1,))
    assert login.redeem_cli(t2) is None                                                  # просрочена
    with pytest.raises(ValueError):
        login.create_cli_link(999)                                                       # не админ
    t3 = login.create_cli_link(333)
    env.store.execute("DELETE FROM admins WHERE tg_id=333")
    assert login.redeem_cli(t3) is None                                                  # админа уже нет
    assert login.redeem_cli("garbage") is None
    assert login.redeem_cli(login.create_cli_link(111)[:-2] + "xx") is None


def test_cli_login_endpoint_sets_session_cookie_once(env):
    token = env.core.login.create_cli_link(111)
    c = TestClient(build_app(env.core), base_url="http://testserver")
    assert c.post("/api/auth/cli-login", json={"token": "nope"}, headers=H).status_code == 400
    r = c.post("/api/auth/cli-login", json={"token": token}, headers=H)
    cookie = r.headers["set-cookie"].lower()
    assert r.status_code == 200 and "httponly" in cookie and "samesite=strict" in cookie
    assert c.get("/api/me").json()["tg_id"] == 111
    assert TestClient(build_app(env.core)).post("/api/auth/cli-login", json={"token": token}, headers=H).status_code == 400   # повторно нельзя
    journal = " ".join(j["detail"] for j in env.store.all("SELECT detail FROM journal"))
    assert token not in journal                                                          # токен в журнал не пишется


def test_cli_prints_login_url_and_needs_admin_when_several(monkeypatch, tmp_path):
    for k, v in {"DEPLOY_SECRET_KEY": "k" * 40, "DEPLOY_ADMIN_TG_IDS": "111", "DEPLOY_DATA_DIR": str(tmp_path), "BASE_DOMAIN": "ping2ing.ru"}.items():
        monkeypatch.setenv(k, v)
    out = io.StringIO()
    assert cli.main(["login-link"], out=out) == 0
    url = out.getvalue().strip()
    assert re.fullmatch(r"https://diploy\.ping2ing\.ru/#/cli-login\?token=[A-Za-z0-9_-]{20,}", url)
    # админы живут в SQLite: добавляем второго, теперь нужно указать --admin
    from deploy_service.store import Store
    from deploy_service.config import Settings
    s = Store(Settings.from_env().db_path)
    s.execute("INSERT OR IGNORE INTO admins(tg_id,name,added_at) VALUES(222,'',0)")
    assert cli.main(["login-link"], out=io.StringIO()) == 2
    assert cli.main(["login-link", "--admin", "222"], out=io.StringIO()) == 0
    assert cli.main(["login-link", "--admin", "999"], out=io.StringIO()) == 2

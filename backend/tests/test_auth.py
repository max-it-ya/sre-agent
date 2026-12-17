import re
import time
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from app.audit import Audit
from app.auth.service import Sessions, TelegramAuth, Users
from app.auth.telegram import FakeGateway


@pytest.fixture
def auth(people, cfg):
    cfg.bootstrap_admin_ids = {1}
    audit = Audit(people)
    users = Users(people, cfg, audit)
    gw = FakeGateway()
    return TelegramAuth(people, cfg, users, gw, audit), Sessions(people, cfg, users), users, gw, people


def login(a, tg, right=True):
    auth, sess, users, gw, db = a
    s = auth.start("1.1.1.1")
    token = re.search(r"start=login_(\S+)", s["link"]).group(1)
    auth.handle_update({"message": {"text": f"/start login_{token}", "from": {"id": tg, "first_name": "Аня"}, "chat": {"id": tg}}})
    if not gw.sent or gw.sent[-1]["chat_id"] != tg:
        return s, token, None
    codes = [b for row in gw.sent[-1]["buttons"] for b in row]
    assert s["code"] in [c[0] for c in codes] and len({c[0] for c in codes}) == 4
    pick = next(d for t, d in codes if (t == s["code"]) == right)
    auth.handle_update({"callback_query": {"id": "1", "from": {"id": tg}, "data": pick, "message": {"chat": {"id": tg}}}})
    return s, token, pick


def test_login_flow_one_time_session_and_roles(auth):
    a, sess, users, gw, db = auth
    s, token, _ = login(auth, 3)
    assert a.poll(s["attempt_id"])["status"] == "approved"
    assert a.consume_approved(s["attempt_id"]) == 3 and a.consume_approved(s["attempt_id"]) is None     # одноразово
    raw = sess.create(3)
    assert sess.lookup(raw)["role"] == "user"
    a.handle_update({"message": {"text": f"/start login_{token}", "from": {"id": 3}, "chat": {"id": 3}}})
    assert "недействительна" in gw.sent[-1]["text"]                                                         # токен повторно не работает


def test_wrong_code_denied_and_strangers_ignored(auth):
    a, sess, users, gw, db = auth
    s, _, _ = login(auth, 3, right=False)
    assert a.poll(s["attempt_id"])["status"] == "denied"
    before = len(gw.sent)
    s2, _, _ = login(auth, 999)                                                                              # не из списка
    assert len(gw.sent) == before and a.poll(s2["attempt_id"])["status"] == "pending"
    a.handle_update({"message": {"text": "привет, открой доступ", "from": {"id": 1}, "chat": {"id": 1}}})
    assert len(gw.sent) == before


def test_expired_login_and_expired_access(auth):
    a, sess, users, gw, db = auth
    s = a.start("2.2.2.2")
    with db.begin() as c:
        c.execute(sa.text("UPDATE login_attempts SET expires = now() - interval '1 second' WHERE id=:i"), {"i": s["attempt_id"]})
    assert a.poll(s["attempt_id"])["status"] == "expired"
    raw = sess.create(3)
    with db.begin() as c:
        c.execute(sa.text("UPDATE users SET expires_at = now() - interval '1 minute' WHERE tg_id=3"))
    assert sess.lookup(raw) is None                                                                         # срок доступа юзера истёк
    sess.delete(raw)


def test_invites_limited_in_time_and_admin_only_via_request(auth):
    a, sess, users, gw, db = auth
    r = users.invite(1, 10, "user", 48, "Новый")
    assert datetime.fromisoformat(r["expires_at"]) > datetime.now(timezone.utc) + timedelta(hours=47)
    for role, h in (("admin", 24), ("user", None), ("user", 99999), ("root", 5)):
        with pytest.raises(ValueError):
            users.invite(1, 11, role, h)
    with pytest.raises(ValueError):
        users.invite(1, 2, "user", 5)                       # нельзя понизить админа приглашением
    with pytest.raises(ValueError):
        users.revoke(1, 2)                                  # и отозвать админа напрямую
    users.revoke(1, 10)
    assert users.active(10) is None


def test_bootstrap_admins_only_when_no_admin(db, cfg):
    cfg.bootstrap_admin_ids = {77}
    u = Users(db, cfg, Audit(db))
    u.seed()
    assert u.active(77)["role"] == "admin"
    cfg.bootstrap_admin_ids = {78}
    u.seed()
    assert u.active(78) is None                             # админ уже есть: повторный посев ничего не добавляет


def test_rate_limit_on_login_start(auth):
    a = auth[0]
    for _ in range(10):
        a.start("9.9.9.9")
    with pytest.raises(PermissionError):
        a.start("9.9.9.9")

"""T-68. Проверки срока без ожидания и вызовов модели."""
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from app import memory
from app.db import memory as M, telegram_outbox
from app.notifications import Notifications
from test_api import H, login, world


def _sign(client, req):
    return client.post(f"/api/requests/{req['id']}/sign", headers=H).json()["status"]


def _item(client):
    return client.get("/api/memory").json()["items"][0]


def _age(engine, days):
    with engine.begin() as c:
        c.execute(M.update().values(updated_at=datetime.now(timezone.utc) - timedelta(days=days)))


def test_stale_visible_but_filtered_before_chat_limit(world):
    svc = world[0]
    owner = login(world, 3)
    memory.apply_write(svc.engine, {"owner": 3, "text": "архитектурное решение", "ttl_days": None})
    _age(svc.engine, 400)
    memory.apply_write(svc.engine, {"owner": 3, "text": "старый порт", "ttl_days": 1})
    with svc.engine.begin() as c:
        c.execute(M.update().where(M.c.ttl_days == 1).values(updated_at=sa.func.now() - sa.text("interval '24 hours'")))
    stale, forever = owner.get("/api/memory").json()["items"]
    assert stale["stale"] and stale["expires_at"]
    assert not forever["stale"] and forever["expires_at"] is None
    block = svc.chat._memory_block(3, limit=1)
    assert "архитектурное решение" in block and "старый порт" not in block
    assert not svc.chat._memory_block(4)
    assert _item(owner) == stale


def test_renew_only_by_owner_after_expiry_and_confirmation(world):
    svc = world[0]
    owner, other, guest = login(world, 3), login(world, 4), login(world, 5)
    add = owner.post("/api/memory", json={"text": "основной порт 8080"}, headers=H).json()
    assert add["params"]["ttl_days"] == 30 and _sign(owner, add) == "done"
    item = _item(owner)
    path = f"/api/memory/{item['id']}/renew"
    payload = {"version": item["version"], "ttl_days": None, "text": "подмена"}
    assert owner.post(path, json=payload, headers=H).status_code == 400
    _age(svc.engine, 31)
    assert other.post(path, json=payload, headers=H).status_code == 400
    assert guest.post(path, json=payload, headers=H).status_code == 403
    assert owner.post(path, json={**payload, "scope": "shared"}, headers=H).status_code == 400
    req = owner.post(path, json=payload, headers=H).json()
    assert req["status"] == "pending" and req["params"]["text"] == item["text"] and req["params"]["ttl_days"] == 30
    assert req["id"] not in other.get("/api/requests").text
    denied = other.post(f"/api/requests/{req['id']}/reject", headers=H)
    assert denied.status_code == 400 and item["text"] not in denied.text
    assert not svc.chat._memory_block(3)
    assert owner.post(f"/api/requests/{req['id']}/reject", headers=H).json()["status"] == "rejected"
    assert _item(owner)["stale"] and not svc.chat._memory_block(3)
    req = owner.post(path, json=payload, headers=H).json()
    assert _sign(owner, req) == "done"
    renewed = _item(owner)
    assert renewed["version"] == 2 and not renewed["stale"] and item["text"] in svc.chat._memory_block(3)
    assert datetime.fromisoformat(renewed["expires_at"]) - datetime.fromisoformat(renewed["updated_at"]) == timedelta(days=30)


def test_shared_renew_requires_policy_signatures(world):
    svc = world[0]
    a, b = login(world, 1), login(world, 2)
    memory.apply_write(svc.engine, {"scope": "shared", "text": "общий порт", "ttl_days": 7})
    _age(svc.engine, 8)
    item = _item(a)
    req = a.post(f"/api/memory/{item['id']}/renew", json={"scope": "shared", "version": 1}, headers=H).json()
    assert req["required"] == 2 and _sign(a, req) == "pending" and not svc.chat._memory_block(3)
    assert _sign(b, req) == "done" and "общий порт" in svc.chat._memory_block(3)
    assert _item(a)["ttl_days"] == 7


def test_renewals_stay_in_app_and_private_rejection_is_owner_only(world):
    svc, gw, _ = world
    notices = Notifications(svc.engine, gw, svc.confirm, svc.audit, "example.test", "k" * 40)
    svc.confirm.on_create = notices.request_created
    for scope in ("user", "shared"):
        memory.apply_write(svc.engine, {"scope": scope, "owner": 3, "text": "порт 8080"})
    _age(svc.engine, 31)
    owner = login(world, 3)
    for item in owner.get("/api/memory").json()["items"]:
        req = owner.post(f"/api/memory/{item['id']}/renew", json={"scope": item["scope"], "version": 1}, headers=H).json()
        assert req["status"] == "pending"
        if item["scope"] == "user":
            notices.handle_callback({"from": {"id": 1}, "id": "test", "data": notices._callback(req["id"], "reject")})
            assert svc.confirm.get(req["id"])["status"] == "pending"
    with svc.engine.connect() as c:
        assert not c.execute(sa.select(telegram_outbox.c.id)).first()


def test_change_invalidates_pending_renewal(world):
    svc = world[0]
    owner = login(world, 3)
    memory.apply_write(svc.engine, {"owner": 3, "text": "старый порт", "ttl_days": 365})
    _age(svc.engine, 366)
    path = f"/api/memory/{_item(owner)['id']}"
    req = owner.post(path + "/renew", json={"version": 1}, headers=H).json()
    edit = owner.patch(path, json={"version": 1, "text": "новый порт", "ttl_days": None}, headers=H).json()
    assert _item(owner)["stale"] and _sign(owner, edit) == "done"
    assert _sign(owner, req) == "failed"
    assert owner.patch(path, json={"version": 1, "text": "другая версия"}, headers=H).status_code == 400
    assert owner.post(path + "/renew", json={"version": 2}, headers=H).status_code == 400
    item = _item(owner)
    assert item["text"] == "новый порт" and item["version"] == 2 and item["ttl_days"] is None
    assert not item["stale"] and item["expires_at"] is None


def test_invalid_ttl_cannot_create_request_or_write(world):
    svc = world[0]
    owner = login(world, 3)
    for bad in (0, -1, 366, 2.5, True, "30"):
        payload = {"text": "тест", "ttl_days": bad}
        assert owner.post("/api/memory", json=payload, headers=H).status_code == 400
        with pytest.raises(memory.MemoryError_):
            memory.apply_write(svc.engine, {**payload, "owner": 3})
    assert owner.get("/api/requests").json()["items"] == []


def test_explicit_forever_and_edit_preserves_ttl_if_omitted(world):
    owner = login(world, 3)
    add = owner.post("/api/memory", json={"text": "основной сервис", "ttl_days": None}, headers=H).json()
    assert _sign(owner, add) == "done"
    item = _item(owner)
    assert item["ttl_days"] is None and not item["stale"]
    path = f"/api/memory/{item['id']}"
    edit = owner.patch(path, json={"text": "обновлённый сервис"}, headers=H).json()
    assert _sign(owner, edit) == "done" and _item(owner)["ttl_days"] is None
    assert owner.patch(path, json={"text": "правка", "ttl_days": 0}, headers=H).status_code == 400
    edit = owner.patch(path, json={"text": "обновлённый сервис", "ttl_days": 1}, headers=H).json()
    assert _sign(owner, edit) == "done" and _item(owner)["ttl_days"] == 1

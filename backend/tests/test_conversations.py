import sqlalchemy as sa

from app import conversations as cv
from app.chat import Chat
from test_api import H, login, world  # noqa: F401


def mk(world, tg=3, text="Как проверить лимит памяти контейнера?"):
    c = login(world, tg)
    cid = c.post("/api/conversations", headers=H).json()["id"]
    r = c.post("/api/chat", json={"message": text, "conversation_id": cid}, headers=H)
    assert r.status_code == 200
    return c, cid


def titles(c, **q):
    return [x["title"] for x in c.get("/api/conversations", params=q).json()["items"]]


def test_autotitle_rename_pin_archive_and_search(world):
    c, cid = mk(world)
    assert titles(c) == ["Как проверить лимит памяти контейнера?"]
    assert c.patch(f"/api/conversations/{cid}", json={"title": "  Лимит   памяти "}, headers=H).status_code == 200
    assert titles(c) == ["Лимит памяти"] and c.patch(f"/api/conversations/{cid}", json={"title": " "}, headers=H).status_code == 400
    c2 = c.post("/api/conversations", headers=H).json()["id"]
    c.post("/api/chat", json={"message": "Что с логами nginx?", "conversation_id": c2}, headers=H)
    assert titles(c)[0] == "Что с логами nginx?"                                         # свежий выше
    c.patch(f"/api/conversations/{cid}", json={"pinned": True}, headers=H)
    assert titles(c)[0] == "Лимит памяти"                                                  # закреплённый всегда сверху
    assert titles(c, q="nginx") == ["Что с логами nginx?"] and titles(c, q="лимит") == ["Лимит памяти"]
    assert titles(c, q="100%_") == []                                                      # спецсимволы не работают как шаблон
    c.patch(f"/api/conversations/{cid}", json={"archived": True}, headers=H)
    assert "Лимит памяти" not in titles(c) and titles(c, state="archived") == ["Лимит памяти"]
    assert c.get(f"/api/conversations/{cid}/messages").status_code == 200
    assert c.post(f"/api/conversations/clear-archive", headers=H).json()["moved"] == 1
    assert titles(c, state="trash") == ["Лимит памяти"]


def test_trash_restore_forever_and_costs_preserved(world):
    c, cid = mk(world)
    before = c.get("/api/costs").json()
    assert before["total_tokens"] > 0
    assert c.delete(f"/api/conversations/{cid}?forever=1", headers=H).status_code == 400     # сначала корзина
    assert c.delete(f"/api/conversations/{cid}", headers=H).status_code == 200
    assert titles(c) == [] and c.post("/api/chat", json={"message": "ещё", "conversation_id": cid}, headers=H).status_code == 404
    assert c.post(f"/api/conversations/{cid}/restore", headers=H).status_code == 200 and len(titles(c)) == 1
    c.delete(f"/api/conversations/{cid}", headers=H)
    assert c.delete(f"/api/conversations/{cid}?forever=1", headers=H).status_code == 200
    assert titles(c, state="trash") == [] and c.get(f"/api/conversations/{cid}/messages").status_code == 404
    after = c.get("/api/costs").json()
    assert after["total_tokens"] == before["total_tokens"] and after["total_cost"] == before["total_cost"]    # расход не пропал


def test_trash_expires_after_30_days(world):
    c, cid = mk(world)
    c.delete(f"/api/conversations/{cid}", headers=H)
    with world[0].engine.begin() as conn:
        conn.execute(sa.text("update conversations set deleted_at = now() - interval '31 days'"))
    assert titles(c, state="trash") == []
    with world[0].engine.connect() as conn:
        assert conn.execute(sa.text("select count(*) from messages")).scalar() == 0
        assert conn.execute(sa.text("select purged from conversations")).scalar() is True


def test_only_owner_manages_and_admin_reads_via_audit_only(world):
    owner, cid = mk(world, 3)
    other, admin = login(world, 4), login(world, 1)
    for call in (lambda: other.patch(f"/api/conversations/{cid}", json={"pinned": True}, headers=H), lambda: other.delete(f"/api/conversations/{cid}", headers=H),
                 lambda: other.get(f"/api/conversations/{cid}/messages"), lambda: admin.get(f"/api/conversations/{cid}/messages")):
        assert call().status_code in (400, 404)
    assert titles(admin) == []                                                              # в своём списке админ чужого не видит
    assert other.get("/api/audit/conversations").status_code == 403
    assert admin.get("/api/audit/conversations").json()["items"][0]["owner"] == 3
    assert admin.get(f"/api/audit/conversations/{cid}/messages").json()["items"]
    with world[0].engine.connect() as conn:
        assert conn.execute(sa.text("select count(*) from audit_log where name='audit_read'")).scalar() == 1

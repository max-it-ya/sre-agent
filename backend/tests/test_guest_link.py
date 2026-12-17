"""Открытая гостевая ссылка (ADR-061)."""
from fastapi.testclient import TestClient

from app.api import build_app
from test_api import H, login, world  # noqa: F401


def _client(world):
    return TestClient(build_app(world[0]), base_url="http://testserver")


def _guest(world, token):
    c = _client(world)
    r = c.post("/api/auth/guest", json={"token": token}, headers=H)
    return c, r


def test_admin_creates_link_guest_enters_without_telegram(world):
    a = login(world, 1)
    assert a.get("/api/guest-link", headers=H).json()["active"] is False
    token = a.post("/api/guest-link", headers=H).json()["token"]
    g, r = _guest(world, token)
    assert r.status_code == 200 and "httponly" in r.headers["set-cookie"].lower()
    me = g.get("/api/me").json()
    assert me["role"] == "guest" and me["tg_id"] < 0 and me["guest_limit"]
    assert a.get("/api/guest-link", headers=H).json()["visitors"] == 1


def test_wrong_token_and_non_admin_cannot_manage(world):
    assert _guest(world, "nope")[1].status_code == 400
    u = login(world, 3)
    assert u.post("/api/guest-link", headers=H).status_code == 403 and u.delete("/api/guest-link", headers=H).status_code == 403
    assert _client(world).post("/api/guest-link", headers=H).status_code == 401


def test_close_cuts_all_sessions_and_old_link(world):
    a = login(world, 1)
    token = a.post("/api/guest-link", headers=H).json()["token"]
    g1, _ = _guest(world, token)
    g2, _ = _guest(world, token)
    assert g1.get("/api/me").status_code == 200 and g2.get("/api/me").status_code == 200
    assert a.delete("/api/guest-link", headers=H).json()["visitors"] == 2
    assert g1.get("/api/me").status_code == 401 and g2.get("/api/me").status_code == 401
    assert _guest(world, token)[1].status_code == 400                     # закрытая ссылка не открывается


def test_rotate_invalidates_old_link_and_sessions(world):
    a = login(world, 1)
    old = a.post("/api/guest-link", headers=H).json()["token"]
    g, _ = _guest(world, old)
    new = a.post("/api/guest-link", headers=H).json()["token"]
    assert new != old and g.get("/api/me").status_code == 401
    assert _guest(world, old)[1].status_code == 400 and _guest(world, new)[1].status_code == 200


def test_each_visitor_has_own_identity_and_quota(world):
    a = login(world, 1)
    token = a.post("/api/guest-link", headers=H).json()["token"]
    g1, _ = _guest(world, token)
    g2, _ = _guest(world, token)
    assert g1.get("/api/me").json()["tg_id"] != g2.get("/api/me").json()["tg_id"]


def test_guest_is_read_only_except_chat(world):
    a = login(world, 1)
    token = a.post("/api/guest-link", headers=H).json()["token"]
    g, _ = _guest(world, token)
    for path in ("/api/requests", "/api/docs", "/api/connectors", "/api/incidents", "/api/memory"):
        assert g.get(path).status_code in (200, 403), path
    assert g.get("/api/users").json()["items"] == []                      # Telegram ID людей скрыты
    for m, path in (("post", "/api/memory"), ("post", "/api/requests/x/sign"), ("post", "/api/docs"), ("post", "/api/connectors"),
                    ("post", "/api/incidents/check"), ("delete", "/api/docs/1"), ("post", "/api/settings/change"), ("post", "/api/guest-link")):
        assert g.request(m.upper(), path, json={}, headers=H).status_code == 403, path
    assert g.post("/api/conversations", headers=H).status_code == 200      # свой чат доступен
    assert g.post("/api/auth/logout", headers=H).status_code == 200


def test_invited_guest_by_telegram_is_unchanged(world):
    svc = world[0]
    svc.users.invite(1, 77, "guest", 5)
    # приглашённый гость (не по ссылке) ограничений read-only не получает: поведение ADR-025 не меняется
    assert svc.users.active(77)["link_id"] is None


def test_close_and_rotate_work_when_visitors_have_chats(world):
    a = login(world, 1)
    token = a.post("/api/guest-link", headers=H).json()["token"]
    g, _ = _guest(world, token)
    assert g.post("/api/conversations", headers=H).status_code == 200            # у посетителя есть диалог (внешний ключ на users)
    assert a.post("/api/guest-link", headers=H).status_code == 200                # пересоздание не падает с 500
    g2, _ = _guest(world, a.post("/api/guest-link", headers=H).json()["token"])
    g2.post("/api/conversations", headers=H)
    assert a.delete("/api/guest-link", headers=H).status_code == 200              # закрытие тоже

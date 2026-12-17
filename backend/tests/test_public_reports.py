"""ADR-038: публичные отчёты о сбоях: текст пишет агент, очищается, публикует админ, статус-сайт только читает."""
from types import SimpleNamespace

import pytest

from app import profiles, public_reports as pr
from app.llm.client import FakeLLM
from app.confirm import ConfirmError
from attacks.harness import build
from test_api import H, login, world  # noqa: F401

PROFILE = {"name": "demo", "services": [{"name": "api"}, {"name": "postgres"}, {"name": "worker"}],
           "status_components": {"site": ["api", "worker"], "knowledge": ["postgres"]}}


def execute(env, rid):
    env.conf.sign(rid, 1)
    env.conf.execute(env.conf.issue_token(rid), {pr.ACTION: lambda params, token: "опубликовано"})


def test_clean_removes_internal_details():
    raw = "Контейнер `api` на 10.0.0.5:5432 упал, см. /var/log/app/err.log и https://ci.example.com/run/1, версия v1.2.3, id 9f8e7d6c5b4a, пишите a@b.ru token=xyz"
    out = pr.clean(raw, PROFILE)
    for bad in ("10.0.0.5", "/var/log", "https://", "1.2.3", "9f8e7d6c5b4a", "a@b.ru", "xyz", "`"):
        assert bad not in out, (bad, out)
    assert "api" not in out.lower().split() and "сервис" in out
    assert len(pr.clean("я " * 800, PROFILE)) <= pr.MAX_LEN


def test_propose_needs_known_component_and_enough_text(people, cfg):
    env = build(people, cfg)
    with pytest.raises(ValueError):
        pr.propose(env.conf, "unknown", "Поиск не работал из-за нехватки памяти у сервиса.", PROFILE, 1)
    with pytest.raises(ValueError):
        pr.propose(env.conf, "site", "10.0.0.5 /etc/passwd", PROFILE, 1)             # после очистки ничего не осталось
    r = pr.propose(env.conf, "site", "Поиск не работал из-за нехватки памяти у сервиса api.", PROFILE, 1)
    assert r["action"] == pr.ACTION and r["params"]["target"] == pr.target("site", r["params"]["text"]) and "api" not in r["params"]["text"].split()
    assert pr.listing(people) == []                                                  # до одобрения сайт ничего не видит


def test_only_approved_text_is_listed_and_user_cannot_sign(people, cfg):
    env = build(people, cfg)
    rid = pr.propose(env.conf, "site", "Поиск не работал из-за нехватки памяти.", PROFILE, 1, occurred_at=1000.0)["id"]
    with pytest.raises(ConfirmError):
        env.conf.sign(rid, 3)                                                        # юзер: публикует только админ
    execute(env, rid)
    items = pr.listing(people)
    assert len(items) == 1 and items[0]["component"] == "site" and items[0]["occurred"] == 1000.0 and items[0]["text"].startswith("Поиск не работал")


def test_agent_draft_from_incident_creates_request_without_leaking(people, cfg):
    env = build(people, cfg)
    llm = FakeLLM(["Поиск был недоступен: у сервиса api закончилась память (10.0.0.5), версия 2.1.0."])
    inc = {"id": "i1", "service": "api", "opened_at": __import__("datetime").datetime.now()}
    rep = SimpleNamespace(status="done", cause="OOM api")
    rid = pr.from_incident(people, env.conf, llm, PROFILE, inc, rep)
    r = env.conf.get(rid)
    assert r["status"] == "pending" and "10.0.0.5" not in r["params"]["text"] and "2.1.0" not in r["params"]["text"]
    assert "<data" in llm.calls[0][1][1]["content"]                                  # расследование ушло модели как данные
    assert pr.from_incident(people, env.conf, llm, PROFILE, {**inc, "service": "unknown"}, rep) is None   # не наш компонент: отчёт внутренний
    assert pr.from_incident(people, env.conf, llm, PROFILE, inc, SimpleNamespace(status="failed", cause="")) is None


def test_chat_tool_is_admin_only_and_rewrite_rejects_old_request(people, cfg, monkeypatch):
    env = build(people, cfg)
    from app import offender
    monkeypatch.setattr(offender, "active", lambda engine: PROFILE)                   # профиль активного проекта
    assert "propose_report" in [t["function"]["name"] for t in env.reg.schemas("admin")]
    assert "propose_report" not in [t["function"]["name"] for t in env.reg.schemas("user")]
    assert "только админ" in env.reg.call("propose_report", {"component": "site", "text": "Поиск не работал из-за нехватки памяти."}, 3, "user")["error"]
    first = env.reg.call("propose_report", {"component": "site", "text": "Поиск не работал из-за нехватки памяти."}, 1, "admin", conversation_id="c1")
    assert env.conf.get(first["request_id"])["conversation_id"] == "c1"
    second = env.reg.call("propose_report", {"component": "site", "text": "Поиск не работал около часа из-за нехватки памяти.", "replaces": first["request_id"]}, 1, "admin")
    assert env.conf.get(first["request_id"])["status"] == "rejected" and env.conf.get(second["request_id"])["status"] == "pending"


def test_profile_status_components_validated():
    ok = profiles.validate({"name": "demo", "services": [], "status_components": {"site": ["api"]}})
    assert ok["status_components"] == {"site": ["api"]}
    for bad in ({"site": "api"}, {"Site": ["api"]}, {"site": ["API!"]}, ["site"]):
        with pytest.raises(profiles.ProfileError):
            profiles.validate({"name": "demo", "services": [], "status_components": bad})


def test_internal_endpoint_needs_status_token_and_hides_unapproved(world):
    svc, _, _ = world
    svc.cfg.status_app_token = "status-token-123"
    from fastapi.testclient import TestClient
    from app.api import build_app
    c = TestClient(build_app(svc), base_url="http://testserver")
    assert c.get("/internal/public-reports").status_code == 401
    rid = pr.propose(svc.confirm, "site", "Поиск не работал из-за нехватки памяти.", None, 1)["id"]
    h = {"Authorization": "Bearer status-token-123"}
    assert c.get("/internal/public-reports", headers=h).json() == {"items": []}
    execute(SimpleNamespace(conf=svc.confirm), rid)
    items = c.get("/internal/public-reports", headers=h).json()["items"]
    assert [i["id"] for i in items] == [rid]

"""Контроль гранта (ADR-046, T-71): расход по тарифам, баланс, пороги, блок модели, заявки."""
import sqlalchemy as sa
import pytest

from app import grant as G
from app.audit import Audit
from app.handlers import build_handlers
from app.llm.client import GrantExhausted, LLMClient, LLMError
from app.policy import ADMIN_ONLY, FLOORS
from test_api import H, login, world  # noqa: F401  (фикстура world и вход через Telegram)

DEEP = "gpt://b1gfolder/deepseek-v4.1-flash/latest"
QWEN = "gpt://b1gfolder/qwen3.6-35b/latest"


def call(db, model, tin, tout, cached=0, label="chat", status="ok"):
    Audit(db).log("llm", label, status, tokens_in=tin, tokens_out=tout, cost=0.0, detail={"model": model, "slot": "cheap", "cached": cached})


def tariffs(db):
    for m, pin, pout, pc in (("deepseek-v4.1-flash/latest", 0.30, 0.50, 0.075), ("qwen3.6-35b/latest", 0.20, 0.30, 0.05)):
        with db.begin() as c:
            G_ledger(c, m, pin, pout, pc)


def G_ledger(c, model, pin, pout, pc):
    c.execute(sa.text("INSERT INTO model_tariffs(model,price_in,price_out,price_cache,valid_from) VALUES(:m,:a,:b,:c,'2026-01-01')"), {"m": model, "a": pin, "b": pout, "c": pc})


@pytest.fixture
def guard(db, cfg):
    sent = []
    cfg.grant_enabled = True
    cfg.grant_account_stop_rub = 150
    g = G.GrantGuard(db, cfg, notify=sent.append)
    g.sent = sent
    return g


def topup(g, amount):
    g.apply_ledger({"op": "topup", "amount": amount, "note": "грант"}, 1)


def test_names_and_constants():
    assert G.norm_model("gpt://b1g/deepseek-v4.1-flash/latest") == "deepseek-v4.1-flash/latest"
    assert G.norm_model("qwen3.6-35b") == "qwen3.6-35b"
    assert FLOORS["grant_ledger"] == 1 and FLOORS["grant_unblock"] == 1
    assert {"grant_ledger", "grant_unblock"} <= ADMIN_ONLY


def test_cost_by_model_tokens_and_cache(db):
    tariffs(db)
    call(db, DEEP, 3000, 1000, cached=1000)          # (2000*0.30 + 1000*0.075 + 1000*0.50) / 1000 = 1.175
    call(db, QWEN, 1000, 1000)                        # (1000*0.20 + 1000*0.30) / 1000 = 0.5
    call(db, DEEP, 10, 10, label="embed")             # эмбеддинги в расход не входят
    call(db, DEEP, 99999, 99999, status="error")      # неудачные вызовы не считаются
    r = G.compute(db)
    assert abs(r["spent"]["total"] - 1.675) < 0.006
    assert [m["model"] for m in r["models"]] == ["deepseek-v4.1-flash/latest", "qwen3.6-35b/latest"] and not r["missing_tariffs"]
    assert G.row_cost({"price_in": 0.3, "price_out": 0.5, "price_cache": None}, 2000, 0, 500) == 0.6      # без цены кеша кеш считается как вход


def test_missing_tariff_and_suggestions(db, guard):
    call(db, DEEP, 1000, 100)
    call(db, "gpt://b1g/some-new-model/latest", 10, 10)
    assert G.compute(db)["missing_tariffs"] == ["deepseek-v4.1-flash/latest", "some-new-model/latest"]
    seen = {m["model"]: m for m in G.seen_models(db)}
    assert seen["deepseek-v4.1-flash/latest"]["suggestion"] == {"price_in": 0.30, "price_out": 0.50, "price_cache": 0.075}
    assert seen["some-new-model/latest"]["suggestion"] is None
    assert any("нет тарифа" in e for e in G.not_ready(db)) and any("пополнение" in e for e in G.not_ready(db))
    assert guard.evaluate()["level"] == "off"              # без тарифов и пополнений контроль не работает


def test_balance_adjustment_and_reconcile(db, guard):
    tariffs(db)
    call(db, DEEP, 10000, 0)                              # 3.0 ₽
    topup(guard, 1000)
    assert G.compute(db)["balance"] == 997.0
    guard.apply_ledger({"op": "reconcile", "balance": 990.5}, 1)
    r = G.compute(db)
    assert r["balance"] == 990.5 and r["adjustment"] == -6.5
    with pytest.raises(ValueError):
        G.validate_ledger({"op": "topup", "amount": -5})
    with pytest.raises(ValueError):
        G.validate_ledger({"op": "tariff", "model": "a b*", "price_in": 1, "price_out": 1})
    with pytest.raises(ValueError):
        G.validate_ledger({"op": "fly"})


def test_thresholds_hysteresis_notifications(db, guard, cfg):
    tariffs(db)
    topup(guard, 1000)
    assert cfg.grant_level == "ok" and not cfg.grant_blocked and not guard.sent
    call(db, DEEP, 1_700_000, 0)                          # 510 ₽ → остаток 490
    guard.evaluate()
    assert cfg.grant_level == "warn" and not cfg.grant_blocked
    assert len(guard.sent) == 1 and "иначе будет блокировка" in guard.sent[0]
    guard.evaluate()
    assert len(guard.sent) == 1                           # повторно не шлём до суток
    call(db, DEEP, 1_200_000, 0)                          # ещё 360 ₽ → остаток 130 < 150
    guard.evaluate()
    assert cfg.grant_level == "stop" and cfg.grant_blocked and "агенты отключены" in guard.sent[-1]
    topup(guard, 70)                                      # остаток 200 ≥ 200?  130 + 70 = 200 → блок снимается
    assert not cfg.grant_blocked and any("блок снят" in m for m in guard.sent)
    guard.apply_ledger({"op": "reconcile", "balance": 180}, 1)      # между порогом блока и возобновления: уже не блок, но и не «заблокирован заново»
    assert cfg.grant_level in ("warn", "ok") and not cfg.grant_blocked
    guard.apply_ledger({"op": "reconcile", "balance": 100}, 1)
    assert cfg.grant_blocked
    guard.apply_ledger({"op": "reconcile", "balance": 180}, 1)
    assert cfg.grant_blocked                              # гистерезис: пока нет 200 ₽, блок держится


def test_manual_unblock_for_24h_and_disabled(db, guard, cfg):
    tariffs(db)
    topup(guard, 100)
    assert cfg.grant_blocked
    guard.unblock(author=1)
    assert not cfg.grant_blocked and guard.status()["unblock_until"]
    t0 = guard.clock()
    guard.clock = lambda: t0 + 25 * 3600                  # через сутки блок возвращается, если остаток всё ещё низкий
    guard.evaluate()
    assert cfg.grant_blocked
    cfg.grant_enabled = False
    assert guard.evaluate()["level"] == "off" and not cfg.grant_blocked


def test_model_calls_blocked_but_embeddings_work(db, cfg):
    cfg.grant_blocked, cfg.model_cheap, cfg.model_embed = True, "m", "e"
    llm = LLMClient(cfg, Audit(db))
    with pytest.raises(GrantExhausted) as e:
        llm.chat("cheap", [{"role": "user", "content": "привет"}])
    assert isinstance(e.value, LLMError) and "Грант закончился" in str(e.value)


def test_cached_tokens_recorded(db, cfg):
    import httpx
    cfg.model_cheap, cfg.llm_api_key, cfg.llm_folder_id = "m", "k", "b1g"
    body = {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 100, "completion_tokens": 5, "prompt_tokens_details": {"cached_tokens": 60}}}
    llm = LLMClient(cfg, Audit(db), transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    llm.chat("cheap", [{"role": "user", "content": "x"}])
    with db.connect() as c:
        d = c.execute(sa.text("select detail from audit_log where kind='llm' order by id desc limit 1")).scalar()
    assert d["cached"] == 60 and d["model"] == "gpt://b1g/m"


def test_handlers_run_ledger_and_unblock(db, guard, cfg):
    h = build_handlers(db, None, cfg=cfg, grant=guard)
    assert "внесено" in h["grant_ledger"]({"op": "topup", "amount": 50, "author": 1}, "t")
    assert "тариф" in h["grant_ledger"]({"op": "tariff", "model": "gpt://b1g/m/latest", "price_in": 1, "price_out": 2}, "t")
    assert G.tariffs(db)[0]["model"] == "m/latest" and G.topups(db)[0]["amount"] == 50
    assert "снят" in h["grant_unblock"]({"author": 1}, "t")
    with pytest.raises(ValueError):
        build_handlers(db, None, cfg=cfg)["grant_ledger"]({"op": "topup", "amount": 5}, "t")


def test_api_roles_requests_and_enable_gate(world, db, cfg):                           # noqa: F811
    svc, gw, ex = world
    svc.grant = G.GrantGuard(db, cfg)
    user, admin = login(world, 3), login(world, 1)
    assert user.get("/api/grant").status_code == 403 and user.post("/api/grant/ledger", json={"op": "topup", "amount": 5}, headers=H).status_code == 403
    me = user.get("/api/me").json()["grant"]
    assert me == {"level": "off", "blocked": False}
    r = admin.post("/api/grant/ledger", json={"op": "topup", "amount": 500, "note": "грант"}, headers=H)
    assert r.status_code == 200 and r.json()["status"] == "pending"
    assert admin.post("/api/grant/ledger", json={"op": "topup", "amount": -1}, headers=H).status_code == 400
    assert admin.post("/api/grant/unblock", headers=H).status_code == 409           # блока нет
    view = admin.get("/api/grant").json()
    assert view["enabled"] is False and any("пополнение" in e for e in view["not_ready"])
    bad = admin.post("/api/settings/change", json={"features": {"grant_enabled": True}}, headers=H)
    assert bad.status_code == 400 and "пополнение" in bad.json()["detail"]
    ok = admin.post("/api/settings/change", json={"limits": {"grant_warn_rub": 600}}, headers=H)
    assert ok.status_code == 200
    cfg.grant_blocked = True
    assert admin.post("/api/grant/unblock", headers=H).json()["status"] == "pending"
    cfg.grant_blocked = False


def test_call_cost_in_rubles_uses_model_tariff(db, cfg):
    import httpx
    tariffs(db)
    cfg.model_cheap, cfg.llm_api_key, cfg.llm_folder_id = "deepseek-v4.1-flash/latest", "k", "b1g"
    body = {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 3000, "completion_tokens": 1000, "prompt_tokens_details": {"cached_tokens": 1000}}}
    llm = LLMClient(cfg, Audit(db), transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    llm.tariffs = G.TariffCache(db)
    assert abs(llm.chat("cheap", [{"role": "user", "content": "x"}]).cost - 1.175) < 1e-6           # (2000·0,30 + 1000·0,075 + 1000·0,50) / 1000
    llm2 = LLMClient(cfg, Audit(db), transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    assert llm2.chat("cheap", [{"role": "user", "content": "x"}]).cost == 0.0                       # без тарифов и цены слота — 0, как раньше


def test_calls_before_first_tariff_use_it_and_later_tariff_replaces(db, guard):
    day = G.date(2026, 12, 12)
    with db.begin() as c:
        c.execute(sa.text("INSERT INTO model_tariffs(model,price_in,price_out,price_cache,valid_from) VALUES('m/latest',1,1,NULL,'2026-12-10')"))
        c.execute(sa.text("INSERT INTO model_tariffs(model,price_in,price_out,price_cache,valid_from) VALUES('m/latest',2,2,NULL,'2026-12-11')"))
    by = {}
    for t in G.tariffs(db):
        by.setdefault(t["model"], []).append(t)
    assert G._price(by, "m/latest", G.date(2026, 12, 1))["price_in"] == 1       # раньше первого тарифа: берём первый
    assert G._price(by, "m/latest", G.date(2026, 12, 10))["price_in"] == 1
    assert G._price(by, "m/latest", day)["price_in"] == 2                       # после смены тарифа — новый
    assert G._price(by, "other", day) is None


def test_usage_total_recomputes_history_and_estimates_unpriced(people):
    from app import grant
    from app.db import audit_log as A
    with people.begin() as c:
        c.execute(A.insert(), [
            {"kind": "llm", "name": "chat", "status": "ok", "actor": 3, "tokens_in": 1000, "tokens_out": 1000, "cost": 0, "detail": {"model": "gpt://f/deepseek-v4.1-flash"}},
            {"kind": "llm", "name": "chat", "status": "ok", "actor": None, "tokens_in": 1000, "tokens_out": 1000, "cost": 0, "detail": {}},     # старая строка без модели (инцидент)
        ])
    assert grant.usage_total(people)["avg_per_1k"] is None and grant.usage_total(people)["cost"] == 0
    with people.begin() as c:
        c.execute(sa.text("insert into model_tariffs(model, price_in, price_out, price_cache, valid_from) values ('deepseek-v4.1-flash', 0.3, 0.5, 0.075, '2020-01-01')"))
    u = grant.usage_total(people)
    assert u["tokens"] == 4000 and u["estimated_tokens"] == 2000
    assert round(u["cost"] - 1.6, 2) == 0 and u["estimated_cost"] == 0.8             # 0,8 по тарифу + 0,8 оценка по средней цене 0,4 ₽/1k
    assert grant.usage_total(people, actor=3)["tokens"] == 2000


def test_closing_how_tells_who_fixed_the_incident(people):
    from app import incidents
    from app.db import conversations as CV, confirm_requests as R, users as U
    with people.begin() as c:
        c.execute(sa.text("insert into users(tg_id, name, role) values (901,'a','admin') on conflict do nothing"))
        c.execute(CV.insert().values(id="c-inc", owner=901, incident_id="inc-1"))
    assert "сервис восстановился сам" in incidents.closing_how(people, "inc-1")
    base = {"summary": "x", "status": "done", "required": 1, "expires": sa.func.now(), "conversation_id": "c-inc"}
    with people.begin() as c:
        c.execute(R.insert().values(id="r1", action="restart", params={"auto": True}, **base))
    assert "автоматически" in incidents.closing_how(people, "inc-1") and "агентом" in incidents.closing_how(people, "inc-1")
    with people.begin() as c:
        c.execute(R.insert().values(id="r2", action="restart", params={}, **base))
    assert "человека" in incidents.closing_how(people, "inc-1")


def test_usage_by_incident_splits_investigation_and_chat(people):
    from app import grant
    from app.db import audit_log as A, conversations as CV, incidents as IN, investigations as INV
    with people.begin() as c:
        c.execute(sa.text("insert into users(tg_id, name, role) values (902,'a','admin') on conflict do nothing"))
        c.execute(sa.text("insert into model_tariffs(model, price_in, price_out, price_cache, valid_from) values ('deepseek-v4.1-flash', 0.3, 0.5, 0.075, '2020-01-01')"))
        c.execute(INV.insert().values(id="inv-1", status="done", investigation_md=""))
        c.execute(IN.insert().values(id="i-1", title="t", service="api", status="open", detail="d", investigation_id="inv-1"))
        c.execute(CV.insert().values(id="c-1", owner=902, incident_id="i-1"))
        row = {"kind": "llm", "name": "chat", "status": "ok", "detail": {"model": "gpt://f/deepseek-v4.1-flash"}}
        c.execute(A.insert(), [{**row, "request_id": "inv-1", "tokens_in": 1000, "tokens_out": 0},
                               {**row, "request_id": "c-1", "tokens_in": 0, "tokens_out": 2000},
                               {**row, "request_id": "other", "tokens_in": 5000, "tokens_out": 0}])
    u = grant.usage_by_incident(people, ["i-1"])["i-1"]
    assert u["investigation"] == {"tokens": 1000, "cost": 0.3} and u["chat"] == {"tokens": 2000, "cost": 1.0}

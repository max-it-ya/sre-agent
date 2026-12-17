"""Инциденты (ADR-030, T-56): правила, детектор без модели, лимиты расследований, уведомления, API."""
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from app import incidents as inc, settings_store
from app.audit import Audit
from app.db import incident_rules as RU, incidents as IN
from app.handlers import build_handlers
from app.policy import ADMIN_ONLY, FLOORS
from test_api import H, login, world  # noqa: F401


class Tools:
    """Подмена ToolRegistry: состояние контейнеров и логи задаются в тесте."""

    def __init__(self):
        self.containers = [{"service": "api", "state": "running", "restarts": 0, "health": "healthy", "oom_killed": False}]
        self.logs = ""
        self.calls = []

    def call(self, name, args, actor=None, role="user", rid=None):
        self.calls.append((name, role))
        if name == "container_status":
            return {"containers": self.containers}
        if name == "read_logs":
            return {"service": args["service"], "data": self.logs}
        return {"error": "нет"}


class Inv:
    def __init__(self, tokens=0, db=None):
        self.runs, self.tokens, self.db = [], tokens, db
        self.triages = []

    def triage(self, question, actor=None):
        self.triages.append(question)
        return ("yellow", "сервис работает с перебоями")

    def run(self, question, owner, role, conversation_id=None):
        self.runs.append((question, owner, role))
        rid = f"inv{len(self.runs)}"
        if self.db is not None:
            with self.db.begin() as c:
                c.execute(sa.text("INSERT INTO investigations(id,status,tokens) VALUES(:i,'done',:t)"), {"i": rid, "t": self.tokens})
        return SimpleNamespace(id=rid, status="done")


def mk(db, cfg, rules, tools=None, ready=None, **kw):
    cfg.incident_threshold, cfg.incident_merge_minutes = kw.get("threshold", 3), kw.get("merge", 30)
    cfg.incident_max_investigations, cfg.incident_daily_tokens = kw.get("max_inv", 1), kw.get("daily", 100000)
    inc.add_rules(db, rules, 1)
    sent, inv = [], Inv(kw.get("tokens", 0), db)
    d = inc.Detector(db, cfg, tools or Tools(), Audit(db), inv, sent.append, ready=ready)
    d.async_runs = False
    return d, sent, inv


DOWN = [{"kind": "container_down", "title": "api: не запущен", "params": {"service": "api"}}]


def rows(db):
    with db.connect() as c:
        return [dict(r) for r in c.execute(sa.select(IN).order_by(IN.c.opened_at)).mappings()]


# ---- правила
def test_rule_validation():
    ok = inc.validate_rule({"kind": "log_pattern", "title": "oom", "params": {"service": "api", "pattern": "out of memory (.*)", "min_count": 3, "minutes": 10}})
    assert ok["params"]["pattern"] == "out of memory (.*)"                      # подстрока, регулярные выражения не исполняются
    for bad in ({"kind": "rm_rf"}, {"kind": "container_down", "params": {"service": "a b;ls"}}, {"kind": "log_pattern", "params": {"pattern": "x"}},
                {"kind": "log_pattern", "params": {"service": "api", "pattern": ""}}, {"kind": "log_pattern", "params": {"service": "api", "pattern": "x", "minutes": 999}},
                {"kind": "container_restarts", "params": {"min": 0}}, "строка"):
        with pytest.raises(inc.IncidentError):
            inc.validate_rule(bad)
    with pytest.raises(inc.IncidentError):
        inc.validate_rules([])
    with pytest.raises(inc.IncidentError):
        inc.validate_rules([{"kind": "container_down", "params": {"service": f"s{i}"}} for i in range(101)])


def test_rules_need_confirmation_and_admin(db, cfg):
    assert FLOORS["incident_rules"] == 1 and "incident_rules" in ADMIN_ONLY
    h = build_handlers(db, None)
    assert "добавлено правил: 1" in h["incident_rules"]({"rules": DOWN, "author": 1}, "tok")
    with pytest.raises(inc.IncidentError):
        h["incident_rules"]({"rules": [{"kind": "nope"}]}, "tok")
    with pytest.raises(inc.IncidentError):
        inc.add_rules(db, [{"kind": "container_down", "params": {"service": f"s{i}"}} for i in range(inc.MAX_RULES)], 1)        # 1000+1 > лимита


def test_suggest_defaults_without_model_and_with_garbage(db):
    t = Tools()
    rules, src = inc.suggest(t, None, "следи за всем", 1)
    assert src == "по умолчанию" and {r["kind"] for r in rules} == {"readiness_degraded", "container_down", "container_unhealthy"}
    llm = SimpleNamespace(chat=lambda *a, **k: SimpleNamespace(text="не json"))
    assert inc.suggest(t, llm, "x", 1)[1] == "по умолчанию"
    good = '{"rules":[{"kind":"container_restarts","title":"api","params":{"service":"api","min":4}},{"kind":"bad"}]}'
    rules, src = inc.suggest(t, SimpleNamespace(chat=lambda *a, **k: SimpleNamespace(text=good)), "x", 1)
    assert src == "агент-сборщик" and [r["kind"] for r in rules] == ["container_restarts"]


# ---- детектор
def test_incident_opens_only_after_threshold_and_merges(db, cfg):
    t = Tools()
    d, sent, inv = mk(db, cfg, DOWN, t)
    t.containers[0]["state"] = "exited"
    assert d.tick() == [] and d.tick() == [] and rows(db) == []
    ids = d.tick()
    assert len(ids) == 1 and len(sent) == 1 and len(inv.runs) == 1
    d.tick(); d.tick()
    r = rows(db)
    assert len(r) == 1 and r[0]["hits"] == 3 and len(sent) == 1 and len(inv.runs) == 1         # склейка: ни нового инцидента, ни второго расследования
    assert r[0]["investigation_id"] == "inv1" and r[0]["status"] == "open"


def test_severity_is_assigned_immediately_and_goes_to_notification(db, cfg):
    """Критичность ставит агент сразу при открытии инцидента (ADR-055) и она попадает в уведомление."""
    t = Tools()
    d, sent, inv = mk(db, cfg, DOWN, t, threshold=1)
    t.containers[0]["state"] = "exited"
    d.tick()
    r = rows(db)[0]
    assert r["severity"] == "yellow" and r["severity_reason"]
    assert inv.triages and "api" in inv.triages[0] and "не запущен" in inv.triages[0]
    assert "Критичность: важно" in sent[0]


def test_triage_failure_does_not_break_detector(db, cfg):
    t = Tools()
    d, sent, inv = mk(db, cfg, DOWN, t, threshold=1)
    inv.triage = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    t.containers[0]["state"] = "exited"
    assert d.tick() and rows(db)[0]["severity"] == "" and len(sent) == 1                       # инцидент открыт, оценка пустая


def test_streak_resets_when_service_recovers(db, cfg):
    t = Tools()
    d, sent, _ = mk(db, cfg, DOWN, t)
    t.containers[0]["state"] = "exited"
    d.tick(); d.tick()
    t.containers[0]["state"] = "running"
    d.tick()
    t.containers[0]["state"] = "exited"
    d.tick(); d.tick()
    assert rows(db) == []                                                                       # серия прервалась, порог не набран
    d.tick()
    assert len(rows(db)) == 1


def test_auto_resolve_and_reopen_within_window(db, cfg):
    t = Tools()
    d, sent, inv = mk(db, cfg, DOWN, t, threshold=1)
    t.containers[0]["state"] = "exited"
    d.tick()
    t.containers[0]["state"] = "running"
    d.tick()
    assert rows(db)[0]["status"] == "open"
    d.tick()
    assert rows(db)[0]["status"] == "resolved"
    t.containers[0]["state"] = "exited"
    d.tick()
    r = rows(db)
    assert len(r) == 1 and r[0]["status"] == "open" and len(sent) == 2 and "закрыт" in sent[1]                        # дубль внутри окна склеен, повторного письма нет
    with db.begin() as c:
        c.execute(sa.update(IN).values(status="resolved", resolved_at=sa.text("now() - interval '3 hours'")))
    d.tick()
    assert len(rows(db)) == 2 and len(sent) == 3


def test_investigation_is_read_only_and_limited(db, cfg):
    t = Tools()
    d, sent, inv = mk(db, cfg, DOWN, t, threshold=1, max_inv=1)
    t.containers[0]["state"] = "exited"
    d.tick()
    assert inv.runs[0][1:] == (None, "guest")                                                   # без владельца и в роли гостя: предложить действие нельзя
    assert "api" in inv.runs[0][0] and "ничего не меняя" in inv.runs[0][0]
    iid = rows(db)[0]["id"]
    assert d.investigate(iid) == "лимит расследований на инцидент" and len(inv.runs) == 1
    assert d.investigate(iid, force=True) == "запущено" and len(inv.runs) == 2                  # админ может запустить ещё раз вручную


def test_daily_token_limit_blocks_auto_investigation(db, cfg):
    t = Tools()
    d, sent, inv = mk(db, cfg, DOWN, t, threshold=1, daily=1000)
    with db.begin() as c:
        c.execute(sa.text("INSERT INTO investigations(id,status,tokens) VALUES('old','done',5000)"))
    t.containers[0]["state"] = "exited"
    d.tick()
    r = rows(db)[0]
    assert inv.runs == [] and r["note"] == "дневной лимит токенов исчерпан" and len(sent) == 1  # инцидент открыт и админ уведомлён, а расследование не запущено
    cfg.incident_max_investigations = 0
    assert d.can_investigate({"investigations": 0}) is not None


def test_rule_kinds(db, cfg):
    t = Tools()
    rules = [{"kind": "container_unhealthy", "title": "u", "params": {}}, {"kind": "container_restarts", "title": "r", "params": {"min": 2}},
             {"kind": "log_pattern", "title": "l", "params": {"service": "api", "pattern": "OOM killed", "min_count": 2, "minutes": 5}},
             {"kind": "readiness_degraded", "title": "ready", "params": {}}]
    d, sent, inv = mk(db, cfg, rules, t, ready=lambda: {"checks": {"db": True, "embeddings": False}}, threshold=1)
    t.containers[0].update(health="unhealthy", restarts=5)
    t.logs = "a oom killed b\nOOM KILLED again"
    d.tick()
    got = {r["service"]: r["title"] + "; " + r["detail"] for r in rows(db)}
    assert set(got) == {"api", "app"}                                                           # правила одного сервиса склеились в один инцидент (ADR-032)
    assert "embeddings" in got["app"] and "2 раз" in got["api"] and "перезапусков" in got["api"] and "health" in got["api"]
    assert all(role == "guest" for _, role in t.calls)                                          # детектор читает только гостевыми правами
    assert "OOM" not in " ".join(r["detail"] for r in rows(db))


def test_missing_container_counts_as_down_and_bad_rule_does_not_stop_others(db, cfg):
    t = Tools()
    t.containers = []
    d, sent, _ = mk(db, cfg, DOWN, t, threshold=1)
    d.tick()
    assert rows(db)[0]["detail"] == "контейнер не найден"
    t.call = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")) if a[0] == "read_logs" else Tools.call(t, *a, **k)
    inc.add_rules(db, [{"kind": "log_pattern", "title": "l", "params": {"service": "api", "pattern": "x"}}], 1)
    d.tick()                                                                                    # ошибка одного правила не роняет проход
    assert len(rows(db)) == 1


def test_notifier_goes_to_admins_only_without_secrets(db, cfg, people):
    from app.auth.telegram import FakeGateway
    gw = FakeGateway()
    send = inc.admin_notifier(people, gw, "ping.example")
    send("Инцидент: api\nСервис: api")
    assert sorted(m["chat_id"] for m in gw.sent) == [1, 2]                                      # только админы (1 и 2), юзеры и гость — нет
    assert all(m["text"].endswith("https://ping.example/incidents") and "token" not in m["text"].lower() for m in gw.sent)


# ---- настройки
def test_limits_are_configurable_with_bounds():
    ok = settings_store.validate({"limits": {"incident_interval_s": 30, "incident_threshold": 2, "incident_max_investigations": 0, "incident_daily_tokens": 0}}, 2)
    assert ok == []
    assert settings_store.validate({"limits": {"incident_threshold": 0}}, 2) and settings_store.validate({"limits": {"incident_interval_s": 5}}, 2)


# ---- веб-API
def test_incidents_api(world):
    svc, gw, _ = world
    t = Tools()
    d, _, inv = mk(svc.engine, svc.cfg, DOWN, t, threshold=1)
    svc.incidents = d
    admin_c, user_c, guest_c = login(world, 1), login(world, 3), login(world, 5)
    assert guest_c.get("/api/incidents").status_code == 403
    assert user_c.get("/api/incidents").status_code == 200
    assert user_c.post("/api/incidents/rules/suggest", json={}, headers=H).status_code == 403 and user_c.post("/api/incidents/check", headers=H).status_code == 403
    t.containers[0]["state"] = "exited"
    assert admin_c.post("/api/incidents/check", headers=H).json()["touched"]
    st = admin_c.get("/api/incidents").json()
    assert len(st["incidents"]) == 1 and st["rules"][0]["kind"] == "container_down" and st["limits"]["incident_threshold"] == 1
    iid = st["incidents"][0]["id"]
    rep = user_c.get(f"/api/incidents/{iid}/report")                                           # расследование уже привязано к инциденту
    assert rep.status_code == 200 and rep.json()["status"] == "done"
    assert admin_c.post(f"/api/incidents/{iid}/investigate", headers=H).json()["result"] == "запущено"
    assert admin_c.post(f"/api/incidents/{iid}/close", headers=H).status_code == 200 and admin_c.post(f"/api/incidents/{iid}/close", headers=H).status_code == 404
    assert admin_c.post("/api/incidents/zzz/investigate", headers=H).status_code == 404


def test_rules_suggest_then_sign_adds_rules_and_toggle_delete(world):
    svc, _, _ = world
    svc.tools = Tools()
    svc.llm = None
    admin_c = login(world, 1)
    r = admin_c.post("/api/incidents/rules/suggest", json={"goal": "всё"}, headers=H).json()
    assert r["action"] == "incident_rules" and r["status"] == "pending" and inc.list_rules(svc.engine) == []        # пока не подтверждено — правил нет
    assert admin_c.post(f"/api/requests/{r['id']}/sign", headers=H).json()["status"] == "done"
    rules = inc.list_rules(svc.engine)
    assert rules and all(x["enabled"] for x in rules)
    rid = rules[0]["id"]
    assert admin_c.post(f"/api/incidents/rules/{rid}/toggle", headers=H).status_code == 200
    assert not next(x for x in inc.list_rules(svc.engine) if x["id"] == rid)["enabled"]
    assert admin_c.delete(f"/api/incidents/rules/{rid}", headers=H).status_code == 200 and admin_c.delete(f"/api/incidents/rules/{rid}", headers=H).status_code == 404
    assert admin_c.post("/api/incidents/rules", json={"rules": [{"kind": "x"}]}, headers=H).status_code == 400


def test_yandex_model_names_are_accepted():
    for m in ("gpt://b1gabcdef0123456789/deepseek-v4.1-flash/latest", "gpt://b1gabcdef0123456789/qwen3.6-35b-a3b/latest"):
        assert settings_store.validate({"models": {"cheap": m}}, 2) == []


def test_model_name_error_names_the_bad_characters():
    errs = settings_store.validate({"models": {"cheap": "gpt://*****/deepseek v4/latest"}}, 2)
    assert errs and "'*'" in errs[0] and "' '" in errs[0]


def _rule(title, svc="api", kind="container_down"):
    return {"kind": kind, "title": title, "params": {"service": svc}}


def test_duplicate_rules_are_not_created_and_old_ones_are_removed(db):
    given = [_rule("a"), _rule("другое название"), _rule("b", "worker")]
    assert len(inc.validate_rules(given)) == 2                                    # дубль внутри заявки схлопнулся
    msg = inc.add_rules(db, given, 1)
    assert "добавлено правил: 2" in msg and "пропущено дублей" not in msg
    assert inc.add_rules(db, [_rule("ещё раз"), _rule("c", "redis")], 1) == "добавлено правил: 1, пропущено дублей: 1"
    assert inc.new_rules(db, [_rule("x")]) == []
    with db.begin() as c:                                                           # дубли, появившиеся раньше
        c.execute(sa.insert(RU).values(id="dup1", title="старый дубль", kind="container_down", params={"service": "api"}))
    assert inc.dedupe_rules(db) == 1 and inc.dedupe_rules(db) == 0
    assert len(inc.list_rules(db)) == 3


def test_rules_limits_are_wide():
    assert inc.MAX_RULES >= 1000
    assert len(inc.validate_rules([_rule(f"r{i}", f"svc{i}") for i in range(100)])) == 100
    with pytest.raises(inc.IncidentError):
        inc.validate_rules([_rule(f"r{i}", f"svc{i}") for i in range(101)])

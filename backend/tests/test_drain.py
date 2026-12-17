"""Коллектор логов и детектор Drain (T-32, ADR-035): шаблоны, warmup, аномалии, правило drain_anomaly."""
from app import incidents as inc
from app.audit import Audit
from app.drain import Drain, DrainDetector, tokenize
from app.log_collector import LogCollector, _lines
from test_incidents import Inv, rows  # noqa: F401


# ---- алгоритм Drain
def test_tokenize_limits():
    assert tokenize("  a  b\tc ") == ["a", "b", "c"]
    assert len(tokenize(" ".join(str(i) for i in range(200)))) == 64
    assert all(len(t) <= 80 for t in tokenize("x" * 500))


def test_drain_merges_variables_into_wildcard():
    d = Drain(sim_threshold=0.5)
    a, new_a = d.add_line("user 12 logged in from 10.0.0.1")
    b, new_b = d.add_line("user 34 logged in from 10.0.0.2")
    assert new_a and not new_b and a is b
    assert a.template == "user <*> logged in from <*>" and a.count == 2


def test_drain_splits_unlike_lines():
    d = Drain(sim_threshold=0.6)
    d.add_line("api started on port 8080")
    other, is_new = d.add_line("database connection refused by peer")
    assert is_new and other.id != 1 and len(d.clusters) == 2


def test_drain_does_not_grow_without_limit():
    d = Drain(sim_threshold=0.9, max_clusters=3)
    for i in range(50):
        d.add_line(f"completely different message number {i} with words {chr(97 + i % 26)}")
    assert len(d.clusters) <= 3


# ---- детектор: обучение и аномалии
def test_detector_learns_during_warmup_then_flags_new_template():
    det = DrainDetector(warmup_feeds=2)
    assert det.feed("api", ["user 1 logged in"]) == []          # warmup
    assert det.feed("api", []) == []                            # warmup, строк нет
    assert det.feed("api", ["user 2 logged in"]) == []          # известный шаблон: не аномалия
    got = det.feed("api", ["disk failure on /dev/sda"])
    assert len(got) == 1 and got[0].kind == "new_template" and got[0].service == "api"
    assert "новая структура лога" in got[0].detail


def test_detector_flags_spike_of_known_template():
    det = DrainDetector(warmup_feeds=1, spike_factor=3.0)
    det.feed("api", ["request 1 took 5 ms"])
    det.feed("api", ["request 2 took 6 ms"])
    got = det.feed("api", [f"request {i} took {i} ms" for i in range(10)])
    assert any(a.kind == "spike" for a in got)


def test_detector_state_is_per_service():
    det = DrainDetector(warmup_feeds=1)
    det.feed("api", ["started ok"])
    det.feed("api", ["started ok"])
    assert det.feed("worker", ["started ok"]) == []             # у worker своё обучение: первый проход — warmup
    got = det.feed("worker", ["totally new line"])              # второй проход: новая структура для worker
    assert len(got) == 1 and got[0].service == "worker" and got[0].kind == "new_template"


# ---- коллектор
class Tools:
    def __init__(self, logs=None):
        self.logs = logs or {}                                  # (source, service) -> список строк
        self.calls = []

    def call(self, name, args, actor=None, role="user", rid=None):
        self.calls.append((name, role))
        if name == "log_sources":
            return {"sources": [{"source": "files", "services": sorted({s for (src, s) in self.logs if src == "files"})}]}
        if name == "read_logs":
            return {"data": "\n".join(self.logs.get((args.get("source"), args["service"]), []))}
        if name == "container_status":
            return {"containers": []}
        return {"error": "нет"}


def test_collector_returns_only_new_lines_and_reads_as_guest():
    t = Tools({("files", "api"): ["a", "b"]})
    c = LogCollector(t)
    assert c.collect() == {("files", "api"): ["a", "b"]}
    assert c.collect() == {("files", "api"): []}                # те же строки повторно не отдаём
    t.logs[("files", "api")] = ["a", "b", "c"]
    assert c.collect() == {("files", "api"): ["c"]}
    assert all(role == "guest" for _, role in t.calls)


def test_lines_strips_data_wrapper():
    assert _lines('<data source="files:api" id="ab">\nboom\nline\n</data id="ab">') == ["boom", "line"]
    assert _lines("boom\nline") == ["boom", "line"]
    assert _lines(None) == []


# ---- правило drain_anomaly в детекторе инцидентов
def mk(db, cfg, tools, drain):
    cfg.incident_threshold, cfg.incident_merge_minutes = 1, 30
    inc.add_rules(db, [{"kind": "drain_anomaly", "title": "аномалия логов", "params": {"service": "api", "min_count": 1}}], 1)
    sent, inv = [], Inv(0, db)
    d = inc.Detector(db, cfg, tools, Audit(db), inv, sent.append, ready=lambda: {"checks": {}}, collector=LogCollector(tools), drain=drain)
    d.async_runs = False
    return d, sent, inv


def test_drain_rule_opens_incident_on_new_template(db, cfg):
    t = Tools({("files", "api"): ["user 1 logged in"]})
    d, sent, inv = mk(db, cfg, t, DrainDetector(warmup_feeds=2))
    assert d.tick() == [] and d.tick() == []                    # warmup: шаблон запоминается, инцидента нет
    assert d.tick() == []                                       # обучение закончилось, но новых структур нет
    t.logs[("files", "api")] = ["user 1 logged in", "disk failure on /dev/sda"]
    ids = d.tick()
    assert len(ids) == 1
    r = rows(db)
    assert len(r) == 1 and r[0]["service"] == "api" and "новая структура лога" in r[0]["detail"]
    assert len(sent) == 1 and len(inv.runs) == 1


def test_drain_rule_validation():
    ok = inc.validate_rule({"kind": "drain_anomaly", "params": {"service": "api", "min_count": 2}})
    assert ok["params"] == {"service": "api", "min_count": 2}
    assert inc.validate_rule({"kind": "drain_anomaly", "params": {}})["params"] == {"min_count": 1}
    import pytest
    for bad in ({"kind": "drain_anomaly", "params": {"min_count": 0}}, {"kind": "drain_anomaly", "params": {"min_count": "x"}},
                {"kind": "drain_anomaly", "params": {"service": "a b"}}):
        with pytest.raises(inc.IncidentError):
            inc.validate_rule(bad)
    assert "drain_anomaly" in inc.KINDS


def test_drain_anomaly_kind_is_selectable_by_rules_list(db, cfg):
    inc.add_rules(db, [{"kind": "drain_anomaly", "title": "t", "params": {}}], 1)
    assert inc.list_rules(db)[0]["kind"] == "drain_anomaly"


def test_drain_rule_hits_use_sanitized_detail(db, cfg):
    t = Tools({("files", "api"): ["started"]})
    d, sent, _ = mk(db, cfg, t, DrainDetector(warmup_feeds=1))
    d.tick(); d.tick()
    t.logs[("files", "api")] = ["started", "new <script>alert(1)</script> happened"]
    d.tick()
    detail = rows(db)[0]["detail"]
    assert "<script>" not in detail and "&lt;script&gt;" in detail     # недоверенные данные экранированы (инвариант 1)


def test_drain_rule_without_service_watches_all(db, cfg):
    cfg.incident_threshold, cfg.incident_merge_minutes = 1, 30
    inc.add_rules(db, [{"kind": "drain_anomaly", "title": "все", "params": {}}], 1)
    t = Tools({("files", "api"): ["ok"], ("files", "worker"): ["ok"]})
    d = inc.Detector(db, cfg, t, Audit(db), Inv(0, db), lambda *_: None, ready=lambda: {"checks": {}},
                     collector=LogCollector(t), drain=DrainDetector(warmup_feeds=1))
    d.async_runs = False
    d.tick(); d.tick()
    t.logs[("files", "worker")] = ["ok", "worker exploded with code 42"]
    d.tick()
    assert {r["service"] for r in rows(db)} == {"worker"}

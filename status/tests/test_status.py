from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from status_service.app import build_app
from status_service.config import ConfigError, Settings
from status_service.monitor import Fetch, Monitor
from status_service.store import Store

SITE = "https://site.test"
PANEL = "https://panel.test/health"
PANEL_API = "http://panel:8080/internal/status"
READY = "http://backend:8000/internal/readiness"
INCIDENTS = "http://backend:8000/internal/public-incidents"


def panel(deploying: bool = False, services: dict | None = None) -> Fetch:
    rows = services or {
        "frontend": {"service": "frontend", "state": "running", "health": ""},
        "backend": {"service": "backend", "state": "running", "health": "healthy"},
        "postgres": {"service": "postgres", "state": "running", "health": "healthy"},
        "embeddings": {"service": "embeddings", "state": "running", "health": ""},
    }
    import json
    return Fetch(200, json.dumps({"frozen": False, "deploying": deploying, "services": list(rows.values())}), 4)


def ready(ok: bool = True) -> Fetch:
    import json
    return Fetch(200, json.dumps({"status": "ok" if ok else "degraded", "checks": {"db": ok, "embeddings": ok}}), 2)


def ok() -> Fetch:
    return Fetch(200, "ok", 3)


def down() -> Fetch:
    return Fetch(503, "down", 3)


@pytest.fixture
def cfg(tmp_path) -> Settings:
    return Settings(base_domain="site.test", site_url=SITE, panel_url=PANEL, app_ready_url=READY,
                    deploy_status_url=PANEL_API, app_token="app-token", deploy_token="deploy-token",
                    db_path=tmp_path / "status.db", failure_threshold=3, interval_seconds=60, min_minutes=0)


@pytest.fixture
def env(cfg):
    store = Store(":memory:")
    table = {SITE + "/": ok(), SITE + "/health": ok(), PANEL: ok(), PANEL_API: panel(), READY: ready(), INCIDENTS: Fetch(404, "", 1), "http://backend:8000/internal/public-reports": Fetch(404, "", 1)}
    clock = {"t": 1_000_000.0}

    def fetch(url, headers=None, timeout=None):
        return table[url]

    monitor = Monitor(cfg, store, fetch=fetch, now=lambda: clock["t"])
    return type("E", (), dict(cfg=cfg, store=store, table=table, monitor=monitor, clock=clock))


def test_healthy_cycle_marks_everything_ok(env):
    s = env.monitor.cycle()
    assert s["overall"] == "ok"
    assert {c["state"] for c in s["components"]} == {"ok"}
    assert env.store.incidents() == []


def test_three_failures_open_incident_and_recovery_closes_it(env):
    env.monitor.cycle()
    env.table[SITE + "/health"] = down()
    for _ in range(2):
        env.clock["t"] += 60
        s = env.monitor.cycle()
        assert next(c for c in s["components"] if c["id"] == "site")["state"] == "problems"
    assert env.store.incidents() == []
    env.clock["t"] += 60
    s = env.monitor.cycle()
    assert next(c for c in s["components"] if c["id"] == "site")["state"] == "down"
    assert s["overall"] == "down"
    inc = env.store.incidents()
    assert len(inc) == 1 and inc[0]["component"] == "site" and inc[0]["ended"] is None
    env.table[SITE + "/health"] = ok()
    env.clock["t"] += 60
    assert next(c for c in env.monitor.cycle()["components"] if c["id"] == "site")["state"] == "ok"
    assert env.store.incidents()[0]["ended"] is not None


def test_missing_panel_signal_makes_components_unavailable(env):
    env.monitor.cycle()
    env.table[PANEL_API] = Fetch(0, "connection refused", 1)
    env.clock["t"] += 60
    s = env.monitor.cycle()
    assert s["overall"] == "problems"
    assert {c["state"] for c in s["components"]} == {"problems"}  # ещё не три неудачи


def test_maintenance_is_not_counted_as_downtime(env):
    env.table[PANEL_API] = panel(deploying=True)
    s = env.monitor.cycle()
    assert s["maintenance"] is True and s["overall"] == "maintenance"
    assert {c["state"] for c in s["components"]} == {"maintenance"}
    assert env.store.incidents() == []
    day = env.store.history(1, now=env.clock["t"])[-1]
    assert day["components"]["site"]["uptime"] is None
    assert day["components"]["site"]["state"] == "maintenance"


def test_history_uptime_and_days_are_filled(env):
    env.monitor.cycle()
    env.clock["t"] += 60
    env.monitor.cycle()
    env.table[SITE + "/"] = down()
    env.clock["t"] += 60
    env.monitor.cycle()
    days = env.store.history(3, now=env.clock["t"])
    assert len(days) == 3
    last = days[-1]["components"]["site"]
    assert last["checks"] == 3 and last["state"] == "problems" and last["uptime"] == pytest.approx(66.67)


def test_public_api_and_security_headers(env):
    env.monitor.cycle()
    ui = Path(__file__).resolve().parents[1] / "static"
    app = build_app(env.cfg, env.store, env.monitor, ui, start_monitor=False)
    c = TestClient(app)
    assert c.get("/health").json()["status"] == "ok"
    page = c.get("/")
    assert page.status_code == 200 and "Статус сервисов" in page.text
    csp = page.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "base-uri 'self'" in csp
    assert page.headers["x-frame-options"] == "DENY"
    body = c.get("/api/summary").json()
    assert body["overall"] == "ok" and len(body["components"]) == 3
    assert c.get("/api/history?days=2").status_code == 200
    assert c.get("/api/incidents").json()["items"] == []
    assert c.get("/api/history?days=0").status_code == 400


def test_config_requires_tokens_and_sane_intervals():
    with pytest.raises(ConfigError):
        Settings().validate()
    Settings(preflight=True).validate()
    with pytest.raises(ConfigError):
        Settings(app_token="a", deploy_token="d", interval_seconds=1).validate()
    with pytest.raises(ConfigError):
        Settings(app_token="a", deploy_token="d", failure_threshold=0).validate()


REPORTS = "http://backend:8000/internal/public-reports"


def reports(*items) -> Fetch:
    import json
    return Fetch(200, json.dumps({"items": list(items)}), 2)


def test_published_reason_is_attached_by_component_and_time_window(env):
    env.monitor.cycle()
    env.table[SITE + "/health"] = down()
    for _ in range(3):
        env.clock["t"] += 60
        env.monitor.cycle()
    started = env.store.incidents()[0]["started"]
    ui = Path(__file__).resolve().parents[1] / "static"
    c = TestClient(build_app(env.cfg, env.store, env.monitor, ui, start_monitor=False))
    first = c.get("/api/incidents").json()["items"][0]
    assert first["reason"] is None and first["reason_state"] == "pending"            # сбой идёт, причину выясняем
    env.table[REPORTS] = reports(
        {"id": "a", "component": "site", "text": "Закончилась память у сервиса поиска.", "occurred": started - 200, "published": started + 300},
        {"id": "b", "component": "panel", "text": "Чужой компонент.", "occurred": started, "published": started},
        {"id": "c", "component": "site", "text": "Слишком давно.", "occurred": started - 5000, "published": started - 4000},
        {"id": "x"}, "мусор")
    env.clock["t"] += 60
    env.monitor.cycle()
    item = c.get("/api/incidents").json()["items"][0]
    assert item["reason"] == "Закончилась память у сервиса поиска." and item["reason_state"] == "published"
    env.table[REPORTS] = Fetch(0, "connection refused", 1)                           # приложение упало: текст остаётся у статус-сайта
    env.table[SITE + "/health"] = ok()
    env.clock["t"] += 60
    env.monitor.cycle()
    item = c.get("/api/incidents").json()["items"][0]
    assert item["ended"] is not None and item["reason"] == "Закончилась память у сервиса поиска."


def test_closed_incident_without_text_stays_a_fact_only(env):
    env.monitor.cycle()
    env.table[SITE + "/health"] = down()
    for _ in range(3):
        env.clock["t"] += 60
        env.monitor.cycle()
    env.table[SITE + "/health"] = ok()
    env.clock["t"] += 60
    env.monitor.cycle()
    ui = Path(__file__).resolve().parents[1] / "static"
    item = TestClient(build_app(env.cfg, env.store, env.monitor, ui, start_monitor=False)).get("/api/incidents").json()["items"][0]
    assert item["reason"] is None and item["reason_state"] == "none"


def test_reports_are_text_only_and_trimmed(env):
    n = env.store.save_reports([{"id": "z", "component": "site", "text": "я" * 900, "occurred": 1.0}])
    assert n == 1 and len(env.store.one("SELECT text FROM reports WHERE id='z'")["text"]) == 400

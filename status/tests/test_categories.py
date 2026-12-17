"""ADR-045: инциденты по категориям, слияние, порог мигания, периоды полосы."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from status_service import timeline
from status_service.app import build_app
from status_service.monitor import Fetch
from status_service.store import Store
from tests.test_status import INCIDENTS, cfg, env  # noqa: F401  (фикстуры)

H = 3600.0
NOW = 1_000_000.0
CATS = [{"id": "app", "title": "Приложение"}, {"id": "site", "title": "Сайт"}]


def item(iid, cat, start, end, sev="problems"):
    return {"id": iid, "category": cat, "severity": sev, "started": start, "ended": end}


def test_merge_same_category_within_window_and_count():
    rows = [dict(i, category=i["category"]) for i in [item("a", "app", 0, 600), item("b", "app", 600 + 4 * H, 600 + 4 * H + 900),
                                                      item("c", "app", 10 * H, 10 * H + 300), item("d", "data", 0, 600)]]
    out = {(r["category"], r["started"]): r for r in timeline.merge(rows, NOW, 5 * H)}
    assert out[("app", 0)]["count"] == 2 and out[("app", 0)]["ended"] == 600 + 4 * H + 900
    assert out[("app", 10 * H)]["count"] == 1 and out[("data", 0)]["count"] == 1


def test_open_incident_swallows_next_and_keeps_worst_severity():
    out = timeline.merge([item("a", "app", 0, None), item("b", "app", 100, 200, "down")], NOW, 5 * H)
    assert len(out) == 1 and out[0]["ended"] is None and out[0]["severity"] == "down" and out[0]["count"] == 2


def test_blinking_below_threshold_is_dropped_but_open_is_kept():
    rows = [item("a", "app", 0, 120), item("b", "app", 500, 500 + 181), item("c", "app", 5000, None)]
    assert [r["id"] for r in timeline.clean_intervals(rows, NOW, 180)] == ["b", "c"]


def test_store_saves_app_incidents_replaces_window_and_ignores_garbage():
    s = Store(":memory:")
    assert s.save_app_incidents(CATS, [item("a", "app", 1, 2), {"id": 5}, "x", item("b", "app", 3, None, "boom")]) == 2
    assert {r["severity"] for r in s.app_incidents(0)} == {"problems"}
    s.save_app_incidents(CATS, [])
    assert s.app_incidents(0) == []


def serve(env, items):
    env.table[INCIDENTS] = Fetch(200, json.dumps({"categories": CATS, "items": items}), 1)


def test_open_app_incident_makes_category_problems_and_overall_problems(env):
    serve(env, [item("a", "app", NOW - 600, None)])
    s = env.monitor.cycle()
    cats = {c["id"]: c["state"] for c in s["categories"]}
    assert cats["app"] == "problems" and s["overall"] == "problems"


def test_container_down_category_is_down_and_probe_row_takes_the_worst(env):
    serve(env, [item("a", "app", NOW - 600, None, "down"), item("s", "site", NOW - 600, None, "down")])
    s = env.monitor.cycle()
    assert {c["id"]: c["state"] for c in s["categories"]}["app"] == "down"
    assert {c["id"]: c["state"] for c in s["components"]}["site"] == "down"      # проба зелёная, инцидент в категории site


def test_app_unreachable_keeps_last_saved_incidents(env):
    serve(env, [item("a", "app", NOW - 600, NOW - 300)])
    env.monitor.cycle()
    env.table[INCIDENTS] = Fetch(503, "", 1)
    env.monitor.cycle()
    assert len(env.store.app_incidents(0)) == 1


@pytest.mark.parametrize("period,count", [("1h", 12), ("3h", 36), ("5h", 60), ("24h", 24), ("40h", 40), ("72h", 72), ("7d", 56), ("30d", 30), ("90d", 90)])
def test_bar_counts_per_period(env, period, count):
    serve(env, [])
    env.monitor.cycle()
    data = TestClient(build_app(env.cfg, env.store, env.monitor, Path(__file__).resolve().parents[1] / "static", start_monitor=False)).get(f"/api/bars?period={period}").json()
    assert all(len(r["cells"]) == count for r in data["rows"]) and data["bucket_seconds"] == timeline.PERIODS[period][1]
    assert {r["id"] for r in data["rows"]} >= {"site", "panel", "knowledge", "app"}


def test_bars_show_incident_and_raw_state_and_reject_unknown_period(env):
    serve(env, [item("a", "app", NOW - 2 * H, NOW - 1.5 * H)])
    env.monitor.cycle()
    client = TestClient(build_app(env.cfg, env.store, env.monitor, Path(__file__).resolve().parents[1] / "static", start_monitor=False))
    rows = {r["id"]: r for r in client.get("/api/bars?period=5h").json()["rows"]}
    assert "problems" in {c["state"] for c in rows["app"]["cells"]}
    assert rows["site"]["cells"][-1]["state"] == "ok"
    assert client.get("/api/bars?period=2h").status_code == 400
    assert client.get("/api/bars").json()["period"] == "7d"


def test_public_incident_list_has_category_title_count_and_no_internals(env):
    env.cfg.min_minutes = 3
    env.cfg.merge_hours = 5
    serve(env, [item("a", "app", NOW - 4 * H, NOW - 4 * H + 600), item("b", "app", NOW - 2 * H, NOW - 2 * H + 600), item("c", "other", NOW - H, NOW - H + 30)])
    env.monitor.cycle()
    client = TestClient(build_app(env.cfg, env.store, env.monitor, Path(__file__).resolve().parents[1] / "static", start_monitor=False))
    items = client.get("/api/incidents").json()["items"]
    assert [(i["component"], i["title"], i["count"]) for i in items] == [("app", "Приложение", 2)]
    assert set(items[0]) == {"component", "title", "severity", "count", "started", "ended", "duration_seconds", "reason", "reason_state"}


def test_default_lists_every_incident_separately_even_short_ones(env):
    serve(env, [item("a", "app", NOW - 4 * H, NOW - 4 * H + 600), item("b", "app", NOW - 2 * H, NOW - 2 * H + 20)])
    env.monitor.cycle()
    client = TestClient(build_app(env.cfg, env.store, env.monitor, Path(__file__).resolve().parents[1] / "static", start_monitor=False))
    items = client.get("/api/incidents").json()["items"]
    assert [(i["component"], i["count"]) for i in items] == [("app", 1), ("app", 1)]

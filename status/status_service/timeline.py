"""Полоса доступности по периодам и список инцидентов по категориям (ADR-045)."""
from __future__ import annotations

import math

from .store import Store

MSK_OFFSET = 3 * 3600
MIN = 60
HOUR = 3600
DAY = 86400

# период → (длительность, размер корзины), секунды
PERIODS: dict[str, tuple[int, int]] = {
    "1h": (1 * HOUR, 5 * MIN),
    "3h": (3 * HOUR, 5 * MIN),
    "5h": (5 * HOUR, 5 * MIN),
    "24h": (24 * HOUR, HOUR),
    "40h": (40 * HOUR, HOUR),
    "72h": (72 * HOUR, HOUR),
    "7d": (7 * DAY, 3 * HOUR),
    "30d": (30 * DAY, DAY),
    "90d": (90 * DAY, DAY),
}
DEFAULT_PERIOD = "7d"
RANK = {"none": 0, "ok": 1, "maintenance": 2, "problems": 3, "down": 4}


def worst(a: str, b: str) -> str:
    return a if RANK.get(a, 0) >= RANK.get(b, 0) else b


def clean_intervals(items: list[dict], now: float, min_seconds: float) -> list[dict]:
    """Убирает мигание: закрытые записи короче порога не показываются."""
    return [i for i in items if i["ended"] is None or (i["ended"] - i["started"]) >= min_seconds]


def merge(items: list[dict], now: float, window_seconds: float) -> list[dict]:
    """Склеивает записи одной категории, если пауза между ними не больше окна. count — число склеенных."""
    out: list[dict] = []
    by_cat: dict[str, list[dict]] = {}
    for it in sorted(items, key=lambda x: x["started"]):
        by_cat.setdefault(it["category"], []).append(it)
    for cat, rows in by_cat.items():
        cur: dict | None = None
        for it in rows:
            if cur and cur["ended"] is not None and it["started"] - cur["ended"] <= window_seconds:
                cur["ended"] = None if it["ended"] is None else max(cur["ended"], it["ended"])
                cur["count"] += 1
                cur["severity"] = worst(cur["severity"], it["severity"])
                continue
            if cur and cur["ended"] is None:      # предыдущая ещё идёт и перекрывает следующую
                cur["count"] += 1
                cur["severity"] = worst(cur["severity"], it["severity"])
                continue
            cur = {"category": cat, "severity": it["severity"], "started": it["started"], "ended": it["ended"], "count": 1}
            out.append(cur)
    return sorted(out, key=lambda x: x["started"], reverse=True)


def category_titles(store: Store, probe_titles: dict[str, str]) -> dict[str, str]:
    titles = {c["id"]: c["title"] for c in store.kv_get("categories", [])}
    titles.update(probe_titles)
    titles.setdefault("other", "Прочее")
    return titles


def collect(store: Store, now: float, horizon_seconds: float, min_seconds: float) -> list[dict]:
    since = now - horizon_seconds
    return clean_intervals(store.app_incidents(since) + store.probe_incidents(since), now, min_seconds)


def incident_list(store: Store, now: float, titles: dict[str, str], horizon_days: int, merge_seconds: float, min_seconds: float, limit: int) -> list[dict]:
    horizon = horizon_days * DAY
    rows = merge(collect(store, now, horizon, min_seconds), now, merge_seconds)[:limit]
    out = []
    for r in rows:
        rep = store.report_for(r["category"], r["started"], r["ended"], now)
        out.append({"component": r["category"], "title": titles.get(r["category"], "Прочее"), "severity": r["severity"], "count": r["count"],
                    "started": r["started"], "ended": r["ended"], "duration_seconds": int((r["ended"] or now) - r["started"]),
                    "reason": rep["text"] if rep else None,
                    "reason_state": "published" if rep else ("pending" if r["ended"] is None else "none")})
    return out


def bars(store: Store, period: str, now: float, rows_spec: list[tuple[str, str]], probe_ids: set[str], min_seconds: float) -> dict:
    span, size = PERIODS[period]
    count = span // size
    last = int((now + MSK_OFFSET) // size)
    first = last - count + 1
    start = first * size - MSK_OFFSET
    end = (last + 1) * size - MSK_OFFSET
    raw = store.raw_buckets(start, end, size, MSK_OFFSET)
    intervals = collect(store, now, now - start, min_seconds)
    rows = []
    for rid, title in rows_spec:
        cells = []
        mine = [i for i in intervals if i["category"] == rid]
        for idx in range(first, last + 1):
            b0, b1 = idx * size - MSK_OFFSET, (idx + 1) * size - MSK_OFFSET
            state, uptime = "none", None
            r = raw.get((rid, idx)) if rid in probe_ids else None
            if r:
                if r["n"] == r["mt"]:
                    state = "maintenance"
                elif r["dn"]:
                    state = "down"
                elif r["pr"]:
                    state = "problems"
                else:
                    state = "ok"
                counted = r["n"] - r["mt"]
                uptime = round(100.0 * r["ok"] / counted, 2) if counted > 0 else None
            elif rid not in probe_ids and b0 <= now:
                state = "ok"              # у категорий приложения «нет сбоев» = работает; у прошлого без записей данных нет
            for i in mine:
                if i["started"] < b1 and (i["ended"] if i["ended"] is not None else math.inf) > b0:
                    state = worst(state, i["severity"])
            cells.append({"state": state, "uptime": uptime})
        rows.append({"id": rid, "title": title, "cells": cells})
    return {"period": period, "bucket_seconds": size, "start": start, "end": end, "rows": rows}

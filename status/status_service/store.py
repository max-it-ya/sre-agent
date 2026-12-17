"""SQLite страницы статуса: сырые проверки, суточные агрегаты и инциденты."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

MSK = timezone(timedelta(hours=3))

SCHEMA = """
CREATE TABLE IF NOT EXISTS checks(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, component TEXT NOT NULL,
  state TEXT NOT NULL, latency_ms INTEGER, detail TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS checks_ts ON checks(ts);
CREATE TABLE IF NOT EXISTS daily(day TEXT NOT NULL, component TEXT NOT NULL, checks INTEGER NOT NULL DEFAULT 0,
  ok INTEGER NOT NULL DEFAULT 0, problems INTEGER NOT NULL DEFAULT 0, down INTEGER NOT NULL DEFAULT 0,
  maintenance INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(day, component));
CREATE TABLE IF NOT EXISTS incidents(id INTEGER PRIMARY KEY AUTOINCREMENT, component TEXT NOT NULL,
  started REAL NOT NULL, ended REAL, peak TEXT NOT NULL DEFAULT 'down');
CREATE INDEX IF NOT EXISTS incidents_started ON incidents(started);
CREATE TABLE IF NOT EXISTS reports(id TEXT PRIMARY KEY, component TEXT NOT NULL, text TEXT NOT NULL,
  occurred REAL NOT NULL, published REAL);
CREATE TABLE IF NOT EXISTS app_incidents(id TEXT PRIMARY KEY, category TEXT NOT NULL, severity TEXT NOT NULL,
  started REAL NOT NULL, ended REAL);
CREATE INDEX IF NOT EXISTS app_incidents_started ON app_incidents(started);
CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def day_msk(ts: float) -> str:
    return datetime.fromtimestamp(ts, MSK).strftime("%Y-%m-%d")


class Store:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._c = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._c.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._c.executescript(SCHEMA)

    def execute(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._c.execute(sql, args)

    def all(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._c.execute(sql, args).fetchall()]

    def one(self, sql: str, args: tuple = ()) -> dict | None:
        with self._lock:
            r = self._c.execute(sql, args).fetchone()
            return dict(r) if r else None

    def kv_get(self, key: str, default: Any = None) -> Any:
        r = self.one("SELECT value FROM kv WHERE key=?", (key,))
        return json.loads(r["value"]) if r else default

    def kv_set(self, key: str, value: Any) -> None:
        self.execute("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, json.dumps(value, ensure_ascii=False)))

    def record_check(self, ts: float, component: str, state: str, latency_ms: int | None, detail: str = "") -> None:
        self.execute("INSERT INTO checks(ts,component,state,latency_ms,detail) VALUES(?,?,?,?,?)",
                     (ts, component, state, latency_ms, detail[:500]))
        self.execute("""INSERT INTO daily(day,component,checks,ok,problems,down,maintenance) VALUES(?,?,1,?,?,?,?)
                        ON CONFLICT(day,component) DO UPDATE SET checks=checks+1, ok=ok+excluded.ok,
                        problems=problems+excluded.problems, down=down+excluded.down, maintenance=maintenance+excluded.maintenance""",
                     (day_msk(ts), component, int(state == "ok"), int(state == "problems"),
                      int(state == "down"), int(state == "maintenance")))

    def prune(self, before: float) -> None:
        self.execute("DELETE FROM checks WHERE ts < ?", (before,))

    def open_incident(self, component: str, ts: float) -> None:
        self.execute("INSERT INTO incidents(component,started,peak) VALUES(?,?, 'down')", (component, ts))

    def close_incident(self, component: str, ts: float) -> None:
        self.execute("UPDATE incidents SET ended=? WHERE component=? AND ended IS NULL", (ts, component))

    def incidents(self, limit: int = 10) -> list[dict]:
        return self.all("SELECT id,component,started,ended,peak FROM incidents ORDER BY started DESC LIMIT ?", (limit,))

    # ---- публичные тексты причин (ADR-038): приложение одобряет, статус-сайт только забирает и хранит
    MAX_REPORT = 400
    MATCH_WINDOW = 900.0                 # ±15 минут вокруг сбоя

    def save_reports(self, items: list) -> int:
        n = 0
        for it in items:
            if not isinstance(it, dict):
                continue
            rid, comp, text, occ = it.get("id"), it.get("component"), it.get("text"), it.get("occurred")
            if not (isinstance(rid, str) and isinstance(comp, str) and isinstance(text, str) and isinstance(occ, (int, float))) or not text.strip():
                continue
            pub = it.get("published")
            self.execute("INSERT INTO reports(id,component,text,occurred,published) VALUES(?,?,?,?,?) "
                         "ON CONFLICT(id) DO UPDATE SET text=excluded.text, component=excluded.component, occurred=excluded.occurred, published=excluded.published",
                         (rid[:64], comp[:64], text.strip()[:self.MAX_REPORT], float(occ), float(pub) if isinstance(pub, (int, float)) else None))
            n += 1
        return n

    def report_for(self, component: str, started: float, ended: float | None, now: float) -> dict | None:
        """Текст причины для сбоя: тот же компонент, время в окне ±15 минут вокруг сбоя; при нескольких берётся ближайший к началу."""
        lo, hi = started - self.MATCH_WINDOW, (ended if ended is not None else now) + self.MATCH_WINDOW
        return self.one("SELECT id,text,published FROM reports WHERE component=? AND occurred>=? AND occurred<=? "
                        "ORDER BY ABS(occurred-?) LIMIT 1", (component, lo, hi, started))

    # ---- инциденты приложения по категориям (ADR-045): приложение отдаёт категории без имён сервисов, сайт хранит копию
    def save_app_incidents(self, categories: list, items: list) -> int:
        cats = [{"id": c["id"][:64], "title": c["title"][:60]} for c in categories
                if isinstance(c, dict) and isinstance(c.get("id"), str) and isinstance(c.get("title"), str)]
        self.kv_set("categories", cats)
        n = 0
        # приложение отдаёт полный список окна, поэтому прежние записи заменяются целиком
        self.execute("DELETE FROM app_incidents")
        for it in items:
            if not isinstance(it, dict):
                continue
            iid, cat, sev, st, en = it.get("id"), it.get("category"), it.get("severity"), it.get("started"), it.get("ended")
            if not (isinstance(iid, str) and isinstance(cat, str) and isinstance(st, (int, float))):
                continue
            if sev not in ("problems", "down"):
                sev = "problems"
            self.execute("INSERT OR REPLACE INTO app_incidents(id,category,severity,started,ended) VALUES(?,?,?,?,?)",
                         (iid[:64], cat[:64], sev, float(st), float(en) if isinstance(en, (int, float)) else None))
            n += 1
        return n

    def app_incidents(self, since: float) -> list[dict]:
        return self.all("SELECT id,category,severity,started,ended FROM app_incidents WHERE ended IS NULL OR ended>=? ORDER BY started", (since,))

    def probe_incidents(self, since: float) -> list[dict]:
        return self.all("SELECT component AS category, 'down' AS severity, started, ended FROM incidents "
                        "WHERE ended IS NULL OR ended>=? ORDER BY started", (since,))

    def raw_buckets(self, since: float, until: float, size: int, offset: int) -> dict[tuple[str, int], dict]:
        """Сырые проверки, сгруппированные по корзинам (сдвиг offset — часовой пояс страницы)."""
        rows = self.all("SELECT component, CAST((ts+?)/? AS INTEGER) AS b, COUNT(*) AS n, SUM(state='ok') AS ok, SUM(state='problems') AS pr, "
                        "SUM(state='down') AS dn, SUM(state='maintenance') AS mt FROM checks WHERE ts>=? AND ts<? GROUP BY component, b",
                        (offset, size, since, until))
        return {(r["component"], r["b"]): r for r in rows}

    def history(self, days: int, now: float | None = None) -> list[dict]:
        days = max(1, min(days, 400))
        now = time.time() if now is None else now
        today = datetime.fromtimestamp(now, MSK).date()
        start = (today - timedelta(days=days - 1)).isoformat()
        rows = self.all("SELECT day,component,checks,ok,problems,down,maintenance FROM daily WHERE day>=? ORDER BY day", (start,))
        by_day: dict[str, dict] = {}
        for r in rows:
            item = by_day.setdefault(r["day"], {})
            counted = r["checks"] - r["maintenance"]
            uptime = round(100.0 * r["ok"] / counted, 2) if counted > 0 else None
            if r["checks"] == r["maintenance"]:
                state = "maintenance"
            elif r["down"] > 0:
                state = "down"
            elif r["problems"] > 0:
                state = "problems"
            else:
                state = "ok"
            item[r["component"]] = {"state": state, "uptime": uptime, "checks": r["checks"]}
        out = []
        for i in range(days):
            d = (today - timedelta(days=days - 1 - i)).isoformat()
            out.append({"date": d, "components": by_day.get(d, {})})
        return out

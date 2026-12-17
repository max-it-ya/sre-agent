"""Проверки и состояние компонентов. Внешние вызовы изолированы, чтобы тесты шли без сети."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Callable

import httpx

from .config import Settings
from .store import Store
from .timeline import worst

COMPONENTS: tuple[tuple[str, str], ...] = (
    ("site", "Сайт"),
    ("panel", "Панель управления"),
    ("knowledge", "База знаний"),
)
TITLES = dict(COMPONENTS)


@dataclass
class Fetch:
    code: int
    body: str
    latency_ms: int


def http_fetch(url: str, headers: dict[str, str] | None = None, timeout: float = 5.0) -> Fetch:
    started = time.monotonic()
    try:
        r = httpx.get(url, headers=headers or {}, timeout=timeout, follow_redirects=False)
        return Fetch(r.status_code, r.text[:20000], int((time.monotonic() - started) * 1000))
    except httpx.HTTPError as e:
        return Fetch(0, type(e).__name__, int((time.monotonic() - started) * 1000))


def _json(body: str) -> dict | None:
    try:
        value = json.loads(body)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


class Monitor:
    def __init__(self, cfg: Settings, store: Store, fetch: Callable[..., Fetch] = http_fetch, now: Callable[[], float] = time.time):
        self.cfg, self.store, self.fetch, self.now = cfg, store, fetch, now

    def _probe(self, url: str, headers: dict[str, str] | None = None) -> tuple[bool, int]:
        f = self.fetch(url, headers=headers, timeout=self.cfg.timeout_seconds)
        return 0 < f.code < 400, f.latency_ms

    def _internal(self, url: str, token: str) -> tuple[dict | None, int]:
        f = self.fetch(url, headers={"Authorization": f"Bearer {token}"}, timeout=self.cfg.timeout_seconds)
        if f.code != 200:
            return None, f.latency_ms
        return _json(f.body), f.latency_ms

    def _containers_ok(self, panel: dict | None, names: tuple[str, ...]) -> bool:
        if panel is None:                      # нет сигнала панели: по решению считаем недоступным
            return False
        rows = {r.get("service"): r for r in panel.get("services", []) if isinstance(r, dict)}
        for name in names:
            row = rows.get(name)
            if not row or row.get("state") != "running" or row.get("health") not in ("", "healthy"):
                return False
        return True

    def cycle(self) -> dict:
        now = self.now()
        panel, panel_ms = self._internal(self.cfg.deploy_status_url, self.cfg.deploy_token)
        site_ok, site_ms = self._probe(self.cfg.public_url + "/")
        health_ok, health_ms = self._probe(self.cfg.public_url + "/health")
        panel_probe_ok, panel_probe_ms = self._probe(self.cfg.public_panel_url)
        ready, ready_ms = self._internal(self.cfg.app_ready_url, self.cfg.app_token)
        ready_ok = bool(ready and ready.get("status") == "ok" and all((ready.get("checks") or {}).values()))

        maintenance = bool(panel and panel.get("deploying"))
        checks: dict[str, tuple[bool, int, str]] = {
            "site": (site_ok and health_ok and self._containers_ok(panel, ("frontend", "backend")),
                     max(site_ms, health_ms, panel_ms), "проба сайта или контейнеры"),
            "panel": (panel_probe_ok and panel is not None and self._containers_ok(panel, ()),
                      max(panel_probe_ms, panel_ms), "проба панели или её служебный ответ"),
            "knowledge": (ready_ok and self._containers_ok(panel, tuple(self.cfg.knowledge_services)),
                          max(ready_ms, panel_ms), "готовность базы знаний или контейнеры"),
        }

        out = []
        for cid, title in COMPONENTS:
            ok, latency, detail = checks[cid]
            prev = self.store.kv_get(f"state:{cid}", "unknown")
            if maintenance:
                state, fails = "maintenance", 0
            elif ok:
                state, fails = "ok", 0
            else:
                fails = int(self.store.kv_get(f"fails:{cid}", 0)) + 1
                state = "down" if fails >= self.cfg.failure_threshold else "problems"
            if state == "down" and prev != "down":
                self.store.open_incident(cid, now)
            if prev == "down" and state != "down":
                self.store.close_incident(cid, now)
            self.store.record_check(now, cid, state, latency, detail if state != "ok" else "")
            self.store.kv_set(f"state:{cid}", state)
            self.store.kv_set(f"fails:{cid}", fails)
            out.append({"id": cid, "title": title, "state": state, "latency_ms": latency, "checked_at": now})

        self.sync_reports()
        self.sync_incidents()
        cats = self.category_states(out, now)
        out_all = out + [{"state": c["state"]} for c in cats if c["id"] not in TITLES]
        self.store.prune(now - self.cfg.raw_days * 86400)
        summary = {"overall": self._overall(out_all), "maintenance": maintenance, "updated_at": now, "components": out, "categories": cats}
        self.store.kv_set("summary", summary)
        return summary

    def sync_reports(self) -> None:
        """Забирает одобренные тексты причин у приложения (только чтение, тем же токеном). Нет ответа — остаются сохранённые."""
        try:
            data, _ = self._internal(self.cfg.app_reports_url, self.cfg.app_token)
            if data and isinstance(data.get("items"), list):
                self.store.save_reports(data["items"])
        except Exception:
            self.store.kv_set("last_reports_error", "sync")

    def sync_incidents(self) -> None:
        """Забирает категории и инциденты приложения (ADR-045). Нет ответа — остаётся сохранённое."""
        try:
            data, _ = self._internal(self.cfg.app_incidents_url, self.cfg.app_token)
            if data and isinstance(data.get("items"), list) and isinstance(data.get("categories"), list):
                self.store.save_app_incidents(data["categories"], data["items"])
        except Exception:
            self.store.kv_set("last_incidents_error", "sync")

    def category_states(self, components: list[dict], now: float) -> list[dict]:
        """Состояние категорий приложения: открытый инцидент → «Проблемы», «Недоступна» при падении контейнера.
        Если id категории совпадает с компонентом проб, берётся худшее из пробы и инцидента."""
        probe = {c["id"]: c["state"] for c in components}
        open_by_cat: dict[str, str] = {}
        for i in self.store.app_incidents(now):
            if i["ended"] is None:
                open_by_cat[i["category"]] = worst(open_by_cat.get(i["category"], "none"), i["severity"])
        out = []
        for c in self.store.kv_get("categories", []):
            if c["id"] in TITLES:
                continue
            out.append({"id": c["id"], "title": c["title"], "state": open_by_cat.pop(c["id"], "ok")})
        for cid, sev in open_by_cat.items():          # «Прочее» и категории, пропавшие из профиля
            if cid not in TITLES:
                out.append({"id": cid, "title": "Прочее" if cid == "other" else cid, "state": sev})
        for cid, sev in open_by_cat.items():          # инцидент в категории, совпадающей с пробой: худшее из двух
            if cid in probe:
                for comp in components:
                    if comp["id"] == cid:
                        comp["state"] = worst(comp["state"], sev)
        return out

    @staticmethod
    def _overall(components: list[dict]) -> str:
        states = {c["state"] for c in components}
        if "down" in states:
            return "down"
        if "maintenance" in states:
            return "maintenance"
        if "problems" in states or "unknown" in states:
            return "problems"
        return "ok"

    def summary(self) -> dict:
        saved = self.store.kv_get("summary")
        if saved:
            return saved
        return {"overall": "unknown", "maintenance": False, "updated_at": None,
                "components": [{"id": cid, "title": title, "state": "unknown", "latency_ms": None, "checked_at": None}
                               for cid, title in COMPONENTS], "categories": []}

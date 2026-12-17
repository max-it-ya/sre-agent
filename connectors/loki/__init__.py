"""Коннектор «Loki»: запросы query_range по метке сервиса. Только чтение (GET)."""
from __future__ import annotations

import re
import time

import httpx

LABEL_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
VALUE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,127}$")


class Loki:
    def __init__(self, url: str, token: str = "", label: str = "service", client: httpx.Client | None = None):
        if not url:
            raise ValueError("url: обязательное поле — адрес Loki (например http://loki:3100)")
        if not re.match(r"^https?://[A-Za-z0-9][A-Za-z0-9.:_-]*(/[A-Za-z0-9._~/-]*)?$", url):
            raise ValueError("url: адрес вида https://loki.example:3100")
        if not LABEL_RE.match(label or "service"):
            raise ValueError("label: имя метки Loki")
        self.url, self.token, self.label, self.http = url.rstrip("/"), token, label or "service", client

    def _get(self, path: str, params: dict) -> dict:
        h = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        try:
            r = (self.http or httpx).get(self.url + path, params=params, headers=h, timeout=10, follow_redirects=False)
            r.raise_for_status()
        except httpx.HTTPStatusError as e:
            raise RuntimeError(f"Loki ответил кодом {e.response.status_code}") from None
        except httpx.HTTPError as e:
            raise RuntimeError(f"Loki недоступен: {type(e).__name__}") from None
        return r.json()

    def services(self) -> list[str]:
        d = self._get(f"/loki/api/v1/label/{self.label}/values", {})
        return [v for v in d.get("data", []) if isinstance(v, str) and VALUE_RE.match(v)][:200]

    def read_logs(self, service: str, since_minutes: int = 15, limit: int = 200) -> list[str]:
        if not VALUE_RE.match(service or ""):
            raise LookupError(f"сервис «{service}» не найден")
        end = time.time_ns()
        d = self._get("/loki/api/v1/query_range", {"query": '{%s="%s"}' % (self.label, service), "limit": int(limit), "direction": "backward",
                                                    "start": end - int(since_minutes) * 60 * 10**9, "end": end})
        rows = [(int(ts), line) for s in d.get("data", {}).get("result", []) for ts, line in s.get("values", [])]
        return [line for _, line in sorted(rows)][-int(limit):]

    def check(self) -> str:
        return f"значений метки «{self.label}»: {len(self.services())}"

"""Смоук-проверки: коротко и без побочных эффектов (только чтение)."""
from __future__ import annotations

import time
from typing import Callable

import httpx

from .config import Settings
from .dockerops import Ops


def http_ok(url: str, timeout: float = 5.0) -> bool:
    try:
        return 200 <= httpx.get(url, timeout=timeout, follow_redirects=True).status_code < 400
    except httpx.HTTPError:
        return False


def run_smoke(cfg: Settings, ops: Ops, get: Callable[[str], bool] = http_ok) -> list[dict]:
    checks: list[tuple[str, Callable[[], bool]]] = [
        ("Здоровье приложения", lambda: get(cfg.app_health_url)),
        ("Postgres отвечает", ops.pg_ready),
    ]
    for item in cfg.smoke_urls:
        name, _, url = item.partition("=")
        if url:
            checks.append((name.strip() or url, lambda u=url: get(u.strip())))
    out = []
    for name, fn in checks:
        t0 = time.time()
        try:
            ok = bool(fn())
        except Exception:  # проверка не должна ронять сервис
            ok = False
        out.append({"name": name, "ok": ok, "ms": int((time.time() - t0) * 1000)})
    return out

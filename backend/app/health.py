"""Проверки готовности приложения: общие для страницы статуса (/internal/readiness) и детектора инцидентов (ADR-030)."""
from __future__ import annotations

import httpx
import sqlalchemy as sa

from .config import Settings


def readiness(engine: sa.Engine, cfg: Settings) -> dict:
    checks: dict[str, bool] = {"db": False, "embeddings": False}
    try:
        with engine.connect() as c:
            c.execute(sa.text("SELECT 1"))
            checks["db"] = bool(c.execute(sa.text("SELECT extversion FROM pg_extension WHERE extname='vector'")).scalar())
    except Exception:
        pass
    if cfg.embed_base_url:
        root = cfg.embed_base_url.removesuffix("/v1")
        try:
            checks["embeddings"] = httpx.get(root + "/health", timeout=2).status_code == 200
        except httpx.HTTPError:
            checks["embeddings"] = False
    else:
        checks["embeddings"] = True        # эмбеддинги у внешнего провайдера не проверяем
    return {"status": "ok" if all(checks.values()) else "degraded", "checks": checks}

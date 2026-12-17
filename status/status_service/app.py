"""Публичная страница статуса: HTML, JSON и фоновые пробы. Без входа и без изменения данных."""
from __future__ import annotations

import os
import tempfile
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import Settings
from .monitor import Monitor, TITLES
from .store import Store
from . import timeline

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                               "frame-ancestors 'none'; base-uri 'self'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex",
    "Strict-Transport-Security": "max-age=31536000",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
}


def build_app(cfg: Settings, store: Store, monitor: Monitor, ui_dir: Path, start_monitor: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop = threading.Event()

        def loop():
            while not stop.is_set():
                try:
                    monitor.cycle()
                except Exception as e:  # проба не должна убивать процесс; наружу текст ошибки не отдаём
                    store.kv_set("last_cycle_error", type(e).__name__)
                stop.wait(cfg.interval_seconds)

        thread = None
        if start_monitor:
            thread = threading.Thread(target=loop, daemon=True, name="status-probes")
            thread.start()
        yield
        stop.set()
        if thread:
            thread.join(timeout=2)

    app = FastAPI(title="Статус сервисов", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def guard(request, call_next):
        resp = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            resp.headers.setdefault(k, v)
        if request.url.path.startswith("/api/") or request.url.path in ("/", "/health"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/health")
    def health():
        return {"status": "ok", "preflight": cfg.preflight}

    @app.get("/api/summary")
    def summary():
        return monitor.summary()

    @app.get("/api/history")
    def history(days: int = 90):
        if not 1 <= days <= 400:
            raise HTTPException(400, "days: от 1 до 400")
        return {"days": store.history(days)}

    def titles() -> dict[str, str]:
        return timeline.category_titles(store, TITLES)

    @app.get("/api/bars")
    def bars(period: str = timeline.DEFAULT_PERIOD):
        if period not in timeline.PERIODS:
            raise HTTPException(400, "period: " + ", ".join(timeline.PERIODS))
        t = titles()
        used = {i["category"] for i in timeline.collect(store, monitor.now(), timeline.PERIODS[period][0], 0)}
        spec = [(cid, title) for cid, title in TITLES.items()]
        spec += [(c["id"], c["title"]) for c in store.kv_get("categories", []) if c["id"] not in TITLES]
        if "other" in used and "other" not in {r[0] for r in spec}:
            spec.append(("other", t["other"]))
        data = timeline.bars(store, period, monitor.now(), spec, set(TITLES), cfg.min_minutes * 60)
        data["periods"] = list(timeline.PERIODS)
        return data

    @app.get("/api/incidents")
    def incidents(limit: int = 10, days: int = 90):
        if not 1 <= limit <= 100:
            raise HTTPException(400, "limit: от 1 до 100")
        if not 1 <= days <= 90:
            raise HTTPException(400, "days: от 1 до 90")
        return {"items": timeline.incident_list(store, monitor.now(), titles(), days, cfg.merge_hours * 3600, cfg.min_minutes * 60, limit)}

    @app.get("/")
    def index():
        return FileResponse(ui_dir / "index.html")

    app.mount("/assets", StaticFiles(directory=str(ui_dir / "assets")), name="assets")
    return app


def create_app() -> FastAPI:  # uvicorn status_service.app:create_app --factory
    cfg = Settings.from_env()
    if cfg.preflight:
        cfg = Settings(**{**cfg.__dict__, "db_path": Path(tempfile.mkdtemp(prefix="status-preflight-")) / "status.db"})
    store = Store(cfg.db_path)
    monitor = Monitor(cfg, store)
    ui = Path(os.environ.get("STATUS_UI_DIR", Path(__file__).resolve().parent.parent / "static"))
    return build_app(cfg, store, monitor, ui, start_monitor=not cfg.preflight)

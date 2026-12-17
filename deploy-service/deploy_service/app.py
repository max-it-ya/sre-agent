"""HTTP API и раздача интерфейса. Любое изменение идёт через заявку (core.propose) и подтверждения."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse

from . import envfile
from .appapi import AppApiError, HttpAppApi
from .auth import COOKIE
from .config import ConfigError, Settings
from .confirm import ConfirmError
from .core import Core
from .dockerops import ComposeOps, OpsError
from .registry import GhcrRegistry, RegistryError
from .smoke import http_ok
from .stand import ComposeStand
from .store import Store
from .versions import short, status as version_status
from .telegram import BotRunner, HttpGateway

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def build_app(core: Core, ui_dir: Path | None = None, start_bot: bool = False) -> FastAPI:
    cfg = core.cfg

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop = threading.Event()
        bot = None
        if start_bot and not cfg.preflight and cfg.telegram_token:
            bot = BotRunner(core.login.gw, core.login)
            bot.start()

        def sweep():
            while not stop.wait(30):
                try:
                    core.confirm.expire_stale()
                    core.sessions.purge()
                except Exception:
                    pass

        threading.Thread(target=sweep, daemon=True, name="sweeper").start()
        if core.background and not cfg.preflight:
            core.backups.interrupt_requests()
            threading.Thread(target=core.backups.run, args=(stop, core.operation), daemon=True, name="backups").start()
        yield
        stop.set()
        if bot:
            bot.stop.set()

    app = FastAPI(title="Сервис деплоя", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            same = {cfg.deploy_host, request.headers.get("host", "")}  # тот же источник: Host запроса или наш поддомен
            if origin and origin.split("://", 1)[-1] not in same:
                return JSONResponse({"error": "запрос с чужого источника отклонён"}, status_code=403)
            if request.headers.get("x-requested-with") != "deploy-ui":
                return JSONResponse({"error": "нужен заголовок X-Requested-With"}, status_code=403)
        resp = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            resp.headers.setdefault(k, v)
        return resp

    def admin(request: Request) -> int:
        tg = core.sessions.lookup(request.cookies.get(COOKIE))
        if tg is None:
            raise HTTPException(401, "нужен вход")
        return tg

    def wrap(fn):
        try:
            return fn()
        except ConfirmError as e:
            raise HTTPException(400, str(e)) from e
        except RegistryError as e:
            raise HTTPException(502, str(e)) from e

    @app.get("/health")
    def health():
        return {"status": "ok", "preflight": cfg.preflight}

    @app.get("/internal/status")
    def internal_status(request: Request):
        """Чтение для публичной страницы статуса: только состояние, без управления."""
        tok = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not cfg.status_deploy_token or not hmac.compare_digest(tok, cfg.status_deploy_token):
            raise HTTPException(401, "токен статуса неверен")
        try:
            services, ops_error = core.ops.status(), None
        except OpsError as e:
            services, ops_error = [], str(e)
        return {"frozen": core.deployer.frozen(), "deploying": core.deployer.deploying(),
                "last_deploy": core.store.kv_get("deployed_at"), "version": core.deployer.current_tag(),
                "services": services, "ops_error": ops_error}

    # ---------- вход
    @app.post("/api/auth/start")
    def auth_start(request: Request):
        try:
            return core.login.start(request.client.host if request.client else "?")
        except PermissionError as e:
            raise HTTPException(429, str(e)) from e

    @app.get("/api/auth/poll/{attempt_id}")
    def auth_poll(attempt_id: str, response: Response):
        res = core.login.poll(attempt_id)
        if res["status"] == "approved":
            tg = core.login.consume_approved(attempt_id)
            if tg is not None:
                raw = core.sessions.create(tg)
                response.set_cookie(COOKIE, raw, max_age=cfg.session_ttl_seconds, httponly=True, samesite="strict",
                                    secure=cfg.cookie_secure, path="/")
                core.store.journal(tg, "login", "ok", "сессия создана")
                return {"status": "approved"}
            return {"status": "used"}
        return {"status": res["status"]}

    @app.post("/api/auth/cli-login")
    async def auth_cli_login(request: Request, response: Response):
        """Вход по одноразовой ссылке, выданной командой на сервере (python -m deploy_service.cli login-link)."""
        if not core.login.limit_start.allow(request.client.host if request.client else "?"):
            raise HTTPException(429, "слишком много попыток")
        body = await request.json()
        tg = core.login.redeem_cli(str(body.get("token", "")))
        if tg is None:
            raise HTTPException(400, "ссылка недействительна или устарела")
        raw = core.sessions.create(tg)
        response.set_cookie(COOKIE, raw, max_age=cfg.session_ttl_seconds, httponly=True, samesite="strict", secure=cfg.cookie_secure, path="/")
        core.store.journal(tg, "login", "ok", "вход по ссылке из командной строки")
        return {"ok": True}

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response):
        core.sessions.delete(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/me")
    def me(tg: int = Depends(admin)):
        row = core.store.one("SELECT name FROM admins WHERE tg_id=?", (tg,)) or {}
        return {"tg_id": tg, "name": row.get("name", ""), "base_domain": cfg.base_domain, "deploy_host": cfg.deploy_host}

    # ---------- обзор
    @app.get("/api/overview")
    def overview(tg: int = Depends(admin)):
        try:
            services = core.ops.status()
            ops_error = None
        except OpsError as e:
            services, ops_error = [], str(e)
        d = core.deployer
        return {"current_tag": d.current_tag(), "current_label": short(d.current_tag()), "deployed_at": core.store.kv_get("deployed_at"), "frozen": d.frozen(),
                "services": services, "ops_error": ops_error, "app_healthy": http_ok(cfg.app_health_url),
                "app_host": cfg.base_domain, "last_tests": core.store.kv_get("last_tests"),
                "admins": len(core.store.admin_ids())}

    @app.get("/api/tags")
    def tags(kind: str = "app", tg: int = Depends(admin)):
        """Версии с короткими обозначениями для приложения, панели и страницы статуса."""
        packages = {"deploy": cfg.ghcr_deploy_package, "status": cfg.ghcr_status_package}
        if kind not in ("app", *packages):
            raise HTTPException(400, "kind: app, deploy или status")
        versions = wrap(lambda: core.registry.list_versions(packages.get(kind)))
        if kind in packages:
            return version_status(versions, None, None)
        return version_status(versions, core.deployer.current_tag(), core.store.kv_get("current_version"))

    # ---------- новая версия: вебхук от CI и баннер
    @app.post("/hooks/release", status_code=202)
    async def release_hook(request: Request):
        """CI после публикации образа: подпись HMAC-SHA256 от «<время>.<тело>» общим секретом; сам по себе ничего не выкатывает."""
        secret = cfg.release_webhook_secret
        if not secret:
            raise HTTPException(404, "вебхук не включён (RELEASE_WEBHOOK_SECRET)")
        raw = await request.body()
        ts = request.headers.get("x-release-timestamp", "")
        sig = request.headers.get("x-release-signature", "").removeprefix("sha256=")
        ok = ts.isdigit() and abs(time.time() - int(ts)) <= 600 and len(raw) <= 4096
        want = hmac.new(secret.encode(), ts.encode() + b"." + raw, hashlib.sha256).hexdigest()
        if not ok or not hmac.compare_digest(sig, want):
            raise HTTPException(401, "подпись не принята")
        try:
            body = json.loads(raw)
        except ValueError as e:
            raise HTTPException(400, "тело не JSON") from e
        kind, sha = str(body.get("kind", "")), str(body.get("sha", ""))
        if kind not in ("app", "self") or not re.fullmatch(r"[0-9a-f]{7,40}", sha):
            raise HTTPException(400, "нужны kind (app|self) и sha")
        notice = core.store.kv_get("release_notice", {}) or {}
        notice[kind] = {"sha": sha[:40], "at": int(time.time())}
        core.store.kv_set("release_notice", notice)
        return {"ok": True}

    @app.get("/api/release")
    def release_state(tg: int = Depends(admin)):
        """Что предложить выкатить: приложение (новее установленного) и сам сервис деплоя (после вебхука)."""
        notice = core.store.kv_get("release_notice", {}) or {}
        out: dict = {"webhook": bool(cfg.release_webhook_secret), "app": None, "self": None}
        try:
            st = version_status(core.registry.list_versions(None), core.deployer.current_tag(), core.store.kv_get("current_version"))
            if st["up_to_date"] is False and st["newest"]:
                out["app"] = {"short": st["newest"]["short"], "tag": st["newest"]["deploy_tag"], "current": (st["current"] or {}).get("short")}
        except RegistryError:
            pass
        if "self" in notice:
            try:
                newest = core.registry.list_versions(cfg.ghcr_deploy_package)[:1]
                if newest:
                    n = version_status(newest, None, None)["newest"]
                    if str(n["id"]) != str(core.store.kv_get("self_version")):
                        out["self"] = {"short": n["short"], "tag": n["deploy_tag"]}
            except RegistryError:
                pass
        out["frozen"] = core.deployer.frozen()
        return out

    # ---------- заявки
    @app.get("/api/requests")
    def requests_list(tg: int = Depends(admin)):
        return {"requests": core.list_requests(60), "me": tg}

    @app.post("/api/requests")
    async def requests_create(request: Request, tg: int = Depends(admin)):
        body = await request.json()
        action = str(body.get("action", ""))
        return wrap(lambda: core.public_request(core.propose(action, body.get("params") or {}, tg)))

    @app.post("/api/requests/{rid}/sign")
    def requests_sign(rid: str, tg: int = Depends(admin)):
        return wrap(lambda: core.public_request(core.sign(rid, tg)))

    @app.post("/api/requests/{rid}/reject")
    def requests_reject(rid: str, tg: int = Depends(admin)):
        return wrap(lambda: core.public_request(core.reject(rid, tg)))

    # ---------- env (значения секретов не отдаются)
    @app.get("/api/env")
    def env_list(tg: int = Depends(admin)):
        return {"items": envfile.read_masked(cfg.app_env_file), "file": Path(cfg.app_env_file).name}

    # ---------- стенд Гоши
    def stand_on():
        if not cfg.stand_enabled or core.stand is None:
            raise HTTPException(404, "стенд не включён (STAND_ENABLED=1)")

    @app.get("/api/stand")
    def stand_info(tg: int = Depends(admin)):
        if not cfg.stand_enabled or core.stand is None:
            return {"enabled": False}
        try:
            services, err = core.stand.status(), None
        except OpsError as e:
            services, err = [], str(e)
        return {"enabled": True, "host": cfg.stand_host, "url": f"https://{cfg.stand_host}", "repo": cfg.stand_repo_url, "default_ref": cfg.stand_ref,
                "deployed": core.store.kv_get("stand_deployed"), "code": core.stand.current(), "services": services, "ops_error": err,
                "env_exists": Path(cfg.stand_env_file).exists(), "service_names": cfg.stand_services}

    @app.get("/api/stand/env")
    def stand_env(tg: int = Depends(admin)):
        stand_on()
        return {"items": envfile.read_masked(cfg.stand_env_file), "file": Path(cfg.stand_env_file).name}

    @app.get("/api/stand/logs")
    def stand_logs(service: str, lines: int = 200, tg: int = Depends(admin)):
        stand_on()
        if service not in cfg.stand_services:
            raise HTTPException(400, "сервис не входит в список стенда")
        try:
            return {"text": core.stand.logs(service, lines)}
        except OpsError as e:
            raise HTTPException(400, str(e)) from e

    # ---------- люди
    @app.get("/api/people")
    def people(tg: int = Depends(admin)):
        admins = core.store.all("SELECT tg_id,name,added_at FROM admins ORDER BY added_at")
        try:
            users, available = core.appapi.list_users(), True
        except AppApiError:
            users, available = [], False
        return {"admins": admins, "users": users, "users_available": available, "me": tg}

    @app.get("/api/backups")
    def backups(tg: int = Depends(admin)):
        return core.backup_overview()

    # ---------- журнал
    @app.get("/api/journal")
    def journal(limit: int = 100, tg: int = Depends(admin)):
        limit = max(1, min(limit, 500))
        names = {a["tg_id"]: a["name"] for a in core.store.all("SELECT tg_id,name FROM admins")}
        rows = core.store.all("SELECT ts,actor,action,status,detail FROM journal ORDER BY id DESC LIMIT ?", (limit,))
        for r in rows:
            r["actor_name"] = names.get(r["actor"], "") if r["actor"] else ""
        return {"items": rows}

    # ---------- интерфейс
    if ui_dir and (ui_dir / "index.html").exists():
        @app.get("/{path:path}")
        def spa(path: str):
            if path.startswith("api/"):
                raise HTTPException(404)
            f = (ui_dir / path).resolve()
            if path and f.is_file() and ui_dir.resolve() in f.parents:
                return FileResponse(f)
            return FileResponse(ui_dir / "index.html")

    return app


def create_app() -> FastAPI:  # uvicorn deploy_service.app:create_app --factory
    cfg = Settings.from_env()
    if cfg.preflight:
        cfg.data_dir = Path(tempfile.mkdtemp(prefix="deploy-preflight-"))
    store = Store(cfg.db_path)
    gateway = HttpGateway(cfg.telegram_token) if cfg.telegram_token else _NoGateway()
    core = Core(cfg, store, ComposeOps(cfg), GhcrRegistry(cfg), HttpAppApi(cfg), gateway, stand=ComposeStand(cfg) if cfg.stand_enabled else None)
    ui = Path(os.environ.get("DEPLOY_UI_DIR", Path(__file__).resolve().parent.parent / "ui" / "dist"))
    return build_app(core, ui, start_bot=True)


class _NoGateway:
    def send(self, *a, **k): pass
    def get_updates(self, offset, timeout=25):
        time.sleep(timeout)
        return []
    def answer_callback(self, *a): pass

"""HTTP API основного сервиса. Роль берётся только из сессии; изменяющие действия идут через confirm.py."""
from __future__ import annotations

import hmac
import json
import queue
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from . import memory as mem
from .audit import Audit
from .guest_link import GuestLinks
from .auth.service import MAX_INVITE_HOURS, Sessions, TelegramAuth, Users
from .chat import Chat, QuotaExceeded
from .config import Settings
from .confirm import Confirm, ConfirmError
from .db import audit_log as A, confirm_requests as R, conversations as CV, messages as M, users as U, telegram_outbox as O, rag_staged as ST
from . import grant as grant_mod
from .handlers import build_handlers
from .health import readiness
from . import public_reports, conversations as convs, instructions as instr, incidents as inc, offender as off, profiles as prof, settings_store as sset, postmortem as pm
from .connector_hub import ConnectorHub, HubError
from .policy import FLOORS
from .redact import mask
from connectors.base import catalog
from mcp_server.tools import ToolRegistry

COOKIE = "sre_session"
HEADERS = {"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
           "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"}


@dataclass
class Services:
    cfg: Settings
    engine: sa.Engine
    audit: Audit
    users: Users
    sessions: Sessions
    auth: TelegramAuth
    confirm: Confirm
    tools: ToolRegistry
    chat: Chat
    executor: Any
    rag: Any
    hub: Any = None
    notifications: Any = None
    incidents: Any = None          # inc.Detector; None — вкладка работает без автозапуска
    llm: Any = None
    auto: Any = None               # AutoApprove (ADR-042)
    grant: Any = None              # GrantGuard (ADR-046): контроль гранта
    guest: Any = None              # GuestLinks (ADR-061): открытая гостевая ссылка


def _j(v: Any) -> Any:
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, dict):
        return {k: _j(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_j(x) for x in v]
    return float(v) if v.__class__.__name__ == "Decimal" else v


def build_app(s: Services) -> FastAPI:
    cfg = s.cfg
    hub = s.hub or ConnectorHub(s.engine, cfg)
    handlers = build_handlers(s.engine, s.executor, s.rag, cfg, hub, s.confirm, s.users, s.grant)
    if s.auto is not None:
        s.auto.handlers = handlers
    if s.notifications:
        s.notifications.handlers = handlers
    app = FastAPI(title="Дежурный SRE-агент", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            if origin and origin.split("://", 1)[-1] not in {cfg.base_domain, request.headers.get("host", "")}:
                return JSONResponse({"error": "запрос с чужого источника отклонён"}, status_code=403)
            if request.headers.get("x-requested-with") != "sre-ui":
                return JSONResponse({"error": "нужен заголовок X-Requested-With"}, status_code=403)
        resp = await call_next(request)
        for k, v in HEADERS.items():
            resp.headers.setdefault(k, v)
        return resp

    guests = s.guest or GuestLinks(s.engine, cfg, s.audit)
    GUEST_WRITE = ("/api/chat", "/api/conversations", "/api/attach", "/api/auth/logout")      # гость по ссылке меняет только свой чат

    def user(request: Request) -> dict:
        u = s.sessions.lookup(request.cookies.get(COOKIE))
        if not u:
            raise HTTPException(401, "нужен вход")
        if u.get("link_id") and request.method not in ("GET", "HEAD", "OPTIONS") and not request.url.path.startswith(GUEST_WRITE):
            raise HTTPException(403, "гостю по ссылке доступен только просмотр")       # ADR-061
        return u

    def admin(u: dict = Depends(user)) -> dict:
        if u["role"] != "admin":
            raise HTTPException(403, "только для админов")
        return u

    def wrap(fn):
        try:
            return fn()
        except (ConfirmError, ValueError, mem.MemoryError_, HubError, prof.ProfileError, convs.ConvError) as e:
            raise HTTPException(400, str(e)) from e

    def public_req(rid_or_row) -> dict:
        r = s.confirm.get(rid_or_row) if isinstance(rid_or_row, str) else rid_or_row
        names = {x.tg_id: x.name for x in _rows(sa.select(U.c.tg_id, U.c.name))}
        p = dict(r["params"])
        notify_status = s.notifications.request_status(r["id"]) if s.notifications else {}
        return _j({"id": r["id"], "action": r["action"], "summary": r["summary"], "status": r["status"], "required": r["required"],
                   "created": r["created"], "expires": r["expires"], "result": mask(r["result"]), "conversation_id": r.get("conversation_id"), "params": {k: v for k, v in p.items() if k != "text" or r["action"].startswith("memory") or r["action"] == "publish_report"},
                   "notification_status": notify_status,
                   "signers": [{"tg_id": g["tg_id"], "role": g["role"], "name": names.get(g["tg_id"], "")} for g in r["signers"]]})

    def _rows(q):
        with s.engine.connect() as c:
            return c.execute(q).all()

    @app.get("/health")
    def health():
        return {"status": "ok"}

    # ---- вход
    @app.post("/api/auth/start")
    def auth_start(request: Request):
        try:
            return s.auth.start(request.client.host if request.client else "?")
        except PermissionError as e:
            raise HTTPException(429, str(e)) from e

    @app.get("/api/auth/poll/{aid}")
    def auth_poll(aid: str, response: Response):
        res = s.auth.poll(aid)
        if res["status"] == "approved":
            tg = s.auth.consume_approved(aid)
            if tg is None:
                return {"status": "used"}
            response.set_cookie(COOKIE, s.sessions.create(tg), max_age=cfg.session_ttl_seconds, httponly=True, samesite="strict", secure=cfg.cookie_secure, path="/")
            s.audit.log("auth", "session", "ok", actor=tg)
            return {"status": "approved"}
        return {"status": res["status"]}

    @app.post("/api/auth/cli-login")
    async def auth_cli_login(request: Request, response: Response):
        """Вход по одноразовой ссылке, выданной командой на сервере (python -m app.cli login-link)."""
        if not s.auth.limit_start.allow(request.client.host if request.client else "?"):
            raise HTTPException(429, "слишком много попыток")
        tg = s.auth.redeem_cli(str((await request.json()).get("token", "")))
        if tg is None:
            raise HTTPException(400, "ссылка недействительна или устарела")
        response.set_cookie(COOKIE, s.sessions.create(tg), max_age=cfg.session_ttl_seconds, httponly=True, samesite="strict", secure=cfg.cookie_secure, path="/")
        s.audit.log("auth", "session", "ok", actor=tg, detail={"via": "cli-link"})
        return {"ok": True}

    @app.post("/api/auth/guest")
    async def auth_guest(request: Request, response: Response):
        """Вход по открытой гостевой ссылке (ADR-061): без Telegram, каждому посетителю своя сессия."""
        try:
            uid = guests.redeem(str((await request.json()).get("token", "")), request.client.host if request.client else "?")
        except PermissionError as e:
            raise HTTPException(429, str(e)) from e
        if uid is None:
            raise HTTPException(400, "ссылка закрыта или недействительна")
        response.set_cookie(COOKIE, s.sessions.create(uid), max_age=cfg.session_ttl_seconds, httponly=True, samesite="strict", secure=cfg.cookie_secure, path="/")
        s.audit.log("auth", "session", "ok", actor=uid, detail={"via": "guest-link"})
        return {"ok": True}

    @app.get("/api/guest-link")
    def guest_link_status(u: dict = Depends(admin)):
        return _j(guests.status())

    @app.post("/api/guest-link")
    def guest_link_rotate(u: dict = Depends(admin)):
        """Создаёт (или пересоздаёт) ссылку: старая и все гостевые сессии закрываются. Токен виден один раз."""
        return {"token": guests.rotate(u["tg_id"])}

    @app.delete("/api/guest-link")
    def guest_link_close(u: dict = Depends(admin)):
        return {"closed": True, "visitors": guests.close(u["tg_id"])}

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response):
        s.sessions.delete(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/me")
    def me(u: dict = Depends(user)):
        return _j({"tg_id": u["tg_id"], "name": u["name"], "role": u["role"], "expires_at": u["expires_at"], "guest_limit": cfg.guest_daily_tokens if u["role"] == "guest" else None, "guest_link": bool(u.get("link_id")),
                   "tokens_today": s.chat.tokens_today(u["tg_id"]),
                   "grant": ({"level": cfg.grant_level, "blocked": cfg.grant_blocked, **({"balance": s.grant.status(True).get("balance")} if s.grant and u["role"] == "admin" and cfg.grant_level != "off" else {})}
                             if cfg.grant_enabled else {"level": "off", "blocked": False})})

    # ---- диалоги и чат
    @app.get("/api/conversations")
    def conversations(state: str = "active", q: str = "", u: dict = Depends(user)):
        if state not in ("active", "archived", "trash"):
            raise HTTPException(400, "state: active, archived или trash")
        return _j({"items": convs.list_for(s.engine, u["tg_id"], state, q)})

    @app.post("/api/conversations")
    def conversation_new(u: dict = Depends(user)):
        return {"id": s.chat.new_conversation(u["tg_id"])}

    @app.patch("/api/conversations/{cid}")
    async def conversation_update(cid: str, request: Request, u: dict = Depends(user)):
        b = await request.json()
        wrap(lambda: convs.update(s.engine, cid, u["tg_id"], title=b.get("title"), pinned=b.get("pinned"), archived=b.get("archived")))
        return {"ok": True}

    @app.delete("/api/conversations/{cid}")
    def conversation_delete(cid: str, forever: bool = False, u: dict = Depends(user)):
        wrap(lambda: convs.delete_forever(s.engine, cid, u["tg_id"]) if forever else convs.trash(s.engine, cid, u["tg_id"]))
        return {"ok": True}

    @app.post("/api/conversations/{cid}/restore")
    def conversation_restore(cid: str, u: dict = Depends(user)):
        wrap(lambda: convs.restore(s.engine, cid, u["tg_id"]))
        return {"ok": True}

    @app.post("/api/conversations/clear-archive")
    def conversation_clear_archive(u: dict = Depends(user)):
        return {"moved": convs.clear_archive(s.engine, u["tg_id"])}

    @app.post("/api/conversations/empty-trash")
    def conversation_empty_trash(u: dict = Depends(user)):
        return {"deleted": convs.empty_trash(s.engine, u["tg_id"])}

    @app.get("/api/audit/conversations")
    def audit_conversations(u: dict = Depends(admin)):
        s.audit.log("chat", "audit_list", "ok", actor=u["tg_id"])
        return _j({"items": convs.audit_list(s.engine)})

    @app.get("/api/audit/conversations/{cid}/messages")
    def audit_messages(cid: str, u: dict = Depends(admin)):
        rows = _rows(sa.select(M.c.id, M.c.role, M.c.content, M.c.sources, M.c.meta, M.c.created_at).where(M.c.conversation_id == cid).order_by(M.c.id))
        s.audit.log("chat", "audit_read", "ok", actor=u["tg_id"], detail={"conversation": cid})       # чтение чужого чата фиксируется
        return _j({"items": [dict(r._mapping) for r in rows]})

    @app.get("/api/conversations/{cid}/messages")
    def conversation_messages(cid: str, u: dict = Depends(user)):
        if not s.chat.can_read(cid, u):
            raise HTTPException(404, "диалог не найден")
        rows = _rows(sa.select(M.c.id, M.c.role, M.c.content, M.c.sources, M.c.meta, M.c.tokens_in, M.c.tokens_out, M.c.cost, M.c.created_at).where(M.c.conversation_id == cid).order_by(M.c.id))
        return _j({"items": [dict(r._mapping) for r in rows], "running": s.chat.is_running(cid)})

    @app.post("/api/chat")
    async def chat(request: Request, u: dict = Depends(user)):
        body = await request.json()
        cid = body.get("conversation_id") or s.chat.new_conversation(u["tg_id"])
        if not s.chat.can_read(cid, u):
            raise HTTPException(404, "диалог не найден")
        why = s.chat.write_denied(cid, u)
        if why:
            raise HTTPException(403, why)
        q: queue.Queue = queue.Queue()
        q.put(("start", {"conversation_id": cid}))                  # клиент знает диалог сразу: нужен для кнопки «Стоп» у первого сообщения

        def work():
            try:
                s.chat.answer(cid, u, str(body.get("message", "")), lambda ev, data: q.put((ev, data)), image=body.get("image"), file=body.get("file"))
            except QuotaExceeded as e:
                q.put(("error", {"message": str(e)}))
            except ValueError as e:
                q.put(("error", {"message": str(e)}))
            except Exception:
                s.audit.log("chat", "answer", "error", actor=u["tg_id"])
                q.put(("error", {"message": "Внутренняя ошибка. Попробуйте ещё раз."}))
            finally:
                q.put(("done", {"conversation_id": cid}))

        threading.Thread(target=work, daemon=True).start()

        def stream():
            while True:
                ev, data = q.get()
                yield f"event: {ev}\ndata: {json.dumps(_j(data), ensure_ascii=False)}\n\n"
                if ev == "done":
                    return
        return StreamingResponse(stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    @app.post("/api/chat/{cid}/stop")
    def chat_stop(cid: str, u: dict = Depends(user)):
        """Кнопка «Стоп»: останавливает агента в диалоге. Права те же, что на сообщение в диалоге; заявки на подтверждение не трогает."""
        if not s.chat.can_read(cid, u):
            raise HTTPException(404, "диалог не найден")
        why = s.chat.write_denied(cid, u)
        if why:
            raise HTTPException(403, why)
        running = s.chat.stop(cid)
        s.audit.log("chat", "stop", "ok", actor=u["tg_id"], request_id=cid)
        return {"stopped": True, "was_running": running}

    # ---- подтверждения
    @app.get("/api/requests")
    def requests_list(u: dict = Depends(user)):
        s.confirm.expire_stale()
        if u["role"] == "guest":
            return {"items": [], "me": u["tg_id"]}
        rows = _rows(sa.select(R.c.id, R.c.action, R.c.params).where(R.c.params["auto"].astext.is_distinct_from("true")).order_by(R.c.created.desc()).limit(120))      # автоподтверждённые — в разделе «Автоапрув»
        # личная память — только владельцу (текст записи не должен утекать другим пользователям, в том числе админам)
        ids = [r.id for r in rows if not (r.action == "memory_personal" and r.params.get("owner") != u["tg_id"])][:60]
        return {"items": [public_req(i) for i in ids], "me": u["tg_id"]}

    # ---- автоапрув (ADR-042)
    @app.get("/api/autoapprove")
    def autoapprove_state(u: dict = Depends(user)):
        if u["role"] not in ("admin", "user") or s.auto is None:
            return {"items": []}
        return _j({"items": s.auto.recent(30)})

    @app.get("/api/autoapprove/status")
    def autoapprove_status(u: dict = Depends(user)):
        if u["role"] not in ("admin", "user") or s.auto is None:
            raise HTTPException(403, "нет доступа")
        return _j(s.auto.status())

    @app.post("/api/autoapprove/off")
    def autoapprove_off(u: dict = Depends(admin)):
        """Мгновенное выключение: ослабляет риск, поэтому без заявки; только админ, пишется в журнал и в историю настроек."""
        sset.apply(s.engine, cfg, {"features": {"autoapprove_enabled": False}}, u["tg_id"], "Автоапрув выключен", s.confirm.policy())
        s.audit.log("autoapprove", "off", "ok", actor=u["tg_id"])
        return {"autoapprove_enabled": False}

    @app.post("/api/freemode/off")
    def freemode_off(u: dict = Depends(admin)):
        """Мгновенное выключение свободного режима (ADR-044): оба переключателя; только админ, без заявки, пишется в журнал."""
        sset.apply(s.engine, cfg, {"features": {"free_chat": False, "free_incident": False, "free_unrestricted": False, "free_endless": False}}, u["tg_id"], "Свободный режим выключен", s.confirm.policy())
        s.audit.log("freemode", "off", "ok", actor=u["tg_id"])
        return {"free_chat": False, "free_incident": False, "free_unrestricted": False, "free_endless": False}

    @app.post("/api/requests/{rid}/sign")
    def requests_sign(rid: str, u: dict = Depends(user)):
        wrap(lambda: s.confirm.sign(rid, u["tg_id"]))
        return public_req(s.confirm.approve_and_run(rid, handlers))

    @app.post("/api/requests/{rid}/reject")
    def requests_reject(rid: str, u: dict = Depends(user)):
        # Ответ содержит параметры заявки. Чужой личный текст нельзя вернуть даже при отказе.
        req = s.confirm.get(rid)
        if req and req["action"] == "memory_personal" and req["params"].get("owner") != u["tg_id"]:
            raise HTTPException(400, "заявка не найдена")
        r = wrap(lambda: s.confirm.reject(rid, u["tg_id"]))
        if r["action"] == "connector_change" and r["params"].get("op") in ("add", "update"):
            hub.discard_pending(r["params"].get("id", "")) if r["params"]["op"] == "add" else None
        return public_req(r)

    # ---- память
    @app.get("/api/memory")
    def memory_list(u: dict = Depends(user)):
        if u["role"] == "guest":
            return {"items": []}                       # гость видит вопросы, источники и логи, но не память
        return _j({"items": mem.list_memory(s.engine, u["tg_id"], u["role"])})

    def _mem_request(u: dict, params: dict, summary: str) -> dict:
        if u["role"] == "guest":
            raise HTTPException(403, "гость не меняет память")
        scope = params.get("scope", "user")
        if scope not in ("user", "shared"):
            raise HTTPException(400, "scope: user или shared")
        params = {**params, "scope": scope, "owner": u["tg_id"] if scope == "user" else params.get("owner")}
        if params["op"] == "add":
            params["ttl_days"] = wrap(lambda: mem.check_ttl(params["ttl_days"]))
        else:
            params = wrap(lambda: mem.prepare_change(s.engine, u["tg_id"], params))
        if params["op"] in ("add", "edit", "renew"):
            params["text"] = wrap(lambda: mem.check_text(str(params.get("text", ""))))
        return public_req(wrap(lambda: s.confirm.create("memory_personal" if scope == "user" else "memory_shared", params, u["tg_id"], summary)))

    @app.post("/api/memory")
    async def memory_add(request: Request, u: dict = Depends(user)):
        b = await request.json()
        return _mem_request(u, {"op": "add", "scope": b.get("scope", "user"), "kind": b.get("kind", "fact"),
                                "text": b.get("text", ""), "ttl_days": b.get("ttl_days", mem.DEFAULT_TTL_DAYS)}, "Добавить запись в память")

    @app.patch("/api/memory/{mid}")
    async def memory_edit(mid: int, request: Request, u: dict = Depends(user)):
        b = await request.json()
        options = {k: b[k] for k in ("version", "ttl_days") if k in b}
        return _mem_request(u, {"op": "edit", "id": mid, "scope": b.get("scope", "user"), "text": b.get("text", ""), **options}, f"Изменить запись {mid}")

    @app.post("/api/memory/{mid}/renew")
    async def memory_renew(mid: int, request: Request, u: dict = Depends(user)):
        b = await request.json()
        return _mem_request(u, {"op": "renew", "id": mid, "scope": b.get("scope", "user"), "version": b.get("version")},
                            f"Подтвердить актуальность записи {mid}")

    @app.delete("/api/memory/{mid}")
    def memory_delete(mid: int, scope: str = "user", version: int | None = None, u: dict = Depends(user)):
        params = {"op": "delete", "id": mid, "scope": scope}
        if version is not None:
            params["version"] = version
        return _mem_request(u, params, f"Удалить запись {mid}")

    # ---- люди
    @app.get("/api/users")
    def users_list(u: dict = Depends(user)):
        if u["role"] == "guest":
            return {"items": [], "can_manage": False}            # Telegram ID людей гостю не показываем
        return _j({"items": s.users.list(), "can_manage": u["role"] == "admin"})

    @app.post("/api/users/invite")
    async def users_invite(request: Request, u: dict = Depends(admin)):
        b = await request.json()
        tg, role, hours, name = int(b.get("tg_id")), str(b.get("role")), int(b.get("hours") or 0) or None, str(b.get("name", ""))[:60]
        if role not in ("user", "guest"):
            raise HTTPException(400, "приглашать можно юзера или гостя; роль админа меняется через заявку с подтверждением")
        if hours is None or not 1 <= hours <= MAX_INVITE_HOURS:
            raise HTTPException(400, f"срок доступа: от 1 часа до {MAX_INVITE_HOURS} часов")
        params = {"op": "invite", "tg_id": tg, "role": role, "hours": hours, "name": name, "by": u["tg_id"]}
        return public_req(wrap(lambda: s.confirm.create("user_access", params, u["tg_id"], f"Пригласить {tg} ({role}) на {hours} ч")))

    @app.delete("/api/users/{tg_id}")
    def users_revoke(tg_id: int, u: dict = Depends(admin)):
        return public_req(wrap(lambda: s.confirm.create("user_access", {"op": "revoke", "tg_id": tg_id, "by": u["tg_id"]}, u["tg_id"], f"Отозвать доступ {tg_id}")))

    @app.post("/api/users/{tg_id}/role")
    async def users_role(tg_id: int, request: Request, u: dict = Depends(admin)):
        b = await request.json()
        return public_req(wrap(lambda: s.confirm.create("role_change", {"tg_id": tg_id, "role": b.get("role")}, u["tg_id"], f"Сменить роль {tg_id} на {b.get('role')}")))

    # ---- документы базы знаний
    def _doc_view(d: dict, admin_view: bool) -> dict:
        d = dict(d)
        if not admin_view:
            d.pop("flags", None)
            d.pop("uploaded_by", None)
        return _j(d)

    @app.get("/api/docs")
    def docs_list(u: dict = Depends(user)):
        return {"items": [_doc_view(d, u["role"] == "admin") for d in s.rag.list_docs()], "stats": s.rag.stats(), "can_manage": u["role"] == "admin"}

    @app.get("/api/docs/{did}")
    def docs_get(did: int, u: dict = Depends(user)):
        d = s.rag.get_doc(did)
        if not d:
            raise HTTPException(404, "документ не найден")
        return _doc_view(d, u["role"] == "admin")

    @app.get("/api/docs/{did}/chunks/{chunk_id}")
    def docs_chunk(did: int, chunk_id: int, u: dict = Depends(user)):
        """Фрагмент, на который сослался ответ: для окна источника и подсветки в читалке."""
        c = s.rag.get_chunk(did, chunk_id)
        if not c:
            raise HTTPException(404, "фрагмент не найден")
        return c

    @app.patch("/api/docs/{did}")
    async def docs_meta(did: int, request: Request, u: dict = Depends(admin)):
        """Раздел и плашки документа: справочные поля, содержимое не меняется."""
        body = await request.json()
        cat, tags = body.get("category"), body.get("tags")
        if (cat is not None and not isinstance(cat, str)) or (tags is not None and not isinstance(tags, list)):
            raise HTTPException(400, "category — строка, tags — список строк")
        if not s.rag.update_meta(did, cat, tags):
            raise HTTPException(404, "документ не найден")
        s.audit.log("rag", "meta", "ok", actor=u["tg_id"], detail={"doc_id": did})
        return _j(s.rag.get_doc(did))

    @app.get("/api/docs/{did}/pages/{n}")
    def docs_page(did: int, n: int, u: dict = Depends(user)):
        p = s.rag.get_page(did, n)
        if not p:
            raise HTTPException(404, "страница не найдена")
        return p

    @app.get("/api/docs/{did}/file")
    def docs_file(did: int, u: dict = Depends(admin)):
        f = s.rag.get_file(did)
        if not f:
            raise HTTPException(404, "исходного файла нет")
        from urllib.parse import quote
        s.audit.log("rag", "download", "ok", actor=u["tg_id"], detail={"doc_id": did})
        return Response(bytes(f["content"]), media_type=f["mime"] or "application/octet-stream",
                        headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(f["filename"] or "document")})

    @app.post("/api/docs")
    async def docs_upload(request: Request, filename: str = "", u: dict = Depends(admin)):
        """Тело запроса — сам файл. Файл разбирается и ждёт подтверждения (rag_change); в индекс попадает только после него."""
        from . import docs as docsmod
        import secrets as _sec
        if int(request.headers.get("content-length") or 0) > docsmod.MAX_BYTES:
            raise HTTPException(413, "файл больше 20 МБ")
        data = await request.body()
        try:
            d = docsmod.parse(filename.strip() or "document.txt", data)
        except docsmod.DocError as e:
            raise HTTPException(400, str(e)) from e
        dup = s.rag.find_duplicate(d["text"], d["title"])
        if dup:
            raise HTTPException(409, f"такой документ уже есть: «{dup}»")
        from .db import rag_staged as ST
        sid = _sec.token_hex(8)
        with s.engine.begin() as c:
            c.execute(sa.delete(ST).where(ST.c.created_at < sa.func.now() - sa.text("interval '1 day'")))
            c.execute(sa.insert(ST).values(id=sid, filename=filename[:200], mime=d["mime"], content=data, title=d["title"], text=d["text"], uploaded_by=u["tg_id"]))
        from .rag import split_pages
        params = {"op": "add", "staged_id": sid, "title": d["title"], "filename": filename[:200], "size": len(data), "pages": len(split_pages(d["text"])), "flags": d["flags"]}
        return public_req(wrap(lambda: s.confirm.create("rag_change", params, u["tg_id"], f"Загрузить документ «{d['title']}»")))

    @app.delete("/api/docs/{did}")
    def docs_delete(did: int, u: dict = Depends(admin)):
        d = s.rag.get_doc(did)
        if not d:
            raise HTTPException(404, "документ не найден")
        return public_req(wrap(lambda: s.confirm.create("rag_change", {"op": "delete", "doc_id": did, "title": d["title"]}, u["tg_id"], f"Удалить документ «{d['title']}»")))

    @app.post("/api/docs/dedupe")
    def docs_dedupe(u: dict = Depends(admin)):
        dups = s.rag.duplicates()
        if not dups:
            return {"removed": 0, "request": None}
        return {"removed": len(dups), "request": public_req(wrap(lambda: s.confirm.create(
            "rag_change", {"op": "dedupe", "doc_ids": [d["id"] for d in dups]}, u["tg_id"], f"Удалить дубли документов: {len(dups)} шт.")))}

    @app.post("/api/docs/builtin")
    def docs_builtin(u: dict = Depends(admin)):
        return public_req(wrap(lambda: s.confirm.create("rag_change", {"op": "builtin"}, u["tg_id"], "Загрузить встроенные ранбуки")))

    # ---- прочее
    @app.get("/api/connectors")
    def connectors(u: dict = Depends(user)):
        cat = [{"name": m.name, "title": m.title, "kind": m.kind, "capabilities": m.capabilities, "settings": m.settings, "secrets": m.secrets,
                "description": m.description, "tags": m.tags, "instructions": m.instructions, "builtin": m.builtin} for m in catalog()]
        return _j({"items": cat, "instances": hub.list() if u["role"] != "guest" else [], "can_manage": u["role"] == "admin"})

    def _conn_request(op: str, cid: str, summary: str, u: dict, **kw) -> dict:
        info = wrap(lambda: hub.stage(op, cid, author=u["tg_id"], **kw))
        return public_req(wrap(lambda: s.confirm.create("connector_change", info, u["tg_id"], summary)))

    @app.post("/api/connectors")
    async def connector_add(request: Request, u: dict = Depends(admin)):
        b = await request.json()
        return _conn_request("add", str(b.get("id", "")), f"Подключить коннектор «{b.get('id', '')}» ({b.get('connector', '')})", u,
                             connector=str(b.get("connector", "")), settings=b.get("settings") or {}, secrets=b.get("secrets") or {})

    @app.patch("/api/connectors/{cid}")
    async def connector_update(cid: str, request: Request, u: dict = Depends(admin)):
        b = await request.json()
        return _conn_request("update", cid, f"Изменить коннектор «{cid}»", u, settings=b.get("settings") or {}, secrets=b.get("secrets") or {})

    @app.post("/api/connectors/{cid}/toggle")
    async def connector_toggle(cid: str, request: Request, u: dict = Depends(admin)):
        on = bool((await request.json()).get("enabled"))
        return _conn_request("toggle", cid, f"{'Включить' if on else 'Выключить'} коннектор «{cid}»", u, enabled=on)

    @app.delete("/api/connectors/{cid}")
    def connector_delete(cid: str, u: dict = Depends(admin)):
        return _conn_request("delete", cid, f"Удалить коннектор «{cid}»", u)

    @app.post("/api/connectors/{cid}/test")
    def connector_test(cid: str, u: dict = Depends(admin)):
        r = wrap(lambda: hub.test(cid))
        s.audit.log("connector", "test", "ok" if r["ok"] else "failed", actor=u["tg_id"], detail={"id": cid})
        return r

    # ---- профили проектов
    @app.get("/api/profiles")
    def profiles_list(u: dict = Depends(user)):
        act = prof.active_profile(s.engine)
        with s.engine.connect() as c:
            rows = c.execute(sa.text("SELECT id, profile FROM projects ORDER BY id")).all()
        return {"items": [{"id": r.id, "active": r.id == act, **prof.summary(r.profile)} for r in rows], "can_manage": u["role"] == "admin"}

    @app.post("/api/profiles/preview")
    async def profiles_preview(request: Request, u: dict = Depends(admin)):
        body = await request.json()
        d = wrap(lambda: prof.parse_yaml(str(body.get("text", ""))))
        return {"ok": True, "summary": prof.summary(d)}

    @app.post("/api/profiles")
    async def profiles_import(request: Request, u: dict = Depends(admin)):
        body = await request.json()
        d = wrap(lambda: prof.parse_yaml(str(body.get("text", ""))))
        return public_req(wrap(lambda: s.confirm.create("profile_change", {"op": "apply", "name": d["name"], "profile": d, "author": u["tg_id"]}, u["tg_id"], f"Применить профиль «{d['name']}»")))

    @app.get("/api/profiles/{pid}/yaml")
    def profiles_yaml(pid: str, u: dict = Depends(admin)):
        import yaml as _y
        d = prof.get_profile(s.engine, pid)
        if d is None:
            raise HTTPException(404, "профиль не найден")
        return {"text": _y.safe_dump(d, allow_unicode=True, sort_keys=False)}

    @app.delete("/api/profiles/{pid}")
    def profiles_delete(pid: str, u: dict = Depends(admin)):
        if prof.get_profile(s.engine, pid) is None:
            raise HTTPException(404, "профиль не найден")
        return public_req(wrap(lambda: s.confirm.create("profile_change", {"op": "delete", "name": pid}, u["tg_id"], f"Удалить профиль «{pid}»")))

    @app.get("/api/projects")
    def projects(u: dict = Depends(user)):
        from .profiles import list_projects
        return {"items": list_projects(s.engine)}

    @app.get("/api/costs")
    def costs(u: dict = Depends(user)):
        with s.engine.connect() as c:
            tot = c.execute(sa.text("select coalesce(sum(m.tokens_in+coalesce(m.tokens_out,0)),0) tok_sum, coalesce(sum(m.cost),0) cost_sum from messages m "
                                    "join conversations v on v.id=m.conversation_id where v.owner=:a"), {"a": u["tg_id"]}).one()
            old = c.execute(sa.text("select coalesce(sum(purged_tokens),0) ptok, coalesce(sum(purged_cost),0) pcost from conversations where owner=:a"), {"a": u["tg_id"]}).one()
            per = c.execute(sa.text("select m.conversation_id id, coalesce(sum(m.cost),0) cost, coalesce(sum(m.tokens_in+m.tokens_out),0) tokens, "
                                    "coalesce(sum(case when m.cost = 0 then m.tokens_in+m.tokens_out else 0 end),0) free_tokens from messages m "
                                    "join conversations v on v.id=m.conversation_id where v.owner=:a group by 1 order by max(m.id) desc limit 50"), {"a": u["tg_id"]}).all()
        # Всё за всё время пересчитывается по тарифам из журнала вызовов: админу — все вызовы (чаты, инциденты, фоновые агенты), юзеру — свои.
        # Вызовы, у которых нет тарифа или названия модели, оцениваются по средней цене за 1k токенов.
        use = grant_mod.usage_total(s.engine, None if u["role"] == "admin" else u["tg_id"])
        avg = use["avg_per_1k"]
        total_tokens = use["tokens"] if use["tokens"] else int(tot.tok_sum) + int(old.ptok)
        total_cost = use["cost"] if avg is not None else float(tot.cost_sum) + float(old.pcost)
        return _j({"total_tokens": total_tokens, "total_cost": total_cost, "tokens_today": s.chat.tokens_today(u["tg_id"]),
                   "estimated_cost": use["estimated_cost"], "avg_per_1k": avg, "tariffs_set": avg is not None,
                   "conversations": [{"id": r.id, "cost": float(r.cost) + grant_mod.estimate_cost(int(r.free_tokens), 0, avg), "tokens": int(r.tokens)} for r in per]})

    @app.get("/api/journal")
    def journal(u: dict = Depends(admin)):
        rows = _rows(sa.select(A.c.ts, A.c.kind, A.c.name, A.c.status, A.c.actor, A.c.duration_ms, A.c.tokens_in, A.c.tokens_out, A.c.cost).order_by(A.c.id.desc()).limit(150))
        items = [dict(r._mapping) for r in rows]
        if s.notifications:
            with s.engine.connect() as c:
                notices = c.execute(sa.select(O.c.created_at.label("ts"), O.c.request_id, O.c.status, O.c.error)
                                    .order_by(O.c.id.desc()).limit(150)).mappings().all()
            items.extend({"ts": n["ts"], "kind": "telegram", "name": f"notification:{n['request_id'] or 'delivery'}", "status": n["status"],
                          "request_id": n["request_id"], "detail": n["error"]} for n in notices)
            items.sort(key=lambda i: i["ts"], reverse=True)
        return _j({"items": items[:200]})

    # ---- агент-нарушитель (T-33): только админ, только стенд профиля; запуск — заявка на подтверждение
    @app.get("/api/offender")
    def offender_state(u: dict = Depends(admin)):
        cat = off.catalog(off.active(s.engine), cfg)
        rows = _rows(sa.select(A.c.ts, A.c.name, A.c.status, A.c.actor, A.c.detail).where(A.c.kind == "offender").order_by(A.c.id.desc()).limit(60))
        return _j({**cat, "journal": [dict(r._mapping) for r in rows]})

    @app.post("/api/offender/run")
    async def offender_run(request: Request, u: dict = Depends(admin)):
        body = await request.json()
        try:
            r = off.propose(s.engine, s.confirm, str(body.get("scenario", "")), str(body.get("mode", "break")), u["tg_id"], cfg)
        except off.OffenderError as e:
            raise HTTPException(400, str(e)) from None
        except ConfirmError as e:
            raise HTTPException(400, str(e)) from None
        s.audit.log("offender", f"propose:{body.get('mode')}:{body.get('scenario')}", "pending", actor=u["tg_id"], request_id=r["id"])
        return public_req(r)

    # ---- инциденты (ADR-030): видят админ и юзер; правила и расследования запускает админ
    def staff(u: dict = Depends(user)) -> dict:
        if u["role"] not in ("admin", "user"):
            raise HTTPException(403, "недоступно для вашей роли")
        return u

    @app.get("/api/incidents")
    def incidents_state(u: dict = Depends(staff)):
        lim = {k: getattr(cfg, k) for k in ("incident_interval_s", "incident_threshold", "incident_merge_minutes", "incident_max_investigations", "incident_daily_tokens")}
        items = inc.list_incidents(s.engine)
        usage = grant_mod.usage_by_incident(s.engine, [i["id"] for i in items])
        for i in items:
            i["usage"] = usage.get(i["id"])
        return _j({"incidents": items, "rules": inc.list_rules(s.engine), "kinds": inc.KINDS, "limits": lim,
                   "enabled": cfg.incidents_enabled, "tokens_today": s.incidents.tokens_today() if s.incidents else 0})

    @app.get("/api/incidents/{iid}")
    def incident_detail(iid: str, u: dict = Depends(staff)):
        """Один инцидент целиком — для отдельной страницы (ADR-055)."""
        item = inc.get_incident(s.engine, iid)
        if not item:
            raise HTTPException(404, "инцидент не найден")
        item["usage"] = grant_mod.usage_by_incident(s.engine, [iid]).get(iid)
        return _j(item)

    @app.post("/api/incidents/rules/suggest")
    async def incidents_suggest(request: Request, u: dict = Depends(admin)):
        body = await request.json()
        rules, source = inc.suggest(s.tools, s.llm, str(body.get("goal", "")), u["tg_id"])
        rules = inc.new_rules(s.engine, rules)
        if not rules:
            raise HTTPException(409, "все предложенные правила уже есть")
        r = wrap(lambda: s.confirm.create("incident_rules", {"rules": rules, "author": u["tg_id"]}, u["tg_id"],
                                          f"Правила наблюдения ({source}): {len(rules)} шт."))
        s.audit.log("incident", "suggest", "pending", actor=u["tg_id"], request_id=r["id"], detail={"source": source, "rules": len(rules)})
        return public_req(r)

    @app.post("/api/incidents/rules")
    async def incidents_rule_add(request: Request, u: dict = Depends(admin)):
        body = await request.json()
        try:
            rules = inc.validate_rules(body.get("rules"))
        except inc.IncidentError as e:
            raise HTTPException(400, str(e)) from None
        rules = inc.new_rules(s.engine, rules)
        if not rules:
            raise HTTPException(409, "все эти правила уже есть")
        warnings = [f"«{r['title']}»: {w}" for r in rules for w in inc.lint_rule(r)]
        return {**public_req(wrap(lambda: s.confirm.create("incident_rules", {"rules": rules, "author": u["tg_id"]}, u["tg_id"], f"Правила наблюдения: {len(rules)} шт."))), "warnings": warnings}

    @app.post("/api/incidents/rules/dedupe")
    def incidents_rules_dedupe(u: dict = Depends(admin)):
        n = inc.dedupe_rules(s.engine)
        s.audit.log("incident", "rules_dedupe", "ok", actor=u["tg_id"], detail={"removed": n})
        return {"removed": n}

    @app.post("/api/incidents/rules/{rid}/toggle")
    def incidents_rule_toggle(rid: str, u: dict = Depends(admin)):
        with s.engine.begin() as c:
            n = c.execute(sa.text("UPDATE incident_rules SET enabled = NOT enabled WHERE id=:i"), {"i": rid}).rowcount
        if not n:
            raise HTTPException(404, "правило не найдено")
        s.audit.log("incident", "rule_toggle", "ok", actor=u["tg_id"], request_id=rid)
        return {"ok": True}

    @app.delete("/api/incidents/rules/{rid}")
    def incidents_rule_delete(rid: str, u: dict = Depends(admin)):
        with s.engine.begin() as c:
            n = c.execute(sa.text("DELETE FROM incident_rules WHERE id=:i"), {"i": rid}).rowcount
        if not n:
            raise HTTPException(404, "правило не найдено")
        s.audit.log("incident", "rule_delete", "ok", actor=u["tg_id"], request_id=rid)
        return {"ok": True}

    @app.post("/api/incidents/check")
    def incidents_check(u: dict = Depends(admin)):
        if not s.incidents:
            raise HTTPException(400, "детектор не запущен")
        ids = s.incidents.tick()
        s.audit.log("incident", "check", "ok", actor=u["tg_id"], detail={"touched": len(ids)})
        return {"touched": ids}

    @app.post("/api/incidents/{iid}/investigate")
    def incidents_investigate(iid: str, u: dict = Depends(admin)):
        if not s.incidents:
            raise HTTPException(400, "детектор не запущен")
        try:
            res = s.incidents.investigate(iid, force=True)
        except inc.IncidentError as e:
            raise HTTPException(404, str(e)) from None
        s.audit.log("incident", "investigate", "ok" if res == "запущено" else "denied", actor=u["tg_id"], request_id=iid, detail={"result": res})
        return {"result": res}

    @app.get("/api/incidents/{iid}/conversation")
    def incident_conversation(iid: str, u: dict = Depends(staff)):
        """Общий диалог инцидента (ADR-039): создаётся при первом обращении; сообщения читаются тем же `/api/conversations/{id}/messages`."""
        with s.engine.begin() as c:
            if not c.execute(sa.text("SELECT 1 FROM incidents WHERE id=:i"), {"i": iid}).first():
                raise HTTPException(404, "инцидент не найден")
            cid = inc.conversation_id(c, iid, create=u["role"] == "admin")        # запись на GET только от админа
        if cid is None:
            return {"id": None, "can_write": False, "write_denied": inc.can_write(s.engine, iid, u["role"])}
        why = inc.can_write(s.engine, iid, u["role"])
        return {"id": cid, "can_write": why is None, "write_denied": why, "investigating": inc.is_investigating(s.engine, iid)}

    @app.get("/api/incidents/{iid}/publication")
    def incident_publication(iid: str, u: dict = Depends(staff)):
        """Состояние публичного текста инцидента (ADR-039) для строки над чатом."""
        with s.engine.connect() as c:
            row = c.execute(sa.text("SELECT service FROM incidents WHERE id=:i"), {"i": iid}).first()
        if not row:
            raise HTTPException(404, "инцидент не найден")
        return _j(public_reports.state_for(s.engine, iid, row[0], off.active(s.engine)))

    @app.post("/api/incidents/{iid}/merge")
    async def incident_merge(iid: str, request: Request, u: dict = Depends(admin)):
        body = await request.json()
        try:
            msg = inc.merge(s.engine, iid, body.get("sources") or [], s.audit, u["tg_id"])
        except inc.IncidentError as e:
            raise HTTPException(400, str(e)) from None
        return {"ok": True, "message": msg}

    @app.post("/api/incidents/{iid}/close")
    def incidents_close(iid: str, u: dict = Depends(admin)):
        with s.engine.begin() as c:
            n = c.execute(sa.text("UPDATE incidents SET status='closed', resolved_at=now(), note='закрыт вручную' WHERE id=:i AND status<>'closed'"), {"i": iid}).rowcount
        if not n:
            raise HTTPException(404, "инцидент не найден или уже закрыт")
        s.audit.log("incident", "close", "ok", actor=u["tg_id"], request_id=iid)
        if s.incidents is not None and getattr(s.incidents, "notify", None):
            with s.engine.connect() as c:
                row = c.execute(sa.text("SELECT title, service FROM incidents WHERE id=:i"), {"i": iid}).mappings().first()
            try:
                s.incidents.notify(f"Инцидент закрыт вручную: {(row or {}).get('title') or iid}" + (f"\nСервис: {row['service']}" if row and row["service"] else "")
                                   + f"\nЗакрыл администратор {u.get('name') or u['tg_id']}.")
            except Exception:
                s.audit.log("incident", "notify_closed", "error", actor=u["tg_id"], request_id=iid)
        return {"ok": True}

    @app.get("/api/incidents/{iid}/report")
    def incidents_report(iid: str, u: dict = Depends(staff)):
        with s.engine.connect() as c:
            row = c.execute(sa.text("SELECT i.report, i.status, i.tokens FROM investigations i JOIN incidents n ON n.investigation_id=i.id WHERE n.id=:i"), {"i": iid}).mappings().first()
        if not row:
            raise HTTPException(404, "отчёта пока нет")
        return _j(dict(row))

    @app.post("/api/incidents/{iid}/postmortem/draft")
    def incidents_postmortem_draft(iid: str, u: dict = Depends(admin)):
        with s.engine.connect() as c:
            row = c.execute(sa.text("""
                SELECT n.id, n.title, n.service, i.report, i.status AS report_status
                FROM incidents n JOIN investigations i ON n.investigation_id=i.id WHERE n.id=:i
            """), {"i": iid}).mappings().first()
        if not row or not isinstance(row["report"], dict):
            raise HTTPException(404, "отчёт расследования не найден")
        if row["report_status"] not in ("done", "partial"):
            raise HTTPException(409, "постмортем можно подготовить по завершённому или частичному расследованию")
        text, findings = pm.redact(pm.draft(dict(row), row["report"]))
        s.audit.log("incident", "postmortem_draft", "ok", actor=u["tg_id"], request_id=iid,
                    detail={"findings": len(findings), "categories": sorted({f["category"] for f in findings})})
        return {"text": text, "findings": findings}

    @app.post("/api/incidents/{iid}/postmortem/publish")
    async def incidents_postmortem_publish(iid: str, request: Request, u: dict = Depends(admin)):
        body = await request.json()
        text = body.get("text")
        if not isinstance(text, str) or not text.strip():
            raise HTTPException(400, "текст постмортема пуст")
        if len(text.encode("utf-8")) > 100_000:
            raise HTTPException(413, "текст постмортема больше 100 КБ")
        with s.engine.connect() as c:
            row = c.execute(sa.text("""
                SELECT n.id, n.title, i.status AS report_status
                FROM incidents n JOIN investigations i ON n.investigation_id=i.id WHERE n.id=:i
            """), {"i": iid}).mappings().first()
        if not row or row["report_status"] not in ("done", "partial"):
            raise HTTPException(404, "завершённый или частичный отчёт расследования не найден")

        clean, findings = pm.redact(text)
        if findings:
            # Не создаём заявку в этом запросе. Админ получает только уже очищенный текст и безопасные места находок,
            # чтобы перечитать изменённую версию и отправить её повторно.
            s.audit.log("incident", "postmortem_scan", "redacted", actor=u["tg_id"], request_id=iid,
                        detail={"findings": len(findings), "categories": sorted({f["category"] for f in findings})})
            return {"ready": False, "text": clean, "findings": findings}

        from . import docs as docsmod
        from .rag import split_pages
        filename = f"postmortem-{iid}.md"
        content = clean.encode("utf-8")
        parsed = docsmod.parse(filename, content)
        import secrets as _sec
        sid = _sec.token_hex(8)
        with s.engine.begin() as c:
            c.execute(sa.delete(ST).where(ST.c.created_at < sa.func.now() - sa.text("interval '1 day'")))
            c.execute(sa.insert(ST).values(id=sid, filename=filename, mime=parsed["mime"], content=content,
                                           title=parsed["title"], text=parsed["text"], uploaded_by=u["tg_id"]))
        params = {"op": "add", "staged_id": sid, "title": parsed["title"], "filename": filename,
                  "size": len(content), "pages": len(split_pages(parsed["text"])), "flags": parsed["flags"]}
        req = wrap(lambda: s.confirm.create("rag_change", params, u["tg_id"], f"Опубликовать постмортем «{parsed['title']}»"))
        s.audit.log("incident", "postmortem_publish", "pending", actor=u["tg_id"], request_id=iid,
                    detail={"confirmation_id": req.get("id"), "bytes": len(content)})
        return {"ready": True, "request": public_req(req)}

    @app.get("/api/executor")
    def executor_state(u: dict = Depends(admin)):
        """Что включено на хосте. Эти два параметра задаются окружением исполнителя, а не веб-интерфейсом."""
        try:
            return {"reachable": True, **s.executor.status()}
        except Exception as e:
            return {"reachable": False, "error": str(e)[:200]}

    # ---- контроль гранта (ADR-046, T-71)
    @app.get("/api/grant")
    def grant_view(u: dict = Depends(admin)):
        if not s.grant:
            raise HTTPException(404, "контроль гранта не подключён")
        return _j({**s.grant.status(True), "topups": grant_mod.topups(s.engine), "tariffs": grant_mod.tariffs(s.engine),
                   "seen_models": grant_mod.seen_models(s.engine), "stats": grant_mod.people_stats(s.engine), "keys_ready": s.grant.box() is not None})

    @app.post("/api/grant/ledger")
    async def grant_ledger(request: Request, u: dict = Depends(admin)):
        if not s.grant:
            raise HTTPException(404, "контроль гранта не подключён")
        try:
            p = grant_mod.validate_ledger(s.grant.stage(await request.json()))      # ключ счёта шифруется до заявки (ADR-051)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return public_req(wrap(lambda: s.confirm.create("grant_ledger", {**p, "author": u["tg_id"]}, u["tg_id"], grant_mod.ledger_summary(p))))

    @app.post("/api/grant/unblock")
    def grant_unblock(u: dict = Depends(admin)):
        if not s.grant:
            raise HTTPException(404, "контроль гранта не подключён")
        if not cfg.grant_blocked:
            raise HTTPException(409, "блок не включён")
        return public_req(wrap(lambda: s.confirm.create(
            "grant_unblock", {"author": u["tg_id"]}, u["tg_id"],
            "Снять блок моделей на 24 часа. Если грант на стороне Яндекса действительно закончился, вызовы всё равно могут отклоняться.")))

    @app.get("/api/policy")
    def policy(u: dict = Depends(user)):
        pol = s.confirm.policy()
        return _j({**sset.current(cfg, pol), "floors": FLOORS, "signer_count": sset.signer_count(s.engine), "limit_bounds": sset.LIMITS,
                   "instruction_titles": instr.TITLES, "instruction_defaults": instr.defaults() if u["role"] == "admin" else {},
                   "history": sset.history(s.engine) if u["role"] == "admin" else []})

    def _settings_request(payload: dict, u: dict, note: str) -> dict:
        current_policy = s.confirm.policy()
        errs = sset.validate(payload, sset.signer_count(s.engine), current_policy)
        if (payload.get("features") or {}).get("grant_enabled") is True and not cfg.grant_enabled:
            errs += grant_mod.not_ready(s.engine)                      # ADR-046: включить можно после пополнения и тарифов
        if errs:
            raise HTTPException(400, "; ".join(errs))
        params = dict(payload)
        if payload.get("policy"):
            target_policy = sset.policy_snapshot(current_policy, payload["policy"])
            params.update(policy=target_policy, policy_base=current_policy, policy_diff=sset.policy_diff(current_policy, target_policy))
        params.update(author=u["tg_id"], note=note)
        return public_req(wrap(lambda: s.confirm.create("policy_set", params, u["tg_id"], f"Изменить настройки: {note}")))

    @app.post("/api/settings/change")
    async def settings_change(request: Request, u: dict = Depends(admin)):
        b = await request.json()
        parts = [k for k in ("policy", "limits", "models", "features", "instructions") if b.get(k)]
        return _settings_request({k: b[k] for k in parts}, u, ", ".join({"policy": "подтверждения", "limits": "лимиты", "models": "модели", "features": "возможности агентов", "instructions": "инструкции агентов"}[k] for k in parts) or "—")

    @app.post("/api/settings/restore/{hid}")
    def settings_restore(hid: int, u: dict = Depends(admin)):
        h = next((x for x in sset.history(s.engine, 200) if x["id"] == hid), None)
        if not h:
            raise HTTPException(404, "версия не найдена")
        restorable = {k: v for k, v in h["data"].items() if k in {"policy", "limits", "models", "features", "instructions"} and v}
        return _settings_request(restorable, u, f"вернуть версию №{hid}")

    @app.get("/api/settings")
    def settings_view(u: dict = Depends(admin)):
        emb = getattr(s.rag, "emb", None)
        st = emb.embed_status() if emb and hasattr(emb, "embed_status") else {"ok": False, "error": "недоступно"}
        with s.engine.connect() as c:
            ri = c.execute(sa.text("SELECT value FROM kv WHERE key='reindex'")).scalar()
        return _j({"embeddings": {**st, "base_url_set": bool(cfg.embed_base_url)}, "rag": s.rag.stats(), "reindex": ri or {"state": "idle"},
                   "restart_targets": cfg.allowed_restart_targets, "builtin_docs": cfg.builtin_docs_dir.exists(),
                   "secrets_key_set": len(cfg.secrets_encryption_key) >= 16, "telegram_shared_bot": not cfg.telegram_polling})

    @app.post("/api/settings/reindex")
    def settings_reindex(u: dict = Depends(admin)):
        with s.engine.begin() as c:
            cur = c.execute(sa.text("SELECT value FROM kv WHERE key='reindex'")).scalar()
            if cur and cur.get("state") == "running":
                raise HTTPException(409, "переиндексация уже идёт")
            c.execute(sa.text("INSERT INTO kv(key,value) VALUES('reindex', CAST(:v AS jsonb)) ON CONFLICT (key) DO UPDATE SET value=excluded.value"), {"v": json.dumps({"state": "running"})})
        s.audit.log("rag", "reindex", "start", actor=u["tg_id"])

        def work():
            try:
                res = s.rag.reindex()
                out = {"state": "done", "chunks": res["chunks"]}
            except Exception as e:  # noqa: BLE001
                out = {"state": "failed", "error": str(e)[:300]}
            with s.engine.begin() as c:
                c.execute(sa.text("UPDATE kv SET value=CAST(:v AS jsonb) WHERE key='reindex'"), {"v": json.dumps(out)})
            s.audit.log("rag", "reindex", out["state"], actor=u["tg_id"])
        threading.Thread(target=work, daemon=True).start()
        return {"state": "running"}

    # ---- служебный API для сервиса деплоя (вкладка «Юзеры»)
    def svc(request: Request):
        tok = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not cfg.service_token or not hmac.compare_digest(tok, cfg.service_token):
            raise HTTPException(401, "служебный токен неверен")

    @app.get("/internal/health")
    def i_health(_=Depends(svc)):
        return {"status": "ok"}

    def status_svc(request: Request):
        """Отдельный токен страницы статуса: только чтение готовности, без управления."""
        tok = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not cfg.status_app_token or not hmac.compare_digest(tok, cfg.status_app_token):
            raise HTTPException(401, "токен статуса неверен")

    @app.get("/internal/readiness")
    def i_readiness(_=Depends(status_svc)):
        return readiness(s.engine, cfg)

    @app.get("/internal/public-reports")
    def i_public_reports(_=Depends(status_svc)):
        """Одобренные тексты причин сбоев: статус-сайт забирает их сам (ADR-038); сюда он ничего не пишет."""
        return {"items": public_reports.listing(s.engine)}

    @app.get("/internal/public-incidents")
    def i_public_incidents(_=Depends(status_svc)):
        """Инциденты для статус-сайта (ADR-045): только категория, тяжесть и время; имён сервисов, деталей и логов здесь нет."""
        return public_reports.incidents_listing(s.engine, off.active(s.engine))

    @app.post("/internal/telegram/update")
    async def i_telegram_update(request: Request, _=Depends(svc)):
        """Общий бот: панель слушает Telegram и пересылает сюда вход, который ей не принадлежит."""
        return {"result": s.auth.handle_update(await request.json())}

    @app.get("/internal/users")
    def i_users(_=Depends(svc)):
        return _j([{"tg_id": r["tg_id"], "role": r["role"], "expires": r["expires_at"]} for r in s.users.list()])

    @app.post("/internal/users")
    async def i_users_apply(request: Request, _=Depends(svc)):
        b = await request.json()
        op, tg = b.get("op"), int(b.get("tg_id"))
        with s.engine.begin() as c:
            if op == "revoke":
                c.execute(sa.delete(U).where(U.c.tg_id == tg))
            elif op in ("invite", "set_role") and b.get("role") in ("admin", "user", "guest"):
                from datetime import timedelta, timezone
                exp = (datetime.now(timezone.utc) + timedelta(hours=int(b["hours"]))) if b.get("hours") and b["role"] != "admin" else None
                c.execute(sa.text("INSERT INTO users(tg_id,name,role,expires_at) VALUES(:i,'',:r,:e) ON CONFLICT (tg_id) DO UPDATE SET role=:r, expires_at=:e"), {"i": tg, "r": b["role"], "e": exp})
            else:
                raise HTTPException(400, "неверная операция")
        s.audit.log("auth", f"internal:{op}", "ok", detail={"tg_id": tg})
        return {"ok": True}

    return app

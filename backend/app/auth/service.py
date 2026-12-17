"""Вход через Telegram (код на сайте → ссылка /start login_<token> → выбор кода в боте), сессии, пользователи и роли.

AuthProvider — интерфейс: OAuth 2.0 добавляется отдельным провайдером (после MVP)."""
from __future__ import annotations

import hashlib
import hmac
import random
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Protocol

import sqlalchemy as sa

from ..audit import Audit
from ..config import Settings
from ..db import login_attempts as L, sessions as S, users as U
from .telegram import Gateway

PREFIX = "login_"
MAX_INVITE_HOURS = 24 * 30


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _h(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


class AuthProvider(Protocol):
    def start(self, client_ip: str) -> dict: ...
    def poll(self, attempt_id: str) -> dict: ...


class RateLimiter:
    def __init__(self, limit: int, per: int):
        self.limit, self.per, self.hits = limit, per, defaultdict(deque)

    def allow(self, key: str) -> bool:
        now, q = time.time(), self.hits[key]
        while q and q[0] < now - self.per:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True


class Users:
    def __init__(self, engine: sa.Engine, cfg: Settings, audit: Audit):
        self.e, self.cfg, self.audit = engine, cfg, audit

    def seed(self) -> None:
        """Первые админы из BOOTSTRAP_ADMIN_TG_IDS — только пока в системе нет ни одного админа."""
        with self.e.begin() as c:
            if c.execute(sa.select(sa.func.count()).select_from(U).where(U.c.role == "admin")).scalar():
                return
            for i in sorted(self.cfg.bootstrap_admin_ids):
                c.execute(sa.text("INSERT INTO users(tg_id,name,role) VALUES(:i,'', 'admin') ON CONFLICT DO NOTHING"), {"i": i})

    def active(self, tg_id: int) -> dict | None:
        with self.e.connect() as c:
            r = c.execute(sa.select(U).where(U.c.tg_id == tg_id)).mappings().first()
        if not r or (r["expires_at"] is not None and r["expires_at"] < _now()):
            return None
        return dict(r)

    def list(self) -> list[dict]:
        with self.e.connect() as c:
            return [dict(r) for r in c.execute(sa.select(U).order_by(U.c.created_at)).mappings()]

    def invite(self, by: int, tg_id: int, role: str, hours: int | None, name: str = "") -> dict:
        """Приглашение юзера или гостя на ограниченный срок. Роль админа выдаётся только через подтверждение (role_change)."""
        if role not in ("user", "guest"):
            raise ValueError("приглашать можно юзера или гостя; роль админа меняется через заявку с подтверждением")
        if hours is None or not 1 <= hours <= MAX_INVITE_HOURS:
            raise ValueError(f"срок доступа: от 1 часа до {MAX_INVITE_HOURS} часов")
        exp = _now() + timedelta(hours=hours)
        with self.e.begin() as c:
            ex = c.execute(sa.select(U.c.role).where(U.c.tg_id == tg_id)).scalar()
            if ex == "admin":
                raise ValueError("этот пользователь админ")
            c.execute(sa.text("INSERT INTO users(tg_id,name,role,expires_at,invited_by) VALUES(:i,:n,:r,:e,:b) "
                              "ON CONFLICT (tg_id) DO UPDATE SET role=:r, expires_at=:e, name=COALESCE(NULLIF(:n,''), users.name)"),
                      {"i": tg_id, "n": name[:60], "r": role, "e": exp, "b": by})
        self.audit.log("auth", "invite", "ok", actor=by, detail={"tg_id": tg_id, "role": role, "hours": hours})
        return {"tg_id": tg_id, "role": role, "expires_at": exp.isoformat()}

    def revoke(self, by: int, tg_id: int) -> None:
        with self.e.begin() as c:
            row = c.execute(sa.select(U.c.role).where(U.c.tg_id == tg_id)).scalar()
            if row == "admin":
                raise ValueError("админа нельзя отозвать напрямую: нужна заявка с подтверждением")
            c.execute(sa.delete(U).where(U.c.tg_id == tg_id))
        self.audit.log("auth", "revoke", "ok", actor=by, detail={"tg_id": tg_id})


class Sessions:
    def __init__(self, engine: sa.Engine, cfg: Settings, users: Users):
        self.e, self.cfg, self.users = engine, cfg, users

    def create(self, tg_id: int) -> str:
        raw = secrets.token_urlsafe(32)
        with self.e.begin() as c:
            c.execute(sa.insert(S).values(hash=_h(raw), tg_id=tg_id, expires=_now() + timedelta(seconds=self.cfg.session_ttl_seconds)))
        return raw

    def lookup(self, raw: str | None) -> dict | None:
        if not raw:
            return None
        with self.e.connect() as c:
            r = c.execute(sa.select(S).where(S.c.hash == _h(raw))).mappings().first()
        if not r or r["expires"] < _now():
            return None
        return self.users.active(r["tg_id"])         # роль и срок доступа проверяются на каждом запросе

    def delete(self, raw: str | None) -> None:
        if raw:
            with self.e.begin() as c:
                c.execute(sa.delete(S).where(S.c.hash == _h(raw)))

    def purge(self) -> None:
        with self.e.begin() as c:
            c.execute(sa.delete(S).where(S.c.expires < _now()))
            c.execute(sa.delete(L).where(L.c.expires < _now() - timedelta(hours=1)))


class TelegramAuth:
    def __init__(self, engine: sa.Engine, cfg: Settings, users: Users, gw: Gateway, audit: Audit):
        self.e, self.cfg, self.users, self.gw, self.audit = engine, cfg, users, gw, audit
        self.limit_start, self.limit_bot = RateLimiter(10, 60), RateLimiter(20, 60)
        self.notifications = None

    def start(self, client_ip: str) -> dict:
        if not self.limit_start.allow(client_ip):
            raise PermissionError("слишком много попыток входа, подождите минуту")
        aid, token, code = secrets.token_urlsafe(12), secrets.token_urlsafe(16), f"{secrets.randbelow(10000):04d}"   # токен 128 бит
        with self.e.begin() as c:
            c.execute(sa.insert(L).values(id=aid, token_hash=_h(token), code=code, status="pending",
                                          expires=_now() + timedelta(seconds=self.cfg.login_ttl_seconds)))
        bot = self.cfg.telegram_bot_username or "BOT_USERNAME"
        return {"attempt_id": aid, "code": code, "link": f"https://t.me/{bot}?start={PREFIX}{token}", "expires_in": self.cfg.login_ttl_seconds}

    def poll(self, aid: str) -> dict:
        with self.e.begin() as c:
            r = c.execute(sa.select(L).where(L.c.id == aid)).mappings().first()
            if not r:
                return {"status": "unknown"}
            if r["status"] in ("pending", "choose") and r["expires"] < _now():
                c.execute(sa.update(L).where(L.c.id == aid).values(status="expired"))
                return {"status": "expired"}
            return {"status": r["status"], "tg_id": r["tg_id"] if r["status"] == "approved" else None}

    def consume_approved(self, aid: str) -> int | None:
        with self.e.begin() as c:
            r = c.execute(sa.select(L).where(L.c.id == aid).with_for_update()).mappings().first()
            if not r or r["status"] != "approved" or r["expires"] < _now():
                return None
            c.execute(sa.update(L).where(L.c.id == aid).values(status="used"))
            return int(r["tg_id"])

    # ---- вход по одноразовой ссылке из командной строки (без Telegram)
    def create_cli_link(self, tg_id: int) -> str:
        if not self.users.active(tg_id):
            raise ValueError("такого пользователя нет или срок его доступа истёк")
        token = secrets.token_urlsafe(16)                          # 128 бит
        with self.e.begin() as c:
            c.execute(sa.insert(L).values(id=secrets.token_urlsafe(12), token_hash=_h(token), code="cli", status="cli", tg_id=tg_id,
                                          expires=_now() + timedelta(seconds=self.cfg.login_ttl_seconds)))
        self.audit.log("auth", "cli-link", "ok", actor=tg_id, detail={"note": "выдана одноразовая ссылка входа"})
        return token

    def redeem_cli(self, token: str) -> int | None:
        """Одноразово; доступ пользователя проверяется в момент входа."""
        with self.e.begin() as c:
            r = c.execute(sa.select(L).where(L.c.token_hash == _h(token), L.c.status == "cli").with_for_update()).mappings().first()
            if not r or r["expires"] < _now():
                return None
            c.execute(sa.update(L).where(L.c.id == r["id"]).values(status="used"))
        return int(r["tg_id"]) if self.users.active(int(r["tg_id"])) else None

    # ---- бот
    def handle_update(self, upd: dict) -> str:
        if upd.get("message"):
            self._on_message(upd["message"])
            return "handled"
        if upd.get("callback_query"):
            cb = upd["callback_query"]
            if (cb.get("data") or "").startswith("n:") and self.notifications is not None:
                self.notifications.handle_callback(cb)
            else:
                self._on_callback(cb)
            return "handled"
        return "ignored"

    def _on_message(self, msg: dict) -> None:
        text, uid, chat = (msg.get("text") or "").strip(), (msg.get("from") or {}).get("id"), (msg.get("chat") or {}).get("id")
        if not text.startswith("/start " + PREFIX) or uid is None or chat is None:
            return                                       # любой другой текст игнорируется
        if not self.limit_bot.allow(str(uid)):
            return
        user = self.users.active(int(uid))
        if not user:
            self.audit.log("auth", "login", "denied", actor=int(uid), detail={"reason": "нет доступа или срок истёк"})
            return
        label = ((msg.get("from") or {}).get("first_name") or (msg.get("from") or {}).get("username") or "")[:60]
        token = text[len("/start " + PREFIX):]
        with self.e.begin() as c:
            if label:
                c.execute(sa.text("UPDATE users SET name=:n WHERE tg_id=:i AND name=''"), {"n": label, "i": int(uid)})
            r = c.execute(sa.select(L).where(L.c.token_hash == _h(token)).with_for_update()).mappings().first()
            if not r or r["status"] != "pending" or r["expires"] < _now():
                self.gw.send(chat, "Ссылка недействительна или устарела. Начните вход на сайте заново.")
                return
            decoys: set[str] = set()
            while len(decoys) < 3:
                d = f"{secrets.randbelow(10000):04d}"
                if d != r["code"]:
                    decoys.add(d)
            opts = list(decoys) + [r["code"]]
            random.SystemRandom().shuffle(opts)
            c.execute(sa.update(L).where(L.c.id == r["id"]).values(status="choose", tg_id=int(uid)))
        self.gw.send(chat, "Выберите код, который показан на сайте. Если его там нет, не нажимайте ничего.",
                     [[(o, f"c:{r['id']}:{o}") for o in opts[:2]], [(o, f"c:{r['id']}:{o}") for o in opts[2:]]])

    def _on_callback(self, cb: dict) -> None:
        uid, data = (cb.get("from") or {}).get("id"), cb.get("data") or ""
        chat = ((cb.get("message") or {}).get("chat") or {}).get("id")
        self.gw.answer_callback(cb.get("id", ""))
        parts = data.split(":")
        if len(parts) != 3 or parts[0] != "c" or uid is None:
            return
        _, aid, chosen = parts
        with self.e.begin() as c:
            r = c.execute(sa.select(L).where(L.c.id == aid).with_for_update()).mappings().first()
            if not r or r["status"] != "choose" or r["tg_id"] != uid or r["expires"] < _now():
                return
            ok = hmac.compare_digest(chosen, r["code"])
            c.execute(sa.update(L).where(L.c.id == aid).values(status="approved" if ok else "denied"))
        self.audit.log("auth", "login", "ok" if ok else "denied", actor=int(uid))
        if chat is not None:
            self.gw.send(chat, "Вход подтверждён. Вернитесь на сайт." if ok else "Код не совпал. Вход отклонён.")

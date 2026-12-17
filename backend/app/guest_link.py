"""Открытая гостевая ссылка (ADR-061): вход без регистрации, роль guest, лимит токенов на посетителя, закрытие в любой момент."""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa

from .audit import Audit
from .auth.service import RateLimiter
from .config import Settings
from .db import conversations as CV, guest_links as G, users as U

MAX_VISITORS = 300          # активных посетителей одновременно: защита таблицы users от наплыва


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _h(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


class GuestLinks:
    def __init__(self, engine: sa.Engine, cfg: Settings, audit: Audit):
        self.e, self.cfg, self.audit = engine, cfg, audit
        self.limit = RateLimiter(10, 60)

    def status(self) -> dict:
        with self.e.connect() as c:
            r = c.execute(sa.select(G).where(G.c.status == "active")).mappings().first()
            if not r:
                return {"active": False, "visitors": 0}
            n = c.execute(sa.select(sa.func.count()).select_from(U).where(U.c.link_id == r["id"], sa.or_(U.c.expires_at.is_(None), U.c.expires_at > _now()))).scalar()
        return {"active": True, "created_at": r["created_at"], "visitors": int(n or 0)}

    @staticmethod
    def _drop(c, cond) -> int:
        """Удаляет посетителей вместе с их диалогами: conversations.owner ссылается на users без каскада (сообщения удаляются каскадом)."""
        ids = sa.select(U.c.tg_id).where(U.c.link_id.is_not(None), cond)
        c.execute(sa.delete(CV).where(CV.c.owner.in_(ids)))
        return c.execute(sa.delete(U).where(U.c.link_id.is_not(None), cond)).rowcount

    def _close_all(self, c) -> int:
        c.execute(sa.update(G).where(G.c.status == "active").values(status="closed", closed_at=_now()))
        # сессии удаляются каскадом: все посетители вылетают при следующем запросе
        return self._drop(c, sa.true())

    def rotate(self, by: int) -> str:
        """Создаёт новую ссылку; старая и все её сессии закрываются. Токен показывается один раз, в базе только хеш."""
        token = secrets.token_urlsafe(24)
        with self.e.begin() as c:
            self._close_all(c)
            c.execute(sa.insert(G).values(id=secrets.token_urlsafe(8), token_hash=_h(token), status="active", created_by=by))
        self.audit.log("auth", "guest-link-rotate", "ok", actor=by)
        return token

    def close(self, by: int) -> int:
        with self.e.begin() as c:
            n = self._close_all(c)
        self.audit.log("auth", "guest-link-close", "ok", actor=by, detail={"visitors": n})
        return n

    def redeem(self, token: str, client_ip: str) -> int | None:
        """Создаёт посетителя (отрицательный tg_id, роль guest) и возвращает его id; None — ссылка закрыта или неверна."""
        if not self.limit.allow(client_ip):
            raise PermissionError("слишком много попыток, подождите минуту")
        if not token:
            return None
        with self.e.begin() as c:
            r = c.execute(sa.select(G).where(G.c.token_hash == _h(token), G.c.status == "active")).mappings().first()
            if not r:
                return None
            self._drop(c, U.c.expires_at < _now())                      # просроченные посетители
            n = c.execute(sa.select(sa.func.count()).select_from(U).where(U.c.link_id == r["id"])).scalar()
            if int(n or 0) >= MAX_VISITORS:
                raise PermissionError("гостевой доступ сейчас переполнен, попробуйте позже")
            uid = -(secrets.randbelow(2**52) + 1)
            c.execute(sa.insert(U).values(tg_id=uid, name="Гость", role="guest", link_id=r["id"],
                                          expires_at=_now() + timedelta(seconds=self.cfg.session_ttl_seconds)))
        return uid

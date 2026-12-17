"""Сессии: httpOnly-cookie, SameSite=Strict, ~8 часов. В БД хранится только хэш."""
from __future__ import annotations

import hashlib
import secrets
import time

from .config import Settings
from .store import Store

COOKIE = "deploy_session"


class Sessions:
    def __init__(self, cfg: Settings, store: Store):
        self.cfg, self.store = cfg, store

    @staticmethod
    def _h(v: str) -> str:
        return hashlib.sha256(v.encode()).hexdigest()

    def create(self, tg_id: int) -> str:
        raw = secrets.token_urlsafe(32)
        self.store.execute("INSERT INTO sessions(hash,tg_id,expires) VALUES(?,?,?)",
                           (self._h(raw), tg_id, time.time() + self.cfg.session_ttl_seconds))
        return raw

    def lookup(self, raw: str | None) -> int | None:
        if not raw:
            return None
        r = self.store.one("SELECT * FROM sessions WHERE hash=?", (self._h(raw),))
        if not r or r["expires"] < time.time():
            return None
        if not self.store.is_admin(r["tg_id"]):  # удалённый админ теряет доступ сразу
            return None
        return int(r["tg_id"])

    def delete(self, raw: str | None) -> None:
        if raw:
            self.store.execute("DELETE FROM sessions WHERE hash=?", (self._h(raw),))

    def drop_user(self, tg_id: int) -> None:
        self.store.execute("DELETE FROM sessions WHERE tg_id=?", (tg_id,))

    def purge(self) -> None:
        self.store.execute("DELETE FROM sessions WHERE expires<?", (time.time(),))

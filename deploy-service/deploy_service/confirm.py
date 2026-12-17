"""Заявки, подтверждения других админов и токен исполнения (ADR-021).

Исполняющая функция недоступна без токена: токен выдаёт только этот модуль, только для заявки со всеми подписями; он привязан
к действию и параметрам, живёт 60 секунд и одноразовый."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time

from .config import Settings
from .policy import ACTIONS, required_signatures
from .store import Store


class ConfirmError(Exception):
    """Ожидаемая ошибка (показывается пользователю)."""


PENDING, APPROVED, EXECUTING, DONE, FAILED, REJECTED, EXPIRED = "pending", "approved", "executing", "done", "failed", "rejected", "expired"
TTL_SECONDS = 3600


class Confirm:
    def __init__(self, store: Store, settings: Settings):
        self.store, self.cfg = store, settings

    def create(self, action: str, params: dict, actor: int, summary: str) -> dict:
        if action not in ACTIONS:
            raise ConfirmError(f"неизвестное действие: {action}")
        if not self.store.is_admin(actor):
            raise ConfirmError("действия выполняют только админы")
        now, rid = time.time(), secrets.token_hex(8)
        need = required_signatures(action, self.cfg.confirmations, len(self.store.admin_ids()))
        admins = len(self.store.admin_ids())
        if need > 1 and admins < need:
            raise ConfirmError(f"нужно подтверждение другого админа, а админов {admins} из {need}: добавьте Telegram id в DEPLOY_ADMIN_TG_IDS "
                               "в /opt/sre/.env и перезапустите сервис деплоя")
        with self.store.transaction() as s:
            s.execute("INSERT INTO requests(id,action,params,summary,initiator,status,required,created,expires) VALUES(?,?,?,?,?,?,?,?,?)",
                      (rid, action, json.dumps(params, sort_keys=True, ensure_ascii=False), summary, actor, APPROVED if need <= 1 else PENDING, need, now, now + TTL_SECONDS))
            s.execute("INSERT INTO signatures(request_id,tg_id,signed_at) VALUES(?,?,?)", (rid, actor, now))
        self.store.journal(actor, f"request:{action}", "created", f"{rid}: {summary}")
        return self.get(rid)  # type: ignore[return-value]

    def sign(self, rid: str, actor: int) -> dict:
        if not self.store.is_admin(actor):
            raise ConfirmError("подтверждать могут только админы")
        with self.store.transaction() as s:
            r = s.one("SELECT * FROM requests WHERE id=?", (rid,))
            if not r:
                raise ConfirmError("заявка не найдена")
            if r["status"] == PENDING and r["expires"] < time.time():
                s.execute("UPDATE requests SET status=?, finished=? WHERE id=?", (EXPIRED, time.time(), rid))
                raise ConfirmError("срок заявки истёк")
            if r["status"] != PENDING:
                raise ConfirmError(f"заявка уже в статусе «{r['status']}»")
            if s.one("SELECT 1 AS x FROM signatures WHERE request_id=? AND tg_id=?", (rid, actor)):
                raise ConfirmError("своё действие подтвердить нельзя: нужен другой админ")
            s.execute("INSERT INTO signatures(request_id,tg_id,signed_at) VALUES(?,?,?)", (rid, actor, time.time()))
            n = s.one("SELECT COUNT(*) AS n FROM signatures WHERE request_id=?", (rid,))["n"]
            if n >= r["required"]:
                s.execute("UPDATE requests SET status=? WHERE id=?", (APPROVED, rid))
        self.store.journal(actor, f"request:{r['action']}", "signed", rid)
        return self.get(rid)  # type: ignore[return-value]

    def reject(self, rid: str, actor: int) -> dict:
        """Отклонить может любой админ, в том числе инициатор (отзыв своей заявки)."""
        if not self.store.is_admin(actor):
            raise ConfirmError("отклонять могут только админы")
        with self.store.transaction() as s:
            r = s.one("SELECT * FROM requests WHERE id=?", (rid,))
            if not r:
                raise ConfirmError("заявка не найдена")
            if r["status"] != PENDING:
                raise ConfirmError(f"заявка уже в статусе «{r['status']}»")
            s.execute("UPDATE requests SET status=?, finished=? WHERE id=?", (REJECTED, time.time(), rid))
        self.store.journal(actor, f"request:{r['action']}", "rejected", rid)
        return self.get(rid)  # type: ignore[return-value]

    def expire_stale(self) -> int:
        cur = self.store.execute("UPDATE requests SET status=?, finished=? WHERE status=? AND expires<?", (EXPIRED, time.time(), PENDING, time.time()))
        return cur.rowcount

    def get(self, rid: str) -> dict | None:
        r = self.store.one("SELECT * FROM requests WHERE id=?", (rid,))
        if not r:
            return None
        r["signers"] = [x["tg_id"] for x in self.store.all("SELECT tg_id FROM signatures WHERE request_id=? ORDER BY signed_at", (rid,))]
        return r

    # --- токен исполнения
    def _mac(self, rid: str, action: str, params: str, expires: int) -> str:
        msg = f"{rid}|{action}|{hashlib.sha256(params.encode()).hexdigest()}|{expires}".encode()
        return hmac.new(self.cfg.secret_key.encode(), msg, hashlib.sha256).hexdigest()

    def issue_token(self, rid: str) -> str:
        r = self.store.one("SELECT * FROM requests WHERE id=?", (rid,))
        if not r or r["status"] != APPROVED:
            raise ConfirmError("токен выдаётся только по заявке со всеми подписями")
        exp = int(time.time()) + self.cfg.token_ttl_seconds
        self.store.execute("INSERT INTO tokens(request_id,expires,used) VALUES(?,?,0) ON CONFLICT(request_id) DO UPDATE SET expires=excluded.expires, used=0", (rid, exp))
        return f"{rid}.{exp}.{self._mac(rid, r['action'], r['params'], exp)}"

    def consume_token(self, token: str) -> dict:
        """Проверяет токен и атомарно помечает действие «исполняется»."""
        try:
            rid, exp_s, mac = token.split(".")
            exp = int(exp_s)
        except (ValueError, AttributeError):
            raise ConfirmError("токен исполнения невалиден") from None
        with self.store.transaction() as s:
            r = s.one("SELECT * FROM requests WHERE id=?", (rid,))
            t = s.one("SELECT * FROM tokens WHERE request_id=?", (rid,))
            if not r or not t:
                raise ConfirmError("токен исполнения невалиден")
            if not hmac.compare_digest(mac, self._mac(rid, r["action"], r["params"], exp)) or exp != int(t["expires"]):
                raise ConfirmError("токен исполнения невалиден")
            if t["used"] or exp < time.time():
                raise ConfirmError("токен исполнения уже использован или просрочен")
            if r["status"] != APPROVED:
                raise ConfirmError("заявка не в статусе «подтверждена»")
            s.execute("UPDATE tokens SET used=1 WHERE request_id=?", (rid,))
            s.execute("UPDATE requests SET status=? WHERE id=?", (EXECUTING, rid))
        r["status"] = EXECUTING
        return r

    def finish(self, rid: str, ok: bool, result: str) -> None:
        self.store.execute("UPDATE requests SET status=?, result=?, finished=? WHERE id=?", (DONE if ok else FAILED, result[:4000], time.time(), rid))

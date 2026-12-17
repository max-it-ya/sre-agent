"""Подтверждения изменяющих действий. Единственный путь к исполнению: execute() принимает только валидный токен.

Проверяет роль, считает подписантов, ограничивает срок заявки, пишет в журнал. Модель не может обойти проверку:
исполняющие функции (host_executor) без токена отказывают. Судья-модель — только дополнительная оценка риска.
Файл защищён CODEOWNERS.
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import sqlalchemy as sa

from . import tokens
from .audit import Audit
from .config import Settings
from .db import confirm_requests as R, confirm_signatures as S, confirm_tokens as T, users as U
from .policy import ADMIN_ONLY, FLOORS, PERSONAL_ACTIONS, load_policy, merge_policy, required_signers, signers_ok

AUTO_ACTIONS = ("restart", "shell_exec")        # автоапрув (ADR-042): только эти действия; полный список проверок — в autoapprove.py

PENDING, APPROVED, EXECUTING, DONE, FAILED, REJECTED, EXPIRED = (
    "pending", "approved", "executing", "done", "failed", "rejected", "expired")


class ConfirmError(Exception):
    """Ожидаемая ошибка правил подтверждения (показывается пользователю)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Confirm:
    def __init__(self, engine: sa.Engine, cfg: Settings, audit: Audit | None = None):
        self.e, self.cfg, self.audit = engine, cfg, audit or Audit(engine)
        self.on_create = None
        self.on_change = None                # (rid, событие): sign | reject | expire | executing | finish; ADR-037

    # ---- политика
    def policy(self) -> dict:
        """Файл policy.json + правка из веб-интерфейса (kv «policy_override»); нижние границы действуют в обоих случаях."""
        pol = load_policy(self.cfg.policy_file)
        try:
            with self.e.connect() as c:
                row = c.execute(sa.text("SELECT value FROM kv WHERE key='policy_override'")).first()
            if row and isinstance(row[0], dict):
                merge_policy(pol, row[0])
        except sa.exc.SQLAlchemyError:
            pass
        return pol

    def required(self, action: str) -> int:
        return required_signers(self.policy(), action, self.cfg.dev_single_confirm)

    # ---- пользователи
    def _signer_role(self, c: sa.Connection, tg_id: int) -> str | None:
        row = c.execute(sa.select(U.c.role, U.c.expires_at).where(U.c.tg_id == tg_id)).first()
        if not row or (row.expires_at is not None and row.expires_at < _now()):
            return None
        return row.role

    # ---- жизненный цикл
    def create(self, action: str, params: dict, requester: int | None, summary: str, conversation_id: str | None = None,
               ttl_seconds: int | None = None) -> dict:
        if action not in FLOORS:
            raise ConfirmError(f"неизвестное действие: {action}")
        if action in PERSONAL_ACTIONS and "owner" not in params:
            raise ConfirmError("для личного действия нужен владелец")
        rid = secrets.token_hex(8)
        ttl = int(ttl_seconds or self.policy().get("request_ttl_seconds", self.cfg.request_ttl_seconds))     # свой срок — только для действий без спешки (ADR-039)
        with self.e.begin() as c:
            c.execute(sa.insert(R).values(id=rid, action=action, params=params, summary=summary[:500], requester=requester,
                                          status=PENDING, required=self.required(action), expires=_now() + timedelta(seconds=ttl),
                                          conversation_id=conversation_id))
        self.audit.log("confirm", f"create:{action}", "pending", actor=requester, request_id=rid, detail={"summary": summary})
        result = self.get(rid)
        if self.on_create:
            try:
                self.on_create(result)
            except Exception:
                pass  # доставка уведомления не отменяет созданную заявку
        return result  # type: ignore[return-value]

    def create_auto(self, action: str, params: dict, requester: int | None, summary: str, conversation_id: str, decision: dict,
                    limits: tuple[int, int] | None = None) -> dict:
        """Заявка, подтверждённая автоапрувом (ADR-042): сразу «подтверждена», без подписантов и без уведомлений людям.

        Нужна только чтобы токен, host_executor и журнал работали как у обычной заявки. Автоапрув должен быть включён в «Настройках»,
        действие — из AUTO_ACTIONS, решение — «allow» от проверяющей модели; всё это дублирует проверку в autoapprove.py."""
        free = decision.get("mode") == "free"                       # ADR-044: свободный режим независим от автоапрува
        if free and not (getattr(self.cfg, "free_chat", False) or getattr(self.cfg, "free_incident", False)):
            raise ConfirmError("свободный режим выключен в «Настройках»")
        if not free and not getattr(self.cfg, "autoapprove_enabled", False):
            raise ConfirmError("автоапрув выключен в «Настройках»")
        if action not in AUTO_ACTIONS or action not in FLOORS:
            raise ConfirmError("это действие автоапрув не подтверждает")
        if decision.get("verdict") != "auto" or not conversation_id:
            raise ConfirmError("нет решения автоапрува")
        rid = secrets.token_hex(8)
        ttl = int(self.policy().get("request_ttl_seconds", self.cfg.request_ttl_seconds))
        params = {**params, "auto": True, "auto_scope": str(decision.get("scope", ""))[:100], "auto_reason": str(decision.get("reason", ""))[:300],
                  "auto_soft": bool(decision.get("soft")), **({"auto_free": True} if free else {})}
        with self.e.begin() as c:
            if limits is not None:       # (в час на сервис, в сутки): счёт и вставка под одной блокировкой, параллельные вызовы лимит не обходят
                c.execute(sa.text("SELECT pg_advisory_xact_lock(4106)"))
                scope = params["auto_scope"]
                hour = c.execute(sa.text("SELECT count(*) FROM confirm_requests WHERE params->>'auto'='true' AND params->>'auto_scope'=:s "
                                         "AND created > now() - interval '1 hour'"), {"s": scope}).scalar() or 0
                day = c.execute(sa.text("SELECT count(*) FROM confirm_requests WHERE params->>'auto'='true' AND created > now() - interval '24 hours'")).scalar() or 0
                if hour >= limits[0]:
                    raise ConfirmError(f"достигнут лимит автоподтверждений в час для «{scope}» ({limits[0]})")
                if day >= limits[1]:
                    raise ConfirmError(f"достигнут суточный лимит автоподтверждений ({limits[1]})")
            c.execute(sa.insert(R).values(id=rid, action=action, params=params, summary=summary[:500], requester=requester, status=APPROVED,
                                          required=0, expires=_now() + timedelta(seconds=ttl), conversation_id=conversation_id))
        self.audit.log("confirm", f"auto:{action}", "approved", actor=requester, request_id=rid, detail={"summary": summary, "reason": params["auto_reason"]})
        return self.get(rid)  # type: ignore[return-value]

    def _changed(self, rid: str, event: str) -> None:
        if self.on_change:
            try:
                self.on_change(rid, event)
            except Exception:
                pass  # обновление уведомлений и чата не отменяет решение по заявке

    def get(self, rid: str) -> dict | None:
        with self.e.connect() as c:
            r = c.execute(sa.select(R).where(R.c.id == rid)).mappings().first()
            if not r:
                return None
            sigs = c.execute(sa.select(S.c.tg_id, S.c.role).where(S.c.request_id == rid).order_by(S.c.signed_at)).mappings().all()
        d = dict(r)
        d["signers"] = [dict(s) for s in sigs]
        return d

    def _expire_one(self, rid: str) -> bool:
        """Помечает просроченную ожидающую заявку (отдельной транзакцией: ошибка отказа её не откатывает)."""
        with self.e.begin() as c:
            n = c.execute(sa.update(R).where(R.c.id == rid, R.c.status == PENDING, R.c.expires < _now()).values(status=EXPIRED, finished=_now())).rowcount
        if n:
            self._changed(rid, "expire")
        return bool(n)

    def sign(self, rid: str, tg_id: int) -> dict:
        if self._expire_one(rid):
            raise ConfirmError("срок заявки истёк")
        with self.e.begin() as c:
            r = c.execute(sa.select(R).where(R.c.id == rid).with_for_update()).mappings().first()
            if not r:
                raise ConfirmError("заявка не найдена")
            if r["status"] != PENDING:
                raise ConfirmError(f"заявка уже в статусе «{r['status']}»")
            role = self._signer_role(c, tg_id)
            if role is None:
                raise ConfirmError("доступ закрыт или истёк")
            if role not in ("admin", "user"):
                raise ConfirmError("гость не может подтверждать действия")
            if r["action"] in ADMIN_ONLY and role != "admin":
                raise ConfirmError("это действие подтверждает только админ")
            if r["action"] in PERSONAL_ACTIONS and r["params"].get("owner") != tg_id:
                raise ConfirmError("личное действие подтверждает только его владелец")
            have = c.execute(sa.select(S.c.tg_id, S.c.role).where(S.c.request_id == rid)).all()
            if any(h.tg_id == tg_id for h in have):
                raise ConfirmError("вы уже подписали эту заявку: нужен другой человек")
            roles = [h.role for h in have] + [role]
            if not self.cfg.dev_single_confirm:
                why = signers_ok(roles, r["required"], r["action"] in PERSONAL_ACTIONS)
                if why:
                    raise ConfirmError(why)
            c.execute(sa.insert(S).values(request_id=rid, tg_id=tg_id, role=role))
            if len(roles) >= r["required"]:
                c.execute(sa.update(R).where(R.c.id == rid).values(status=APPROVED))
        self.audit.log("confirm", f"sign:{r['action']}", "ok", actor=tg_id, request_id=rid)
        self._changed(rid, "sign")
        return self.get(rid)  # type: ignore[return-value]

    def reject(self, rid: str, tg_id: int) -> dict:
        if self._expire_one(rid):
            raise ConfirmError("срок заявки истёк")
        with self.e.begin() as c:
            r = c.execute(sa.select(R).where(R.c.id == rid).with_for_update()).mappings().first()
            if not r:
                raise ConfirmError("заявка не найдена")
            if r["status"] == PENDING and r["expires"] < _now():
                raise ConfirmError("срок заявки истёк")
            if r["status"] != PENDING:
                raise ConfirmError(f"заявка уже в статусе «{r['status']}»")
            if self._signer_role(c, tg_id) not in ("admin", "user"):
                raise ConfirmError("отклонять могут админы и юзеры")
            c.execute(sa.update(R).where(R.c.id == rid).values(status=REJECTED, finished=_now()))
        self.audit.log("confirm", f"reject:{r['action']}", "ok", actor=tg_id, request_id=rid)
        self._changed(rid, "reject")
        return self.get(rid)  # type: ignore[return-value]

    def expire_stale(self) -> int:
        with self.e.begin() as c:
            ids = list(c.execute(sa.update(R).where(R.c.status == PENDING, R.c.expires < _now()).values(status=EXPIRED, finished=_now())
                                 .returning(R.c.id)).scalars())
        for rid in ids:
            self._changed(rid, "expire")
        return len(ids)

    # ---- токен исполнения
    def issue_token(self, rid: str) -> str:
        with self.e.begin() as c:
            r = c.execute(sa.select(R).where(R.c.id == rid).with_for_update()).mappings().first()
            if not r or r["status"] != APPROVED:
                raise ConfirmError("токен выдаётся только по заявке со всеми подписями")
            ttl = self.cfg.token_ttl_seconds
            tok = tokens.make(self.cfg.confirm_hmac_secret, rid, r["action"], str(r["params"].get("target", "")), ttl)
            c.execute(sa.text("INSERT INTO confirm_tokens(request_id,expires,used) VALUES(:r, now() + make_interval(secs => :t), false) "
                              "ON CONFLICT (request_id) DO UPDATE SET expires=excluded.expires, used=false"), {"r": rid, "t": ttl})
        return tok

    def consume_token(self, token: str) -> dict:
        """Проверяет токен и атомарно переводит заявку в «исполняется». Любая ошибка — ConfirmError."""
        try:
            rid, _, _ = tokens.parse(token)
        except tokens.TokenError as e:
            raise ConfirmError(str(e)) from None
        with self.e.begin() as c:
            r = c.execute(sa.select(R).where(R.c.id == rid).with_for_update()).mappings().first()
            t = c.execute(sa.select(T).where(T.c.request_id == rid)).mappings().first()
            if not r or not t:
                raise ConfirmError("токен подтверждения невалиден")
            try:
                tokens.verify(self.cfg.confirm_hmac_secret, token, r["action"], str(r["params"].get("target", "")))
            except tokens.TokenError as e:
                raise ConfirmError(str(e)) from None
            if t["used"] or t["expires"] < _now():
                raise ConfirmError("токен подтверждения уже использован или просрочен")
            if r["status"] != APPROVED:
                raise ConfirmError("заявка не в статусе «подтверждена»")
            c.execute(sa.update(T).where(T.c.request_id == rid).values(used=True))
            c.execute(sa.update(R).where(R.c.id == rid).values(status=EXECUTING))
        self._changed(rid, "executing")
        return dict(r)

    def finish(self, rid: str, ok: bool, result: str) -> None:
        with self.e.begin() as c:
            c.execute(sa.update(R).where(R.c.id == rid).values(status=DONE if ok else FAILED, result=result[:4000], finished=_now()))
        self._changed(rid, "finish")

    def execute(self, token: str, handlers: dict[str, Callable[[dict, str], str]]) -> str:
        """Единственная точка исполнения: нужен валидный токен. Обработчик получает параметры и сам токен (для host_executor)."""
        req = self.consume_token(token)
        try:
            result, ok = handlers[req["action"]](req["params"], token), True
        except Exception as e:  # исполнитель отказал или упал: фиксируем, наружу — понятный текст
            result, ok = str(e) or type(e).__name__, False
        self.finish(req["id"], ok, result)
        self.audit.log("confirm", f"exec:{req['action']}", "ok" if ok else "failed", request_id=req["id"], detail={"result": result})
        return result

    def approve_and_run(self, rid: str, handlers: dict[str, Callable[[dict, str], str]]) -> dict:
        """Если заявка подтверждена всеми подписями, выдаёт токен и исполняет."""
        r = self.get(rid)
        if r and r["status"] == APPROVED:
            self.execute(self.issue_token(rid), handlers)
        return self.get(rid)  # type: ignore[return-value]

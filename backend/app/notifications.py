"""Фоновая доставка Telegram-сообщений и обработка кнопок подтверждения (ADR-034)."""
from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa

from .audit import Audit
from .audit import scrub
from .auth.telegram import Gateway, TelegramSendError
from .confirm import Confirm, ConfirmError
from .db import telegram_outbox as O, users as U

MAX_RETRY_SECONDS = 300


class Notifications:
    def __init__(self, engine: sa.Engine, gateway: Gateway, confirm: Confirm, audit: Audit,
                 base_domain: str, secret: str, hub=None, secure: bool = True):
        self.e, self.gw, self.confirm, self.audit = engine, gateway, confirm, audit
        self.base_domain, self.secret, self.secure = base_domain, secret.encode(), secure
        self.hub = hub
        self.handlers: dict = {}
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True, name="telegram-outbox")
        self._last_expire = 0.0

    def start(self) -> None:
        if not self.thread.is_alive():
            self.thread.start()

    def close(self) -> None:
        self.stop.set()

    def _admins(self) -> list[int]:
        now = datetime.now(timezone.utc)
        with self.e.connect() as c:
            return list(c.execute(sa.select(U.c.tg_id).where(U.c.role == "admin", sa.or_(U.c.expires_at.is_(None), U.c.expires_at > now))).scalars())

    def _queue(self, text: str, *, conversation_id: str | None = None, request_id: str | None = None,
               buttons: list[list[tuple[str, str]]] | None = None, recipients: list[tuple[int, bool]] | None = None) -> None:
        """`recipients` — пары (получатель, с кнопками); по умолчанию все админы, кнопки у всех (если заданы)."""
        try:
            targets = recipients if recipients is not None else [(tg, True) for tg in self._admins()]
            if not targets:
                return
            with self.e.begin() as c:
                c.execute(sa.insert(O), [dict(recipient=tg, text=text[:3500], buttons=buttons if with_buttons else None, conversation_id=conversation_id,
                                             request_id=request_id, status="queued") for tg, with_buttons in targets])
        except Exception:
            return  # уведомления не блокируют запрос или расследование

    def _request_recipients(self, request: dict) -> list[tuple[int, bool]]:
        """Кому слать заявку (ADR-039). Заявка из чата с автором-админом: кнопки только автору. Автор не может подписать — кнопки всем админам,
        автору уведомление без кнопок. Заявка без чата или без автора — всем админам."""
        admins = self._admins()
        author = request.get("requester")
        if not request.get("conversation_id") or author is None:
            return [(tg, True) for tg in admins]
        if author in admins:
            return [(author, True)]
        return [(tg, True) for tg in admins] + [(author, False)]

    # ---- обновление сообщения о заявке по ходу её жизни (ADR-037)
    STATUS_LINE = {"approved": "✅ Подтверждено, выполняется", "executing": "✅ Подтверждено, выполняется", "done": "✅ Выполнено",
                   "failed": "⚠️ Не удалось выполнить", "rejected": "⛔ Отклонено", "expired": "⌛ Срок истёк"}

    @staticmethod
    def _policy_diff_text(request: dict) -> str:
        """Краткий diff политики для показа до кнопок решения в Telegram."""
        params = request.get("params") or {}
        changes = params.get("policy_diff") if isinstance(params, dict) else None
        if request.get("action") != "policy_set" or not isinstance(changes, list) or not changes:
            return ""
        lines = ["Изменения политики:"]
        for item in changes[:20]:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label", "Параметр"))[:100]
            before, after = item.get("before"), item.get("after")
            if isinstance(before, int) and not isinstance(before, bool) and isinstance(after, int) and not isinstance(after, bool):
                lines.append(f"• {label}: {before} → {after}")
        return "\n" + "\n".join(lines) if len(lines) > 1 else ""

    def _request_view(self, request: dict) -> tuple[str, list[list[tuple[str, str]]] | None]:
        rid = str(request["id"])
        text = f"Заявка:\n{scrub(request['summary'])[:500]}\nПодписей: {len(request.get('signers') or [])} из {request['required']}"
        if request["status"] == "pending":
            text = "Нужно решение по заявке:\n" + text.split("\n", 1)[1]
        else:
            text += "\n" + self.STATUS_LINE.get(request["status"], request["status"])
        text += self._policy_diff_text(request)
        if request.get("conversation_id"):
            text += f"\nЧат: {self._link(request['conversation_id'])}"
        buttons = [[("Подтвердить", self._callback(rid, "sign")), ("Отклонить", self._callback(rid, "reject"))]] if request["status"] == "pending" else None
        return text, buttons

    def request_changed(self, rid: str, event: str = "") -> None:
        """Хук Confirm.on_change: правит у всех админов уже отправленное сообщение; неотправленное правится после доставки."""
        try:
            request = self.confirm.get(rid)
            if not request:
                return
            text, buttons = self._request_view(request)
            with self.e.begin() as c:
                rows = c.execute(sa.select(O.c.recipient, O.c.message_id, O.c.text, O.c.buttons).where(
                    O.c.request_id == rid, O.c.kind == "send", O.c.status == "sent", O.c.message_id.is_not(None))).all()
                todo = [r for r in rows if r.text != text[:3500]]
                if todo:
                    c.execute(sa.insert(O), [dict(recipient=r.recipient, text=text[:3500], buttons=buttons if r.buttons else None, request_id=rid, kind="edit",
                                                  message_id=r.message_id, conversation_id=request.get("conversation_id"), status="queued") for r in todo])
        except Exception:
            return

    def expire_due(self) -> None:
        """Раз в минуту: помечает просроченные заявки (хук обновит их сообщения)."""
        now = time.monotonic()
        if now - self._last_expire < 60:
            return
        self._last_expire = now
        try:
            self.confirm.expire_stale()
        except Exception:
            pass

    def incident_started(self, conversation_id: str) -> None:
        self._queue(f"Началось расследование инцидента. Отчёт появится в чате: {self._link(conversation_id)}",
                    conversation_id=conversation_id)

    def report_ready(self, conversation_id: str, status: str) -> None:
        summary = {"done": "Отчёт готов.", "partial": "Готов частичный отчёт.", "failed": "Расследование завершилось ошибкой."}
        self._queue(f"{summary.get(status, 'Расследование завершено.')}\nПолный отчёт: {self._link(conversation_id)}",
                    conversation_id=conversation_id)

    def request_created(self, request: dict) -> None:
        # Продление проверяют в «Памяти», где видны текст и срок (ADR-058).
        if request.get("action") in ("memory_personal", "memory_shared") and request["params"].get("op") == "renew":
            return
        rid = str(request["id"])
        yes = self._callback(rid, "sign")
        no = self._callback(rid, "reject")
        text = f"Нужно решение по заявке:\n{scrub(request['summary'])[:500]}\nПодписей: 0 из {request['required']}"
        text += self._policy_diff_text(request)
        if request.get("conversation_id"):
            text += f"\nЧат: {self._link(request['conversation_id'])}"
        self._queue(text, conversation_id=request.get("conversation_id"), request_id=rid,
                    buttons=[[('Подтвердить', yes), ('Отклонить', no)]], recipients=self._request_recipients(request))

    def _link(self, cid: str) -> str:
        """Ссылка на чат; диалог инцидента открывается во вкладке «Инциденты» (ADR-039)."""
        scheme = "https" if self.secure else "http"
        try:
            with self.e.connect() as c:
                iid = c.execute(sa.text("SELECT incident_id FROM conversations WHERE id=:c"), {"c": cid}).scalar()
        except Exception:
            iid = None
        if iid:
            return f"{scheme}://{self.base_domain}/#/incidents?incident={iid}"
        return f"{scheme}://{self.base_domain}/#/?conversation={cid}&audit=1"

    def _callback(self, rid: str, action: str) -> str:
        sig = hmac.new(self.secret, f"{rid}:{action}".encode(), hashlib.sha256).hexdigest()[:20]
        return f"n:{rid}:{action}:{sig}"

    def handle_callback(self, cb: dict) -> None:
        uid = (cb.get("from") or {}).get("id")
        data = (cb.get("data") or "").split(":")
        cb_id = cb.get("id", "")
        if uid is None or len(data) != 4 or data[0] != "n" or data[2] not in {"sign", "reject"}:
            self.gw.answer_callback(cb_id)
            return
        _, rid, action, sig = data
        expected = self._callback(rid, action).rsplit(":", 1)[1]
        if not hmac.compare_digest(sig, expected):
            self.gw.answer_callback(cb_id)
            return
        try:
            actor = int(uid)
            user = None
            with self.e.connect() as c:
                user = c.execute(sa.select(U.c.role, U.c.expires_at).where(U.c.tg_id == actor)).first()
            if not user or user.role != "admin" or (user.expires_at is not None and user.expires_at < datetime.now(timezone.utc)):
                raise ConfirmError("доступ администратора закрыт или истёк")
            if action == "sign":
                self.confirm.sign(rid, actor)
                result = self.confirm.approve_and_run(rid, self.handlers)
                message = f"Решение принято. Подписей: {len(result['signers'])} из {result['required']}"
            else:
                req = self.confirm.get(rid)
                if req and req["action"] == "memory_personal" and req["params"].get("owner") != actor:
                    raise ConfirmError("личную запись отклоняет только её владелец")
                result = self.confirm.reject(rid, actor)
                if result["action"] == "connector_change" and result["params"].get("op") == "add" and self.hub:
                    self.hub.discard_pending(result["params"].get("id", ""))
                message = "Заявка отклонена"
            self.audit.log("telegram", "confirmation", "ok", actor=actor, request_id=rid)
        except (ConfirmError, KeyError) as e:
            message = str(e)[:300]
            self.audit.log("telegram", "confirmation", "denied", actor=int(uid), request_id=rid, detail={"reason": message})
        try:
            self.gw.answer_callback(cb_id, message)          # всплывающее подтверждение: ленту чата не засоряем
        except Exception:
            pass

    def _run(self) -> None:
        try:
            with self.e.begin() as c:
                c.execute(sa.update(O).where(O.c.status == "sending", O.c.created_at < sa.func.now() - sa.text("interval '2 minutes'")).values(
                    status="failed", error="процесс доставки перезапустился; результат отправки неизвестен"))
        except Exception:
            pass
        while not self.stop.is_set():
            row = None
            try:
                with self.e.begin() as c:
                    row = c.execute(sa.select(O).where(O.c.status.in_(["queued", "retry"]), O.c.retry_at <= sa.func.now())
                                    .order_by(O.c.id).with_for_update(skip_locked=True).limit(1)).mappings().first()
                    if row:
                        c.execute(sa.update(O).where(O.c.id == row["id"]).values(status="sending", attempts=O.c.attempts + 1))
                if row:
                    buttons = row["buttons"]
                    if isinstance(buttons, str):
                        buttons = json.loads(buttons)
                    message_id = None
                    try:
                        if row["kind"] == "edit":
                            self.gw.edit(row["recipient"], row["message_id"], row["text"], buttons)
                            message_id = row["message_id"]
                        else:
                            message_id = self.gw.send(row["recipient"], row["text"], buttons)
                        status, error, retry_at = "sent", "", datetime.now(timezone.utc)
                    except TelegramSendError as e:
                        try:
                            delay = int(e.retry_after) if e.retry_after is not None else None
                        except (TypeError, ValueError):
                            delay = None
                        if delay is not None and 0 <= delay <= MAX_RETRY_SECONDS and row["attempts"] == 0:
                            status, error = "retry", str(e)[:200]
                            retry_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
                        else:
                            status, error, retry_at = "failed", str(e)[:200], datetime.now(timezone.utc)
                    except Exception as e:
                        status, error, retry_at = "failed", type(e).__name__, datetime.now(timezone.utc)
                    with self.e.begin() as c:
                        c.execute(sa.update(O).where(O.c.id == row["id"]).values(status=status, error=error,
                                  retry_at=retry_at, sent_at=retry_at if status == "sent" else None,
                                  **({"message_id": message_id} if message_id is not None and row["kind"] != "edit" else {})))
                        if status == "sent" and row["kind"] == "edit":       # исходная строка помнит последний показанный текст
                            c.execute(sa.update(O).where(O.c.kind == "send", O.c.recipient == row["recipient"], O.c.message_id == row["message_id"])
                                      .values(text=row["text"]))
                    if status == "sent" and row["kind"] != "edit" and row["request_id"]:
                        self.request_changed(row["request_id"], "delivered")     # статус мог измениться, пока сообщение было в очереди
                    self.audit.log("telegram", "notification", status, request_id=row["request_id"],
                                   detail={"notification_id": row["id"], "error": error})
                    continue
            except Exception:
                pass
            self.expire_due()
            self.stop.wait(1)

    def request_status(self, request_id: str) -> dict:
        with self.e.connect() as c:
            rows = c.execute(sa.select(O.c.status, sa.func.count()).where(O.c.request_id == request_id, O.c.kind == "send").group_by(O.c.status)).all()
        return {r[0]: int(r[1]) for r in rows}

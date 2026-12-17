"""Вход через Telegram: код на сайте → ссылка /start login_<token> → выбор совпадающего кода в боте.
Бот закрытый: реагирует только на /start login_<token> от админов и на нажатие кнопок выбора."""
from __future__ import annotations

import hashlib
import hmac
import random
import secrets
import threading
import time
from collections import defaultdict, deque
from typing import Protocol

import httpx

from .config import Settings
from .store import Store

LOGIN_PREFIX = "login_"


class Gateway(Protocol):
    def send(self, chat_id: int, text: str, buttons: list[list[tuple[str, str]]] | None = None) -> None: ...
    def get_updates(self, offset: int, timeout: int = 25) -> list[dict]: ...
    def answer_callback(self, callback_id: str) -> None: ...


class HttpGateway:
    def __init__(self, token: str):
        self.base = f"https://api.telegram.org/bot{token}"
        self.c = httpx.Client(timeout=40)

    def send(self, chat_id, text, buttons=None):
        payload: dict = {"chat_id": chat_id, "text": text}
        if buttons:
            payload["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in buttons]}
        self.c.post(f"{self.base}/sendMessage", json=payload)

    def get_updates(self, offset, timeout=25):
        r = self.c.get(f"{self.base}/getUpdates", params={"offset": offset, "timeout": timeout, "allowed_updates": '["message","callback_query"]'})
        r.raise_for_status()
        return r.json().get("result", [])

    def answer_callback(self, callback_id):
        self.c.post(f"{self.base}/answerCallbackQuery", json={"callback_query_id": callback_id})


class FakeGateway:
    def __init__(self):
        self.sent: list[dict] = []

    def send(self, chat_id, text, buttons=None):
        self.sent.append({"chat_id": chat_id, "text": text, "buttons": buttons})

    def get_updates(self, offset, timeout=25): return []
    def answer_callback(self, callback_id): pass


def _hash(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


class Forwarder(Protocol):
    def forward(self, update: dict) -> bool: ...


class HttpForwarder:
    """Общий бот: обновления входа, не относящиеся к панели, пересылаются приложению (служебный токен, внутренняя сеть)."""

    def __init__(self, base_url: str, token: str):
        self.url, self.token = base_url.rstrip("/") + "/internal/telegram/update", token

    def forward(self, update: dict) -> bool:
        try:
            r = httpx.post(self.url, json=update, headers={"Authorization": f"Bearer {self.token}"}, timeout=5)
            return r.status_code == 200
        except httpx.HTTPError:
            return False


class FakeForwarder:
    def __init__(self, ok: bool = True):
        self.sent: list[dict] = []
        self.ok = ok

    def forward(self, update: dict) -> bool:
        self.sent.append(update)
        return self.ok


class RateLimiter:
    def __init__(self, limit: int, per_seconds: int):
        self.limit, self.per = limit, per_seconds
        self.hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now, q = time.time(), self.hits[key]
        while q and q[0] < now - self.per:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True


class LoginService:
    def __init__(self, cfg: Settings, store: Store, gw: Gateway, forwarder: Forwarder | None = None):
        self.cfg, self.store, self.gw, self.forwarder = cfg, store, gw, forwarder
        self.limit_start = RateLimiter(10, 60)
        self.limit_bot = RateLimiter(20, 60)

    # --- сайт
    def start(self, client_ip: str) -> dict:
        if not self.limit_start.allow(client_ip):
            raise PermissionError("слишком много попыток входа, подождите минуту")
        now = time.time()
        aid = secrets.token_urlsafe(12)
        token = secrets.token_urlsafe(16)  # 128 бит
        code = f"{secrets.randbelow(10000):04d}"
        self.store.execute("INSERT INTO login_attempts(id,token_hash,code,status,created,expires) VALUES(?,?,?,?,?,?)",
                           (aid, _hash(token), code, "pending", now, now + self.cfg.login_ttl_seconds))
        bot = self.cfg.telegram_bot_username or "BOT_USERNAME"
        return {"attempt_id": aid, "code": code, "link": f"https://t.me/{bot}?start={LOGIN_PREFIX}{token}",
                "expires_in": self.cfg.login_ttl_seconds}

    def poll(self, aid: str) -> dict:
        r = self.store.one("SELECT * FROM login_attempts WHERE id=?", (aid,))
        if not r:
            return {"status": "unknown"}
        if r["status"] in ("pending", "choose") and r["expires"] < time.time():
            self.store.execute("UPDATE login_attempts SET status='expired' WHERE id=?", (aid,))
            return {"status": "expired"}
        return {"status": r["status"], "tg_id": r["tg_id"] if r["status"] == "approved" else None}

    def consume_approved(self, aid: str) -> int | None:
        """Одноразовая выдача: после выдачи сессии попытка помечается использованной."""
        with self.store.transaction() as s:
            r = s.one("SELECT * FROM login_attempts WHERE id=?", (aid,))
            if not r or r["status"] != "approved" or r["expires"] < time.time():
                return None
            s.execute("UPDATE login_attempts SET status='used' WHERE id=?", (aid,))
            return int(r["tg_id"])

    # --- вход по одноразовой ссылке из командной строки (без Telegram)
    def create_cli_link(self, tg_id: int) -> str:
        if not self.store.is_admin(tg_id):
            raise ValueError("такого админа нет")
        token, now = secrets.token_urlsafe(16), time.time()          # 128 бит
        self.store.execute("INSERT INTO login_attempts(id,token_hash,code,status,tg_id,created,expires) VALUES(?,?,?,?,?,?,?)",
                           (secrets.token_urlsafe(12), _hash(token), "cli", "cli", tg_id, now, now + self.cfg.login_ttl_seconds))
        self.store.journal(tg_id, "login", "cli-link", "выдана одноразовая ссылка входа из командной строки")
        return token

    def redeem_cli(self, token: str) -> int | None:
        """Одноразово: после первого использования ссылка недействительна."""
        with self.store.transaction() as s:
            r = s.one("SELECT * FROM login_attempts WHERE token_hash=? AND status='cli'", (_hash(token),))
            if not r or r["expires"] < time.time():
                return None
            s.execute("UPDATE login_attempts SET status='used' WHERE id=?", (r["id"],))
        return int(r["tg_id"]) if self.store.is_admin(int(r["tg_id"])) else None

    # --- бот
    def handle_update(self, upd: dict) -> str:
        """Возвращает исход: handled (наш вход), forwarded (чужой токен отдан приложению) или ignored."""
        if upd.get("message"):
            return self._on_message(upd["message"], upd)
        if upd.get("callback_query"):
            return self._on_callback(upd["callback_query"], upd)
        return "ignored"

    def _forward(self, upd: dict, chat: int | None) -> str:
        if self.forwarder is None:
            return "ignored"
        if not self.forwarder.forward(upd) and chat is not None:
            self.gw.send(chat, "Приложение сейчас недоступно. Попробуйте позже.")
        return "forwarded"

    def _on_message(self, msg: dict, upd: dict) -> str:
        text = (msg.get("text") or "").strip()
        uid = (msg.get("from") or {}).get("id")
        chat = (msg.get("chat") or {}).get("id")
        if not text.startswith("/start " + LOGIN_PREFIX) or uid is None or chat is None:
            return "ignored"                                     # любой другой текст игнорируется
        if not self.limit_bot.allow(str(uid)):
            return "ignored"
        token = text[len("/start " + LOGIN_PREFIX):]
        r = self.store.one("SELECT * FROM login_attempts WHERE token_hash=?", (_hash(token),))
        if r is None:
            return self._forward(upd, chat)                      # токен не наш: возможно, вход в приложение
        if not self.store.is_admin(int(uid)):
            self.store.journal(int(uid), "login", "denied", "не в списке админов")
            return "handled"
        frm = msg.get("from") or {}
        label = (frm.get("first_name") or frm.get("username") or "")[:60]
        if label:
            self.store.execute("UPDATE admins SET name=? WHERE tg_id=? AND name=''", (label, int(uid)))
        if r["status"] != "pending" or r["expires"] < time.time():
            self.gw.send(chat, "Ссылка недействительна или устарела. Начните вход на сайте заново.")
            return "handled"
        decoys: set[str] = set()
        while len(decoys) < 3:
            d = f"{secrets.randbelow(10000):04d}"
            if d != r["code"]:
                decoys.add(d)
        options = list(decoys) + [r["code"]]
        random.SystemRandom().shuffle(options)
        self.store.execute("UPDATE login_attempts SET status='choose', tg_id=? WHERE id=?", (int(uid), r["id"]))
        self.gw.send(chat, "Выберите код, который показан на сайте. Если его там нет, не нажимайте ничего.",
                     [[(o, f"c:{r['id']}:{o}") for o in options[:2]], [(o, f"c:{r['id']}:{o}") for o in options[2:]]])
        return "handled"

    def _on_callback(self, cb: dict, upd: dict) -> str:
        uid = (cb.get("from") or {}).get("id")
        data = cb.get("data") or ""
        chat = ((cb.get("message") or {}).get("chat") or {}).get("id")
        parts = data.split(":")
        if parts and parts[0] == "n":
            return self._forward(upd, chat)                    # callback приложения; его HMAC и права проверяет backend
        if len(parts) != 3 or parts[0] != "c" or uid is None:
            self.gw.answer_callback(cb.get("id", ""))
            return "ignored"
        _, aid, chosen = parts
        if self.store.one("SELECT 1 AS x FROM login_attempts WHERE id=?", (aid,)) is None:
            return self._forward(upd, chat)                      # попытка не наша: отдаём приложению (оно ответит на нажатие)
        self.gw.answer_callback(cb.get("id", ""))
        with self.store.transaction() as s:
            r = s.one("SELECT * FROM login_attempts WHERE id=?", (aid,))
            if not r or r["status"] != "choose" or r["tg_id"] != uid or r["expires"] < time.time():
                return "handled"
            ok = hmac.compare_digest(chosen, r["code"])
            s.execute("UPDATE login_attempts SET status=? WHERE id=?", ("approved" if ok else "denied", aid))
        self.store.journal(int(uid), "login", "approved" if ok else "denied", "выбор кода в боте")
        if chat is not None:
            self.gw.send(chat, "Вход подтверждён. Вернитесь на сайт." if ok else "Код не совпал. Вход отклонён.")
        return "handled"


class BotRunner(threading.Thread):
    """Long polling. Ошибки сети не роняют сервис."""

    def __init__(self, gw: Gateway, login: LoginService):
        super().__init__(daemon=True, name="telegram-bot")
        self.gw, self.login, self.stop = gw, login, threading.Event()

    def run(self) -> None:
        offset = 0
        while not self.stop.is_set():
            try:
                for upd in self.gw.get_updates(offset):
                    offset = max(offset, upd["update_id"] + 1)
                    self.login.handle_update(upd)
            except Exception:
                self.stop.wait(5)

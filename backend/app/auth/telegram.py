"""Шлюз Telegram (long polling). Бот закрытый: только /start login_<token> и нажатия кнопок выбора кода."""
from __future__ import annotations

import threading
from typing import Protocol

import httpx


class TelegramSendError(RuntimeError):
    def __init__(self, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class Gateway(Protocol):
    def send(self, chat_id: int, text: str, buttons: list[list[tuple[str, str]]] | None = None) -> int | None: ...
    def edit(self, chat_id: int, message_id: int, text: str, buttons: list[list[tuple[str, str]]] | None = None) -> None: ...
    def get_updates(self, offset: int, timeout: int = 25) -> list[dict]: ...
    def answer_callback(self, callback_id: str, text: str | None = None) -> None: ...


class HttpGateway:
    def __init__(self, token: str):
        self.base, self.c = f"https://api.telegram.org/bot{token}", httpx.Client(timeout=40)

    def _call(self, method: str, payload: dict) -> dict:
        try:
            r = self.c.post(f"{self.base}/{method}", json=payload)
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise TelegramSendError("неоднозначная ошибка Telegram") from e
        if not r.is_success or not data.get("ok"):
            params = data.get("parameters") or {}
            retry_after = params.get("retry_after") if r.status_code == 429 else None
            raise TelegramSendError(str(data.get("description") or f"HTTP {r.status_code}")[:200], retry_after)
        return data

    @staticmethod
    def _markup(buttons) -> dict:
        return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in buttons or []]}

    def send(self, chat_id, text, buttons=None):
        payload: dict = {"chat_id": chat_id, "text": text}
        if buttons:
            payload["reply_markup"] = self._markup(buttons)
        data = self._call("sendMessage", payload)
        mid = (data.get("result") or {}).get("message_id")
        return int(mid) if mid is not None else None

    def edit(self, chat_id, message_id, text, buttons=None):
        """Меняет текст сообщения; пустые кнопки убирают клавиатуру. «Не изменено» — не ошибка."""
        try:
            self._call("editMessageText", {"chat_id": chat_id, "message_id": message_id, "text": text, "reply_markup": self._markup(buttons)})
        except TelegramSendError as e:
            if "not modified" not in str(e).lower():
                raise

    def get_updates(self, offset, timeout=25):
        r = self.c.get(f"{self.base}/getUpdates", params={"offset": offset, "timeout": timeout, "allowed_updates": '["message","callback_query"]'})
        r.raise_for_status()
        return r.json().get("result", [])

    def answer_callback(self, callback_id, text=None):
        payload: dict = {"callback_query_id": callback_id}
        if text:
            payload["text"] = text[:190]
        self.c.post(f"{self.base}/answerCallbackQuery", json=payload)


class FakeGateway:
    def __init__(self):
        self.sent: list[dict] = []
        self.edits: list[dict] = []
        self.answers: list[dict] = []

    def send(self, chat_id, text, buttons=None):
        self.sent.append({"chat_id": chat_id, "text": text, "buttons": buttons})
        return len(self.sent)

    def edit(self, chat_id, message_id, text, buttons=None):
        self.edits.append({"chat_id": chat_id, "message_id": message_id, "text": text, "buttons": buttons})

    def get_updates(self, offset, timeout=25): return []

    def answer_callback(self, callback_id, text=None):
        self.answers.append({"id": callback_id, "text": text})


class BotRunner(threading.Thread):
    def __init__(self, gw: Gateway, handle):
        super().__init__(daemon=True, name="telegram-bot")
        self.gw, self.handle, self.stop = gw, handle, threading.Event()

    def run(self) -> None:
        offset = 0
        while not self.stop.is_set():
            try:
                for upd in self.gw.get_updates(offset):
                    offset = max(offset, upd["update_id"] + 1)
                    self.handle(upd)
            except Exception:
                self.stop.wait(5)

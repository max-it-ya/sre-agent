"""Шифрование секретов коннекторов (SECRETS_ENCRYPTION_KEY). Значения write-only: наружу уходит только маска."""
from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken


class SecretError(RuntimeError):
    pass


class SecretBox:
    def __init__(self, key: str):
        if len(key or "") < 16:
            raise SecretError("SECRETS_ENCRYPTION_KEY не задан или короче 16 символов: секреты коннекторов сохранить нельзя")
        self.f = Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()))

    def encrypt(self, value: str) -> str:
        return self.f.encrypt(value.encode()).decode()

    def decrypt(self, token: str) -> str:
        try:
            return self.f.decrypt(token.encode()).decode()
        except InvalidToken:
            raise SecretError("секрет не расшифровать: ключ SECRETS_ENCRYPTION_KEY изменился") from None


def mask(value: str) -> str:
    """Начало значения для узнавания (не короче 12 символов — первые 4), остальное скрыто."""
    return f"{value[:4]}…" if len(value) >= 12 else "задан"

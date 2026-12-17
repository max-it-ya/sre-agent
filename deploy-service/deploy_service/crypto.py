"""Шифрование значений, которые ждут подтверждения (значения env, токены). Ключ выводится из DEPLOY_SECRET_KEY."""
from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken


class Vault:
    def __init__(self, secret_key: str):
        key = base64.urlsafe_b64encode(hashlib.sha256(b"vault:" + secret_key.encode()).digest())
        self._f = Fernet(key)

    def seal(self, value: str) -> str:
        return self._f.encrypt(value.encode()).decode()

    def open(self, sealed: str) -> str:
        try:
            return self._f.decrypt(sealed.encode()).decode()
        except InvalidToken as e:  # pragma: no cover
            raise ValueError("не удалось расшифровать значение") from e

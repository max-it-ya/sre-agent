"""Токен подтверждения: HMAC-подпись, срок жизни, привязка к заявке, действию и цели. Без БД: проверяется и в host_executor."""
from __future__ import annotations

import hashlib
import hmac
import time


class TokenError(Exception):
    pass


def _mac(secret: str, rid: str, action: str, target: str, exp: int) -> str:
    return hmac.new(secret.encode(), f"{rid}|{action}|{target}|{exp}".encode(), hashlib.sha256).hexdigest()


def make(secret: str, rid: str, action: str, target: str, ttl: int, now: float | None = None) -> str:
    exp = int((now if now is not None else time.time()) + ttl)
    return f"{rid}.{exp}.{_mac(secret, rid, action, target, exp)}"


def parse(token: str) -> tuple[str, int, str]:
    try:
        rid, exp, mac = token.split(".")
        return rid, int(exp), mac
    except (ValueError, AttributeError):
        raise TokenError("токен подтверждения невалиден") from None


def verify(secret: str, token: str, action: str, target: str, now: float | None = None) -> str:
    """Возвращает id заявки или поднимает TokenError."""
    if len(secret) < 32:
        raise TokenError("секрет подтверждения не настроен")
    rid, exp, mac = parse(token)
    if not hmac.compare_digest(mac, _mac(secret, rid, action, target, exp)):
        raise TokenError("токен подтверждения невалиден")
    if exp < (now if now is not None else time.time()):
        raise TokenError("токен подтверждения просрочен")
    return rid

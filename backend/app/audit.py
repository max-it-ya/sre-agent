"""Журнал: вызовы агентов и инструментов, ошибки, токены, время. Секреты маскируются до записи."""
from __future__ import annotations

import re
from typing import Any

import sqlalchemy as sa

from .db import audit_log

_SECRET_KEY = re.compile(r"(?i)(key|token|secret|passw|authorization|credential)")
_SCHEME = re.compile(r"(?i)\b(bearer|api-key|basic)\s+([A-Za-z0-9._~+/=-]{6,})")
_INLINE = re.compile(r"(?i)\b(api[_-]?key|token|secret|password|passwd|authorization|bearer)\b(\s*[=:]\s*|\s+)([^\s,;\"']{4,})")


def scrub(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: ("***" if _SECRET_KEY.search(str(k)) and not isinstance(v, (dict, list)) else scrub(v)) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [scrub(x) for x in obj]
    if isinstance(obj, str):
        obj = _SCHEME.sub(lambda m: f"{m.group(1)} ***", obj)
        return _INLINE.sub(lambda m: f"{m.group(1)}{m.group(2)}***", obj)[:4000]
    return obj


class Audit:
    def __init__(self, engine: sa.Engine):
        self.engine = engine

    def log(self, kind: str, name: str, status: str = "ok", *, actor: int | None = None, request_id: str | None = None,
            duration_ms: int | None = None, tokens_in: int | None = None, tokens_out: int | None = None,
            cost: float | None = None, detail: Any = None) -> None:
        try:
            with self.engine.begin() as c:
                c.execute(sa.insert(audit_log).values(kind=kind, name=name, status=status, actor=actor, request_id=request_id,
                          duration_ms=duration_ms, tokens_in=tokens_in, tokens_out=tokens_out, cost=cost, detail=scrub(detail)))
        except sa.exc.SQLAlchemyError:
            pass  # журнал не должен ронять основной поток

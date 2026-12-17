"""Память между чатами в Postgres. Запись, правка и удаление идут только через подтверждение (confirm.py)."""
from __future__ import annotations

import sqlalchemy as sa

from .db import memory as M
from .sanitizer import detect_injection, sanitize_text

KINDS = ("fact", "incident", "decision")
MAX_TEXT = 500
DEFAULT_TTL_DAYS = 30

# Один и тот же момент истечения для списка, заявки и промпта. NULL — бессрочно.
_EXPIRES = M.c.updated_at + sa.literal_column("INTERVAL '24 hours'", type_=sa.Interval()) * M.c.ttl_days
_STALE = sa.and_(M.c.ttl_days.is_not(None), _EXPIRES <= sa.func.now())


class MemoryError_(Exception):
    pass


def check_text(text: str) -> str:
    """Текст записи: без скрытых символов, без тегов, без похожих на инструкции формулировок (вредная запись не пройдёт)."""
    t = sanitize_text(text, max_line=MAX_TEXT, max_total=MAX_TEXT).strip()
    if not t:
        raise MemoryError_("пустая запись")
    flags = detect_injection(text)
    if flags:
        raise MemoryError_("запись похожа на инструкцию для агента и не принята: " + ", ".join(flags))
    return t


def check_ttl(days: int | None) -> int | None:
    if days is not None and (type(days) is not int or not 1 <= days <= 365):
        raise MemoryError_("Срок должен быть целым числом от 1 до 365 дней или бессрочным")
    return days


def _visible(user_id: int):
    return sa.or_(M.c.scope == "shared", M.c.owner == user_id)


def list_memory(engine: sa.Engine, user_id: int, role: str) -> list[dict]:
    if role == "guest":
        return []
    q = sa.select(M, _EXPIRES.label("expires_at"), _STALE.label("stale")).where(_visible(user_id))
    with engine.connect() as c:
        return [dict(r) for r in c.execute(q.order_by(M.c.updated_at.desc(), M.c.id.desc())).mappings()]


def for_chat(engine: sa.Engine, user_id: int, limit: int) -> list[dict]:
    q = (sa.select(M.c.scope, M.c.kind, M.c.text).where(_visible(user_id), ~_STALE)
         .order_by(M.c.updated_at.desc(), M.c.id.desc()).limit(limit))
    with engine.connect() as c:
        return [dict(r) for r in c.execute(q).mappings()]


def prepare_change(engine: sa.Engine, user_id: int, params: dict) -> dict:
    """Привязываем заявку к видимой версии до отправки на подтверждение."""
    q = sa.select(M, _STALE.label("stale")).where(_visible(user_id), M.c.id == params["id"], M.c.scope == params["scope"])
    with engine.connect() as c:
        row = c.execute(q).mappings().first()
    if not row:
        raise MemoryError_("запись не найдена")
    version = params.get("version", row["version"])
    if type(version) is not int or version != row["version"]:
        raise MemoryError_("Запись изменилась. Проверьте новую версию")
    if params["op"] == "renew":
        if not row["stale"]:
            raise MemoryError_("Срок записи ещё не истёк")
        params = {**params, "text": row["text"], "ttl_days": row["ttl_days"]}
    elif params["op"] == "edit":
        params = {**params, "ttl_days": check_ttl(params.get("ttl_days", row["ttl_days"]))}
    return {**params, "version": version}


def apply_write(engine: sa.Engine, params: dict, author: int | None = None) -> str:
    """Исполняет подтверждённое добавление, правку, продление или удаление."""
    op, scope = params.get("op", "add"), params.get("scope", "user")
    with engine.begin() as c:
        if op == "add":
            kind = params.get("kind", "fact")
            if kind not in KINDS:
                raise MemoryError_("тип записи: fact, incident или decision")
            text = check_text(params.get("text", ""))
            c.execute(sa.insert(M).values(scope=scope, owner=params.get("owner") if scope == "user" else None, kind=kind, text=text,
                                          author=author or params.get("owner"), ttl_days=check_ttl(params.get("ttl_days", DEFAULT_TTL_DAYS))))
            return "запись добавлена"
        row = c.execute(sa.select(M, _STALE.label("stale")).where(M.c.id == params.get("id")).with_for_update()).mappings().first()
        if not row or row["scope"] != scope or (scope == "user" and row["owner"] != params.get("owner")):
            raise MemoryError_("запись не найдена")
        if "version" in params and params["version"] != row["version"]:
            raise MemoryError_("Запись изменилась. Проверьте новую версию")
        update = sa.update(M).where(M.c.id == row["id"]).values(version=M.c.version + 1, updated_at=sa.func.now())
        if op == "renew":
            if not row["stale"] or params.get("version") != row["version"]:
                raise MemoryError_("Запись уже актуальна или изменилась")
            check_text(row["text"])
            c.execute(update)
            return "срок записи продлён"
        if op == "edit":
            c.execute(update.values(text=check_text(params.get("text", "")), ttl_days=check_ttl(params.get("ttl_days", row["ttl_days"]))))
            return "запись изменена"
        if op == "delete":
            c.execute(sa.delete(M).where(M.c.id == row["id"]))
            return "запись удалена"
    raise MemoryError_("неизвестная операция")

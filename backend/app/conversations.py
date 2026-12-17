"""Управление чатами: список с поиском, переименование, закрепление, архив, корзина на 30 дней.

Это личные действия владельца и подтверждений не требуют. Расход токенов после окончательного удаления сохраняется в самом
диалоге (purged_*), поэтому статистика не «худеет». Админ читает чужие чаты только через аудит (запись в журнал)."""
from __future__ import annotations

import sqlalchemy as sa

from .db import conversations as CV, messages as M

TRASH_DAYS = 30


class ConvError(ValueError):
    pass


def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def purge_expired(e: sa.Engine) -> int:
    """Окончательно удаляет сообщения диалогов, пролежавших в корзине больше TRASH_DAYS; расход переносится в диалог."""
    with e.begin() as c:
        ids = [r[0] for r in c.execute(sa.select(CV.c.id).where(CV.c.purged.is_(False), CV.c.deleted_at < sa.func.now() - sa.text(f"interval '{TRASH_DAYS} days'")))]
        for cid in ids:
            _purge(c, cid)
        return len(ids)


def _purge(c: sa.Connection, cid: str) -> None:
    tot = c.execute(sa.select(sa.func.coalesce(sa.func.sum(M.c.cost), 0), sa.func.coalesce(sa.func.sum(M.c.tokens_in + sa.func.coalesce(M.c.tokens_out, 0)), 0))
                    .where(M.c.conversation_id == cid)).one()
    c.execute(sa.delete(M).where(M.c.conversation_id == cid))
    c.execute(sa.update(CV).where(CV.c.id == cid).values(purged=True, deleted_at=sa.func.coalesce(CV.c.deleted_at, sa.func.now()),
                                                          purged_cost=CV.c.purged_cost + tot[0], purged_tokens=CV.c.purged_tokens + int(tot[1])))


def list_for(e: sa.Engine, owner: int, state: str = "active", q: str = "", limit: int = 100) -> list[dict]:
    purge_expired(e)
    cond = [CV.c.owner == owner, CV.c.purged.is_(False), CV.c.incident_id.is_(None)]     # чаты инцидентов открываются из инцидента (ADR-039)
    if state == "trash":
        cond.append(CV.c.deleted_at.is_not(None))
    else:
        cond += [CV.c.deleted_at.is_(None), CV.c.archived.is_(state == "archived")]
    q = q.strip()[:100]
    if q:
        has_msg = sa.exists().where(M.c.conversation_id == CV.c.id, M.c.content.ilike(_like(q), escape="\\"))
        cond.append(sa.or_(CV.c.title.ilike(_like(q), escape="\\"), has_msg))
    with e.connect() as c:
        rows = c.execute(sa.select(CV.c.id, CV.c.title, CV.c.pinned, CV.c.archived, CV.c.deleted_at, CV.c.created_at, CV.c.updated_at)
                         .where(*cond).order_by(CV.c.pinned.desc(), CV.c.updated_at.desc()).limit(limit)).mappings().all()
    return [dict(r) for r in rows]


def _own(c: sa.Connection, cid: str, owner: int):
    r = c.execute(sa.select(CV).where(CV.c.id == cid, CV.c.owner == owner, CV.c.purged.is_(False), CV.c.incident_id.is_(None)).with_for_update()).mappings().first()
    if not r:
        raise ConvError("диалог не найден")
    return r


def update(e: sa.Engine, cid: str, owner: int, *, title: str | None = None, pinned: bool | None = None, archived: bool | None = None) -> None:
    vals: dict = {}
    if title is not None:
        title = " ".join(title.split())[:80]
        if not title:
            raise ConvError("название не может быть пустым")
        vals["title"] = title
    if pinned is not None:
        vals["pinned"] = bool(pinned)
    if archived is not None:
        vals["archived"] = bool(archived)
        if archived:
            vals["pinned"] = False
    if not vals:
        raise ConvError("нечего менять")
    with e.begin() as c:
        r = _own(c, cid, owner)
        if r["deleted_at"] is not None:
            raise ConvError("диалог в корзине: сначала восстановите")
        c.execute(sa.update(CV).where(CV.c.id == cid).values(**vals))


def trash(e: sa.Engine, cid: str, owner: int) -> None:
    with e.begin() as c:
        _own(c, cid, owner)
        c.execute(sa.update(CV).where(CV.c.id == cid).values(deleted_at=sa.func.now(), pinned=False))


def restore(e: sa.Engine, cid: str, owner: int) -> None:
    with e.begin() as c:
        r = _own(c, cid, owner)
        if r["deleted_at"] is None:
            raise ConvError("диалог не в корзине")
        c.execute(sa.update(CV).where(CV.c.id == cid).values(deleted_at=None))


def delete_forever(e: sa.Engine, cid: str, owner: int) -> None:
    with e.begin() as c:
        r = _own(c, cid, owner)
        if r["deleted_at"] is None:
            raise ConvError("сначала переместите диалог в корзину")
        _purge(c, cid)


def clear_archive(e: sa.Engine, owner: int) -> int:
    with e.begin() as c:
        return c.execute(sa.update(CV).where(CV.c.owner == owner, CV.c.archived.is_(True), CV.c.deleted_at.is_(None))
                         .values(deleted_at=sa.func.now(), archived=False)).rowcount


def empty_trash(e: sa.Engine, owner: int) -> int:
    with e.begin() as c:
        ids = [r[0] for r in c.execute(sa.select(CV.c.id).where(CV.c.owner == owner, CV.c.deleted_at.is_not(None), CV.c.purged.is_(False)))]
        for cid in ids:
            _purge(c, cid)
        return len(ids)


def audit_list(e: sa.Engine, limit: int = 100) -> list[dict]:
    """Для админа в режиме аудита: чужие диалоги (без удалённых окончательно)."""
    with e.connect() as c:
        rows = c.execute(sa.text("SELECT v.id, v.title, v.owner, u.name AS owner_name, v.updated_at, v.deleted_at FROM conversations v LEFT JOIN users u ON u.tg_id = v.owner "
                                 "WHERE v.purged = false ORDER BY v.updated_at DESC LIMIT :l"), {"l": limit}).mappings().all()
    return [dict(r) for r in rows]

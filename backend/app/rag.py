"""RAG: индекс в Postgres (pgvector). Ответ всегда со ссылкой на документ и страницу; нет данных — честное «в базе знаний этого нет»."""
from __future__ import annotations

import re
from typing import Any

import sqlalchemy as sa

from .db import rag_chunks as C, rag_documents as D, rag_files as F, rag_pages as PG
from .sanitizer import detect_injection, strip_hidden

CHUNK = 900
OVERLAP = 120
PAGE_CHARS = 2500          # для markdown без нумерации страниц: «виртуальная» страница
NO_DATA = "в базе знаний этого нет"


def split_pages(text: str) -> list[tuple[int, str, str]]:
    """Возвращает [(страница, раздел, текст)]. Явные границы страниц: строка '---page---'; иначе виртуальные страницы."""
    if "---page---" in text:
        raw = [p for p in text.split("---page---")]
    else:
        raw, cur = [], ""
        for para in text.split("\n\n"):
            if len(cur) + len(para) > PAGE_CHARS and cur:
                raw.append(cur)
                cur = ""
            cur += para + "\n\n"
        raw.append(cur)
    out, section = [], ""
    for i, page in enumerate(raw, 1):
        for m in re.finditer(r"^#{1,4}\s+(.+)$", page, re.M):
            section = m.group(1).strip()[:120]
        if page.strip():
            out.append((i, section, page.strip()))
    return out


def locate(page: str, chunk: str) -> tuple[int | None, int | None]:
    """Позиция фрагмента в тексте страницы (индексация сжимала пробелы, поэтому ищем по словам). Нет совпадения — (None, None)."""
    words = chunk.split()
    if not words or not page:
        return None, None
    m = re.search(r"\s+".join(re.escape(w) for w in words), page)
    return (m.start(), m.end()) if m else (None, None)


def chunks(text: str) -> list[str]:
    text, res, i = re.sub(r"[ \t]+", " ", text), [], 0
    while i < len(text):
        res.append(text[i:i + CHUNK].strip())
        i += CHUNK - OVERLAP
    return [r for r in res if len(r) > 20]


def default_category(source: str, builtin: bool, title: str = "") -> str:
    """Раздел документа по происхождению: влияет только на группировку в списке."""
    if source.startswith("incident/"):
        return "Отчёты инцидентов"
    if builtin and ("postmortem" in source.lower() or "постмортем" in title.lower()):
        return "Постмортемы"
    return "Ранбуки" if builtin else "Загруженные"


def default_tags(filename: str, source: str, builtin: bool) -> list[str]:
    tags = []
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext in ("md", "txt", "pdf"):
        tags.append(ext)
    if builtin:
        tags.append("встроенный")
    if source.startswith("incident/"):
        tags.append("инцидент")
    return tags


def clean_tags(tags) -> list[str]:
    """До 8 коротких плашек без повторов."""
    out: list[str] = []
    for x in tags if isinstance(tags, list) else []:
        s = " ".join(str(x).split())[:24]
        if s and s.lower() not in {o.lower() for o in out}:
            out.append(s)
    return out[:8]


class Rag:
    def __init__(self, engine: sa.Engine, embedder, min_score: float = 0.3):
        self.e, self.emb, self.min_score = engine, embedder, min_score

    def ingest(self, title: str, source: str, text: str, *, filename: str = "", uploaded_by: int | None = None, content: bytes | None = None,
               mime: str = "", builtin: bool = False, category: str = "", tags: list[str] | None = None) -> int:
        text = strip_hidden(text)
        pages = split_pages(text)
        items = [(p, sec, c) for p, sec, body in pages for c in chunks(body)]
        vecs: list[list[float]] = []
        for i in range(0, len(items), 32):
            vecs += self.emb.embed([c for _, _, c in items[i:i + 32]], kind="passage")
        flags = [] if builtin else detect_injection(text)
        with self.e.begin() as conn:
            conn.execute(sa.delete(D).where(D.c.title == title))
            doc = conn.execute(sa.insert(D).values(title=title, source=source, pages=len(pages), filename=filename, uploaded_by=uploaded_by,
                                                   flagged=bool(flags), flags=flags, builtin=builtin,
                                                   size=len(content) if content is not None else len(text.encode()),
                                                   category=category or default_category(source, builtin, title),
                                                   tags=clean_tags(tags) if tags is not None else default_tags(filename, source, builtin)).returning(D.c.id)).scalar()
            if pages:
                conn.execute(sa.insert(PG), [{"doc_id": doc, "page": p, "section": s, "text": body} for p, s, body in pages])
            if items:
                conn.execute(sa.insert(C), [{"doc_id": doc, "page": p, "section": s, "text": c, "embedding": v} for (p, s, c), v in zip(items, vecs)])
            if content is not None:
                conn.execute(sa.insert(F).values(doc_id=doc, filename=filename, mime=mime, content=content))
        return len(items)

    @staticmethod
    def _norm(text: str) -> str:
        return " ".join(text.split())

    def _norm_input(self, text: str) -> str:
        """Текст нового документа так, как он хранится: по страницам, без служебных разделителей."""
        return self._norm(" ".join(body for _p, _s, body in split_pages(strip_hidden(text or ""))))

    def _texts(self) -> list[tuple[int, str, str]]:
        """(id, название, нормализованный текст) каждого документа: страницы склеены по порядку."""
        with self.e.connect() as conn:
            docs = conn.execute(sa.select(D.c.id, D.c.title).order_by(D.c.id)).all()
            pages = conn.execute(sa.select(PG.c.doc_id, PG.c.text).order_by(PG.c.doc_id, PG.c.page)).all()
        by: dict[int, list[str]] = {}
        for did, t in pages:
            by.setdefault(did, []).append(t)
        return [(did, title, self._norm(" ".join(by.get(did, [])))) for did, title in docs]

    def find_duplicate(self, text: str, title: str = "") -> str | None:
        """Название уже загруженного документа с таким же текстом (пробелы не важны); документ с тем же названием заменяется и дублем не считается."""
        want = self._norm_input(text)
        if not want:
            return None
        for _id, t, body in self._texts():
            if t != title and body == want:
                return t
        return None

    def duplicates(self) -> list[dict]:
        """Лишние копии: из группы одинаковых по тексту остаётся документ с меньшим id."""
        seen: dict[str, int] = {}
        out = []
        for did, title, body in self._texts():
            if not body:
                continue
            if body in seen:
                out.append({"id": did, "title": title, "same_as": seen[body]})
            else:
                seen[body] = did
        return out

    def delete(self, doc_id: int) -> bool:
        with self.e.begin() as conn:
            return bool(conn.execute(sa.delete(D).where(D.c.id == doc_id)).rowcount)

    def list_docs(self) -> list[dict]:
        with self.e.connect() as conn:
            rows = conn.execute(sa.select(D).order_by(D.c.title)).mappings().all()
        return [{k: r[k] for k in ("id", "title", "source", "pages", "filename", "uploaded_by", "uploaded_at", "flagged", "flags", "builtin", "size", "category", "tags")} for r in rows]

    def get_doc(self, doc_id: int) -> dict | None:
        with self.e.connect() as conn:
            d = conn.execute(sa.select(D).where(D.c.id == doc_id)).mappings().first()
            if not d:
                return None
            outline = conn.execute(sa.select(PG.c.page, PG.c.section).where(PG.c.doc_id == doc_id).order_by(PG.c.page)).mappings().all()
            has_file = conn.execute(sa.select(F.c.doc_id).where(F.c.doc_id == doc_id)).first() is not None
        return {**{k: d[k] for k in ("id", "title", "source", "pages", "filename", "uploaded_at", "flagged", "flags", "builtin", "size", "category", "tags")},
                "outline": [dict(r) for r in outline], "has_file": has_file}

    def get_page(self, doc_id: int, page: int) -> dict | None:
        with self.e.connect() as conn:
            r = conn.execute(sa.select(PG.c.page, PG.c.section, PG.c.text).where(PG.c.doc_id == doc_id, PG.c.page == page)).mappings().first()
        return dict(r) if r else None

    def get_chunk(self, doc_id: int, chunk_id: int) -> dict | None:
        """Фрагмент, на который сослался ответ, и текст его страницы с границами фрагмента для подсветки."""
        with self.e.connect() as conn:
            c = conn.execute(sa.select(C.c.id, C.c.page, C.c.section, C.c.text).where(C.c.id == chunk_id, C.c.doc_id == doc_id)).mappings().first()
            if not c:
                return None
            d = conn.execute(sa.select(D.c.title).where(D.c.id == doc_id)).scalar()
            pg = conn.execute(sa.select(PG.c.text).where(PG.c.doc_id == doc_id, PG.c.page == c["page"])).scalar() or ""
        start, end = locate(pg, c["text"])
        return {"id": c["id"], "doc_id": doc_id, "document": d, "page": c["page"], "section": c["section"], "chunk": c["text"],
                "page_text": pg, "start": start, "end": end}

    def update_meta(self, doc_id: int, category: str | None, tags) -> bool:
        vals = {}
        if category is not None:
            vals["category"] = " ".join(category.split())[:60]
        if tags is not None:
            vals["tags"] = clean_tags(tags)
        if not vals:
            return False
        with self.e.begin() as conn:
            return conn.execute(sa.update(D).where(D.c.id == doc_id).values(**vals)).rowcount > 0

    def get_file(self, doc_id: int) -> dict | None:
        with self.e.connect() as conn:
            r = conn.execute(sa.select(F.c.filename, F.c.mime, F.c.content).where(F.c.doc_id == doc_id)).mappings().first()
        return dict(r) if r else None

    def search(self, query: str, k: int = 4) -> list[dict[str, Any]]:
        qv = self.emb.embed([query], kind="query")[0]
        dist = C.c.embedding.cosine_distance(qv)
        q = (sa.select(D.c.title.label("document"), D.c.id.label("doc_id"), C.c.id.label("chunk_id"), C.c.page, C.c.section, C.c.text, (1 - dist).label("score"))
             .join(D, D.c.id == C.c.doc_id).order_by(dist).limit(k))
        with self.e.connect() as conn:
            rows = [dict(r) for r in conn.execute(q).mappings()]
        return [r for r in rows if r["score"] >= self.min_score]

    def reindex(self, batch: int = 32) -> dict:
        """Пересчитать эмбеддинги всех кусков (после смены модели). Тексты и страницы не меняются."""
        with self.e.connect() as conn:
            rows = conn.execute(sa.select(C.c.id, C.c.text).order_by(C.c.id)).all()
        done = 0
        for i in range(0, len(rows), batch):
            part = rows[i:i + batch]
            vecs = self.emb.embed([r.text for r in part], kind="passage")
            with self.e.begin() as conn:
                for r, v in zip(part, vecs):
                    conn.execute(sa.update(C).where(C.c.id == r.id).values(embedding=v))
            done += len(part)
        return {"chunks": done}

    def stats(self) -> dict:
        with self.e.connect() as conn:
            return {"documents": conn.execute(sa.select(sa.func.count()).select_from(D)).scalar(),
                    "pages": conn.execute(sa.select(sa.func.coalesce(sa.func.sum(D.c.pages), 0))).scalar(),
                    "chunks": conn.execute(sa.select(sa.func.count()).select_from(C)).scalar(),
                    "unindexed": conn.execute(sa.select(sa.func.count()).select_from(C).where(C.c.embedding.is_(None))).scalar()}

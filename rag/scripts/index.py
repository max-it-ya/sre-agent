"""Сборка индекса RAG: ранбуки и постмортемы из rag/ → Postgres (pgvector).

  DATABASE_URL=... YANDEX_API_KEY=... MODEL_EMBED=... python rag/scripts/index.py
  python rag/scripts/index.py --fake          # офлайн: детерминированные эмбеддинги, без вызова модели (только для проверки)

Книги и руководства из rag/sources.md в репозиторий не коммитятся: положите их текст (с разделителями страниц ---page---)
в каталог rag/books/ (он в .gitignore), и скрипт проиндексирует их вместе с остальным.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]

from app.config import Settings  # noqa: E402
from app.db import make_engine  # noqa: E402
from app.llm.client import FakeLLM, LLMClient  # noqa: E402
from app.rag import Rag  # noqa: E402


def title_of(text: str, path: Path) -> str:
    m = re.search(r"^#\s+(.+)$", text, re.M)
    return (m.group(1).strip() if m else path.stem)[:200]


def collect(dirs: list[Path]) -> list[Path]:
    return sorted(p for d in dirs if d.exists() for p in d.rglob("*.md") if p.name.lower() != "readme.md")


def run(rag: Rag, files: list[Path]) -> dict:
    total = 0
    for f in files:
        text = f.read_text()
        total += rag.ingest(title_of(text, f), str(f.relative_to(ROOT)), text)
    return {"files": len(files), "chunks": total, **rag.stats()}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dirs", nargs="*", default=["rag/runbooks", "rag/postmortems", "rag/books"])
    ap.add_argument("--fake", action="store_true", help="офлайн-эмбеддинги вместо модели")
    a = ap.parse_args()
    cfg = Settings.from_env()
    if not cfg.database_url:
        raise SystemExit("DATABASE_URL не задан")
    emb = FakeLLM() if a.fake else LLMClient(cfg)
    rag = Rag(make_engine(cfg.database_url), emb, cfg.rag_min_score)
    files = collect([ROOT / d for d in a.dirs])
    print(run(rag, files))
    st = rag.stats()
    if st["documents"] < 10 or st["pages"] < 50:
        print(f"ВНИМАНИЕ: в базе {st['documents']} документов и {st['pages']} страниц; цель MVP: не меньше 10 и 50 (см. rag/sources.md)", file=sys.stderr)


if __name__ == "__main__":
    main()

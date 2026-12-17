"""Документы базы знаний: разбор загруженных файлов (.md, .txt, .pdf) в текст с границами страниц.

Содержимое — недоверенные данные: скрытые символы вырезаются, подозрительные формулировки помечаются (не блокируются),
в промпт текст попадает только через sanitizer (rag → wrap_data)."""
from __future__ import annotations

import io
import re
from pathlib import Path

from .sanitizer import detect_injection, strip_hidden

MAX_BYTES = 20 * 1024 * 1024
MAX_PAGES = 600
ALLOWED = {".md": "text/markdown", ".txt": "text/plain", ".pdf": "application/pdf"}
PAGE_SEP = "\n---page---\n"


class DocError(ValueError):
    pass


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise DocError("не удалось прочитать текст: нужна кодировка UTF-8 или Windows-1251")


def _pdf_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise DocError("PDF защищён паролем")
        if len(reader.pages) > MAX_PAGES:
            raise DocError(f"в PDF больше {MAX_PAGES} страниц")
        pages = [(p.extract_text() or "").strip() for p in reader.pages]
    except DocError:
        raise
    except Exception as e:                                  # битый файл: понятный текст вместо трассировки
        raise DocError(f"PDF не читается ({type(e).__name__})") from None
    if not any(pages):
        raise DocError("в PDF нет текстового слоя (скан): распознавание не поддерживается")
    return PAGE_SEP.join(pages)


def parse(filename: str, data: bytes) -> dict:
    """Возвращает {title, text, mime, flags}. Бросает DocError с понятным текстом."""
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED:
        raise DocError("допустимы файлы .md, .txt и .pdf")
    if not data:
        raise DocError("файл пустой")
    if len(data) > MAX_BYTES:
        raise DocError("файл больше 20 МБ")
    if ext == ".pdf" and not data.startswith(b"%PDF"):
        raise DocError("файл не похож на PDF")
    text = strip_hidden(_pdf_text(data) if ext == ".pdf" else _decode(data))
    if not text.strip():
        raise DocError("в файле нет текста")
    m = re.search(r"^#\s+(.+)$", text, re.M) if ext != ".pdf" else None
    title = (m.group(1).strip() if m else Path(filename).stem)[:200]
    return {"title": title, "text": text, "mime": ALLOWED[ext], "flags": detect_injection(text)}

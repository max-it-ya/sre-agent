"""Автоматические метки источников: под абзацами и пунктами ответа, опирающимися на найденные фрагменты, ставится `[#<chunk_id>]`.

Модель метки не ставит (а если поставила — они остаются): совпадение определяется по общим словам абзаца и фрагмента.
Интерфейс превращает метку в плашку источника."""
from __future__ import annotations

import re

_WORD = re.compile(r"[a-zа-яё0-9_]{4,}", re.I)
_SKIP = re.compile(r"^\s*(```|#{1,6}\s|\||>|[-*_]{3,}\s*$)")
_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
MIN_SHARED, MIN_SHARE = 3, 0.3                     # не меньше трёх общих основ и 30% основ абзаца
MAX_PER_BLOCK = 2


def stems(text: str) -> set[str]:
    """Основы слов: первые 5 букв (грубо снимает окончания русских слов), слова короче 4 символов отбрасываются."""
    return {w.lower()[:5] for w in _WORD.findall(text or "")}


def annotate(content: str, texts: dict[int, str]) -> str:
    """Дописывает метки к блокам ответа. `texts` — id фрагмента → его текст."""
    if not content or not texts:
        return content
    chunks = {cid: stems(t) for cid, t in texts.items() if t}
    out, block, fence = [], [], False

    def flush() -> None:
        if not block:
            return
        body = " ".join(block)
        if "[#" not in body:
            mine = stems(re.sub(r"\[[^\]]*\]\([^)]*\)|`", " ", body))
            scored = []
            for cid, st in chunks.items():
                shared = len(mine & st)
                if mine and shared >= MIN_SHARED and shared / len(mine) >= MIN_SHARE:
                    scored.append((shared / len(mine), cid))
            if scored:
                scored.sort(reverse=True)
                block[-1] = block[-1].rstrip() + "".join(f" [#{cid}]" for _, cid in scored[:MAX_PER_BLOCK])
        out.extend(block)
        block.clear()

    for line in content.split("\n"):
        if line.strip().startswith("```"):
            flush(); fence = not fence; out.append(line); continue
        if fence or not line.strip() or _SKIP.match(line):
            flush(); out.append(line); continue
        if _ITEM.match(line):
            flush()
        block.append(line)
    flush()
    return "\n".join(out)

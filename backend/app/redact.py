"""Маскирование секретов в тексте и структурах перед сохранением и показом (ADR-037, п. 6).

Не заменяет `sanitizer.py`: тот защищает модель от недоверенных данных, этот — людей и журнал от утечки значений.
Маска грубая и осознанно перестраховывается: лучше скрыть лишнее, чем показать ключ.
"""
from __future__ import annotations

import re
from typing import Any

MASK = "***"

_NAME = r"(?:pass(?:word|wd)?|pwd|secret|token|api[_-]?key|apikey|access[_-]?key|private[_-]?key|auth(?:orization)?|credential|cookie|session|salt|jwt|(?<![a-z])key(?![a-z]))"
_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S), MASK),
    (re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 " + MASK),
    (re.compile(r"(?i)(://[^/\s:@]+:)[^@\s/]+(@)"), r"\1" + MASK + r"\2"),
    (re.compile(r'(?i)(["\']?[\w.-]*' + _NAME + r'[\w.-]*["\']?\s*[:=]\s*)(?:"[^"]*"|\'[^\']*\'|[^\s,;&"\'}]+)'), r"\1" + MASK),
    (re.compile(r"(?i)(--(?:[\w-]*" + _NAME + r"[\w-]*)[ =])\S+"), r"\1" + MASK),
    (re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b"), MASK),                       # токен Telegram-бота
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"), MASK),
    (re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"), MASK),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"), MASK),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]*"), MASK),     # JWT
]
_KEY = re.compile(r"(?i)" + _NAME)


def mask(text: Any) -> str:
    s = text if isinstance(text, str) else str(text)
    for rx, repl in _PATTERNS:
        s = rx.sub(repl, s)
    return s


def mask_obj(obj: Any, depth: int = 0) -> Any:
    """Маскирует строки внутри словарей и списков; значения по «секретным» ключам скрываются целиком."""
    if depth > 8:
        return MASK
    if isinstance(obj, dict):
        return {k: (MASK if isinstance(k, str) and _KEY.search(k) and not isinstance(v, (dict, list)) else mask_obj(v, depth + 1))
                for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [mask_obj(v, depth + 1) for v in obj]
    return mask(obj) if isinstance(obj, str) else obj


def preview(obj: Any, limit: int = 500) -> str:
    """Короткая безопасная строка для трассы: структура → текст, маска, обрезка."""
    import json
    try:
        text = obj if isinstance(obj, str) else json.dumps(mask_obj(obj), ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(obj)
    text = mask(text)
    return text if len(text) <= limit else text[:limit] + "…"

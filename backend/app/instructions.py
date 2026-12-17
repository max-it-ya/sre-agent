"""Инструкции агентов (ADR-032): умолчания в коде, правки — в «Настройках» (runtime_settings.instructions).

Правится только «роль и стиль» агента. Блок о недоверенных данных (`SYSTEM_RULES`) и обёртка `<data>` добавляются кодом
к любой инструкции и из настроек не меняются (инварианты 1 и 6)."""
from __future__ import annotations

MAX_LEN = 4000

TITLES = {
    "chat": "Чат: агент с инструментами",
    "investigator": "Следователь: гипотезы о причине сбоя",
    "verifier": "Проверяющий: критика гипотез",
    "summarizer": "Следователь: сводка наблюдений",
    "rules_collector": "Сборщик правил наблюдения",
    "incident_chat": "Чат инцидента и автор правил",
}


def defaults() -> dict[str, str]:
    from .agents import orchestrator as o
    from . import chat as c, incidents as i
    return {"chat": c.CHAT_SYSTEM, "investigator": o.INVESTIGATOR, "verifier": o.VERIFIER, "summarizer": o.SUMMARIZER,
            "rules_collector": i.COLLECTOR, "incident_chat": i.CHAT_SYSTEM}


def get(cfg, key: str, default: str) -> str:
    """Правка из настроек или умолчание. Пустая строка в настройках — «умолчание»."""
    v = (getattr(cfg, "instructions", None) or {}).get(key)
    return v if isinstance(v, str) and v.strip() else default

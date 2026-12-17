"""Подготовка черновика постмортема и ограниченная очистка перед RAG (T-30)."""
from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable


_SECRET_VALUE = re.compile(
    r"(?i)((?:[A-Za-z0-9]+[_-])*(?:api[_-]?key|access[_-]?key|client[_-]?secret|secret[_-]?key|private[_-]?key|ssh[_-]?key|"
    r"secret|password|passwd|pass|token|credential|authorization|cookie|session)(?:[_-]?(?:id|value))?\b"
    r"[\"']?\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
_AUTH = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{8,}")
_URL_CREDENTIAL = re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://)[^/@\s:]+:[^/@\s]+@")
_PEM = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----[\s\S]*?-----END (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")
_EMAIL = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_PHONE = re.compile(r"(?<!\w)(?:\+7|8)[\s().-]*\d[\d\s().-]{8,}\d(?!\w)")
_LABELED_ID = re.compile(r"(?i)(\b(?:user[_-]?id|tg[_-]?id|telegram[_-]?id|личный[_ ]?идентификатор)\b\s*[:=]\s*)\d{5,20}")
_IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
_IPV6 = re.compile(r"(?i)(?<![\w:])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?![\w:])")
_INTERNAL_HOST = re.compile(r"(?i)(?<![\w.-])(?:localhost|[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?)*\.(?:internal|local|lan|svc|cluster\.local))(?![\w.-])")
_LABELED_HOST = re.compile(r"(?i)(\b(?:host(?:name)?|node|server|endpoint|address)\b\s*[:=]\s*)(?:https?://)?[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::\d{1,5})?(?:/[^\s,;]*)?")


def _replace_matches(text: str, pattern: re.Pattern, category: str, replacement: str | Callable[[re.Match], str], findings: list[dict], *, group: int | None = None) -> str:
    def sub(match: re.Match) -> str:
        value_start = match.start(group) if group is not None else match.start()
        line = text.count("\n", 0, value_start) + 1
        findings.append({"category": category, "line": line})
        if group is None:
            return replacement
        return match.group(0)[:value_start - match.start()] + replacement
    return pattern.sub(sub, text)


def redact(text: str) -> tuple[str, list[dict]]:
    """Заменяет распознаваемые значения, возвращает безопасные находки без самих значений."""
    if not isinstance(text, str):
        text = ""
    findings: list[dict] = []
    text = _replace_matches(text, _PEM, "закрытый ключ", "[СКРЫТО: закрытый ключ]", findings)
    text = _replace_matches(text, _URL_CREDENTIAL, "учётные данные в URL", lambda m: f"{m.group(1)}[СКРЫТО: учётные данные]@", findings)
    text = _replace_matches(text, _AUTH, "токен авторизации", lambda_match("токен авторизации"), findings)
    text = _replace_matches(text, _SECRET_VALUE, "значение секрета", "[СКРЫТО: секрет]", findings, group=1)
    text = _replace_matches(text, _LABELED_ID, "персональный идентификатор", "[СКРЫТО: идентификатор]", findings, group=1)
    text = _replace_matches(text, _EMAIL, "адрес электронной почты", "[СКРЫТО: email]", findings)
    text = _replace_matches(text, _PHONE, "номер телефона", "[СКРЫТО: телефон]", findings)
    text = _replace_matches(text, _LABELED_HOST, "внутреннее имя узла", "[СКРЫТО: внутреннее имя]", findings, group=1)

    def private_ip(match: re.Match) -> str:
        raw = match.group(0)
        try:
            addr = ipaddress.ip_address(raw)
        except ValueError:
            return raw
        if addr.is_global:
            return raw
        findings.append({"category": "внутренний IP-адрес", "line": text.count("\n", 0, match.start()) + 1})
        return "[СКРЫТО: внутренний адрес]"

    text = _IPV4.sub(private_ip, text)
    text = _IPV6.sub(private_ip, text)
    text = _replace_matches(text, _INTERNAL_HOST, "внутреннее имя узла", "[СКРЫТО: внутреннее имя]", findings)
    # В интерфейсе оставляем только категорию и номер строки; объединяем повторы.
    unique = {(f["category"], f["line"]) for f in findings}
    return text, [{"category": c, "line": n} for c, n in sorted(unique, key=lambda x: (x[1], x[0]))]


def lambda_match(label: str):
    return lambda match: f"{match.group(1)}[СКРЫТО: {label}]"


def draft(incident: dict, report: dict) -> str:
    """Собирает структуру из фактов отчёта, а недостающие данные оставляет админу."""
    title = str(incident.get("title") or "Инцидент")
    service = str(incident.get("service") or "")
    cause = str(report.get("cause") or "").strip()
    observations = str(report.get("observations") or "").strip()
    plan = report.get("plan") if isinstance(report.get("plan"), list) else []
    plan_lines = "\n".join(f"- {str(item).strip()}" for item in plan if str(item).strip())
    heading_title = title[:140]
    if plan_lines:
        plan_text = "Рекомендованный план агента (выполнение не подтверждено):\n\n" + plan_lines
    else:
        plan_text = "Не указано администратором."
    return (
        f"# Постмортем: {heading_title} (инцидент {incident.get('id', '')})\n\n"
        f"## Краткое описание\nИнцидент: {title}" + (f". Сервис: {service}." if service else ".") + "\n\n"
        "## Влияние\nНе указано администратором.\n\n"
        f"## Причина\n{cause or 'Не установлена по результатам расследования.'}\n\n"
        "## Проверка и свидетельства\nНе указаны администратором.\n\n"
        f"## Наблюдения расследования (проверьте перед публикацией)\n{observations or 'Нет наблюдений в отчёте.'}\n\n"
        "## Исправление\nНе указано администратором.\n\n"
        f"## Профилактика\n{plan_text}\n"
    )

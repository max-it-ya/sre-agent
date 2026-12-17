"""Политика подтверждений. Жёсткие нижние границы зашиты здесь и не ослабляются файлом policy.json.
Файл защищён CODEOWNERS."""
from __future__ import annotations

import json
from pathlib import Path

# действие -> нижняя граница числа подписантов
FLOORS: dict[str, int] = {
    "restart": 1, "restore": 1, "publish": 1, "enable_auto": 1, "role_change": 1, "policy_set": 1,
    "memory_shared": 1, "connector_change": 1, "profile_change": 1,
    "user_access": 1,               # приглашение и отзыв юзера или гостя: подтверждает админ
    "rag_change": 1,                # загрузка/удаление документов: подтверждает админ
    "memory_personal": 1,           # своя память: одно подтверждение владельца
    "incident_rules": 1,            # новые правила наблюдения за здоровьем проекта (ADR-030)
    "chaos_run": 1,                 # запуск поломки стенда агентом-нарушителем (T-33, ADR-029): подтверждает админ
    "publish_report": 1,            # публичный текст причины сбоя на статус-сайте (T-50, ADR-038): подтверждает админ
    "grant_ledger": 1,              # учёт гранта: пополнения, тарифы, сверка (ADR-046, T-71): подтверждает админ
    "grant_unblock": 1,             # снятие блока модели на 24 часа при исчерпанном гранте (ADR-046): одно подтверждение админа
    "shell_exec": 1,                # командная строка агента (ADR-029): каждая команда отдельной заявкой, подтверждает админ
}   # ADR-025: по просьбе владельца везде 1; больше задаётся в «Настройки → Сколько нужно подтверждений» (до 4), ниже 1 нельзя
ACTIONS = tuple(FLOORS)
PERSONAL_ACTIONS = {"memory_personal"}
ADMIN_ONLY = {"user_access", "rag_change", "connector_change", "profile_change", "policy_set", "shell_exec", "chaos_run", "incident_rules", "publish_report", "grant_ledger", "grant_unblock"}   # подписывает только админ
MAX_SIGNERS = 4
SIGNER_ROLES = ("admin", "user")    # гость подписывать не может никогда


def default_policy() -> dict:
    return {"signers": dict(FLOORS), "request_ttl_seconds": 900}


def merge_policy(pol: dict, raw: dict) -> dict:
    """Накладывает значения из raw на pol; всё ниже зашитых границ поднимается до них."""
    for action, n in (raw.get("signers") or {}).items():
        if action in FLOORS and isinstance(n, int) and not isinstance(n, bool):
            pol["signers"][action] = min(max(n, FLOORS[action]), MAX_SIGNERS)
    ttl = raw.get("request_ttl_seconds")
    if isinstance(ttl, int) and not isinstance(ttl, bool) and 60 <= ttl <= 86400:
        pol["request_ttl_seconds"] = ttl
    return pol


def load_policy(path: Path | str) -> dict:
    """Читает policy.json; при любой ошибке — безопасные значения по умолчанию. Значения ниже границ поднимаются до них."""
    pol = default_policy()
    try:
        merge_policy(pol, json.loads(Path(path).read_text()))
    except (OSError, ValueError, AttributeError):
        pass
    return pol


def validate_policy(policy: dict, signer_count: int) -> list[str]:
    """Проверка выполнимости: нельзя ниже границ и нельзя требовать больше подписантов, чем людей с правом подписи."""
    errs: list[str] = []
    s = policy.get("signers")
    if not isinstance(s, dict):
        return ["signers: ожидается объект"]
    for a in ACTIONS:
        n = s.get(a)
        if not isinstance(n, int) or isinstance(n, bool):
            errs.append(f"{a}: нужно целое число")
        elif n < FLOORS[a]:
            errs.append(f"{a}: не ниже {FLOORS[a]} (граница зашита в коде)")
        elif n > MAX_SIGNERS or n > max(signer_count, 1):
            errs.append(f"{a}: подписантов {n}, а людей с правом подписи {signer_count}")
    errs += [f"{k}: неизвестное действие" for k in s if k not in FLOORS]
    return errs


def required_signers(policy: dict, action: str, dev_single: bool = False) -> int:
    if dev_single:
        return 1
    return max(int(policy.get("signers", {}).get(action, FLOORS[action])), FLOORS[action])


def signers_ok(roles: list[str], required: int, personal: bool = False) -> str | None:
    """None, если набор ролей допустим; иначе причина. «админ+админ» и «админ+юзер» можно, «юзер+юзер» нельзя, гость не подписывает.
    При одной подписи действие, кроме личного, подтверждает админ (юзер один не подтвердит, например, перезапуск)."""
    if any(r not in SIGNER_ROLES for r in roles):
        return "гость не может подтверждать действия"
    if roles and "admin" not in roles and len(roles) >= required:
        if required >= 2:
            return "пара «юзер + юзер» запрещена: нужен хотя бы один админ"
        if not personal:
            return "это действие подтверждает админ"
    return None

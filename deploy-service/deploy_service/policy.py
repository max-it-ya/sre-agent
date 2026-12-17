"""Действия сервиса деплоя и правила подтверждения.

По умолчанию (ADR-023) один админ запускает любое действие сам: его нажатие и есть решение человека, выполнение идёт сразу.
Строже можно включить `DEPLOY_CONFIRMATIONS=1` или `2`: тогда нужны подписи других админов (ADR-021), а если админов не хватает, заявка не создаётся."""
from __future__ import annotations

ACTIONS = (
    "backup", "backup_verify", "backup_settings",
    "deploy", "restart", "env_set", "env_delete", "admin_add", "admin_remove", "app_user",
    "freeze", "unfreeze", "update_self", "update_status", "update_edge", "run_tests",
    "stand_deploy", "stand_stop", "stand_restart", "stand_env_set", "stand_env_delete",
)
MIN_CONFIRMATIONS, MAX_CONFIRMATIONS = 0, 2


def confirmations(configured: int) -> int:
    """Сколько подтверждений других админов нужно сверх инициатора (0…2, по умолчанию 0)."""
    return min(max(int(configured), MIN_CONFIRMATIONS), MAX_CONFIRMATIONS)


def required_signatures(action: str, configured: int, admins: int) -> int:
    """Всего подписей, включая инициатора. Исключений для действий нет."""
    return 1 + confirmations(configured)

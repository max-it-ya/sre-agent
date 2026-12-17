"""Настройки, которые админ меняет из веба: политика подтверждений, лимиты, названия чат-моделей.

Изменение — действие policy_set (два подтверждающих). Нижние границы подтверждений зашиты в policy.py и здесь не обходятся.
Каждое применённое состояние пишется в policy_history, поэтому к прежнему можно вернуться (это снова заявка)."""
from __future__ import annotations

import re

import sqlalchemy as sa

from . import autoapprove, instructions as instr
from .config import Settings
from .db import policy_history as PH
from .policy import ACTIONS, FLOORS, default_policy, load_policy, merge_policy, validate_policy

LIMITS = {"guest_daily_tokens": (1000, 1_000_000), "max_investigation_steps": (1, 30), "max_investigation_tokens": (1000, 1_000_000),
          "incident_interval_s": (10, 3600), "incident_threshold": (1, 20), "incident_merge_minutes": (1, 1440),
          "incident_max_investigations": (0, 5), "incident_daily_tokens": (0, 20_000_000),
          "autoapprove_per_hour": (0, 20), "autoapprove_per_day": (0, 200), "free_steps": (1, 50), "chat_continuations": (0, 10), "llm_timeout": (10, 900), "llm_reasoning_tokens": (0, 32000), "llm_max_retries": (0, 6),
          "grant_warn_rub": (0, 1_000_000), "grant_stop_rub": (0, 1_000_000), "grant_resume_rub": (0, 1_000_000), "grant_account_stop_rub": (0, 1_000_000)}
LIMIT_TITLES = {"guest_daily_tokens": "Токенов гостю в сутки", "max_investigation_steps": "Шагов в расследовании", "max_investigation_tokens": "Токенов на расследование",
               "incident_interval_s": "Проверка инцидентов, каждые (с)", "incident_threshold": "Срабатываний подряд до инцидента",
               "incident_merge_minutes": "Склейка дублей инцидента (мин)", "incident_max_investigations": "Расследований на инцидент (0 — выкл.)",
               "incident_daily_tokens": "Токенов на автоматические расследования в сутки",
               "autoapprove_per_hour": "Автоподтверждений на сервис в час (0 — всегда человек)", "autoapprove_per_day": "Автоподтверждений в сутки", "free_steps": "Команд за один самостоятельный проход при инциденте (свободный режим)", "chat_continuations": "Автоматических продолжений агента подряд на одно сообщение (0 — без продолжений)",
               "llm_timeout": "Ожидание ответа модели (с)", "llm_reasoning_tokens": "Запас токенов на рассуждения модели",
               "llm_max_retries": "Повторов запроса к модели при сбое",
               "grant_warn_rub": "Грант: плашка «пополните», остаток ниже (₽)", "grant_stop_rub": "Грант: блок агентов, остаток ниже (₽)",
               "grant_resume_rub": "Грант: блок снимается сам, остаток не ниже (₽)",
               "grant_account_stop_rub": "Грант: счёт отключается, остаток ниже (₽)"}
FEATURES = {"shell_enabled": bool, "offender_enabled": bool, "offender_project": str, "autoapprove_enabled": bool, "autoapprove_chat": bool,
            "autoapprove_incident": bool, "autoapprove_ask_always": bool, "autoapprove_deny": str, "autoapprove_soft": bool, "autoapprove_unlimited": bool,
            "free_chat": bool, "free_incident": bool, "free_dirs": str, "free_unrestricted": bool, "free_endless": bool, "grant_enabled": bool}
FEATURE_PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MODELS = ("cheap", "strong", "vision")  # слот embed задаёт EMBED_*: от него зависит размерность индекса; vision читает картинки в чате (нужна модель с изображениями на входе)
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./:@+-]{0,127}$")
POLICY_LABELS = {
    "restart": "Перезапуск", "restore": "Восстановление", "publish": "Публикация",
    "enable_auto": "Автоматический режим", "role_change": "Смена роли", "policy_set": "Изменение политики",
    "memory_shared": "Общая память", "connector_change": "Коннекторы", "profile_change": "Профили",
    "user_access": "Доступ к пользователям", "rag_change": "База знаний", "memory_personal": "Личная память",
    "incident_rules": "Правила инцидентов", "chaos_run": "Агент-нарушитель", "publish_report": "Публикация отчёта",
    "shell_exec": "Команды оболочки", "grant_ledger": "Учёт гранта", "grant_unblock": "Снятие блока гранта",
}


def policy_snapshot(current_policy: dict, patch: dict) -> dict:
    """Полная результирующая политика после частичного изменения из веб-настроек."""
    current = default_policy()
    merge_policy(current, current_policy if isinstance(current_policy, dict) else {})
    merge_policy(current, patch if isinstance(patch, dict) else {})
    return current


def policy_diff(before: dict, after: dict) -> list[dict]:
    """Изменившиеся значения политики в стабильном порядке для UI и уведомлений."""
    changes = []
    before_signers = before.get("signers") or {}
    after_signers = after.get("signers") or {}
    for action in ACTIONS:
        old, new = before_signers.get(action), after_signers.get(action)
        if old != new:
            changes.append({"key": f"signers.{action}", "label": f"Подтверждения · {POLICY_LABELS.get(action, action)}", "before": old, "after": new})
    old, new = before.get("request_ttl_seconds"), after.get("request_ttl_seconds")
    if old != new:
        changes.append({"key": "request_ttl_seconds", "label": "Срок заявки, секунд", "before": old, "after": new})
    return changes


def current(cfg: Settings, policy: dict) -> dict:
    return {"policy": policy, "limits": {k: getattr(cfg, k) for k in LIMITS},
            "models": {"cheap": cfg.model_cheap, "strong": cfg.model_strong, "vision": cfg.model_vision},
            "features": {k: getattr(cfg, k) for k in FEATURES}, "instructions": dict(cfg.instructions or {})}


def validate(payload: dict, signer_count: int, base_policy: dict | None = None) -> list[str]:
    errs: list[str] = []
    if not isinstance(payload, dict) or not any(payload.get(k) for k in ("policy", "limits", "models", "features", "instructions")):
        return ["нечего менять"]
    if payload.get("policy"):
        p = payload["policy"]
        if not isinstance(p, dict):
            return ["policy: ожидается объект"]
        unknown = set(p) - {"signers", "request_ttl_seconds"}
        if unknown:
            errs.extend(f"policy.{k}: неизвестный параметр" for k in sorted(unknown))
        part = p.get("signers") or {}
        if not isinstance(part, dict):
            return ["signers: ожидается объект"]
        merged = {**((base_policy or {}).get("signers") or dict(FLOORS)), **part}      # можно передать только изменяемые действия
        errs += validate_policy({"signers": merged}, signer_count)
        ttl = p.get("request_ttl_seconds")
        if ttl is not None and (not isinstance(ttl, int) or isinstance(ttl, bool) or not 60 <= ttl <= 86400):
            errs.append("request_ttl_seconds: от 60 до 86400")
    for k, v in (payload.get("limits") or {}).items():
        if k not in LIMITS:
            errs.append(f"{k}: неизвестный лимит")
        elif not isinstance(v, int) or isinstance(v, bool) or not LIMITS[k][0] <= v <= LIMITS[k][1]:
            errs.append(f"{LIMIT_TITLES[k]}: от {LIMITS[k][0]} до {LIMITS[k][1]}")
    for k, v in (payload.get("features") or {}).items():
        if k not in FEATURES:
            errs.append(f"{k}: неизвестная возможность")
        elif FEATURES[k] is bool and not isinstance(v, bool):
            errs.append(f"{k}: да или нет")
        elif k == "autoapprove_deny":
            e = autoapprove.validate_extra(v)
            if e:
                errs.append(e)
        elif k == "free_dirs":
            e = autoapprove.validate_dirs(v)
            if e:
                errs.append(e)
        elif k == "offender_project" and (not isinstance(v, str) or (v and not FEATURE_PROJECT_RE.match(v))):
            errs.append("offender_project: имя compose-проекта (строчные буквы, цифры, - и _) или пусто")
    for k, v in (payload.get("instructions") or {}).items():
        if k not in instr.TITLES:
            errs.append(f"{k}: неизвестная инструкция")
        elif not isinstance(v, str) or len(v) > instr.MAX_LEN or "\x00" in v:
            errs.append(f"инструкция {k}: текст до {instr.MAX_LEN} символов (пусто — вернуть умолчание)")
    for k, v in (payload.get("models") or {}).items():
        if k not in MODELS:
            errs.append(f"модель {k}: менять можно только {', '.join(MODELS)}")
        elif not isinstance(v, str) or not MODEL_RE.match(v):
            bad = sorted({c for c in v if not re.match(r"[A-Za-z0-9_./:@+-]", c)}) if isinstance(v, str) else []
            errs.append(f"модель {k}: недопустимое имя" + (f" (лишние символы: {' '.join(repr(c) for c in bad)}; пробелы и «*» нельзя)" if bad else ""))
    return errs


def apply(engine: sa.Engine, cfg: Settings, payload: dict, author: int | None, note: str, policy_now: dict,
          expected_policy: dict | None = None) -> str:
    """Сохраняет настройки и полную версию политики атомарно, затем обновляет живую конфигурацию."""
    snap = {"policy": None, "policy_diff": None, "limits": payload.get("limits"), "models": payload.get("models"),
            "features": payload.get("features"), "instructions": payload.get("instructions")}
    over = {k: v for k, v in (("limits", payload.get("limits")), ("models", payload.get("models")),
                              ("features", payload.get("features")), ("instructions", payload.get("instructions"))) if v}

    with engine.begin() as c:
        if payload.get("policy"):
            # Создание базовой строки и блокировка сериализуют первые одновременные изменения политики.
            baseline = load_policy(cfg.policy_file)
            c.execute(sa.text("INSERT INTO kv(key,value) VALUES('policy_override', CAST(:v AS jsonb)) ON CONFLICT (key) DO NOTHING"),
                      {"v": __import__("json").dumps(baseline)})
            row = c.execute(sa.text("SELECT value FROM kv WHERE key='policy_override' FOR UPDATE")).scalar()
            actual_before = load_policy(cfg.policy_file)
            if isinstance(row, dict):
                merge_policy(actual_before, row)
            if expected_policy is not None and actual_before != expected_policy:
                raise ValueError("политика изменилась после создания заявки; создайте новую заявку")
            actual_after = policy_snapshot(actual_before, payload["policy"])
            diff = policy_diff(actual_before, actual_after)
            c.execute(sa.text("UPDATE kv SET value=CAST(:v AS jsonb) WHERE key='policy_override'"),
                      {"v": __import__("json").dumps(actual_after)})
            snap["policy"] = actual_after
            snap["policy_diff"] = diff

        if over:
            old = c.execute(sa.text("SELECT value FROM kv WHERE key='runtime_settings'")).scalar() or {}
            merged = {"limits": {**old.get("limits", {}), **over.get("limits", {})}, "models": {**old.get("models", {}), **over.get("models", {})},
                      "features": {**old.get("features", {}), **over.get("features", {})},
                      "instructions": {k: v for k, v in {**old.get("instructions", {}), **over.get("instructions", {})}.items() if v.strip()}}
            c.execute(sa.text("INSERT INTO kv(key,value) VALUES('runtime_settings', CAST(:v AS jsonb)) ON CONFLICT (key) DO UPDATE SET value=excluded.value"),
                      {"v": __import__("json").dumps(merged)})

        c.execute(sa.insert(PH).values(author=author, note=note[:200], data=snap))

    _runtime(cfg, payload)
    return "настройки применены"


def _runtime(cfg: Settings, payload: dict) -> None:
    for k, v in (payload.get("limits") or {}).items():
        setattr(cfg, k, v)
    for k, v in (payload.get("features") or {}).items():
        setattr(cfg, k, v)
    for k, v in (payload.get("instructions") or {}).items():
        if v.strip():
            cfg.instructions[k] = v
        else:
            cfg.instructions.pop(k, None)
    m = payload.get("models") or {}
    if "cheap" in m:
        cfg.model_cheap = m["cheap"]
    if "strong" in m:
        cfg.model_strong = m["strong"]
    if "vision" in m:
        cfg.model_vision = m["vision"]


def load_runtime(engine: sa.Engine, cfg: Settings) -> None:
    """При старте: накатывает сохранённые лимиты и модели поверх переменных окружения."""
    try:
        with engine.connect() as c:
            v = c.execute(sa.text("SELECT value FROM kv WHERE key='runtime_settings'")).scalar()
    except sa.exc.SQLAlchemyError:
        return
    if isinstance(v, dict):
        ok = {"limits": {k: x for k, x in (v.get("limits") or {}).items() if k in LIMITS and isinstance(x, int) and LIMITS[k][0] <= x <= LIMITS[k][1]},
              "models": {k: x for k, x in (v.get("models") or {}).items() if k in MODELS and isinstance(x, str) and MODEL_RE.match(x)},
              "features": {k: x for k, x in (v.get("features") or {}).items() if not validate({"features": {k: x}}, 1)},
              "instructions": {k: x for k, x in (v.get("instructions") or {}).items() if k in instr.TITLES and isinstance(x, str) and len(x) <= instr.MAX_LEN
                               and not (k == "incident_chat" and '"reply"' in x and '"actions"' in x)}}      # контракт JSON из ADR-032 больше не действует (ADR-039)
        _runtime(cfg, ok)


def history(engine: sa.Engine, limit: int = 20) -> list[dict]:
    with engine.connect() as c:
        rows = c.execute(sa.select(PH).order_by(PH.c.id.desc()).limit(limit)).mappings().all()
    return [{"id": r["id"], "ts": r["ts"], "author": r["author"], "note": r["note"], "data": r["data"]} for r in rows]


def signer_count(engine: sa.Engine) -> int:
    with engine.connect() as c:
        return int(c.execute(sa.text("SELECT count(*) FROM users WHERE role IN ('admin','user') AND (expires_at IS NULL OR expires_at > now())")).scalar())

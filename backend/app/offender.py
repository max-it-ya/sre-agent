"""Агент-нарушитель (T-33, ADR-029): сценарии поломок стенда из профиля, только внутри одного compose-проекта.

Шаги типизированы и проверяются; запуск идёт через confirm.py (действие chaos_run), а на хосте исполняет host_executor, который сам
проверяет токен, привязанный к хэшу проекта и шагов. Общий код бэкенда и исполнителя.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:                       # host_executor импортирует этот модуль на хосте, где SQLAlchemy нет
    import sqlalchemy as sa

ACTION = "chaos_run"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MEM_RE = re.compile(r"^[1-9][0-9]{0,4}[mg]$")
OPS = ("exec", "stop", "start", "restart", "update_memory")
MAX_STEPS, MAX_CMD, MAX_REPEAT = 40, 1000, 30
MODES = ("break", "restore")


class OffenderError(ValueError):
    pass


def validate_steps(steps: Any) -> list[dict]:
    """Шаги сценария в каноническом виде или OffenderError. Неизвестные поля отбрасываются."""
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
        raise OffenderError(f"шаги: список из 1–{MAX_STEPS} элементов")
    out = []
    for i, s in enumerate(steps, 1):
        if not isinstance(s, dict) or s.get("op") not in OPS:
            raise OffenderError(f"шаг {i}: op из {', '.join(OPS)}")
        svc = s.get("service")
        if not isinstance(svc, str) or not NAME_RE.match(svc):
            raise OffenderError(f"шаг {i}: service — имя сервиса")
        item: dict = {"op": s["op"], "service": svc}
        if s["op"] == "exec":
            cmd = s.get("cmd")
            if not isinstance(cmd, str) or not cmd.strip() or len(cmd) > MAX_CMD or "\x00" in cmd:
                raise OffenderError(f"шаг {i}: cmd — команда до {MAX_CMD} символов")
            item["cmd"] = cmd
            item["detach"] = bool(s.get("detach", False))
            rep = s.get("repeat", 1)
            if not isinstance(rep, int) or isinstance(rep, bool) or not 1 <= rep <= MAX_REPEAT:
                raise OffenderError(f"шаг {i}: repeat от 1 до {MAX_REPEAT}")
            item["repeat"] = rep
        elif s["op"] == "update_memory":
            mem = s.get("memory")
            if not isinstance(mem, str) or not MEM_RE.match(mem):
                raise OffenderError(f"шаг {i}: memory вида 64m или 2g")
            item["memory"] = mem
        out.append(item)
    return out


def validate_scenarios(items: Any) -> list[dict]:
    """Раздел профиля `chaos_scenarios`: [{id, title, break: [...], restore: [...]}]. Пустой раздел допустим."""
    if items in (None, []):
        return []
    if not isinstance(items, list):
        raise OffenderError("chaos_scenarios: ожидается список")
    seen, out = set(), []
    for sc in items:
        if not isinstance(sc, dict) or not NAME_RE.match(str(sc.get("id", ""))) or sc["id"] in seen:
            raise OffenderError("сценарий нарушителя: уникальный id из букв, цифр, - и _")
        seen.add(sc["id"])
        out.append({"id": sc["id"], "title": str(sc.get("title") or sc["id"])[:200],
                    "break": validate_steps(sc.get("break")), "restore": validate_steps(sc.get("restore"))})
    return out


def target(project: str, steps: list[dict]) -> str:
    """Цель для HMAC-токена: sha256(проект + канонический JSON шагов). Изменение любого шага даёт другой хэш."""
    return hashlib.sha256((project + "\0" + json.dumps(steps, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()


def project_of(profile: dict | None) -> str:
    p = (profile or {}).get("compose_project", "")
    return p if isinstance(p, str) and PROJECT_RE.match(p) else ""


def catalog(profile: dict | None, cfg=None) -> dict:
    """Для интерфейса и инструмента: проект стенда и сценарии. Без проекта или без переключателя в настройках нарушитель выключен."""
    project = (getattr(cfg, "offender_project", "") if cfg else "") or project_of(profile)
    on = cfg is None or bool(cfg.offender_enabled)
    reason = "" if project and on else ("выключен в «Настройках»" if project else "в активном профиле нет compose_project стенда")
    return {"project": project, "enabled": bool(project) and on, "reason": reason,
            "scenarios": validate_scenarios((profile or {}).get("chaos_scenarios")) if project else []}


def active(engine: sa.Engine) -> dict | None:
    from . import profiles
    pid = profiles.active_profile(engine)
    return profiles.get_profile(engine, pid) if pid else None


def propose(engine: sa.Engine, confirm, scenario: str, mode: str, actor: int | None, cfg=None, conversation_id: str | None = None) -> dict:
    """Создаёт заявку на запуск. Ничего не выполняет. Шаги копируются в заявку: подтверждается ровно то, что показано."""
    if mode not in MODES:
        raise OffenderError("режим: break или restore")
    cat = catalog(active(engine), cfg)
    if not cat["enabled"]:
        raise OffenderError(f"нарушитель выключен: {cat['reason']}")
    sc = next((x for x in cat["scenarios"] if x["id"] == scenario), None)
    if not sc:
        raise OffenderError("сценарий не найден в профиле")
    steps = sc[mode]
    verb = "Сломать" if mode == "break" else "Восстановить"
    return confirm.create(ACTION, {"target": target(cat["project"], steps), "project": cat["project"], "scenario": sc["id"], "mode": mode,
                                   "title": sc["title"], "steps": steps}, actor, f"Нарушитель: {verb} «{sc['title']}»",
                          conversation_id=conversation_id)


def describe(steps: list[dict]) -> str:
    """Короткое описание шагов для заявки и журнала."""
    parts = []
    for s in steps:
        if s["op"] == "exec":
            parts.append(f"exec {s['service']}: {s['cmd'][:60]}" + (f" ×{s['repeat']}" if s["repeat"] > 1 else ""))
        elif s["op"] == "update_memory":
            parts.append(f"память {s['service']} {s['memory']}")
        else:
            parts.append(f"{s['op']} {s['service']}")
    return "; ".join(parts)

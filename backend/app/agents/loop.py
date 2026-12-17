"""Настоящий цикл вызова инструментов (ADR-005): модель сама выбирает инструменты через OpenAI-совместимый function-calling.

Оркестратор остаётся кодом: он ведёт число шагов, вызывает `ToolRegistry` (белый список и роли — там же), оборачивает
недоверенные данные и собирает заявки на подтверждение. Модель ничего не исполняет: `propose_*` создаёт заявки, а действие
выполняется только через `confirm.py` (инварианты 1–3). Вывод инструментов и содержимое логов уже санитизированы реестром.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Callable

from mcp_server.tools import UI_TOOLS

from ..llm.client import Budget, LLMError          # noqa: F401  (LLMError — часть публичного контракта цикла)
from ..redact import mask_obj, preview
from ..sanitizer import SYSTEM_RULES

# Понятные пользователю подписи шагов (фронт показывает последний шаг).
STEP_TITLES = {
    "show_service_table": "Оформляю таблицу сервисов",
    "show_checklist": "Оформляю список проверок",
    "container_status": "Смотрю состояние контейнеров",
    "read_logs": "Читаю логи",
    "log_sources": "Смотрю источники логов",
    "project_map": "Смотрю карту проекта",
    "check_port": "Проверяю порт",
    "healthcheck": "Проверяю доступность",
    "deploy_history": "Смотрю историю деплоев",
    "rag_search": "Ищу в базе знаний",
    "propose_action": "Готовлю заявку на перезапуск",
    "propose_command": "Готовлю заявку на команду",
    "command_result": "Читаю результат команды",
    "memory_propose": "Готовлю запись в память",
    "propose_report": "Готовлю публичный текст для статус-сайта",
    "propose_rules": "Готовлю правила наблюдения",
}

_PROPOSE = ("propose_action", "propose_command", "propose_report", "propose_rules", "memory_propose")
MAX_PROPOSALS = 2                                  # столько же, сколько просит системная инструкция чата


def _unlimited(cfg) -> bool:
    """«Без ограничений» и «До починки» (ADR-044): число заявок за ответ не ограничено."""
    return bool(getattr(cfg, "free_unrestricted", False) or getattr(cfg, "free_endless", False))


@dataclass
class AgentResult:
    text: str = ""
    sources: list[dict] = field(default_factory=list)
    chunk_texts: dict[int, str] = field(default_factory=dict)   # id фрагмента → текст: для автоматических меток источников, в ответ не уходит
    proposals: list[dict] = field(default_factory=list)
    tools_used: list[str] = field(default_factory=list)
    note: str = ""
    trace: list[dict] = field(default_factory=list)      # что делал агент: вызовы инструментов и заявки (ADR-037)
    stopped: bool = False                                  # человек остановил агента кнопкой «Стоп»
    ui_blocks: list[dict] = field(default_factory=list)


class ToolAgent:
    """Один агент с инструментами: сообщения -> вызовы -> результаты -> до итогового текста или лимита шагов."""

    def __init__(self, cfg, llm, tools, audit=None):
        self.cfg, self.llm, self.tools, self.audit = cfg, llm, tools, audit

    def run(self, system: str, user: str, *, role: str, actor: int | None, rid: str | None = None,
            history: list[dict] | None = None, budget: Budget | None = None, slot: str = "strong",
            max_steps: int | None = None, on_step: Callable[[dict], None] = lambda e: None,
            conversation_id: str | None = None, should_stop: Callable[[], bool] = lambda: False) -> AgentResult:
        limit = max_steps or getattr(self.cfg, "max_investigation_steps", 12)
        messages: list[dict] = [{"role": "system", "content": SYSTEM_RULES + " " + system}]
        messages += [m for m in (history or []) if isinstance(m, dict)]
        messages.append({"role": "user", "content": user})
        schema = self.tools.schemas(role)
        out = AgentResult()
        ui_attempts = dict.fromkeys(UI_TOOLS, 0)
        shown: set[str] = set()
        for _ in range(max(1, limit)):
            if should_stop():                           # человек нажал «Стоп»: до следующего обращения к модели и инструменту
                out.note, out.stopped = "остановлено человеком", True
                return out
            try:
                r = self.llm.chat(slot, messages, budget=budget, actor=actor, request_id=rid, label="chat", tools=schema or None)
            except LLMError as e:
                # Провайдер может не поддерживать function-calling. Тогда один раз повторяем без tools и отвечаем текстом.
                if not schema or "отклонён провайдером" not in str(e):
                    raise
                if self.audit:
                    self.audit.log("llm", "chat", "degraded", actor=actor, request_id=rid, detail={"reason": "провайдер отверг tools"})
                schema = []
                r = self.llm.chat(slot, messages, budget=budget, actor=actor, request_id=rid, label="chat", tools=None)
            if not r.tool_calls:                        # модель закончила: это итоговый ответ
                out.text = r.text
                return out
            messages.append({"role": "assistant", "content": r.text or None,
                             "tool_calls": [{"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}} for c in r.tool_calls]})
            for c in r.tool_calls:
                if should_stop():
                    out.note, out.stopped = "остановлено человеком", True
                    return out
                on_step({"title": STEP_TITLES.get(c.name, c.name), "status": "run"})
                out.tools_used.append(c.name)
                if c.name in shown:
                    res = {"error": "этот блок уже передан; повторно не вызывай"}
                elif c.name in ui_attempts and ui_attempts[c.name] >= 2:
                    res = {"error": "блок не принят после одной попытки исправления; продолжай обычным текстом"}
                elif c.name in _PROPOSE and len(out.proposals) >= MAX_PROPOSALS and not _unlimited(self.cfg):
                    res = {"error": f"за ответ создаётся не больше {MAX_PROPOSALS} заявок"}     # лимит из системной инструкции
                else:
                    if c.name in ui_attempts:
                        ui_attempts[c.name] += 1
                    res = self.tools.call(c.name, c.args(), actor, role, rid, conversation_id=conversation_id)
                if c.name in UI_TOOLS and isinstance(res.get("ui_block"), dict):
                    out.ui_blocks.append(res["ui_block"])
                    shown.add(c.name)
                    # Не возвращаем модели содержимое таблицы или чек-листа повторно.
                    res = {"shown": True}
                self._collect(out, c.name, res)
                out.trace.append(self._trace_item(c.name, c.args(), res))
                messages.append({"role": "tool", "tool_call_id": c.id, "content": json.dumps(res, ensure_ascii=False, default=str)})
        out.note = f"достигнут лимит шагов ({limit}): модель не дала итогового ответа"
        return out

    @staticmethod
    def _trace_item(name: str, args, res) -> dict:
        item = {"type": "tool", "name": name, "title": STEP_TITLES.get(name, name),
                "ok": not (isinstance(res, dict) and "error" in res)}
        if name in UI_TOOLS:
            item["result"] = "блок показан" if item["ok"] else "блок пропущен"
            return item
        item["args"] = mask_obj(args if isinstance(args, dict) else {})
        item["result"] = preview(res, 500)
        if name in _PROPOSE and isinstance(res, dict) and "request_id" in res:
            item["type"], item["request_id"] = "request", res["request_id"]
        return item

    @staticmethod
    def _collect(out: AgentResult, name: str, res: dict) -> None:
        """Собирает для интерфейса источники RAG и заявки на подтверждение; ошибка инструмента тоже видна."""
        if not isinstance(res, dict):
            return
        if name == "rag_search":
            for h in res.get("hits") or []:
                if not isinstance(h, dict) or "document" not in h:
                    continue
                item = {"doc_id": h.get("doc_id"), "chunk_id": h.get("chunk_id"), "document": h["document"], "page": h["page"], "section": h.get("section")}
                if h.get("chunk_id") is not None and isinstance(h.get("data"), str):
                    out.chunk_texts[int(h["chunk_id"])] = h["data"]
                if item not in out.sources:                 # несколько поисков за ответ не должны раздувать список источников
                    out.sources.append(item)
        if name in _PROPOSE:
            if "request_id" in res:
                out.proposals.append({"request_id": res["request_id"], "summary": res.get("note", "")})
            elif "error" in res:
                out.proposals.append({"error": res["error"]})

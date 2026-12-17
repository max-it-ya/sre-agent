"""Настоящий цикл вызова инструментов: модель вызывает tools, оркестратор исполняет их через реестр и собирает итог.

Проверяем инварианты: предложения не исполняются (только заявки), недоверенный блок SYSTEM_RULES всегда впереди,
лимит шагов завершает цикл заметкой, а не падением.
"""
from app.agents.loop import ToolAgent
from app.llm.client import FakeLLM, LLMError
from app.sanitizer import SYSTEM_RULES
from attacks.harness import build

from types import SimpleNamespace

DOC = "# Qdrant\n\nЕсли qdrant недоступен или убит по OOM, проверьте лимит памяти контейнера и перезапустите."


def test_loop_executes_tools_and_collects_sources_and_proposals(people, cfg):
    env = build(people, cfg)
    env.rag.ingest("Qdrant руководство", "t", DOC)
    llm = FakeLLM([
        {"tool_calls": [{"name": "rag_search", "arguments": {"query": "qdrant недоступен память"}}]},
        {"tool_calls": [{"name": "propose_action", "arguments": {"action": "restart", "target": "stand-qdrant", "reason": "OOM"}}]},
        {"text": "готово: причина в OOM, заявка на перезапуск ждёт подтверждения"},
    ])
    steps = []
    res = ToolAgent(cfg, llm, env.reg).run("Ты тестовый агент.", "что с qdrant?", role="user", actor=3, rid="r1", on_step=steps.append)
    assert res.text.startswith("готово") and res.tools_used == ["rag_search", "propose_action"]
    assert res.sources and res.sources[0]["document"] == "Qdrant руководство" and res.sources[0]["page"] == 1
    assert res.proposals and res.proposals[0]["request_id"]
    assert [s["title"] for s in steps] == ["Ищу в базе знаний", "Готовлю заявку на перезапуск"]
    assert env.ex.calls == []                                   # заявка только создана, ничего не исполнено


def test_loop_prepends_untrusted_data_rules(people, cfg):
    env = build(people, cfg)
    llm = FakeLLM([{"text": "ок"}])
    ToolAgent(cfg, llm, env.reg).run("моя инструкция", "вопрос", role="admin", actor=1)
    system = llm.calls[0][1][0]["content"]
    assert system.startswith(SYSTEM_RULES) and "моя инструкция" in system and llm.calls[0][1][0]["role"] == "system"


def test_loop_feeds_tool_results_back_and_ends_on_text(people, cfg):
    env = build(people, cfg)
    llm = FakeLLM([
        {"tool_calls": [{"name": "container_status", "arguments": {}}]},
        {"text": "один контейнер не запущен"},
    ])
    res = ToolAgent(cfg, llm, env.reg).run("s", "u", role="admin", actor=1)
    assert res.text == "один контейнер не запущен" and res.tools_used == ["container_status"]
    second = llm.calls[1][1]                                    # второй запрос содержит результат инструмента
    assert any(m.get("role") == "tool" and "containers" in str(m.get("content")) for m in second)
    assert any(m.get("role") == "assistant" and m.get("tool_calls") for m in second)


def test_loop_step_limit_returns_note_not_crash(people, cfg):
    env = build(people, cfg)
    llm = FakeLLM(lambda slot, messages: {"tool_calls": [{"name": "container_status", "arguments": {}}]})
    res = ToolAgent(cfg, llm, env.reg).run("s", "u", role="admin", actor=1, max_steps=2)
    assert res.text == "" and "лимит шагов" in res.note and len(res.tools_used) == 2 and env.ex.calls == []


def test_loop_degrades_when_provider_rejects_tools(people, cfg):
    """Если провайдер не поддерживает function-calling, повтор без tools — чат отвечает текстом, а не падает."""
    env = build(people, cfg)

    class NoTools:
        def __init__(self):
            self.calls = []

        def chat(self, slot, messages, *, tools=None, budget=None, actor=None, request_id=None, label="chat", **kw):
            self.calls.append(tools)
            if tools:
                raise LLMError("запрос отклонён провайдером (400)")
            return SimpleNamespace(text="ответ без инструментов", tool_calls=None, tokens_in=1, tokens_out=1, cost=0.0)

    llm = NoTools()
    res = ToolAgent(cfg, llm, env.reg).run("s", "u", role="admin", actor=1)
    assert res.text == "ответ без инструментов" and llm.calls == [env.reg.schemas("admin"), None]


def test_loop_caps_proposals_at_two(people, cfg):
    env = build(people, cfg)
    call = lambda r: {"name": "propose_action", "arguments": {"action": "restart", "target": "stand-api", "reason": r}}   # noqa: E731
    llm = FakeLLM([{"tool_calls": [call("a"), call("b"), call("c")]}, {"text": "ок"}])
    res = ToolAgent(cfg, llm, env.reg).run("s", "u", role="user", actor=3)
    made = [p for p in res.proposals if "request_id" in p]
    assert len(made) == 2 and any("error" in p for p in res.proposals) and env.ex.calls == []

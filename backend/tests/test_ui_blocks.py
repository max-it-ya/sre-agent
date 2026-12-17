from unittest.mock import Mock

from app.agents.loop import ToolAgent
from app.llm.client import FakeLLM
from mcp_server.tools import Ctx, ToolRegistry, Tools


def _tools():
    # Presentation tools do not use context or external services.
    return object.__new__(Tools)


def test_service_table_keeps_rows_with_unknown_optional_values():
    out = _tools().show_service_table({"rows": [
        {"service": "api", "status": "healthy", "errors": [], "logs_available": True},
        {"service": "db"},
        {"service": "worker", "status": "running", "errors": []},
        {"status": "missing service is dropped"},
    ]}, None)

    assert out["ui_block"]["rows"] == [
        {"service": "api", "status": "healthy", "errors": "Ошибок нет"},
        {"service": "db", "status": "Не удалось определить", "errors": "Нет данных"},
        {"service": "worker", "status": "running", "errors": "Нет данных"},
    ]


def test_service_table_omits_empty_or_oversized_input():
    t = _tools()
    assert "error" in t.show_service_table({"rows": []}, None)
    assert "error" in t.show_service_table({"rows": [{"service": "api"}] * 41}, None)


def test_checklist_uses_unknown_for_missing_or_invalid_status():
    out = _tools().show_checklist({"items": [
        {"text": "healthcheck passed", "status": "passed"},
        {"text": "logs not available"},
        {"text": "not a supported value", "status": "maybe"},
        {"status": "missing description"},
    ]}, None)

    assert out["ui_block"]["items"] == [
        {"text": "healthcheck passed", "status": "passed"},
        {"text": "logs not available", "status": "unknown"},
        {"text": "not a supported value", "status": "unknown"},
    ]
    assert "error" in _tools().show_checklist({"items": []}, None)


def test_blank_fields_after_cleanup_do_not_imply_success():
    rows = [{"service": "\u200b"}, {"service": "api", "errors": [" "], "logs_available": True}]
    assert _tools().show_service_table({"rows": rows}, None)["ui_block"]["rows"] == [
        {"service": "api", "status": "Не удалось определить", "errors": "Нет данных"},
    ]


def test_partial_results_retry_and_audit(cfg):
    audit = Mock()
    registry = ToolRegistry(Ctx(cfg, Mock(), audit, Mock()))
    empty = {"name": "show_checklist", "arguments": {"items": []}}
    table = {"name": "show_service_table", "arguments": {"rows": [
        {"service": "api", "errors": ["token=example_value"]},
    ]}}
    checks = {"name": "show_checklist", "arguments": {"items": [{"text": "API", "status": "failed"}]}}
    llm = FakeLLM([{"tool_calls": [empty, table]}, {"tool_calls": [checks, table]}, "Итог"])
    result = ToolAgent(cfg, llm, registry).run("s", "u", role="guest", actor=3)
    assert result.text == "Итог" and not result.proposals
    assert [b["type"] for b in result.ui_blocks] == ["service_table", "checklist"]
    assert result.ui_blocks[0]["rows"][0]["errors"] == "token=***"
    assert result.ui_blocks[1]["items"][0]["status"] == "failed"
    assert [t["ok"] for t in result.trace] == [False, True, True, False]
    assert "example_value" not in str(result.trace) + str(audit.log.call_args_list)
    assert all("ui_block" not in m["content"] for m in llm.calls[-1][1] if m["role"] == "tool")


def test_invalid_block_has_one_retry_then_text_only(cfg):
    audit = Mock()
    registry = ToolRegistry(Ctx(cfg, Mock(), audit, Mock()))
    empty = {"name": "show_service_table", "arguments": {"rows": []}}
    llm = FakeLLM([{"tool_calls": [empty, empty, empty]}, "Нет данных"])
    result = ToolAgent(cfg, llm, registry).run("s", "u", role="user", actor=3)
    assert result.text == "Нет данных" and not result.ui_blocks
    assert audit.log.call_count == 2

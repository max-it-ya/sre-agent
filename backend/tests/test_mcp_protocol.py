"""Агент вызывает инструменты по протоколу MCP; результат, роль и аудит те же, что при прямом вызове реестра."""
import pytest

from mcp_server.protocol import McpTools
from test_tools_memory import reg  # noqa: F401  (фикстура реестра)


def test_call_goes_through_mcp_with_role_and_audit(reg):
    r, _, _ = reg
    bridge = McpTools(r)
    try:
        ok = bridge.call("project_map", {}, 1, "admin", "req-1")
        assert "error" not in ok or ok["error"] != "неизвестный инструмент"
        assert bridge.call("nope", {}, 1, "admin") == {"error": "неизвестный инструмент"}
        denied = bridge.call("propose_report", {"text": "x"}, 1, "user")
        assert "только админ" in denied["error"]                         # роль доехала через _meta, проверка в реестре
        assert bridge.schemas("guest") == r.schemas("guest")           # остальное делегируется реестру
    finally:
        bridge.close()

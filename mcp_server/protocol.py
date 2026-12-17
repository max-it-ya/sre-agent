"""Агенты вызывают инструменты по протоколу MCP: сервер и клиент работают в одном процессе через потоки в памяти.

Тот же реестр `ToolRegistry` отдаётся наружу и как stdio-сервер (`mcp_server/server.py`) для внешних клиентов.
Здесь список инструментов и их JSON-схемы берутся из реестра, а кто вызывает (роль, человек, диалог, запрос) передаётся
служебным полем `_meta` запроса: его заполняет только наш код, не модель. Все проверки (роль, белый список, таймаут, аудит) остаются в реестре."""
from __future__ import annotations

import asyncio
import json
import threading
from typing import Any

import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.shared.memory import create_connected_server_and_client_session

from .tools import TOOL_NAMES, TOOL_SCHEMAS, ToolRegistry


def build_server(reg: ToolRegistry) -> Server:
    server = Server("sre-agent")

    @server.list_tools()
    async def _list() -> list[types.Tool]:
        return [types.Tool(name=n, description=TOOL_SCHEMAS[n]["function"]["description"], inputSchema=TOOL_SCHEMAS[n]["function"]["parameters"])
                for n in TOOL_NAMES if n in TOOL_SCHEMAS]

    @server.call_tool(validate_input=False)
    async def _call(name: str, arguments: dict[str, Any]) -> list[types.TextContent]:
        meta = server.request_context.meta
        m = (getattr(meta, "model_extra", None) or {}) if meta is not None else {}
        res = await asyncio.to_thread(reg.call, name, arguments, m.get("actor"), m.get("role", "user"), m.get("request_id"), m.get("conversation_id"))
        return [types.TextContent(type="text", text=json.dumps(res, ensure_ascii=False, default=str))]

    return server


class McpTools:
    """Обёртка над реестром: `call` идёт через MCP-клиент, всё остальное (схемы, ctx, таймаут) — прямо из реестра."""

    def __init__(self, reg: ToolRegistry):
        self._reg = reg
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._stop: asyncio.Future | None = None
        self._session = None
        self._err: Exception | None = None
        threading.Thread(target=self._run, name="mcp-bridge", daemon=True).start()
        if not self._ready.wait(10) or self._err:
            raise RuntimeError(f"MCP-мост не запустился: {self._err}")

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._main())

    async def _main(self) -> None:
        self._stop = self._loop.create_future()
        try:
            async with create_connected_server_and_client_session(build_server(self._reg)) as session:
                self._session = session
                self._ready.set()
                await self._stop
        except Exception as e:                                          # noqa: BLE001
            self._err = e
            self._ready.set()

    def __getattr__(self, name: str):
        return getattr(self._reg, name)

    def call(self, name: str, args: dict | None, actor: int | None = None, role: str = "user", request_id: str | None = None,
             conversation_id: str | None = None) -> dict:
        meta = {"actor": actor, "role": role, "request_id": request_id, "conversation_id": conversation_id}
        fut = asyncio.run_coroutine_threadsafe(self._session.call_tool(name, args if isinstance(args, dict) else {}, meta=meta), self._loop)
        try:
            out = fut.result(timeout=self._reg.timeout + 15)
        except Exception as e:                                          # noqa: BLE001
            return {"error": f"MCP: {type(e).__name__}"}
        text = "".join(c.text for c in out.content if isinstance(c, types.TextContent))
        try:
            return json.loads(text)
        except ValueError:
            return {"error": text[:200] or "пустой ответ MCP"}

    def close(self) -> None:
        if self._stop and not self._stop.done():
            self._loop.call_soon_threadsafe(self._stop.set_result, None)

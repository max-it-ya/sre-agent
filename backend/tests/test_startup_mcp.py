"""Реальный запуск: create_app() из main.py и stdio MCP-сервер как отдельный процесс, через настоящий MCP-клиент."""
import asyncio
import os
import sys
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from conftest import DB_URL, SECRET

ROOT = Path(__file__).resolve().parents[2]
H = {"X-Requested-With": "sre-ui"}


def env_for(tmp_path, **extra):
    return {"DATABASE_URL": DB_URL, "CONFIRM_HMAC_SECRET": SECRET, "BOOTSTRAP_ADMIN_TG_IDS": "99,98", "COOKIE_SECURE": "0",
            "SRE_WORK_DIR": str(tmp_path), "ALLOWED_RESTART_TARGETS": "stand-api", "APP_SERVICE_TOKEN": "svc", **extra}


def test_create_app_wiring_seeds_admins_and_serves_ui(db, tmp_path, monkeypatch):
    for k, v in env_for(tmp_path, SRE_UI_DIR=str(ROOT / "frontend" / "dist")).items():
        monkeypatch.setenv(k, v)
    from app.main import create_app
    app = create_app()
    c = TestClient(app, base_url="http://testserver")
    assert c.get("/health").json() == {"status": "ok"}
    assert c.get("/api/me").status_code == 401
    s = c.post("/api/auth/start", headers=H).json()
    assert len(s["code"]) == 4 and "login_" in s["link"]
    with db.connect() as conn:
        assert {r[0] for r in conn.execute(sa.text("select tg_id from users where role='admin'"))} == {98, 99}   # первые админы из env
    if (ROOT / "frontend" / "dist" / "index.html").exists():
        assert "Дежурный SRE-агент" in c.get("/").text


def test_create_app_refuses_to_start_without_secrets(monkeypatch, tmp_path):
    for k in ("DATABASE_URL", "CONFIRM_HMAC_SECRET"):
        monkeypatch.delenv(k, raising=False)
    from app.config import ConfigError
    from app.main import create_app
    with pytest.raises(ConfigError):
        create_app()
    monkeypatch.setenv("DATABASE_URL", DB_URL)
    monkeypatch.setenv("CONFIRM_HMAC_SECRET", "short")
    with pytest.raises(ConfigError, match="32"):
        create_app()


def test_stdio_mcp_server_lists_whitelist_and_never_executes(people, tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = {**os.environ, **env_for(tmp_path, MCP_ACTOR_TG_ID="3"), "PYTHONPATH": f"{ROOT / 'backend'}:{ROOT}"}
    params = StdioServerParameters(command=sys.executable, args=["-m", "mcp_server.server"], env=env, cwd=str(ROOT / "backend"))

    async def scenario():
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as sess:
                await sess.initialize()
                names = {t.name for t in (await sess.list_tools()).tools}
                ok = await sess.call_tool("propose_action", {"action": "restart", "target": "stand-api", "reason": "тест"})
                bad = await sess.call_tool("propose_action", {"action": "restart", "target": "postgres"})
                rb = await sess.call_tool("propose_action", {"action": "rollback", "target": "stand-api"})
                return names, ok.content[0].text, bad.content[0].text, rb.content[0].text

    names, ok, bad, rb = asyncio.run(asyncio.wait_for(scenario(), 60))
    assert names == {"read_logs", "container_status", "check_port", "healthcheck", "deploy_history", "log_sources", "project_map", "propose_action", "propose_command", "command_result"}     # только заявки: исполнения нет
    assert "pending" in ok and "не выполнено" in ok
    assert "error" in bad and "error" in rb                                                                                   # вне белого списка и чужое действие
    with people.connect() as c:
        rows = c.execute(sa.text("select action,status from confirm_requests")).all()
    assert [(r.action, r.status) for r in rows] == [("restart", "pending")]                                                    # только заявка, исполнения нет

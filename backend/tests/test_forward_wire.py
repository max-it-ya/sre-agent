"""Сквозная проверка общего бота: панель (deploy_service) пересылает вход по настоящему HTTP в приложение (backend)."""
import re
import socket
import sys
import threading
import time
from pathlib import Path

import uvicorn

from app.api import build_app
from test_api import world  # noqa: F401  (фикстура world)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy-service"))
from deploy_service.config import Settings as PanelSettings  # noqa: E402
from deploy_service.store import Store as PanelStore  # noqa: E402
from deploy_service.telegram import FakeGateway as PanelGateway, HttpForwarder, LoginService  # noqa: E402


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_panel_forwards_app_login_over_real_http(world):
    svc, app_gw, _ = world
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(build_app(svc), host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    try:
        cfg = PanelSettings(secret_key="k" * 40, admin_tg_ids={1, 2})
        panel_store = PanelStore(":memory:")
        panel_store.seed_admins({1, 2})
        panel_gw = PanelGateway()
        panel = LoginService(cfg, panel_store, panel_gw, HttpForwarder(f"http://127.0.0.1:{port}", "svc-token-123"))

        s = svc.auth.start("1.1.1.1")  # вход в приложение
        token = re.search(r"login_(\S+)", s["link"]).group(1)
        msg = {"update_id": 1, "message": {"text": f"/start login_{token}", "from": {"id": 3, "first_name": "Олег"}, "chat": {"id": 3}}}
        assert panel.handle_update(msg) == "forwarded"                       # токен не панельный: ушёл в приложение
        assert panel_gw.sent == [] and app_gw.sent                           # панель молчит, ответило приложение
        pick = next(d for row in app_gw.sent[-1]["buttons"] for tt, d in row if tt == s["code"])
        cb = {"update_id": 2, "callback_query": {"id": "1", "from": {"id": 3}, "data": pick, "message": {"chat": {"id": 3}}}}
        assert panel.handle_update(cb) == "forwarded"
        assert svc.auth.poll(s["attempt_id"])["status"] == "approved"        # вход в приложение подтверждён

        # а свой вход панель обрабатывает сама и ничего не пересылает
        before = len(app_gw.sent)
        own = panel.start("2.2.2.2")
        own_token = re.search(r"login_(\S+)", own["link"]).group(1)
        assert panel.handle_update({"message": {"text": f"/start login_{own_token}", "from": {"id": 1}, "chat": {"id": 1}}}) == "handled"
        assert len(app_gw.sent) == before and panel_gw.sent

        # неверный служебный токен: приложение отказывает, пользователь получает понятное сообщение
        bad = LoginService(cfg, panel_store, PanelGateway(), HttpForwarder(f"http://127.0.0.1:{port}", "wrong-token"))
        bad.handle_update({"message": {"text": "/start login_abc", "from": {"id": 3}, "chat": {"id": 3}}})
        assert "недоступно" in bad.gw.sent[-1]["text"]
    finally:
        server.should_exit = True
        t.join(5)

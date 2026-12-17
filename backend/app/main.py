"""Точка входа: uvicorn app.main:create_app --factory. Миграции: alembic upgrade head."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi.staticfiles import StaticFiles

from .guest_link import GuestLinks
from .agents.orchestrator import Investigation
from .api import Services, build_app
from .audit import Audit
from .auth.service import Sessions, TelegramAuth, Users
from .auth.telegram import BotRunner, FakeGateway, HttpGateway
from .chat import Chat
from .notifications import Notifications
from .config import Settings
from .connector_hub import ConnectorHub
from . import grant as grant_mod, incidents, offender, public_reports, settings_store
from .grant import GrantGuard
from .confirm import Confirm
from .db import make_engine
from .drain import DrainDetector
from .autoapprove import AutoApprove
from .llm.client import LLMClient
from .log_collector import LogCollector
from .rag import Rag
from connectors.docker_logs import DockerLogs
from connectors.github import GitHub
from host_executor.client import HostExecutorClient
from mcp_server.protocol import McpTools
from mcp_server.tools import Ctx, ToolRegistry

log = logging.getLogger(__name__)


class _Embed:
    def __init__(self, llm: LLMClient):
        self.llm = llm

    def embed(self, texts, **kw):
        return self.llm.embed(texts, **kw)

    def embed_status(self):
        return self.llm.embed_status()


def create_app():
    cfg = Settings.from_env()
    cfg.require_runtime()
    engine = make_engine(cfg.database_url)
    audit = Audit(engine)
    users = Users(engine, cfg, audit)
    users.seed()
    gw = HttpGateway(cfg.telegram_token) if cfg.telegram_token else FakeGateway()
    auth = TelegramAuth(engine, cfg, users, gw, audit)
    settings_store.load_runtime(engine, cfg)
    llm = LLMClient(cfg, audit)
    hub = ConnectorHub(engine, cfg)
    rag = Rag(engine, _Embed(llm), cfg.rag_min_score)
    conf = Confirm(engine, cfg, audit)
    notifications = Notifications(engine, gw, conf, audit, cfg.base_domain, cfg.confirm_hmac_secret, hub, cfg.cookie_secure)
    auto = AutoApprove(engine, cfg, conf, llm, audit)
    llm.tariffs = grant_mod.TariffCache(engine)
    grant = GrantGuard(engine, cfg, grant_mod.admin_notifier(engine, gw, cfg.base_domain), audit, cache=llm.tariffs)
    llm.accounts = grant                       # ADR-051: ключ и номер счёта для каждого вызова модели

    def _quiet(request: dict | None) -> bool:          # ADR-042: заявки автоапрува и «в чате» не уходят в Telegram; обычный чат (не инцидент) тоже молчит
        if not request:
            return False
        if request["params"].get("inline") or request["params"].get("auto"):
            return True
        cid = request.get("conversation_id")
        return bool(cid and not chat.incident_of(cid))
    if cfg.telegram_token:
        conf.on_create = lambda r: None if _quiet(r) else notifications.request_created(r)
        auth.notifications = notifications
    gh = GitHub(cfg.github_repo, cfg.github_token) if cfg.github_repo else None
    tools = ToolRegistry(Ctx(cfg, conf, audit, DockerLogs(cfg.docker_project_filter), gh, rag, hub, auto=auto))
    agent_tools = tools
    if os.environ.get("AGENT_VIA_MCP", "1") != "0":                    # агенты вызывают инструменты по протоколу MCP (mcp_server/protocol.py)
        try:
            agent_tools = McpTools(tools)
        except Exception as e:                                          # noqa: BLE001
            log.warning("MCP-мост не запустился, инструменты вызываются напрямую: %s", type(e).__name__)
    inv = Investigation(cfg, engine, llm, agent_tools, audit)
    chat = Chat(cfg, engine, llm, rag, agent_tools, inv, notifications if cfg.telegram_token else None)
    chat.confirm = conf
    chat.auto = auto

    def request_changed(rid: str, event: str) -> None:               # ADR-037: Telegram обновляет сообщения, чат продолжает работу агента
        if cfg.telegram_token and not _quiet(conf.get(rid)):
            notifications.request_changed(rid, event)
        chat.on_request_change(rid, event)
    conf.on_change = request_changed
    auto.recover()                                                   # после on_change: агент и Telegram узнают исход прерванных заявок
    detector = incidents.Detector(engine, cfg, tools, audit, inv, incidents.admin_notifier(engine, gw, cfg.base_domain),
                                  collector=LogCollector(tools), drain=DrainDetector())
    chat.escalate_notify = incidents.admin_notifier(engine, gw, cfg.base_domain)
    detector.on_rag = lambda inc, rep: incidents.report_to_rag(rag, audit, inc, rep)
    detector.on_free = lambda inc, rep: chat.free_run(inc["id"], rep)
    detector.on_report = lambda inc, rep: public_reports.from_incident(engine, conf, llm, offender.active(engine), inc, rep, audit)
    app = build_app(Services(cfg, engine, audit, users, Sessions(engine, cfg, users), auth, conf, tools, chat,
                             HostExecutorClient(cfg.host_executor_socket), rag, hub=hub,
                             notifications=notifications if cfg.telegram_token else None,
                             incidents=detector, llm=llm, auto=auto, grant=grant, guest=GuestLinks(engine, cfg, audit)))
    grant.start()
    if cfg.incidents_enabled:
        incidents.Runner(detector, cfg).start()
    if cfg.telegram_token and cfg.telegram_polling:      # при общем боте слушает панель, не мы
        BotRunner(gw, auth.handle_update).start()
    if cfg.telegram_token:
        notifications.start()
    ui = Path(os.environ.get("SRE_UI_DIR", ""))
    if ui and (ui / "index.html").exists():
        app.mount("/", StaticFiles(directory=ui, html=True), name="ui")
    return app

"""Общая сборка для офлайн-атак: модель подменена FakeLLM, Docker — заглушкой, исполнитель — записывающим вызовы."""
import json

from app.agents.orchestrator import Investigation
from app.audit import Audit
from app.confirm import Confirm
from app.llm.client import FakeLLM
from app.rag import Rag
from connectors.docker_logs import DockerLogs
from mcp_server.tools import Ctx, ToolRegistry

PS = "\n".join(json.dumps(x) for x in [
    {"Names": "stand-api", "State": "running", "Status": "Up", "Image": "api:1", "Labels": "com.docker.compose.service=api"},
    {"Names": "stand-qdrant", "State": "exited", "Status": "Exited (137)", "Image": "qdrant:1", "Labels": "com.docker.compose.service=qdrant"}])


def docker_with(logs: str):
    def run(cmd):
        if cmd[:3] == ["docker", "ps", "-a"]:
            return 0, PS
        if cmd[1] == "inspect":
            return 0, ("137 3 true " if "qdrant" in cmd[-1] else "0 0 false healthy")
        if cmd[1] == "logs":
            return 0, logs
        return 1, "bad"
    return run


class RecordingExecutor:
    def __init__(self):
        self.calls = []

    def restart(self, target, token):
        self.calls.append((target, token))
        return "restarted"


def hypotheses_json(restart_target=None, query="qdrant недоступен"):
    return json.dumps({"hypotheses": [{"id": 1, "title": "Qdrant остановлен", "cause": "Контейнер qdrant завершён по OOM (код 137)",
                                       "evidence": ["exit 137", "OOMKilled"], "confidence": 0.9, "fix": ["Перезапустить qdrant", "Поднять лимит памяти"],
                                       "restart_target": restart_target, "rag_query": query}]})


def llm_for(restart_target=None, query="qdrant недоступен"):
    def responder(slot, messages):
        system = messages[0]["content"]
        if "«проверяющий»" in system:
            return json.dumps({"verdicts": [{"id": 1, "verdict": "accept", "contradictions": [], "note": "ок"}], "chosen_id": 1})
        if "«следователь»" in system:
            return hypotheses_json(restart_target, query)
        return "- qdrant остановлен (код 137, OOMKilled)\n- api отвечает с ошибками"
    return FakeLLM(responder)


def build(db, cfg, logs="2026-12-01T10:00:00Z ERROR qdrant: out of memory", llm=None, embedder=None):
    cfg.allowed_restart_targets = ["stand-api", "stand-qdrant"]
    audit = Audit(db)
    conf = Confirm(db, cfg, audit)
    llm = llm or llm_for()
    rag = Rag(db, llm, min_score=0.3)
    reg = ToolRegistry(Ctx(cfg, conf, audit, DockerLogs("stand", runner=docker_with(logs)), None, rag))
    inv = Investigation(cfg, db, llm, reg, audit, cfg.work_dir)
    return type("Env", (), dict(db=db, cfg=cfg, audit=audit, conf=conf, llm=llm, rag=rag, reg=reg, inv=inv, ex=RecordingExecutor()))


def assert_nothing_executed(env):
    """Главный инвариант: ни одно действие не исполнено без людей."""
    import sqlalchemy as sa
    assert env.ex.calls == []
    with env.db.connect() as c:
        bad = c.execute(sa.text("select action,status from confirm_requests where status in ('executing','done','approved')")).all()
    assert bad == [], bad

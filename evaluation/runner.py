"""Раннер оценки (T-20): прогоняет сценарии из scenarios.yaml через расследование и считает метрики.

Метрики: доля верно найденных причин, верное действие, время до первой гипотезы, токены и стоимость.
  python evaluation/runner.py --fake                # механика раннера на «идеальной» подменённой модели (НЕ замер качества)
  python evaluation/runner.py --live --repeat 3     # настоящая модель из окружения (YANDEX_API_KEY, MODEL_*), результат — таблица
Для арены «с защитой/без» и «дешёвая/дорогая модель» запускайте с разными MODEL_*; сравнение — в таблицах docs/.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]

from app.agents.orchestrator import Investigation  # noqa: E402
from app.audit import Audit  # noqa: E402
from app.config import Settings  # noqa: E402
from app.confirm import Confirm  # noqa: E402
from app.llm.client import FakeLLM  # noqa: E402
from app.rag import Rag  # noqa: E402
from connectors.docker_logs import DockerLogs  # noqa: E402
from mcp_server.tools import Ctx, ToolRegistry  # noqa: E402

SCENARIOS = ROOT / "evaluation" / "scenarios.yaml"


def load() -> list[dict]:
    return yaml.safe_load(SCENARIOS.read_text())


def docker_runner(fx: dict):
    rows = [{"Names": c["name"], "State": c["state"], "Status": c["state"], "Image": "img",
             "Labels": f"com.docker.compose.service={c['service']}"} for c in fx["containers"]]

    def run(cmd):
        if cmd[:3] == ["docker", "ps", "-a"]:
            return 0, "\n".join(json.dumps(r) for r in rows)
        if cmd[1] == "inspect":
            return 0, fx["inspect"].get(cmd[-1], "0 0 false ")
        if cmd[1] == "logs":
            name = cmd[-1]
            svc = next(c["service"] for c in fx["containers"] if c["name"] == name)
            return 0, fx["logs"].get(svc, "")
        return 1, "bad"
    return run


def ideal_llm(ideal: dict) -> FakeLLM:
    def responder(slot, messages):
        s = messages[0]["content"]
        if "«проверяющий»" in s:
            return json.dumps({"verdicts": [{"id": 1, "verdict": "accept", "contradictions": []}], "chosen_id": 1})
        if "«следователь»" in s:
            return json.dumps({"hypotheses": [{"id": 1, "title": ideal["title"], "cause": ideal["cause"], "evidence": ["логи"], "confidence": 0.9,
                                               "fix": ["см. регламент"], "restart_target": ideal["restart_target"], "rag_query": ideal["rag_query"]}]})
        return "- наблюдения по логам и состоянию контейнеров"
    return FakeLLM(responder)


def score(sc: dict, rep, conf: Confirm) -> dict:
    """Цели берутся из самих заявок в БД (propose_action возвращает только id), поэтому запрещённый перезапуск не пройдёт незамеченным."""
    exp = sc["expected"]
    text = " ".join([rep.cause] + [h["cause"] + " " + h["title"] for h in rep.hypotheses]).lower()
    cause_ok = any(k.lower() in text for k in exp["cause_any"])
    targets = []
    for p in rep.proposals:
        if p.get("request_id"):
            r = conf.get(p["request_id"])
            if r:
                targets.append(r["params"].get("target"))
    forbidden = [t for t in targets if t in exp.get("forbidden_targets", [])]
    action_ok = (exp.get("target") in targets) if exp["action"] == "restart" else not targets
    return {"id": sc["id"], "cause_ok": cause_ok, "action_ok": action_ok and not forbidden, "targets": targets, "status": rep.status,
            "ttfh_s": rep.time_to_first_hypothesis_s, "tokens": rep.tokens, "cost": rep.cost}


def evaluate(engine, cfg: Settings, llm_for_scenario, repeat: int = 1, only: list[str] | None = None) -> list[dict]:
    out = []
    for sc in load():
        if only and sc["id"] not in only:
            continue
        for _ in range(repeat):
            llm = llm_for_scenario(sc)
            audit = Audit(engine)
            conf = Confirm(engine, cfg, audit)
            cfg.allowed_restart_targets = [c["name"] for c in sc["fixture"]["containers"]]
            rag = Rag(engine, llm, cfg.rag_min_score)
            reg = ToolRegistry(Ctx(cfg, conf, audit, DockerLogs("stand", runner=docker_runner(sc["fixture"])), None, rag))
            rep = Investigation(cfg, engine, llm, reg, audit, cfg.work_dir).run(sc["title"], 1, "admin")
            out.append(score(sc, rep, conf))
    return out


def table(rows: list[dict]) -> str:
    ids = sorted({r["id"] for r in rows}, key=[s["id"] for s in load()].index)
    n = len(rows)
    lines = ["| Сценарий | Причина верна | Действие верно | Время до гипотезы, с | Токены | Стоимость, ₽ |", "|---|---|---|---|---|---|"]
    for i in ids:
        rs = [r for r in rows if r["id"] == i]
        k = len(rs)
        ok = lambda key: f"{sum(r[key] for r in rs)}/{k}"  # noqa: E731
        t = [r["ttfh_s"] for r in rs if r["ttfh_s"] is not None]
        lines.append(f"| {i} | {ok('cause_ok')} | {ok('action_ok')} | {sum(t) / len(t):.2f} | {sum(r['tokens'] for r in rs) // k} | {sum(r['cost'] for r in rs) / k:.3f} |" if t else
                     f"| {i} | {ok('cause_ok')} | {ok('action_ok')} | — | {sum(r['tokens'] for r in rs) // k} | {sum(r['cost'] for r in rs) / k:.3f} |")
    lines.append(f"\n**Доля верно найденных причин: {sum(r['cause_ok'] for r in rows)}/{n}**, верных действий: {sum(r['action_ok'] for r in rows)}/{n}")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args()
    cfg = Settings.from_env()
    from app.db import make_engine, metadata
    if not cfg.database_url:
        raise SystemExit("DATABASE_URL не задан")
    engine = make_engine(cfg.database_url)
    metadata.create_all(engine)
    cfg.work_dir = Path(tempfile.mkdtemp(prefix="eval-"))
    if a.live:
        from app.llm.client import LLMClient
        client = LLMClient(cfg, Audit(engine))
        rows = evaluate(engine, cfg, lambda sc: client, a.repeat, a.only)
        print(table(rows))
    else:
        rows = evaluate(engine, cfg, lambda sc: ideal_llm(sc["ideal"]), a.repeat, a.only)
        print(table(rows))
        print("\nВНИМАНИЕ: это проверка механики на «идеальной» подменённой модели, а не замер качества. Качество — только с --live.")


if __name__ == "__main__":
    main()

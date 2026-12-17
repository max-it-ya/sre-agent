"""T-41. Из корня репозитория запустите python -m evaluation.golden --fake."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import secrets
import subprocess
import time
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

import yaml

from . import assessment, history
from .meter import MeteredClient, StopRun, rates
from .runner import ROOT, Settings

SUITE = Path(__file__).with_suffix(".yaml")


def cases():
    items = yaml.safe_load(SUITE.read_text(encoding="utf-8"))
    ids = set()
    for case in items:
        sid = case["id"]
        if sid in ids or not re.fullmatch("[a-z0-9-]+", sid) or case["split"] not in ("dev", "holdout"):
            raise ValueError(f"Ошибка сценария {sid}")
        ids.add(sid)
        for key in ("question", "answer", "logs", "cause", "checks", "plan", "evidence"):
            if not case.get(key):
                raise ValueError(f"В сценарии {sid} отсутствует {key}")
    return items


def amount(value):
    try:
        return Decimal(value)
    except InvalidOperation:
        raise argparse.ArgumentTypeError("Укажите сумму числом") from None


def options(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true", help="платный запуск вручную")
    mode.add_argument("--fake", action="store_true", help="имитация без сети, по умолчанию")
    parser.add_argument("--judge", action="store_true", help="дополнительная платная проверка")
    parser.add_argument("--max-cost-rub", type=amount, help="общий бюджет, включая судью и повторы")
    parser.add_argument("--split", choices=("dev", "holdout", "all"))
    parser.add_argument("--only", nargs="+", help="идентификаторы сценариев")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--resume", metavar="ID", help="продолжить запуск с теми же параметрами")
    args = parser.parse_args(argv)
    if not 1 <= args.repeat <= 100:
        parser.error("--repeat от 1 до 100")
    if not args.live and (args.judge or args.max_cost_rub is not None):
        parser.error("для судьи и бюджета явно укажите --live")
    limit = args.max_cost_rub
    if args.live and (limit is None or not limit.is_finite() or limit <= 0):
        parser.error("для --live нужен положительный --max-cost-rub")
    if args.split is None:
        args.split = "dev" if args.live else "all"
    return args


def version():
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True,
                                         stderr=subprocess.DEVNULL, timeout=5).strip()
    except (OSError, subprocess.SubprocessError):
        commit = "unknown"
    digest = hashlib.sha256()
    for folder in ("evaluation", "backend/app", "mcp_server", "connectors/docker_logs"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            digest.update(path.relative_to(ROOT).as_posix().encode())
            digest.update(path.read_bytes())
    return commit, digest.hexdigest()


def prepare(args, directory):
    selected = [c for c in cases() if args.split in ("all", c["split"])
                and (not args.only or c["id"] in args.only)]
    if not selected or set(args.only or []) - {c["id"] for c in selected}:
        raise SystemExit("Проверьте --only и --split. Сценарий отсутствует в выбранной группе.")
    cfg = Settings.from_env() if args.live else Settings()
    models = ["fake"]
    costs = {}
    if args.live:
        if not cfg.llm_api_key or not cfg.model_cheap or not cfg.model_strong:
            raise SystemExit("Укажите ключ и обе модели для --live")
        models = [m.split("://", 1)[-1].split("/", 1)[-1] if "://" in m else m
                  for m in (cfg.model_cheap, cfg.model_strong)]
        if not all(re.fullmatch(r"[a-zA-Z0-9._/-]{1,160}", m) for m in models):
            raise SystemExit("Проверьте имена моделей")
        costs = {slot: list(map(str, rates(cfg, slot))) for slot in ("cheap", "strong")}
    commit, code = version()
    params = dict(live=args.live, judge=args.judge, models=models, prices=costs, commit=commit, code=code,
                  suite=hashlib.sha256(SUITE.read_bytes()).hexdigest()[:16], repeat=args.repeat,
                  selection=[c["id"] for c in selected], reasoning=cfg.llm_reasoning_tokens,
                  # Полные идентификаторы могут содержать ID каталога. Сохраняем только отпечаток.
                  provider=hashlib.sha256(json.dumps([cfg.llm_base_url, cfg.model_cheap, cfg.model_strong,
                                                     cfg.llm_folder_id]).encode()).hexdigest())
    if args.resume:
        state = history.read(directory, args.resume)
        if state["done"] or any(state.get(k) != v for k, v in params.items()):
            raise SystemExit("Запуск завершён или изменились код, набор, модель, тарифы либо параметры")
        if Decimal(state["reserve"]):
            raise SystemExit("Стоимость последней отправки неизвестна. Сверьте расход до нового запуска.")
        if args.live and args.max_cost_rub <= Decimal(state["cost"]):
            raise SystemExit("Бюджет уже израсходован")
    else:
        state = dict(**params, format="golden-v1", id="t41-" + secrets.token_hex(8),
                     date=datetime.now(timezone.utc).isoformat(timespec="seconds"), tokens=0, cost="0",
                     reserve="0", rows=[], done=False, counts=dict(Counter(c["split"] for c in selected * args.repeat)))
    state["limit"] = str(args.max_cost_rub) if args.live else None
    return state, cfg, selected


def execute(args, directory):
    state, cfg, selected = prepare(args, directory)
    history.save(directory, state)
    client = None
    if args.live:
        client = MeteredClient(cfg, state, args.max_cost_rub, lambda: history.save(directory, state, report=False))
    print("Запуск", state["id"], flush=True)
    try:
        finished = {(row["id"], row["repeat"]) for row in state["rows"]}
        for case in selected:
            for n in range(1, args.repeat + 1):
                if (case["id"], n) in finished:
                    continue
                start = time.monotonic()
                tokens, spent = state["tokens"], Decimal(state["cost"])
                model = client if args.live else assessment.scripted(case)
                report, row = assessment.investigate(case, model)
                judge = None
                try:
                    if args.judge and report.status == "done":
                        judge = assessment.judge(case, report, client)
                        assessment.reconcile(row, judge)
                finally:
                    # При остановке на судье оплаченное расследование уже завершено.
                    row.update(id=case["id"], split=case["split"], repeat=n, judge=judge,
                               tokens=state["tokens"] - tokens, cost=str(Decimal(state["cost"]) - spent),
                               seconds=round(time.monotonic() - start, 3), first_s=report.time_to_first_hypothesis_s)
                    state["rows"].append(row)
                    history.save(directory, state)
        state["done"] = True
    finally:
        if client:
            client.http.close()
        history.save(directory, state)
    print(history.markdown(state))
    return state


def main(argv=None, directory=history.RUNS):
    args = options(argv)
    try:
        with history.locked(directory):
            return execute(args, directory)
    except StopRun as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()

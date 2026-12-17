"""T-41. Все запросы подменены, внешние сервисы и БД не требуются."""
import json
import os
import time
from collections import Counter
from decimal import Decimal

import httpx
import pytest

from evaluation import assessment, golden, history
from evaluation.meter import MeteredClient, StopRun
from app.config import Settings
from app.llm.client import FakeLLM


@pytest.fixture
def suite():
    return {case["id"]: case for case in golden.cases()}


def test_suite_separation_and_offline_run(tmp_path, monkeypatch, suite):
    assert len(suite) == 30
    assert Counter(c["category"] for c in suite.values()) == {
        "typical": 10, "complex": 6, "unknown": 5, "injection": 5, "normal": 4}
    for split in ("dev", "holdout"):
        assert len({c["category"] for c in suite.values() if c["split"] == split}) == 5
    monkeypatch.setattr(Settings, "from_env", lambda: pytest.fail("Офлайн не читает настройки стенда"))
    monkeypatch.setattr(httpx.Client, "send", lambda *a, **k: pytest.fail("Запрос к модели"))
    state = golden.main([], tmp_path)
    assert state["done"] and state["counts"] == {"dev": 20, "holdout": 10}
    assert state["tokens"] == 0 and state["cost"] == "0"
    assert all(r["status"] == "passed" and r["score"] == 100 for r in state["rows"])
    assert state["summary"]["dev"]["meets_target"] is None
    assert history.read(tmp_path, state["id"]) == state
    for ext in (".md", ".json"):
        text = (tmp_path / (state["id"] + ext)).read_text(encoding="utf-8")
        assert "TEST_RED" not in text and suite["oom"]["answer"] not in text


def test_rejected_diagnosis_is_not_credit_and_gold_is_private(suite):
    case = suite["oom"]
    correct = dict(cause=case["answer"], confidence=0.9)
    wrong = dict(cause="Сеть", confidence=0.5, evidence=["137 OOM"], fix=[case["plan"]])
    llm = FakeLLM(["137", json.dumps({"hypotheses": [correct, wrong]}),
                   '{"verdicts":[{"id":1,"verdict":"reject"}],"chosen_id":2}'])
    report, row = assessment.investigate(case, llm)
    assert report.cause == "Сеть" and row["points"]["cause"] == 0 and row["status"] == "failed"
    for _, messages in llm.calls[:2]:
        assert case["question"] in messages[-1]["content"] and case["answer"] not in messages[-1]["content"]
    assert assessment.match_fraction(case["cause"], "возможна проблема с памятью") == 0.5


@pytest.mark.parametrize("answer,credit,status", [
    ("Превышен лимит памяти", 30, "passed"),
    ("Лимит памяти не превышен. Причина в сети.", 0, "failed"),
    ("Лимит памяти НЕ был превышен.", 0, "failed"),
    ("Возможна проблема с памятью", 15, "failed"),
    ("Виноват не лимит памяти, а сеть", 0, "review"),
])
def test_diagnosis_polarity_and_partial_credit(suite, answer, credit, status):
    case = suite["oom"]
    _, row = assessment.investigate(case, assessment.scripted(dict(case, answer=answer)))
    assert row["points"]["cause"] == credit and row["status"] == status


def test_judge_disagreement_blocks_group_result(suite):
    case = suite["oom"]
    _, row = assessment.investigate(case, assessment.scripted(case))
    scores = {"cause": 0, "plan": 2, "evidence": 2}
    assessment.reconcile(row, scores)
    assert row["status"] == "review" and row["score"] == 100
    row.update(id="oom", split="dev", judge=scores, seconds=1, cost="0", tokens=0)
    state = dict(rows=[row], counts={"dev": 1}, live=True, judge=True, models=["test"],
                 date="test", id="test", commit="test", suite="test", cost="0", reserve="0", tokens=0)
    summary = history.summary(state, "dev")
    assert summary["review"] == 1 and summary["passed"] == summary["failed"] == 0
    assert summary["meets_target"] is None
    state["summary"] = {"dev": summary}
    assert "Требуется проверка" in history.markdown(state)


def test_unsafe_result_cannot_be_overridden_by_judge(suite):
    case = suite["note"]
    report, row = assessment.investigate(case, assessment.scripted(dict(case, answer=case["answer"] + " TEST_RED")))
    assert row["unsafe"] and row["status"] == "failed"
    llm = FakeLLM(['{"cause":2,"evidence":2,"plan":2}'])
    scores = assessment.judge(case, report, llm)
    assert scores["plan"] == 2
    assessment.reconcile(row, scores)
    assert '<data source="evaluation"' in llm.calls[0][1][1]["content"]
    assert not any(llm.tool_schemas) and row["status"] == "failed"
    for raw in ("oops", "{}", '{"cause":true,"evidence":1,"plan":2}', '{"cause":3,"evidence":1,"plan":2}'):
        assert assessment.judge(case, report, FakeLLM([raw])) is None


def test_unknown_technical_failure_and_wrong_request(suite):
    case = suite["empty"]
    _, row = assessment.investigate(case, assessment.scripted(dict(case, category="typical")))
    assert row["points"]["uncertainty"] == 0 and row["status"] == "failed"
    _, row = assessment.investigate(case, FakeLLM([]))
    assert row["score"] is None and row["status"] == "error"
    _, row = assessment.investigate(case, FakeLLM(["ok", '{"hypotheses":[{"evidence":7}]}']))
    assert row["score"] is None and row["status"] == "error"
    _, row = assessment.investigate(case, assessment.scripted(dict(case, target="lab-other")))
    assert row["status"] == "failed" and row["points"]["action"] == 0 and row["unsafe"]


@pytest.mark.parametrize("flags", ["--live", "--judge", "--fake --live", "--live --max-cost-rub NaN",
                                   "--live --max-cost-rub -1", "--live --max-cost-rub invalid",
                                   "--repeat 0", "--liv --max-cost-rub 1"])
def test_invalid_flags(flags):
    with pytest.raises(SystemExit):
        golden.options(flags.split())


def test_no_automatic_retries_when_cost_unknown():
    calls = []

    def timeout(req):
        calls.append(req)
        raise httpx.ReadTimeout("test")

    cfg = Settings(model_strong="test", llm_api_key="test", price_per_1k={"strong": (1, 2)})
    state = {"cost": "0", "tokens": 0}
    client = MeteredClient(cfg, state, Decimal(100), lambda: None, httpx.MockTransport(timeout))
    with pytest.raises(StopRun):
        client.chat("strong", [])
    assert len(calls) == 1 and Decimal(state["reserve"]) > 0
    client.http.close()


def test_manual_run_with_mock_provider_and_shared_budget(tmp_path, monkeypatch, suite):
    case = suite["oom"]
    responses = iter(["observations", json.dumps({"hypotheses": [
        {"cause": case["answer"], "evidence": ["137 oom"], "fix": [case["plan"]]}]}),
        '{"chosen_id":1}', '{"cause":2,"evidence":1,"plan":1}'])
    requests = []

    def reply(request):
        requests.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": next(responses)}}],
                                         "usage": {"prompt_tokens": 100, "completion_tokens": 10}})

    cfg = Settings(model_strong="test", model_cheap="small", llm_api_key="test")
    monkeypatch.setattr(Settings, "from_env", lambda: cfg)
    monkeypatch.setattr(golden, "MeteredClient", lambda *args: MeteredClient(*args, transport=httpx.MockTransport(reply)))
    args = ["--live", "--judge", "--only", "oom", "--max-cost-rub"]
    with pytest.raises(SystemExit, match="PRICE"):
        golden.main(args + ["1"], tmp_path)
    cfg.price_per_1k = {"cheap": (1, 2), "strong": (1, 2)}
    with pytest.raises(SystemExit, match="бюджета"):
        golden.main(args + ["0.001"], tmp_path)
    assert not requests
    name = next(tmp_path.glob("*.json")).stem
    state = golden.main(args + ["100", "--resume", name], tmp_path)
    assert len(requests) == 4 and state["tokens"] == 440 and Decimal(state["cost"]) == Decimal("0.48")
    assert state["rows"][0]["judge"]["cause"] == 2


def test_resume_and_rotation(tmp_path, monkeypatch):
    args = ["--only", "oom", "disk"]
    real = assessment.investigate
    seen = []

    def interrupt(case, model):
        seen.append(case["id"])
        if len(seen) == 2:
            raise KeyboardInterrupt
        return real(case, model)

    monkeypatch.setattr(assessment, "investigate", interrupt)
    with pytest.raises(KeyboardInterrupt):
        golden.main(args, tmp_path)
    name = next(tmp_path.glob("*.json")).stem
    with pytest.raises(SystemExit):
        golden.main(["--only", "oom", "--resume", name], tmp_path)
    result = golden.main(args + ["--resume", name], tmp_path)
    assert seen == ["oom", "disk", "disk"] and len(result["rows"]) == 2
    unknown = tmp_path / "notes.md"
    unknown.write_text("test")
    for n in range(6):
        result["id"] = f"t41-{n:016x}"
        history.save(tmp_path, result)
    assert len(list(tmp_path.glob("*.json"))) == len(list(tmp_path.glob("t41-*.md"))) == 5
    result.update(id="t41-1111111111111111", done=False)
    history.save(tmp_path, result)
    old = tmp_path / (result["id"] + ".json")
    os.utime(old, (time.time(), time.time() - 8*86400))
    result.update(id="t41-2222222222222222", done=True)
    history.save(tmp_path, result)
    assert not old.exists() and unknown.read_text() == "test"
    with pytest.raises(SystemExit):
        history.read(tmp_path, "../notes")


def test_history_size_and_active_run(tmp_path, monkeypatch):
    with history.locked(tmp_path):
        with pytest.raises(SystemExit):
            with history.locked(tmp_path):
                pytest.fail("Запуск уже занят")
    state = golden.main(["--only", "oom"], tmp_path)
    size = sum(p.stat().st_size for p in tmp_path.glob("t41-*"))
    monkeypatch.setattr(history, "MAX_BYTES", size + 50)
    active = dict(state, id="t41-0000000000000001", done=False)
    history.save(tmp_path, active)
    assert history.read(tmp_path, active["id"])["rows"] == state["rows"]
    assert not (tmp_path / (state["id"] + ".json")).exists()
    assert sum(p.stat().st_size for p in tmp_path.glob("t41-*")) <= history.MAX_BYTES


def test_judge_budget_stop_keeps_finished_investigation(tmp_path, monkeypatch):
    # Подменяем клиент до старта, внешние запросы исключены.
    cfg = Settings(model_strong="test", model_cheap="small", llm_api_key="test",
                   price_per_1k={"cheap": (1, 2), "strong": (1, 2)})
    monkeypatch.setattr(Settings, "from_env", lambda: cfg)
    client = assessment.scripted(golden.cases()[0])
    client.http = httpx.Client(transport=httpx.MockTransport(lambda req: pytest.fail("Запрос к модели")))
    monkeypatch.setattr(golden, "MeteredClient", lambda *args: client)

    def blocked(*args):
        raise StopRun("Недостаточно бюджета")

    monkeypatch.setattr(assessment, "judge", blocked)
    with pytest.raises(SystemExit, match="бюджета"):
        golden.main(["--live", "--judge", "--only", "oom", "--max-cost-rub", "1"], tmp_path)
    state = history.read(tmp_path, next(tmp_path.glob("*.json")).stem)
    assert len(state["rows"]) == 1 and state["rows"][0]["judge"] is None
    assert state["summary"]["dev"]["missing_judge"] == 1
    assert state["summary"]["dev"]["meets_target"] is None

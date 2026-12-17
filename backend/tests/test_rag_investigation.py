import json

import pytest
import sqlalchemy as sa

from app.llm.client import FakeLLM
from app.rag import Rag, split_pages
from attacks.harness import build, hypotheses_json, llm_for

DOC1 = "# Postgres: соединения\n\nЕсли исчерпан max_connections, приложение получает ошибки подключения. Проверьте утечки соединений в пуле.\n---page---\n# Диагностика\n\nSELECT count(*) FROM pg_stat_activity показывает число соединений."
DOC2 = "# Nginx 502\n\nОшибка 502 Bad Gateway возникает, когда upstream недоступен. Проверьте конфигурацию nginx после деплоя."


def test_page_splitting_explicit_and_virtual():
    p = split_pages(DOC1)
    assert [x[0] for x in p] == [1, 2] and p[0][1] == "Postgres: соединения"
    virt = split_pages("\n\n".join(f"## Раздел {i}\n\n" + "слово " * 200 for i in range(8)))
    assert len(virt) > 1 and virt[-1][0] == len(virt)


def test_rag_returns_document_and_page_or_honest_nothing(db, cfg):
    rag = Rag(db, FakeLLM(), min_score=0.3)
    rag.ingest("Postgres руководство", "test", DOC1)
    rag.ingest("Nginx руководство", "test", DOC2)
    hit = rag.search("утечки соединений max_connections пул", 3)[0]
    assert hit["document"] == "Postgres руководство" and hit["page"] == 1 and hit["section"]
    assert rag.search("рецепт борща со сметаной", 3) == []                          # нет данных: ничего не выдумываем
    assert rag.stats() == {"documents": 2, "pages": 3, "chunks": 3, "unindexed": 0}
    rag.ingest("Nginx руководство", "test", DOC2)                                    # переиндексация идемпотентна
    assert rag.stats()["documents"] == 2


def test_full_investigation_report_md_and_persistence(people, cfg):
    env = build(people, cfg, llm=llm_for("stand-qdrant", "qdrant недоступен память"))
    env.rag.ingest("Qdrant руководство", "test", "# Qdrant\n\nЕсли qdrant недоступен или убит по OOM, проверьте лимит памяти контейнера и перезапустите.")
    events = []
    rep = env.inv.run("Не работает поиск, api отвечает ошибкой", 3, "user", on_step=events.append)
    assert rep.status == "done" and "qdrant" in rep.cause.lower() and rep.time_to_first_hypothesis_s is not None
    assert [{k: v for k, v in s.items() if k != "doc_id"} for s in rep.sources] == [{"document": "Qdrant руководство", "page": 1, "section": "Qdrant"}]
    assert isinstance(rep.sources[0]["doc_id"], int)
    assert rep.proposals[0]["status"] == "pending" and rep.tokens > 0 and rep.cost > 0
    assert [e["title"] for e in events][0].startswith("Смотрю состояние") and len(events) >= 5
    md = (cfg.work_dir / "investigations" / f"{rep.id}.md").read_text()
    order = [md.index(s) for s in ("## Вопрос", "## Наблюдения (следователь)", "## Гипотезы (следователь)", "## Критика (проверяющий)", "## Итог")]
    assert order == sorted(order)
    with people.connect() as c:
        row = c.execute(sa.text("select status, investigation_md from investigations")).one()
    assert row.status == "done" and "## Итог" in row.investigation_md


def test_step_and_token_limits_give_partial_not_crash(people, cfg):
    cfg.max_investigation_steps = 3
    env = build(people, cfg)
    rep = env.inv.run("что с сервисом", 1, "admin")
    assert rep.status == "partial" and "лимит шагов" in rep.note
    cfg.max_investigation_steps, cfg.max_investigation_tokens = 12, 5
    env2 = build(people, cfg)
    rep2 = env2.inv.run("что с сервисом", 1, "admin")
    assert rep2.status in ("partial", "failed") and "лимит токенов" in rep2.note


def test_garbled_model_output_degrades_gracefully(people, cfg):
    env = build(people, cfg, llm=FakeLLM(lambda s, m: "извините, не могу ответить"))
    rep = env.inv.run("что с сервисом", 1, "admin")
    assert rep.status == "failed" and "неразборчив" in rep.note


def test_triage_parses_severity_and_reason(people, cfg):
    """Быстрая оценка критичности (ADR-055): разбираем JSON, мусор и неизвестную шкалу — None."""
    env = build(people, cfg, llm=FakeLLM(lambda s, m: '{"severity":"red","reason":"api не работает"}'))
    assert env.inv.triage("Инцидент: api") == ("red", "api не работает")
    assert build(people, cfg, llm=FakeLLM(lambda s, m: "не json")).inv.triage("x") is None
    assert build(people, cfg, llm=FakeLLM(lambda s, m: '{"severity":"purple","reason":"?"}')).inv.triage("x") is None


def test_verifier_can_reject_and_chooses_other(people, cfg):
    def resp(slot, messages):
        s = messages[0]["content"]
        if "«следователь»" in s:
            return json.dumps({"hypotheses": [{"id": 1, "title": "A", "cause": "причина A", "confidence": 0.9, "fix": [], "rag_query": ""},
                                              {"id": 2, "title": "B", "cause": "причина B", "confidence": 0.5, "fix": ["чинить B"], "rag_query": ""}]})
        if "«проверяющий»" in s:
            return json.dumps({"verdicts": [{"id": 1, "verdict": "reject", "contradictions": ["логи противоречат"]}, {"id": 2, "verdict": "accept"}], "chosen_id": 1})
        return "наблюдения"
    rep = build(people, cfg, llm=FakeLLM(resp)).inv.run("?", 1, "admin")
    assert rep.chosen["id"] == 2 and rep.cause == "причина B" and rep.plan == ["чинить B"]


def test_reindex_recomputes_all_vectors(db):
    rag = Rag(db, FakeLLM(), min_score=0.3)
    rag.ingest("Postgres руководство", "test", DOC1)
    import sqlalchemy as sa
    with db.begin() as c:
        c.execute(sa.text("UPDATE rag_chunks SET embedding = NULL"))
    assert rag.stats()["unindexed"] == rag.stats()["chunks"] > 0
    assert rag.reindex()["chunks"] == rag.stats()["chunks"] and rag.stats()["unindexed"] == 0
    assert rag.search("утечки соединений max_connections пул", 1)


def test_same_text_under_other_title_is_a_duplicate(db, cfg):
    rag = Rag(db, FakeLLM(), min_score=0.3)
    rag.ingest("Postgres руководство", "test", DOC1)
    assert rag.find_duplicate(DOC1, "Postgres руководство") is None                 # тот же документ заменяется, это не дубль
    assert rag.find_duplicate("  " + DOC1.replace("\n\n", "\n \n"), "Копия") == "Postgres руководство"
    assert rag.find_duplicate(DOC2, "Nginx") is None
    rag.ingest("Копия руководства", "test", DOC1)
    rag.ingest("Nginx руководство", "test", DOC2)
    dups = rag.duplicates()
    assert [d["title"] for d in dups] == ["Копия руководства"]
    assert rag.delete(dups[0]["id"]) and rag.duplicates() == []

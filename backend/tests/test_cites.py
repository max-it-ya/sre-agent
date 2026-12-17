from app.cites import annotate

CH = {11: "<data>Проверьте параметр maxmemory-policy и объём used_memory: при нехватке памяти Redis включает политику вытеснения ключей.</data>",
      22: "<data>Если контейнер api упал, помогает рестарт контейнера после проверки логов.</data>"}


def test_marks_go_under_matching_paragraphs_and_items():
    text = "Проверьте политику вытеснения ключей и объём used_memory в Redis.\n\n- Для api помогает рестарт контейнера после проверки логов.\n- Погода сегодня хорошая.\n"
    out = annotate(text, CH)
    assert "Redis. [#11]" in out
    assert "проверки логов. [#22]" in out
    assert "хорошая. [#" not in out


def test_existing_marks_code_and_headings_untouched():
    text = "# Политика вытеснения ключей памяти\n\nУже стоит метка вытеснения ключей памяти [#22].\n\n```\nпроверьте политику вытеснения ключей памяти\n```\n"
    assert annotate(text, CH) == text


def test_no_sources_no_changes():
    assert annotate("текст", {}) == "текст"


def test_collect_keeps_chunk_text_out_of_sources():
    from app.agents.loop import AgentResult, ToolAgent
    out = AgentResult()
    ToolAgent._collect(out, "rag_search", {"hits": [{"chunk_id": 5, "doc_id": 1, "document": "Д", "page": 1, "section": "", "data": "<data>текст</data>"}]})
    assert out.chunk_texts == {5: "<data>текст</data>"} and "data" not in out.sources[0]

import httpx
import pytest

from app.audit import Audit
from app.config import Settings
from app.llm.client import Budget, BudgetExceeded, FakeLLM, LLMClient, LLMError


def make(cfg_kw=None, handler=None, audit=None):
    kw = dict(llm_api_key="k" * 20, llm_folder_id="b1gfolder", model_cheap="yandexgpt-lite", model_strong="yandexgpt",
              model_embed="text-search-doc", price_per_1k={"cheap": (0.2, 0.4)}, llm_max_retries=2)
    cfg = Settings(**{**kw, **(cfg_kw or {})})
    sleeps = []
    return LLMClient(cfg, audit, httpx.MockTransport(handler), sleep=sleeps.append), sleeps


def ok(text="привет", pin=11, pout=7):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": pin, "completion_tokens": pout}})


def test_chat_request_shape_usage_and_cost():
    seen = {}

    def h(req):
        seen.update(url=str(req.url), auth=req.headers["authorization"], folder=req.headers["x-folder-id"], body=req.read())
        return ok()
    c, _ = make(handler=h)
    r = c.chat("cheap", [{"role": "user", "content": "hi"}], json_mode=True)
    assert seen["url"].endswith("/v1/chat/completions") and seen["auth"] == "Bearer " + "k" * 20 and seen["folder"] == "b1gfolder"
    assert b"gpt://b1gfolder/yandexgpt-lite" in seen["body"] and b"json_object" in seen["body"]
    assert (r.text, r.tokens_in, r.tokens_out) == ("привет", 11, 7) and r.cost == round(11 / 1000 * 0.2 + 7 / 1000 * 0.4, 4)


def test_retries_transient_errors_with_backoff_then_succeeds():
    n = {"i": 0}

    def h(req):
        n["i"] += 1
        return httpx.Response(503) if n["i"] < 3 else ok()
    c, sleeps = make(handler=h)
    assert c.chat("cheap", [{"role": "user", "content": "x"}]).text == "привет" and n["i"] == 3 and sleeps == [0.5, 1.0]


def test_gives_up_after_limit_and_does_not_retry_client_errors():
    n = {"i": 0}

    def h(req):
        n["i"] += 1
        return httpx.Response(500)
    c, _ = make(handler=h)
    with pytest.raises(LLMError, match="недоступна"):
        c.chat("cheap", [{"role": "user", "content": "x"}])
    assert n["i"] == 3
    n["i"] = 0
    c2, _ = make(handler=lambda r: (n.__setitem__("i", n["i"] + 1), httpx.Response(400))[1])
    with pytest.raises(LLMError, match="отклонён"):
        c2.chat("cheap", [{"role": "user", "content": "x"}])
    assert n["i"] == 1
    c3, _ = make(handler=lambda r: httpx.Response(403))
    with pytest.raises(LLMError, match="ключ"):
        c3.chat("cheap", [{"role": "user", "content": "x"}])


def test_timeout_is_handled_as_transient():
    def h(req):
        raise httpx.ReadTimeout("slow")
    c, sleeps = make(handler=h)
    with pytest.raises(LLMError, match="тайм-аут"):
        c.chat("cheap", [{"role": "user", "content": "x"}])
    assert len(sleeps) == 2


def test_budget_blocks_calls_and_counts_usage():
    c, _ = make(handler=lambda r: ok(pin=60, pout=50))
    b = Budget(100)
    c.chat("cheap", [{"role": "user", "content": "x"}], budget=b)
    assert b.used == 110
    with pytest.raises(BudgetExceeded):
        c.chat("cheap", [{"role": "user", "content": "x"}], budget=b)


def test_unconfigured_model_and_bad_payload():
    c, _ = make(handler=lambda r: httpx.Response(200, json={"oops": 1}))
    with pytest.raises(LLMError, match="неожиданный"):
        c.chat("cheap", [{"role": "user", "content": "x"}])
    cfg = Settings(llm_api_key="k" * 20)
    with pytest.raises(LLMError, match="не настроена"):
        LLMClient(cfg, None, httpx.MockTransport(lambda r: ok())).chat("strong", [{"role": "user", "content": "x"}])


def test_tokens_and_time_logged_without_secrets(db):
    c, _ = make(handler=lambda r: ok(), audit=Audit(db))
    c.chat("cheap", [{"role": "user", "content": "x"}], actor=7, label="investigate")
    import sqlalchemy as sa
    with db.connect() as conn:
        row = conn.execute(sa.text("select kind,name,tokens_in,tokens_out,detail::text d,duration_ms from audit_log")).one()
    assert (row.kind, row.name, row.tokens_in, row.tokens_out) == ("llm", "investigate", 11, 7) and "k" * 20 not in row.d


def test_embeddings_parsed_in_order():
    def h(req):
        return httpx.Response(200, json={"data": [{"index": 1, "embedding": [2.0]}, {"index": 0, "embedding": [1.0]}], "usage": {"prompt_tokens": 4}})
    c, _ = make(handler=h)
    assert c.embed(["a", "b"]) == [[1.0], [2.0]]


def test_fake_llm_scripted():
    f = FakeLLM(["один", "два"])
    assert f.chat("cheap", [{"role": "user", "content": "x"}]).text == "один" and f.chat("strong", [{"role": "user", "content": "y"}]).text == "два"


def test_chat_passes_tools_and_parses_tool_calls():
    seen = {}

    def h(req):
        seen["body"] = req.read()
        return httpx.Response(200, json={"choices": [{"finish_reason": "tool_calls", "message": {"content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "read_logs", "arguments": '{"service": "api"}'}}]}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3}})
    c, _ = make(handler=h)
    tools = [{"type": "function", "function": {"name": "read_logs", "parameters": {"type": "object", "properties": {}}}}]
    r = c.chat("cheap", [{"role": "user", "content": "hi"}], tools=tools)
    assert b'"tools"' in seen["body"] and b'"tool_choice"' in seen["body"] and b'"auto"' in seen["body"]
    assert r.text == "" and r.tool_calls and r.tool_calls[0].name == "read_logs" and r.tool_calls[0].args() == {"service": "api"}


def test_chat_without_tools_has_no_tool_payload_and_tolerates_garbage_calls():
    seen = {}

    def h(req):
        seen["body"] = req.read()
        return httpx.Response(200, json={"choices": [{"message": {"content": "привет", "tool_calls": [{"oops": 1}, 7]}}], "usage": {}})
    c, _ = make(handler=h)
    r = c.chat("cheap", [{"role": "user", "content": "hi"}])
    assert b'"tools"' not in seen["body"] and r.text == "привет" and r.tool_calls is None   # мусорные tool_calls молча пропускаются


def test_fake_llm_can_script_tool_calls():
    f = FakeLLM([{"tool_calls": [{"name": "read_logs", "arguments": {"service": "api"}}]}, {"text": "готово"}])
    r1 = f.chat("cheap", [{"role": "user", "content": "x"}], tools=[{"type": "function", "function": {"name": "read_logs"}}])
    assert r1.tool_calls[0].name == "read_logs" and r1.tool_calls[0].args() == {"service": "api"} and f.tool_schemas
    assert f.chat("cheap", [{"role": "user", "content": "y"}]).text == "готово"


def test_local_embeddings_use_own_server_prefixes_and_no_provider_key():
    seen = {}

    def h(req):
        seen.update(url=str(req.url), headers=dict(req.headers), body=req.read())
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1] * 384}], "usage": {"prompt_tokens": 3}})
    c, _ = make({"embed_base_url": "http://embeddings:80/v1"}, handler=h)
    c.cfg.model_embed = "intfloat/multilingual-e5-small"
    v = c.embed(["сеть упала"], kind="query")
    assert seen["url"] == "http://embeddings/v1/embeddings" and "x-folder-id" not in seen["headers"] and "authorization" not in seen["headers"]
    assert b"query: " in seen["body"] and b"gpt://" not in seen["body"] and len(v[0]) == 384


def test_local_embeddings_wrong_dimension_is_explained():
    c, _ = make({"embed_base_url": "http://embeddings:80/v1", "embed_dim": 384}, handler=lambda r: httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1] * 256}]}))
    with pytest.raises(LLMError, match="EMBED_DIM"):
        c.embed(["x"])
    st = c.embed_status()
    assert st["ok"] is False and "EMBED_DIM" in st["error"] and st["where"] == "свой сервер"


def test_embed_status_when_server_down():
    def h(req):
        raise httpx.ConnectError("down")
    c, _ = make({"embed_base_url": "http://embeddings:80/v1", "llm_max_retries": 0}, handler=h)
    assert c.embed_status()["ok"] is False

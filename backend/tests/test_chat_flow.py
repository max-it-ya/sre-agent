"""ADR-037: заявки из чата живут в чате, результат возвращается агенту, Telegram и трасса обновляются на месте."""
import time

import sqlalchemy as sa

from app.chat import Chat
from app.llm.client import FakeLLM
from app.notifications import Notifications
from app.auth.telegram import FakeGateway
from app.redact import mask, mask_obj
from attacks.harness import build

CMD = {"command": "echo token=abc123secret && df -h", "reason": "проверить диск"}


def make(people, cfg, script):
    env = build(people, cfg, llm=FakeLLM(script))
    chat = Chat(cfg, people, env.llm, env.rag, env.reg)
    chat.confirm = env.conf
    chat.sync_continuation = True
    env.conf.on_change = chat.on_request_change
    cid = chat.new_conversation(1)
    return env, chat, cid


def rows(db, cid):
    with db.connect() as c:
        return c.execute(sa.text("SELECT id, role, content, meta FROM messages WHERE conversation_id=:c ORDER BY id"), {"c": cid}).mappings().all()


def ask(chat, cid, text="проверь диск"):
    return chat.answer(cid, {"tg_id": 1, "role": "admin"}, text, lambda *_: None)


def finish_command(env, rid, output):
    env.conf.sign(rid, 1)
    env.conf.execute(env.conf.issue_token(rid), {"shell_exec": lambda params, token: output})


def test_chat_request_is_linked_to_conversation_and_trace_is_masked(people, cfg):
    env, chat, cid = make(people, cfg, [{"tool_calls": [{"name": "propose_command", "arguments": {**CMD, "_cid": "чужая"}}]}, {"text": "заявка создана"}])
    res = ask(chat, cid)
    rid = res["proposals"][0]["request_id"]
    assert env.conf.get(rid)["conversation_id"] == cid                      # чужое значение от модели отброшено
    trace = rows(people, cid)[-1]["meta"]["trace"]
    assert trace[0]["type"] == "request" and trace[0]["request_id"] == rid and trace[0]["name"] == "propose_command"
    assert "abc123secret" not in str(trace) and "token=***" in trace[0]["args"]["command"]


def test_result_returns_to_agent_with_any_outcome(people, cfg):
    env, chat, cid = make(people, cfg, [{"tool_calls": [{"name": "propose_command", "arguments": CMD}]}, {"text": "заявка создана"},
                                        {"text": "Диск заполнен на 91%, предлагаю почистить логи"}])
    rid = ask(chat, cid)["proposals"][0]["request_id"]
    finish_command(env, rid, "Use% 91 password=hunter2")
    rs = rows(people, cid)
    assert [r["role"] for r in rs] == ["user", "assistant", "event", "assistant"]
    assert rs[2]["meta"]["status"] == "done" and "hunter2" not in rs[2]["meta"]["result"] and "password=***" in rs[2]["meta"]["result"]
    assert rs[3]["content"].startswith("Диск заполнен")
    last = env.llm.calls[-1][1]                                             # агент увидел и вопрос, и свои действия, и результат
    text = "\n".join(str(m.get("content")) for m in last)
    assert "проверь диск" in text and "propose_command" in text and "Use% 91" in text and "hunter2" not in text
    assert '<data source="request:' in text or "<data source=\"request:" in text


def test_rejected_and_expired_also_return_to_agent_once(people, cfg):
    env, chat, cid = make(people, cfg, [{"tool_calls": [{"name": "propose_command", "arguments": CMD}]}, {"text": "заявка создана"}, {"text": "понял, не делаю"},
                                        {"tool_calls": [{"name": "propose_command", "arguments": {"command": "uptime"}}]}, {"text": "создал ещё"}, {"text": "время вышло"}])
    rid = ask(chat, cid)["proposals"][0]["request_id"]
    env.conf.reject(rid, 2)
    assert [r["meta"]["status"] for r in rows(people, cid) if r["role"] == "event"] == ["rejected"]
    chat.continue_after(rid)                                                # повторный вызов ничего не дублирует
    assert len([r for r in rows(people, cid) if r["role"] == "event"]) == 1
    rid2 = ask(chat, cid, "а теперь uptime")["proposals"][0]["request_id"]
    with people.begin() as c:
        c.execute(sa.text("UPDATE confirm_requests SET expires = now() - interval '1 minute' WHERE id=:i"), {"i": rid2})
    assert env.conf.expire_stale() == 1
    assert [r["meta"]["status"] for r in rows(people, cid) if r["role"] == "event"] == ["rejected", "expired"]


def test_continuation_chain_is_limited(people, cfg):
    script = [{"tool_calls": [{"name": "propose_command", "arguments": {"command": f"echo {i}"}}]} if i % 2 == 0 else {"text": "ещё"} for i in range(20)]
    env, chat, cid = make(people, cfg, script)
    ask(chat, cid)
    for _ in range(8):
        with people.connect() as c:
            pending = c.execute(sa.text("SELECT id FROM confirm_requests WHERE status='pending'")).scalars().all()
        if not pending:
            break
        env.conf.reject(pending[0], 2)
    events = [r for r in rows(people, cid) if r["role"] == "event"]
    assert len(events) == 4                                                  # лимит 3 продолжений, четвёртое событие записано без хода агента
    assert "лимит автоматических продолжений" in rows(people, cid)[-1]["content"]


def test_continuation_limit_comes_from_settings(people, cfg):
    cfg.chat_continuations = 1
    script = [{"tool_calls": [{"name": "propose_command", "arguments": {"command": f"echo {i}"}}]} if i % 2 == 0 else {"text": "ещё"} for i in range(20)]
    env, chat, cid = make(people, cfg, script)
    ask(chat, cid)
    for _ in range(8):
        with people.connect() as c:
            pending = c.execute(sa.text("SELECT id FROM confirm_requests WHERE status='pending'")).scalars().all()
        if not pending:
            break
        env.conf.reject(pending[0], 2)
    events = [r for r in rows(people, cid) if r["role"] == "event"]
    assert len(events) == 2 and "лимит автоматических продолжений" in rows(people, cid)[-1]["content"]


def test_stop_pauses_agent_and_continuations(people, cfg):
    script = [{"text": "ответ"}]
    env, chat, cid = make(people, cfg, script)
    assert chat.stop(cid) is False and chat._stops[cid].is_set()           # агент не работал: флаг просто стоит
    ask(chat, cid)                                                           # новое сообщение человека снимает паузу и агент отвечает
    assert not chat._stops[cid].is_set()
    assert rows(people, cid)[-1]["content"] == "ответ"
    chat._stops[cid].set()
    res = chat._agent(cid, 2, "admin", "ещё", lambda *_: None)             # с поднятым флагом агент не делает ни шага
    assert "Остановлено вами" in res["content"]


def test_redact_masks_secrets_but_keeps_plain_text():
    assert mask("PASSWORD=hunter2 ok") == "PASSWORD=*** ok"
    assert "abc" not in mask("curl -H 'Authorization: Bearer abcdefghijkl'") and "pw1" not in mask("postgres://u:pw1@h/db")
    assert mask("docker restart api") == "docker restart api"
    assert mask_obj({"api_key": "x", "cmd": "echo token=zzz", "n": [1]}) == {"api_key": "***", "cmd": "echo token=***", "n": [1]}


# ---- Telegram: сообщение живёт вместе с заявкой

def wait(cond, seconds=8):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.1)
    return False


def tg(people, cfg):
    env = build(people, cfg)
    gw = FakeGateway()
    n = Notifications(people, gw, env.conf, env.audit, "example.test", "k" * 40, None, False)
    env.conf.on_create, env.conf.on_change = n.request_created, n.request_changed
    n.start()
    return env, gw, n


def test_telegram_message_is_edited_through_the_life_of_a_request(people, cfg):
    env, gw, n = tg(people, cfg)
    try:
        rid = env.conf.create("restart", {"target": "stand-api"}, 3, "Перезапустить stand-api")["id"]
        assert wait(lambda: len(gw.sent) == 2)                                # оба админа получили сообщение с кнопками
        assert gw.sent[0]["buttons"] and "Подписей: 0 из 2" in gw.sent[0]["text"]
        env.conf.sign(rid, 1)
        assert wait(lambda: len(gw.edits) == 2)                               # у обоих обновился счётчик, кнопки остались
        assert "Подписей: 1 из 2" in gw.edits[-1]["text"] and gw.edits[-1]["buttons"]
        env.conf.sign(rid, 2)
        assert wait(lambda: any("Подтверждено, выполняется" in e["text"] for e in gw.edits))
        env.conf.execute(env.conf.issue_token(rid), {"restart": lambda p, t: "ok"})
        assert wait(lambda: sum("Выполнено" in e["text"] for e in gw.edits) == 2)
        done = [e for e in gw.edits if "Выполнено" in e["text"]]
        assert all(e["buttons"] is None for e in done) and {e["message_id"] for e in done} == {1, 2}
        assert len(gw.sent) == 2                                              # новых сообщений в ленте нет
    finally:
        n.close()


def test_callback_answers_with_popup_not_a_new_message_and_expiry_updates_message(people, cfg):
    env, gw, n = tg(people, cfg)
    try:
        rid = env.conf.create("restart", {"target": "stand-api"}, 3, "Перезапустить stand-api")["id"]
        assert wait(lambda: len(gw.sent) == 2)
        n.handle_callback({"id": "cb1", "from": {"id": 1}, "data": n._callback(rid, "sign")})
        assert gw.answers[-1]["text"].startswith("Решение принято. Подписей: 1 из 2") and len(gw.sent) == 2
        with people.begin() as c:
            c.execute(sa.text("UPDATE confirm_requests SET expires = now() - interval '1 minute' WHERE id=:i"), {"i": rid})
        n._last_expire = 0
        n.expire_due()
        assert wait(lambda: any("Срок истёк" in e["text"] for e in gw.edits))
    finally:
        n.close()


def test_plain_chat_never_sends_incident_pushes(people, cfg):
    """Слова вроде «диск» или «ошибка» в обычном чате не запускают уведомления «Началось расследование» (их шлёт только детектор)."""
    env, chat, cid = make(people, cfg, [{"text": "диск в порядке"}])
    gw = FakeGateway()
    n = Notifications(people, gw, env.conf, env.audit, "example.test", "k" * 40, None, False)
    chat.notifications = n
    n.start()
    try:
        ask(chat, cid, "ошибка 502, не работает диск, перезапуск?")
        time.sleep(1.5)
        assert not [m for m in gw.sent if "расследован" in m["text"] or "Отчёт готов" in m["text"]]
    finally:
        n.stop.set()

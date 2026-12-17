"""Несколько счетов гранта (ADR-051): свои пополнения и расход, переключение, ключи, статистика по людям."""
import pytest
import sqlalchemy as sa

from app import grant as G
from app.audit import Audit
from app.config import Settings
from app.llm.client import FakeLLM, LLMClient  # noqa: F401
from test_api import H, login, world  # noqa: F401
from test_grant import DEEP, tariffs

SECRET = "AQVN-very-secret-key-123456"


def call(db, tin, tout, account=None, actor=None, rid=None):
    d = {"model": DEEP, "slot": "cheap", "cached": 0}
    if account:
        d["account"] = account
    Audit(db).log("llm", "chat", "ok", tokens_in=tin, tokens_out=tout, cost=0.0, detail=d, actor=actor, request_id=rid)


@pytest.fixture
def guard(db, cfg):
    cfg.grant_enabled = True
    cfg.grant_account_stop_rub = 150
    cfg.secrets_encryption_key = "k" * 32
    sent = []
    g = G.GrantGuard(db, cfg, notify=sent.append)
    g.sent = sent
    tariffs(db)
    return g


def add(g, name, key=SECRET):
    p = G.validate_ledger(g.stage({"op": "account_add", "name": name, "key": key}))
    g.apply_ledger(p, 1)
    return next(a["id"] for a in G.accounts(g.e) if a["name"] == name)


def test_primary_account_is_created_and_old_topups_belong_to_it(db):
    accs = G.accounts(db)
    assert [a["name"] for a in accs] == ["Основной"] and not accs[0]["has_key"]


def test_key_is_encrypted_masked_and_never_in_view(guard):
    p = guard.stage({"op": "account_add", "name": "Грант 2", "key": SECRET})
    assert "key" not in p and SECRET not in str(p) and p["key_enc"] != SECRET
    assert SECRET not in G.ledger_summary(G.validate_ledger(p))
    aid = add(guard, "Грант 2")
    view = str(G.compute(guard.e))
    assert SECRET not in view and "_enc" not in view
    acc = next(a for a in G.compute(guard.e)["accounts"] if a["id"] == aid)
    assert acc["has_key"] and acc["key_mask"].startswith("AQVN")


def test_no_key_without_encryption_secret(db, cfg):
    g = G.GrantGuard(db, cfg)
    cfg.secrets_encryption_key = ""
    with pytest.raises(ValueError, match="SECRETS_ENCRYPTION_KEY"):
        g.stage({"op": "account_add", "name": "x", "key": SECRET})
    with pytest.raises(ValueError):
        g.stage({"op": "account_add", "name": "x", "key": "коротко"})


def test_topups_and_spend_per_account(guard):
    b = add(guard, "Грант 2")
    guard.apply_ledger({"op": "topup", "amount": 1000}, 1)
    guard.apply_ledger({"op": "topup", "amount": 500, "account": b}, 1)
    call(guard.e, 1_000_000, 0)                           # без номера счёта: основной, 300 ₽
    call(guard.e, 1_000_000, 0, account=b)                # 300 ₽ со второго
    r = G.compute(guard.e)
    a, c = r["accounts"]
    assert (a["topups_total"], c["topups_total"]) == (1000.0, 500.0)
    assert abs(a["balance"] - 700) < 0.01 and abs(c["balance"] - 200) < 0.01
    assert abs(r["balance"] - 900) < 0.01 and abs(r["spent"]["total"] - 600) < 0.01       # общая сводка = сумма по счетам


def test_switch_to_next_account_when_first_is_exhausted(guard, cfg):
    b = add(guard, "Грант 2")
    guard.apply_ledger({"op": "topup", "amount": 400}, 1)
    guard.apply_ledger({"op": "topup", "amount": 900, "account": b}, 1)
    guard.evaluate()
    assert guard.active()[0] == 1 and not cfg.grant_blocked
    call(guard.e, 1_000_000, 0)                            # основной: 400 − 300 = 100 < 150 → исчерпан
    r = guard.evaluate()
    assert not cfg.grant_blocked and guard.active()[0] == b and r["level"] in ("ok", "warn")
    assert any("Грант 2" in m for m in guard.sent)         # админам ушло сообщение о переключении
    call(guard.e, 2_000_000, 0, account=b)                 # 900 − 600 = 300; ещё 300 → 0 < 150
    call(guard.e, 1_000_000, 0, account=b)
    guard.evaluate()
    assert cfg.grant_blocked and cfg.grant_level == "stop"  # исчерпаны все счета


def test_active_key_comes_from_account_and_is_logged(guard, cfg):
    b = add(guard, "Грант 2")
    guard.apply_ledger({"op": "topup", "amount": 5}, 1)    # основной почти пуст
    guard.apply_ledger({"op": "topup", "amount": 5000, "account": b}, 1)
    guard.evaluate()
    aid, key = guard.active()
    assert aid == b and key == SECRET
    llm = LLMClient(cfg, Audit(guard.e))
    llm.accounts = guard
    assert llm._account() == (b, SECRET)
    assert llm._headers(SECRET)["Authorization"].endswith(SECRET)


def test_control_off_uses_first_enabled_account(guard, cfg):
    cfg.grant_enabled = False
    b = add(guard, "Грант 2")
    guard.apply_ledger({"op": "account_update", "account": 1, "enabled": False}, 1)
    guard.evaluate()
    assert guard.active()[0] == b


def test_cannot_disable_last_or_delete_used_or_primary(guard):
    b = add(guard, "Грант 2")
    guard.apply_ledger({"op": "topup", "amount": 10, "account": b}, 1)
    with pytest.raises(ValueError, match="основной"):
        guard.apply_ledger({"op": "account_delete", "account": 1}, 1)
    with pytest.raises(ValueError, match="пополнения или расход"):
        guard.apply_ledger({"op": "account_delete", "account": b}, 1)
    guard.apply_ledger({"op": "account_update", "account": b, "enabled": False}, 1)
    with pytest.raises(ValueError, match="последний"):
        guard.apply_ledger({"op": "account_update", "account": 1, "enabled": False}, 1)
    c = add(guard, "Пустой")
    guard.apply_ledger({"op": "account_delete", "account": c}, 1)
    assert [a["name"] for a in G.accounts(guard.e)] == ["Основной", "Грант 2"]


def test_reconcile_one_account_keeps_others(guard):
    b = add(guard, "Грант 2")
    guard.apply_ledger({"op": "topup", "amount": 1000}, 1)
    guard.apply_ledger({"op": "topup", "amount": 1000, "account": b}, 1)
    guard.apply_ledger({"op": "reconcile", "balance": 800, "account": b}, 1)
    a, c = G.compute(guard.e)["accounts"]
    assert a["balance"] == 1000 and c["balance"] == 800 and c["adjustment"] == -200


def test_validation(guard):
    for bad in ({"op": "account_add", "name": " "}, {"op": "account_add", "name": "x" * 61}, {"op": "account_update", "account": 1},
                {"op": "account_update", "account": "1", "name": "a"}, {"op": "account_delete"}):
        with pytest.raises(ValueError):
            G.validate_ledger(bad)
    with pytest.raises(ValueError, match="уже есть"):
        add(guard, "Основной")


def test_people_and_dialog_stats(guard, db):
    from app.db import users
    with db.begin() as c:
        c.execute(sa.insert(users).values(tg_id=7, name="Анна", role="admin"))
    call(db, 1_000_000, 0, actor=7, rid="c1")
    call(db, 1_000_000, 0, actor=7, rid="c2")
    call(db, 1_000_000, 0, actor=8, rid="c1")
    st = G.people_stats(db)
    assert st["people"][0]["name"] == "Анна" and abs(st["people"][0]["cost"] - 600) < 0.1 and st["people"][0]["calls"] == 2
    assert st["dialogs"][0]["id"] == "c1" and abs(st["dialogs"][0]["cost"] - 600) < 0.1


def test_api_ledger_stages_key_and_hides_it(world, db, cfg):                          # noqa: F811
    world[0].cfg.secrets_encryption_key = "k" * 32
    world[0].grant = G.GrantGuard(db, world[0].cfg)
    a1 = login(world, 1)
    r = a1.post("/api/grant/ledger", json={"op": "account_add", "name": "Грант 2", "key": SECRET}, headers=H)
    body = r.text
    assert r.status_code == 200 and SECRET not in body
    view = a1.get("/api/grant").text
    assert SECRET not in view


def test_account_folder_is_used_in_model_and_header(guard, cfg):
    cfg.llm_folder_id = "envfolder"
    cfg.model_cheap = "yandexgpt-lite"
    p = G.validate_ledger({"op": "account_add", "name": "Грант 3", "folder_id": "b1gabc123", **G.stage_key(guard.box(), SECRET)})
    guard.apply_ledger(p, 1)
    b = [a for a in G.accounts(guard.e) if a["name"] == "Грант 3"][0]["id"]
    assert b and G.accounts(guard.e)[-1]["folder_id"] == "b1gabc123"
    guard.apply_ledger({"op": "account_update", "account": 1, "enabled": False}, 1)
    guard.evaluate()
    llm = LLMClient(cfg, Audit(guard.e))
    llm.accounts = guard
    assert llm._folder() == "b1gabc123"
    assert llm._model("cheap", llm._folder()) == "gpt://b1gabc123/yandexgpt-lite"
    assert llm._headers(SECRET, "b1gabc123")["x-folder-id"] == "b1gabc123"
    assert llm._headers(None, "")["x-folder-id"] == "envfolder" if cfg.llm_api_key else True
    with pytest.raises(ValueError):
        G.validate_ledger({"op": "account_update", "account": b, "folder_id": "плохой каталог"})


def test_account_switches_off_below_50_by_default(db, cfg):
    cfg.grant_enabled = True
    cfg.secrets_encryption_key = "k" * 32
    g = G.GrantGuard(db, cfg)
    tariffs(db)
    assert cfg.grant_account_stop_rub == 50
    g.apply_ledger({"op": "topup", "amount": 100}, 1)
    call(db, 1_000_000, 0)                                   # остаток падает, но остаётся выше 50 ₽
    st = G.compute(db)["accounts"][0]
    bal = st["balance"]
    g.evaluate()
    assert (bal < 50) == cfg.grant_blocked

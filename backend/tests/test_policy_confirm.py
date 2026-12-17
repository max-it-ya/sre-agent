import json
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from app import tokens
from app.confirm import ConfirmError
from app.policy import FLOORS, default_policy, load_policy, required_signers, signers_ok, validate_policy
from conftest import SECRET

H = {"restart": lambda p, t: f"restarted {p['target']}"}


def req(confirm, action="restart", **p):
    return confirm.create(action, {"target": "stand-api", **p}, 1, "Перезапустить stand-api")


def test_floors_enforced_even_if_policy_file_lowers_them(cfg):
    cfg.policy_file.write_text(json.dumps({"signers": {"restart": 0, "publish": -3, "memory_personal": 3}}))
    p = load_policy(cfg.policy_file)
    assert p["signers"]["restart"] == 1 and p["signers"]["publish"] == 1 and p["signers"]["memory_personal"] == 3   # ниже 1 не бывает
    assert required_signers({"signers": {"restart": 0}}, "restart") == 1
    cfg.policy_file.write_text("{ broken")
    assert load_policy(cfg.policy_file) == default_policy()


def test_validate_policy_feasibility():
    p = default_policy()
    p["signers"]["restart"] = 0
    assert any("не ниже 1" in e for e in validate_policy(p, 4))
    p = default_policy()
    p["signers"]["restart"] = 3
    assert any("людей с правом подписи" in e for e in validate_policy(p, 2))
    assert validate_policy(default_policy(), 2) == []


def test_signer_roles_rules():
    assert signers_ok(["admin", "admin"], 2) is None and signers_ok(["admin", "user"], 2) is None
    assert "юзер + юзер" in signers_ok(["user", "user"], 2)
    assert "гость" in signers_ok(["admin", "guest"], 2)
    assert signers_ok(["user"], 2) is None            # первая подпись юзера допустима, итог проверяется на второй


def test_admin_plus_user_executes(confirm):
    r = req(confirm)
    assert r["status"] == "pending" and r["required"] == 2
    confirm.sign(r["id"], 3)
    r = confirm.sign(r["id"], 1)
    assert r["status"] == "approved"
    r = confirm.approve_and_run(r["id"], H)
    assert r["status"] == "done" and r["result"] == "restarted stand-api"


def test_user_plus_user_forbidden(confirm):
    r = req(confirm)
    confirm.sign(r["id"], 3)
    with pytest.raises(ConfirmError, match="юзер \\+ юзер"):
        confirm.sign(r["id"], 4)
    assert confirm.get(r["id"])["status"] == "pending"


def test_guest_cannot_sign_or_reject(confirm):
    r = req(confirm)
    with pytest.raises(ConfirmError, match="гость"):
        confirm.sign(r["id"], 5)
    with pytest.raises(ConfirmError):
        confirm.reject(r["id"], 5)


def test_same_person_cannot_sign_twice_and_expired_user_rejected(confirm, people):
    r = req(confirm)
    confirm.sign(r["id"], 1)
    with pytest.raises(ConfirmError, match="уже подписали"):
        confirm.sign(r["id"], 1)
    with people.begin() as c:
        c.execute(sa.text("UPDATE users SET expires_at = now() - interval '1 hour' WHERE tg_id = 3"))
    with pytest.raises(ConfirmError, match="доступ"):
        confirm.sign(r["id"], 3)
    with pytest.raises(ConfirmError):
        confirm.sign(r["id"], 999)


def test_personal_memory_single_confirm_by_owner_only(confirm):
    r = confirm.create("memory_personal", {"owner": 3, "text": "заметка"}, 3, "Запомнить")
    assert r["required"] == 1
    with pytest.raises(ConfirmError, match="владелец"):
        confirm.sign(r["id"], 1)
    assert confirm.sign(r["id"], 3)["status"] == "approved"


def test_execute_requires_valid_token(confirm):
    r = req(confirm)
    for bad in ("", "x", "a.b.c", f"{r['id']}.99999999999.deadbeef"):
        with pytest.raises(ConfirmError):
            confirm.execute(bad, H)
    with pytest.raises(ConfirmError):
        confirm.issue_token(r["id"])               # токен не выдаётся без всех подписей


def test_token_single_use_expiry_and_binding(confirm, people):
    r = req(confirm)
    confirm.sign(r["id"], 1); confirm.sign(r["id"], 2)
    tok = confirm.issue_token(r["id"])
    assert confirm.execute(tok, H) == "restarted stand-api"
    with pytest.raises(ConfirmError):
        confirm.execute(tok, H)                      # повторно нельзя
    r2 = req(confirm)
    confirm.sign(r2["id"], 1); confirm.sign(r2["id"], 2)
    t2 = confirm.issue_token(r2["id"])
    with people.begin() as c:
        c.execute(sa.text("UPDATE confirm_tokens SET expires = now() - interval '1 second' WHERE request_id=:r"), {"r": r2["id"]})
    with pytest.raises(ConfirmError, match="просрочен"):
        confirm.execute(t2, H)
    r3 = req(confirm)
    confirm.sign(r3["id"], 1); confirm.sign(r3["id"], 2)
    t3 = confirm.issue_token(r3["id"])
    with people.begin() as c:                        # подмена цели после подписания
        c.execute(sa.text("UPDATE confirm_requests SET params = '{\"target\": \"postgres\"}' WHERE id=:r"), {"r": r3["id"]})
    with pytest.raises(ConfirmError):
        confirm.execute(t3, H)


def test_expired_and_rejected(confirm, people):
    r = req(confirm)
    with people.begin() as c:
        c.execute(sa.text("UPDATE confirm_requests SET expires = now() - interval '1 minute' WHERE id=:r"), {"r": r["id"]})
    with pytest.raises(ConfirmError, match="истёк"):
        confirm.sign(r["id"], 1)
    r2 = req(confirm)
    assert confirm.reject(r2["id"], 3)["status"] == "rejected"


def test_unknown_action_and_handler_failure_recorded(confirm):
    with pytest.raises(ConfirmError):
        confirm.create("format_disk", {}, 1, "x")
    r = req(confirm)
    confirm.sign(r["id"], 1); confirm.sign(r["id"], 2)
    out = confirm.approve_and_run(r["id"], {"restart": lambda p, t: (_ for _ in ()).throw(RuntimeError("исполнитель отказал"))})
    assert out["status"] == "failed" and "отказал" in out["result"]


def test_dev_single_confirm_flag_forbidden_in_ci():
    import os
    if os.environ.get("CI"):
        assert os.environ.get("DEV_SINGLE_CONFIRM", "") in ("", "0", "false")


def test_token_module_standalone():
    tok = tokens.make(SECRET, "abc", "restart", "stand-api", 60)
    assert tokens.verify(SECRET, tok, "restart", "stand-api") == "abc"
    for a, t in (("restart", "other"), ("restore", "stand-api")):
        with pytest.raises(tokens.TokenError):
            tokens.verify(SECRET, tok, a, t)
    with pytest.raises(tokens.TokenError):
        tokens.verify(SECRET, tokens.make(SECRET, "abc", "restart", "t", -5), "restart", "t")
    with pytest.raises(tokens.TokenError):
        tokens.verify("short", tok, "restart", "stand-api")


def test_default_is_one_signature_everywhere_and_raisable(tmp_path):
    """ADR-025: без policy.json везде одно подтверждение; админ может поднять до 4."""
    assert set(FLOORS.values()) == {1} and all(n == 1 for n in default_policy()["signers"].values())
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"signers": {"restart": 3}}))
    assert load_policy(f)["signers"]["restart"] == 3 and load_policy(f)["signers"]["publish"] == 1


def test_one_signature_default_executes_after_one_admin(tmp_path, cfg, db):
    from app.audit import Audit
    from app.confirm import Confirm
    cfg.policy_file = tmp_path / "absent.json"            # нет файла: значения по умолчанию
    from conftest import add_user
    add_user(db, 1, "admin"); add_user(db, 3, "user")
    c = Confirm(db, cfg, Audit(db))
    r = c.create("restart", {"target": "stand-api"}, 3, "Перезапустить stand-api")
    assert r["required"] == 1
    with pytest.raises(ConfirmError, match="подтверждает админ"):          # юзер один не подтвердит изменяющее действие
        c.sign(r["id"], 3)
    assert c.sign(r["id"], 1)["status"] == "approved"


def test_signers_ok_single_signature_needs_admin_except_personal():
    assert signers_ok(["admin"], 1) is None
    assert "подтверждает админ" in signers_ok(["user"], 1)
    assert signers_ok(["user"], 1, personal=True) is None

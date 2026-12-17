import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from conftest import approve
from deploy_service.app import build_app
from deploy_service.archive import ArchiveError, CHUNK, decrypt, encrypt
from deploy_service.confirm import ConfirmError
from deploy_service.dockerops import OpsError


def test_archive_roundtrip_and_integrity(tmp_path):
    payload = b"x" * (CHUNK + 23)
    key, path = secrets.token_bytes(32), tmp_path / "archive"
    encrypt(BytesIO(payload), path, key, "id")
    dest = BytesIO()
    decrypt(path, dest, key, "id")
    assert dest.getvalue() == payload
    recovered = BytesIO()
    decrypt(path, recovered, key)
    assert recovered.getvalue() == payload
    raw = path.read_bytes()
    assert b"x" * 100 not in raw
    for bad in (raw[:-20], raw + b"x", raw[:22] + bytes([raw[22] ^ 1]) + raw[23:]):
        path.write_bytes(bad)
        with pytest.raises(ArchiveError):
            decrypt(path, BytesIO(), key, "id")
    path.write_bytes(raw)
    with pytest.raises(ArchiveError):
        decrypt(path, BytesIO(), secrets.token_bytes(32), "id")


def test_admin_access_and_confirmations(env):
    client = TestClient(build_app(env.core))
    assert client.get("/api/backups").status_code == 401
    req = env.core.propose("backup", {}, 111)
    assert req["status"] == "pending" and not env.ops.calls
    assert env.core.sign(req["id"], 222)["status"] == "done"
    with pytest.raises(ConfirmError):
        env.core.propose("backup_verify", {"id": "../app.env"}, 111)
    row = env.core.backups.overview()["items"][0]
    assert approve(env.core, "backup_verify", {"id": row["id"]})["status"] == "done"
    with pytest.raises(ConfirmError):
        env.core.propose("backup_settings", dict(env.core.backups.settings(), daily=0), 111)


def test_separate_retention_and_legacy(env):
    b = env.core.backups
    b.configure(dict(b.settings(), manual=1))
    b.create("daily")
    b.create("manual")
    legacy = env.cfg.backup_dir / "app-20261212-120000.sql.gz"
    legacy.write_bytes(b"old")
    b.create("manual")
    assert sorted(x["kind"] for x in b.overview()["items"]) == ["daily", "legacy", "manual"]
    assert legacy.read_bytes() == b"old"
    env.ops.fail_on.add("verify")
    with pytest.raises(OpsError):
        b.create("manual")
    assert len([r for r in b.overview()["items"] if r["state"] == "ok"]) == 2


def test_key_loss_and_disk_space_stop_deploy(env, monkeypatch):
    b = env.core.backups
    b.create("manual")
    key = env.cfg.data_dir / "backup.key"
    key.unlink()
    assert approve(env.core, "deploy", {"tag": "v0.1.0"})["status"] == "failed"
    assert not key.exists() and ("pull",) not in env.ops.calls
    monkeypatch.setattr("deploy_service.backups.shutil.disk_usage", lambda _: SimpleNamespace(free=0))
    with pytest.raises(OpsError, match="места"):
        b.create("manual")


def test_failed_check_stops_deploy_and_retries_once(env):
    b = env.core.backups
    b.now = lambda: env.clock["t"]
    env.ops.fail_on.add("verify")
    assert approve(env.core, "deploy", {"tag": "v0.1.0"})["status"] == "failed"
    env.clock["t"] += 299
    b.tick()
    assert env.ops.calls.count(("verify",)) == 1
    env.ops.fail_on.clear()
    env.clock["t"] += 1
    b.tick()
    b.tick()
    assert env.ops.calls.count(("verify",)) == 2 and ("pull",) not in env.ops.calls
    assert {s["chat_id"] for s in env.gw.sent if "заново" in s["text"]} == env.store.admin_ids()


def test_daily_catches_up_once_and_reports_stale(env):
    b = env.core.backups
    b.now = lambda: env.clock["t"]
    b.configure(dict(b.settings(), enabled=True))
    assert b.overview()["next"] == 86400  # 03:00 МСК
    env.clock["t"] += 3 * 86400
    b.tick()
    b.tick()
    assert len(env.ops.backups) == 1
    b.configure(dict(b.settings(), enabled=False))
    env.clock["t"] += 86401
    b.tick()
    b.tick()
    assert len(env.gw.sent) == len(env.store.admin_ids())


def test_recover_partial_backup_not_deploy(env):
    b = env.core.backups
    uid = secrets.token_hex(16)
    env.cfg.backup_dir.mkdir()
    part = b._path(uid).with_suffix(".part")
    part.write_bytes(b"unfinished")
    env.store.execute("INSERT INTO backups(id, kind, created, state) VALUES (?, 'deploy', 1, 'creating')", (uid,))
    b.recover()
    assert not part.exists() and ("pull",) not in env.ops.calls
    assert [r["state"] for r in b.overview()["items"]] == ["ok", "interrupted"]


def test_queue_serializes_backup_and_deploy(env, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    original = env.ops.verify_backup

    def wait_for_release(*args):
        entered.set()
        assert release.wait(5)
        original(*args)

    monkeypatch.setattr(env.ops, "verify_backup", wait_for_release)
    with ThreadPoolExecutor(max_workers=2) as pool:
        manual = pool.submit(approve, env.core, "backup", {})
        try:
            assert entered.wait(5)
            deployment = pool.submit(approve, env.core, "deploy", {"tag": "v0.1.0"})
            deadline = time.monotonic() + 3
            while not env.core.backup_overview()["waiting"] and time.monotonic() < deadline:
                time.sleep(0.01)
            assert env.core.backup_overview()["waiting"] == 1
            assert len(env.ops.backups) == 1 and ("pull",) not in env.ops.calls
        finally:
            release.set()
        assert manual.result()["status"] == deployment.result()["status"] == "done"
        assert len(env.ops.backups) == 2 and env.core.backup_overview()["waiting"] == 0


def test_failed_retry_is_final_and_safe(env):
    b = env.core.backups
    b.now = lambda: env.clock["t"]
    env.ops.fail_on.add("verify")
    with pytest.raises(OpsError):
        b.create("manual")
    for _ in range(3):
        env.clock["t"] += 310
        b.tick()
    assert env.ops.calls.count(("verify",)) == 2
    assert b.overview()["items"][0]["retry"] is None
    assert "имитация" not in str(env.store.all("SELECT * FROM journal")) + str(env.gw.sent)


def test_interrupted_request_does_not_resume_deploy(env):
    req = env.core.confirm.create("deploy", {"tag": "v0.1.0"}, 111, "обновление")
    env.core.confirm.sign(req["id"], 222)
    token = env.core.confirm.issue_token(req["id"])
    env.core.confirm.consume_token(token)
    env.core.backups.interrupt_requests()
    assert env.core.confirm.get(req["id"])["status"] == "failed"
    assert not env.ops.calls

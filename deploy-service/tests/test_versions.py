from fastapi.testclient import TestClient

from deploy_service.app import build_app
from deploy_service.registry import FakeRegistry
from deploy_service.versions import describe, short, status
from conftest import approve

H = {"X-Requested-With": "deploy-ui"}
SHA_NEW, SHA_OLD = "sha-4f2a9c1d0e7b3a5c8d9e0f1a2b3c4d5e6f708192", "sha-9b8a7c6d5e4f30211a2b3c4d5e6f708192a3b4c5"


def test_short_names():
    assert short(SHA_NEW) == "4f2a9c1" and short("4f2a9c1d0e7b") == "4f2a9c1"
    assert short("v0.2.0") == "v0.2.0" and short("latest") == "latest" and short(None) is None


def test_describe_prefers_sha_tag_for_deploy():
    d = describe({"id": 5, "tags": ["latest", SHA_NEW], "created_at": "x"})
    assert d["short"] == "4f2a9c1" and d["deploy_tag"] == SHA_NEW
    assert describe({"id": 6, "tags": ["v1.0.0", "latest"]})["deploy_tag"] == "v1.0.0"


def versions(*groups):
    return [{"id": 100 - i, "tags": g, "created_at": f"d{9 - i}"} for i, g in enumerate(groups)]


def test_status_up_to_date_when_current_version_is_newest():
    v = versions(["latest", SHA_NEW], [SHA_OLD])
    assert status(v, SHA_NEW, None)["up_to_date"] is True            # по тегу
    assert status(v, "latest", 100)["up_to_date"] is True            # по id версии, записанному при выкладке
    st = status(v, SHA_OLD, None)
    assert st["up_to_date"] is False and st["newest"]["short"] == "4f2a9c1" and st["current"]["short"] == "9b8a7c6"
    assert [i["newest"] for i in st["versions"]] == [True, False] and [i["current"] for i in st["versions"]] == [False, True]


def test_status_unknown_when_latest_deployed_by_script_without_record():
    v = versions(["latest", SHA_NEW])
    assert status(v, "latest", None)["up_to_date"] is None and status(v, None, None)["current"] is None
    assert status([], "latest", None)["up_to_date"] is None


def test_api_reports_short_versions_and_up_to_date_after_deploy(env):
    env.reg.__init__(versions=[["latest", SHA_NEW], [SHA_OLD]])
    c = TestClient(build_app(env.core))
    c.cookies.set("deploy_session", env.core.sessions.create(111))
    body = c.get("/api/tags").json()
    assert body["up_to_date"] is None and body["newest"]["short"] == "4f2a9c1"           # ещё ничего не выкатывали
    r = approve(env.core, "deploy", {"tag": SHA_OLD})
    assert r["status"] == "done" and "9b8a7c6" in r["summary"] and SHA_OLD not in r["summary"]   # в заявке короткое имя
    assert c.get("/api/tags").json()["up_to_date"] is False
    approve(env.core, "deploy", {"tag": "latest"})                                       # выкатили алиас latest: версия записана по id
    body = c.get("/api/tags").json()
    assert body["up_to_date"] is True and body["current"]["short"] == "4f2a9c1"
    ov = c.get("/api/overview").json()
    assert ov["current_label"] == "latest"


def test_older_version_note_uses_short_names(env):
    env.reg.__init__(versions=[[SHA_NEW], [SHA_OLD]])
    approve(env.core, "deploy", {"tag": SHA_NEW})
    r = env.core.propose("deploy", {"tag": SHA_OLD}, 111)
    assert "старше текущей 4f2a9c1" in r["summary"]

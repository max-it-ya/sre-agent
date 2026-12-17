"""ADR-045: инциденты приложения для статус-сайта: категории из профиля, без имён сервисов и деталей."""
import pytest
import sqlalchemy as sa

from app import profiles, public_reports as pr

PROFILE = {"name": "demo", "services": [{"name": "api"}, {"name": "postgres"}, {"name": "cache"}],
           "status_categories": [{"id": "app", "title": "Приложение", "services": ["api"]}, {"id": "data", "title": "Данные", "services": ["postgres"]}]}


def add(engine, iid, service, status="open", kind="container_down", opened="now() - interval '2 hours'", resolved="NULL", merged="NULL", detail="секретная причина"):
    with engine.begin() as c:
        c.execute(sa.text("INSERT INTO incident_rules(id,title,kind) VALUES(:r,:t,:k) ON CONFLICT DO NOTHING"), {"r": "r-" + kind, "t": kind, "k": kind})
        c.execute(sa.text(f"INSERT INTO incidents(id,rule_id,title,service,status,detail,opened_at,last_seen,resolved_at,merged_into) "
                          f"VALUES(:i,:r,'заголовок',:s,:st,:d,{opened},{opened},{resolved},{merged})"),
                  {"i": iid, "r": "r-" + kind, "s": service, "st": status, "d": detail})


def test_category_mapping_and_other(people):
    assert pr.component_for(PROFILE, "api") == "app" and pr.component_for(PROFILE, "cache") is None
    assert pr.category_of(PROFILE, "cache") == pr.OTHER


def test_listing_has_categories_without_service_names_or_details(people):
    add(people, "a1", "api")
    add(people, "a2", "cache", status="resolved", kind="container_unhealthy", resolved="now() - interval '1 hour'")
    out = pr.incidents_listing(people, PROFILE)
    assert [c["id"] for c in out["categories"]] == ["app", "data", "other"]
    by = {i["category"]: i for i in out["items"]}
    assert by["app"]["severity"] == "down" and by["app"]["ended"] is None
    assert by["other"]["severity"] == "problems" and by["other"]["ended"] is not None
    blob = str(out["items"])
    for secret in ("api", "cache", "postgres", "секретная причина", "заголовок", "a1", "a2"):
        assert secret not in blob, secret


def test_merged_incidents_are_not_listed(people):
    add(people, "m1", "api")
    add(people, "m2", "api", status="closed", merged="'m1'")
    assert len(pr.incidents_listing(people, PROFILE)["items"]) == 1


def test_propose_accepts_category_id(people, cfg):
    from attacks.harness import build  # noqa: F401
    assert "app" in {c["id"] for c in pr.status_categories(PROFILE)}


@pytest.mark.parametrize("bad", [
    [{"id": "other", "title": "x", "services": []}],
    [{"id": "A b", "title": "x", "services": []}],
    [{"id": "a", "title": "", "services": []}],
    [{"id": "a", "title": "x", "services": ["bad name"]}],
    [{"id": "a", "title": "x", "services": []}, {"id": "a", "title": "y", "services": []}],
    "не список",
])
def test_profile_rejects_bad_categories(bad):
    with pytest.raises(profiles.ProfileError):
        profiles.validate({"name": "demo", "status_categories": bad})


def test_profile_accepts_categories():
    assert profiles.validate({"name": "demo", "status_categories": PROFILE["status_categories"]})["status_categories"]

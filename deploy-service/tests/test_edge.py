"""Edge-стек (Caddy + страница статуса) обновляется из панели, а не только руками через bootstrap.

Регрессия: сервер держал копию deploy/ двухдневной давности, контейнера status не было, Caddy не выпускал
сертификат для поддомена, а кнопка «Обновить страницу статуса» не могла создать сайт без первичного bootstrap.
"""
from conftest import approve


def test_update_status_brings_up_edge_before_switching_image(env):
    r = approve(env.core, "update_status", {"tag": "v0.2.0"})
    assert r["status"] == "done", r["result"]
    calls = env.ops.calls
    assert ("sync_edge",) in calls, "кнопка страницы статуса должна сначала разложить edge-файлы и поднять сайт"
    assert calls.index(("sync_edge",)) < calls.index(("update_status", "v0.2.0"))


def test_update_edge_action_syncs_edge(env):
    r = approve(env.core, "update_edge", {})
    assert r["status"] == "done", r["result"]
    assert ("sync_edge",) in env.ops.calls
    assert r["summary"] == "Обновить edge-стек: Caddy и публичную страницу статуса"


def test_edge_action_registered_in_policy():
    from deploy_service.policy import ACTIONS
    assert "update_edge" in ACTIONS

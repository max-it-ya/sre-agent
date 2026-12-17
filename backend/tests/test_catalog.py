"""Каталог способов логирования (T-55): коннекторы files, journald, loki, kubernetes, «карта проекта», поиск и инструкции."""
import gc
import json
import os

import httpx
import pytest

from app.audit import Audit
from app.confirm import Confirm
from app.connector_hub import ConnectorHub, HubError
from connectors.base import catalog
from connectors.docker_logs import DockerLogs
from connectors.files import FileLogs
from connectors.journald import Journald
from connectors.kubernetes import Kubernetes
from connectors.loki import Loki
from connectors.project_map import build
from mcp_server.tools import Ctx, ToolRegistry
from test_api import H, login, world  # noqa: F401
from test_executor_connectors import fake_docker


def test_every_manifest_has_card_texts_and_builtin_needs_no_setup():
    cat = {m.name: m for m in catalog()}
    assert {"docker_logs", "github", "files", "journald", "loki", "kubernetes", "project_map"} <= set(cat)
    for m in cat.values():
        assert m.description and m.tags and m.instructions, m.name           # карточка: описание, теги и инструкция обязательны
        assert not any("значение" in s["key"] for s in m.secrets)
    assert cat["project_map"].builtin and not cat["project_map"].settings and not cat["files"].builtin


# ---- files
def test_files_reads_tail_and_cannot_escape(tmp_path):
    (tmp_path / "app.log").write_text("\n".join(f"line {i}" for i in range(500)))
    (tmp_path / "notes.txt").write_text("не лог")
    outside = tmp_path.parent / "secret.log"
    outside.write_text("пароль")
    (tmp_path / "link.log").symlink_to(outside)
    f = FileLogs(str(tmp_path), "*.log")
    assert f.services() == ["app.log"]                                          # символьная ссылка наружу и чужие расширения не видны
    assert f.read_logs("app.log", 15, 3) == ["line 497", "line 498", "line 499"]
    for bad in ("../secret.log", "link.log", "notes.txt", "/etc/passwd", ".hidden.log", "nope.log"):
        with pytest.raises(LookupError):
            f.read_logs(bad)
    for bad_dir in ("relative", "/var/../etc", ""):
        with pytest.raises(ValueError):
            FileLogs(bad_dir)
    with pytest.raises(ValueError):
        FileLogs(str(tmp_path), "../*")


def test_files_big_file_reads_only_the_tail(tmp_path):
    (tmp_path / "big.log").write_text(("x" * 99 + "\n") * 10000 + "последняя строка\n")
    assert FileLogs(str(tmp_path)).read_logs("big.log", 1, 1) == ["последняя строка"]


# ---- journald
def test_journald_builds_safe_argv_and_respects_allowlist():
    calls = []

    def run(cmd):
        calls.append(cmd)
        return 0, "2026-12-06T10:00:00 host nginx[1]: ok\n"
    j = Journald(run, "nginx.service")
    assert j.read_logs("nginx.service", 10, 50)[0].endswith("ok") and calls[0][:4] == ["journalctl", "-q", "-u", "nginx.service"] and "--no-pager" in calls[0]
    for bad in ("sshd.service", "nginx.service; rm -rf /", "$(id)"):
        with pytest.raises(LookupError):
            j.read_logs(bad)
    assert len(calls) == 1                                                      # недопустимые имена до запуска процесса не доходят
    with pytest.raises(ValueError):
        Journald(run, "a b;c")
    assert Journald(lambda c: (0, "b.service\na.service\n")).services() == ["a.service", "b.service"]        # список юнитов из журнала, без systemctl


def test_journald_check_uses_journalctl_and_reports_missing_binary():
    assert "journalctl доступен" in Journald(lambda c: (0, "systemd 257\n"), "nginx.service").check()
    missing = Journald(lambda c: (127, "journalctl: команда не найдена в окружении"))
    with pytest.raises(RuntimeError, match="journalctl недоступен"):
        missing.check()
    with pytest.raises(RuntimeError, match="journalctl недоступен"):
        missing.services()


# ---- loki
def loki_client(seen):
    def handler(req: httpx.Request):
        seen.append(req)
        if req.url.path.endswith("/values"):
            return httpx.Response(200, json={"data": ["api", "worker", "bad name!"]})
        return httpx.Response(200, json={"data": {"result": [{"values": [["2000000000000000002", "second"], ["2000000000000000001", "first"]]}]}})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_loki_get_only_fixed_query_and_token_header():
    seen = []
    lk = Loki("http://loki:3100", "tok", "service", loki_client(seen))
    assert lk.services() == ["api", "worker"]
    assert lk.read_logs("api", 5, 10) == ["first", "second"]
    q = seen[-1]
    assert q.method == "GET" and q.url.params["query"] == '{service="api"}' and q.headers["authorization"] == "Bearer tok"
    with pytest.raises(LookupError):
        lk.read_logs('api"} |= "x')                                              # произвольный LogQL в запрос не попадает
    for bad in ("file:///etc/passwd", "ftp://x", "loki", "http://a b"):
        with pytest.raises(ValueError):
            Loki(bad)


def test_loki_network_and_http_errors_are_clear():
    def boom(req):
        raise httpx.ConnectError("no route to host")
    down = Loki("http://loki:3100", client=httpx.Client(transport=httpx.MockTransport(boom)))
    with pytest.raises(RuntimeError, match="Loki недоступен"):
        down.check()
    deny = Loki("http://loki:3100", client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404))))
    with pytest.raises(RuntimeError, match="Loki ответил кодом 404"):
        deny.services()


# ---- kubernetes
KUBE_PODS = json.dumps({"items": [{"metadata": {"name": "api-0"}}, {"metadata": {"name": "worker-1"}}, {"metadata": {"name": "Bad Name"}}]})


def test_kubernetes_reads_pods_and_logs_readonly():
    seen = []

    def run(cmd):
        seen.append(cmd)
        if cmd[1:3] == ["get", "pods"]:
            return 0, KUBE_PODS
        if cmd[1] == "logs":
            return 0, "2026-12-06T10:00:00Z ERROR connection refused"
        return 1, "bad"

    k = Kubernetes("", "", "prod", run)
    assert k.services() == ["api-0", "worker-1"]                        # имя с пробелом отброшено
    assert "connection refused" in k.read_logs("api-0", 5, 10)[0]
    assert all(isinstance(c, list) and c[0] == "kubectl" for c in seen)
    assert {c[1] for c in seen} <= {"get", "logs"}                      # только читающие подкоманды
    assert seen[0][-2:] == ["-n", "prod"]
    with pytest.raises(LookupError):
        k.read_logs("api-0; rm -rf /")
    with pytest.raises(ValueError):
        Kubernetes("", "", "Bad Namespace")


def test_kubernetes_reports_missing_kubectl_clearly():
    k = Kubernetes("", "", "", lambda c: (127, "kubectl: команда не найдена в окружении"))
    with pytest.raises(RuntimeError, match="kubectl недоступен"):
        k.check()


def test_kubernetes_writes_kubeconfig_secret_to_private_file():
    seen, paths = [], []

    def run(cmd):
        seen.append(cmd)
        if "--kubeconfig" in cmd:
            p = cmd[cmd.index("--kubeconfig") + 1]
            paths.append(p)
            assert (os.stat(p).st_mode & 0o777) == 0o600 and "server: https://k8s" in open(p).read()
        return (0, KUBE_PODS) if ("get" in cmd and "pods" in cmd) else (0, "")

    k = Kubernetes("", "", "", kubeconfig_content="apiVersion: v1\nserver: https://k8s\n", runner=run)
    assert k.services() == ["api-0", "worker-1"] and paths
    del k
    gc.collect()
    assert not os.path.exists(paths[0])                                          # временный файл с секретом удалён


# ---- карта проекта
def test_project_map_joins_profile_and_live_state():
    prof = {"name": "demo", "services": [{"name": "api", "port": 8000, "health": "http://x/health"}, {"name": "db", "port": 5432}]}
    m = build(prof, [{"service": "api", "state": "running", "restarts": 2, "health": "healthy"}, {"service": "extra", "state": "exited"}])
    by = {s["name"]: s for s in m["services"]}
    assert by["api"]["state"] == "running" and by["db"]["state"] == "не найден" and by["extra"]["in_profile"] is False
    assert sorted(m["not_running"]) == ["db", "extra"] and build(None, [])["profile"] is False


# ---- хаб, инструменты и API
def hub_with(db, cfg, **kw):
    cfg.secrets_encryption_key = "k" * 32 if not cfg.secrets_encryption_key else cfg.secrets_encryption_key
    return ConnectorHub(db, cfg, **kw)


def install(hub, cid, connector, settings, secrets=None):
    info = hub.stage("add", cid, connector=connector, settings=settings, secrets=secrets or {}, author=1)
    hub.apply(info)


def test_required_settings_are_enforced_before_saving(people, cfg):
    hub = hub_with(people, cfg)
    # files без каталога и loki без адреса не сохраняются: коннектор без них неработоспособен
    with pytest.raises(HubError, match="обязательные"):
        hub.stage("add", "files-x", connector="files", settings={}, secrets={}, author=1)
    with pytest.raises(HubError, match="обязательные"):
        hub.stage("add", "files-y", connector="files", settings={"dir": "  "}, secrets={}, author=1)
    with pytest.raises(HubError, match="обязательные"):
        hub.stage("add", "loki-x", connector="loki", settings={"label": "service"}, secrets={}, author=1)


def test_hub_builtin_cannot_be_connected_and_sources_are_used_by_tools(people, cfg, tmp_path):
    (tmp_path / "svc.log").write_text("ERROR from file\nlast")
    kube_run = lambda cmd: (0, KUBE_PODS) if ("get" in cmd and "pods" in cmd) else (0, "ERROR pod")
    hub = hub_with(people, cfg, http=loki_client([]), runner=kube_run)
    with pytest.raises(HubError, match="встроенный"):
        hub.stage("add", "map1", connector="project_map", settings={}, secrets={}, author=1)
    install(hub, "files-main", "files", {"dir": str(tmp_path)})
    install(hub, "loki-main", "loki", {"url": "http://loki:3100"}, {"token": "t0ken"})
    install(hub, "k8s-main", "kubernetes", {"namespace": "prod"}, {"kubeconfig": "apiVersion: v1\nserver: https://k8s\n"})
    assert hub.test("files-main")["ok"] and "1" in hub.test("files-main")["message"] and hub.test("loki-main")["ok"]
    assert hub.test("k8s-main")["ok"] and "2" in hub.test("k8s-main")["message"]
    audit = Audit(people)
    reg = ToolRegistry(Ctx(cfg, Confirm(people, cfg, audit), audit, DockerLogs("stand", runner=fake_docker), None, None, hub))
    src = reg.call("log_sources", {}, role="guest")["sources"]
    assert {s["source"] for s in src} == {"docker_logs", "files", "loki", "kubernetes"}
    out = reg.call("read_logs", {"service": "api-0", "source": "kubernetes"}, role="guest")
    assert out["source"] == "kubernetes" and "ERROR pod" in out["data"] and "<data" in out["data"]
    out = reg.call("read_logs", {"service": "svc.log", "source": "files"}, role="guest")
    assert out["source"] == "files" and "ERROR from file" in out["data"] and "<data" in out["data"]          # вывод — недоверенные данные в блоке
    assert reg.call("read_logs", {"service": "api", "source": "journald"}, role="guest")["error"].startswith("источник логов")
    assert "error" in reg.call("read_logs", {"service": "x", "source": "../etc"}, role="guest")
    pm = reg.call("project_map", {}, role="guest")
    assert "services" in pm and pm["profile"] is False


def test_catalog_api_exposes_cards_for_everyone_but_manage_for_admin(world):
    svc, _, _ = world
    admin_c, user_c = login(world, 1), login(world, 3)
    items = {i["name"]: i for i in user_c.get("/api/connectors").json()["items"]}
    assert items["loki"]["description"] and items["loki"]["tags"] and "токен" in items["loki"]["instructions"].lower() and items["project_map"]["builtin"] is True
    assert user_c.get("/api/connectors").json()["can_manage"] is False and admin_c.get("/api/connectors").json()["can_manage"] is True
    r = admin_c.post("/api/connectors", json={"connector": "project_map", "id": "map1"}, headers=H)
    assert r.status_code == 400 and "встроенный" in str(r.json())

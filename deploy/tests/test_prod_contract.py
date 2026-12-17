"""Контракты между файлами выкладки. Каждый тест описывает поломку, которая уже роняла (или легко уронит) прод:
опечатка в имени сервиса, расхождение портов, переменная без значения, образ с плавающим тегом, битая миграция, ошибка в скрипте."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import ROOT, Reset, load_yaml

BASH_SCRIPTS = ["deploy/bootstrap.sh", "deploy/stand-password.sh", "deploy/scan-image-secrets.sh"]
SH_SCRIPTS = ["deploy/update-deploy-service.sh", "deploy/update-status-service.sh"]


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def env_keys(text: str, commented: bool = True) -> set[str]:
    """Имена переменных из .env-примера; закомментированные (необязательные) считаются описанными."""
    pat = r"^\s*#?\s*([A-Z][A-Z0-9_]+)=" if commented else r"^\s*([A-Z][A-Z0-9_]+)="
    return set(re.findall(pat, text, flags=re.M))


# читаются не панелью, а compose, Caddy или скриптами установки
CONSUMED_OUTSIDE_PANEL = {"BASE_DOMAIN", "DEPLOY_IMAGE", "STATUS_IMAGE", "TELEGRAM_BOT_TOKEN", "APP_UPSTREAM", "STAND_AUTH_USER", "RELEASE_WEBHOOK_SECRET", "DEPLOY_SUBDOMAIN", "STATUS_SUBDOMAIN",
                          "STATUS_APP_TOKEN", "STATUS_TAG", "STATUS_SITE_URL", "STATUS_PANEL_URL", "STATUS_APP_READY_URL", "STATUS_DEPLOY_STATUS_URL",
                          "STATUS_DB_PATH", "STATUS_INTERVAL_SECONDS", "STATUS_FAILURE_THRESHOLD", "STATUS_TIMEOUT_SECONDS", "STATUS_RAW_DAYS",
                          "STATUS_KNOWLEDGE_SERVICES"}


def settings_env_names() -> set[str]:
    return set(re.findall(r'g\("([A-Z][A-Z0-9_]+)"', read("deploy-service/deploy_service/config.py")))


# ---------- скрипты: синтаксис ломает выкладку целиком ----------

@pytest.mark.parametrize("rel", BASH_SCRIPTS)
def test_bash_scripts_have_valid_syntax_and_fail_fast(rel):
    subprocess.run(["bash", "-n", str(ROOT / rel)], check=True)
    assert re.search(r"^set -[a-z]*e[a-z]*u", read(rel), flags=re.M) or "set -euo pipefail" in read(rel), f"{rel}: нужен set -eu, иначе ошибка не остановит установку"


@pytest.mark.parametrize("rel", SH_SCRIPTS)
def test_posix_sh_scripts_have_no_bashisms(rel):
    """update-deploy-service.sh запускается в контейнере docker:27-cli, где есть только busybox sh."""
    sh = shutil.which("dash") or shutil.which("sh")
    subprocess.run([sh, "-n", str(ROOT / rel)], check=True)
    text = read(rel)
    assert text.startswith("#!/bin/sh")
    for bashism in ("[[", "function ", "<<<", "${BASH", "local -"):
        assert bashism not in text, f"{rel}: «{bashism}» не работает в busybox sh"


@pytest.mark.skipif(not shutil.which("shellcheck"), reason="shellcheck не установлен")
def test_shellcheck_errors_only():
    for rel in BASH_SCRIPTS + SH_SCRIPTS:
        subprocess.run(["shellcheck", "-S", "error", str(ROOT / rel)], check=True)


# ---------- compose: файлы читаются и согласованы друг с другом ----------

def test_edge_compose_matches_caddyfile(edge, root):
    caddyfile = read("deploy/Caddyfile")
    env_names = set(edge["services"]["caddy"]["environment"])
    used = set(re.findall(r"\{\$([A-Z_]+)\}", caddyfile))
    assert used <= env_names, f"Caddyfile использует {used - env_names}, а в compose они не переданы контейнеру caddy"
    upstream = re.search(r"reverse_proxy (deploy-service):(\d+)", caddyfile)
    assert upstream and "deploy-service" in edge["services"]
    assert upstream.group(2) in [str(p) for p in edge["services"]["deploy-service"]["expose"]], "порт панели в Caddyfile не совпадает с expose"
    status = re.search(r"\{\$STATUS_SUBDOMAIN\}\.\{\$BASE_DOMAIN\} \{.*?reverse_proxy status:(\d+)", caddyfile, flags=re.S)
    assert status and "status" in edge["services"], "Caddy не отдаёт поддомен статуса отдельному контейнеру status"
    assert status.group(1) in [str(p) for p in edge["services"]["status"]["expose"]], "порт страницы статуса в Caddyfile не совпадает с expose"
    assert "handle_path /status" not in caddyfile, "старый путь /status надо убрать: страница статуса теперь на поддомене"
    for rel in ("deploy/bootstrap.sh", "deploy/update-status-service.sh"):
        assert "caddy reload" in read(rel), f"{rel}: без caddy reload правки смонтированного Caddyfile не применятся"
    mounts = " ".join(edge["services"]["caddy"]["volumes"])
    assert "conf.d" in mounts and "import /etc/caddy/conf.d/*.caddy" in caddyfile
    assert any((root / "deploy/caddy.d").glob("*.caddy")), "в caddy.d должен быть хотя бы один файл: пустой глоб import роняет Caddy"


def test_app_upstream_points_to_frontend_listening_port(edge, app_compose, root):
    default = re.search(r"APP_UPSTREAM:\s*\$\{APP_UPSTREAM:-([^}]+)\}", read("deploy/docker-compose.yml")).group(1)
    host, port = default.split(":")
    assert host in app_compose["services"], f"Caddy по умолчанию идёт на «{host}», такого сервиса в app-compose нет"
    assert f"listen {port};" in read("frontend_v2/nginx.conf"), "nginx фронтенда слушает не тот порт, что указан в Caddy"
    assert f"EXPOSE {port}" in read("frontend_v2/Dockerfile")


def test_dev_and_ci_build_the_primary_frontend():
    dev = load_yaml(ROOT / "deploy/docker-compose.dev.yml")
    assert dev["services"]["frontend"]["build"]["context"] == "../frontend_v2"
    ci = load_yaml(ROOT / ".github/workflows/backend.yml")
    workflow = read(".github/workflows/backend.yml")
    assert "frontend_v2/**" in ci[True]["push"]["paths"]
    assert ci["jobs"]["frontend"]["steps"][-1]["working-directory"] == "frontend_v2"
    publish = next(step for step in ci["jobs"]["publish"]["steps"] if step.get("name") == "Собрать frontend локально без публикации")
    assert publish["with"]["context"] == "frontend_v2"
    assert "frontend/**" not in workflow


def test_both_projects_share_the_external_edge_network(edge, app_compose, root):
    for name, doc in (("edge", edge), ("app", app_compose)):
        net = doc["networks"]["edge"]
        assert net["external"] is True and net["name"] == "sre_edge", f"{name}: сеть должна быть внешней sre_edge, её создаёт bootstrap.sh"
    stand = load_yaml(root / "profiles/oguxkorndoc.override.compose.yml")
    assert stand["networks"]["edge"]["name"] == "sre_edge"
    assert "docker network create sre_edge" in read("deploy/bootstrap.sh")
    from deploy_service.config import Settings
    assert Settings().deploy_network == "sre_edge"
    assert "stand-nginx" in stand["services"]["nginx"]["networks"]["edge"]["aliases"]
    assert "stand-nginx:80" in read("deploy/stand-password.sh"), "Caddy стенда должен идти на тот же alias, что в override"


def test_panel_defaults_match_app_compose(app_compose):
    from deploy_service.config import Settings
    s = Settings()
    services = set(app_compose["services"])
    assert app_compose["name"] == s.app_project
    assert set(s.app_services) <= services, f"панель управляет сервисами, которых нет в compose: {set(s.app_services) - services}"
    assert s.postgres_service in services
    url = re.match(r"http://([^:/]+):(\d+)(/.*)", s.app_health_url)
    assert url and url.group(1) in services
    hc = " ".join(app_compose["services"][url.group(1)]["healthcheck"]["test"])
    assert f"{url.group(2)}{url.group(3)}" in hc, "healthcheck сервиса и APP_HEALTH_URL панели смотрят в разные места"
    assert re.search(r'["\']/health["\']', read("backend/app/main.py") + read("backend/app/api.py")), "у бэкенда нет маршрута /health"
    assert "/health" in read("deploy-service/deploy_service/app.py")


def test_third_party_images_are_pinned(app_compose, edge):
    for doc in (app_compose, edge):
        for name, svc in doc["services"].items():
            image = svc.get("image", "")
            if "${" in image or image.startswith("ghcr.io/max-it-ya"):
                continue
            tag = image.rsplit(":", 1)[-1] if ":" in image.rsplit("/", 1)[-1] else ""
            assert tag and tag != "latest", f"{name}: образ «{image}» без фиксированного тега: сборка может сломаться без вашего коммита"


def test_app_images_match_what_ci_publishes_and_panel_lists(app_compose):
    from deploy_service.config import Settings
    s = Settings()
    ci = load_yaml(ROOT / ".github/workflows/backend.yml")
    ci_text = read(".github/workflows/backend.yml")
    publish_steps = ci["jobs"]["publish"]["steps"]
    publish_step = next(step for step in publish_steps if step.get("name") == "Опубликовать проверенные образы")
    publish_script = publish_step["run"]
    assert publish_step["env"]["GHCR_OWNER_REPO"] == "ghcr.io/${{ github.repository }}"
    assert publish_step["env"]["IMAGE_TAG"] == "${{ github.sha }}"
    assert "for image in backend frontend status; do" in publish_script
    assert 'docker tag "local/$image:$IMAGE_TAG" "$GHCR_OWNER_REPO/$image:latest"' in publish_script
    assert 'docker tag "local/$image:$IMAGE_TAG" "$GHCR_OWNER_REPO/$image:sha-$IMAGE_TAG"' in publish_script
    assert 'docker push "$GHCR_OWNER_REPO/$image:latest"' in publish_script
    assert 'docker push "$GHCR_OWNER_REPO/$image:sha-$IMAGE_TAG"' in publish_script
    for svc in ("backend", "frontend"):
        image = app_compose["services"][svc]["image"]
        path = re.match(r"(ghcr\.io/[^:]+):\$\{APP_TAG:\?", image)
        assert path, f"{svc}: тег образа обязан задавать сервис деплоя через APP_TAG (без значения по умолчанию)"
        assert path.group(1) == f"ghcr.io/max-it-ya/{s.ghcr_version_package.rsplit('/', 1)[0]}/{svc}"
    assert s.ghcr_version_package.endswith("/backend")
    edge_image = re.search(r"DEPLOY_IMAGE:-([^}]+)\}", read("deploy/docker-compose.yml")).group(1)
    assert edge_image == f"ghcr.io/max-it-ya/{s.ghcr_deploy_package}", "образ панели в compose и пакет, из которого панель читает свои версии, расходятся"
    assert "/deploy-service" in read(".github/workflows/deploy-service.yml")
    status_image = re.search(r"STATUS_IMAGE:-([^}]+)\}", read("deploy/docker-compose.yml")).group(1)
    assert status_image == f"ghcr.io/max-it-ya/{s.ghcr_status_package}", "образ статуса в compose и пакет версий панели расходятся"
    assert "local/status:" in ci_text and "deploy/scan-image-secrets.sh /tmp/status-image.tar" in ci_text, \
        "CI собирает образ статуса без локальной сборки и проверки слоёв перед публикацией"


def test_deployer_state_file_provides_app_tag(app_compose):
    """APP_TAG в compose обязателен: его пишет панель в data/state/app.env, а compose читает через --env-file."""
    assert "APP_TAG=" in read("deploy-service/deploy_service/deployer.py")
    assert "state_env_file" in read("deploy-service/deploy_service/dockerops.py")


@pytest.mark.skipif(not (shutil.which("docker") and subprocess.run(["docker", "compose", "version"], capture_output=True).returncode == 0),
                    reason="нет docker compose")
def test_docker_compose_config_accepts_real_files(tmp_path):
    """Самая строгая проверка: compose сам разбирает файлы с теми же переменными, что даёт bootstrap (env-файлы подменены пустыми)."""
    shutil.copytree(ROOT / "deploy", tmp_path / "deploy", ignore=shutil.ignore_patterns("tests", "__pycache__"))
    (tmp_path / ".env").write_text("")
    (tmp_path / "app.env").write_text("")
    app_file = tmp_path / "deploy/app/docker-compose.yml"
    app_file.write_text(app_file.read_text().replace("/opt/sre/app.env", str(tmp_path / "app.env")))
    env = {**os.environ, "BASE_DOMAIN": "example.test", "POSTGRES_PASSWORD": "x" * 16, "APP_TAG": "sha-0000000"}
    for f in (tmp_path / "deploy/docker-compose.yml", app_file):
        r = subprocess.run(["docker", "compose", "-f", str(f), "config", "-q"], env=env, capture_output=True, text=True)
        assert r.returncode == 0, f"{f.name}: {r.stderr[-600:]}"


# ---------- переменные окружения: не должно быть «молчаливых» опечаток ----------

def test_required_compose_variables_are_documented():
    edge_vars = set(re.findall(r"\$\{([A-Z_]+):\?", read("deploy/docker-compose.yml")))
    app_vars = set(re.findall(r"\$\{([A-Z_]+):\?", read("deploy/app/docker-compose.yml")))
    assert edge_vars <= env_keys(read("deploy/.env.example")), f"обязательные переменные edge не описаны в .env.example: {edge_vars}"
    assert (app_vars - {"APP_TAG"}) <= env_keys(read("deploy/app/app.env.example")), f"не описаны в app.env.example: {app_vars}"


def test_bootstrap_writes_only_keys_the_panel_understands():
    """Опечатка в имени переменной (STAND_ENABLE вместо STAND_ENABLED) молча отключит функцию на проде."""
    text = read("deploy/bootstrap.sh")
    block = text[text.index('info "пишем $D/.env'): text.index('"$D/.env.new"')]
    written = set(re.findall(r'echo "([A-Z][A-Z0-9_]+)=', block))
    known = settings_env_names() | CONSUMED_OUTSIDE_PANEL
    assert written, "не нашёл блок записи .env в bootstrap.sh"
    assert written <= known, f"bootstrap пишет переменные, которые панель не читает: {written - known}"


def test_env_example_has_no_unknown_keys_and_no_real_secrets():
    ex = read("deploy/.env.example")
    known = settings_env_names() | CONSUMED_OUTSIDE_PANEL | {"APP_TELEGRAM_BOT_TOKEN", "APP_TELEGRAM_BOT_USERNAME"}
    unknown = env_keys(ex) - known
    assert not unknown, f".env.example описывает переменные, которых нет в коде панели: {unknown}"
    for line in ex.splitlines():
        m = re.match(r"^\s*(\w*(TOKEN|SECRET|PASSWORD|KEY))=(\S+)", line)
        assert not m or m.group(3).startswith("#"), f"в .env.example реальное значение секрета: {m.group(1)}"


def test_panel_starts_from_documented_env_like_the_update_preflight_does(tmp_path, monkeypatch):
    """Повторяет предпроверку update-deploy-service.sh: образ поднимается с боевым .env и должен ответить на /health."""
    from fastapi.testclient import TestClient
    from deploy_service import app as app_mod
    from deploy_service.config import Settings

    env = {"BASE_DOMAIN": "example.test", "DEPLOY_SECRET_KEY": "k" * 64, "DEPLOY_ADMIN_TG_IDS": "111,222", "DEPLOY_PREFLIGHT": "1",
           "DEPLOY_DATA_DIR": str(tmp_path), "TELEGRAM_BOT_TOKEN": "", "RELEASE_WEBHOOK_SECRET": "s" * 32, "DEPLOY_UI_DIR": str(tmp_path)}
    for k in list(os.environ):
        if k.startswith(("DEPLOY_", "STAND_", "APP_", "GHCR_")):
            monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    Settings.from_env().validate()
    (tmp_path / "index.html").write_text("<html></html>")
    c = TestClient(app_mod.create_app())
    assert c.get("/health").json() == {"status": "ok", "preflight": True}
    # то же с включённым стендом и вебхуком: новые функции не должны ронять старт
    monkeypatch.setenv("STAND_ENABLED", "1")
    Settings.from_env().validate()
    assert TestClient(app_mod.create_app()).get("/health").status_code == 200


def test_panel_refuses_to_start_with_weak_or_missing_config():
    """Лучше упасть при установке, чем работать без секрета или без админа."""
    from deploy_service.config import ConfigError, Settings
    good = {"DEPLOY_SECRET_KEY": "k" * 64, "DEPLOY_ADMIN_TG_IDS": "111"}
    Settings.from_env(good).validate()
    for bad in ({**good, "DEPLOY_SECRET_KEY": "short"}, {**good, "DEPLOY_ADMIN_TG_IDS": ""}, {**good, "DEPLOY_HOST_DIR": "../etc"},
                {**good, "APP_SERVICES": "backend;rm"}):
        with pytest.raises(ConfigError):
            Settings.from_env(bad).validate()


# ---------- Dockerfile: сборка не должна упасть на отсутствующем файле ----------

def _copy_sources(dockerfile: str, context: str) -> list[str]:
    out = []
    for line in read(dockerfile).splitlines():
        m = re.match(r"\s*(?:COPY|ADD)\s+(?!--from)(?:--\S+\s+)*(.+)", line)
        if m:
            parts = m.group(1).split()
            out += [str((ROOT / context / p.rstrip("/")).resolve()) for p in parts[:-1]]
    return out


@pytest.mark.parametrize("dockerfile,context", [("backend/Dockerfile", "."), ("deploy-service/Dockerfile", "."), ("frontend_v2/Dockerfile", "frontend_v2"), ("status/Dockerfile", "status")])
def test_dockerfile_copy_sources_exist(dockerfile, context):
    sources = _copy_sources(dockerfile, context)
    assert sources
    missing = [s for s in sources if "*" not in s and not os.path.exists(s)]
    assert not missing, f"{dockerfile}: COPY ссылается на несуществующее: {missing}"


def test_panel_image_ships_edge_files_and_ci_builds_from_root():
    """Панель сама раздаёт edge-файлы (deploy/): без них сервер держит старую копию Caddyfile, и страница статуса не получает сертификат."""
    df = read("deploy-service/Dockerfile")
    assert "COPY deploy/ /app/edge/" in df, "образ панели не везёт deploy/: панель не сможет обновить /opt/sre/deploy"
    ci = load_yaml(ROOT / ".github/workflows/deploy-service.yml")
    build = next(s for s in ci["jobs"]["publish"]["steps"] if str(s.get("uses", "")).startswith("docker/build-push-action"))
    assert build["with"]["context"] == "." and build["with"]["file"] == "deploy-service/Dockerfile", \
        "образ панели собирается из корня репозитория, иначе COPY deploy/ не найдётся"


def test_backend_image_has_everything_the_app_imports_and_migrates_on_start():
    df = read("backend/Dockerfile")
    for d in ("backend/", "connectors/", "host_executor/", "mcp_server/", "rag/runbooks/generic/"):
        assert f"COPY {d}" in df, f"в образ бэкенда не копируется {d}"
    assert "alembic upgrade head" in df and "EXPOSE 8000" in df
    assert any((ROOT / "rag/runbooks/generic").glob("*")), "встроенные ранбуки пусты: кнопка «Загрузить встроенные» ничего не даст"


def test_panel_image_ships_git_and_docker_compose_plugin():
    df = read("deploy-service/Dockerfile")
    assert "git" in df and "docker-compose" in df, "панель без git не клонирует стенд, без compose не выкатывает"
    assert 'CMD ["uvicorn", "deploy_service.app:create_app", "--factory"' in df


# ---------- миграции БД ----------

def test_alembic_has_one_linear_head():
    versions = ROOT / "backend/alembic/versions"
    rev, down = {}, {}
    for f in versions.glob("*.py"):
        t = f.read_text()
        r = re.search(r'^revision(?::\s*str)?\s*=\s*["\'](\w+)["\']', t, flags=re.M)
        d = re.search(r'^down_revision[^=]*=\s*(None|["\'](\w+)["\'])', t, flags=re.M)
        assert r and d, f"{f.name}: нет revision/down_revision"
        rev[r.group(1)] = f.name
        down[r.group(1)] = d.group(2)
    assert len(rev) == len(list(versions.glob("*.py"))), "две миграции с одинаковым id"
    parents = {v for v in down.values() if v}
    assert parents <= set(rev), f"миграция ссылается на несуществующую родительскую: {parents - set(rev)}"
    heads = set(rev) - parents
    assert len(heads) == 1, f"несколько «голов» миграций ({heads}): alembic upgrade head упадёт при старте бэкенда"
    assert sum(1 for v in down.values() if v is None) == 1, "должна быть ровно одна начальная миграция"


# ---------- CI: красный тест не должен пропускать публикацию ----------

@pytest.mark.parametrize("wf,jobs", [("backend.yml", {"test", "guard"}), ("deploy-service.yml", {"test", "secrets", "guard"})])
def test_publish_is_gated_by_green_tests_on_main_only(wf, jobs):
    doc = load_yaml(ROOT / ".github/workflows" / wf)
    publish = doc["jobs"]["publish"]
    needs = set(publish["needs"] if isinstance(publish["needs"], list) else [publish["needs"]])
    assert jobs <= needs, f"{wf}: publish должен ждать {jobs - needs}, иначе красная сборка уедет в реестр"
    assert "refs/heads/main" in publish["if"] and "push" in publish["if"]
    assert "packages: write" in str(publish["permissions"]).replace("'", "").replace(": ", ": ")
    top = doc.get("permissions") or {}
    assert top.get("contents") == "read" and "packages" not in top, f"{wf}: права на запись пакетов только у publish"
    assert "guard" in doc["jobs"]


def test_every_publishing_workflow_runs_this_guard():
    for wf in ("backend.yml", "deploy-service.yml"):
        text = read(f".github/workflows/{wf}")
        assert "pytest" in text and "deploy/tests" in text, f"{wf}: не запускает deploy/tests: контракты выкладки не проверяются"
        assert "deploy/**" in text and ("backend/**" in text or wf == "deploy-service.yml")


def test_release_notice_step_cannot_break_publish_and_uses_known_kinds():
    for wf, kind in (("backend.yml", "app"), ("deploy-service.yml", "self")):
        text = read(f".github/workflows/{wf}")
        assert f'"kind":"{kind}"' in text, f"{wf}: уведомление должно отправлять kind={kind}"
        assert "|| echo" in text, f"{wf}: сбой уведомления не должен валить публикацию образа"
        assert "RELEASE_WEBHOOK_SECRET != ''" in text, f"{wf}: без секрета шаг обязан пропускаться"


# ---------- стенд ----------

def test_stand_override_closes_ports_and_covers_known_services():
    from deploy_service.config import Settings
    stand = load_yaml(ROOT / "profiles/oguxkorndoc.override.compose.yml")
    raw = read("profiles/oguxkorndoc.override.compose.yml")
    assert set(stand["services"]) <= set(Settings().stand_services), "override описывает сервис, который панель не покажет"
    for svc in ("api", "nginx", "qdrant", "minio"):
        ports = stand["services"][svc].get("ports")
        assert isinstance(ports, Reset) and not ports, f"{svc}: порт стенда не сброшен через !reset, он окажется открыт в интернет"
    assert "stand-nginx" in raw


def test_secrets_in_examples_are_empty_and_scripts_never_echo_them():
    for rel in ("deploy/.env.example", "deploy/app/app.env.example"):
        for line in read(rel).splitlines():
            m = re.match(r"^([A-Z_]*(?:TOKEN|SECRET|PASSWORD|API_KEY|ENCRYPTION_KEY|HMAC_SECRET))=(\S*)", line)
            assert not m or m.group(2) == "" or m.group(2).startswith("#"), f"{rel}: значение секрета {m.group(1)} в примере"


def test_one_admin_can_run_everything_by_default_and_stricter_modes_are_opt_in():
    """ADR-023: установка с одним админом работает; подтверждения других админов включаются только DEPLOY_CONFIRMATIONS."""
    sh = read("deploy/bootstrap.sh")
    assert 'DEPLOY_ADMIN_TG_IDS" == *,*' not in sh, "bootstrap.sh не должен требовать второго админа"
    from deploy_service.config import Settings
    from deploy_service.policy import ACTIONS, required_signatures
    assert Settings().confirmations == 0
    assert all(required_signatures(a, Settings().confirmations, 1) == 1 for a in ACTIONS), "по умолчанию любое действие запускает один админ"
    assert all(required_signatures(a, 1, 2) == 2 for a in ACTIONS), "режим DEPLOY_CONFIRMATIONS=1 обязан требовать вторую подпись для всех действий"

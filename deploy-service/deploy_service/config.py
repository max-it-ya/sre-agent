"""Настройки сервиса деплоя: только переменные окружения (секреты в репозиторий не попадают)."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
SERVICE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,100}$")
REPO_RE = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
PATH_RE = re.compile(r"^/[A-Za-z0-9_./-]+$")


class ConfigError(RuntimeError):
    pass


def _bool(v: str | None, default: bool = False) -> bool:
    if v is None or v == "":
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


def _ids(v: str | None) -> set[int]:
    out: set[int] = set()
    for part in (v or "").replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if not part.lstrip("-").isdigit():
            raise ConfigError(f"DEPLOY_ADMIN_TG_IDS: «{part}» не число")
        out.add(int(part))
    return out


def _list(v: str | None, default: str = "") -> list[str]:
    return [x.strip() for x in (v if v is not None else default).split(",") if x.strip()]


@dataclass
class Settings:
    base_domain: str = "localhost"
    deploy_subdomain: str = "diploy"
    secret_key: str = ""
    admin_tg_ids: set[int] = field(default_factory=set)
    data_dir: Path = Path("/data")
    preflight: bool = False
    cookie_secure: bool = True
    session_ttl_seconds: int = 8 * 3600
    login_ttl_seconds: int = 300
    token_ttl_seconds: int = 60

    telegram_token: str = ""
    telegram_bot_username: str = ""

    app_project: str = "app"
    app_compose_file: str = "/opt/sre/deploy/app/docker-compose.yml"
    app_env_file: str = "/opt/sre/app.env"
    app_services: list[str] = field(default_factory=lambda: ["backend", "frontend", "postgres"])
    app_health_url: str = "http://backend:8000/health"
    smoke_urls: list[str] = field(default_factory=list)  # "имя=url"
    postgres_service: str = "postgres"
    postgres_user: str = "sre"
    postgres_db: str = "sre"
    backup_dir: Path = Path("/opt/sre/backups")
    backups_keep: int = 5
    health_timeout_seconds: int = 120

    ghcr_user: str = "max-it-ya"
    ghcr_owner: str = "max-it-ya"
    ghcr_version_package: str = "sre-agent-private/backend"
    ghcr_deploy_package: str = "sre-agent-private/deploy-service"
    ghcr_status_package: str = "sre-agent-private/status"
    status_deploy_token: str = ""        # читающий токен страницы статуса: только /internal/status
    ghcr_token: str = ""

    app_internal_url: str = ""
    telegram_shared_bot: bool = False   # общий бот: панель слушает и пересылает чужие входы приложению
    app_service_token: str = ""
    confirmations: int = 0               # подтверждений других админов на действие: 0 (по умолчанию, ADR-023), 1 или 2 (ADR-021)
    release_webhook_secret: str = ""    # общий секрет с CI (GitHub Secrets: RELEASE_WEBHOOK_SECRET); пусто = вебхук выключен

    # стенд Гоши (отдельная вкладка «Стенд»): код берётся из его репозитория только на чтение, наши настройки — в override-файле
    stand_enabled: bool = False
    stand_project: str = "oguxkorndoc"
    stand_subdomain: str = "stend"
    stand_repo_url: str = "https://github.com/Goshaloveu/oguxkorndoc"
    stand_repo_token: str = ""
    stand_ref: str = "main"
    stand_src_dir: str = "/opt/sre/stand/src"
    stand_override_file: str = "/opt/sre/deploy/stand/oguxkorndoc.override.compose.yml"
    stand_env_file: str = "/opt/sre/stand.env"
    stand_services: list[str] = field(default_factory=lambda: ["nginx", "api", "worker", "frontend", "postgres", "qdrant", "redis", "minio"])
    stand_timeout: int = 1800

    deploy_host_dir: str = "/opt/sre"
    deploy_project: str = "edge"
    deploy_network: str = "sre_edge"
    edge_src_dir: str = "/app/edge"   # свежие edge-файлы в образе панели: панель раскладывает их в $DEPLOY_HOST_DIR/deploy

    @property
    def state_env_file(self) -> Path:
        return self.data_dir / "state" / "app.env"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "deploy.db"

    @property
    def journal_file(self) -> Path:
        return self.data_dir / "journal.log"

    @property
    def stand_host(self) -> str:
        return f"{self.stand_subdomain}.{self.base_domain}"

    @property
    def deploy_host(self) -> str:
        return f"{self.deploy_subdomain}.{self.base_domain}"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Settings":
        e = os.environ if env is None else env
        g = e.get
        s = cls(
            base_domain=g("BASE_DOMAIN", "localhost"),
            deploy_subdomain=g("DEPLOY_SUBDOMAIN", "diploy"),
            secret_key=g("DEPLOY_SECRET_KEY", ""),
            admin_tg_ids=_ids(g("DEPLOY_ADMIN_TG_IDS")),
            data_dir=Path(g("DEPLOY_DATA_DIR", "/data")),
            preflight=_bool(g("DEPLOY_PREFLIGHT")),
            cookie_secure=_bool(g("COOKIE_SECURE"), True),
            telegram_token=g("TELEGRAM_BOT_TOKEN", ""),
            telegram_bot_username=g("TELEGRAM_BOT_USERNAME", "").lstrip("@"),
            app_project=g("APP_PROJECT", "app"),
            app_compose_file=g("APP_COMPOSE_FILE", "/opt/sre/deploy/app/docker-compose.yml"),
            app_env_file=g("APP_ENV_FILE", "/opt/sre/app.env"),
            app_services=_list(g("APP_SERVICES"), "backend,frontend,postgres"),
            app_health_url=g("APP_HEALTH_URL", "http://backend:8000/health"),
            smoke_urls=_list(g("SMOKE_URLS")),
            postgres_service=g("POSTGRES_SERVICE", "postgres"),
            postgres_user=g("POSTGRES_USER", "sre"),
            postgres_db=g("POSTGRES_DB", "sre"),
            backup_dir=Path(g("BACKUP_DIR", "/opt/sre/backups")),
            health_timeout_seconds=int(g("HEALTH_TIMEOUT_SECONDS", "120")),
            ghcr_user=g("GHCR_USER", "max-it-ya"),
            ghcr_owner=g("GHCR_OWNER", "max-it-ya"),
            ghcr_version_package=g("GHCR_VERSION_PACKAGE", "sre-agent-private/backend"),
            ghcr_deploy_package=g("GHCR_DEPLOY_PACKAGE", "sre-agent-private/deploy-service"),
            ghcr_status_package=g("GHCR_STATUS_PACKAGE", "sre-agent-private/status"),
            status_deploy_token=g("STATUS_DEPLOY_TOKEN", ""),
            ghcr_token=g("GHCR_TOKEN", ""),
            app_internal_url=g("APP_INTERNAL_URL", "").rstrip("/"),
            telegram_shared_bot=_bool(g("TELEGRAM_SHARED_BOT")),
            app_service_token=g("APP_SERVICE_TOKEN", ""),
            release_webhook_secret=g("RELEASE_WEBHOOK_SECRET", ""),
            confirmations=int(g("DEPLOY_CONFIRMATIONS", "0")),
            stand_enabled=_bool(g("STAND_ENABLED")), stand_project=g("STAND_PROJECT", "oguxkorndoc"), stand_subdomain=g("STAND_SUBDOMAIN", "stend"),
            stand_repo_url=g("STAND_REPO_URL", "https://github.com/Goshaloveu/oguxkorndoc").rstrip("/").removesuffix(".git"),
            stand_repo_token=g("STAND_REPO_TOKEN", ""), stand_ref=g("STAND_REF", "main"), stand_src_dir=g("STAND_SRC_DIR", "/opt/sre/stand/src"),
            stand_override_file=g("STAND_OVERRIDE_FILE", "/opt/sre/deploy/stand/oguxkorndoc.override.compose.yml"),
            stand_env_file=g("STAND_ENV_FILE", "/opt/sre/stand.env"),
            stand_services=_list(g("STAND_SERVICES"), "nginx,api,worker,frontend,postgres,qdrant,redis,minio"),
            deploy_host_dir=g("DEPLOY_HOST_DIR", "/opt/sre"),
            deploy_project=g("DEPLOY_PROJECT", "edge"),
            deploy_network=g("DEPLOY_NETWORK", "sre_edge"),
            edge_src_dir=g("DEPLOY_EDGE_SRC", "/app/edge"),
        )
        s.validate()
        return s

    def validate(self) -> None:
        if len(self.secret_key) < 32:
            raise ConfigError("DEPLOY_SECRET_KEY: нужно не меньше 32 символов (openssl rand -hex 32)")
        if not re.fullmatch(r"/[A-Za-z0-9_./-]+", self.deploy_host_dir):
            raise ConfigError("DEPLOY_HOST_DIR: абсолютный путь из букв, цифр и _ . / -")
        if not PATH_RE.match(self.edge_src_dir) or ".." in self.edge_src_dir:
            raise ConfigError("DEPLOY_EDGE_SRC: абсолютный путь без «..»")
        for svc in self.app_services:
            if not SERVICE_RE.match(svc):
                raise ConfigError(f"APP_SERVICES: недопустимое имя сервиса «{svc}»")
        if self.stand_enabled:
            if not REPO_RE.match(self.stand_repo_url):
                raise ConfigError("STAND_REPO_URL: ожидается https://github.com/владелец/репозиторий")
            if not REF_RE.match(self.stand_ref) or ".." in self.stand_ref:
                raise ConfigError("STAND_REF: недопустимое имя ветки или тега")
            if not SERVICE_RE.match(self.stand_project) or not SERVICE_RE.match(self.stand_subdomain):
                raise ConfigError("STAND_PROJECT и STAND_SUBDOMAIN: строчные буквы, цифры, - и _")
            for name in ("stand_src_dir", "stand_override_file", "stand_env_file"):
                if not PATH_RE.match(getattr(self, name)) or ".." in getattr(self, name):
                    raise ConfigError(f"{name.upper()}: абсолютный путь без «..»")
            for svc in self.stand_services:
                if not SERVICE_RE.match(svc):
                    raise ConfigError(f"STAND_SERVICES: недопустимое имя «{svc}»")
        if self.preflight:
            return  # предпроверка нового образа: без админов, бота и записи в боевые данные
        if not self.admin_tg_ids:
            raise ConfigError("DEPLOY_ADMIN_TG_IDS: нужен хотя бы один Telegram id админа")

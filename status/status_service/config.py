"""Настройки публичной страницы статуса: только переменные окружения."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

SERVICE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


class ConfigError(RuntimeError):
    pass


def _bool(v: str | None, default: bool = False) -> bool:
    if v is None or v == "":
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


def _list(v: str | None, default: str = "") -> list[str]:
    return [x.strip() for x in (v if v is not None else default).split(",") if x.strip()]


@dataclass
class Settings:
    base_domain: str = "localhost"
    deploy_subdomain: str = "diploy"
    site_url: str = ""
    panel_url: str = ""
    app_ready_url: str = "http://backend:8000/internal/readiness"
    deploy_status_url: str = "http://deploy-service:8080/internal/status"
    app_reports_url: str = "http://backend:8000/internal/public-reports"
    app_incidents_url: str = "http://backend:8000/internal/public-incidents"
    merge_hours: float = 0.0
    min_minutes: float = 0.0
    app_token: str = ""
    deploy_token: str = ""
    db_path: Path = Path("/data/status.db")
    interval_seconds: int = 10
    failure_threshold: int = 3
    timeout_seconds: float = 5.0
    raw_days: int = 90
    knowledge_services: list[str] = field(default_factory=lambda: ["backend", "postgres", "embeddings"])
    preflight: bool = False

    @property
    def public_url(self) -> str:
        return (self.site_url or f"https://{self.base_domain}").rstrip("/")

    @property
    def public_panel_url(self) -> str:
        return (self.panel_url or f"https://{self.deploy_subdomain}.{self.base_domain}/health").rstrip("/")

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Settings":
        e = os.environ if env is None else env
        g = e.get
        s = cls(
            base_domain=g("BASE_DOMAIN", "localhost"),
            deploy_subdomain=g("DEPLOY_SUBDOMAIN", "diploy"),
            site_url=g("STATUS_SITE_URL", ""),
            panel_url=g("STATUS_PANEL_URL", ""),
            app_ready_url=g("STATUS_APP_READY_URL", "http://backend:8000/internal/readiness"),
            deploy_status_url=g("STATUS_DEPLOY_STATUS_URL", "http://deploy-service:8080/internal/status"),
            app_reports_url=g("STATUS_APP_REPORTS_URL", "http://backend:8000/internal/public-reports"),
            app_incidents_url=g("STATUS_APP_INCIDENTS_URL", "http://backend:8000/internal/public-incidents"),
            merge_hours=float(g("STATUS_MERGE_HOURS", "0")),
            min_minutes=float(g("STATUS_MIN_MINUTES", "0")),
            app_token=g("STATUS_APP_TOKEN", ""),
            deploy_token=g("STATUS_DEPLOY_TOKEN", ""),
            db_path=Path(g("STATUS_DB_PATH", "/data/status.db")),
            interval_seconds=int(g("STATUS_INTERVAL_SECONDS", "10")),
            failure_threshold=int(g("STATUS_FAILURE_THRESHOLD", "3")),
            timeout_seconds=float(g("STATUS_TIMEOUT_SECONDS", "5")),
            raw_days=int(g("STATUS_RAW_DAYS", "90")),
            knowledge_services=_list(g("STATUS_KNOWLEDGE_SERVICES"), "backend,postgres,embeddings"),
            preflight=_bool(g("STATUS_PREFLIGHT")),
        )
        s.validate()
        return s

    def validate(self) -> None:
        if not self.preflight:
            if not self.app_token or not self.deploy_token:
                raise ConfigError("STATUS_APP_TOKEN и STATUS_DEPLOY_TOKEN обязательны")
        if self.interval_seconds < 5:
            raise ConfigError("STATUS_INTERVAL_SECONDS: не меньше 5 секунд")
        if not 1 <= self.failure_threshold <= 10:
            raise ConfigError("STATUS_FAILURE_THRESHOLD: от 1 до 10")
        if self.timeout_seconds <= 0 or self.timeout_seconds > 30:
            raise ConfigError("STATUS_TIMEOUT_SECONDS: больше 0 и не больше 30")
        if not 0 <= self.merge_hours <= 72:
            raise ConfigError("STATUS_MERGE_HOURS: от 0 до 72")
        if not 0 <= self.min_minutes <= 120:
            raise ConfigError("STATUS_MIN_MINUTES: от 0 до 120")
        if self.raw_days < 1:
            raise ConfigError("STATUS_RAW_DAYS: хотя бы один день")
        for name in self.knowledge_services:
            if not SERVICE_RE.match(name):
                raise ConfigError(f"STATUS_KNOWLEDGE_SERVICES: недопустимое имя «{name}»")
        if self.preflight:
            return
        for name, url in (("STATUS_APP_READY_URL", self.app_ready_url), ("STATUS_APP_REPORTS_URL", self.app_reports_url), ("STATUS_APP_INCIDENTS_URL", self.app_incidents_url), ("STATUS_DEPLOY_STATUS_URL", self.deploy_status_url),
                          ("STATUS_SITE_URL", self.public_url), ("STATUS_PANEL_URL", self.public_panel_url)):
            if not url.startswith(("http://", "https://")):
                raise ConfigError(f"{name}: нужен адрес http(s)")

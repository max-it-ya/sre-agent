"""Настройки только из переменных окружения. Секреты в репозиторий не попадают (см. .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


class ConfigError(RuntimeError):
    pass


def _bool(v: str | None, default: bool = False) -> bool:
    return default if v in (None, "") else v.strip().lower() in {"1", "true", "yes", "on"}


def _ids(v: str | None) -> set[int]:
    return {int(x) for x in (v or "").replace(";", ",").split(",") if x.strip().lstrip("-").isdigit()}


@dataclass
class Settings:
    database_url: str = ""
    confirm_hmac_secret: str = ""
    secrets_encryption_key: str = ""
    base_domain: str = "localhost"
    cookie_secure: bool = True
    dev_single_confirm: bool = False
    bootstrap_admin_ids: set[int] = field(default_factory=set)
    service_token: str = ""
    status_app_token: str = ""          # читающий токен страницы статуса: только /internal/readiness
    rag_min_score: float = 0.3
    telegram_token: str = ""
    telegram_bot_username: str = ""
    telegram_polling: bool = True      # False при общем боте: обновления приходят от панели (/internal/telegram/update)
    session_ttl_seconds: int = 8 * 3600
    login_ttl_seconds: int = 300
    token_ttl_seconds: int = 60
    request_ttl_seconds: int = 900
    # LLM (Yandex AI Studio, OpenAI-совместимый API)
    llm_base_url: str = "https://ai.api.cloud.yandex.net/v1"
    llm_api_key: str = ""
    llm_folder_id: str = ""
    llm_auth_scheme: str = "Bearer"
    model_cheap: str = ""
    model_strong: str = ""
    model_embed: str = ""
    model_vision: str = ""            # модель зрения для изображений в чате; пусто — вложения отключены
    llm_timeout: float = 60.0
    llm_max_retries: int = 2
    llm_reasoning_tokens: int = 4000   # запас на рассуждения моделей-«thinking»: прибавляется к max_tokens
    embed_dim: int = 384
    embed_base_url: str = ""           # свой сервис эмбеддингов (OpenAI-совместимый /v1/embeddings), напр. http://embeddings:80/v1
    embed_api_key: str = ""
    embed_prefix: bool = True          # e5-модели требуют префиксы «query: »/«passage: »
    price_per_1k: dict[str, tuple[float, float]] = field(default_factory=dict)  # слот -> (вход, выход), руб/1000 ток.
    # лимиты
    max_investigation_steps: int = 12
    max_investigation_tokens: int = 200000
    guest_daily_tokens: int = 20000
    # возможности агентов (ADR-029): включаются админом в «Настройках»; выключены по умолчанию
    shell_enabled: bool = False
    offender_enabled: bool = False
    autoapprove_enabled: bool = False   # автоапрув (ADR-042): выключен по умолчанию
    autoapprove_chat: bool = True       # для каких агентов он работает, когда включён
    autoapprove_incident: bool = True
    autoapprove_ask_always: bool = False
    autoapprove_deny: str = ""          # дополнительные запреты: регулярные выражения по одному в строке
    autoapprove_soft: bool = False      # мягкий фильтр чтения своей инфраструктуры (ADR-043): выключен по умолчанию
    autoapprove_unlimited: bool = True  # «без лимитов» (ADR-043): по умолчанию счётчики ниже не применяются
    autoapprove_per_hour: int = 2       # на сервис, когда «без лимитов» снято
    autoapprove_per_day: int = 10
    free_chat: bool = False             # свободный режим (ADR-044): выключен по умолчанию
    free_incident: bool = False
    free_unrestricted: bool = False     # «без ограничений»: снимает папки проекта и запреты на удаление (критические пути, секреты, push остаются)
    free_endless: bool = False          # при инциденте агент продолжает, пока не починит или не признает, что не может
    grant_enabled: bool = False         # «Контроль гранта» (ADR-046): выключен по умолчанию
    grant_warn_rub: int = 500           # остаток ниже: оранжевая плашка и пуш админам
    grant_stop_rub: int = 150           # остаток ниже: блок вызовов модели
    grant_account_stop_rub: int = 50    # счёт отключается (агенты переходят на следующий), когда его остаток ниже; раньше — только по кнопке «Выключить»
    grant_resume_rub: int = 200         # остаток не ниже: блок снимается сам
    grant_level: str = "off"            # off / ok / warn / stop — считает GrantGuard
    grant_blocked: bool = False         # вызовы генерации текста не выполняются
    free_dirs: str = ""                 # папки проекта, по одной в строке; пусто — режим ничего не разрешает
    chat_continuations: int = 3         # автоматических продолжений агента подряд на одно сообщение человека
    free_steps: int = 20                # команд за один самостоятельный проход при инциденте
    offender_project: str = ""          # пусто — compose_project из активного профиля
    instructions: dict[str, str] = field(default_factory=dict)   # правки инструкций агентов из «Настроек» (ADR-032); пусто — умолчания из кода
    # инциденты (ADR-030): настраиваются админом в «Настройках»
    incidents_enabled: bool = True
    incident_interval_s: int = 60
    incident_threshold: int = 3
    incident_merge_minutes: int = 10
    incident_max_investigations: int = 1
    incident_daily_tokens: int = 1000000
    # исполнитель и профиль
    host_executor_socket: str = "/run/sre/host_executor.sock"
    allowed_restart_targets: list[str] = field(default_factory=list)
    docker_project_filter: str = ""
    github_repo: str = ""
    github_token: str = ""
    policy_file: Path = Path(__file__).resolve().parent.parent / "policy.json"
    work_dir: Path = Path("/var/lib/sre")
    builtin_docs_dir: Path = Path("/srv/rag/builtin")      # универсальные ранбуки внутри образа

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Settings":
        e = os.environ if env is None else env
        g = e.get
        prices = {}
        for slot in ("CHEAP", "STRONG", "EMBED"):
            pin, pout = g(f"PRICE_{slot}_IN"), g(f"PRICE_{slot}_OUT")
            if pin or pout:
                prices[slot.lower()] = (float(pin or 0), float(pout or 0))
        return cls(
            database_url=g("DATABASE_URL", ""), confirm_hmac_secret=g("CONFIRM_HMAC_SECRET", ""),
            secrets_encryption_key=g("SECRETS_ENCRYPTION_KEY", ""), base_domain=g("BASE_DOMAIN", "localhost"),
            cookie_secure=_bool(g("COOKIE_SECURE"), True), dev_single_confirm=_bool(g("DEV_SINGLE_CONFIRM")),
            bootstrap_admin_ids=_ids(g("BOOTSTRAP_ADMIN_TG_IDS")), service_token=g("APP_SERVICE_TOKEN", ""),
            status_app_token=g("STATUS_APP_TOKEN", ""),
            rag_min_score=float(g("RAG_MIN_SCORE", "0.3")), telegram_token=g("TELEGRAM_BOT_TOKEN", ""),
            telegram_bot_username=g("TELEGRAM_BOT_USERNAME", "").lstrip("@"), telegram_polling=_bool(g("TELEGRAM_POLLING"), True),
            llm_base_url=g("LLM_BASE_URL", "https://ai.api.cloud.yandex.net/v1").rstrip("/"),
            llm_api_key=g("YANDEX_API_KEY", ""), llm_folder_id=g("YANDEX_FOLDER_ID", ""),
            llm_auth_scheme=g("LLM_AUTH_SCHEME", "Bearer"), model_cheap=g("MODEL_CHEAP", ""), model_strong=g("MODEL_STRONG", ""),
            model_embed=g("MODEL_EMBED", ""), model_vision=g("MODEL_VISION", ""), llm_timeout=float(g("LLM_TIMEOUT", "60")), llm_max_retries=int(g("LLM_MAX_RETRIES", "2")), llm_reasoning_tokens=int(g("LLM_REASONING_TOKENS", "4000")),
            embed_dim=int(g("EMBED_DIM", "384")), embed_base_url=g("EMBED_BASE_URL", "").rstrip("/"), embed_api_key=g("EMBED_API_KEY", ""),
            embed_prefix=_bool(g("EMBED_PREFIX"), True), price_per_1k=prices,
            max_investigation_steps=int(g("MAX_INVESTIGATION_STEPS", "12")),
            max_investigation_tokens=int(g("MAX_INVESTIGATION_TOKENS", "200000")),
            guest_daily_tokens=int(g("GUEST_DAILY_TOKENS", "20000")),
            incidents_enabled=_bool(g("INCIDENTS_ENABLED"), True),
            incident_interval_s=int(g("INCIDENT_INTERVAL_S", "60")), incident_threshold=int(g("INCIDENT_THRESHOLD", "3")),
            incident_merge_minutes=int(g("INCIDENT_MERGE_MINUTES", "10")), incident_max_investigations=int(g("INCIDENT_MAX_INVESTIGATIONS", "1")),
            incident_daily_tokens=int(g("INCIDENT_DAILY_TOKENS", "1000000")),
            host_executor_socket=g("HOST_EXECUTOR_SOCKET", "/run/sre/host_executor.sock"),
            allowed_restart_targets=[x.strip() for x in g("ALLOWED_RESTART_TARGETS", "").split(",") if x.strip()],
            docker_project_filter=g("DOCKER_PROJECT_FILTER", ""), github_repo=g("GITHUB_REPO", ""), github_token=g("GITHUB_TOKEN", ""),
            work_dir=Path(g("SRE_WORK_DIR", "/var/lib/sre")), builtin_docs_dir=Path(g("BUILTIN_DOCS_DIR", "/srv/rag/builtin")),
        )

    def require_runtime(self) -> None:
        """Проверка перед боевым запуском: без секретов подтверждения сервис не стартует."""
        if len(self.confirm_hmac_secret) < 32:
            raise ConfigError("CONFIRM_HMAC_SECRET: нужно не меньше 32 символов")
        if not self.database_url:
            raise ConfigError("DATABASE_URL не задан")

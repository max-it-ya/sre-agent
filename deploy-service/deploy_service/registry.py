"""Список тегов из приватного GHCR через GitHub API (нужен GHCR_TOKEN с read:packages)."""
from __future__ import annotations

import time
from typing import Protocol
from urllib.parse import quote

import httpx

from .config import Settings


class RegistryError(RuntimeError):
    pass


def _api_message(r: httpx.Response) -> str:
    """Текст ошибки GitHub. Это внешние данные: убираем управляющие символы и переводы строк и обрезаем,
    чтобы не тащить в интерфейс и журнал чужой текст как есть (инвариант AGENTS.md №1)."""
    try:
        raw = r.json()
    except ValueError:
        return ""
    text = raw.get("message") if isinstance(raw, dict) else None
    if not isinstance(text, str):
        return ""
    return " ".join("".join(c for c in text if c.isprintable()).split())[:200]


def _rate_limited(r: httpx.Response, detail: str) -> bool:
    """403 у GitHub значит не только «нет прав», но и «исчерпан лимит запросов» — это разные вещи.
    Признаки: нулевой остаток (основной лимит), заголовок retry-after и сам текст — вторичный лимит
    приходит без остатка в заголовках, поэтому одного заголовка мало."""
    if r.headers.get("x-ratelimit-remaining") == "0" or r.headers.get("retry-after"):
        return True
    return "rate limit" in detail.lower()


def _reset_note(r: httpx.Response) -> str:
    """Когда сбросится лимит. Необязательная подробность: без заголовка лимит всё равно остаётся лимитом."""
    reset = r.headers.get("x-ratelimit-reset", "")
    if reset.isdigit():
        left = int(reset) - int(time.time())
        if left > 0:
            return f", сбросится через {max(1, (left + 59) // 60)} мин"
    return ""


class Registry(Protocol):
    def list_tags(self, package: str | None = None) -> list[dict]: ...
    def list_versions(self, package: str | None = None) -> list[dict]: ...


class GhcrRegistry:
    def __init__(self, cfg: Settings, client: httpx.Client | None = None):
        self.cfg = cfg
        self._client = client or httpx.Client(timeout=20)

    def list_versions(self, package: str | None = None) -> list[dict]:
        """Версии образа, новейшая первой: {id, tags, created_at}. У одной версии может быть несколько тегов (latest, sha-…)."""
        c = self.cfg
        if not c.ghcr_token:
            raise RegistryError("GHCR_TOKEN не задан: приватный реестр недоступен")
        url = f"https://api.github.com/users/{c.ghcr_owner}/packages/container/{quote(package or c.ghcr_version_package, safe='')}/versions"
        out: list[dict] = []
        page = 1
        while page <= 5:
            try:
                r = self._client.get(url, params={"per_page": 100, "page": page}, headers={
                    "Authorization": f"Bearer {c.ghcr_token}", "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28"})
            except httpx.HTTPError as e:
                raise RegistryError(f"реестр недоступен: {type(e).__name__}") from e
            if r.status_code != 200:
                raise self._http_error(r)
            items = r.json()
            for v in items:
                tags = v.get("metadata", {}).get("container", {}).get("tags") or []
                if tags:                                  # версии без тегов (промежуточные слои) не показываем
                    out.append({"id": v.get("id"), "tags": tags, "created_at": v.get("created_at", "")})
            if len(items) < 100:
                break
            page += 1
        out.sort(key=lambda x: x["created_at"], reverse=True)
        return out

    def list_tags(self, package: str | None = None) -> list[dict]:
        return [{"tag": t, "created_at": v["created_at"]} for v in self.list_versions(package) for t in v["tags"]]

    @staticmethod
    def _http_error(r: httpx.Response) -> RegistryError:
        """Понятный отказ вместо общей фразы: 401 и 403 — разные причины, и 403 бывает не от прав, а от лимита."""
        detail = _api_message(r)
        tail = f" (GitHub: {detail})" if detail else ""
        if r.status_code in (401, 403):
            if _rate_limited(r, detail):
                return RegistryError(f"исчерпан лимит запросов к GitHub API{_reset_note(r)}: "
                                     "токен в порядке, повторите позже")
            if r.status_code == 401:
                return RegistryError("GHCR_TOKEN отклонён: токен неверный или истёк — выпустите новый classic-токен "
                                     "со скоупом read:packages" + tail)
            return RegistryError("GHCR_TOKEN отклонён: нет доступа read:packages — нужен classic-токен (fine-grained "
                                 "этот маршрут не открывает), и владелец пакета должен совпадать с GHCR_OWNER" + tail)
        if r.status_code == 404:
            return RegistryError("пакет не найден: проверьте GHCR_OWNER и GHCR_VERSION_PACKAGE (образ ещё не "
                                 "опубликован?), а для пакета организации маршрут /users не подходит" + tail)
        return RegistryError(f"реестр ответил {r.status_code}" + tail)


class FakeRegistry:
    """tags: каждый тег — отдельная версия (новейшая первой); versions: список списков тегов одной версии."""

    def __init__(self, tags: list[str] | None = None, fail: bool = False, versions: list[list[str]] | None = None):
        self.versions = versions if versions is not None else [[t] for t in (tags if tags is not None else ["v0.2.0", "v0.1.0", "latest"])]
        self.fail = fail

    def list_versions(self, package: str | None = None) -> list[dict]:
        if self.fail:
            raise RegistryError("реестр недоступен")
        return [{"id": 1000 - i, "tags": list(t), "created_at": f"2026-12-{20 - i:02d}T00:00:00Z"} for i, t in enumerate(self.versions)]

    def list_tags(self, package: str | None = None) -> list[dict]:
        return [{"tag": t, "created_at": v["created_at"]} for v in self.list_versions(package) for t in v["tags"]]

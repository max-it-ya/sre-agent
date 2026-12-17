"""Внутренний API приложения для управления юзерами (вкладка «Юзеры»). Если приложение лежит — «недоступно»."""
from __future__ import annotations

from typing import Protocol

import httpx

from .config import Settings


class AppApiError(RuntimeError):
    pass


class AppApi(Protocol):
    def available(self) -> bool: ...
    def list_users(self) -> list[dict]: ...
    def apply(self, op: str, tg_id: int, role: str | None, hours: int | None) -> str: ...


class HttpAppApi:
    def __init__(self, cfg: Settings):
        self.cfg = cfg

    def _client(self) -> httpx.Client:
        if not self.cfg.app_internal_url or not self.cfg.app_service_token:
            raise AppApiError("APP_INTERNAL_URL / APP_SERVICE_TOKEN не заданы")
        return httpx.Client(base_url=self.cfg.app_internal_url, timeout=10,
                            headers={"Authorization": f"Bearer {self.cfg.app_service_token}"})

    def available(self) -> bool:
        try:
            with self._client() as c:
                return c.get("/internal/health").status_code == 200
        except (httpx.HTTPError, AppApiError):
            return False

    def list_users(self) -> list[dict]:
        try:
            with self._client() as c:
                r = c.get("/internal/users")
                r.raise_for_status()
                return r.json()
        except httpx.HTTPError as e:
            raise AppApiError("приложение недоступно") from e

    def apply(self, op: str, tg_id: int, role: str | None, hours: int | None) -> str:
        try:
            with self._client() as c:
                r = c.post("/internal/users", json={"op": op, "tg_id": tg_id, "role": role, "hours": hours})
                r.raise_for_status()
                return f"{op}: {tg_id}"
        except httpx.HTTPError as e:
            raise AppApiError("приложение недоступно") from e


class FakeAppApi:
    def __init__(self, up: bool = True):
        self.up, self.users, self.calls = up, [{"tg_id": 100, "role": "user", "expires": None}], []

    def available(self) -> bool: return self.up
    def list_users(self) -> list[dict]:
        if not self.up:
            raise AppApiError("приложение недоступно")
        return self.users
    def apply(self, op, tg_id, role, hours) -> str:
        if not self.up:
            raise AppApiError("приложение недоступно")
        self.calls.append((op, tg_id, role, hours))
        return f"{op}: {tg_id}"

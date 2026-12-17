"""Отказы GHCR: 401, 403 (в том числе от лимита запросов) и 404 должны объяснять разное.

Раньше все три сводились к «GHCR_TOKEN отклонён: нужен доступ read:packages» — из-за этого лимит запросов
выглядел как протухший токен, и рабочий токен шли менять.
"""
import httpx
import pytest

from deploy_service.config import Settings
from deploy_service.registry import GhcrRegistry, RegistryError


class Resp:
    """Ответ GitHub: только то, что читает реестр."""

    def __init__(self, status: int, body=None, headers: dict | None = None):
        self.status_code, self._body, self.headers = status, body, headers or {}

    def json(self):
        if self._body is None:
            raise ValueError("тела нет")
        return self._body


class Client:
    def __init__(self, r: Resp):
        self.r = r

    def get(self, *a, **kw) -> Resp:
        return self.r


def registry(status: int, body=None, headers: dict | None = None) -> GhcrRegistry:
    cfg = Settings(secret_key="k" * 40, ghcr_token="tok", ghcr_owner="acme")
    return GhcrRegistry(cfg, client=Client(Resp(status, body, headers)))


def test_missing_token_is_reported_before_any_request():
    cfg = Settings(secret_key="k" * 40, ghcr_token="", ghcr_owner="acme")
    with pytest.raises(RegistryError) as e:
        GhcrRegistry(cfg, client=Client(Resp(200, []))).list_versions("acme/app")
    assert "не задан" in str(e.value)


def test_401_points_at_expired_token():
    with pytest.raises(RegistryError) as e:
        registry(401, {"message": "Bad credentials"}).list_versions("acme/app")
    text = str(e.value)
    assert "истёк" in text and "read:packages" in text and "Bad credentials" in text


def test_403_without_rate_limit_points_at_scope():
    with pytest.raises(RegistryError) as e:
        registry(403, {"message": "Resource not accessible by personal access token"}).list_versions("acme/app")
    text = str(e.value)
    assert "read:packages" in text and "fine-grained" in text


def test_403_from_rate_limit_does_not_blame_the_token():
    with pytest.raises(RegistryError) as e:
        registry(403, {"message": "API rate limit exceeded"}, {"x-ratelimit-remaining": "0"}).list_versions("acme/app")
    text = str(e.value)
    assert "лимит" in text and "токен в порядке" in text
    assert "read:packages" not in text


def test_secondary_rate_limit_without_remaining_header():
    """Вторичный лимит приходит без остатка в заголовках — узнаём по тексту и retry-after."""
    with pytest.raises(RegistryError) as e:
        registry(403, {"message": "You have exceeded a secondary rate limit"}).list_versions("acme/app")
    assert "лимит" in str(e.value) and "read:packages" not in str(e.value)

    with pytest.raises(RegistryError) as e:
        registry(403, {"message": "Forbidden"}, {"retry-after": "60"}).list_versions("acme/app")
    assert "лимит" in str(e.value)


def test_rate_limit_reports_minutes_left():
    reset = f"{int(__import__('time').time()) + 120}"
    with pytest.raises(RegistryError) as e:
        registry(403, {}, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": reset}).list_versions("acme/app")
    assert "мин" in str(e.value)


def test_404_hints_at_owner_and_org_route():
    with pytest.raises(RegistryError) as e:
        registry(404, {"message": "Not Found"}).list_versions("acme/app")
    text = str(e.value)
    assert "GHCR_OWNER" in text and "/users" in text


def test_github_text_is_trimmed_and_cleaned():
    """Текст GitHub — внешние данные: без переводов строк и управляющих символов, с ограничением длины."""
    with pytest.raises(RegistryError) as e:
        registry(401, {"message": "первая\nвторая\x00" + "я" * 500}).list_versions("acme/app")
    text = str(e.value)
    assert "\n" not in text and "\x00" not in text
    assert len(text) < 400


def test_body_without_json_does_not_break_the_error():
    with pytest.raises(RegistryError) as e:
        registry(502, None).list_versions("acme/app")
    assert "502" in str(e.value)


def test_ok_parses_versions_and_drops_untagged():
    body = [
        {"id": 3, "created_at": "2026-12-03T00:00:00Z", "metadata": {}},                          # промежуточный слой
        {"id": 2, "created_at": "2026-12-02T00:00:00Z", "metadata": {"container": {"tags": ["v2"]}}},
        {"id": 1, "created_at": "2026-12-01T00:00:00Z", "metadata": {"container": {"tags": ["v1", "latest"]}}},
    ]
    out = registry(200, body).list_versions("acme/app")
    assert [v["tags"] for v in out] == [["v2"], ["v1", "latest"]]        # новейшая первой, без тегов — нет
    assert [t["tag"] for t in registry(200, body).list_tags("acme/app")] == ["v2", "v1", "latest"]

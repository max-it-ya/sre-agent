"""Коннектор GitHub: история коммитов и деплоев. Только чтение, токен — из секретов."""
from __future__ import annotations

import re

import httpx

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class GitHub:
    def __init__(self, repo: str, token: str = "", client: httpx.Client | None = None):
        if not REPO_RE.match(repo):
            raise ValueError("repo: ожидается owner/name")
        self.repo, self.token = repo, token
        self.http = client or httpx.Client(timeout=15)

    def _get(self, path: str, params: dict | None = None) -> list | dict:
        h = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        r = self.http.get(f"https://api.github.com/repos/{self.repo}{path}", params=params, headers=h)
        if r.status_code in (401, 403):
            raise PermissionError("GitHub отклонил токен или лимит запросов исчерпан")
        if r.status_code == 404:
            raise LookupError("репозиторий не найден или нет доступа")
        r.raise_for_status()
        return r.json()

    def deploy_history(self, since: str | None = None, limit: int = 20) -> list[dict]:
        params: dict = {"per_page": max(1, min(int(limit), 50))}
        if since:
            params["since"] = since
        commits = self._get("/commits", params)
        return [{"sha": c["sha"][:10], "author": (c.get("commit", {}).get("author") or {}).get("name", ""),
                 "date": (c.get("commit", {}).get("author") or {}).get("date", ""),
                 "message": (c.get("commit", {}).get("message") or "").splitlines()[0][:200]} for c in commits]

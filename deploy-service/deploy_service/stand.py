"""Стенд Гоши: код из его репозитория (только чтение), сборка и запуск compose-проекта со ссылкой на наш override-файл.

Репозиторий стенда не меняем: клон лежит в STAND_SRC_DIR, наши настройки (лимиты, сеть, закрытые порты) — в override-файле.
Нет shell: только белый список команд git и docker compose с проверенными аргументами."""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import subprocess
import time
from pathlib import Path
from typing import Protocol

from . import envfile
from .config import REF_RE, SERVICE_RE, Settings
from .dockerops import OpsError

# Переменные окружения панели в команды стенда не передаём: docker compose подставляет ${POSTGRES_USER} из процесса раньше, чем из .env,
# и стенд получал бы настройки самой панели/основного приложения (пользователь sre вместо docsearch).
_PASS_ENV = re.compile(r"^(PATH|HOME|LANG|LC_\w+|TZ|TMPDIR|DOCKER_\w+|XDG_\w+|SSL_CERT_\w+|(HTTPS?|NO)_PROXY|(https?|no)_proxy)$")


def clean_env() -> dict:
    return {k: v for k, v in os.environ.items() if _PASS_ENV.match(k)}


MIN_COMPOSE = (2, 24, 4)         # нужен `ports: !reset` в override-файле
# значения из .env.example стенда, которые при первом создании stand.env заменяются случайными
GENERATE = ("SECRET_KEY", "POSTGRES_PASSWORD", "MINIO_SECRET_KEY")


class StandOps(Protocol):
    def sync(self, ref: str) -> str: ...
    def up(self) -> str: ...
    def stop(self) -> str: ...
    def restart(self, service: str) -> str: ...
    def status(self) -> list[dict]: ...
    def current(self) -> dict: ...
    def logs(self, service: str, lines: int) -> str: ...


def _ver(s: str) -> tuple[int, ...]:
    m = re.match(r"v?(\d+)\.(\d+)\.(\d+)", s.strip())
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)


class ComposeStand:
    def __init__(self, cfg: Settings):
        self.cfg = cfg

    # ---- низкий уровень
    def _run(self, cmd: list[str], *, env: dict | None = None, timeout: int | None = None, cwd: str | None = None) -> str:
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout or self.cfg.stand_timeout, shell=False, cwd=cwd,
                               env={**clean_env(), **(env or {})})
        except subprocess.TimeoutExpired as e:
            raise OpsError(f"таймаут команды ({cmd[0]} {cmd[1] if len(cmd) > 1 else ''})") from e
        except FileNotFoundError as e:
            raise OpsError(f"{cmd[0]} не найден в образе сервиса деплоя") from e
        if p.returncode != 0:
            out = (p.stderr or p.stdout or "ошибка").strip()
            if self.cfg.stand_repo_token:
                out = out.replace(self.cfg.stand_repo_token, "***")
            raise OpsError(out[-1500:])
        return (p.stdout or "").strip()

    def _git_env(self) -> dict:
        if not self.cfg.stand_repo_token:
            return {"GIT_TERMINAL_PROMPT": "0"}
        b = base64.b64encode(f"x-access-token:{self.cfg.stand_repo_token}".encode()).decode()      # токен не попадает в командную строку
        return {"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraheader", "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {b}"}

    def _compose(self) -> list[str]:
        c = self.cfg
        cmd = ["docker", "compose", "-p", c.stand_project, "--project-directory", c.stand_src_dir, "-f", f"{c.stand_src_dir}/docker-compose.yml"]
        if Path(c.stand_override_file).exists():
            cmd += ["-f", c.stand_override_file]
        return cmd

    # ---- код
    def sync(self, ref: str) -> str:
        c = self.cfg
        if not REF_RE.match(ref) or ".." in ref:
            raise OpsError("недопустимое имя ветки, тега или коммита")
        src = Path(c.stand_src_dir)
        env = self._git_env()
        if not (src / ".git").exists():
            src.parent.mkdir(parents=True, exist_ok=True)
            self._run(["git", "clone", "--no-tags", c.stand_repo_url + ".git", str(src)], env=env, timeout=900)
        self._run(["git", "-C", str(src), "fetch", "--tags", "--prune", "--force", "origin"], env=env, timeout=900)
        sha = ""
        for cand in (f"origin/{ref}", ref):
            try:
                sha = self._run(["git", "-C", str(src), "rev-parse", "--verify", "--quiet", f"{cand}^{{commit}}"], timeout=30)
                break
            except OpsError:
                continue
        if not sha:
            raise OpsError(f"«{ref}» нет в репозитории стенда (ни ветка, ни тег, ни коммит)")
        self._run(["git", "-C", str(src), "checkout", "--force", "--detach", sha], timeout=120)
        cur = self.current()
        return f"код стенда: {cur['commit']} {cur['subject']}"

    def current(self) -> dict:
        src = self.cfg.stand_src_dir
        if not (Path(src) / ".git").exists():
            return {"commit": "", "subject": "", "date": ""}
        try:
            out = self._run(["git", "-C", src, "log", "-1", "--format=%h%x1f%s%x1f%cI"], timeout=30)
            h, s, d = (out.split("\x1f") + ["", "", ""])[:3]
            return {"commit": h, "subject": s[:200], "date": d}
        except OpsError:
            return {"commit": "", "subject": "", "date": ""}

    # ---- окружение стенда
    def _seed_env(self) -> bool:
        """При первом запуске создаёт stand.env из .env.example стенда; пароли и ключи заменяются случайными."""
        c, dst = self.cfg, Path(self.cfg.stand_env_file)
        if dst.exists() and dst.stat().st_size > 0:
            return False
        ex = Path(c.stand_src_dir) / ".env.example"
        if not ex.exists():
            raise OpsError("в репозитории стенда нет .env.example: задайте переменные стенда во вкладке «Стенд → Окружение»")
        lines = []
        for line in ex.read_text().splitlines():
            k = line.split("=", 1)[0].strip()
            lines.append(f"{k}={secrets.token_hex(24)}" if k in GENERATE and "=" in line and not line.lstrip().startswith("#") else line)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text("\n".join(lines) + "\n")
        os.chmod(dst, 0o600)
        return True

    def _install_env(self) -> None:
        """Compose стенда читает .env из каталога проекта; копия делается на каждый запуск из нашего stand.env."""
        src, dst = Path(self.cfg.stand_env_file), Path(self.cfg.stand_src_dir) / ".env"
        dst.write_text(src.read_text())
        os.chmod(dst, 0o600)

    # ---- запуск
    def _check_compose(self) -> None:
        v = _ver(self._run(["docker", "compose", "version", "--short"], timeout=30))
        if v < MIN_COMPOSE:
            raise OpsError("нужен docker compose не ниже 2.24.4 (override использует `ports: !reset`); обновите docker-compose-v2 на сервере")

    def up(self) -> str:
        self._check_compose()
        seeded = self._seed_env()
        self._install_env()
        out = self._run(self._compose() + ["up", "-d", "--build", "--remove-orphans"])
        return ("создан stand.env из .env.example (пароли сгенерированы); " if seeded else "") + (out.splitlines()[-1] if out else "стенд запущен")

    def stop(self) -> str:
        return self._run(self._compose() + ["stop"], timeout=300) or "стенд остановлен"

    def restart(self, service: str) -> str:
        if service != "all" and (not SERVICE_RE.match(service) or service not in self.cfg.stand_services):
            raise OpsError(f"сервис «{service}» не входит в STAND_SERVICES")
        return self._run(self._compose() + (["restart"] if service == "all" else ["restart", service]), timeout=300) or "перезапущено"

    def status(self) -> list[dict]:
        if not (Path(self.cfg.stand_src_dir) / "docker-compose.yml").exists():
            return []
        out = self._run(self._compose() + ["ps", "-a", "--format", "json"], timeout=60)
        rows: list[dict] = []
        for line in out.splitlines():
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            for x in (d if isinstance(d, list) else [d]):
                rows.append({"service": x.get("Service", ""), "state": x.get("State", ""), "health": x.get("Health", ""), "image": x.get("Image", ""), "status": x.get("Status", "")})
        return rows

    def logs(self, service: str, lines: int) -> str:
        if not SERVICE_RE.match(service) or service not in self.cfg.stand_services:
            raise OpsError("сервис не входит в STAND_SERVICES")
        return self._run(self._compose() + ["logs", "--no-color", "--tail", str(max(1, min(lines, 500))), service], timeout=60)


class FakeStand:
    """Подставка для тестов и локальной разработки без Docker и сети."""

    def __init__(self):
        self.calls: list[tuple] = []
        self.fail_on: set[str] = set()
        self.refs = {"main", "v1.0.0"}

    def _do(self, name: str, *a) -> str:
        self.calls.append((name, *a))
        if name in self.fail_on:
            raise OpsError(f"{name}: имитация сбоя")
        return "ok"

    def sync(self, ref: str) -> str:
        self._do("sync", ref)
        if ref not in self.refs:
            raise OpsError(f"«{ref}» нет в репозитории стенда (ни ветка, ни тег, ни коммит)")
        return f"код стенда: abc1234 {ref}"

    def up(self) -> str: return self._do("up")
    def stop(self) -> str: return self._do("stop")
    def restart(self, service: str) -> str: return self._do("restart", service)
    def status(self) -> list[dict]:
        self.calls.append(("status",))
        return [{"service": "nginx", "state": "running", "health": "", "image": "nginx:alpine", "status": "Up"}]
    def current(self) -> dict: return {"commit": "abc1234", "subject": "тестовый коммит", "date": "2026-01-01T00:00:00+00:00"}
    def logs(self, service: str, lines: int) -> str:
        self.calls.append(("logs", service))
        return f"лог {service}"

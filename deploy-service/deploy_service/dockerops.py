"""Операции с Docker. Только белый список команд, без shell; проект и сервисы ограничены настройками."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Protocol

from .archive import ArchiveError, decrypt, encrypt
from .config import SERVICE_RE, TAG_RE, Settings


class OpsError(RuntimeError):
    pass


class Ops(Protocol):
    def login(self) -> None: ...
    def pull(self) -> str: ...
    def up(self) -> str: ...
    def restart(self, service: str) -> str: ...
    def status(self) -> list[dict]: ...
    def database_absent(self) -> bool: ...
    def database_info(self) -> tuple[str, int]: ...
    def backup(self, path: Path, key: bytes, identity: str) -> None: ...
    def verify_backup(self, path: Path, key: bytes, uid: str, version: str) -> None: ...
    def cleanup_check(self, uid: str) -> None: ...
    def pg_ready(self) -> bool: ...
    def self_update(self, tag: str) -> str: ...
    def update_status(self, tag: str) -> str: ...
    def sync_edge(self) -> str: ...


class ComposeOps:
    def __init__(self, cfg: Settings, timeout: int = 600):
        self.cfg, self.timeout = cfg, timeout

    def _base(self) -> list[str]:
        cmd = ["docker", "compose", "-p", self.cfg.app_project, "-f", self.cfg.app_compose_file]
        if self.cfg.state_env_file.exists():
            cmd += ["--env-file", str(self.cfg.state_env_file)]
        if Path(self.cfg.app_env_file).exists():
            cmd += ["--env-file", self.cfg.app_env_file]
        return cmd

    def _run(self, cmd: list[str], stdin: str | None = None, timeout: int | None = None) -> str:
        try:
            p = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout or self.timeout, shell=False)
        except subprocess.TimeoutExpired as e:
            raise OpsError(f"таймаут команды docker: {cmd[1:3]}") from e
        except FileNotFoundError as e:
            raise OpsError("docker не найден в PATH сервиса") from e
        if p.returncode != 0:
            raise OpsError((p.stderr or p.stdout or "ошибка docker").strip()[-1500:])
        return (p.stdout or "").strip()

    def login(self) -> None:
        if not self.cfg.ghcr_token:
            return  # образы могут быть публичными
        self._run(["docker", "login", "ghcr.io", "-u", self.cfg.ghcr_user, "--password-stdin"], stdin=self.cfg.ghcr_token, timeout=60)

    def pull(self) -> str:
        return self._run(self._base() + ["pull"])

    def up(self) -> str:
        return self._run(self._base() + ["up", "-d", "--remove-orphans"])

    def restart(self, service: str) -> str:
        if service != "all":
            if not SERVICE_RE.match(service) or service not in self.cfg.app_services:
                raise OpsError(f"сервис «{service}» не входит в APP_SERVICES")
            return self._run(self._base() + ["restart", service])
        return self._run(self._base() + ["restart"])

    def status(self) -> list[dict]:
        out = self._run(self._base() + ["ps", "-a", "--format", "json"], timeout=60)
        rows: list[dict] = []
        for line in out.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            for x in (d if isinstance(d, list) else [d]):
                rows.append({"service": x.get("Service", ""), "state": x.get("State", ""), "health": x.get("Health", ""),
                             "image": x.get("Image", ""), "status": x.get("Status", "")})
        return rows

    def database_absent(self) -> bool:
        # Первая установка: нет ни контейнера (в том числе остановленного), ни тома БД.
        c = self.cfg
        containers = self._run(self._base() + ["ps", "-aq", c.postgres_service], timeout=30)
        volumes = self._run(["docker", "volume", "ls", "-q"], timeout=30)
        return not containers and f"{c.app_project}_pgdata" not in volumes.splitlines()

    def _source(self) -> list[str]:
        return self._base() + ["exec", "-T", self.cfg.postgres_service]

    def database_info(self) -> tuple[str, int]:
        c = self.cfg
        sql = "SELECT version_num, pg_database_size(current_database()) FROM alembic_version"
        version, size = self._run(self._source() + ["psql", "-XAt", "-U", c.postgres_user, "-d", c.postgres_db,
                                                    "-c", sql], timeout=30).split("|")
        return version, int(size)

    def _stream(self, cmd, transfer, *, reading):
        # stderr может содержать строки таблиц. Таймер действует и во время чтения/записи канала.
        pipe = {"stdout": subprocess.PIPE} if reading else {"stdin": subprocess.PIPE, "stdout": subprocess.DEVNULL}
        with subprocess.Popen(cmd, stderr=subprocess.DEVNULL, **pipe) as proc:
            timer = threading.Timer(self.timeout, proc.kill)
            timer.start()
            try:
                with (proc.stdout if reading else proc.stdin) as stream:
                    transfer(stream)
                if proc.wait() != 0:
                    raise ArchiveError("ошибка pg_dump" if reading else "ошибка pg_restore")
            finally:
                timer.cancel()
                if proc.poll() is None:
                    proc.kill()

    def backup(self, path: Path, key: bytes, identity: str) -> None:
        c = self.cfg
        cmd = self._source() + ["pg_dump", "-Fc", "-U", c.postgres_user, c.postgres_db]
        self._stream(cmd, lambda src: encrypt(src, path, key, identity), reading=True)

    def cleanup_check(self, uid: str) -> None:
        name = "sre-check-" + uid
        cid = self._run(["docker", "ps", "-aq", "--no-trunc", "--filter", f"name=^/{name}$",
                         "--filter", "label=sre.backup=" + uid], timeout=20)
        if cid:
            self._run(["docker", "rm", "-fv", cid], timeout=30)

    def verify_backup(self, path: Path, key: bytes, uid: str, version: str) -> None:
        name = "sre-check-" + uid
        try:
            cid = self._run(["docker", "run", "-d", "--rm", "--name", name, "--label", "sre.backup=" + uid,
                             "--network", "none", "--memory", "768m", "--cpus", "1", "--pids-limit", "128",
                             "--log-driver", "none", "-e", "POSTGRES_HOST_AUTH_METHOD=trust",
                             "pgvector/pgvector:pg16"], timeout=90)
            # Во время initdb временный сервер принимает только через сокет.
            deadline = time.monotonic() + 60
            while True:
                try:
                    self._run(["docker", "exec", cid, "pg_isready", "-h", "127.0.0.1", "-U", "postgres"], timeout=5)
                    break
                except OpsError:
                    if time.monotonic() >= deadline:
                        raise ArchiveError("временная БД не запустилась") from None
                    time.sleep(1)
            cmd = ["docker", "exec", "-i", cid, "pg_restore", "--exit-on-error", "--no-owner",
                   "--no-privileges", "-U", "postgres", "-d", "postgres"]
            self._stream(cmd, lambda dest: decrypt(path, dest, key, uid + ":" + version), reading=False)
            sql = ("SELECT version_num, EXISTS(SELECT 1 FROM users), EXISTS(SELECT 1 FROM messages), "
                   "EXISTS(SELECT 1 FROM rag_chunks) FROM alembic_version "
                   "WHERE EXISTS (SELECT 1 FROM pg_extension WHERE extname='vector')")
            actual = self._run(["docker", "exec", cid, "psql", "-XAt", "-U", "postgres", "-d", "postgres",
                                "-v", "ON_ERROR_STOP=1", "-c", sql], timeout=30)
            if not version or actual.partition('|')[0] != version:
                raise ArchiveError("версия схемы или pgvector не совпадает")
        finally:
            self.cleanup_check(uid)

    def pg_ready(self) -> bool:
        try:
            self._run(self._base() + ["exec", "-T", self.cfg.postgres_service, "pg_isready", "-U", self.cfg.postgres_user], timeout=30)
            return True
        except OpsError:
            return False

    def self_update(self, tag: str) -> str:
        """Запускает одноразовый контейнер-помощник. Он делает предпроверку образа и пересоздаёт сервис."""
        return self._helper("update-deploy-service.sh", "deploy-updater", tag)

    def update_status(self, tag: str) -> str:
        """Тот же помощник, но для отдельного контейнера публичной страницы статуса."""
        return self._helper("update-status-service.sh", "status-updater", tag)

    def _helper(self, script: str, name: str, tag: str) -> str:
        if not TAG_RE.match(tag):
            raise OpsError("недопустимый тег")
        host = self.cfg.deploy_host_dir  # монтируем по тому же пути: относительные пути в compose должны совпасть с хостовыми
        cmd = ["docker", "run", "-d", "--rm", "--name", name, "--network", self.cfg.deploy_network,
               "-v", "/var/run/docker.sock:/var/run/docker.sock", "-v", f"{host}:{host}", "-w", host,
               "-e", f"SRE_DIR={host}", "docker:27-cli", "sh", f"{host}/deploy/{script}", tag]
        return self._run(cmd, timeout=60)

    def _edge_base(self) -> list[str]:
        d = self.cfg.deploy_host_dir
        cmd = ["docker", "compose", "-p", self.cfg.deploy_project,
               "-f", f"{d}/deploy/docker-compose.yml", "--env-file", f"{d}/.env"]
        for name in ("deploy.env", "status.env"):   # теги образов лежат в state-файлах: без них compose подставит latest
            p = Path(d) / "data" / "state" / name
            if p.exists():
                cmd += ["--env-file", str(p)]
        return cmd

    def sync_edge(self, services: tuple[str, ...] = ("caddy", "status")) -> str:
        """Свежие edge-файлы из образа панели → $DEPLOY_HOST_DIR/deploy, затем поднять Caddy и сайт статуса.

        Убирает зависимость от ручного bootstrap: пока панель свежая, Caddyfile с сайтом поддомена статуса и
        сервис status появляются сами. Иначе на сервере остаётся старая копия deploy/, Caddy не выпускает
        сертификат (ERR_SSL_PROTOCOL_ERROR), а кнопка обновления страницы статуса не может создать контейнер.
        """
        src, dst = Path(self.cfg.edge_src_dir), Path(self.cfg.deploy_host_dir) / "deploy"
        if not (src / "Caddyfile").is_file() or not (src / "docker-compose.yml").is_file():
            raise OpsError(f"в образе нет edge-файлов ({src}): обновите сервис деплоя")
        copied = 0
        for root, dirs, files in os.walk(src):
            dirs[:] = [d for d in dirs if d not in ("tests", "__pycache__")]
            rel = Path(root).relative_to(src)
            (dst / rel).mkdir(parents=True, exist_ok=True)
            for name in files:
                if name.endswith(".pyc"):
                    continue
                shutil.copy2(Path(root) / name, dst / rel / name)
                copied += 1
        self._run(self._edge_base() + ["up", "-d", "--pull", "always", "--no-deps", *services], timeout=300)
        try:
            self._run(self._edge_base() + ["exec", "-T", "caddy", "caddy", "reload", "--config", "/etc/caddy/Caddyfile"])
        except OpsError:
            self._run(self._edge_base() + ["restart", "caddy"])
        return f"edge-файлы обновлены ({copied}), Caddy перечитан, сервисы: {', '.join(services)}"


class FakeOps:
    """Для тестов и локальной разработки без Docker."""

    def __init__(self):
        self.calls: list[tuple] = []
        self.fail_on: set[str] = set()
        self.pg_ok = True
        self.backups: list[str] = []
        self.missing_db = False

    def _do(self, name: str, *args) -> str:
        self.calls.append((name, *args))
        if name in self.fail_on:
            raise OpsError(f"{name}: имитация сбоя")
        return "ok"

    def login(self) -> None: self._do("login")
    def pull(self) -> str: return self._do("pull")
    def up(self) -> str: return self._do("up")
    def restart(self, service: str) -> str: return self._do("restart", service)
    def status(self) -> list[dict]:
        self.calls.append(("status",))
        return [{"service": "backend", "state": "running", "health": "healthy", "image": "backend:test", "status": "Up"}]
    def database_absent(self) -> bool: return self.missing_db
    def database_info(self) -> tuple[str, int]: return "0001", 1024
    def backup(self, path: Path, key: bytes, identity: str) -> None:
        from io import BytesIO
        self._do("backup")
        encrypt(BytesIO(b"fake dump"), path, key, identity)
        self.backups.append(path.name)
    def verify_backup(self, path: Path, key: bytes, uid: str, version: str) -> None:
        from io import BytesIO
        self._do("verify")
        decrypt(path, BytesIO(), key, uid + ":" + version)
    def cleanup_check(self, uid: str) -> None: self._do("cleanup", uid)
    def pg_ready(self) -> bool:
        self.calls.append(("pg_ready",))
        return self.pg_ok
    def self_update(self, tag: str) -> str: return self._do("self_update", tag)
    def update_status(self, tag: str) -> str: return self._do("update_status", tag)
    def sync_edge(self) -> str: return self._do("sync_edge")

"""Коннектор Docker: логи окна времени, состояние контейнеров, порты и healthcheck. Только чтение."""
from __future__ import annotations

import json
import re
import socket
import subprocess
from typing import Callable

import httpx

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


def _run(cmd: list[str]) -> tuple[int, str]:
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=20, shell=False)
    return p.returncode, (p.stdout + p.stderr)


class DockerLogs:
    def __init__(self, project_filter: str = "", runner: Callable[[list[str]], tuple[int, str]] = _run):
        self.filter, self.run = project_filter, runner

    def _containers(self) -> list[dict]:
        cmd = ["docker", "ps", "-a", "--format", "{{json .}}"]
        if self.filter:
            cmd += ["--filter", f"label=com.docker.compose.project={self.filter}"]
        code, out = self.run(cmd)
        if code != 0:
            raise RuntimeError("docker недоступен: " + out.strip()[-200:])
        rows = [json.loads(x) for x in out.splitlines() if x.strip()]
        for r in rows:  # имя сервиса: метка compose либо имя контейнера
            lab = dict(kv.split("=", 1) for kv in (r.get("Labels") or "").split(",") if "=" in kv)
            r["_service"] = lab.get("com.docker.compose.service") or r.get("Names", "")
        return rows

    def services(self) -> list[str]:
        return sorted({r["_service"] for r in self._containers()})[:200]

    def _resolve(self, service: str) -> str:
        for r in self._containers():
            if service in (r["_service"], r.get("Names")):
                return r["Names"]
        raise LookupError(f"сервис «{service}» не найден")

    def read_logs(self, service: str, since_minutes: int = 15, limit: int = 200) -> list[str]:
        name = self._resolve(service)
        if not NAME_RE.match(name):
            raise ValueError("недопустимое имя контейнера")
        code, out = self.run(["docker", "logs", "--since", f"{int(since_minutes)}m", "--tail", str(int(limit)), "--timestamps", name])
        if code != 0:
            raise RuntimeError("не удалось прочитать логи: " + out.strip()[-200:])
        return out.splitlines()[-int(limit):]

    def container_status(self, service: str | None = None) -> list[dict]:
        rows = self._containers()
        res = []
        for r in rows:
            if service and service not in (r["_service"], r.get("Names")):
                continue
            item = {"service": r["_service"], "container": r.get("Names"), "state": r.get("State"), "status": r.get("Status"), "image": r.get("Image")}
            code, out = self.run(["docker", "inspect", "--format", "{{.State.ExitCode}} {{.RestartCount}} {{.State.OOMKilled}} {{if .State.Health}}{{.State.Health.Status}}{{end}}", r["Names"]])
            if code == 0:
                parts = out.split()
                item.update(exit_code=int(parts[0]), restarts=int(parts[1]), oom_killed=parts[2] == "true", health=parts[3] if len(parts) > 3 else "")
            res.append(item)
        return res

    @staticmethod
    def check_port(host: str, port: int, timeout: float = 3.0) -> dict:
        try:
            with socket.create_connection((host, int(port)), timeout=timeout):
                return {"host": host, "port": port, "open": True}
        except OSError as e:
            return {"host": host, "port": port, "open": False, "error": type(e).__name__}

    @staticmethod
    def healthcheck(url: str, timeout: float = 5.0, client: httpx.Client | None = None) -> dict:
        try:
            r = (client or httpx).get(url, timeout=timeout, follow_redirects=False)
            return {"url": url, "ok": 200 <= r.status_code < 400, "status": r.status_code, "ms": int(r.elapsed.total_seconds() * 1000)}
        except httpx.HTTPError as e:
            return {"url": url, "ok": False, "error": type(e).__name__}

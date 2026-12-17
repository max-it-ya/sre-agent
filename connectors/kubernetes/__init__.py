"""Коннектор «Kubernetes»: поды кластера и их логи через kubectl. Только чтение, без shell.

Разрешены только читающие подкоманды (`get`, `logs`); `exec`, `apply`, `delete` и прочие изменения недоступны.
Команда собирается списком аргументов (shell=False); имя пода и namespace проверяются по DNS-шаблону.

Доступ к кластеру — содержимым kubeconfig (секрет, write-only): при первом обращении оно пишется во временный
файл с правами 600 и удаляется вместе с объектом. Путь к файлу на сервере (`kubeconfig`) поддержан как запасной.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import weakref
from typing import Callable

NAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
MAX_PODS = 200


def _run(cmd: list[str]) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=20, shell=False)
    except FileNotFoundError:
        return 127, f"{cmd[0]}: команда не найдена в окружении"
    return p.returncode, p.stdout + p.stderr


def _cleanup(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


class Kubernetes:
    def __init__(self, kubeconfig: str = "", context: str = "", namespace: str = "",
                 runner: Callable[[list[str]], tuple[int, str]] = _run, kubeconfig_content: str = ""):
        if namespace and not NAME_RE.match(namespace):
            raise ValueError("namespace: недопустимое имя")
        self.kubeconfig, self.context, self.namespace, self.run = kubeconfig, context, namespace, runner
        self._content, self._tmp = kubeconfig_content, None

    def _cfg(self) -> list[str]:
        if self.kubeconfig:
            return ["--kubeconfig", self.kubeconfig]
        if self._content.strip():
            if not self._tmp:                                       # содержимое секрета — во временный файл 600
                fd, path = tempfile.mkstemp(prefix="kubeconfig-", suffix=".yaml")
                with os.fdopen(fd, "w") as f:
                    f.write(self._content)
                os.chmod(path, 0o600)
                weakref.finalize(self, _cleanup, path)
                self._tmp = path
            return ["--kubeconfig", self._tmp]
        return []

    def _base(self) -> list[str]:
        cmd = ["kubectl"] + self._cfg()
        if self.context:
            cmd += ["--context", self.context]
        return cmd

    def _ns(self) -> list[str]:
        return ["-n", self.namespace] if self.namespace else []

    def services(self) -> list[str]:
        code, out = self.run(self._base() + ["get", "pods", "-o", "json"] + self._ns())
        if code != 0:
            raise RuntimeError("kubectl недоступен: " + out.strip()[-200:])
        try:
            items = (json.loads(out or "{}") or {}).get("items") or []
        except ValueError:
            raise RuntimeError("kubectl вернул не JSON") from None
        names = [n for it in items if NAME_RE.match(n := ((it.get("metadata") or {}).get("name") or ""))]
        return sorted(names)[:MAX_PODS]

    def read_logs(self, service: str, since_minutes: int = 15, limit: int = 200) -> list[str]:
        if not NAME_RE.match(service or ""):
            raise LookupError(f"под «{service}» не найден")
        code, out = self.run(self._base() + ["logs", service, "--since", f"{int(since_minutes)}m", "--tail", str(int(limit))] + self._ns())
        if code != 0:
            raise RuntimeError("не удалось прочитать логи: " + out.strip()[-200:])
        return out.splitlines()[-int(limit):]

    def check(self) -> str:
        return f"подов доступно: {len(self.services())}"


__all__ = ["Kubernetes"]

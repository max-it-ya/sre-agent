"""Клиент host_executor (используется бэкендом после подтверждения людьми)."""
from __future__ import annotations

import json
import socket


class ExecutorError(Exception):
    pass


class HostExecutorClient:
    def __init__(self, socket_path: str, timeout: float = 70.0):
        self.path, self.timeout = socket_path, timeout

    def _call(self, payload: dict, timeout: float | None = None) -> dict:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout or self.timeout)
        try:
            s.connect(self.path)
            s.sendall((json.dumps(payload) + "\n").encode())
            data = s.makefile("r").readline()
        except OSError as e:
            raise ExecutorError(f"исполнитель недоступен: {type(e).__name__}") from e
        finally:
            s.close()
        try:
            res = json.loads(data)
        except ValueError:
            raise ExecutorError("исполнитель вернул неверный ответ") from None
        if not res.get("ok"):
            raise ExecutorError(res.get("error", "отказ исполнителя"))
        return res

    def status(self) -> dict:
        """Что включено на хосте: команды и проект стенда нарушителя (задаются окружением исполнителя)."""
        r = self._call({"action": "status"}, 5)
        return {"shell": bool(r.get("shell")), "stand_project": str(r.get("stand_project", "")), "free": bool(r.get("free")),
                "free_dirs": [str(x) for x in (r.get("free_dirs") or [])][:10]}

    def restart(self, target: str, token: str) -> str:
        return self._call({"action": "restart", "target": target, "token": token}).get("message", "ok")

    def shell(self, command: str, cwd: str, timeout: int, token: str, free: bool = False) -> str:
        """Подтверждённая команда (ADR-029). Ненулевой код выхода — ошибка с выводом, чтобы заявка стала «не удалась»."""
        try:
            res = self._call({"action": "shell_exec", "command": command, "cwd": cwd, "timeout": timeout, "token": token, "free": free}, max(self.timeout, timeout + 10))
        except ExecutorError as e:
            if free and "невалиден" in str(e):          # старый исполнитель не знает признака «свободный режим» и считает токен по другому тексту
                raise ExecutorError("токен не принят исполнителем на хосте: он, вероятно, старой версии и не знает свободного режима. "
                                    "Обновите host_executor (sre-host-executor) и перезапустите его, затем задайте HOST_EXECUTOR_FREE_DIRS") from None
            raise
        if res.get("exit") not in (0, None):
            raise ExecutorError(f"код выхода {res['exit']}\n{res.get('message', '')}")
        return f"код выхода 0\n{res.get('message', '')}".rstrip()

    def stand_run(self, project: str, steps: list, token: str) -> str:
        """Подтверждённая поломка или восстановление стенда (T-33). Исполнитель сам проверяет проект и токен."""
        res = self._call({"action": "chaos_run", "project": project, "steps": steps, "token": token}, max(self.timeout, 300))
        if res.get("failed"):
            raise ExecutorError(res.get("message", "шаг не выполнен"))
        return res.get("message", "ok")

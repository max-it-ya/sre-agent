"""Коннектор «journald»: журнал systemd-юнитов через journalctl. Только чтение. Нужен доступ к журналу хоста."""
from __future__ import annotations

import re
import subprocess
from typing import Callable

UNIT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@:-]{0,127}$")


def _run(cmd: list[str]) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=20, shell=False)
    except FileNotFoundError:
        return 127, f"{cmd[0]}: команда не найдена в окружении"
    return p.returncode, p.stdout + p.stderr


class Journald:
    def __init__(self, runner: Callable[[list[str]], tuple[int, str]] = _run, units: str = ""):
        self.run = runner
        self.allowed = [u.strip() for u in units.split(",") if u.strip()]
        if any(not UNIT_RE.match(u) for u in self.allowed):
            raise ValueError("units: имена юнитов через запятую")

    def services(self) -> list[str]:
        if self.allowed:
            return self.allowed
        code, out = self.run(["journalctl", "-q", "-F", "_SYSTEMD_UNIT"])    # список юнитов из журнала, без systemctl
        if code != 0:
            raise RuntimeError("journalctl недоступен: " + out.strip()[-200:])
        return sorted({x.strip() for x in out.splitlines() if UNIT_RE.match(x.strip())})[:200]

    def read_logs(self, service: str, since_minutes: int = 15, limit: int = 200) -> list[str]:
        if not UNIT_RE.match(service or "") or (self.allowed and service not in self.allowed):
            raise LookupError(f"юнит «{service}» не найден")
        code, out = self.run(["journalctl", "-q", "-u", service, "--since", f"-{int(since_minutes)}min", "-n", str(int(limit)), "--no-pager", "-o", "short-iso"])
        if code != 0:
            raise RuntimeError("не удалось прочитать журнал: " + out.strip()[-200:])
        return out.splitlines()[-int(limit):]

    def check(self) -> str:
        code, out = self.run(["journalctl", "--version"])                    # проверяем сам journalctl, а не systemd-шину
        if code != 0:
            raise RuntimeError("journalctl недоступен: " + out.strip()[-200:])
        if self.allowed:
            return f"journalctl доступен; разрешённых юнитов: {len(self.allowed)}"
        return f"journalctl доступен; юнитов в журнале: {len(self.services())}"

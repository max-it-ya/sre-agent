"""Демон host_executor: Unix-сокет, restart контейнера из белого списка и (ADR-029, по включению) команда оболочки, только с валидным токеном.

Токен проверяется независимо от бэкенда (HMAC, срок, привязка к действию и цели) и допускается ровно один раз
(использованные id хранятся в файле состояния). Без токена исполнять нечего: произвольных команд нет.
Файл защищён CODEOWNERS.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import signal
import subprocess
import time
from pathlib import Path
from typing import Callable

from app import offender, shellcmd, tokens

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
OUT_MAX = 4000
SAFE_ENV = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8"}


def run_bash(command: str, cwd: str, timeout: int) -> tuple[int, str]:
    """bash -c с пустым окружением (секреты исполнителя команде недоступны), своей группой процессов и жёстким таймаутом."""
    try:
        p = subprocess.Popen(["bash", "-c", command], cwd=cwd, env=SAFE_ENV, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as e:
        return 126, f"не удалось запустить: {type(e).__name__}"
    try:
        out, _ = p.communicate(timeout=timeout)
        code = p.returncode
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        out, _ = p.communicate()
        code, out = 124, out + f"\n[прервано по таймауту {timeout} с]".encode()
    text = out.decode("utf-8", errors="replace")
    return code, text[-OUT_MAX:]


class Executor:
    def __init__(self, secret: str, allowed: list[str], state_file: Path, runner: Callable[[list[str]], tuple[int, str]] | None = None,
                 shell_enabled: bool = False, shell_runner: Callable[[str, str, int], tuple[int, str]] | None = None,
                 stand_project: str = "", stand_runner: Callable[[list[str]], tuple[int, str]] | None = None, free_dirs: list[str] | None = None):
        self.secret, self.allowed, self.state = secret, set(allowed), Path(state_file)
        self.runner = runner or self._docker
        self.shell_enabled, self.shell_runner = shell_enabled, shell_runner or run_bash
        self.free_dirs = [d for d in (free_dirs or []) if d.startswith("/")]      # папки проекта для свободного режима (ADR-044)
        self.stand_project, self.stand_runner = stand_project, stand_runner or self._docker_long
        self.pause = time.sleep
        self.state.parent.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _docker(cmd: list[str]) -> tuple[int, str]:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=60, shell=False)
        return p.returncode, (p.stderr or p.stdout).strip()[-500:]

    @staticmethod
    def _docker_long(cmd: list[str]) -> tuple[int, str]:
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=120, shell=False, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return 124, "таймаут шага 120 с"
        return p.returncode, (p.stdout if p.returncode == 0 else (p.stderr or p.stdout)).strip()[-500:]

    def _used(self) -> set[str]:
        return set(self.state.read_text().split()) if self.state.exists() else set()

    def _shell(self, req: dict) -> dict:
        """ADR-029: команда выполняется, только если токен выдан именно на этот текст, каталог и таймаут."""
        if not self.shell_enabled:
            return {"ok": False, "error": "выполнение команд выключено на хосте (HOST_EXECUTOR_SHELL=1)"}
        try:
            command, cwd, timeout = shellcmd.validate(req.get("command"), req.get("cwd"), req.get("timeout"))
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        free = bool(req.get("free"))
        if free and not shellcmd.in_dirs(cwd, self.free_dirs):          # ADR-044: каталог вне папок проекта на хосте не выполняется никогда
            return {"ok": False, "error": "каталог вне папок проекта (HOST_EXECUTOR_FREE_DIRS)"}
        try:
            rid = tokens.verify(self.secret, str(req.get("token", "")), shellcmd.ACTION, shellcmd.target(command, cwd, timeout, free))
        except tokens.TokenError as e:
            return {"ok": False, "error": str(e)}
        if rid in self._used():
            return {"ok": False, "error": "токен уже использован"}
        with self.state.open("a") as f:
            f.write(rid + "\n")
        code, out = self.shell_runner(command, cwd, timeout)
        return {"ok": True, "exit": code, "message": out}

    def _chaos(self, req: dict) -> dict:
        """T-33: шаги выполняются только против одного проекта стенда (HOST_EXECUTOR_STAND_PROJECT), только из типизированного набора."""
        if not self.stand_project:
            return {"ok": False, "error": "нарушитель выключен на хосте (HOST_EXECUTOR_STAND_PROJECT)"}
        project = str(req.get("project", ""))
        if project != self.stand_project:
            return {"ok": False, "error": "проект не совпадает с проектом стенда этого хоста"}
        try:
            steps = offender.validate_steps(req.get("steps"))
            rid = tokens.verify(self.secret, str(req.get("token", "")), offender.ACTION, offender.target(project, steps))
        except (offender.OffenderError, tokens.TokenError) as e:
            return {"ok": False, "error": str(e)}
        if rid in self._used():
            return {"ok": False, "error": "токен уже использован"}
        with self.state.open("a") as f:
            f.write(rid + "\n")
        log: list[str] = []
        base = ["docker", "compose", "-p", project]
        for i, st in enumerate(steps, 1):
            argvs: list[list[str]] = []
            if st["op"] == "exec":
                argvs = [base + ["exec", "-T"] + (["-d"] if st["detach"] else []) + [st["service"], "sh", "-c", st["cmd"]]] * st["repeat"]
            elif st["op"] in ("stop", "start", "restart"):
                argvs = [base + [st["op"], st["service"]]]
            else:   # update_memory: id контейнера берём у compose-проекта, чужой контейнер указать нельзя
                code, cid = self.stand_runner(base + ["ps", "-q", st["service"]])
                cid = cid.strip().splitlines()[0] if cid.strip() else ""
                if code != 0 or not re.fullmatch(r"[0-9a-f]{12,64}", cid):
                    return {"ok": True, "failed": True, "message": f"шаг {i}: контейнер {st['service']} не найден в проекте. Выполнено шагов: {i - 1}"}
                argvs = [["docker", "update", "--memory", st["memory"], "--memory-swap", st["memory"], cid]]
            for argv in argvs:
                # docker update падает на cgroup, пока контейнер между перезапусками: несколько попыток с паузой
                attempts = 3 if st["op"] == "update_memory" else 1
                for n in range(attempts):
                    code, out = self.stand_runner(argv)
                    if code == 0:
                        break
                    if n + 1 < attempts:
                        self.pause(3)
                if code != 0:
                    hint = ""
                    if st["op"] == "update_memory" and "cgroup" in out:
                        hint = " Похоже, контейнер сейчас перезапускается или не запущен: сначала верните его в рабочее состояние (restore или docker compose up -d), затем повторите."
                    text = out if len(out) <= 400 else out[:200] + " … " + out[-200:]
                    return {"ok": True, "failed": True, "message": f"шаг {i} ({st['op']} {st['service']}): код {code} {text}.{hint} Выполнено шагов: {i - 1}"}
            log.append(f"{i}. {st['op']} {st['service']}: ok")
        return {"ok": True, "message": "\n".join(log)}

    def handle(self, req: dict) -> dict:
        action, target, token = req.get("action"), str(req.get("target", "")), str(req.get("token", ""))
        if action == "status":               # без токена и без побочных эффектов: что включено на хосте
            return {"ok": True, "shell": self.shell_enabled, "stand_project": self.stand_project, "free": True, "free_dirs": self.free_dirs}
        if action == shellcmd.ACTION:
            return self._shell(req)
        if action == offender.ACTION:
            return self._chaos(req)
        if action != "restart":
            return {"ok": False, "error": "поддерживаются только restart, shell_exec и chaos_run"}
        if not NAME_RE.match(target) or target not in self.allowed:
            return {"ok": False, "error": "цель не входит в список разрешённых"}
        try:
            rid = tokens.verify(self.secret, token, "restart", target)
        except tokens.TokenError as e:
            return {"ok": False, "error": str(e)}
        if rid in self._used():
            return {"ok": False, "error": "токен уже использован"}
        with self.state.open("a") as f:           # помечаем ДО исполнения: повтор невозможен даже при сбое
            f.write(rid + "\n")
        code, out = self.runner(["docker", "restart", target])
        if code != 0:
            return {"ok": False, "error": f"docker restart: {out}"}
        return {"ok": True, "message": f"контейнер {target} перезапущен"}


async def serve(sock: str, ex: Executor) -> None:
    Path(sock).parent.mkdir(parents=True, exist_ok=True)
    if os.path.exists(sock):
        os.unlink(sock)

    async def conn(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            line = await asyncio.wait_for(r.readline(), 5)
            try:
                res = ex.handle(json.loads(line))
            except (ValueError, TypeError):
                res = {"ok": False, "error": "неверный запрос"}
            w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
            await w.drain()
        except asyncio.TimeoutError:
            pass
        finally:
            w.close()

    server = await asyncio.start_unix_server(conn, path=sock)
    os.chmod(sock, 0o600)                         # доступ только владельцу (пользователь бэкенда)
    async with server:
        await server.serve_forever()


def main() -> None:
    secret = os.environ.get("CONFIRM_HMAC_SECRET", "")
    if len(secret) < 32:
        raise SystemExit("CONFIRM_HMAC_SECRET: нужно не меньше 32 символов")
    allowed = [x.strip() for x in os.environ.get("ALLOWED_RESTART_TARGETS", "").split(",") if x.strip()]
    sock = os.environ.get("HOST_EXECUTOR_SOCKET", "/run/sre/host_executor.sock")
    state = Path(os.environ.get("HOST_EXECUTOR_STATE", "/var/lib/sre/host_executor_used.txt"))
    asyncio.run(serve(sock, Executor(secret, allowed, state, shell_enabled=os.environ.get("HOST_EXECUTOR_SHELL") == "1",
                                           stand_project=os.environ.get("HOST_EXECUTOR_STAND_PROJECT", ""),
                                           free_dirs=[x for x in os.environ.get("HOST_EXECUTOR_FREE_DIRS", "").split(":") if x.strip()])))


if __name__ == "__main__":
    main()

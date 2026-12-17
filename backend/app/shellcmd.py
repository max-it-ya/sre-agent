"""Команда оболочки для подтверждения (ADR-029): проверка полей и привязка токена к точному тексту команды.

Общий код бэкенда и host_executor: оба считают один и тот же хэш, поэтому подменить команду после подтверждения нельзя.
"""
from __future__ import annotations

import hashlib
import re

ACTION = "shell_exec"
CMD_MAX = 2000
CWD_RE = re.compile(r"^/[A-Za-z0-9_./-]{0,199}$")
DEFAULT_CWD = "/tmp"
DEFAULT_TIMEOUT, MAX_TIMEOUT = 60, 300


def validate(command: object, cwd: object = None, timeout: object = None) -> tuple[str, str, int]:
    """Возвращает (команда, каталог, таймаут) или поднимает ValueError с понятным текстом."""
    if not isinstance(command, str) or not command.strip():
        raise ValueError("command: нужна непустая команда")
    if len(command) > CMD_MAX or "\x00" in command:
        raise ValueError(f"command: до {CMD_MAX} символов, без нулевого байта")
    cwd = DEFAULT_CWD if cwd in (None, "") else cwd
    if not isinstance(cwd, str) or not CWD_RE.match(cwd) or ".." in cwd.split("/"):
        raise ValueError("cwd: нужен абсолютный путь без «..»")
    if timeout in (None, ""):
        timeout = DEFAULT_TIMEOUT
    if not isinstance(timeout, int) or isinstance(timeout, bool) or not 1 <= timeout <= MAX_TIMEOUT:
        raise ValueError(f"timeout: целое число от 1 до {MAX_TIMEOUT} секунд")
    return command, cwd, timeout


def target(command: str, cwd: str, timeout: int, free: bool = False) -> str:
    """Цель для HMAC-токена: sha256 от каталога, таймаута и команды. Любое изменение текста даёт другой хэш.

    Признак свободного режима (ADR-044) входит в хэш, только если он включён: обычные токены не меняются, а токен свободного режима
    нельзя использовать как обычный и наоборот, поэтому проверку папки проекта на хосте нельзя обойти подменой признака."""
    return hashlib.sha256(f"{cwd}\0{timeout}\0{command}".encode() + (b"\0free" if free else b"")).hexdigest()


def in_dirs(cwd: str, dirs: list[str]) -> bool:
    """Каталог лежит внутри одной из папок проекта (после нормализации; «..» запрещён валидацией)."""
    import posixpath
    c = posixpath.normpath(cwd)
    return any(d and (c == posixpath.normpath(d) or c.startswith(posixpath.normpath(d).rstrip("/") + "/")) for d in dirs)

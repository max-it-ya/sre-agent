"""Чтение и запись .env нашего приложения с маскированием секретов."""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
SECRET_MARKERS = ("KEY", "SECRET", "TOKEN", "PASSWORD", "PASSWD", "PRIVATE", "CREDENTIAL")
URL_WITH_CREDS = re.compile(r"://[^/\s:@]+:[^@\s]+@")
MIN_REVEAL_LEN = 16


class EnvError(ValueError):
    pass


def is_secret(key: str, value: str = "") -> bool:
    k = key.upper()
    return any(m in k for m in SECRET_MARKERS) or bool(URL_WITH_CREDS.search(value))


def mask(key: str, value: str) -> str:
    """Секреты: первые 4 и последние 2 символа, короче 16 — полностью скрыты. Остальное показываем как есть."""
    if not is_secret(key, value):
        return value
    if len(value) < MIN_REVEAL_LEN:
        return "••••"
    return f"{value[:4]}••••••{value[-2:]}"


def parse(text: str) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        k = k.strip().removeprefix("export ").strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        items.append((k, v))
    return items


def read_masked(path: str | Path) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    return [{"key": k, "value": mask(k, v), "secret": is_secret(k, v)} for k, v in parse(p.read_text())]


def validate(key: str, value: str | None = None) -> None:
    if not KEY_RE.match(key):
        raise EnvError("имя ключа: заглавные буквы, цифры и _, начинается с буквы (до 64 символов)")
    if value is not None and (any(c in value for c in "\n\r\0") or len(value) > 4096):
        raise EnvError("значение: без переводов строк, до 4096 символов")


def _write(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".env.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write("\n".join(lines).rstrip("\n") + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _quote(value: str) -> str:
    return f'"{value}"' if re.search(r"[\s#'\"$`\\]", value) else value


def set_key(path: str | Path, key: str, value: str) -> bool:
    """Возвращает True, если ключ был (значение заменено), False, если добавлен."""
    validate(key, value)
    p = Path(path)
    lines = p.read_text().splitlines() if p.exists() else []
    found = False
    for i, line in enumerate(lines):
        s = line.strip()
        if s and not s.startswith("#") and "=" in s and s.split("=", 1)[0].strip().removeprefix("export ").strip() == key:
            lines[i] = f"{key}={_quote(value)}"
            found = True
    if not found:
        lines.append(f"{key}={_quote(value)}")
    _write(p, lines)
    return found


def delete_key(path: str | Path, key: str) -> bool:
    validate(key)
    p = Path(path)
    if not p.exists():
        return False
    lines, out, removed = p.read_text().splitlines(), [], False
    for line in lines:
        s = line.strip()
        if s and not s.startswith("#") and "=" in s and s.split("=", 1)[0].strip().removeprefix("export ").strip() == key:
            removed = True
            continue
        out.append(line)
    if removed:
        _write(p, out)
    return removed

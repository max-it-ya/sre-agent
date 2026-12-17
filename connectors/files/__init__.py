"""Коннектор «Файлы логов»: читает хвост файлов из одного каталога. Только чтение, выход за каталог невозможен."""
from __future__ import annotations

import fnmatch
from pathlib import Path

TAIL_BYTES = 256 * 1024
MAX_FILES = 200


class FileLogs:
    def __init__(self, base_dir: str, pattern: str = "*.log"):
        base = Path(base_dir or "")
        if not base_dir:
            raise ValueError("dir: обязательное поле — абсолютный путь к каталогу с логами (например /var/log/app)")
        if not base.is_absolute() or ".." in base.parts:
            raise ValueError("dir: нужен абсолютный путь без «..»")
        self.base, self.pattern = base.resolve(), (pattern or "*.log").strip()
        if "/" in self.pattern or "\\" in self.pattern or len(self.pattern) > 80:
            raise ValueError("pattern: маска имени файла без «/», например *.log")

    def services(self) -> list[str]:
        if not self.base.is_dir():
            raise FileNotFoundError("каталог не найден")
        out = []
        for p in sorted(self.base.iterdir()):
            if p.is_file() and fnmatch.fnmatch(p.name, self.pattern) and self._inside(p):
                out.append(p.name)
            if len(out) >= MAX_FILES:
                break
        return out

    def _inside(self, p: Path) -> bool:
        try:
            return p.resolve().parent == self.base
        except OSError:
            return False

    def read_logs(self, service: str, since_minutes: int = 15, limit: int = 200) -> list[str]:
        """`since_minutes` не используется: у файла нет единого формата времени, отдаём последние `limit` строк."""
        if not service or "/" in service or service.startswith(".") or not fnmatch.fnmatch(service, self.pattern):
            raise LookupError(f"файл «{service}» не найден")
        p = self.base / service
        if not p.is_file() or not self._inside(p):
            raise LookupError(f"файл «{service}» не найден")
        size = p.stat().st_size
        with open(p, "rb") as f:
            f.seek(max(0, size - TAIL_BYTES))
            raw = f.read(TAIL_BYTES)
        lines = raw.decode("utf-8", "replace").splitlines()
        if size > TAIL_BYTES and lines:
            lines = lines[1:]                       # первая строка могла обрезаться
        return lines[-int(limit):]

    def check(self) -> str:
        return f"файлов по маске: {len(self.services())}"


__all__ = ["FileLogs"]

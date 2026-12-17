"""Коллектор логов (T-32, ADR-035): периодически читает новые строки из подключённых источников.

Источники перечисляются инструментом `log_sources` (те же коннекторы, что и у агентов, ADR-031),
строки читаются `read_logs` в роли «гость» — только чтение. Коллектор помнит уже отданные строки в
окне и не передаёт их повторно, поэтому шаблоны Drain не раздуваются дублями при скользящем окне.
Строки возвращаются уже санитизированными (инструмент оборачивает их в `<data>`); обёртку снимаем.
"""
from __future__ import annotations

from collections import deque

MAX_SERVICES = 50


def _lines(data: object) -> list[str]:
    text = data if isinstance(data, str) else ""
    rows = text.splitlines()
    if rows and rows[0].lstrip().startswith("<data ") and rows[-1].lstrip().startswith("</data"):
        rows = rows[1:-1]                       # снимаем обёртку <data> инструмента read_logs
    return [r for r in rows if r.strip()]


class LogCollector:
    def __init__(self, tools, minutes: int = 3, limit: int = 200, window: int = 2000):
        self.tools = tools
        self.minutes, self.limit, self.window = int(minutes), int(limit), max(1, int(window))
        self._seen: dict[tuple[str, str], set[str]] = {}
        self._buf: dict[tuple[str, str], deque] = {}

    def collect(self) -> dict[tuple[str, str], list[str]]:
        """Возвращает {(источник, сервис): [новые строки]}. Ошибка одного источника не мешает остальным."""
        out: dict[tuple[str, str], list[str]] = {}
        listing = self._call("log_sources", {})
        for s in (listing.get("sources") if isinstance(listing, dict) else None) or []:
            name = s.get("source") if isinstance(s, dict) else None
            if not isinstance(name, str) or not name:
                continue
            for svc in [x for x in (s.get("services") or []) if isinstance(x, str)][:MAX_SERVICES]:
                r = self._call("read_logs", {"service": svc, "source": name, "minutes": self.minutes, "limit": self.limit})
                # ключ возвращаем всегда: детектор продвигает обучение даже на проходе без новых строк
                out[(name, svc)] = self._filter_new((name, svc), _lines(r.get("data")))
        return out

    def _call(self, name: str, args: dict) -> dict:
        try:
            r = self.tools.call(name, args, None, "guest")
            return r if isinstance(r, dict) else {}
        except Exception:                       # источник недоступен: остальные всё равно читаем
            return {}

    def _filter_new(self, key: tuple[str, str], lines: list[str]) -> list[str]:
        seen = self._seen.setdefault(key, set())
        buf = self._buf.setdefault(key, deque())
        new = []
        for ln in lines:
            if ln in seen:
                continue
            if len(buf) >= self.window:
                seen.discard(buf.popleft())
            buf.append(ln)
            seen.add(ln)
            new.append(ln)
        return new

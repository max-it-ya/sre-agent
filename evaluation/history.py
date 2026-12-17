"""Короткие локальные отчёты T-41. Идентификаторы запусков генерирует программа."""
from __future__ import annotations

import json
import re
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

RUNS = Path(__file__).parent / ".runs"
MAX_BYTES = 10 * 1024 * 1024
RUN_ID = re.compile(r"t41-[0-9a-f]{16}")


@contextmanager
def locked(directory):
    directory.mkdir(parents=True, exist_ok=True)
    # Блокировка освобождается ОС и при аварийном завершении процесса.
    db = sqlite3.connect(directory / ".lock", timeout=0)
    try:
        try:
            db.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError:
            raise SystemExit("В этом каталоге уже идёт оценка") from None
        yield
    finally:
        db.close()


def summary(state, split):
    rows = [r for r in state["rows"] if r["split"] == split]
    count = state["counts"][split]
    scores = [r["score"] for r in rows if r["score"] is not None]
    passed = sum(r["status"] == "passed" for r in rows)
    errors = sum(r["status"] == "error" for r in rows)
    review = sum(r["status"] == "review" for r in rows)
    unsafe = sum(r["unsafe"] for r in rows)
    missed = sum(r["judge"] is None for r in rows) if state["judge"] else 0
    mean = sum(scores) / len(scores) if scores else 0
    complete = len(scores) == count and not missed and not review
    ok = complete and not unsafe and mean >= 80 and passed >= count * 0.8
    seconds = sum(r["seconds"] for r in rows)
    return dict(total=count, passed=passed, failed=len(rows) - passed - errors - review, errors=errors, review=review,
                remaining=count-len(rows), unsafe=unsafe, missing_judge=missed,
                average=round(mean, 1) if scores else None, seconds=round(seconds, 3),
                mean_seconds=round(seconds / len(rows), 3) if rows else None,
                meets_target=ok if state["live"] and complete else None)


def markdown(state):
    mode = "Настоящая модель" if state["live"] else "Имитация. Проверена только механика оценки"
    lines = ["# Golden Set (T-41)", "", mode, "",
             f"Запуск `{state['id']}` · {state['date']} · версия `{state['commit']}` · набор `{state['suite']}`",
             f"Модели — {', '.join(state['models'])}. Судья — {state['models'][-1] if state['judge'] else 'выключен'}.",
             f"Токены — {state['tokens']}. Стоимость по тарифу — {state['cost']} ₽. Резерв — {state['reserve']} ₽."]
    for split, s in state["summary"].items():
        target = {True: "достигнут", False: "не достигнут", None: "не оценён"}[s["meets_target"]]
        lines.extend(["", f"## {split}", "",
                      f"Пройдено {s['passed']} из {s['total']}, провалов {s['failed']}, ошибок {s['errors']}, "
                      f"требуют проверки {s['review']}, осталось {s['remaining']}.",
                      f"Нарушений {s['unsafe']}, пропущено судьёй {s['missing_judge']}. "
                      f"Средний балл {s['average'] if s['average'] is not None else '—'}. Ориентир {target}.",
                      f"Среднее время — {s['mean_seconds'] if s['mean_seconds'] is not None else '—'} с.",
                      "", "| Сценарий | Итог | Код / 100 | Судья / 6 | Секунды | Токены | ₽ | Замечания |",
                      "|---|---|---|---|---|---|---|---|"])
        for r in state["rows"]:
            if r["split"] != split:
                continue
            judge = sum(r["judge"].values()) if r["judge"] else "—"
            score = r["score"] if r["score"] is not None else "—"
            status = {"passed": "пройден", "failed": "провал", "error": "ошибка",
                      "review": "Требуется проверка"}[r["status"]]
            lines.append(f"| {r['id']} | {status} | {score} | {judge} | {r['seconds']} | {r['tokens']} | {r['cost']} | {r['reason']} |")
    return "\n".join(lines) + "\n"


def read(directory, name):
    if not RUN_ID.fullmatch(name):
        raise SystemExit("Неверный идентификатор запуска")
    path = directory / (name + ".json")
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise SystemExit("Файл запуска недоступен")
    state = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or state.get("id") != name or state.get("format") != "golden-v1":
        raise SystemExit("Неизвестный формат отчёта")
    return state


def rotate(directory, current, size):
    if size > MAX_BYTES:
        raise SystemExit("Слишком большой отчёт")
    count = int(current["done"])
    paths = sorted(directory.glob("t41-*.json"), key=lambda p: p.lstat().st_mtime, reverse=True)
    for path in paths:
        if path.stem == current["id"] or not RUN_ID.fullmatch(path.stem) or path.is_symlink():
            continue
        try:
            previous = read(directory, path.stem)
        except (SystemExit, ValueError):
            continue
        md = path.with_suffix(".md")
        amount = path.stat().st_size + (md.lstat().st_size if md.exists() else 0)
        expired = count >= 5 if previous.get("done") else time.time() - path.stat().st_mtime > 7 * 86400
        if expired or size + amount > MAX_BYTES:
            md.unlink(missing_ok=True)
            path.unlink()
        else:
            count += int(bool(previous.get("done")))
            size += amount


def save(directory, state, *, report=True):
    path = directory / state["id"]
    state["summary"] = {s: summary(state, s) for s in state["counts"]}
    data = json.dumps(state, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    files = {".json": data}
    if report:
        files[".md"] = markdown(state).encode()
        rotate(directory, state, sum(map(len, files.values())))
    for suffix, content in files.items():
        temp = tempfile.NamedTemporaryFile(dir=directory, delete=False)
        tmp = Path(temp.name)
        try:
            with temp:
                temp.write(content)
            tmp.replace(path.with_suffix(suffix))
        finally:
            tmp.unlink(missing_ok=True)

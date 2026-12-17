"""SQLite-хранилище сервиса. Работает без приложения и его БД."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS admins(tg_id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', added_by INTEGER, added_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS login_attempts(id TEXT PRIMARY KEY, token_hash TEXT NOT NULL, code TEXT NOT NULL,
  status TEXT NOT NULL, tg_id INTEGER, created REAL NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(hash TEXT PRIMARY KEY, tg_id INTEGER NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY, action TEXT NOT NULL, params TEXT NOT NULL, summary TEXT NOT NULL,
  initiator INTEGER NOT NULL, status TEXT NOT NULL, required INTEGER NOT NULL, created REAL NOT NULL, expires REAL NOT NULL,
  result TEXT NOT NULL DEFAULT '', finished REAL);
CREATE TABLE IF NOT EXISTS signatures(request_id TEXT NOT NULL, tg_id INTEGER NOT NULL, signed_at REAL NOT NULL, PRIMARY KEY(request_id, tg_id));
CREATE TABLE IF NOT EXISTS tokens(request_id TEXT PRIMARY KEY, expires REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS journal(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, actor INTEGER, action TEXT NOT NULL,
  status TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS backups(
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, created REAL NOT NULL, state TEXT NOT NULL,
  version TEXT, db_size INTEGER, checked REAL, detail TEXT NOT NULL DEFAULT '', retry REAL);
"""


class Store:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._c = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._c.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._c.executescript(SCHEMA)

    # --- низкий уровень
    def execute(self, sql: str, args: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._c.execute(sql, tuple(args))

    def all(self, sql: str, args: Iterable[Any] = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._c.execute(sql, tuple(args)).fetchall()]

    def one(self, sql: str, args: Iterable[Any] = ()) -> dict | None:
        with self._lock:
            r = self._c.execute(sql, tuple(args)).fetchone()
            return dict(r) if r else None

    def transaction(self):
        return _Tx(self)

    # --- kv
    def kv_get(self, key: str, default: Any = None) -> Any:
        r = self.one("SELECT value FROM kv WHERE key=?", (key,))
        return json.loads(r["value"]) if r else default

    def kv_set(self, key: str, value: Any) -> None:
        self.execute("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, json.dumps(value, ensure_ascii=False)))

    # --- админы
    def admin_ids(self) -> set[int]:
        return {r["tg_id"] for r in self.all("SELECT tg_id FROM admins")}

    def is_admin(self, tg_id: int) -> bool:
        return self.one("SELECT 1 AS x FROM admins WHERE tg_id=?", (tg_id,)) is not None

    def seed_admins(self, ids: set[int]) -> None:
        """Начальные админы из env добавляются, если таблица пуста (дальше источник правды — SQLite)."""
        if self.one("SELECT 1 AS x FROM admins LIMIT 1") is None:
            for i in sorted(ids):
                self.execute("INSERT OR IGNORE INTO admins(tg_id,name,added_by,added_at) VALUES(?,?,?,?)", (i, "", None, time.time()))

    # --- журнал (значения секретов сюда не передаются)
    def journal(self, actor: int | None, action: str, status: str, detail: str = "") -> None:
        self.execute("INSERT INTO journal(ts,actor,action,status,detail) VALUES(?,?,?,?,?)",
                     (time.time(), actor, action, status, detail[:2000]))


class _Tx:
    def __init__(self, store: Store):
        self.s = store

    def __enter__(self):
        self.s._lock.acquire()
        self.s._c.execute("BEGIN IMMEDIATE")
        return self.s

    def __exit__(self, et, ev, tb):
        try:
            self.s._c.execute("ROLLBACK" if et else "COMMIT")
        finally:
            self.s._lock.release()
        return False

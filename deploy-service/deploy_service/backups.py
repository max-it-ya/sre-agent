"""Копии БД приложения и расписание панели (ADR-049). Запись под общей блокировкой операций."""
from __future__ import annotations

import os
import re
import secrets
import shutil
import time
from datetime import datetime, timedelta, timezone

from .archive import ArchiveError, archive_key
from .confirm import ConfirmError
from .dockerops import OpsError

MSK = timezone(timedelta(hours=3))
KINDS = {"daily": "ежедневная", "deploy": "перед выкладкой", "manual": "ручная"}
RESERVE = 256 * 1024 * 1024


def next_run(settings, now):
    if not settings["enabled"]:
        return None
    local = datetime.fromtimestamp(now, MSK)
    hour, minute = map(int, settings["time"].split(":"))
    due = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return (due if due > local else due + timedelta(days=1)).timestamp()


def validate_settings(raw):
    if type(raw.get("enabled")) is not bool or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(raw.get("time"))):
        raise ConfirmError("укажите время в формате ЧЧ:ММ и состояние расписания")
    if any(type(raw.get(k)) is not int or not 1 <= raw[k] <= 100 for k in KINDS):
        raise ConfirmError("число копий каждого вида — от 1 до 100")
    return {k: raw[k] for k in ("enabled", "time", *KINDS)}


class Backups:
    def __init__(self, cfg, store, ops, gateway, now=time.time):
        self.cfg, self.store, self.ops, self.gateway, self.now = cfg, store, ops, gateway, now
        self.folder = cfg.backup_dir

    def settings(self):
        return self.store.kv_get("backup_settings", {
            "enabled": False, "time": "03:00", "daily": 7, "manual": 3, "deploy": self.cfg.backups_keep,
        })

    def configure(self, raw):
        settings = validate_settings(raw)
        old = self.settings()
        with self.store.transaction():
            if (settings["enabled"], settings["time"]) != (old["enabled"], old["time"]):
                self.store.kv_set("backup_next", next_run(settings, self.now()))
            self.store.kv_set("backup_settings", settings)
        return "настройки резервного копирования сохранены"

    def _path(self, uid):
        if not re.fullmatch("[0-9a-f]{32}", uid):
            raise ConfirmError("неверный номер копии")
        return self.folder / (uid + ".dump.enc")

    def get(self, uid):
        path = self._path(uid)
        row = self.store.one("SELECT * FROM backups WHERE id=?", (uid,))
        if not row or not row["version"] or path.is_symlink() or not path.is_file():
            raise ConfirmError("копия недоступна")
        return row

    def _notify(self, code, message):
        key = "backup_notice:" + code
        if self.store.kv_get(key, 0) > self.now():
            return
        self.store.kv_set(key, self.now() + 3600)
        for admin in self.store.admin_ids():
            try:
                self.gateway.send(admin, f"Резервные копии: {message}\nhttps://{self.cfg.deploy_host}/#/backups")
            except Exception:
                self.store.journal(None, "backup_notify", "failed", "не удалось отправить уведомление")

    def _space(self, size):
        if shutil.disk_usage(self.folder).free < size + RESERVE:
            raise ArchiveError("недостаточно свободного места")

    def _key(self):
        return archive_key(self.cfg.data_dir, self.folder, self.store)

    def _failed(self, row, exc, checking=False, retry=False):
        # Не передаём stderr Docker/Postgres, содержимое дампа и ключи в журнал или Telegram.
        reason = "ошибка восстановления" if checking else "не удалось создать копию"
        if isinstance(exc, ArchiveError):
            reason = str(exc)
        due = self.now() + 300 if checking and not retry else None
        self.store.execute("UPDATE backups SET state='failed',detail=?,retry=? WHERE id=?", (reason, due, row["id"]))
        msg = f"{KINDS[row['kind']]} — {reason}"
        if due:
            msg += ". Повтор проверки через 5 минут"
        if row["kind"] == "deploy" and not row.get("checked"):
            msg += ". Выкладка остановлена"
        self.store.journal(None, "backup", "failed", msg)
        self._notify(row["kind"] + ":" + reason + (":retry" if retry else ""), msg)
        raise OpsError(msg) from None

    def create(self, kind):
        uid = secrets.token_hex(16)
        row = {"id": uid, "kind": kind}
        path = self._path(uid)
        part = path.with_suffix(".part")
        self.store.execute("INSERT INTO backups(id,kind,created,state) VALUES(?,?,?,'creating')",
                           (uid, kind, self.now()))
        try:
            self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            version, size = self.ops.database_info()
            if not version or size <= 0:
                raise ArchiveError("не удалось определить версию или размер БД")
            self._space(size * 2)
            self.store.execute("UPDATE backups SET version=?,db_size=? WHERE id=?", (version, size, uid))
            self.ops.backup(part, self._key(), uid + ":" + version)
            os.replace(part, path)
        except Exception as exc:
            part.unlink(missing_ok=True)
            self._failed(row, exc)
        return self.verify(uid)

    def verify(self, uid, retry=False):
        row = self.get(uid)
        path = self._path(uid)
        self.store.execute("UPDATE backups SET state='checking',detail='',retry=NULL WHERE id=?", (uid,))
        try:
            self._space(row["db_size"])
            self.ops.verify_backup(path, self._key(), uid, row["version"])
        except Exception as exc:
            self._failed(row, exc, checking=True, retry=retry)
        detail = f"Схема {row['version']}, pgvector и чтение таблиц проверены"
        self.store.execute("UPDATE backups SET state='ok',detail=?,checked=? WHERE id=?", (detail, self.now(), uid))
        self.store.journal(None, "backup_verify", "done", f"{uid}: {detail}")
        if retry and row["kind"] == "deploy" and not row["checked"]:
            self._notify("recovered", "проверка прошла. Запустите выкладку заново")
        self._rotate(row["kind"])
        return f"резервная копия {uid[:8]} проверена"

    def _rotate(self, kind):
        keep = self.settings()[kind]
        rows = self.store.all("SELECT id,state,retry FROM backups WHERE kind=? ORDER BY created DESC, rowid DESC", (kind,))
        verified = 0
        failed = 0
        for row in rows:
            path = self._path(row["id"])
            if row["state"] == "ok" and path.is_file() and not path.is_symlink():
                verified += 1
                if verified <= keep:
                    continue
            elif row["retry"] or row["state"] in ("creating", "checking"):
                continue
            else:
                failed += 1
                if failed <= keep:
                    continue
            try:
                path.unlink(missing_ok=True)
                self.store.execute("DELETE FROM backups WHERE id=?", (row["id"],))
            except OSError:
                self.store.journal(None, "backup_rotate", "failed", "не удалось удалить старую копию")

    def _inventory(self):
        items = []
        for r in self.store.all("SELECT * FROM backups ORDER BY created DESC, rowid DESC"):
            path = self._path(r["id"])
            available = path.is_file() and not path.is_symlink()
            if r["state"] == "ok" and not available:
                r.update(state="failed", detail="Файл копии не найден")
            try:
                size = path.stat().st_size if available else 0
            except FileNotFoundError:  # ротация одновременно с чтением истории
                continue
            r.update(size=size, available=available)
            items.append(r)
        for path in self.folder.glob("app-*.sql.gz"):
            if path.is_file() and not path.is_symlink():
                stat = path.stat()
                items.append(dict(id=path.name, kind="legacy", state="legacy", created=stat.st_mtime,
                                  size=stat.st_size, available=False, detail="Старая копия без шифрования и проверки"))
        return sorted(items, key=lambda x: x["created"], reverse=True)

    def overview(self):
        items = self._inventory()
        return {"settings": self.settings(), "next": self.store.kv_get("backup_next"),
                "items": items,
                "last": max((i["checked"] for i in items if i["state"] == "ok"), default=None),
                "bytes": sum(i["size"] for i in items), "count": sum(i["size"] > 0 for i in items)}

    def interrupt_requests(self):
        """При старте до приёма новых заявок. Выкладку не повторяем."""
        self.store.execute("UPDATE requests SET status='failed',finished=?,result='Прервано перезапуском панели' "
                           "WHERE status IN ('approved','executing') AND action IN "
                           "('backup','backup_verify','backup_settings','deploy')", (self.now(),))

    def recover(self):
        for row in self.store.all("SELECT * FROM backups WHERE state IN ('creating','checking')"):
            uid = row["id"]
            self.ops.cleanup_check(uid)
            path = self._path(uid)
            path.with_suffix(".part").unlink(missing_ok=True)
            self.store.execute("UPDATE backups SET state='interrupted',detail='Перезапуск панели' WHERE id=?", (uid,))
            self.store.journal(None, "backup", "interrupted", uid)
            try:
                if path.exists():
                    self.verify(uid)
                else:
                    self.create(row["kind"])
            except (OpsError, ConfirmError):
                continue

    def tick(self):
        now = self.now()
        settings = self.settings()
        due = self.store.kv_get("backup_next")
        if settings["enabled"] and due is not None and due <= now:
            self.store.kv_set("backup_next", next_run(settings, now))
            try:
                self.create("daily")
            except OpsError:
                pass  # ошибка уже в журнале
        for row in self.store.all("SELECT * FROM backups WHERE retry<=?", (now,)):
            try:
                self.verify(row["id"], retry=True)
            except ConfirmError:
                self.store.execute("UPDATE backups SET retry=NULL,detail='Файл копии не найден' WHERE id=?", (row["id"],))
                self._notify("missing", "копия для повторной проверки не найдена")
            except OpsError:
                pass
        start = self.store.kv_get("backup_start")
        if start is None:
            self.store.kv_set("backup_start", now)
            start = now
        # Повторная проверка давнего дампа не делает свежими сами данные.
        latest = max((i["created"] for i in self._inventory() if i["state"] == "ok"), default=start)
        if now - latest > 86400:
            self._notify("stale", "больше суток нет свежей проверенной копии")

    def run(self, stop, operation):
        recovering = True
        while not stop.is_set():
            try:
                with operation("backup_scheduler"):
                    if stop.is_set():
                        return
                    if recovering:
                        self.recover()
                        recovering = False
                    self.tick()
            except Exception as exc:
                self.store.journal(None, "backup_scheduler", "failed", type(exc).__name__)
            stop.wait(15)

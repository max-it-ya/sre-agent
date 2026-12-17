"""Коннекторы из базы: создаются в админке, секреты зашифрованы, инструменты агентов берут источники отсюда.

Изменения (добавить, обновить, включить, удалить) идут через confirm.py (действие connector_change). До подтверждения
новые настройки и зашифрованные секреты лежат в staged; активными они становятся только исполнителем."""
from __future__ import annotations

import re
import time
from typing import Any

import sqlalchemy as sa

from .config import Settings
from .db import connectors as K
from .secretbox import SecretBox, SecretError, mask
from connectors.base import ConnectorError, catalog
from connectors.docker_logs import DockerLogs
from connectors.files import FileLogs
from connectors.github import GitHub
from connectors.journald import Journald
from connectors.kubernetes import Kubernetes
from connectors.loki import Loki

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")


class HubError(ValueError):
    pass


class ConnectorHub:
    def __init__(self, engine: sa.Engine, cfg: Settings, runner=None, http=None):
        self.e, self.cfg, self.runner, self.http = engine, cfg, runner, http
        self._cache: tuple[float, dict] = (0.0, {})

    # ---- проверка и подготовка
    def manifest(self, name: str):
        m = next((x for x in catalog() if x.name == name), None)
        if not m:
            raise HubError(f"неизвестный коннектор: {name}")
        return m

    def _box(self) -> SecretBox:
        try:
            return SecretBox(self.cfg.secrets_encryption_key)
        except SecretError as e:
            raise HubError(str(e)) from None

    def _clean(self, m, settings: dict, secrets: dict) -> tuple[dict, dict]:
        keys = {s["key"] for s in m.settings}
        skeys = {s["key"] for s in m.secrets}
        bad = [k for k in settings if k not in keys]
        if bad:
            raise HubError(f"неизвестные параметры: {', '.join(bad)}")
        bad = [k for k in secrets if k not in skeys]
        if bad:
            raise HubError(f"неизвестные секреты: {', '.join(bad)}")
        out = {}
        for k, v in settings.items():
            if not isinstance(v, str) or len(v) > 300:
                raise HubError(f"{k}: нужна строка до 300 символов")
            out[k] = v.strip()
        sec = {}
        for k, v in secrets.items():
            if v in (None, ""):
                continue
            if not isinstance(v, str) or len(v) > 20000:      # kubeconfig может быть в несколько КБ
                raise HubError(f"{k}: недопустимое значение секрета")
            sec[k] = v
        return out, sec

    @staticmethod
    def _require(m, merged: dict) -> None:
        """Обязательные настройки (required: true) должны быть непустыми: без них коннектор не работает."""
        miss = [s.get("title") or s["key"] for s in m.settings if s.get("required") and not str(merged.get(s["key"], "")).strip()]
        if miss:
            raise HubError("заполните обязательные параметры: " + ", ".join(miss))

    def stage(self, op: str, cid: str, *, connector: str = "", settings: dict | None = None, secrets: dict | None = None, author: int | None = None, enabled: bool | None = None) -> dict:
        """Кладёт изменения в staged (секреты шифруются сразу). Возвращает безопасное описание для заявки."""
        if not ID_RE.match(cid):
            raise HubError("имя: строчные буквы, цифры, - и _ (до 63 знаков)")
        with self.e.connect() as c:
            row = c.execute(sa.select(K).where(K.c.id == cid)).mappings().first()
        if op == "add":
            if row:
                raise HubError("коннектор с таким именем уже есть")
            m = self.manifest(connector)
            if m.builtin:
                raise HubError("это встроенный источник: подключать его не нужно")
            s, sec = self._clean(m, settings or {}, secrets or {})
            self._require(m, s)
            missing = [x["key"] for x in m.secrets if x["key"] not in sec]
            enc = {k: self._box().encrypt(v) for k, v in sec.items()}
            with self.e.begin() as c:
                c.execute(sa.delete(K).where(K.c.status == "pending", K.c.created_at < sa.func.now() - sa.text("interval '1 day'")))
                c.execute(sa.insert(K).values(id=cid, kind=m.kind, connector=m.name, settings={}, secrets_enc={}, enabled=False, status="pending",
                                              staged={"settings": s, "secrets_enc": enc}, created_by=author))
            return {"op": "add", "id": cid, "connector": m.name, "settings": s, "secrets_set": sorted(sec), "secrets_missing": missing}
        if not row:
            raise HubError("коннектор не найден")
        if op == "update":
            m = self.manifest(row["connector"])
            s, sec = self._clean(m, settings or {}, secrets or {})
            self._require(m, {**row["settings"], **s})
            enc = {k: self._box().encrypt(v) for k, v in sec.items()}
            with self.e.begin() as c:
                c.execute(sa.update(K).where(K.c.id == cid).values(staged={"settings": {**row["settings"], **s}, "secrets_enc": enc}))
            return {"op": "update", "id": cid, "connector": row["connector"], "settings": s, "secrets_set": sorted(sec)}
        if op in ("delete", "toggle"):
            return {"op": op, "id": cid, "connector": row["connector"], **({"enabled": enabled} if op == "toggle" else {})}
        raise HubError("неизвестная операция")

    def apply(self, params: dict) -> str:
        """Исполнитель подтверждённой заявки connector_change."""
        op, cid = params.get("op"), params.get("id")
        with self.e.begin() as c:
            row = c.execute(sa.select(K).where(K.c.id == cid).with_for_update()).mappings().first()
            if not row:
                raise LookupError("коннектор не найден")
            if op in ("add", "update"):
                st = row["staged"]
                if not st:
                    raise LookupError("нет подготовленных изменений: создайте заявку заново")
                sec = {**row["secrets_enc"], **st.get("secrets_enc", {})}
                c.execute(sa.update(K).where(K.c.id == cid).values(settings=st["settings"], secrets_enc=sec, staged=None, status="active",
                                                                  enabled=True if op == "add" else row["enabled"]))
                msg = f"коннектор «{cid}» {'создан' if op == 'add' else 'обновлён'}"
            elif op == "toggle":
                c.execute(sa.update(K).where(K.c.id == cid).values(enabled=bool(params.get("enabled"))))
                msg = f"коннектор «{cid}» {'включён' if params.get('enabled') else 'выключен'}"
            elif op == "delete":
                c.execute(sa.delete(K).where(K.c.id == cid))
                msg = f"коннектор «{cid}» удалён"
            else:
                raise ValueError("неизвестная операция")
        self._cache = (0.0, {})
        return msg

    def discard_pending(self, cid: str) -> None:
        with self.e.begin() as c:
            c.execute(sa.delete(K).where(K.c.id == cid, K.c.status == "pending"))

    # ---- чтение
    def list(self) -> list[dict]:
        with self.e.connect() as c:
            rows = c.execute(sa.select(K).order_by(K.c.id)).mappings().all()
        out = []
        for r in rows:
            sec = {}
            for k, tok in r["secrets_enc"].items():
                try:
                    sec[k] = mask(self._box().decrypt(tok))
                except (HubError, SecretError):
                    sec[k] = "не читается"
            out.append({"id": r["id"], "connector": r["connector"], "kind": r["kind"], "enabled": r["enabled"], "status": r["status"],
                        "settings": r["settings"] if r["status"] == "active" else (r["staged"] or {}).get("settings", {}), "secrets": sec})
        return out

    def _secrets(self, row) -> dict:
        return {k: self._box().decrypt(v) for k, v in row["secrets_enc"].items()}

    def _active(self, connector: str):
        t, cache = self._cache
        if time.time() - t > 10:
            with self.e.connect() as c:
                rows = c.execute(sa.select(K).where(K.c.status == "active", K.c.enabled.is_(True)).order_by(K.c.id)).mappings().all()
            cache = {}
            for r in rows:
                cache.setdefault(r["connector"], r)
            self._cache = (time.time(), cache)
        return cache.get(connector)

    def docker(self) -> DockerLogs | None:
        r = self._active("docker_logs")
        return DockerLogs(r["settings"].get("project_filter", "")) if r else None

    def github(self) -> GitHub | None:
        r = self._active("github")
        if not r or not r["settings"].get("repo"):
            return None
        try:
            return GitHub(r["settings"]["repo"], self._secrets(r).get("token", ""), client=self.http)
        except (ValueError, SecretError):
            return None

    LOG_SOURCES = ("docker_logs", "files", "journald", "loki", "kubernetes")

    def log_source(self, name: str):
        """Источник логов по имени коннектора: объект с `services()` и `read_logs(service, minutes, limit)` или None."""
        if name == "docker_logs":
            return self.docker()
        r = self._active(name)
        if not r:
            return None
        try:
            return self._build(name, r["settings"], self._secrets(r))
        except (ValueError, SecretError):
            return None

    def _build(self, name: str, st: dict, sec: dict):
        if name == "files":
            return FileLogs(st.get("dir", ""), st.get("pattern", ""))
        if name == "journald":
            return Journald(**({"runner": self.runner} if self.runner else {}), units=st.get("units", ""))
        if name == "loki":
            return Loki(st.get("url", ""), sec.get("token", ""), st.get("label", "") or "service", client=self.http)
        if name == "kubernetes":
            return Kubernetes(st.get("kubeconfig_path", ""), st.get("context", ""), st.get("namespace", ""),
                              kubeconfig_content=sec.get("kubeconfig", ""), **({"runner": self.runner} if self.runner else {}))
        raise ValueError(name)

    def active_log_sources(self) -> list[str]:
        return [n for n in self.LOG_SOURCES if n == "docker_logs" or self._active(n)]

    def profile(self) -> dict | None:
        from . import offender
        try:
            return offender.active(self.e)
        except Exception:
            return None

    def test(self, cid: str) -> dict:
        """Проверка подключения без изменений. Секреты не возвращаются."""
        with self.e.connect() as c:
            r = c.execute(sa.select(K).where(K.c.id == cid, K.c.status == "active")).mappings().first()
        if not r:
            raise HubError("коннектор не найден")
        try:
            if r["connector"] == "docker_logs":
                d = DockerLogs(r["settings"].get("project_filter", ""), **({"runner": self.runner} if self.runner else {}))
                n = len(d.container_status(None))
                return {"ok": True, "message": f"доступно контейнеров: {n}"}
            if r["connector"] in ("files", "journald", "loki", "kubernetes"):
                return {"ok": True, "message": self._build(r["connector"], r["settings"], self._secrets(r)).check()}
            if r["connector"] == "github":
                g = GitHub(r["settings"].get("repo", ""), self._secrets(r).get("token", ""), client=self.http)
                n = len(g.deploy_history(None, 1))
                return {"ok": True, "message": f"репозиторий доступен, последних коммитов получено: {n}"}
        except (ConnectorError, PermissionError, LookupError, ValueError, SecretError, OSError, Exception) as e:  # noqa: BLE001
            return {"ok": False, "message": f"{type(e).__name__}: {str(e)[:200]}"}
        return {"ok": False, "message": "проверка для этого типа не реализована"}

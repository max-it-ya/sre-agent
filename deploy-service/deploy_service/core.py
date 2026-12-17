"""Ядро: валидация заявок, исполнение по токену подтверждения, управление людьми и политикой."""
from __future__ import annotations

import json
import threading
import time
from collections import deque
from contextlib import contextmanager
from typing import Any, Callable

from . import envfile
from .appapi import AppApi, AppApiError
from .auth import Sessions
from .backups import Backups, validate_settings
from .config import ConfigError, REF_RE, SERVICE_RE, TAG_RE, Settings
from .confirm import APPROVED, Confirm, ConfirmError
from .crypto import Vault
from .deployer import DeployError, Deployer
from .dockerops import Ops, OpsError
from .policy import ACTIONS
from .registry import Registry, RegistryError
from .stand import StandOps
from .store import Store
from .versions import short
from .telegram import Forwarder, Gateway, HttpForwarder, LoginService

APP_ROLES = ("admin", "user", "guest")
USER_OPS = ("invite", "set_role", "revoke")


class Core:
    def __init__(self, cfg: Settings, store: Store, ops: Ops, registry: Registry, appapi: AppApi, gateway: Gateway,
                 deployer: Deployer | None = None, background: bool = True, forwarder: Forwarder | None = None, stand: StandOps | None = None):
        self.cfg, self.store, self.ops, self.registry, self.appapi = cfg, store, ops, registry, appapi
        self.stand = stand
        self.vault = Vault(cfg.secret_key)
        self.confirm = Confirm(store, cfg)
        self.backups = Backups(cfg, store, ops, gateway)
        self.deployer = deployer or Deployer(cfg, store, ops)
        self.deployer.backups = self.backups
        self.sessions = Sessions(cfg, store)
        if forwarder is None and cfg.telegram_shared_bot and cfg.app_internal_url and cfg.app_service_token:
            forwarder = HttpForwarder(cfg.app_internal_url, cfg.app_service_token)
        self.login = LoginService(cfg, store, gateway, forwarder)
        self.background = background
        self._turn = threading.Condition()
        self._queue = deque()
        if not cfg.preflight:
            store.seed_admins(cfg.admin_tg_ids)
            if not store.admin_ids():
                raise ConfigError("нет ни одного админа: задайте DEPLOY_ADMIN_TG_IDS")
        self._handlers: dict[str, Callable[[dict], str]] = {
            "backup": lambda p: self.backups.create("manual"),
            "backup_verify": lambda p: self.backups.verify(p["id"]),
            "backup_settings": self.backups.configure,
            "deploy": lambda p: self.deployer.deploy(p["tag"], p.get("version")),
            "restart": lambda p: self.deployer.restart(p["service"]),
            "env_set": self._h_env_set,
            "env_delete": self._h_env_delete,
            "admin_add": self._h_admin_add,
            "admin_remove": self._h_admin_remove,
            "app_user": lambda p: self.appapi.apply(p["op"], p["tg_id"], p.get("role"), p.get("hours")),
            "freeze": lambda p: (self.deployer.set_freeze(True), "деплой заморожен")[1],
            "unfreeze": lambda p: (self.deployer.set_freeze(False), "заморозка снята")[1],
            "run_tests": self._h_tests,
            "stand_deploy": self._h_stand_deploy,
            "stand_stop": lambda p: self.stand.stop(),
            "stand_restart": lambda p: self.stand.restart(p["service"]),
            "stand_env_set": lambda p: self._h_env_set(p, self.cfg.stand_env_file, "Применится после перезапуска стенда."),
            "stand_env_delete": lambda p: self._h_env_delete(p, self.cfg.stand_env_file, "Применится после перезапуска стенда."),
            "update_self": self._h_update_self,
            "update_status": self._h_update_status,
            "update_edge": self._h_update_edge,
        }

    def _h_update_self(self, p: dict) -> str:
        self.store.kv_set("self_version", p.get("version"))   # до перезапуска: после него этот процесс уже не выполнится
        return "обновление запущено: " + self.ops.self_update(p["tag"])[:12]

    def _h_update_status(self, p: dict) -> str:
        self.store.kv_set("status_version", p.get("version"))
        self.ops.login()
        # Кнопка работает и без первичного bootstrap: сначала раскладываем свежие edge-файлы из образа панели
        # (Caddyfile с сайтом поддомена и сервис status), потом обновляем образ страницы статуса.
        self.ops.sync_edge()
        return "обновление страницы статуса запущено: " + self.ops.update_status(p["tag"])[:12]

    def _h_update_edge(self, p: dict) -> str:
        self.ops.login()
        return self.ops.sync_edge()

    # ---------- создание заявок (валидация)
    def propose(self, action: str, raw: dict, actor: int) -> dict:
        params, summary = self._validate(action, raw or {})
        req = self.confirm.create(action, params, actor, summary)
        if req["status"] == "pending":
            self._notify_admins(req)
        return self._maybe_execute(req)

    def _notify_admins(self, req: dict) -> None:
        """Сообщение в Telegram остальным админам: в тексте только суть заявки, без секретных значений."""
        text = f"Нужно подтверждение: {req['summary']}\nhttps://{self.cfg.deploy_host}/#/ops"
        for tg in self.store.admin_ids() - {req["initiator"]}:
            try:
                self.login.gw.send(tg, text)
            except Exception:
                pass                                           # уведомление необязательно: заявку видно и в панели

    def sign(self, rid: str, actor: int) -> dict:
        return self._maybe_execute(self.confirm.sign(rid, actor))

    def reject(self, rid: str, actor: int) -> dict:
        return self.confirm.reject(rid, actor)

    def _maybe_execute(self, req: dict) -> dict:
        if req["status"] == APPROVED:
            token = self.confirm.issue_token(req["id"])
            if self.background:
                threading.Thread(target=self.execute, args=(token,), daemon=True, name=f"exec-{req['id']}").start()
            else:
                self.execute(token)
            return self.confirm.get(req["id"]) or req
        return req

    @contextmanager
    def operation(self, action):
        """Единая очередь для ручных действий, расписания и восстановления после перезапуска."""
        ticket = (object(), action)
        with self._turn:
            self._queue.append(ticket)
            self._turn.wait_for(lambda: self._queue[0] is ticket)
        try:
            yield
        finally:
            with self._turn:
                self._queue.popleft()
                self._turn.notify_all()

    def backup_overview(self):
        with self._turn:
            waiting = sum(a in ("backup", "backup_verify", "deploy") for _, a in list(self._queue)[1:])
        return {**self.backups.overview(), "waiting": waiting}

    # ---------- исполнение: единственный вход, требует валидный токен подтверждения
    def execute(self, token: str) -> str:
        req = self.confirm.consume_token(token)  # ConfirmError без валидного токена
        params = json.loads(req["params"])
        action = req["action"]
        with self.operation(action):
            try:
                result = self._handlers[action](params)
                ok = True
            except (DeployError, OpsError, AppApiError, ConfirmError, envfile.EnvError, RegistryError) as e:
                result, ok = str(e), False
            except Exception as e:  # непредвиденное: фиксируем, не роняем сервис
                result, ok = f"внутренняя ошибка: {type(e).__name__}", False
        if "value_enc" in params:  # зашифрованное значение env больше не нужно
            params.pop("value_enc")
            self.store.execute("UPDATE requests SET params=? WHERE id=?", (json.dumps(params, sort_keys=True, ensure_ascii=False), req["id"]))
        self.confirm.finish(req["id"], ok, result)
        self.store.journal(req["initiator"], f"exec:{action}", "done" if ok else "failed", f"{req['id']}: {result}")
        return result

    # ---------- обработчики
    def _h_env_set(self, p: dict, path: str | None = None, hint: str = "Применится после перезапуска сервисов.") -> str:
        existed = envfile.set_key(path or self.cfg.app_env_file, p["key"], self.vault.open(p["value_enc"]))
        return f"{p['key']}: {'обновлён' if existed else 'добавлен'}. {hint}"

    def _h_env_delete(self, p: dict, path: str | None = None, hint: str = "Применится после перезапуска.") -> str:
        return f"{p['key']}: " + (f"удалён. {hint}" if envfile.delete_key(path or self.cfg.app_env_file, p["key"]) else "не найден")

    def _h_stand_deploy(self, p: dict) -> str:
        res = [self.stand.sync(p["ref"]), self.stand.up()]
        cur = self.stand.current()
        self.store.kv_set("stand_deployed", {"ref": p["ref"], "commit": cur["commit"], "at": time.time()})
        return "; ".join(res)

    def _h_admin_add(self, p: dict) -> str:
        self.store.execute("INSERT OR IGNORE INTO admins(tg_id,name,added_by,added_at) VALUES(?,?,?,?)",
                           (p["tg_id"], p.get("name", ""), None, time.time()))
        return f"админ {p['tg_id']} добавлен"

    def _h_admin_remove(self, p: dict) -> str:
        self._check_admin_floor(p["tg_id"])
        self.store.execute("DELETE FROM admins WHERE tg_id=?", (p["tg_id"],))
        self.sessions.drop_user(p["tg_id"])
        return f"админ {p['tg_id']} удалён"

    def _h_tests(self, p: dict) -> str:
        res = self.deployer.run_tests()
        bad = [r["name"] for r in res if not r["ok"]]
        if bad:
            raise DeployError("тесты провалены: " + ", ".join(bad))
        return f"тесты пройдены: {len(res)}"

    # ---------- валидация параметров
    def _check_admin_floor(self, removing: int | None = None) -> None:
        """Нельзя остаться без админов: некому будет управлять сервисом."""
        left = len(self.store.admin_ids() - ({removing} if removing is not None else set()))
        if left < 1:
            raise ConfirmError("нельзя удалить последнего админа")

    def _tag(self, raw: dict, package: str | None, label: str) -> tuple[str, str, str | int | None]:
        tag = str(raw.get("tag", "")).strip()
        if not TAG_RE.match(tag):
            raise ConfirmError("тег: буквы, цифры, . _ - (до 128 символов)")
        try:
            versions = self.registry.list_versions(package)
        except RegistryError as e:
            raise ConfirmError(str(e)) from e
        tags = [t for v in versions for t in v["tags"]]
        if tag not in tags:
            raise ConfirmError(f"тега «{tag}» нет в реестре")
        vid = next(v["id"] for v in versions if tag in v["tags"])
        note = ""
        cur = self.deployer.current_tag()
        if label == "deploy" and cur:
            if tag == cur:
                note = " (та же версия, будет пересоздана)"
            elif cur in tags and tags.index(tag) > tags.index(cur):
                note = f" (старше текущей {short(cur)})"
        return tag, note, vid

    def _validate(self, action: str, raw: dict) -> tuple[dict, str]:
        if action not in ACTIONS:
            raise ConfirmError(f"неизвестное действие: {action}")
        if action == "backup":
            return {}, "Создать и проверить резервную копию БД"
        if action == "backup_verify":
            uid = str(raw.get("id", ""))
            self.backups.get(uid)
            return {"id": uid}, f"Проверить восстановление копии {uid[:8]}"
        if action == "backup_settings":
            p = validate_settings(raw)
            when = f"ежедневно в {p['time']} МСК" if p["enabled"] else "расписание выключено"
            return p, (f"Резервные копии: {when}. Хранить ежедневных: {p['daily']}, "
                       f"перед выкладкой: {p['deploy']}, ручных: {p['manual']}")
        if action == "deploy":
            tag, note, vid = self._tag(raw, None, "deploy")
            return {"tag": tag, "version": vid}, f"Выкатить версию {short(tag)}{note}"
        if action == "update_self":
            tag, _, vid = self._tag(raw, self.cfg.ghcr_deploy_package, "update_self")
            return {"tag": tag, "version": vid}, f"Обновить сервис деплоя до {short(tag)}"
        if action == "update_status":
            tag, _, vid = self._tag(raw, self.cfg.ghcr_status_package, "update_status")
            return {"tag": tag, "version": vid}, f"Обновить страницу статуса до {short(tag)}"
        if action == "update_edge":
            return {}, "Обновить edge-стек: Caddy и публичную страницу статуса"
        if action == "restart":
            svc = str(raw.get("service", "")).strip()
            if svc != "all" and (not SERVICE_RE.match(svc) or svc not in self.cfg.app_services):
                raise ConfirmError("сервис не входит в список управляемых")
            return {"service": svc}, "Перезапустить все сервисы" if svc == "all" else f"Перезапустить сервис {svc}"
        if action.startswith("stand_"):
            return self._validate_stand(action, raw)
        if action in ("env_set", "env_delete"):
            key = str(raw.get("key", "")).strip()
            try:
                envfile.validate(key, str(raw["value"]) if action == "env_set" else None)
            except envfile.EnvError as e:
                raise ConfirmError(str(e)) from e
            old = {k: v for k, v in envfile.parse(open(self.cfg.app_env_file).read())} if _exists(self.cfg.app_env_file) else {}
            if action == "env_delete":
                if key not in old:
                    raise ConfirmError(f"ключа {key} нет в .env")
                return {"key": key}, f"Удалить {key} из env (было {envfile.mask(key, old[key])})"
            value = str(raw["value"])
            before = envfile.mask(key, old[key]) if key in old else "нет"
            return ({"key": key, "value_enc": self.vault.seal(value), "secret": envfile.is_secret(key, value)},
                    f"Изменить env {key}: {before} → {envfile.mask(key, value)}")
        if action == "admin_add":
            tg = _int(raw.get("tg_id"), "tg id")
            if self.store.is_admin(tg):
                raise ConfirmError("этот админ уже есть")
            return {"tg_id": tg, "name": str(raw.get("name", ""))[:60]}, f"Добавить админа {tg}"
        if action == "admin_remove":
            tg = _int(raw.get("tg_id"), "tg id")
            if not self.store.is_admin(tg):
                raise ConfirmError("такого админа нет")
            self._check_admin_floor(tg)
            return {"tg_id": tg}, f"Удалить админа {tg}"
        if action == "app_user":
            op = raw.get("op")
            if op not in USER_OPS:
                raise ConfirmError("операция: invite, set_role или revoke")
            tg = _int(raw.get("tg_id"), "tg id")
            role = raw.get("role")
            if op != "revoke" and role not in APP_ROLES:
                raise ConfirmError("роль: admin, user или guest")
            hours = None
            if op == "invite" and role != "admin":
                hours = _int(raw.get("hours", 72), "срок")
                if not 1 <= hours <= 24 * 30:
                    raise ConfirmError("срок доступа: от 1 часа до 30 суток")
            human = {"invite": "Пригласить", "set_role": "Сменить роль", "revoke": "Отозвать доступ"}[op]
            return {"op": op, "tg_id": tg, "role": role, "hours": hours}, f"{human}: {tg}" + (f" → {role}" if role else "")
        if action == "freeze":
            if self.deployer.frozen():
                raise ConfirmError("деплой уже заморожен")
            return {}, "Заморозить деплой"
        if action == "unfreeze":
            if not self.deployer.frozen():
                raise ConfirmError("деплой не заморожен")
            return {}, "Снять заморозку деплоя"
        if action == "run_tests":
            return {}, "Запустить тесты"
        raise ConfirmError("действие не поддерживается")  # pragma: no cover

    def _validate_stand(self, action: str, raw: dict) -> tuple[dict, str]:
        if not self.cfg.stand_enabled or self.stand is None:
            raise ConfirmError("стенд не включён: STAND_ENABLED=1")
        if action == "stand_deploy":
            ref = str(raw.get("ref") or self.cfg.stand_ref).strip()
            if not REF_RE.match(ref) or ".." in ref:
                raise ConfirmError("ветка, тег или коммит: буквы, цифры, . _ - /")
            return {"ref": ref}, f"Обновить стенд до «{ref}»: забрать код, пересобрать и запустить"
        if action == "stand_stop":
            return {}, "Остановить стенд"
        if action == "stand_restart":
            svc = str(raw.get("service", "")).strip()
            if svc != "all" and (not SERVICE_RE.match(svc) or svc not in self.cfg.stand_services):
                raise ConfirmError("сервис не входит в список стенда")
            return {"service": svc}, "Перезапустить весь стенд" if svc == "all" else f"Перезапустить сервис стенда {svc}"
        key = str(raw.get("key", "")).strip()
        try:
            envfile.validate(key, str(raw["value"]) if action == "stand_env_set" else None)
        except envfile.EnvError as e:
            raise ConfirmError(str(e)) from e
        path = self.cfg.stand_env_file
        old = dict(envfile.parse(open(path).read())) if _exists(path) else {}
        if action == "stand_env_delete":
            if key not in old:
                raise ConfirmError(f"ключа {key} нет в env стенда")
            return {"key": key}, f"Удалить {key} из env стенда (было {envfile.mask(key, old[key])})"
        value = str(raw["value"])
        before = envfile.mask(key, old[key]) if key in old else "нет"
        return ({"key": key, "value_enc": self.vault.seal(value), "secret": envfile.is_secret(key, value)},
                f"Изменить env стенда {key}: {before} → {envfile.mask(key, value)}")

    # ---------- чтение
    def public_request(self, r: dict) -> dict:
        params = json.loads(r["params"])
        params.pop("value_enc", None)
        names = {a["tg_id"]: a["name"] for a in self.store.all("SELECT tg_id,name FROM admins")}
        return {"id": r["id"], "action": r["action"], "summary": r["summary"], "status": r["status"], "required": r["required"],
                "initiator": r["initiator"], "created": r["created"], "finished": r["finished"],
                "result": r["result"], "params": params,
                "signers": [{"tg_id": t, "name": names.get(t, "")} for t in r.get("signers", [])]}

    def list_requests(self, limit: int = 50) -> list[dict]:
        rows = self.store.all("SELECT id FROM requests ORDER BY created DESC LIMIT ?", (limit,))
        return [self.public_request(self.confirm.get(r["id"])) for r in rows]  # type: ignore[arg-type]


def _exists(path: str) -> bool:
    import os
    return os.path.exists(path)


def _int(v: Any, label: str) -> int:
    try:
        if isinstance(v, bool):
            raise ValueError
        return int(v)
    except (TypeError, ValueError):
        raise ConfirmError(f"{label}: нужно число") from None

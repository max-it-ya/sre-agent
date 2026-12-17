"""Конвейер выкладки. Отката нет: при провале сервис остаётся как есть, админ выкатывает нужный тег (ADR-016)."""
from __future__ import annotations

import time
from typing import Callable

from .config import TAG_RE, Settings
from .backups import Backups
from .dockerops import Ops, OpsError
from .smoke import http_ok, run_smoke
from .store import Store


class DeployError(RuntimeError):
    pass


class Deployer:
    def __init__(self, cfg: Settings, store: Store, ops: Ops, get: Callable[[str], bool] = http_ok,
                 sleep: Callable[[float], None] = time.sleep, now: Callable[[], float] = time.time):
        self.cfg, self.store, self.ops, self.get, self.sleep, self.now = cfg, store, ops, get, sleep, now
        self.backups: Backups | None = None

    # --- заморозка
    def frozen(self) -> bool:
        return bool(self.store.kv_get("freeze", False))

    def set_freeze(self, on: bool) -> None:
        self.store.kv_set("freeze", bool(on))

    def current_tag(self) -> str | None:
        """Версия, выкаченная через панель; если панель ещё не выкатывала, берём из файла состояния первого деплоя скриптом."""
        tag = self.store.kv_get("current_tag")
        if tag:
            return tag
        f = self.cfg.state_env_file
        if f.exists():
            for line in f.read_text().splitlines():
                if line.startswith("APP_TAG="):
                    v = line.split("=", 1)[1].strip()
                    return v if TAG_RE.match(v) else None
        return None

    def _write_state(self, tag: str) -> None:
        p = self.cfg.state_env_file
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"APP_TAG={tag}\n")

    def wait_healthy(self) -> bool:
        deadline = self.now() + self.cfg.health_timeout_seconds
        while True:
            if self.get(self.cfg.app_health_url):
                return True
            if self.now() >= deadline:
                return False
            self.sleep(3)

    def deploy(self, tag: str, version: str | int | None = None) -> str:
        if not TAG_RE.match(tag):
            raise DeployError("недопустимый тег")
        if self.frozen():
            raise DeployError("деплой заморожен: сначала снимите заморозку")
        steps: list[str] = []
        previous = self.current_tag()
        try:
            if previous is None and self.ops.database_absent():
                steps.append("резервная копия пропущена (первая выкладка)")
            elif self.backups is None:
                raise DeployError("сервис резервных копий не настроен")
            else:
                steps.append(self.backups.create("deploy"))
        except OpsError as e:
            raise DeployError("резервная копия не подтверждена, выкладка остановлена") from e
        self.ops.login()
        self._write_state(tag)
        self.ops.pull()
        steps.append(f"образы {tag} загружены")
        self.store.kv_set("deploying_at", self.now())
        try:
            self.ops.up()
            steps.append("сервисы запущены")
            healthy = self.wait_healthy()
        finally:
            self.store.kv_set("deploying_at", None)       # «техработы» на публичной странице заканчиваются здесь
        if not healthy:
            raise DeployError(f"версия {tag}: здоровье не подтверждено за {self.cfg.health_timeout_seconds} с. "
                              "Откат не выполняется: проверьте логи и выкатите нужный тег.")
        self.store.kv_set("current_tag", tag)
        self.store.kv_set("current_version", version)      # id версии в реестре: по нему узнаём, актуальна ли она
        self.store.kv_set("deployed_at", self.now())
        tests = run_smoke(self.cfg, self.ops, self.get)
        self.store.kv_set("last_tests", {"at": self.now(), "results": tests})
        bad = [t["name"] for t in tests if not t["ok"]]
        steps.append("тесты: " + ("все пройдены" if not bad else "провалены: " + ", ".join(bad)))
        if bad:
            raise DeployError(f"версия {tag} запущена, но тесты не пройдены ({', '.join(bad)}). " + "; ".join(steps))
        return "; ".join(steps)

    def restart(self, service: str) -> str:
        if self.frozen():
            raise DeployError("деплой заморожен: перезапуск тоже остановлен")
        self.store.kv_set("deploying_at", self.now())
        try:
            self.ops.restart(service)
        finally:
            self.store.kv_set("deploying_at", None)
        return f"перезапущено: {service}"

    def deploying(self) -> bool:
        """Идёт выкладка или перезапуск: публичная страница показывает «техработы» вместо красного."""
        started = self.store.kv_get("deploying_at")
        return bool(started and self.now() - float(started) < 1800)

    def run_tests(self) -> list[dict]:
        res = run_smoke(self.cfg, self.ops, self.get)
        self.store.kv_set("last_tests", {"at": self.now(), "results": res})
        return res

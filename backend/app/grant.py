"""Контроль гранта Yandex AI Studio (ADR-046, T-71; несколько счетов — ADR-051).

Расход считается по журналу вызовов `audit_log` и тарифам по названию модели (вход, исход, кеш; руб. за 1000 токенов).
Баланс = пополнения − полная цена + корректировка. Без API Яндекса: пополнения и корректировку вносит админ заявкой `grant_ledger`.
Пороги: ниже «предупреждения» — оранжевая плашка и пуш админам; ниже «блока» — вызовы генерации текста не выполняются;
блок снимается сам при остатке не ниже «возобновления» или заявкой `grant_unblock` на 24 часа."""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import sqlalchemy as sa

from .db import grant_accounts as GA, grant_topups as GT, model_tariffs as MT, users as U
from .secretbox import SecretBox, SecretError, mask

SUGGESTIONS = (("deepseek", 0.30, 0.50, 0.075), ("qwen", 0.20, 0.30, 0.05))     # по выписке Yandex AI Studio от 12 декабря 2026
MAX_AMOUNT = 100_000_000.0
MAX_PRICE = 100_000.0
UNBLOCK_HOURS = 24
REMIND_SECONDS = 86400
_URI = re.compile(r"^[a-z][a-z0-9+.-]*://[^/]+/")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./:@+-]{0,127}$")


def norm_model(raw: str | None) -> str:
    """Название модели в журнале без схемы и каталога (gpt://<каталог>/имя → имя)."""
    return _URI.sub("", raw or "").strip()


def _num(v, lo: float, hi: float, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise ValueError(f"{what}: нужно число")
    try:
        x = float(str(v).replace(",", ".").replace(" ", ""))
    except ValueError:
        raise ValueError(f"{what}: нужно число") from None
    if x != x or not lo <= x <= hi:
        raise ValueError(f"{what}: от {lo:g} до {hi:g}")
    return round(x, 6)


def _day(v, what: str) -> date:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise ValueError(f"{what}: дата в формате ГГГГ-ММ-ДД") from None


# ---- тарифы и пополнения
def tariffs(engine: sa.Engine) -> list[dict]:
    with engine.connect() as c:
        rows = c.execute(sa.select(MT).order_by(MT.c.model, MT.c.valid_from)).mappings().all()
    return [{"id": r["id"], "model": r["model"], "price_in": float(r["price_in"]), "price_out": float(r["price_out"]),
             "price_cache": None if r["price_cache"] is None else float(r["price_cache"]), "valid_from": r["valid_from"].isoformat()} for r in rows]


def topups(engine: sa.Engine) -> list[dict]:
    with engine.connect() as c:
        rows = c.execute(sa.select(GT).order_by(GT.c.day.desc(), GT.c.id.desc())).mappings().all()
    return [{"id": r["id"], "day": r["day"].isoformat(), "amount": float(r["amount"]), "note": r["note"], "author": r["author"],
             "account": r["account_id"]} for r in rows]


# ---- счета гранта (ADR-051)
def accounts(engine: sa.Engine) -> list[dict]:
    """Счета по порядку. Основной счёт (без своего ключа, использует YANDEX_API_KEY) создаётся при первом обращении."""
    with engine.begin() as c:
        if not c.execute(sa.select(sa.func.count()).select_from(GA)).scalar():
            c.execute(sa.insert(GA).values(id=1, name="Основной", position=0))
            c.execute(sa.text("SELECT setval(pg_get_serial_sequence('grant_accounts','id'), 1)"))      # следующий счёт получит номер 2
        rows = c.execute(sa.select(GA).order_by(GA.c.position, GA.c.id)).mappings().all()
    return [{"id": r["id"], "name": r["name"], "enabled": bool(r["enabled"]), "has_key": bool(r["api_key_enc"]), "key_mask": r["key_mask"] or "",
             "position": r["position"], "adjustment": float(r["adjustment"]), "_enc": r["api_key_enc"], "folder_id": r["folder_id"] or ""} for r in rows]


def _clean_name(v) -> str:
    name = re.sub(r"\s+", " ", str(v or "")).strip()
    if not name or len(name) > 60:
        raise ValueError("название счёта: от 1 до 60 символов")
    return name


_FOLDER = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _folder(v) -> str:
    """ID каталога Yandex Cloud (не секрет); пустой — каталог из окружения."""
    s = str(v or "").strip()
    if s and not _FOLDER.match(s):
        raise ValueError("ID каталога: до 64 символов, буквы, цифры, «-» и «_»")
    return s


def stage_key(box: SecretBox | None, key: str) -> dict:
    """Ключ шифруется до создания заявки: в заявке и журнале только шифртекст и маска."""
    key = str(key or "").strip()
    if not 8 <= len(key) <= 400 or re.search(r"\s", key):
        raise ValueError("ключ доступа: 8–400 символов без пробелов")
    if box is None:
        raise ValueError("SECRETS_ENCRYPTION_KEY не задан: ключ счёта сохранить нельзя")
    return {"key_enc": box.encrypt(key), "key_mask": mask(key)}


def _kv_get(c, key: str, default):
    v = c.execute(sa.text("SELECT value FROM kv WHERE key=:k"), {"k": key}).scalar()
    return default if v is None else v


def _kv_set(c, key: str, value) -> None:
    c.execute(sa.text("INSERT INTO kv(key,value) VALUES(:k, CAST(:v AS jsonb)) ON CONFLICT (key) DO UPDATE SET value=excluded.value"),
              {"k": key, "v": json.dumps(value)})


def validate_ledger(params: dict) -> dict:
    """Проверяет операцию над учётом гранта и возвращает очищенные параметры; иначе ValueError."""
    op = params.get("op")

    def acc_id() -> int | None:
        v = params.get("account")
        if v in (None, ""):
            return None
        if not isinstance(v, int) or isinstance(v, bool) or v < 1:
            raise ValueError("счёт: целое число")
        return v
    if op == "topup":
        note = str(params.get("note") or "").strip()[:200]
        return {"op": op, "amount": _num(params.get("amount"), 0.01, MAX_AMOUNT, "сумма"), "note": note,
                "day": _day(params.get("day") or date.today(), "дата").isoformat(), "account": acc_id()}
    if op == "account_add":
        out = {"op": op, "name": _clean_name(params.get("name")), "folder_id": _folder(params.get("folder_id"))}
        if params.get("key_enc"):
            out.update(key_enc=str(params["key_enc"]), key_mask=str(params.get("key_mask") or "")[:20])
        return out
    if op == "account_update":
        aid = acc_id()
        if aid is None:
            raise ValueError("счёт: укажите номер")
        out = {"op": op, "account": aid}
        if "name" in params:
            out["name"] = _clean_name(params.get("name"))
        if "folder_id" in params:
            out["folder_id"] = _folder(params.get("folder_id"))
        if "enabled" in params:
            out["enabled"] = bool(params["enabled"])
        if "position" in params:
            if not isinstance(params["position"], int) or isinstance(params["position"], bool) or not -1000 <= params["position"] <= 1000:
                raise ValueError("порядок: число от −1000 до 1000")
            out["position"] = params["position"]
        if params.get("key_enc"):
            out.update(key_enc=str(params["key_enc"]), key_mask=str(params.get("key_mask") or "")[:20])
        if len(out) == 2:
            raise ValueError("нечего менять")
        return out
    if op == "account_delete":
        aid = acc_id()
        if aid is None:
            raise ValueError("счёт: укажите номер")
        return {"op": op, "account": aid}
    if op == "delete_topup":
        if not isinstance(params.get("id"), int) or isinstance(params.get("id"), bool):
            raise ValueError("id пополнения: целое число")
        return {"op": op, "id": params["id"]}
    if op == "tariff":
        model = norm_model(str(params.get("model") or ""))
        if not _NAME.match(model):
            raise ValueError("модель: название без пробелов и «*»")
        cache = params.get("price_cache")
        return {"op": op, "model": model, "price_in": _num(params.get("price_in"), 0, MAX_PRICE, "цена входа"),
                "price_out": _num(params.get("price_out"), 0, MAX_PRICE, "цена исхода"),
                "price_cache": None if cache in (None, "") else _num(cache, 0, MAX_PRICE, "цена кеша"),
                "valid_from": _day(params.get("valid_from") or date.today(), "действует с").isoformat()}
    if op == "delete_tariff":
        if not isinstance(params.get("id"), int) or isinstance(params.get("id"), bool):
            raise ValueError("id тарифа: целое число")
        return {"op": op, "id": params["id"]}
    if op == "reconcile":
        return {"op": op, "balance": _num(params.get("balance"), -MAX_AMOUNT, MAX_AMOUNT, "остаток из консоли"), "account": acc_id()}
    raise ValueError("неизвестная операция учёта гранта")


def ledger_summary(p: dict) -> str:
    op = p["op"]
    acc = f" (счёт №{p['account']})" if p.get("account") else ""
    return {"topup": f"Пополнение гранта: {p.get('amount')} ₽ ({p.get('day')}){acc}",
            "account_add": f"Добавить счёт гранта «{p.get('name')}»" + (f", ключ {p.get('key_mask') or 'задан'}" if p.get("key_enc") else ", ключ из окружения"),
            "account_update": f"Изменить счёт гранта №{p.get('account')}" + (f": ключ {p.get('key_mask') or 'новый'}" if p.get("key_enc") else ""),
            "account_delete": f"Удалить счёт гранта №{p.get('account')}", "delete_topup": f"Удалить пополнение №{p.get('id')}",
            "tariff": f"Тариф {p.get('model')}: вход {p.get('price_in')}, исход {p.get('price_out')}, кеш {p.get('price_cache')} ₽/1k",
            "delete_tariff": f"Удалить тариф №{p.get('id')}", "reconcile": f"Сверить остаток гранта с консолью: {p.get('balance')} ₽{acc}"}[op]


# ---- расчёт
def _usage_rows(engine: sa.Engine, actor: int | None = None) -> list[dict]:
    q = sa.text("""SELECT detail->>'model' AS model, ts::date AS day, coalesce((detail->>'account')::bigint, 0) AS acc, count(*) AS n, coalesce(sum(tokens_in),0) AS tin,
                   coalesce(sum(tokens_out),0) AS tout, coalesce(sum((detail->>'cached')::int),0) AS cached
                   FROM audit_log WHERE kind='llm' AND status='ok' AND tokens_in IS NOT NULL AND name <> 'embed'
                   AND (CAST(:a AS bigint) IS NULL OR actor = :a) GROUP BY 1,2,3""")
    with engine.connect() as c:
        return [dict(r) for r in c.execute(q, {"a": actor}).mappings()]


def usage_total(engine: sa.Engine, actor: int | None = None) -> dict:
    """Все вызовы моделей за всё время (включая инциденты и вызовы до внесения тарифов), пересчитанные по тарифам.
    Вызовы без тарифа (старые строки без названия модели, модель без тарифа) оцениваются по средней цене тарифицированных вызовов;
    пока тарифов нет совсем, цена 0 и estimated=None. actor=None — всем, иначе только вызовам этого пользователя."""
    by_model: dict[str, list[dict]] = {}
    for tr in tariffs(engine):
        by_model.setdefault(tr["model"], []).append(tr)
    priced_cost = priced_in = priced_out = 0.0
    unpriced_in = unpriced_out = 0
    for r in _usage_rows(engine, actor):
        tin, tout, cached = int(r["tin"]), int(r["tout"]), int(r["cached"])
        tr = _price(by_model, norm_model(r["model"]) or "", r["day"])
        if tr:
            priced_cost += row_cost(tr, tin, tout, cached)
            priced_in += tin; priced_out += tout
        else:
            unpriced_in += tin; unpriced_out += tout
    avg_in = avg_out = None
    if by_model:                                                 # средняя цена за 1k по всем моделям с тарифом (если вызовов с тарифом нет — по самим тарифам)
        trs = [x for v in by_model.values() for x in v]
        avg_in = sum(x["price_in"] for x in trs) / len(trs)
        avg_out = sum(x["price_out"] for x in trs) / len(trs)
        if priced_in + priced_out > 0:
            avg_in = avg_out = priced_cost / ((priced_in + priced_out) / 1000)    # средневзвешенная цена за 1k токенов по реальному миксу
    estimated = round(unpriced_in / 1000 * avg_in + unpriced_out / 1000 * avg_out, 2) if avg_in is not None else None
    return {"tokens": int(priced_in + priced_out + unpriced_in + unpriced_out), "cost": round(priced_cost + (estimated or 0.0), 2),
            "estimated_cost": estimated, "estimated_tokens": unpriced_in + unpriced_out,
            "avg_per_1k": None if avg_in is None else round(avg_in, 4)}


def usage_by_incident(engine: sa.Engine, ids: list[str]) -> dict[str, dict]:
    """Токены и рубли по инцидентам: расследование (вызовы с id расследования) и чат (вызовы с id диалога инцидента).
    Цена — по тарифам модели на день вызова; без тарифа — по средней цене за 1k токенов (как в usage_total)."""
    if not ids:
        return {}
    by_model: dict[str, list[dict]] = {}
    for tr in tariffs(engine):
        by_model.setdefault(tr["model"], []).append(tr)
    avg = usage_total(engine)["avg_per_1k"]
    out = {i: {"investigation": {"tokens": 0, "cost": 0.0}, "chat": {"tokens": 0, "cost": 0.0}} for i in ids}
    base = ("SELECT x.iid, detail->>'model' AS model, a.ts::date AS day, coalesce(sum(a.tokens_in),0) AS tin, coalesce(sum(a.tokens_out),0) AS tout, "
            "coalesce(sum((a.detail->>'cached')::int),0) AS cached FROM audit_log a JOIN ({src}) x ON x.rid = a.request_id "
            "WHERE a.kind='llm' AND a.status='ok' AND a.tokens_in IS NOT NULL AND a.name <> 'embed' AND x.iid = ANY(:ids) GROUP BY 1,2,3")
    sources = {
        "chat": "SELECT incident_id AS iid, id AS rid FROM conversations WHERE incident_id IS NOT NULL",
        "investigation": "SELECT n.id AS iid, v.id AS rid FROM incidents n JOIN investigations v ON v.id = n.investigation_id "
                         "UNION SELECT c.incident_id, v.id FROM conversations c JOIN investigations v ON v.conversation_id = c.id WHERE c.incident_id IS NOT NULL",
    }
    with engine.connect() as c:
        for part, src in sources.items():
            for r in c.execute(sa.text(base.format(src=src)), {"ids": list(ids)}).mappings():
                tin, tout, cached = int(r["tin"]), int(r["tout"]), int(r["cached"])
                tr = _price(by_model, norm_model(r["model"]) or "", r["day"])
                cost = row_cost(tr, tin, tout, cached) if tr else estimate_cost(tin, tout, avg)
                slot = out[r["iid"]][part]
                slot["tokens"] += tin + tout
                slot["cost"] = round(slot["cost"] + cost, 4)
    return out


def estimate_cost(tin: int, tout: int, avg_per_1k: float | None) -> float:
    """Оценка по средней цене за 1k токенов для записей чата, у которых цена не посчитана."""
    return 0.0 if not avg_per_1k else round((tin + tout) / 1000 * avg_per_1k, 4)


def _price(by_model: dict[str, list[dict]], model: str, day: date) -> dict | None:
    """Тариф на день вызова: последний, действующий не позже этого дня. Вызовы раньше самого раннего тарифа считаются по нему:
    так история до внесения тарифа не остаётся бесплатной (ADR-046)."""
    items = by_model.get(model, [])
    best = None
    for t in items:
        if date.fromisoformat(t["valid_from"]) <= day and (best is None or t["valid_from"] >= best["valid_from"]):
            best = t
    return best or min(items, key=lambda t: t["valid_from"], default=None)


def row_cost(t: dict, tin: int, tout: int, cached: int) -> float:
    cached = min(max(cached, 0), tin)
    pc = t["price_in"] if t["price_cache"] is None else t["price_cache"]
    return ((tin - cached) * t["price_in"] + cached * pc + tout * t["price_out"]) / 1000


def compute(engine: sa.Engine, today: date | None = None) -> dict:
    """Полная цена, расход за периоды по моделям и счетам, пополнения, остатки и модели без тарифа (ADR-046, ADR-051)."""
    today = today or datetime.now(timezone.utc).date()
    accs = accounts(engine)
    primary = accs[0]["id"] if accs else 1
    by_model: dict[str, list[dict]] = {}
    for t in tariffs(engine):
        by_model.setdefault(t["model"], []).append(t)
    zero = lambda: {"total": 0.0, "today": 0.0, "d7": 0.0, "d30": 0.0}
    spent = zero()
    acc_spent = {a["id"]: zero() for a in accs}
    models: dict[str, dict] = {}
    for r in _usage_rows(engine):
        name = norm_model(r["model"]) or "(не указана)"
        m = models.setdefault(name, {"model": name, "calls": 0, "tokens_in": 0, "tokens_out": 0, "cached": 0, "cost": 0.0, "priced": False})
        tin, tout, cached = int(r["tin"]), int(r["tout"]), int(r["cached"])
        m["calls"] += int(r["n"]); m["tokens_in"] += tin; m["tokens_out"] += tout; m["cached"] += cached
        t = _price(by_model, name, r["day"])
        if not t:
            continue
        m["priced"] = True
        cost = row_cost(t, tin, tout, cached)
        m["cost"] += cost
        aid = int(r["acc"]) or primary
        if aid not in acc_spent:                              # счёт удалён или номер неизвестен: расход остаётся за основным
            aid = primary
        age = (today - r["day"]).days
        for tgt in (spent, acc_spent[aid]):
            tgt["total"] += cost
            if age <= 0:
                tgt["today"] += cost
            if age <= 6:
                tgt["d7"] += cost
            if age <= 29:
                tgt["d30"] += cost
    topup_list = topups(engine)
    by_acc_topups: dict[int, float] = {}
    for tp in topup_list:
        aid = tp["account"] if tp["account"] in acc_spent else primary
        by_acc_topups[aid] = by_acc_topups.get(aid, 0.0) + tp["amount"]
    out_accs = []
    for a in accs:
        s = acc_spent[a["id"]]
        tu = by_acc_topups.get(a["id"], 0.0)
        out_accs.append({"id": a["id"], "name": a["name"], "enabled": a["enabled"], "has_key": a["has_key"], "key_mask": a["key_mask"], "folder_id": a["folder_id"],
                         "position": a["position"], "topups_total": round(tu, 2), "adjustment": round(a["adjustment"], 2),
                         "spent": {k: round(v, 2) for k, v in s.items()}, "balance": round(tu - s["total"] + a["adjustment"], 2)})
    total_topups = sum(by_acc_topups.values())
    adjustment = sum(a["adjustment"] for a in accs)
    missing = sorted(m["model"] for m in models.values() if not m["priced"])
    for m in models.values():
        m["cost"] = round(m["cost"], 2)
    return {"spent": {k: round(v, 2) for k, v in spent.items()}, "topups_total": round(total_topups, 2), "adjustment": round(adjustment, 2),
            "balance": round(total_topups - spent["total"] + adjustment, 2), "models": sorted(models.values(), key=lambda m: -m["cost"]),
            "missing_tariffs": missing, "accounts": out_accs}


def people_stats(engine: sa.Engine, today: date | None = None) -> dict:
    """Расход по людям и по диалогам/запросам (по журналу вызовов), пересчитанный по тарифам. Только для админов."""
    by_model: dict[str, list[dict]] = {}
    for t in tariffs(engine):
        by_model.setdefault(t["model"], []).append(t)
    q = sa.text("""SELECT actor, request_id, detail->>'model' AS model, ts::date AS day, count(*) AS n, coalesce(sum(tokens_in),0) AS tin,
                   coalesce(sum(tokens_out),0) AS tout, coalesce(sum((detail->>'cached')::int),0) AS cached
                   FROM audit_log WHERE kind='llm' AND status='ok' AND tokens_in IS NOT NULL AND name <> 'embed' GROUP BY 1,2,3,4""")
    people: dict = {}
    dialogs: dict = {}
    with engine.connect() as c:
        rows = [dict(r) for r in c.execute(q).mappings()]
        names = {r[0]: r[1] for r in c.execute(sa.select(U.c.tg_id, U.c.name))}
    for r in rows:
        t = _price(by_model, norm_model(r["model"]) or "", r["day"])
        cost = row_cost(t, int(r["tin"]), int(r["tout"]), int(r["cached"])) if t else 0.0
        tok = int(r["tin"]) + int(r["tout"])
        for store, key in ((people, r["actor"]), (dialogs, r["request_id"])):
            if key is None:
                continue
            e = store.setdefault(key, {"calls": 0, "tokens": 0, "cost": 0.0})
            e["calls"] += int(r["n"]); e["tokens"] += tok; e["cost"] += cost
    def fin(d: dict, label) -> list[dict]:
        return sorted(({**label(k), **{"calls": v["calls"], "tokens": v["tokens"], "cost": round(v["cost"], 2)}} for k, v in d.items()), key=lambda x: -x["cost"])
    return {"people": fin(people, lambda k: {"actor": k, "name": names.get(k) or ("система" if k == 0 else str(k))}),
            "dialogs": fin(dialogs, lambda k: {"id": k})[:30]}


def seen_models(engine: sa.Engine) -> list[dict]:
    """Модели из журнала с подсказкой тарифа по совпадению названия (подтверждает админ)."""
    have = {t["model"] for t in tariffs(engine)}
    out: dict[str, dict] = {}
    for r in _usage_rows(engine):
        name = norm_model(r["model"])
        if not name:
            continue
        m = out.setdefault(name, {"model": name, "calls": 0, "has_tariff": name in have, "suggestion": None})
        m["calls"] += int(r["n"])
    for name, m in out.items():
        for key, pin, pout, pcache in SUGGESTIONS:
            if key in name.lower():
                m["suggestion"] = {"price_in": pin, "price_out": pout, "price_cache": pcache}
    return sorted(out.values(), key=lambda m: -m["calls"])


def not_ready(engine: sa.Engine) -> list[str]:
    """Почему «Контроль гранта» включить нельзя (пустой список — можно)."""
    errs = []
    if not topups(engine):
        errs.append("сначала внесите хотя бы одно пополнение гранта")
    miss = compute(engine)["missing_tariffs"]
    if miss:
        errs.append("нет тарифа для моделей: " + ", ".join(miss))
    return errs


class TariffCache:
    """Действующие сегодня тарифы по моделям для расчёта цены каждого вызова (обновляются раз в минуту)."""

    def __init__(self, engine: sa.Engine, ttl: float = 60.0, clock=time.time):
        self.e, self.ttl, self.clock, self._at, self._by = engine, ttl, clock, -1e9, {}

    def get(self, model: str) -> dict | None:
        now = self.clock()
        if now - self._at > self.ttl:
            by: dict[str, list[dict]] = {}
            try:
                for t in tariffs(self.e):
                    by.setdefault(t["model"], []).append(t)
            except sa.exc.SQLAlchemyError:
                by = self._by
            self._by, self._at = by, now
        return _price(self._by, norm_model(model), datetime.now(timezone.utc).date())

    def reset(self) -> None:
        self._at = -1e9


def admin_notifier(engine: sa.Engine, gateway, base_domain: str):
    """Сообщение админам в Telegram: суммы и ссылка на «Расходы». Секретов в тексте нет."""
    scheme = "http" if base_domain.startswith("localhost") else "https"

    def send(text: str) -> None:
        with engine.connect() as c:
            ids = [r[0] for r in c.execute(sa.select(U.c.tg_id).where(U.c.role == "admin", sa.or_(U.c.expires_at.is_(None), U.c.expires_at > sa.func.now())))]
        for tg in ids:
            gateway.send(tg, f"{text}\n{scheme}://{base_domain}/spend")
    return send


class GrantGuard:
    """Хранит состояние гранта, ставит флаги в конфиг и шлёт пуши. `evaluate` безопасно вызывать часто."""

    def __init__(self, engine: sa.Engine, cfg, notify=None, audit=None, clock=time.time, cache: "TariffCache | None" = None):
        self.e, self.cfg, self.notify, self.audit, self.clock, self.cache = engine, cfg, notify, audit, clock, cache
        self._active: tuple[int | None, str | None] = (None, None)       # (номер счёта, ключ) для вызовов модели; ключ None — из окружения
        self._active_at = -1e9
        self._folder_id = ""                                              # каталог активного счёта; пусто — из окружения
        self._lock = threading.RLock()
        self._stop = threading.Event()

    # ---- ключ и счёт для вызова модели (ADR-051)
    def box(self) -> SecretBox | None:
        try:
            return SecretBox(self.cfg.secrets_encryption_key)
        except SecretError:
            return None

    def stage(self, params: dict) -> dict:
        """Подготовка параметров заявки: открытый ключ из запроса шифруется, в заявку идёт только шифртекст."""
        p = dict(params)
        key = p.pop("key", None)
        if key not in (None, ""):
            p.update(stage_key(self.box(), key))
        return p

    def active(self) -> tuple[int | None, str | None]:
        """Номер счёта и расшифрованный ключ активного счёта; обновляется раз в 15 секунд и при каждом изменении учёта."""
        now = self.clock()
        if now - self._active_at > 15:
            self._active, self._active_at = self._pick_active(), now
        return self._active

    def folder(self) -> str:
        """Каталог активного счёта; пусто — каталог из окружения."""
        self.active()
        return self._folder_id

    def _pick_active(self) -> tuple[int | None, str | None]:
        try:
            accs = accounts(self.e)
            st = self._state()
        except sa.exc.SQLAlchemyError:
            return self._active
        dep = st.get("depleted") or {}
        usable = [a for a in accs if a["enabled"] and not dep.get(str(a["id"]))]
        pick = usable[0] if usable else next((a for a in accs if a["enabled"]), accs[0] if accs else None)
        if not pick:
            self._folder_id = ""
            return None, None
        self._folder_id = pick.get("folder_id", "")
        key = None
        if pick["_enc"]:
            box = self.box()
            try:
                key = box.decrypt(pick["_enc"]) if box else None
            except SecretError:
                key = None
        return pick["id"], key

    def _state(self) -> dict:
        with self.e.connect() as c:
            return _kv_get(c, "grant_state", {}) or {}

    # ---- заявки
    def apply_ledger(self, params: dict, author: int | None) -> str:
        p = validate_ledger(params)
        with self._lock, self.e.begin() as c:
            op = p["op"]
            accs = accounts(self.e)
            ids = {a["id"] for a in accs}
            primary = accs[0]["id"]
            aid = p.get("account") or primary
            if op in ("topup", "reconcile", "account_update", "account_delete") and aid not in ids:
                raise LookupError("счёт не найден")
            if op == "topup":
                c.execute(sa.insert(GT).values(day=date.fromisoformat(p["day"]), amount=Decimal(str(p["amount"])), note=p["note"], author=author, account_id=aid))
                msg = f"пополнение {p['amount']} ₽ внесено"
            elif op == "delete_topup":
                if not c.execute(sa.delete(GT).where(GT.c.id == p["id"])).rowcount:
                    raise LookupError("пополнение не найдено")
                msg = "пополнение удалено"
            elif op == "tariff":
                c.execute(sa.delete(MT).where(MT.c.model == p["model"], MT.c.valid_from == date.fromisoformat(p["valid_from"])))
                c.execute(sa.insert(MT).values(model=p["model"], price_in=Decimal(str(p["price_in"])), price_out=Decimal(str(p["price_out"])),
                                               price_cache=None if p["price_cache"] is None else Decimal(str(p["price_cache"])),
                                               valid_from=date.fromisoformat(p["valid_from"])))
                msg = f"тариф {p['model']} сохранён"
            elif op == "delete_tariff":
                if not c.execute(sa.delete(MT).where(MT.c.id == p["id"])).rowcount:
                    raise LookupError("тариф не найден")
                msg = "тариф удалён"
            elif op == "account_add":
                if any(a["name"].lower() == p["name"].lower() for a in accs):
                    raise ValueError("счёт с таким названием уже есть")
                nxt = max(a["position"] for a in accs) + 1
                c.execute(sa.insert(GA).values(name=p["name"], api_key_enc=p.get("key_enc"), key_mask=p.get("key_mask", ""), folder_id=p.get("folder_id", ""), position=nxt))
                msg = f"счёт «{p['name']}» добавлен"
            elif op == "account_update":
                vals: dict = {}
                if "name" in p:
                    if any(a["name"].lower() == p["name"].lower() and a["id"] != aid for a in accs):
                        raise ValueError("счёт с таким названием уже есть")
                    vals["name"] = p["name"]
                for k in ("enabled", "position", "folder_id"):
                    if k in p:
                        vals[k] = p[k]
                if p.get("key_enc"):
                    vals.update(api_key_enc=p["key_enc"], key_mask=p.get("key_mask", ""))
                if vals.get("enabled") is False and not any(a["enabled"] for a in accs if a["id"] != aid):
                    raise ValueError("нельзя выключить последний включённый счёт")
                c.execute(sa.update(GA).where(GA.c.id == aid).values(**vals))
                msg = "счёт изменён"
            elif op == "account_delete":
                if aid == primary:
                    raise ValueError("основной счёт удалить нельзя: его можно выключить")
                used = c.execute(sa.text("SELECT 1 FROM audit_log WHERE kind='llm' AND detail->>'account' = :a LIMIT 1"), {"a": str(aid)}).first()
                if used or c.execute(sa.select(GT.c.id).where(GT.c.account_id == aid).limit(1)).first():
                    raise ValueError("у счёта есть пополнения или расход: его можно только выключить")
                c.execute(sa.delete(GA).where(GA.c.id == aid))
                msg = "счёт удалён"
            else:
                base = next(a for a in compute(self.e)["accounts"] if a["id"] == aid)
                adj = round(p["balance"] - (base["topups_total"] - base["spent"]["total"]), 2)
                c.execute(sa.update(GA).where(GA.c.id == aid).values(adjustment=Decimal(str(adj))))
                _kv_set(c, "grant_adjustment", {"value": adj, "ts": datetime.now(timezone.utc).isoformat(), "author": author})
                msg = f"остаток счёта сверен с консолью, корректировка {adj} ₽"
        if self.audit:
            self.audit.log("grant", op, "ok", actor=author)
        if self.cache:
            self.cache.reset()
        self._active_at = -1e9
        self.evaluate()
        return msg

    def unblock(self, hours: int = UNBLOCK_HOURS, author: int | None = None) -> str:
        until = self.clock() + hours * 3600
        with self._lock, self.e.begin() as c:
            st = _kv_get(c, "grant_state", {}) or {}
            st["unblock_until"] = until
            _kv_set(c, "grant_state", st)
        if self.audit:
            self.audit.log("grant", "unblock", "ok", actor=author, detail={"hours": hours})
        self.evaluate()
        return f"блок снят на {hours} ч"

    # ---- состояние
    def status(self, admin: bool = False) -> dict:
        with self.e.connect() as c:
            st = _kv_get(c, "grant_state", {}) or {}
        out = {"enabled": bool(self.cfg.grant_enabled), "level": self.cfg.grant_level, "blocked": bool(self.cfg.grant_blocked),
               "active_account": self.active()[0],
               "unblock_until": st.get("unblock_until") if st.get("unblock_until", 0) > self.clock() else None}
        if admin:
            out.update(thresholds={"warn": self.cfg.grant_warn_rub, "stop": self.cfg.grant_stop_rub, "resume": self.cfg.grant_resume_rub},
                       not_ready=not_ready(self.e), **{k: v for k, v in compute(self.e).items()})
        return out

    def evaluate(self) -> dict:
        with self._lock:
            return self._evaluate()

    def _evaluate(self) -> dict:
        cfg = self.cfg
        if not cfg.grant_enabled or not topups(self.e) or compute(self.e)["missing_tariffs"]:
            cfg.grant_level, cfg.grant_blocked = "off", False
            with self.e.begin() as c:                            # исчерпанность счетов не держим, пока контроль выключен
                st = _kv_get(c, "grant_state", {}) or {}
                if st.get("depleted"):
                    st["depleted"] = {}
                    _kv_set(c, "grant_state", st)
            return {"level": "off"}
        accs = [a for a in compute(self.e)["accounts"] if a["enabled"]]
        warn, stop = float(cfg.grant_warn_rub), float(cfg.grant_stop_rub)
        acc_stop = float(cfg.grant_account_stop_rub)      # счёт выключается при остатке ниже этого порога или кнопкой «Выключить»
        resume = max(float(cfg.grant_resume_rub), stop, acc_stop)
        now = self.clock()
        with self.e.begin() as c:
            st = _kv_get(c, "grant_state", {}) or {}
            was_blocked, was_level = bool(st.get("blocked")), st.get("level", "ok")
            was_dep = st.get("depleted")
            if was_dep is None:                                  # состояние до счетов: один счёт, исчерпан, если был блок
                was_dep = {str(a["id"]): was_blocked for a in accs}
            dep = {}
            for a in accs:
                d = bool(was_dep.get(str(a["id"])))
                if not d and a["balance"] < acc_stop:
                    d = True
                elif d and a["balance"] >= resume:
                    d = False
                dep[str(a["id"])] = d
            usable = [a for a in accs if not dep[str(a["id"])]]
            blocked = not usable
            bal = round(sum(a["balance"] for a in usable), 2) if usable else round(sum(a["balance"] for a in accs), 2)
            manual = st.get("unblock_until", 0) > now
            level = "stop" if blocked else ("warn" if bal < warn else "ok")
            msgs: list[str] = []
            if blocked and not was_blocked:
                msgs.append(f"Грант закончился (остаток {bal:.2f} ₽ ниже {acc_stop:g} ₽): агенты отключены. Увеличьте грант и внесите пополнение.")
            if was_blocked and not blocked:
                msgs.append(f"Остаток гранта {bal:.2f} ₽ (не ниже {resume:g} ₽): блок снят, агенты работают.")
            prev_active = st.get("active")
            now_active = usable[0]["id"] if usable else None
            if now_active is not None and prev_active is not None and now_active != prev_active:
                nm = next(a["name"] for a in accs if a["id"] == now_active)
                msgs.append(f"Модель работает со счётом «{nm}» (остаток {usable[0]['balance']:.2f} ₽): прежний счёт исчерпан или выключен.")
            if level == "warn" and (was_level != "warn" or now - st.get("warn_ts", 0) >= REMIND_SECONDS):
                msgs.append(f"Остаток гранта {bal:.2f} ₽ меньше {warn:g} ₽. Запросите новый грант и пополните, иначе будет блокировка.")
                st["warn_ts"] = now
            st.update(blocked=blocked, level=level, depleted=dep, active=now_active)
            _kv_set(c, "grant_state", st)
        self._active_at = -1e9
        cfg.grant_level, cfg.grant_blocked = level, blocked and not manual
        if self.notify:
            for m in msgs:
                try:
                    self.notify(m)
                except Exception:
                    pass
        return {"level": level, "blocked": cfg.grant_blocked, "balance": bal}

    # ---- фон
    def start(self, every: int = 60) -> None:
        def loop() -> None:
            while not self._stop.wait(every):
                try:
                    self.evaluate()
                except Exception:
                    if self.audit:
                        self.audit.log("grant", "tick", "error")
        try:
            self.evaluate()
        except Exception:
            pass
        threading.Thread(target=loop, daemon=True, name="grant-guard").start()

    def stop(self) -> None:
        self._stop.set()

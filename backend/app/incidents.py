"""Инциденты (ADR-030): правила здоровья проекта, детектор без модели, автозапуск расследования только на чтение.

Правило — не код, а данные из фиксированного набора видов (KINDS); новые правила добавляются заявкой `incident_rules`
с подтверждением админа. Детектор раз в `incident_interval_s` читает состояние контейнеров, логи и готовность
приложения теми же проверками, что и страница статуса. Исправление детектор не делает: расследование идёт в роли
«гость» (инструменты предложений недоступны), а любое действие потом — только через confirm.py.
"""
from __future__ import annotations

import json
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa

from .db import conversations as CV, incident_rules as RU, incidents as IN, messages as M, users as U
from .health import readiness
from .sanitizer import sanitize_text

SERVICE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
PATTERN_RE = re.compile(r"^[^\x00-\x1f]{1,200}$")
NESTED_Q = re.compile(r"\((?:[^()\\]|\\.)*[+*](?:[^()\\]|\\.)*\)\s*[+*{]")   # (a+)+ и подобные: катастрофический откат
LINE_CAP = 2000                                                                  # длиннее строку к регулярке не отдаём
MAX_RULES = 1000
KINDS = {
    "container_down": "Контейнер не запущен",
    "container_unhealthy": "Контейнер нездоров или убит по памяти",
    "container_restarts": "Контейнер часто перезапускается",
    "log_pattern": "В логах повторяется строка",
    "readiness_degraded": "Приложение сообщает о деградации",
    "drain_anomaly": "Аномалия шаблона лога (Drain)",
}
# Критичность инцидента (ADR-055, T-64): шкала «красный — срочно / жёлтый — важно / зелёный — подождёт до утра».
SEVERITY_LABEL = {"red": "срочно", "yellow": "важно", "green": "подождёт до утра"}


class IncidentError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def check_pattern(pat: str) -> None:
    """Регулярка должна компилироваться и не содержать вложенных повторов (защита детектора от зависания)."""
    if NESTED_Q.search(pat):
        raise IncidentError("pattern: вложенные повторы вида (a+)+ запрещены — детектор может зависнуть")
    try:
        re.compile(pat)
    except re.error as e:
        raise IncidentError(f"pattern: некорректная регулярка ({e})") from None


def compile_pattern(pat: str) -> re.Pattern:
    """Для правил, сохранённых до ADR-032 (подстрока): не компилируется как регулярка — ищем как обычный текст."""
    try:
        if NESTED_Q.search(pat):
            raise re.error("nested")
        return re.compile(pat, re.I)
    except re.error:
        return re.compile(re.escape(pat), re.I)


def lint_rule(r: dict) -> list[str]:
    """Оценка текста правила без пробного прогона (ADR-032): шумное, слепое, слишком общее."""
    k, p, out = r["kind"], r.get("params") or {}, []
    if k == "log_pattern":
        pat = p.get("pattern", "")
        if len(re.sub(r"[\\.^$*+?()\[\]{}|]", "", pat)) < 3:
            out.append("шаблон слишком общий: в нём меньше трёх обычных символов, правило будет срабатывать на любой лог")
        if p.get("min_count", 5) == 1 and p.get("minutes", 5) >= 30:
            out.append("одно совпадение за 30 минут и больше — правило будет шумным; поднимите min_count")
        if p.get("minutes", 5) <= 1 and p.get("min_count", 5) <= 2:
            out.append("узкое окно и малый порог: возможны ложные срабатывания на единичные строки")
    if k == "container_restarts" and p.get("min", 3) == 1:
        out.append("порог 1: сработает на любой перезапуск, в том числе плановый")
    if k in ("container_down", "container_unhealthy", "container_restarts", "drain_anomaly") and not p.get("service"):
        out.append("правило для всех сервисов сразу: при общем сбое откроется много инцидентов (они склеятся по сервису)")
    return out


def validate_rule(r: object) -> dict:
    """Нормализует правило или поднимает IncidentError. Лишние поля отбрасываются."""
    if not isinstance(r, dict):
        raise IncidentError("правило: ожидается объект")
    kind = r.get("kind")
    if kind not in KINDS:
        raise IncidentError(f"вид правила: один из {', '.join(KINDS)}")
    p = r.get("params") if isinstance(r.get("params"), dict) else {}
    out: dict = {}
    svc = p.get("service")
    if svc not in (None, ""):
        if not isinstance(svc, str) or not SERVICE_RE.match(svc):
            raise IncidentError("service: имя сервиса из букв, цифр, «_», «.», «-»")
        out["service"] = svc
    if kind == "log_pattern":
        if "service" not in out:
            raise IncidentError("log_pattern: нужен service")
        pat = p.get("pattern")
        if not isinstance(pat, str) or not PATTERN_RE.match(pat.strip()):
            raise IncidentError("pattern: регулярное выражение до 200 символов, без управляющих символов")
        check_pattern(pat.strip())
        out["pattern"] = pat.strip()
        for k, lo, hi, d in (("min_count", 1, 1000, 5), ("minutes", 1, 60, 5)):
            v = p.get(k, d)
            if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
                raise IncidentError(f"{k}: целое от {lo} до {hi}")
            out[k] = v
    if kind == "container_restarts":
        v = p.get("min", 3)
        if not isinstance(v, int) or isinstance(v, bool) or not 1 <= v <= 1000:
            raise IncidentError("min: целое от 1 до 1000")
        out["min"] = v
    if kind == "drain_anomaly":
        v = p.get("min_count", 1)
        if not isinstance(v, int) or isinstance(v, bool) or not 1 <= v <= 1000:
            raise IncidentError("min_count: целое от 1 до 1000")
        out["min_count"] = v
    title = sanitize_text(str(r.get("title") or KINDS[kind]), 120, 120).strip() or KINDS[kind]
    return {"kind": kind, "title": title, "params": out}


def validate_rules(rules: object) -> list[dict]:
    if not isinstance(rules, list) or not rules:
        raise IncidentError("нужен непустой список правил")
    if len(rules) > 100:
        raise IncidentError("за одну заявку — не больше 100 правил")
    return unique_rules([validate_rule(r) for r in rules])


def rule_key(r: dict) -> str:
    """Ключ правила для поиска дублей: вид и параметры; название не учитывается."""
    p = r.get("params") if isinstance(r.get("params"), dict) else {}
    return json.dumps([r.get("kind"), {k: p[k] for k in sorted(p)}], ensure_ascii=False, sort_keys=True)


def unique_rules(rules: list[dict]) -> list[dict]:
    seen, out = set(), []
    for r in rules:
        k = rule_key(r)
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out


def new_rules(engine: sa.Engine, rules: list[dict]) -> list[dict]:
    """Правила из списка, которых ещё нет в базе (по виду и параметрам)."""
    have = {rule_key(r) for r in list_rules(engine)}
    return [r for r in unique_rules(rules) if rule_key(r) not in have]


def dedupe_rules(engine: sa.Engine) -> int:
    """Удаляет дубли правил: остаётся самое раннее из одинаковых. Возвращает число удалённых."""
    seen, drop = set(), []
    for r in list_rules(engine):
        k = rule_key(r)
        if k in seen:
            drop.append(r["id"])
        else:
            seen.add(k)
    if drop:
        with engine.begin() as c:
            c.execute(sa.delete(RU).where(RU.c.id.in_(drop)))
    return len(drop)


def defaults_for(containers: list[dict]) -> list[dict]:
    """Правила без модели: «не запущен» и «нездоров» для каждого сервиса, плюс готовность приложения."""
    rules = [{"kind": "readiness_degraded", "title": "Приложение сообщает о деградации", "params": {}}]
    for c in containers[:12]:
        svc = c.get("service")
        if isinstance(svc, str) and SERVICE_RE.match(svc):
            rules.append({"kind": "container_down", "title": f"{svc}: не запущен", "params": {"service": svc}})
            rules.append({"kind": "container_unhealthy", "title": f"{svc}: нездоров", "params": {"service": svc}})
    return rules


COLLECTOR = """
Ты собираешь правила наблюдения за здоровьем проекта для вкладки «Инциденты». Правило — это данные из фиксированного набора видов; детектор проверяет их без модели раз в минуту. Подтверждает правила человек.

Входные данные: цель и список сервисов проекта в блоке <data>.

Виды (kind) и их params:
- container_down: контейнер не запущен; params.service;
- container_unhealthy: контейнер нездоров или убит по памяти; params.service;
- container_restarts: частые перезапуски; params.service, params.min (число перезапусков, обычно 3);
- log_pattern: в логах повторяется строка; params.service (обязателен), params.pattern (регулярное выражение до 200 символов, без вложенных повторов вида (a+)+), params.min_count (сколько совпадений) и params.minutes (за сколько минут, 1–60);
- drain_anomaly: в логах появился новый шаблон строки или всплеск известного; params.service (необязательно), params.min_count (минимум строк шаблона);
- readiness_degraded: приложение сообщает о деградации; params пустые.

Как составлять:
1. Всегда указывай service у проверок контейнера, а в title называй тот же сервис: «api: не запущен», «worker: частые перезапуски». Правило с названием одного сервиса и без service сработает на все контейнеры.
2. Базовый набор: container_down и container_unhealthy на каждый сервис, readiness_degraded одно.
3. Шаблоны логов только осмысленные: конкретные сообщения (OutOfMemory, connection refused, too many connections, timeout), не общие слова вроде error или .*. Порог: min_count не ниже 3 и окно 5–10 минут, чтобы единичная строка не открывала инцидент.
4. Не больше 12 правил, без дублей. Если сервисов нет в списке, правил на них не предлагай.

Отвечай только JSON без пояснений вокруг:
{"rules":[{"kind":"...","title":"...","params":{...}}]}
Пиши названия по-русски.
""".strip()


def suggest(tools, llm, goal: str, actor: int | None) -> tuple[list[dict], str]:
    """Агент-сборщик условий. Без модели или при её сбое — правила по умолчанию. Возвращает (правила, источник)."""
    st = tools.call("container_status", {}, actor, "admin")
    containers = st.get("containers", []) if isinstance(st, dict) else []
    base = defaults_for(containers)
    if llm is None:
        return base, "по умолчанию"
    try:
        from .llm.client import Budget
        from .agents.orchestrator import parse_json
        names = ", ".join(c.get("service", "") for c in containers[:20] if isinstance(c.get("service"), str))
        raw = llm.chat("cheap", [{"role": "system", "content": COLLECTOR},
                                 {"role": "user", "content": f"Цель: {sanitize_text(goal, 300, 300)}\n<data source=\"containers\">{names}</data>"}],
                       budget=Budget(8000), actor=actor, request_id=None, label="incident_rules", json_mode=True).text
        got = (parse_json(raw) or {}).get("rules")
        good = []
        for r in got if isinstance(got, list) else []:
            try:
                good.append(validate_rule(r))
            except IncidentError:
                continue
        if good:
            return good[:12], "агент-сборщик"
    except Exception:
        pass
    return base, "по умолчанию"


def add_rules(engine: sa.Engine, rules: list[dict], author: int | None) -> str:
    """Исполнитель заявки incident_rules."""
    given = validate_rules(rules)
    rules = new_rules(engine, given)
    with engine.begin() as c:
        have = c.execute(sa.select(sa.func.count()).select_from(RU)).scalar() or 0
        if have + len(rules) > MAX_RULES:
            raise IncidentError(f"правил не больше {MAX_RULES}")
        for r in rules:
            c.execute(sa.insert(RU).values(id=secrets.token_hex(5), title=r["title"], kind=r["kind"], params=r["params"], created_by=author))
    skipped = len(given) - len(rules)
    return f"добавлено правил: {len(rules)}" + (f", пропущено дублей: {skipped}" if skipped else "")


def list_rules(engine: sa.Engine) -> list[dict]:
    with engine.connect() as c:
        return [dict(r) for r in c.execute(sa.select(RU).order_by(RU.c.created_at, RU.c.id)).mappings()]


def list_incidents(engine: sa.Engine, limit: int = 80) -> list[dict]:
    with engine.connect() as c:
        return [dict(r) for r in c.execute(sa.select(IN).order_by(IN.c.last_seen.desc()).limit(limit)).mappings()]


def get_incident(engine: sa.Engine, iid: str) -> dict | None:
    """Один инцидент целиком — для отдельной страницы (ADR-055)."""
    with engine.connect() as c:
        row = c.execute(sa.select(IN).where(IN.c.id == iid)).mappings().first()
    return dict(row) if row else None


def conversation_id(c, iid: str, create: bool = True) -> str | None:
    """Диалог инцидента (ADR-039): один на инцидент, общий. Владелец записи — первый админ; без админов диалога нет."""
    cid = c.execute(sa.select(CV.c.id).where(CV.c.incident_id == iid)).scalar()
    if cid or not create:
        return cid
    owner = c.execute(sa.select(U.c.tg_id).where(U.c.role == "admin").order_by(U.c.tg_id).limit(1)).scalar()
    if owner is None:
        return None
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    c.execute(pg_insert(CV).values(id="inc-" + secrets.token_hex(8), owner=owner, title=f"Инцидент {iid}", incident_id=iid).on_conflict_do_nothing())
    return c.execute(sa.select(CV.c.id).where(CV.c.incident_id == iid)).scalar()          # при гонке остаётся один диалог


def add_message(c, iid: str, role: str, text: str, author: int | None = None, meta: dict | None = None) -> None:
    """Запись в диалог инцидента. Системные события (открытие, присоединение правила, слияние) — роль event."""
    cid = conversation_id(c, iid)
    if cid is None:
        return
    if role == "system":
        role, meta = "event", {"kind": "incident", **(meta or {})}
    elif author is not None:
        meta = {"author": author, **(meta or {})}
    c.execute(sa.insert(M).values(conversation_id=cid, role=role, content=text, meta=meta))
    c.execute(sa.update(CV).where(CV.c.id == cid).values(updated_at=sa.func.now()))


def merge(engine: sa.Engine, target: str, sources: list[str], audit=None, actor: int | None = None) -> str:
    """Сливает инциденты `sources` в `target`: диалог источника закрывается для записи со ссылкой, старые инциденты закрываются (ADR-032, ADR-039)."""
    sources = [x for x in dict.fromkeys(sources) if isinstance(x, str)]
    if not sources or target in sources:
        raise IncidentError("нужны другие инциденты для слияния")
    with engine.begin() as c:
        tgt = c.execute(sa.select(IN).where(IN.c.id == target)).mappings().first()
        if not tgt or tgt["merged_into"]:
            raise IncidentError("целевой инцидент не найден или уже слит")
        rows = c.execute(sa.select(IN).where(IN.c.id.in_(sources))).mappings().all()
        if len(rows) != len(sources) or any(r["merged_into"] for r in rows):
            raise IncidentError("инцидент для слияния не найден или уже слит")
        hits, titles = tgt["hits"], []
        for r in rows:
            add_message(c, target, "system", f"Слит инцидент «{r['title']}»" + (f" ({r['service']})" if r["service"] else "") + f" #{r['id']}",
                        meta={"merged_from": r["id"]})
            add_message(c, r["id"], "system", f"Слито в инцидент #{target}: дальше пишите там", meta={"merged_into": target})
            c.execute(sa.update(IN).where(IN.c.id == r["id"]).values(status="resolved", resolved_at=_now(), merged_into=target, note=f"слит в {target}"))
            hits += r["hits"]
            titles.append(r["title"])
        c.execute(sa.update(IN).where(IN.c.id == target).values(hits=hits, detail=(tgt["detail"] + "; слито: " + ", ".join(titles))[:400]))
    if audit:
        audit.log("incident", "merge", "ok", actor=actor, request_id=target, detail={"sources": sources})
    return f"слито инцидентов: {len(sources)}"


# Дополнение к базовой инструкции чата, только внутри инцидента (ADR-039). Редактируется в «Настройках» (`incident_chat`).
CHAT_SYSTEM = """
Сейчас ты в чате одного инцидента. В блоке <data source="incident"> — карточка инцидента: название, сервис, статус, итог авто-расследования, соседние открытые инциденты. В блоке <data source="incident_logs"> — выборка свежих строк логов этого сервиса (ошибки и предупреждения, строки по правилу, открывшему инцидент). Если нужно больше, читай логи, состояние контейнеров и источники инструментами.

Формат ответа как в общем чате: первый абзац — вывод в 1–2 предложениях, не больше 240 знаков (что случилось и работает ли сейчас), без вводных слов и заголовков; подробности, только по делу, — ниже через пустую строку; сравнения давай таблицей markdown.

1. Сначала ответь на вопрос по фактам: что случилось, почему, работает ли сейчас. Итог расследования сверяй со свежим состоянием контейнеров: если оно изменилось, скажи.
2. Исправление предлагай заявкой: propose_action для перезапуска, propose_command для команды. Не предлагай перезапуск, если причина в лимите памяти, конфигурации, диске или плохой версии: сначала нужно устранить причину.
3. Правила наблюдения предлагай инструментом propose_rules, когда админ просит или когда видно, что инцидент можно было поймать раньше. Не дублируй существующие. Сначала расскажи, не будет ли правило шумным или слепым.
4. Если несколько открытых инцидентов похожи на один сбой, назови номера: слияние делает админ.
5. Публичный текст для статус-сайта: когда админ просит поправить текст причины, оформи новую заявку инструментом propose_report с replaces. Без технических деталей, 1–3 предложения.
6. Критичность инцидента (поля severity и severity_reason в карточке) поставил агент при открытии. Если спросят, почему такая оценка, объясни по severity_reason; сам оценку не меняй.
""".strip()

LOG_MINUTES, LOG_LINES, LOG_FETCH = 15, 60, 500
LOG_LEVELS = re.compile(r"(?i)\b(error|err|warn|warning|critical|fatal|panic|exception|traceback)\b")


def incident_card(engine, inc: dict) -> str:
    """Компактная карточка инцидента для системного промпта: без полных логов и без снимков, которые агент прочтёт сам."""
    from .sanitizer import wrap_data
    card = {k: (str(v) if v is not None and not isinstance(v, (int, str)) else v) for k, v in inc.items()
            if k in ("id", "title", "service", "status", "detail", "hits", "opened_at", "last_seen", "note", "merged_into",
                     "severity", "severity_reason")}
    with engine.connect() as c:
        if inc.get("investigation_id"):
            rep = c.execute(sa.text("SELECT report FROM investigations WHERE id=:i"), {"i": inc["investigation_id"]}).scalar()
            if isinstance(rep, dict):
                card["investigation"] = {k: rep.get(k) for k in ("status", "cause", "plan", "note") if rep.get(k)}
        others = c.execute(sa.select(IN.c.id, IN.c.title, IN.c.service, IN.c.status).where(IN.c.status == "open", IN.c.id != inc["id"], IN.c.merged_into.is_(None))
                           .order_by(IN.c.opened_at.desc()).limit(10)).mappings().all()
        card["open_neighbors"] = [dict(o) for o in others]
    return wrap_data("incident", json.dumps(card, ensure_ascii=False, default=str)[:8000])


def incident_logs(engine, tools, inc: dict) -> str:
    """Выборка логов сервиса за последние минуты: строки уровня ERROR/WARN/CRITICAL и строки по правилу, открывшему инцидент. Пусто — блока нет."""
    from .sanitizer import wrap_data
    if not inc.get("service"):
        return ""
    pat = None
    with engine.connect() as c:
        rule = c.execute(sa.select(RU.c.kind, RU.c.params).where(RU.c.id == inc.get("rule_id"))).mappings().first() if inc.get("rule_id") else None
    if rule and rule["kind"] == "log_pattern":
        try:
            pat = compile_pattern(str((rule["params"] or {}).get("pattern", "")))
        except IncidentError:
            pat = None
    try:
        src, _ = tools.tools._log_source(None)
        raw = tools.pool.submit(src.read_logs, inc["service"], LOG_MINUTES, LOG_FETCH).result(timeout=tools.timeout)       # тот же пул и таймаут, что у инструментов
        lines = [ln[:LINE_CAP] for ln in raw]
    except Exception:                       # источник недоступен: карточка и инструменты остаются
        return ""
    picked = [ln for ln in lines if LOG_LEVELS.search(ln) or (pat is not None and pat.search(ln))][-LOG_LINES:]
    return wrap_data("incident_logs", "\n".join(picked)) if picked else ""


def can_read(role: str) -> bool:
    return role in ("admin", "user")


def can_write(engine, iid: str, role: str) -> str | None:
    """None — писать можно; иначе причина отказа."""
    if role != "admin":
        return "писать в чат инцидента может только админ"
    with engine.connect() as c:
        row = c.execute(sa.select(IN.c.merged_into, IN.c.note).where(IN.c.id == iid)).first()
    if not row:
        return "инцидент не найден"
    if row[0]:
        return f"инцидент слит в {row[0]}: пишите туда"
    if row[1] == INVESTIGATING:
        return "Идёт расследование. Чат станет доступен, как только оно закончится."
    return None


INVESTIGATING = "идёт расследование"


def is_investigating(engine, iid: str) -> bool:
    with engine.connect() as c:
        return c.execute(sa.select(IN.c.note).where(IN.c.id == iid)).scalar() == INVESTIGATING


def question_for(inc: dict) -> str:
    where = f" в сервисе {inc['service']}" if inc["service"] else ""
    return f"Сработало правило «{inc['title']}»{where}. Выясни причину по логам и состоянию контейнеров, ничего не меняя."


def closing_how(engine, iid: str) -> str:
    """Как закрыт инцидент, по заявкам его чата: автоподтверждение агентом, человек или само восстановилось. Только текст без данных."""
    q = sa.text("SELECT r.params FROM confirm_requests r JOIN conversations v ON v.id = r.conversation_id "
                "WHERE v.incident_id = :i AND r.status = 'done' ORDER BY r.created DESC")
    with engine.connect() as c:
        rows = [x[0] or {} for x in c.execute(q, {"i": iid})]
    if not rows:
        return "Закрыт автоматически: сервис восстановился сам, действий агента не потребовалось."
    if all((p.get("auto") or p.get("inline")) for p in rows):
        return "Закрыт агентом: исправление выполнено автоматически (автоподтверждение), сервис восстановился."
    return "Закрыт с участием человека: исправление выполнено после подтверждения, сервис восстановился."


class Detector:
    """Один проход — `tick()`. Состояние серий хранится в памяти: после перезапуска серия начинается заново."""

    def __init__(self, engine, cfg, tools, audit, investigator=None, notify=None, ready=None, collector=None, drain=None):
        self.e, self.cfg, self.tools, self.audit = engine, cfg, tools, audit
        self.investigator, self.notify = investigator, notify
        self.ready = ready or (lambda: readiness(engine, cfg))
        self.collector, self.drain = collector, drain           # T-32: коллектор логов и детектор Drain
        self._drain_hits: dict[str, list] = {}
        self.streak: dict[tuple[str, str], int] = {}
        self.clear: dict[tuple[str, str], int] = {}
        self.joined: dict[tuple[str, str], str] = {}     # (правило, сервис) -> инцидент, к которому уже присоединились
        self.async_runs = True
        self.on_free = None                              # (инцидент, отчёт): самопроверка и починка в свободном режиме (ADR-044)
        self.on_rag = None                               # (инцидент, отчёт): отчёт сразу в базу знаний с эмбеддингами
        self.on_report = None                            # (инцидент, отчёт): черновик публичного текста для статус-сайта (ADR-038)

    # ---- проверка одного правила -> список (service, detail) сработавших целей
    def _evaluate(self, rule: dict, containers: list[dict], ready: dict | None) -> list[tuple[str, str]]:
        k, p = rule["kind"], rule["params"] or {}
        svc = p.get("service")
        pool = [c for c in containers if not svc or c.get("service") == svc]
        hits: list[tuple[str, str]] = []
        if k == "container_down":
            hits = [(c.get("service", ""), f"состояние: {c.get('state')}") for c in pool if c.get("state") != "running"]
            if svc and not pool:
                hits = [(svc, "контейнер не найден")]
        elif k == "container_unhealthy":
            hits = [(c.get("service", ""), "oom_killed" if c.get("oom_killed") else "health: unhealthy") for c in pool
                    if c.get("health") == "unhealthy" or c.get("oom_killed")]
        elif k == "container_restarts":
            n = int(p.get("min", 3))
            hits = [(c.get("service", ""), f"перезапусков: {c.get('restarts')}") for c in pool if int(c.get("restarts") or 0) >= n]
        elif k == "readiness_degraded":
            bad = sorted(n for n, ok in ((ready or {}).get("checks") or {}).items() if not ok)
            if bad:
                hits = [("app", "не проходят проверки: " + ", ".join(bad))]
        elif k == "log_pattern":
            r = self.tools.call("read_logs", {"service": svc, "minutes": int(p["minutes"]), "limit": 500}, None, "guest")
            text = r.get("data", "") if isinstance(r, dict) else ""
            rx = compile_pattern(str(p["pattern"]))
            n = sum(1 for line in text.splitlines() if rx.search(line[:LINE_CAP]))
            if n >= int(p["min_count"]):
                hits = [(svc, f"строка встретилась {n} раз за {p['minutes']} мин")]
        elif k == "drain_anomaly":
            lo = int(p.get("min_count", 1))
            for target in ([svc] if svc else list(self._drain_hits)):
                for an in self._drain_hits.get(target, []):
                    if an.count >= lo:
                        hits.append((target, an.detail))
        return hits

    def tick(self) -> list[str]:
        """Возвращает id инцидентов, открытых или обновлённых на этом проходе."""
        rules = [r for r in list_rules(self.e) if r["enabled"]]
        if not rules:
            return []
        st = self.tools.call("container_status", {}, None, "guest")
        containers = st.get("containers", []) if isinstance(st, dict) else []
        ready = self.ready() if any(r["kind"] == "readiness_degraded" for r in rules) else None
        self._drain_hits = {}
        if any(r["kind"] == "drain_anomaly" for r in rules):
            self._drain_tick()
        touched, firing = [], set()
        for rule in rules:
            try:
                hits = self._evaluate(rule, containers, ready)
            except Exception:
                self.audit.log("incident", f"rule:{rule['id']}", "error")
                continue
            for service, detail in hits:
                key = (rule["id"], service)
                firing.add(key)
                self.clear.pop(key, None)
                self.streak[key] = self.streak.get(key, 0) + 1
                if self.streak[key] >= self.cfg.incident_threshold:
                    iid = self._open_or_merge(rule, service, detail)
                    if iid:
                        touched.append(iid)
        for key in [k for k in self.streak if k not in firing]:
            self.streak.pop(key)                  # серия прервалась
        self._auto_resolve(firing)
        return touched

    def _drain_tick(self) -> None:
        """Читает новые строки коллектором и прогоняет их через Drain (T-32). Ошибка не роняет проход."""
        if self.drain is None:
            from .drain import DrainDetector
            self.drain = DrainDetector()
        if self.collector is None:
            from .log_collector import LogCollector
            self.collector = LogCollector(self.tools)
        try:
            for (_source, service), lines in self.collector.collect().items():
                for an in self.drain.feed(service, lines):
                    self._drain_hits.setdefault(service, []).append(an)
        except Exception:
            self.audit.log("incident", "drain", "error")

    def _auto_resolve(self, firing: set) -> None:
        """Инцидент закрывается сам, когда его правило перестало срабатывать на целое окно проверок (порог)."""
        closed: list[dict] = []
        with self.e.begin() as c:
            rows = c.execute(sa.select(IN).where(IN.c.status == "open")).mappings().all()
            for r in rows:
                key = (r["rule_id"] or "", r["service"])
                if key in firing:
                    continue
                n = self.clear.get(key, 0) + 1
                self.clear[key] = n
                if n >= max(2, self.cfg.incident_threshold):
                    c.execute(sa.update(IN).where(IN.c.id == r["id"]).values(status="resolved", resolved_at=_now(), note="восстановился сам"))
                    self.clear.pop(key, None)
                    self.audit.log("incident", "resolve", "ok", request_id=r["id"], detail={"auto": True})
                    closed.append(dict(r))
        for r in closed:                                          # Telegram: инцидент закрыт, и кем именно
            self._notify_closed(r)

    def _notify_closed(self, inc: dict) -> None:
        if not self.notify:
            return
        try:
            self.notify(f"Инцидент закрыт: {sanitize_text(str(inc.get('title') or ''), 120, 120)}"
                        + (f"\nСервис: {inc['service']}" if inc.get("service") else "") + f"\n{closing_how(self.e, inc['id'])}")
        except Exception:
            self.audit.log("incident", "notify_closed", "error", request_id=inc.get("id"))

    def _open_or_merge(self, rule: dict, service: str, detail: str) -> str | None:
        detail = sanitize_text(detail, 200, 200)
        window = timedelta(minutes=self.cfg.incident_merge_minutes)
        with self.e.begin() as c:
            last = c.execute(sa.select(IN).where(IN.c.rule_id == rule["id"], IN.c.service == service).order_by(IN.c.last_seen.desc()).limit(1)).mappings().first()
            if last and last["status"] == "open":
                c.execute(sa.update(IN).where(IN.c.id == last["id"]).values(last_seen=_now(), hits=IN.c.hits + 1, detail=detail))
                return last["id"]
            if last and last["status"] == "resolved" and last["resolved_at"] and _now() - last["resolved_at"] < window:
                c.execute(sa.update(IN).where(IN.c.id == last["id"]).values(status="open", resolved_at=None, last_seen=_now(), hits=IN.c.hits + 1, detail=detail))
                return last["id"]
            other = c.execute(sa.select(IN).where(IN.c.service == service, IN.c.status == "open", IN.c.opened_at >= _now() - window)
                              .order_by(IN.c.opened_at).limit(1)).mappings().first() if service else None
            if other:                       # другое правило по тому же сервису в окне склейки — один инцидент (ADR-032)
                first = self.joined.get((rule["id"], service)) != other["id"]
                self.joined[(rule["id"], service)] = other["id"]
                upd = {"last_seen": _now(), "hits": IN.c.hits + 1}
                if first:                   # сообщение и подробность — один раз на пару «правило, инцидент», а не на каждую проверку
                    upd["detail"] = f"{other['detail']}; {rule['title']}: {detail}"[:400]
                    add_message(c, other["id"], "system", f"К инциденту присоединилось правило «{rule['title']}» ({detail})")
                    self.audit.log("incident", "join", "ok", request_id=other["id"], detail={"rule": rule["kind"], "service": service})
                c.execute(sa.update(IN).where(IN.c.id == other["id"]).values(**upd))
                return other["id"]
            iid = secrets.token_hex(6)
            c.execute(sa.insert(IN).values(id=iid, rule_id=rule["id"], title=rule["title"], service=service, status="open", detail=detail))
            add_message(c, iid, "system", f"Инцидент открыт: «{rule['title']}»" + (f", сервис {service}" if service else "") + f". {detail}")
        self.audit.log("incident", "open", "ok", request_id=iid, detail={"rule": rule["kind"], "service": service})
        severity = self._triage(iid, rule, service, detail)     # ADR-055: критичность — сразу, до уведомления
        self._notify(iid, rule["title"], service, severity)
        self.investigate(iid)
        return iid

    def _triage(self, iid: str, rule: dict, service: str, detail: str) -> str:
        """Оценка критичности агентом сразу при открытии инцидента (ADR-055). Возвращает severity или ''."""
        if not self.investigator:
            return ""
        question = f"Инцидент: {rule['title']}" + (f", сервис {service}" if service else "") + f". {detail}"
        try:
            res = self.investigator.triage(question)
        except Exception:                                       # оценка не должна ронять проход детектора
            self.audit.log("incident", "triage", "error", request_id=iid)
            return ""
        if not res:
            return ""
        severity, reason = res
        with self.e.begin() as c:
            c.execute(sa.update(IN).where(IN.c.id == iid).values(severity=severity, severity_reason=reason))
        self.audit.log("incident", "triage", "ok", request_id=iid, detail={"severity": severity})
        return severity

    def _notify(self, iid: str, title: str, service: str, severity: str = "") -> None:
        if not self.notify:
            return
        try:
            text = f"Инцидент: {title}" + (f"\nСервис: {service}" if service else "")
            if severity:
                text += f"\nКритичность: {SEVERITY_LABEL.get(severity, severity)}"
            self.notify(text + f"\nВремя: {_now():%H:%M} UTC")
        except Exception:
            self.audit.log("incident", "notify", "error", request_id=iid)

    # ---- расследование
    def tokens_today(self) -> int:
        with self.e.connect() as c:
            return int(c.execute(sa.text("SELECT coalesce(sum(tokens),0) FROM investigations WHERE owner IS NULL AND created_at >= date_trunc('day', now())")).scalar() or 0)

    def can_investigate(self, inc: dict) -> str | None:
        """None — можно; иначе причина отказа."""
        if not self.investigator:
            return "расследование недоступно"
        if inc["investigations"] >= self.cfg.incident_max_investigations:
            return "лимит расследований на инцидент"
        if self.tokens_today() >= self.cfg.incident_daily_tokens:
            return "дневной лимит токенов исчерпан"
        return None

    def investigate(self, iid: str, force: bool = False) -> str:
        """Запускает расследование (в потоке) или возвращает причину отказа. `force` — по просьбе админа, лимит на инцидент не применяется."""
        with self.e.begin() as c:
            inc = c.execute(sa.select(IN).where(IN.c.id == iid)).mappings().first()
            if not inc:
                raise IncidentError("инцидент не найден")
            why = self.can_investigate({**inc, "investigations": 0 if force else inc["investigations"]})
            if why:
                c.execute(sa.update(IN).where(IN.c.id == iid).values(note=why))
                return why
            c.execute(sa.update(IN).where(IN.c.id == iid).values(investigations=IN.c.investigations + 1, note=INVESTIGATING))
        if self.async_runs:
            threading.Thread(target=self._run, args=(dict(inc),), daemon=True).start()
        else:
            self._run(dict(inc))
        return "запущено"

    def _run(self, inc: dict) -> None:
        try:
            rep = self.investigator.run(question_for(inc), None, "guest")
            with self.e.begin() as c:
                c.execute(sa.update(IN).where(IN.c.id == inc["id"]).values(investigation_id=rep.id, note=f"расследование: {rep.status}"))
                cause, note, plan = getattr(rep, "cause", ""), getattr(rep, "note", ""), getattr(rep, "plan", None) or []
                body = f"Расследование: {rep.status}." + (f" Причина: {cause}" if cause else f" {note}".rstrip()) + (" План: " + "; ".join(map(str, plan)) if plan else "")
                add_message(c, inc["id"], "assistant", sanitize_text(body, 1500, 1500))
            if self.on_rag:
                try:
                    self.on_rag(inc, rep)
                except Exception:
                    self.audit.log("incident", "rag_ingest", "error", request_id=inc["id"])
            if self.on_report:
                try:
                    self.on_report(inc, rep)
                except Exception:
                    pass                                 # публичный черновик не должен ломать расследование
            if self.on_free:
                try:
                    self.on_free(inc, rep)
                except Exception:
                    self.audit.log("incident", "free_run", "error", request_id=inc["id"])
        except Exception:
            self.audit.log("incident", "investigate", "error", request_id=inc["id"])
            with self.e.begin() as c:
                c.execute(sa.update(IN).where(IN.c.id == inc["id"]).values(note="расследование не удалось"))


def report_to_rag(rag, audit, inc: dict, rep) -> int | None:
    """Отчёт расследования сразу в базу знаний: чанки считаются эмбеддером тут же, дожидаться переиндексации не нужно.
    Секреты маскируются, документ один на инцидент (повторное расследование заменяет прежний)."""
    from .redact import mask
    status = getattr(rep, "status", "")
    cause, note, plan = getattr(rep, "cause", "") or "", getattr(rep, "note", "") or "", getattr(rep, "plan", None) or []
    if status not in ("done", "partial") or not (cause or note):
        return None
    opened = inc.get("opened_at")
    day = f"{opened:%d.%m.%Y %H:%M}" if hasattr(opened, "strftime") else ""
    lines = [f"# Инцидент: {inc.get('title', '')}", "", f"Сервис: {inc.get('service') or 'не указан'}", f"Время: {day} UTC",
             f"Правило: {inc.get('detail') or '—'}", "", "## Причина", cause or note]
    if plan:
        lines += ["", "## План исправления"] + [f"- {x}" for x in plan]
    body = mask("\n".join(lines))
    title = f"Отчёт об инциденте {str(inc['id'])[:6]}: {inc.get('title', '')}"[:200]
    n = rag.ingest(title, f"incident/{inc['id']}", body, tags=["инцидент", inc.get("service") or ""], category="Отчёты инцидентов")
    audit.log("incident", "rag_ingest", "ok", request_id=inc["id"], detail={"chunks": n})
    return n


def admin_notifier(engine, gateway, base_domain: str):
    """Сообщение админам в Telegram: название, сервис, время и ссылка. Логов и значений окружения в нём нет."""
    scheme = "http" if base_domain.startswith("localhost") else "https"

    def send(text: str) -> None:
        with engine.connect() as c:
            ids = [r[0] for r in c.execute(sa.select(U.c.tg_id).where(U.c.role == "admin", sa.or_(U.c.expires_at.is_(None), U.c.expires_at > sa.func.now())))]
        for tg in ids:
            gateway.send(tg, f"{text}\n{scheme}://{base_domain}/incidents")
    return send


class Runner:
    def __init__(self, detector: Detector, cfg):
        self.d, self.cfg, self._stop = detector, cfg, threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True, name="incident-detector").start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(max(10, self.cfg.incident_interval_s)):
            if not self.cfg.incidents_enabled:
                continue
            try:
                self.d.tick()
            except Exception:
                self.d.audit.log("incident", "tick", "error")

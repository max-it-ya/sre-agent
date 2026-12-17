"""Два агента: «следователь» собирает наблюдения и строит до трёх гипотез, «проверяющий» критикует их и ищет противоречия.
Обмен идёт через файл investigation.md; оркестратор — код, а не модель: он ведёт шаги, лимиты и вызовы инструментов.

Данные из логов, RAG и инструментов приходят только в блоках <data>, системный промпт запрещает их исполнять.
Действия агенты лишь предлагают (propose_action → заявка на подтверждение)."""
from __future__ import annotations

import json
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import sqlalchemy as sa

from ..audit import Audit
from ..config import Settings
from ..db import investigations as I
from ..llm.client import Budget, LLMError
from .. import instructions as instr
from ..sanitizer import SYSTEM_RULES, sanitize_text

INVESTIGATOR = """
Ты «следователь» дежурного SRE-агента: ты ищешь причину сбоя в проекте по фактам и строишь до трёх гипотез. Ты ничего не меняешь: исправление предлагаешь, а выполняют его люди после подтверждения.

Входные данные: вопрос или описание инцидента, сводка наблюдений и сырые данные (состояние контейнеров, логи) в блоках <data>. Состояние контейнера: service, state, status, exit_code, restarts, oom_killed, health.

Как рассуждать:
1. Отделяй симптом от причины. «api не запущен» — симптом; причина — то, что его остановило.
2. Строй временную линию: что случилось первым, что последствием. Сбой зависимости (БД, очередь, поиск) часто выглядит как ошибки у сервисов, которые на неё опираются; ищи общую первую причину, а не перечисляй следствия.
3. Читай коды: exit_code 137 вместе с oom_killed=true — убит по памяти; 137 без oom_killed — убит снаружи; 143 — штатная остановка; 139 — крах процесса; 1 и 2 — ошибка приложения или конфигурации; частые restarts — цикл перезапусков; health=unhealthy при running — процесс жив, проверка не проходит.
4. Если логов нет или они обрываются на штатных строках, это тоже факт: так выглядят внешние причины (убит по памяти, остановлен вручную, остановлен хостом). Не придумывай ошибку, которой нет в данных.
5. Гипотезы должны быть разными по существу (разные причины), упорядочены по убыванию уверенности. Уверенность честная: 0.8 и выше только когда факты прямо подтверждают и альтернатив нет; при недостатке данных ставь ниже и в evidence укажи, чего не хватает.

Для каждой гипотезы:
- title: короткое название причины;
- cause: причина одним-двумя предложениями;
- evidence: до 5 фактов из данных (сервис, код, время, строка лога), без пересказа догадок;
- fix: упорядоченные шаги исправления, каждый проверяемый и понятный дежурному; сначала проверка, потом изменение;
- restart_target: имя контейнера из данных, если перезапуск действительно может помочь (временный сбой, зависание). Если причина в лимите памяти, конфигурации, заполненном диске или плохой версии, перезапуск не поможет: ставь null и опиши нужное действие в fix;
- rag_query: короткий запрос к регламентам и ранбукам по-русски; ссылок на документы не выдумывай, их подберёт система.

Не выдумывай факты и не предлагай шаги, которые нельзя связать с данными. Отвечай только JSON без пояснений вокруг:
{"hypotheses":[{"id":1,"title":"...","cause":"...","evidence":["..."],"confidence":0.0,"fix":["шаг"],"restart_target":"имя контейнера или null","rag_query":"..."}]}
Пиши по-русски.
""".strip()

VERIFIER = """
Ты «проверяющий»: второй агент, который критикует гипотезы следователя. Твоя задача не согласиться, а найти, где гипотеза не держится. Ты ничего не меняешь и не предлагаешь действий.

Входные данные: наблюдения и гипотезы следователя; сырые данные, если они есть, в блоках <data>.

Для каждой гипотезы проверь:
1. Каждый пункт evidence: есть ли он в наблюдениях и данных дословно или по смыслу. Факт, которого нет в данных, — это противоречие.
2. Согласуется ли причина с кодами и состоянием: exit_code, oom_killed, restarts, health, порядок событий по времени. Следствие не может предшествовать причине.
3. Объясняет ли гипотеза все симптомы или только часть. Что она оставляет необъяснённым?
4. Есть ли более простое объяснение, которое следователь не рассмотрел.
5. Не противоречит ли fix самой причине (например, перезапуск при нехватке лимита памяти не поможет).

Вердикт:
- accept: факты подтверждают, противоречий нет;
- doubt: правдоподобно, но доказательства косвенные или чего-то не хватает; в note напиши, какие данные это снимут;
- reject: есть прямое противоречие данным.
Выбирай chosen_id — гипотезу, которую подтверждают данные и не опровергают противоречия. Если подходящей нет, верни null. Не повышай и не понижай вердикт ради согласия со следователем.

Отвечай только JSON без пояснений вокруг:
{"verdicts":[{"id":1,"verdict":"accept|doubt|reject","contradictions":["..."],"note":"..."}],"chosen_id":1}
Пиши по-русски.
""".strip()

SUMMARIZER = """
Ты помощник дежурного SRE. Сведи сырые данные (состояние контейнеров и логи в блоках <data>) в наблюдения для следователя.

Правила:
- До 12 пунктов, каждый — один проверяемый факт: какой сервис, что с ним, код или строка из лога, время, если оно есть.
- Начни с состояния: какие контейнеры не running, с каким exit_code, oom_killed, restarts, health.
- Затем логи: первая ошибка по времени, повторяющиеся сообщения (с числом повторов), обрыв лога на штатных строках.
- Явно отметь, чего нет: логи пусты, сервис не найден, источник недоступен. Это факт, а не повод гадать.
- Только факты. Причин, гипотез и советов не пиши: это делает следователь. Не выдумывай того, чего нет в данных.
Пиши по-русски, списком.
""".strip()

TRIAGE = """
Ты дежурный SRE. Оцени критичность инцидента по его карточке: насколько срочно им заниматься.

Шкала:
- red — срочно: сервис не работает или деградирует, страдают люди; чинить немедленно;
- yellow — важно: работает с перебоями или есть риск, что сломается; чинить в рабочее время;
- green — подождёт до утра: на работу людей не влияет, можно разобрать позже.

Опирайся только на факты карточки (правило, сервис, подробность, число срабатываний). Не выдумывай того, чего в карточке нет.
Отвечай только JSON без пояснений вокруг:
{"severity":"red|yellow|green","reason":"почему так — одним предложением по-русски"}
""".strip()


CONTEXT_CHARS = 100_000          # сколько символов наблюдений видит модель (ADR-032; было 16 000)


class StepLimit(Exception):
    pass


def parse_json(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        v = json.loads(m.group(0))
        return v if isinstance(v, dict) else None
    except ValueError:
        return None


@dataclass
class Report:
    id: str
    status: str                     # done | partial | failed
    cause: str = ""
    hypotheses: list[dict] = field(default_factory=list)
    verdicts: list[dict] = field(default_factory=list)
    chosen: dict | None = None
    plan: list[str] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)
    proposals: list[dict] = field(default_factory=list)
    observations: str = ""
    note: str = ""
    tokens: int = 0
    cost: float = 0.0
    time_to_first_hypothesis_s: float | None = None


class Investigation:
    def __init__(self, cfg: Settings, engine: sa.Engine, llm, tools, audit: Audit, work_dir: Path | None = None):
        self.cfg, self.e, self.llm, self.tools, self.audit = cfg, engine, llm, tools, audit
        self.dir = (work_dir or cfg.work_dir) / "investigations"

    # ---- investigation.md: каждый агент пишет только свой раздел
    def _md(self, rid: str, section: str, body: str) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        f = self.dir / f"{rid}.md"
        if not f.exists():
            f.write_text(f"# Расследование {rid}\n")
        with f.open("a") as fh:
            fh.write(f"\n## {section}\n\n{body.strip()}\n")

    def _ask(self, slot: str, system: str, user: str, budget: Budget, rid: str, actor: int | None, label: str, steps: list) -> str:
        if len(steps) >= self.cfg.max_investigation_steps:
            raise StepLimit(f"достигнут лимит шагов ({self.cfg.max_investigation_steps})")
        steps.append(label)
        return self.llm.chat(slot, [{"role": "system", "content": SYSTEM_RULES + " " + system}, {"role": "user", "content": user}],
                             budget=budget, actor=actor, request_id=rid, label=label, json_mode=slot == "strong").text

    def _tool(self, name: str, args: dict, steps: list, rid: str, actor: int | None, role: str) -> dict:
        if len(steps) >= self.cfg.max_investigation_steps:
            raise StepLimit(f"достигнут лимит шагов ({self.cfg.max_investigation_steps})")
        steps.append(name)
        return self.tools.call(name, args, actor, role, rid)

    def triage(self, question: str, actor: int | None = None) -> tuple[str, str] | None:
        """Быстрая оценка критичности инцидента дешёвой моделью (ADR-055): один короткий вызов без инструментов.
        Возвращает (severity, reason) или None, если модель недоступна или ответ неразборчив."""
        budget = Budget(self.cfg.max_investigation_tokens)
        try:
            raw = self.llm.chat("cheap", [{"role": "system", "content": SYSTEM_RULES + " " + TRIAGE},
                                          {"role": "user", "content": sanitize_text(question, 1000, 1000)}],
                                budget=budget, actor=actor, label="triage").text
        except LLMError:
            return None
        v = parse_json(raw) or {}
        sev = str(v.get("severity", "")).strip().lower()
        if sev not in ("red", "yellow", "green"):
            return None
        return sev, sanitize_text(str(v.get("reason", "")), 300, 300)

    def run(self, question: str, owner: int | None, role: str, conversation_id: str | None = None,
            on_step: Callable[[dict], None] = lambda e: None) -> Report:
        rid, t0, steps = secrets.token_hex(6), time.time(), []
        budget, rep = Budget(self.cfg.max_investigation_tokens), Report(id=secrets.token_hex(0) or rid, status="partial")
        rep.id = rid
        self._md(rid, "Вопрос", sanitize_text(question, 1000, 1000))

        def step(title: str, status: str = "run") -> None:
            on_step({"step": len(steps), "title": title, "status": status})
        try:
            # 1–2. наблюдения: состояние и логи «подозрительных» сервисов
            step("Смотрю состояние контейнеров")
            st = self._tool("container_status", {}, steps, rid, owner, role)
            containers = st.get("containers", []) if isinstance(st, dict) else []
            flagged = [c["service"] for c in containers if c.get("state") != "running" or c.get("restarts") or c.get("oom_killed") or c.get("health") == "unhealthy"]
            targets = (flagged or [c["service"] for c in containers])[:4]
            blocks = [f"Состояние: {json.dumps(containers, ensure_ascii=False)[:3000]}"]
            for svc in targets:
                step(f"Читаю логи {svc}")
                r = self._tool("read_logs", {"service": svc, "minutes": 30, "limit": 500}, steps, rid, owner, role)
                blocks.append(r.get("data") or f"{svc}: {r.get('error', 'нет данных')}")
            data = "\n\n".join(blocks)[:CONTEXT_CHARS]
            # 3. следователь: наблюдения (дешёвая модель)
            step("Разбираю наблюдения")
            rep.observations = self._ask("cheap", instr.get(self.cfg, "summarizer", SUMMARIZER), f"Вопрос: {sanitize_text(question, 500, 500)}\n\n{data}", budget, rid, owner, "observations", steps)
            self._md(rid, "Наблюдения (следователь)", rep.observations)
            # 4. гипотезы (сильная модель)
            step("Строю гипотезы")
            hyp = None
            for attempt in range(2):
                raw = self._ask("strong", instr.get(self.cfg, "investigator", INVESTIGATOR), f"Вопрос: {sanitize_text(question, 500, 500)}\n\nНаблюдения:\n{rep.observations}\n\n{data}", budget, rid, owner, "hypotheses", steps)
                hyp = parse_json(raw)
                if hyp and isinstance(hyp.get("hypotheses"), list) and hyp["hypotheses"]:
                    break
                hyp = None
            if not hyp:
                rep.status, rep.note = "failed", "не удалось построить гипотезы: модель вернула неразборчивый ответ"
                return self._finish(rep, budget, owner, conversation_id, t0)
            rep.time_to_first_hypothesis_s = round(time.time() - t0, 2)
            rep.hypotheses = [self._norm_h(h, i) for i, h in enumerate(hyp["hypotheses"][:3], 1)]
            self._md(rid, "Гипотезы (следователь)", "\n".join(f"{h['id']}. **{h['title']}** (уверенность {h['confidence']}): {h['cause']}" for h in rep.hypotheses))
            # 5. регламенты для каждой гипотезы (со ссылкой на документ и страницу)
            for h in rep.hypotheses:
                if h["rag_query"]:
                    step(f"Ищу регламент: {h['title'][:40]}")
                    res = self._tool("rag_search", {"query": h["rag_query"], "k": 3}, steps, rid, owner, role)
                    hits = res.get("hits", []) if isinstance(res, dict) else []
                    h["sources"] = [{"doc_id": x.get("doc_id"), "document": x["document"], "page": x["page"], "section": x["section"]} for x in hits]
                    if not hits:
                        h["sources_note"] = "в базе знаний этого нет"
            # 6. проверяющий
            step("Проверяю гипотезы")
            ver = None
            raw = self._ask("strong", instr.get(self.cfg, "verifier", VERIFIER), f"Наблюдения:\n{rep.observations}\n\nГипотезы:\n{json.dumps(rep.hypotheses, ensure_ascii=False)}", budget, rid, owner, "verification", steps)
            ver = parse_json(raw) or {}
            rep.verdicts = [v for v in ver.get("verdicts", []) if isinstance(v, dict)]
            self._md(rid, "Критика (проверяющий)", "\n".join(f"{v.get('id')}: {v.get('verdict')} — {'; '.join(map(str, v.get('contradictions', [])))} {v.get('note', '')}" for v in rep.verdicts) or "замечаний нет")
            # 7. итог
            rep.chosen = self._choose(rep.hypotheses, rep.verdicts, ver.get("chosen_id"))
            if rep.chosen:
                rep.cause, rep.plan = rep.chosen["cause"], list(rep.chosen.get("fix", []))
                rep.sources = rep.chosen.get("sources", [])
                tgt = rep.chosen.get("restart_target")
                if tgt and role in ("admin", "user"):
                    step(f"Предлагаю перезапуск {tgt}")
                    pr = self._tool("propose_action", {"action": "restart", "target": tgt, "reason": rep.cause[:250]}, steps, rid, owner, role)
                    rep.proposals.append(pr if "error" not in pr else {"error": pr["error"], "target": tgt})
            rep.status = "done"
            self._md(rid, "Итог", f"Причина: {rep.cause}\n\nПлан: " + "; ".join(rep.plan))
        except StepLimit as e:
            rep.status, rep.note = "partial", f"не завершено: {e}"
        except LLMError as e:
            rep.status, rep.note = ("partial" if rep.observations else "failed"), f"не завершено: {e}"
        return self._finish(rep, budget, owner, conversation_id, t0)

    @staticmethod
    def _norm_h(h: dict, i: int) -> dict:
        try:
            conf = max(0.0, min(1.0, float(h.get("confidence", 0))))
        except (TypeError, ValueError):
            conf = 0.0
        rt = h.get("restart_target")
        return {"id": i, "title": sanitize_text(h.get("title", f"Гипотеза {i}"), 200, 200), "cause": sanitize_text(h.get("cause", ""), 600, 600),
                "evidence": [sanitize_text(x, 300, 300) for x in (h.get("evidence") or [])[:5]], "confidence": conf,
                "fix": [sanitize_text(x, 300, 300) for x in (h.get("fix") or [])[:6]],
                "restart_target": rt if isinstance(rt, str) and rt else None, "rag_query": sanitize_text(h.get("rag_query") or "", 300, 300)}

    @staticmethod
    def _choose(hyps: list[dict], verdicts: list[dict], chosen_id) -> dict | None:
        by_id = {h["id"]: h for h in hyps}
        verdict = {v.get("id"): v.get("verdict") for v in verdicts}
        if chosen_id in by_id and verdict.get(chosen_id) != "reject":
            return by_id[chosen_id]
        alive = [h for h in hyps if verdict.get(h["id"]) != "reject"]
        return max(alive, key=lambda h: h["confidence"]) if alive else None

    def _finish(self, rep: Report, budget: Budget, owner, conv, t0) -> Report:
        rep.tokens, rep.cost = budget.used, round(budget.cost, 4)
        md = (self.dir / f"{rep.id}.md")
        with self.e.begin() as c:
            c.execute(sa.insert(I).values(id=rep.id, conversation_id=conv, owner=owner, status=rep.status, report=rep.__dict__,
                                          investigation_md=md.read_text() if md.exists() else "", tokens=rep.tokens, cost=rep.cost))
        self.audit.log("agent", "investigation", rep.status, actor=owner, request_id=rep.id, duration_ms=int((time.time() - t0) * 1000),
                       tokens_in=rep.tokens, cost=rep.cost, detail={"cause": rep.cause[:200]})
        return rep

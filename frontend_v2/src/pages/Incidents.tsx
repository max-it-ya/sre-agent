import { useCallback, useEffect, useState } from "react";
import { api, fmt } from "../api";
import { useApp } from "../ctx";
import { Badge, Button, DismissibleBanner, Field, IconButton, OutcomeCard, Page, Section, Loading, SeverityBadge } from "../design/ui";
import { Popup } from "../design/Popup";
import Thread from "./Thread";

type Usage = { investigation: { tokens: number; cost: number }; chat: { tokens: number; cost: number } };
type Incident = { usage?: Usage | null; id: string; rule_id: string | null; title: string; service: string; status: "open" | "resolved" | "closed"; detail: string;
  opened_at: string; last_seen: string; resolved_at: string | null; hits: number; investigation_id: string | null; investigations: number; note: string; merged_into: string | null;
  severity: string; severity_reason: string };
type Rule = { id: string; title: string; kind: string; params: Record<string, string | number>; enabled: boolean };
type State = { incidents: Incident[]; rules: Rule[]; kinds: Record<string, string>; limits: Record<string, number>; enabled: boolean; tokens_today: number };
type Report = { report: { status?: string; cause?: string; plan?: string[]; note?: string; chosen?: { restart_target?: string | null } | null; hypotheses?: { id: number; title: string; cause: string; confidence: number }[] } | null; status: string };
type Finding = { category: string; line: number };

const STATUS: Record<Incident["status"], [string, "ok" | "bad" | "sign"]> = { open: ["открыт", "bad"], resolved: ["восстановился", "ok"], closed: ["закрыт", "ok"] };

const describeRule = (r: Rule, kinds: Record<string, string>) => {
  const p = r.params, parts = [kinds[r.kind] ?? r.kind];
  if (p.service) parts.push(`сервис ${p.service}`);
  if (r.kind === "container_restarts") parts.push(`от ${p.min} перезапусков`);
  if (r.kind === "log_pattern") parts.push(`/${p.pattern}/ ≥ ${p.min_count} раз за ${p.minutes} мин`);
  if (r.kind === "drain_anomaly") parts.push(`Drain ≥ ${p.min_count ?? 1} строк`);
  return parts.join(" · ");
};

type Conv = { id: string | null; can_write: boolean; write_denied: string | null; investigating?: boolean };
type Publication = { state: "no_component" | "none" | "pending" | "published" | "rejected" | "expired" | "failed"; component?: string; text?: string; expires?: number };

/** Строка состояния публичного текста над чатом (ADR-038, ADR-039): что сейчас видно или будет видно на статус-сайте. */
function PublicationLine({ iid, tick }: { iid: string; tick: number }) {
  const { requests } = useApp();
  const [p, setP] = useState<Publication | null>(null);
  const sig = requests.map((r) => r.status + r.id).join();
  useEffect(() => { api<Publication>(`/api/incidents/${iid}/publication`).then(setP).catch(() => setP(null)); }, [iid, tick, sig]);
  if (!p || p.state === "no_component") return null;
  const line: Record<string, string> = {
    none: "Публичный текст ещё не подготовлен. Попросите агента в чате.",
    pending: `Публичный текст ждёт подтверждения${p.expires ? ` до ${fmt(new Date(p.expires * 1000).toISOString())}` : ""}.`,
    published: "Публичный текст опубликован на статус-сайте.",
    rejected: "Публичный текст отклонён. Попросите агента подготовить другой.",
    expired: "Срок подтверждения публичного текста истёк. Попросите агента подготовить заново.",
    failed: "Публикация не удалась. Проверьте заявку или попросите подготовить текст заново.",
  };
  return (
    <div className={`pub-line ${p.state}`} role="status">
      <b>Статус-сайт{p.component ? ` · ${p.component}` : ""}:</b> <span>{line[p.state]}</span>
      {p.text && p.state !== "none" && <q>{p.text}</q>}
    </div>
  );
}

/** Чат инцидента — тот же поток сообщений и тот же агент, что в разделе «Чат» (ADR-039). */
function IncidentThread({ iid, severity, severityReason }: { iid: string; severity?: string; severityReason?: string }) {
  const { notify } = useApp();
  const [conv, setConv] = useState<Conv | null>(null);
  const [tick, setTick] = useState(0);
  const loadConv = useCallback(() => api<Conv>(`/api/incidents/${iid}/conversation`).then(setConv).catch((e) => notify((e as Error).message)), [iid, notify]);
  useEffect(() => { void loadConv(); }, [loadConv]);
  const busy = !!conv?.investigating;
  useEffect(() => { if (!busy) return; const t = setInterval(() => void loadConv(), 4000); return () => clearInterval(t); }, [busy, loadConv]);   // пока идёт расследование, ждём его конца
  if (!conv) return <Loading text="Загружаем чат…" />;
  if (!conv.id) return <p className="muted">Сообщений пока нет: чат появится, когда админ откроет инцидент.</p>;
  return (
    <div className="thread-wrap">
      {busy && <DismissibleBanner className="quiet" role="status"><b>Идёт расследование.</b> Чат станет доступен, как только оно закончится.</DismissibleBanner>}
      <PublicationLine iid={iid} tick={tick} />
      {severity && <div className="inc-sev"><SeverityBadge severity={severity} />{severityReason && <span className="meta">{severityReason}</span>}</div>}
      <div className="thread-embed">
        <Thread cid={conv.id} embedded readOnly={!conv.can_write} readOnlyNote={busy ? undefined : conv.write_denied ?? undefined} refreshMs={6000}
          onSent={() => setTick((n) => n + 1)} placeholder="Например: «почему упал api?» или «составь правило, чтобы ловить такое раньше»"
          note="Агент выполняет действия только после подтверждения админом."
          empty={<p className="chat-note">Сообщений пока нет. Спросите агента, почему это случилось и как поймать такое раньше.</p>} />
      </div>
    </div>
  );
}

function MergePicker({ options, onMerge }: { options: Incident[]; onMerge: (ids: string[]) => void }) {
  const [pick, setPick] = useState("");
  if (!options.length) return null;
  return (
    <span className="actions">
      <select className="input" aria-label="Слить с инцидентом" value={pick} onChange={(e) => setPick(e.target.value)}>
        <option value="">Слить с…</option>
        {options.map((o) => <option key={o.id} value={o.id}>{o.title}{o.service ? ` (${o.service})` : ""}</option>)}
      </select>
      <Button kind="ghost" small disabled={!pick} onClick={() => { onMerge([pick]); setPick(""); }}>Слить сюда</Button>
    </span>
  );
}

const RULE_DEFAULTS = { kind: "log_pattern", title: "", service: "", pattern: "", min_count: 5, minutes: 5, min: 3 };

const KIND_HELP: Record<string, string> = {
  container_down: "Сработает, когда выбранный контейнер остановлен или не запущен. Подходит для сервисов, которые должны работать всегда.",
  container_unhealthy: "Сработает, когда проверка здоровья контейнера не проходит или Docker убил его по нехватке памяти.",
  container_restarts: "Сработает, когда контейнер перезапустился указанное число раз: так видно «петлю падений», даже если он каждый раз поднимается.",
  log_pattern: "Сработает, когда в логах сервиса повторяется нужная строка: например, ошибка или сообщение об исчерпании памяти.",
  readiness_degraded: "Сработает, когда приложение само сообщает о деградации (проверка готовности). Настраивать ничего не нужно.",
  drain_anomaly: "Сработает, когда в логах появляется новый или резко выросший шаблон строк. Подходит, чтобы поймать неожиданные ошибки без заранее известного текста.",
};

function RuleEditor({ kinds, services, act, onDone }: { kinds: Record<string, string>; services: string[]; act: (key: string, fn: () => Promise<unknown>, ok: string) => Promise<void>; onDone: () => void }) {
  const { notify } = useApp();
  const [f, setF] = useState(RULE_DEFAULTS);
  const params: Record<string, string | number> = {};
  if (f.service) params.service = f.service;
  if (f.kind === "container_restarts") params.min = f.min;
  if (f.kind === "log_pattern") { params.pattern = f.pattern; params.min_count = f.min_count; params.minutes = f.minutes; }
  if (f.kind === "drain_anomaly") params.min_count = f.min_count;
  const needsService = ["container_down", "container_unhealthy", "container_restarts", "log_pattern", "drain_anomaly"].includes(f.kind);
  const ready = f.kind !== "log_pattern" || (!!f.service && !!f.pattern.trim());
  const send = () => act("rule", async () => {
    const r = await api<{ warnings?: string[] }>("/api/incidents/rules", "POST", { rules: [{ kind: f.kind, title: f.title.trim() || kinds[f.kind], params }] });
    if (r.warnings?.length) notify("Замечания к правилу: " + r.warnings.join("; "));
    setF({ ...RULE_DEFAULTS, kind: f.kind });
    onDone();
  }, "Заявка создана: подтвердите её в разделе «Подтверждения»");
  const num = (k: "min" | "min_count" | "minutes", max: number) => <input className="input" type="number" min={1} max={max} value={f[k]} onChange={(e) => setF({ ...f, [k]: Number(e.target.value) })} />;
  return (
    <div style={{ display: "grid", gap: "var(--space-4)", padding: "var(--space-4)" }}>
      <Field label="Что проверять" hint="Выберите, какое событие должно открывать инцидент.">
        <select className="input" value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value, min_count: e.target.value === "drain_anomaly" ? 1 : f.min_count })}>{Object.entries(kinds).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>
      </Field>
      <p className="rule-help">{KIND_HELP[f.kind] ?? ""}</p>
      <Field label="Название (необязательно)" hint="Как правило будет называться в списке и в карточке инцидента. Если оставить пустым, возьмём название вида проверки.">
        <input className="input" value={f.title} maxLength={120} onChange={(e) => setF({ ...f, title: e.target.value })} />
      </Field>
      {needsService && <Field label={f.kind === "log_pattern" ? "Сервис" : "Сервис (пусто — все)"}
        hint={f.kind === "log_pattern" ? "Имя сервиса, в чьих логах искать строку, например api. Подсказки появятся при вводе." : "Имя сервиса, за которым следим. Пустое поле — следить за всеми сервисами проекта."}>
        <input className="input" list="inc-services" value={f.service} onChange={(e) => setF({ ...f, service: e.target.value.trim() })} />
        <datalist id="inc-services">{services.map((x) => <option key={x} value={x} />)}</datalist></Field>}
      {f.kind === "container_restarts" && <Field label="Перезапусков не меньше" hint="Сколько перезапусков подряд считать проблемой. Обычно 3 и больше: один перезапуск после выкладки — не сбой.">{num("min", 1000)}</Field>}
      {f.kind === "log_pattern" && <>
        <Field label="Шаблон (регулярное выражение)" hint="Что искать в строке лога. Можно слово или несколько через «|», например OutOfMemory|oom.?kill. Регистр не важен. Вложенные повторы вроде (a+)+ запрещены.">
          <input className="input mono" value={f.pattern} maxLength={200} placeholder="OutOfMemory|oom.?kill" onChange={(e) => setF({ ...f, pattern: e.target.value })} /></Field>
        <Field label="Совпадений не меньше" hint="Сколько строк с таким текстом должно набраться, чтобы открылся инцидент. Для редких ошибок хватает 1–3, для шумных ставьте больше.">{num("min_count", 1000)}</Field>
        <Field label="За сколько минут" hint="Окно, в котором считаются совпадения: например, 5 совпадений за 5 минут.">{num("minutes", 60)}</Field>
      </>}
      {f.kind === "drain_anomaly" && <Field label="Строк шаблона не меньше" hint="Сколько строк нового шаблона должно появиться за проверку. Числа, адреса и id в строках при сравнении не учитываются.">{num("min_count", 1000)}</Field>}
      <div className="actions">
        <Button disabled={!ready} onClick={send}>Отправить на подтверждение</Button>
        <span className="muted">Правило появится после подтверждения админом.</span>
      </div>
    </div>
  );
}

function ReportView({ iid, admin, status, service }: { iid: string; admin: boolean; status: Incident["status"]; service: string }) {
  const { notify, refresh } = useApp();
  const [rep, setRep] = useState<Report | null | undefined>(undefined);
  const [draft, setDraft] = useState<string | null>(null);
  const [findings, setFindings] = useState<Finding[]>([]);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api<Report>(`/api/incidents/${iid}/report`).then(setRep).catch(() => setRep(null)); }, [iid]);
  if (rep === undefined) return <Loading text="Загружаем отчёт…" />;
  if (!rep?.report) return <p className="muted">Отчёта пока нет.</p>;
  const r = rep.report;
  const prepare = async () => {
    setBusy(true);
    try {
      const result = await api<{ text: string; findings: Finding[] }>(`/api/incidents/${iid}/postmortem/draft`, "POST");
      setDraft(result.text); setFindings(result.findings);
    } catch (e) { notify((e as Error).message); } finally { setBusy(false); }
  };
  const publish = async () => {
    if (draft === null) return;
    setBusy(true);
    try {
      const result = await api<{ ready: boolean; text?: string; findings?: Finding[]; request?: { summary?: string } }>(
        `/api/incidents/${iid}/postmortem/publish`, "POST", { text: draft });
      if (!result.ready) {
        setDraft(result.text ?? draft); setFindings(result.findings ?? []);
        notify("Найдены данные для очистки. Проверьте обновлённый текст и отправьте его повторно.");
        return;
      }
      setDraft(null); setFindings([]); notify(`Заявка создана: ${result.request?.summary ?? "публикация постмортема"}. Подтвердите её в разделе «Подтверждения»`);
      refresh();
    } catch (e) { notify((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <div className="steps">
      <OutcomeCard
        tone={r.status === "done" ? "ok" : "warn"}
        title={r.status === "done" ? (status === "open" ? "Разбор готов: причина найдена" : "Инцидент разобран") : "Разбор не завершён"}
        service={service}
        target={r.chosen?.restart_target}
        cause={r.cause}
        note={r.note}
        plan={r.plan}
        hypotheses={r.hypotheses}
      />
      {admin && <div className="steps">
        {draft === null ? <Button kind="ghost" small busy={busy} onClick={prepare}>Подготовить постмортем</Button> : <>
          <Field label="Черновик постмортема — проверьте факты и отредактируйте">
            <textarea className="input" rows={16} maxLength={100000} value={draft} onChange={(e) => setDraft(e.target.value)} />
          </Field>
          <p className="muted">Фильтр не находит все возможные секреты и адреса — просмотрите весь текст вручную. Перед отправкой он проверяется ещё раз; публикация произойдёт только после подтверждения заявки.</p>
          {!!findings.length && <DismissibleBanner key={findings.map((f) => `${f.line}-${f.category}`).join("|")}>
            <b>Автоматически скрытые данные. Проверьте очищенный текст:</b>
            <ul>{findings.map((f, index) => <li key={`${f.line}-${f.category}-${index}`}>{f.category}, строка {f.line}</li>)}</ul>
          </DismissibleBanner>}
          <div className="actions">
            <Button busy={busy} disabled={!draft.trim()} onClick={publish}>Проверить и отправить на подтверждение</Button>
            <Button kind="ghost" small disabled={busy} onClick={() => { setDraft(null); setFindings([]); }}>Закрыть черновик</Button>
          </div>
        </>}
      </div>}
    </div>
  );
}

export default function Incidents() {
  const { me, notify, refresh } = useApp();
  const admin = me.role === "admin";
  const [st, setSt] = useState<State | null>(null);
  const [busy, setBusy] = useState("");
  const [tab, setTab] = useState<"list" | "rules">(() => { try { return localStorage.getItem("inc-tab") === "rules" ? "rules" : "list"; } catch { return "list"; } });
  const pickTab = (id: "list" | "rules") => { setTab(id); try { localStorage.setItem("inc-tab", id); } catch { /* приватный режим */ } };
  const [allHist, setAllHist] = useState(false);
  const [addRule, setAddRule] = useState(false);
  const focus = new URLSearchParams(location.hash.split("?")[1] ?? "").get("incident");           // ссылка из заявки и Telegram (ADR-039)
  useEffect(() => { if (focus) setTab("list"); }, [focus]);
  useEffect(() => { if (focus && st && st.incidents.filter((i) => i.status !== "open" || i.merged_into).findIndex((i) => i.id === focus) >= 5) setAllHist(true); }, [focus, !!st]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (focus && st) document.getElementById(`incident-${focus}`)?.scrollIntoView({ block: "center" }); }, [focus, !!st]);
  const load = useCallback(() => { api<State>("/api/incidents").then(setSt).catch((e) => notify((e as Error).message)); }, [notify]);
  useEffect(() => { load(); const t = setInterval(load, 8000); return () => clearInterval(t); }, [load]);
  const act = async (key: string, fn: () => Promise<unknown>, ok: string) => {
    setBusy(key);
    try { await fn(); notify(ok); refresh(); load(); } catch (e) { notify((e as Error).message); } finally { setBusy(""); }
  };
  if (!st) return <Page title="Инциденты"><Loading /></Page>;
  const open = st.incidents.filter((i) => i.status === "open" && !i.merged_into), past = st.incidents.filter((i) => i.status !== "open" || i.merged_into);
  const services = [...new Set(st.incidents.map((i) => i.service).filter(Boolean).concat(st.rules.map((r) => String(r.params.service ?? "")).filter(Boolean)))];
  const L = st.limits;
  const card = (i: Incident) => (
    <div key={i.id} className="panel row request">
      <div className="grow" style={{ display: "grid", gap: 6 }}>
        <div className="incident-card-heading">
          <div className="incident-card-title"><b>{i.title}</b> {i.service && <span className="meta">{i.service}</span>}</div>
          <div className="incident-card-badges"><SeverityBadge severity={i.severity} /><Badge kind={STATUS[i.status][1]}>{STATUS[i.status][0]}</Badge></div>
        </div>
        <div className="meta">{i.detail} · срабатываний {i.hits} · с {fmt(i.opened_at)}, последнее {fmt(i.last_seen)}</div>
        {i.severity_reason && <div className="meta">Критичность: {i.severity_reason}</div>}
        {i.note && <div className="meta">{i.note}</div>}
        {i.usage && <div className="meta">Токены: расследование {i.usage.investigation.tokens.toLocaleString("ru-RU")} ({i.usage.investigation.cost.toLocaleString("ru-RU", { maximumFractionDigits: 2 })} ₽) · чат {i.usage.chat.tokens.toLocaleString("ru-RU")} ({i.usage.chat.cost.toLocaleString("ru-RU", { maximumFractionDigits: 2 })} ₽)</div>}
        {i.investigation_id && (i.status === "open"
          ? <details><summary className="meta">Результат расследования</summary><ReportView iid={i.id} admin={admin} status={i.status} service={i.service} /></details>
          : <ReportView iid={i.id} admin={admin} status={i.status} service={i.service} />)}
        <details open={focus === i.id || undefined} id={`incident-${i.id}`}><summary className="meta">Чат инцидента</summary><IncidentThread iid={i.id} severity={i.severity} severityReason={i.severity_reason} /></details>
      </div>
      <div className="actions">
        {admin && i.status === "open" && <>
          <Button kind="ghost" small busy={busy === "inv" + i.id} onClick={() => act("inv" + i.id, async () => { const r = await api<{ result: string }>(`/api/incidents/${i.id}/investigate`, "POST"); if (r.result !== "запущено") throw new Error(r.result); }, "Расследование запущено (только чтение)")}>Расследовать снова</Button>
          <MergePicker options={open.filter((o) => o.id !== i.id)}
            onMerge={(ids) => act("mg" + i.id, () => api(`/api/incidents/${i.id}/merge`, "POST", { sources: ids }), "Инциденты слиты: у слитого чат закрыт со ссылкой сюда")} />
          <Button kind="ghost" small busy={busy === "cl" + i.id} onClick={() => act("cl" + i.id, () => api(`/api/incidents/${i.id}/close`, "POST"), "Инцидент закрыт")}>Закрыть</Button>
        </>}
      </div>
    </div>
  );
  const HIST = 5;
  const tabs = [["list", "Инциденты"], ["rules", "Правила"]] as const;
  return (
    <Page title="Инциденты" lead="Здоровье проекта: правила проверяются без модели, при срабатывании открывается инцидент и запускается расследование только на чтение.">
      <p className="muted incident-status">
        {st.enabled ? <>Проверка каждые {L.incident_interval_s} с; инцидент открывается после {L.incident_threshold} срабатываний подряд, правила одного сервиса склеиваются в один инцидент в пределах окна. Расследований на инцидент: {L.incident_max_investigations}; токенов сегодня: {st.tokens_today} из {L.incident_daily_tokens}.{admin && <> Лимиты меняются в «Настройках».</>}</> : <>Детектор выключен (INCIDENTS_ENABLED).</>}
      </p>
      <div className="tabs inc-tabs" role="tablist" aria-label="Разделы инцидентов">
        {tabs.map(([id, label]) => <button key={id} role="tab" aria-selected={tab === id} onClick={() => pickTab(id)}>{label}{id === "list" && open.length > 0 ? ` (${open.length})` : ""}</button>)}
      </div>
      {tab === "list" && <>
        <Section title={`Открытые (${open.length})`}>
          {!open.length && <div className="panel empty">Открытых инцидентов нет.</div>}
          <div className="pending-strip">{open.map(card)}</div>
        </Section>
        <Section title="История">
          {!past.length && <div className="panel empty">Закрытых инцидентов пока нет.</div>}
          <div className="pending-strip">{past.slice(0, HIST).map(card)}</div>
          {past.length > HIST && <div className="actions" style={{ marginTop: "var(--space-3)" }}><Button kind="ghost" onClick={() => setAllHist(true)}>Больше ({past.length - HIST})</Button></div>}
        </Section>
        {allHist && <Popup title={`История инцидентов (${past.length})`} onClose={() => setAllHist(false)}><div className="pending-strip">{past.map(card)}</div></Popup>}
      </>}
      {tab === "rules" && <>
        <Section title={`Правила (${st.rules.length})`}>
          {admin && <div className="actions" style={{ marginBottom: "var(--space-3)" }}>
            <Button onClick={() => setAddRule(true)}>Добавить своё правило</Button>
            <Button kind="ghost" busy={busy === "suggest"} onClick={() => act("suggest", () => api("/api/incidents/rules/suggest", "POST", { goal: "следить за здоровьем проекта" }), "Предложены правила: подтвердите заявку в разделе «Подтверждения»")}>Предложить правила</Button>
            <Button kind="ghost" busy={busy === "dedupe"} onClick={() => act("dedupe", () => api("/api/incidents/rules/dedupe", "POST"), "Дубли правил удалены")}>Удалить дубли</Button>
            <Button kind="ghost" busy={busy === "check"} onClick={() => act("check", () => api("/api/incidents/check", "POST"), "Проверка выполнена")}>Проверить сейчас</Button>
          </div>}
          {!st.rules.length && <div className="panel empty">Правил пока нет. {admin ? "Нажмите «Предложить правила»: агент-сборщик составит набор по сервисам проекта, а вы подтвердите его, или добавьте своё." : "Их добавляет админ."}</div>}
          <div className="pending-strip">
            {st.rules.map((r) => (
              <div key={r.id} className="panel row">
                <div className="grow"><b>{r.title}</b><div className="meta">{describeRule(r, st.kinds)}</div></div>
                <Badge kind={r.enabled ? "ok" : "sign"}>{r.enabled ? "включено" : "выключено"}</Badge>
                {admin && <div className="actions">
                  <IconButton kind="ghost" small icon="power" label={`${r.enabled ? "Выключить" : "Включить"} правило: ${r.title}`} onClick={() => act("t" + r.id, () => api(`/api/incidents/rules/${r.id}/toggle`, "POST"), r.enabled ? "Правило выключено" : "Правило включено")} />
                  <IconButton kind="ghost" small icon="trash" label={`Удалить правило: ${r.title}`} onClick={() => act("d" + r.id, () => api(`/api/incidents/rules/${r.id}`, "DELETE"), "Правило удалено")} />
                </div>}
              </div>
            ))}
          </div>
        </Section>
        {admin && addRule && <Popup title="Своё правило наблюдения" onClose={() => setAddRule(false)}><RuleEditor kinds={st.kinds} services={services} act={act} onDone={() => setAddRule(false)} /></Popup>}
      </>}
    </Page>
  );
}

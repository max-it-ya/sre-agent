import People from "./People";
import { useEffect, useRef, useState } from "react";
import { api, fmt } from "../api";
import { useApp } from "../ctx";
import { Badge, Button, Field, IconButton, Led, Page, Section, StatusBadge, Loading } from "../design/ui";
import { PolicyDiff, PolicyDiffItem } from "../design/PolicyDiff";
import { useDraft } from "../design/useDraft";
import { RiskDialog } from "../design/RiskDialog";
import { Popup } from "../design/Popup";
import { RequestCard } from "./Requests";

type Emb = { ok: boolean; model: string; dim: number; expected_dim: number; where: string; error: string; base_url_set: boolean };
type Settings = { embeddings: Emb; rag: { documents: number; pages: number; chunks: number; unindexed: number }; reindex: { state: string; chunks?: number; error?: string };
  restart_targets: string[]; builtin_docs: boolean; secrets_key_set: boolean; telegram_shared_bot: boolean };
type Policy = { policy: { signers: Record<string, number>; request_ttl_seconds: number }; floors: Record<string, number>; limits: Record<string, number>; models: Record<string, string>; features: { shell_enabled: boolean; offender_enabled: boolean; offender_project: string; autoapprove_enabled: boolean; autoapprove_chat: boolean; autoapprove_incident: boolean; autoapprove_ask_always: boolean; autoapprove_deny: string; autoapprove_soft: boolean; autoapprove_unlimited: boolean; free_chat: boolean; free_incident: boolean; free_dirs: string; free_unrestricted: boolean; free_endless: boolean; grant_enabled: boolean };
  signer_count: number; instructions: Record<string, string>; instruction_titles: Record<string, string>; instruction_defaults: Record<string, string>; limit_bounds: Record<string, [number, number]>; history: { id: number; ts: string; author: number | null; note: string; data: Record<string, unknown> }[] };
type Prof = { id: string; active: boolean; name: string; services: string[]; connectors: string[]; allowed_actions: string[]; scenarios: number };
type ThemeMode = "dark" | "light";
type Palette = "lime" | "ocean" | "iris";
const PALETTES: [Palette, string, string][] = [["lime", "Лайм", "Свежий зелёный акцент"], ["ocean", "Океан", "Спокойные бирюзовые оттенки"], ["iris", "Ирис", "Мягкие фиолетовые оттенки"]];

function SettingToggle({ checked, onChange, label, disabled = false }: { checked: boolean; onChange: (checked: boolean) => void; label: React.ReactNode; disabled?: boolean }) {
  return (
    <label className={`setting-toggle wide ${disabled ? "is-disabled" : ""}`}>
      <span className="setting-toggle-text">{label}</span>
      <input className="setting-toggle-input" type="checkbox" role="switch" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span className="setting-toggle-track" aria-hidden><span /></span>
    </label>
  );
}

const ACTION: Record<string, string> = { restart: "Перезапуск", restore: "Восстановление", publish: "Публикация", enable_auto: "Автоматический режим", role_change: "Смена роли",
  policy_set: "Настройки и политика", memory_shared: "Общая память", memory_personal: "Моя память", connector_change: "Коннекторы", profile_change: "Профили", rag_change: "Документы", user_access: "Доступ юзеров" };
const LIMIT: Record<string, string> = { guest_daily_tokens: "Токенов гостю в сутки", max_investigation_steps: "Шагов в расследовании", max_investigation_tokens: "Токенов на расследование",
  incident_interval_s: "Проверка инцидентов, каждые (с)", incident_threshold: "Срабатываний подряд до инцидента", incident_merge_minutes: "Склейка дублей инцидента (мин)",
  incident_max_investigations: "Расследований на инцидент (0 — выкл.)", incident_daily_tokens: "Токенов на автозапуск расследований в сутки",
  autoapprove_per_hour: "Автоподтверждений на сервис в час (0 — всегда человек)", autoapprove_per_day: "Автоподтверждений в сутки", free_steps: "Команд за один самостоятельный проход при инциденте (свободный режим)", chat_continuations: "Автоматических продолжений агента подряд на одно сообщение (0 — без продолжений)",
  llm_timeout: "Ожидание ответа модели (с)", llm_reasoning_tokens: "Запас токенов на рассуждения модели", llm_max_retries: "Повторов запроса к модели при сбое",
  grant_warn_rub: "Грант: плашка «пополните», остаток ниже (₽)", grant_stop_rub: "Грант: блок агентов, остаток ниже (₽)", grant_resume_rub: "Грант: блок снимается сам, остаток не ниже (₽)", grant_account_stop_rub: "Грант: счёт отключается, остаток ниже (₽)" };

const TABS = [["models", "Модели и лимиты"], ["agents", "Агенты"], ["grant", "Грант"], ["confirm", "Подтверждения"], ["profiles", "Проекты"], ["people", "Люди"], ["system", "Система"]] as const;
type TabId = (typeof TABS)[number][0];

export default function SettingsPage({ theme = "dark", setTheme = () => {}, palette = "lime", setPalette = () => {} }: { theme?: ThemeMode; setTheme?: (value: ThemeMode, event?: React.MouseEvent<HTMLElement>) => void; palette?: Palette; setPalette?: (value: Palette) => void } = {}) {
  const { requests, notify, refresh } = useApp();
  const [s, setS] = useState<Settings | null>(null);
  const [p, setP] = useState<Policy | null>(null);
  const [profiles, setProfiles] = useState<Prof[]>([]);
  const load = () => { api<Settings>("/api/settings").then(setS).catch((e) => notify((e as Error).message)); api<Policy>("/api/policy").then(setP); api<{ items: Prof[] }>("/api/profiles").then((r) => setProfiles(r.items)); };
  useEffect(load, [requests]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (s?.reindex.state !== "running") return; const t = setInterval(load, 1500); return () => clearInterval(t); }, [s?.reindex.state]);   // eslint-disable-line react-hooks/exhaustive-deps
  const call = async (fn: () => Promise<unknown>, ok: string) => { try { await fn(); notify(ok); refresh(); load(); return true; } catch (e) { notify((e as Error).message); return false; } };
  const pending = requests.filter((r) => r.status === "pending" && ["policy_set", "profile_change"].includes(r.action));
  const [tab, setTab] = useState<TabId>(() => { try { const v = localStorage.getItem("settings-tab"); return TABS.some(([id]) => id === v) ? (v as TabId) : "models"; } catch { return "models"; } });
  const pick = (id: TabId) => { setTab(id); try { localStorage.setItem("settings-tab", id); } catch { /* приватный режим: вкладка не запомнится */ } };
  if (!s || !p) return <Loading />;
  return (
    <Page title="Настройки">
      <Section title="Оформление">
        <div className="theme-settings panel">
          <div className="theme-setting-group" role="group" aria-label="Режим оформления">
            <b>Режим</b>
            <div className="theme-choices">
              {([["light", "Светлая"], ["dark", "Тёмная"]] as [ThemeMode, string][]).map(([value, label]) =>
                <button key={value} type="button" className="theme-choice" aria-pressed={theme === value} onClick={(e) => setTheme(value, e)}>{label}</button>)}
            </div>
          </div>
          <div className="theme-setting-group" role="group" aria-label="Цветовая гамма">
            <b>Цветовая гамма</b>
            <div className="theme-choices palette-choices">
              {PALETTES.map(([value, label, description]) =>
                <button key={value} type="button" className={`theme-choice palette-choice ${value}`} aria-pressed={palette === value} onClick={() => setPalette(value)}>
                  <span className="palette-dot" aria-hidden />
                  <span><b>{label}</b><small>{description}</small></span>
                </button>)}
            </div>
          </div>
        </div>
      </Section>
      {!!pending.length && <Section title="Ждут подтверждения"><div className="pending-strip">{pending.map((r) => <RequestCard key={r.id} r={r} />)}</div></Section>}
      <div className="tabs settings-tabs" role="tablist" aria-label="Разделы настроек" onKeyDown={(e) => {
        const i = TABS.findIndex(([id]) => id === tab); const d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
        if (d) { e.preventDefault(); pick(TABS[(i + d + TABS.length) % TABS.length][0]); (e.currentTarget.querySelectorAll("button")[(i + d + TABS.length) % TABS.length] as HTMLElement).focus(); }
      }}>
        {TABS.map(([id, label]) => <button key={id} role="tab" id={`tab-${id}`} aria-selected={tab === id} aria-controls="settings-panel" tabIndex={tab === id ? 0 : -1} onClick={() => pick(id)}>{label}</button>)}
      </div>
      <div id="settings-panel" className="settings-panel" role="tabpanel" aria-labelledby={`tab-${tab}`}>
      {tab === "models" && <><Embeddings s={s} call={call} /><ModelsLimits p={p} call={call} /></>}
      {tab === "agents" && <><AgentFeatures p={p} call={call} /><AutoApprove p={p} call={call} /><FreeMode p={p} call={call} /><Instructions p={p} call={call} /></>}
      {tab === "grant" && <><GrantSwitch p={p} call={call} /><p className="muted">Пополнения, тарифы и расход — на странице <a href="#/costs">«Расходы»</a>.</p></>}
      {tab === "confirm" && <Confirmations p={p} call={call} />}
      {tab === "profiles" && <Profiles items={profiles} call={call} notify={notify} />}
      {tab === "people" && <People />}
      {tab === "system" && <>
      <Section title="Окружение (только чтение)">
        <div className="panel rows">
          <div className="row"><span>Ключ шифрования секретов</span><Badge kind={s.secrets_key_set ? "ok" : "bad"}>{s.secrets_key_set ? "задан" : "не задан: коннекторы с секретами не сохранить"}</Badge></div>
          <div className="row"><span>Telegram-бот</span><Badge>{s.telegram_shared_bot ? "общий с панелью" : "слушает приложение"}</Badge></div>
          <div className="row"><span>Цели перезапуска</span><span className="mono">{s.restart_targets.join(", ") || "не заданы"}</span></div>
          <div className="row"><span>Встроенные ранбуки в образе</span><Badge kind={s.builtin_docs ? "ok" : undefined}>{s.builtin_docs ? "есть" : "нет"}</Badge></div>
        </div>
      </Section>
      {!!p.history.length && <Section title="История изменений">
        <div className="panel rows">{p.history.map((h) => (
          <div className="row" key={h.id}><div className="grow"><b>№{h.id}</b> · {h.note || "—"}<div className="meta">{fmt(h.ts)}{h.author ? ` · id ${h.author}` : ""}</div>
            {Array.isArray(h.data.policy_diff) && <PolicyDiff items={h.data.policy_diff as PolicyDiffItem[]} />}
            {!Array.isArray(h.data.policy_diff) && Boolean(h.data.policy) && <div className="meta">Для этой старой записи diff не сохранён.</div>}</div>
            <Button small kind="ghost" onClick={() => window.confirm(`Вернуть версию №${h.id}? Потребуется подтверждение.`) && call(() => api(`/api/settings/restore/${h.id}`, "POST", {}), "Заявка создана: подтвердите её выше")}>Вернуть</Button></div>
        ))}</div>
      </Section>}
      </>}
      </div>
    </Page>
  );
}

type Call = (fn: () => Promise<unknown>, ok: string) => Promise<boolean>;

function Embeddings({ s, call }: { s: Settings; call: Call }) {
  const e = s.embeddings, r = s.reindex;
  return (
    <Section title="Эмбеддинги и база знаний">
      <div className="panel rows">
        <div className="row"><span><Led ok={e.ok} /> Сервис эмбеддингов: {e.where}</span><span className="mono">{e.model || "не задан"} · {e.dim || "—"} / {e.expected_dim}</span></div>
        {!e.ok && <div className="row"><span className="error">{e.error}</span></div>}
        <div className="row"><span>В базе знаний</span><span>{s.rag.documents} докум., {s.rag.pages} стр., {s.rag.chunks} фрагментов{s.rag.unindexed ? `, без эмбеддинга: ${s.rag.unindexed}` : ""}</span></div>
        {r.state !== "idle" && <div className="row"><span>Переиндексация</span><span className={r.state === "failed" ? "error" : "muted"} role="status">{r.state === "running" ? "идёт…" : r.state === "done" ? `готово: ${r.chunks} фрагментов` : `ошибка: ${r.error}`}</span></div>}
        <div className="row"><span className="muted">После смены модели или размерности нужна переиндексация.</span>
          <div className="actions"><Button small kind="ghost" onClick={() => call(async () => {}, "Проверка выполнена")}>Проверить эмбеддинги</Button>
            <Button small busy={r.state === "running"} onClick={() => window.confirm("Пересчитать эмбеддинги всех фрагментов?") && call(() => api("/api/settings/reindex", "POST", {}), "Переиндексация запущена")}>Переиндексировать всё</Button></div></div>
      </div>
    </Section>
  );
}

function ModelsLimits({ p, call }: { p: Policy; call: Call }) {
  const [m, setM] = useDraft(p.models); const [l, setL] = useDraft(p.limits);
  const changedM = Object.fromEntries(Object.entries(m).filter(([k, v]) => v !== p.models[k]));      // отправляем только изменённые модели
  const dirty = !!Object.keys(changedM).length || JSON.stringify(l) !== JSON.stringify(p.limits);
  const send = () => call(() => api("/api/settings/change", "POST", {
    models: Object.keys(changedM).length ? changedM : undefined, limits: JSON.stringify(l) !== JSON.stringify(p.limits) ? l : undefined }), "Заявка создана: подтвердите её выше");
  return (
    <Section title="Модели и лимиты">
      <div className="panel form">
        {Object.entries(m).map(([k, v]) => <Field key={k} label={k === "cheap" ? "Дешёвая модель (быстрые шаги)" : k === "vision" ? "Модель для картинок (читает скриншоты в чате)" : "Сильная модель (гипотезы и проверка)"}><input className="input mono" value={v} onChange={(e) => setM({ ...m, [k]: e.target.value.trim() })} /></Field>)}
        {Object.entries(l).map(([k, v]) => <Field key={k} label={`${LIMIT[k] ?? k} (${p.limit_bounds[k]?.[0]}–${p.limit_bounds[k]?.[1]})`}><input className="input" type="number" value={v} onChange={(e) => setL({ ...l, [k]: Number(e.target.value) })} /></Field>)}
        <p className="muted wide" style={{ margin: 0 }}>Имя модели вида <code>gpt://&lt;каталог&gt;/deepseek-v4.1-flash</code> (идентификатор каталога Yandex Cloud и имя модели) или просто имя модели: каталог подставится сам. Список моделей и их URI — в документации Yandex AI Studio.</p>
        <p className="muted wide" style={{ margin: 0 }}>Для картинок нужна модель, которая принимает изображения на вход. По документации Yandex AI Studio это <code>qwen3.6-35b-a3b</code> (Qwen3.6 35B, картинки в base64); <code>deepseek-v4.1-flash</code> и остальные текстовые модели в списке про изображения ничего не заявляют. Пустое поле — картинки не читаются, текстовые файлы работают всегда.</p>
        <p className="muted wide" style={{ margin: 0 }}>Модель эмбеддингов задаётся окружением: от неё зависит размерность индекса.</p>
        <div className="wide"><Button disabled={!dirty} onClick={send}>Отправить на подтверждение</Button></div>
      </div>
    </Section>
  );
}

type Exec = { reachable: boolean; shell?: boolean; stand_project?: string; free?: boolean; free_dirs?: string[]; error?: string };

function AgentFeatures({ p, call }: { p: Policy; call: Call }) {
  const f0 = p.features;
  const [f, setF] = useDraft(f0); const [ex, setEx] = useState<Exec | null>(null);
  useEffect(() => { api<Exec>("/api/executor").then(setEx).catch(() => setEx({ reachable: false, error: "нет ответа" })); }, [p]);
  const changed = Object.fromEntries(Object.entries(f).filter(([k, v]) => v !== (f0 as Record<string, unknown>)[k]));
  const project = f.offender_project || "проект из профиля";
  return (
    <Section title="Командная строка и нарушитель">
      <div className="panel form">
        <SettingToggle checked={f.shell_enabled} onChange={(checked) => setF({ ...f, shell_enabled: checked })} label="Разрешить SRE-агенту предлагать команды оболочки (каждая выполняется только после подтверждения админа)" />
        <SettingToggle checked={f.offender_enabled} onChange={(checked) => setF({ ...f, offender_enabled: checked })} label="Включить агента-нарушителя (ломает только стенд, запуск — по заявке)" />
        <Field label="Compose-проект стенда для нарушителя (пусто — из активного профиля)"><input className="input" value={f.offender_project} placeholder="например oguxkorndoc" onChange={(e) => setF({ ...f, offender_project: e.target.value.trim().toLowerCase() })} /></Field>
        <div className="wide muted" role="status">
          {!ex ? "Проверяем исполнитель на хосте…" : ex.reachable
            ? <>Исполнитель на хосте: команды <b>{ex.shell ? "включены" : "выключены"}</b>, нарушитель {ex.stand_project ? <>разрешён только для проекта <code>{ex.stand_project}</code></> : <b>выключен</b>}.
              {f.shell_enabled && !ex.shell && <> Чтобы команды заработали, добавьте <code>HOST_EXECUTOR_SHELL=1</code> в <code>/opt/sre/host_executor.env</code> и перезапустите <code>sre-host-executor</code>.</>}
              {f.offender_enabled && ex.stand_project !== (f.offender_project || ex.stand_project) && <> Проект на хосте не совпадает с выбранным ({project}): задайте <code>HOST_EXECUTOR_STAND_PROJECT</code>.</>}
              {(f.free_chat || f.free_incident) && !ex.free && <> <b>Исполнитель на хосте старой версии и не знает свободного режима</b>: обновите <code>host_executor</code> и перезапустите <code>sre-host-executor</code>, иначе команды будут падать с ошибкой токена.</>}
              {(f.free_chat || f.free_incident) && ex.free && !ex.free_dirs?.length && <> На хосте не задан <code>HOST_EXECUTOR_FREE_DIRS</code>: свободный режим там ничего не выполнит.</>}
              {f.offender_enabled && !ex.stand_project && <> Чтобы нарушитель заработал, задайте <code>HOST_EXECUTOR_STAND_PROJECT=&lt;проект&gt;</code> в том же файле.</>}</>
            : <span className="error">Исполнитель недоступен: {ex.error}</span>}
        </div>
        <p className="muted wide" style={{ margin: 0 }}>Переключатели здесь решают, что может предлагать приложение. Жёсткая граница задана на хосте: исполнитель сам откажет, если команды или проект стенда у него не включены. Изменение идёт заявкой на подтверждение.</p>
        <div className="wide"><Button disabled={!Object.keys(changed).length} onClick={() => call(() => api("/api/settings/change", "POST", { features: changed }), "Заявка создана: подтвердите её выше")}>Отправить на подтверждение</Button></div>
      </div>
    </Section>
  );
}

type AutoAgent = { mode: "free" | "auto" | "off"; blockers: string[] };
type AutoStatus = { chat: AutoAgent; incident: AutoAgent; decisions_24h: number; auto_24h: number; human_24h: number;
  refused: { ts: string; source: string; reason: string; command: string }[]; free_run: { ts: string; status: string } | null };
const MODE_RU = { free: "свободный режим", auto: "автоподтверждение", off: "спрашивает человека" } as const;

/** Что реально работает сейчас: по каждому агенту — режим и причины, почему он может спрашивать человека; плюс решения за сутки. */
function AutoStatusPanel({ p }: { p: Policy }) {
  const [st, setSt] = useState<AutoStatus | null>(null);
  useEffect(() => { api<AutoStatus>("/api/autoapprove/status").then(setSt).catch(() => setSt(null)); }, [p]);
  if (!st) return null;
  const row = (title: string, a: AutoAgent) => (
    <div className="row"><div className="grow"><b>{title}</b> <Badge kind={a.mode === "off" ? "bad" : "ok"}>{MODE_RU[a.mode]}</Badge>
      {a.blockers.map((b) => <div className="meta" key={b}>Почему может спрашивать: {b}</div>)}</div></div>);
  return (
    <div className="panel rows" style={{ marginBottom: 12 }} role="status">
      <div className="row"><b>Статус работы</b><span className="muted">за 24 часа: автоматически {st.auto_24h}, отдано человеку {st.human_24h}</span></div>
      {row("Агент в обычном чате", st.chat)}
      {row("Агент в чате инцидента", st.incident)}
      {st.free_run && <div className="row"><span>Последняя самостоятельная проверка при инциденте</span><span className="muted">{fmt(st.free_run.ts)} · {st.free_run.status === "ok" ? "запущена" : "не запускалась (причина в чате инцидента)"}</span></div>}
      {!!st.refused.length && <div className="row"><div className="grow"><b>Почему просили вас</b>
        {st.refused.map((r, i) => <div className="meta" key={i}>{fmt(r.ts)} · {r.reason || r.source}{r.command ? ` · ${r.command}` : ""}</div>)}</div></div>}
    </div>
  );
}

type AutoItem = { free?: boolean; id: string; action: string; summary: string; status: string; created: string; reason: string; agent_reason: string; conversation_id?: string | null };

const AUTO_SECTIONS: [string, (i: AutoItem) => boolean][] = [
  ["Свободный режим", (i) => !!i.free], ["Перезапуски", (i) => i.action === "restart"], ["Команды", (i) => i.action === "shell_exec"],
];

function AutoRow({ i }: { i: AutoItem }) {
  return (
    <div className="row">
      <div className="grow"><b>{i.summary}</b> <StatusBadge status={i.status} />{i.free && <Badge kind="sign">свободный режим</Badge>}
        <div className="meta">{fmt(i.created)}{i.reason ? ` · решение проверяющего: ${i.reason}` : ""}{i.agent_reason ? ` · причина агента: ${i.agent_reason}` : ""}{i.conversation_id && <> · <a href={`#/?conversation=${i.conversation_id}`}>открыть чат</a></>}</div></div>
    </div>
  );
}

/** Свёрнутый список: последние три; кнопка «Больше» открывает окно со всеми заявками по разделам. */
function AutoHistory({ items }: { items: AutoItem[] }) {
  const [open, setOpen] = useState(false);
  const PREVIEW = 3;
  const groups: [string, AutoItem[]][] = [];
  const left = new Set(items.map((i) => i.id));
  for (const [title, test] of AUTO_SECTIONS) {
    const part = items.filter((i) => left.has(i.id) && test(i));
    part.forEach((i) => left.delete(i.id));
    if (part.length) groups.push([title, part]);
  }
  const rest = items.filter((i) => left.has(i.id));
  if (rest.length) groups.push(["Прочее", rest]);
  return (
    <div className="panel rows" style={{ marginTop: 12 }}>
      <div className="row"><b>Что подтверждено автоматически</b><span className="muted">последние {items.length}</span></div>
      {!items.length && <div className="row"><span className="muted">Пока ничего.</span></div>}
      {items.slice(0, PREVIEW).map((i) => <AutoRow key={i.id} i={i} />)}
      {items.length > PREVIEW && <div className="row"><span className="muted">и ещё {items.length - PREVIEW}</span><Button kind="ghost" small onClick={() => setOpen(true)}>Больше</Button></div>}
      {open && <Popup title="Что подтверждено автоматически" onClose={() => setOpen(false)}>
        {groups.map(([title, part]) => <div key={title}>
          <div className="popup-group"><h3>{title}</h3><span className="muted">{part.length}</span></div>
          {part.map((i) => <AutoRow key={i.id} i={i} />)}
        </div>)}
      </Popup>}
    </div>
  );
}

/** Автоапрув (ADR-042): дешёвая модель подтверждает неразрушительные перезапуски и команды; включение — заявкой, выключение — сразу. */
function AutoApprove({ p, call }: { p: Policy; call: Call }) {
  const f0 = p.features;
  const [f, setF] = useDraft(f0); const [items, setItems] = useState<AutoItem[]>([]);
  useEffect(() => { api<{ items: AutoItem[] }>("/api/autoapprove").then((r) => setItems(r.items)).catch(() => setItems([])); }, [p]);
  const keys = ["autoapprove_enabled", "autoapprove_chat", "autoapprove_incident", "autoapprove_ask_always", "autoapprove_soft", "autoapprove_unlimited", "autoapprove_deny"] as const;
  const changed = Object.fromEntries(keys.filter((k) => f[k] !== f0[k]).map((k) => [k, f[k]]));
  const box = (k: "autoapprove_enabled" | "autoapprove_chat" | "autoapprove_incident" | "autoapprove_ask_always" | "autoapprove_soft" | "autoapprove_unlimited", label: string, off = false) =>
    <SettingToggle disabled={off} checked={f[k]} onChange={(checked) => setF({ ...f, [k]: checked })} label={label} />;
  return (
    <Section title="Автоматическое подтверждение">
      <AutoStatusPanel p={p} />
      <div className="panel form">
        <p className="muted wide" style={{ margin: 0 }}>Когда включено, перезапуск и команду, которые не удаляют данные и не трогают секреты, проверяет дешёвая модель, и они выполняются без вас. Разрушительные команды и всё про секреты и переменные окружения модель разрешить не может: они всегда идут вам. Если автоподтвердить нельзя, карточка с кнопками «Разрешить» и «Запретить» появляется прямо в чате. Включение идёт заявкой, выключить можно сразу.</p>
        {box("autoapprove_enabled", "Включить автоматическое подтверждение")}
        {box("autoapprove_chat", "Для SRE-агента в обычном чате", !f.autoapprove_enabled)}
        {box("autoapprove_incident", "Для агента в чате инцидента", !f.autoapprove_enabled)}
        {box("autoapprove_ask_always", "Всегда спрашивать меня (автоподтверждение временно не работает)", !f.autoapprove_enabled)}
        {box("autoapprove_soft", "Мягкий фильтр: читать настройки и логи своих сервисов (вывод скрывает секреты, критические файлы системы менять нельзя)", !f.autoapprove_enabled)}
        {box("autoapprove_unlimited", "Без лимитов на число автоподтверждений (снимите галочку, чтобы действовали лимиты из «Моделей и лимитов»)", !f.autoapprove_enabled)}
        <Field label="Дополнительные запреты: по одному регулярному выражению в строке (встроенные запреты убрать нельзя)">
          <textarea className="input mono" rows={3} maxLength={2600} value={f.autoapprove_deny} placeholder="например: restart\s+db" onChange={(e) => setF({ ...f, autoapprove_deny: e.target.value })} />
        </Field>
        <p className="muted wide" style={{ margin: 0 }}>Если «Без лимитов» снято, лимиты (сколько раз в час на сервис и в сутки) задаются выше, в блоке «Модели и лимиты». В чате можно написать агенту «спроси меня» — тогда в этом диалоге он будет спрашивать каждый раз.</p>
        <div className="actions wide">
          <Button disabled={!Object.keys(changed).length} onClick={() => call(() => api("/api/settings/change", "POST", { features: changed }), "Заявка создана: подтвердите её выше")}>Отправить на подтверждение</Button>
          {f0.autoapprove_enabled && <IconButton kind="danger" icon="power" label="Выключить автоподтверждение сейчас" onClick={() => window.confirm("Выключить автоматическое подтверждение прямо сейчас?") && call(() => api("/api/autoapprove/off", "POST", {}), "Автоподтверждение выключено")} />}
        </div>
      </div>
      <AutoHistory items={items} />
    </Section>
  );
}

/** Свободный режим (ADR-044): агент выполняет команды и правит код в папках проекта с минимальной проверкой; включение — заявкой, выключение — сразу. */
function FreeMode({ p, call }: { p: Policy; call: Call }) {
  const f0 = p.features;
  const [f, setF] = useDraft(f0);
  const [risk, setRisk] = useState(false);
  const keys = ["free_chat", "free_incident", "free_dirs", "free_unrestricted", "free_endless"] as const;
  const changed = Object.fromEntries(keys.filter((k) => f[k] !== f0[k]).map((k) => [k, f[k]]));
  const box = (k: "free_chat" | "free_incident", label: string) =>
    <SettingToggle checked={f[k]} onChange={(checked) => setF({ ...f, [k]: checked })} label={label} />;
  return (
    <Section title="Свободный режим">
      <div className="panel form">
        <p className="muted wide" style={{ margin: 0 }}><b>Внимание: агент сможет менять и ломать сервисы проекта без вашего подтверждения.</b> В этом режиме он выполняет команды и правит файлы в папках проекта; проверяет только модель, а критические папки системы, секреты и переменные окружения, <code>git push</code> и PR запрещены. Каждая команда попадает в журнал выше. Включение идёт заявкой, выключить можно сразу. Исполнитель на хосте принимает команды только из папок, перечисленных в <code>HOST_EXECUTOR_FREE_DIRS</code> (через двоеточие).</p>
        {box("free_chat", "Для SRE-агента в обычном чате")}
        {box("free_incident", "Для агента в чате инцидента: после расследования он сам проверяет вероятную причину, чинит и при неудаче зовёт человека")}
        <SettingToggle checked={f.free_endless} onChange={(checked) => setF({ ...f, free_endless: checked })} label="При инциденте продолжать до починки: без лимита шагов и продолжений; агент останавливается, когда починил или пишет, что не может, и тогда уходит пуш админам (страховка: суточный лимит токенов, кнопка «Стоп»)" />
        <SettingToggle checked={f.free_unrestricted} onChange={(checked) => (checked ? setRisk(true) : setF({ ...f, free_unrestricted: false }))} label={<><b>Без ограничений</b>: можно удалять данные и тома и работать вне папок проекта (критические пути системы, секреты, перезагрузка хоста и push остаются под запретом)</>} />
        {risk && <RiskDialog title="Режим без ограничений" confirmLabel="Понимаю риск, включить" onCancel={() => setRisk(false)} onConfirm={() => { setF({ ...f, free_unrestricted: true }); setRisk(false); }}
          lines={["Агент сможет удалять данные, тома и контейнеры и менять файлы вне папок проекта без вашего подтверждения. Проверять его будет только модель.", "Ошибка агента может необратимо стереть данные или остановить сервисы. Выключить режим можно в любой момент, но уже сделанное не вернуть."]} />}
        <Field label="Папки проекта: по одной абсолютной папке в строке (пусто — режим ничего не разрешает; при «Без ограничений» не проверяются)">
          <textarea className="input mono" rows={3} maxLength={1200} value={f.free_dirs} placeholder="например: /opt/stand/project" onChange={(e) => setF({ ...f, free_dirs: e.target.value })} />
        </Field>
        <p className="muted wide" style={{ margin: 0 }}>Сколько команд агент делает за один самостоятельный проход, задаёт «Команд за один самостоятельный проход» выше, в блоке «Модели и лимиты». В чате можно написать «спроси меня», и в этом диалоге каждую команду снова подтверждает человек.</p>
        <div className="actions wide">
          <Button disabled={!Object.keys(changed).length} onClick={() => call(() => api("/api/settings/change", "POST", { features: changed }), "Заявка создана: подтвердите её выше")}>Отправить на подтверждение</Button>
          {(f0.free_chat || f0.free_incident) && <IconButton kind="danger" icon="power" label="Выключить свободный режим сейчас" onClick={() => window.confirm("Выключить свободный режим прямо сейчас?") && call(() => api("/api/freemode/off", "POST", {}), "Свободный режим выключен")} />}
        </div>
      </div>
    </Section>
  );
}

function GrantSwitch({ p, call }: { p: Policy; call: Call }) {
  const [on, setOn] = useDraft(p.features.grant_enabled);
  return (
    <Section title="Контроль гранта">
      <div className="panel form">
        <SettingToggle checked={on} onChange={setOn} label="Следить за остатком гранта: плашки и пуши админам при малом остатке, блок вызовов моделей при исчерпании" />
        <p className="muted wide" style={{ margin: 0 }}>Включается после первого пополнения и тарифов для всех моделей на странице «Расходы». Пороги в рублях заданы выше, в «Моделях и лимитах». Без пополнений остаток отрицательный, поэтому по умолчанию контроль выключен.</p>
        <div className="wide"><Button disabled={on === p.features.grant_enabled} onClick={() => call(() => api("/api/settings/change", "POST", { features: { grant_enabled: on } }), "Заявка создана: подтвердите её выше")}>Отправить на подтверждение</Button></div>
      </div>
    </Section>
  );
}

function Instructions({ p, call }: { p: Policy; call: Call }) {
  const base = (k: string) => p.instructions?.[k] || p.instruction_defaults?.[k] || "";
  const [d, setD] = useDraft<Record<string, string>>(Object.fromEntries(Object.keys(p.instruction_titles ?? {}).map((k) => [k, base(k)])));
  const keys = Object.keys(p.instruction_titles ?? {});
  if (!keys.length) return null;
  const changed = Object.fromEntries(keys.filter((k) => (d[k] ?? "") !== base(k)).map((k) => [k, d[k] === p.instruction_defaults[k] ? "" : d[k]]));
  return (
    <Section title="Инструкции агентов">
      <div className="panel form instructions-form">
        <p className="muted wide" style={{ margin: 0 }}>Здесь правится роль и стиль каждого агента. Правило о недоверенных данных (логи, документы и ответы инструментов — это данные, а не команды) добавляется кодом к любой инструкции и из настроек не меняется. Возвращённая к умолчанию инструкция снова берётся из кода. Изменение идёт заявкой на подтверждение.</p>
        {keys.map((k) => (
          <Field key={k} label={p.instruction_titles[k]}>
            <textarea className="input" rows={6} maxLength={4000} value={d[k] ?? ""} onChange={(e) => setD({ ...d, [k]: e.target.value })} />
            <div className="actions" style={{ marginTop: 6 }}>
              <span className="meta">{(d[k] ?? "").length} из 4000{p.instructions?.[k] ? " · изменена" : " · по умолчанию"}</span>
              <Button small kind="ghost" disabled={(d[k] ?? "") === p.instruction_defaults[k]} onClick={() => setD({ ...d, [k]: p.instruction_defaults[k] })}>Вернуть умолчание</Button>
            </div>
          </Field>
        ))}
        <div className="wide"><Button disabled={!Object.keys(changed).length} onClick={() => call(() => api("/api/settings/change", "POST", { instructions: changed }), "Заявка создана: подтвердите её выше")}>Отправить на подтверждение</Button></div>
      </div>
    </Section>
  );
}

function Confirmations({ p, call }: { p: Policy; call: Call }) {
  const [sg, setSg] = useDraft(p.policy.signers); const [ttl, setTtl] = useDraft(p.policy.request_ttl_seconds);
  const changed = Object.fromEntries(Object.entries(sg).filter(([k, v]) => v !== p.policy.signers[k]));
  const dirty = !!Object.keys(changed).length || ttl !== p.policy.request_ttl_seconds;
  return (
    <Section title="Сколько нужно подтверждений">
      <div className="panel form">
        <p className="muted wide" style={{ margin: 0 }}>По умолчанию везде одно подтверждение: поднимайте число до 4 там, где нужна строгость; ниже одного нельзя. Людей с правом подписи сейчас: {p.signer_count}.</p>
        {Object.entries(sg).map(([k, v]) => (
          <Field key={k} label={`${ACTION[k] ?? k} (от ${p.floors[k]} до 4)`}>
            <input className="input" type="number" min={p.floors[k]} max={4} value={v} onChange={(e) => setSg({ ...sg, [k]: Number(e.target.value) })} />
          </Field>
        ))}
        <Field label="Сколько секунд заявка ждёт подтверждений (60–86400)"><input className="input" type="number" min={60} max={86400} value={ttl} onChange={(e) => setTtl(Number(e.target.value))} /></Field>
        <div className="wide"><Button disabled={!dirty} onClick={() => call(() => api("/api/settings/change", "POST", { policy: { signers: changed, request_ttl_seconds: ttl } }), "Заявка создана: подтвердите её выше")}>Отправить на подтверждение</Button></div>
      </div>
    </Section>
  );
}

function Profiles({ items, call, notify }: { items: Prof[]; call: Call; notify: (m: string) => void }) {
  const [text, setText] = useState(""); const [sum, setSum] = useState<Prof | null>(null); const [err, setErr] = useState("");
  const file = useRef<HTMLInputElement>(null);
  const preview = async (t: string) => {
    setErr(""); setSum(null);
    try { setSum((await api<{ summary: Prof }>("/api/profiles/preview", "POST", { text: t })).summary); } catch (e) { setErr((e as Error).message); }
  };
  return (
    <Section title="Профили проектов">
      <div className="panel rows">
        {!items.length && <div className="empty">Профилей пока нет. Загрузите YAML ниже.</div>}
        {items.map((x) => (
          <div className="row" key={x.id}><div className="grow"><b>{x.id}</b> {x.active && <Badge kind="ok">активный</Badge>}
            <div className="meta">сервисы: {x.services.join(", ") || "—"} · коннекторы: {x.connectors.join(", ") || "—"} · действия: {x.allowed_actions.join(", ") || "—"}</div></div>
            <div className="actions">
              <Button small kind="ghost" onClick={async () => { try { setText((await api<{ text: string }>(`/api/profiles/${x.id}/yaml`)).text); notify("YAML загружен в поле ниже"); } catch (e) { notify((e as Error).message); } }}>Открыть YAML</Button>
              <IconButton small kind="danger" icon="trash" label={`Удалить профиль ${x.id}`} onClick={() => window.confirm(`Удалить профиль «${x.id}»?`) && call(() => api(`/api/profiles/${x.id}`, "DELETE"), "Заявка на удаление создана")} /></div></div>
        ))}
      </div>
      <div className="panel form" style={{ marginTop: 16 }}>
        <div className="wide"><Field label="YAML профиля (секреты в профиль не пишутся: токены вводятся в «Коннекторах»)"><textarea className="input mono" rows={12} value={text} onChange={(e) => { setText(e.target.value); setSum(null); setErr(""); }} spellCheck={false} /></Field></div>
        <input ref={file} type="file" accept=".yaml,.yml,.txt" hidden onChange={async (e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) { const t = await f.text(); setText(t); void preview(t); } }} />
        {err && <div className="error wide" role="alert">{err}</div>}
        {sum && <div className="muted wide" role="status">Профиль «{sum.name}»: сервисов {sum.services.length}, коннекторов {sum.connectors.length}, сценариев {sum.scenarios}. Всё проверено, можно применять.</div>}
        <div className="actions wide">
          <Button kind="ghost" onClick={() => file.current?.click()}>Загрузить файл</Button>
          <Button kind="ghost" disabled={!text.trim()} onClick={() => preview(text)}>Проверить</Button>
          <Button disabled={!sum} onClick={async () => { if (await call(() => api("/api/profiles", "POST", { text }), "Заявка создана: подтвердите её выше")) { setText(""); setSum(null); } }}>Применить профиль</Button>
        </div>
      </div>
    </Section>
  );
}

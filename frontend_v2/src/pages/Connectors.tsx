import { useEffect, useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import { Menu } from "../design/Menu";
import { Badge, Button, Field, Page, Section } from "../design/ui";
import { RequestCard } from "./Requests";

type Manifest = { name: string; title: string; kind: string; capabilities: string[]; settings: { key: string; title: string }[];
  secrets: { key: string; title: string; multiline?: boolean }[];
  description: string; tags: string[]; instructions: string; builtin: boolean };
type Inst = { id: string; connector: string; kind: string; enabled: boolean; status: string; settings: Record<string, string>; secrets: Record<string, string> };
type Data = { items: Manifest[]; instances: Inst[]; can_manage: boolean };
type Test = { ok: boolean; message: string };

export function Connectors() {
  const { requests, notify, refresh } = useApp();
  const [d, setD] = useState<Data | null>(null);
  const [tests, setTests] = useState<Record<string, Test>>({});
  const [kind, setKind] = useState(""); const [id, setId] = useState("");
  const [vals, setVals] = useState<Record<string, string>>({});
  const [edit, setEdit] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [q, setQ] = useState(""); const [tag, setTag] = useState("");
  useEffect(() => { api<Data>("/api/connectors").then(setD).catch((e) => notify((e as Error).message)); }, [requests, notify]);
  const man = d?.items.find((m) => m.name === kind);
  const call = async (p: () => Promise<unknown>, ok: string) => { setBusy(true); try { await p(); notify(ok); refresh(); return true; } catch (e) { notify((e as Error).message); return false; } finally { setBusy(false); } };
  const split = (m: Manifest) => ({ settings: Object.fromEntries(m.settings.map((s) => [s.key, vals[s.key] ?? ""]).filter(([, v]) => v !== "")), secrets: Object.fromEntries(m.secrets.map((s) => [s.key, vals[s.key] ?? ""]).filter(([, v]) => v !== "")) });
  const secretField = (s: Manifest["secrets"][number], keep = false) => (
    <Field key={s.key} label={`${s.title}${keep ? " (пусто — не менять)" : ""}`}>
      {s.multiline
        ? <textarea className="input mono" rows={5} spellCheck={false} value={vals[s.key] ?? ""} onChange={(e) => setVals({ ...vals, [s.key]: e.target.value })} />
        : <input className="input" type="password" autoComplete="new-password" value={vals[s.key] ?? ""} onChange={(e) => setVals({ ...vals, [s.key]: e.target.value })} />}
    </Field>
  );
  const can = d?.can_manage ?? false;
  const tagCount = (d?.items ?? []).flatMap((m) => m.tags).reduce<Record<string, number>>((a, x) => ({ ...a, [x]: (a[x] ?? 0) + 1 }), {});
  const tags = Object.keys(tagCount).filter((x) => tagCount[x] > 1).sort();
  const shown = (d?.items ?? []).filter((m) => (!tag || m.tags.includes(tag)) && (!q.trim() || `${m.title} ${m.description} ${m.tags.join(" ")}`.toLowerCase().includes(q.trim().toLowerCase())));
  const count = (name: string) => d?.instances.filter((i) => i.connector === name).length ?? 0;
  const pick = (name: string) => { setKind(name); setVals({}); setTimeout(() => document.getElementById("connect-form")?.scrollIntoView({ behavior: "smooth", block: "start" }), 0); };
  const pending = requests.filter((r) => r.status === "pending" && r.action === "connector_change");
  return (
    <Page title="Коннекторы" lead="Источники данных для агентов. Подключение, изменение и удаление подтверждают двое админов. Секреты шифруются, назад не читаются: виден только их признак и начало значения.">
      {!!pending.length && <Section title="Ждут подтверждения"><div className="pending-strip">{pending.map((r) => <RequestCard key={r.id} r={r} />)}</div></Section>}
      <Section title="Подключённые">
        <div className="panel rows">
          {d && !d.instances.length && <div className="empty">Пока нет подключённых коннекторов{can ? ": выберите тип ниже" : ""}. Без них агенты пользуются настройками окружения.</div>}
          {d?.instances.map((i) => {
            const m = d.items.find((x) => x.name === i.connector); const t = tests[i.id];
            return (
              <div className="row connector-row" key={i.id} style={{ alignItems: "flex-start" }}>
                <div className="connector-content">
                  <div className="connector-title"><b>{i.id}</b> <span className="mono muted">{i.connector}</span>
                    {i.status === "pending" ? <Badge kind="sign">ждёт подтверждения</Badge> : i.enabled ? <Badge kind="ok">включён</Badge> : <Badge>выключен</Badge>}</div>
                  <div className="meta">{Object.entries(i.settings).map(([k, v]) => `${k}: ${v}`).join(" · ") || "без параметров"}{Object.entries(i.secrets).map(([k, v]) => ` · ${k}: ${v}`).join("")}</div>
                  {t && <div className={t.ok ? "muted" : "error"} role="status">{t.ok ? "Подключение работает: " : "Не удалось: "}{t.message}</div>}
                  {edit === i.id && m && (
                    <div className="form">
                      {m.settings.map((s) => <Field key={s.key} label={s.title}><input className="input" defaultValue={i.settings[s.key] ?? ""} onChange={(e) => setVals({ ...vals, [s.key]: e.target.value })} /></Field>)}
                      {m.secrets.map((s) => secretField(s, true))}
                      <div className="actions wide"><Button small busy={busy} onClick={async () => { if (await call(() => api(`/api/connectors/${i.id}`, "PATCH", split(m)), "Заявка на изменение создана")) { setEdit(null); setVals({}); } }}>Отправить на подтверждение</Button>
                        <Button small kind="ghost" onClick={() => { setEdit(null); setVals({}); }}>Отмена</Button></div>
                    </div>
                  )}
                </div>
                {can && i.status === "active" && edit !== i.id && <Menu className="card-menu-trigger" label={`Действия с коннектором ${i.id}`} items={[
                  { key: "test", label: "Проверить подключение", icon: "test", onSelect: async () => { try { setTests({ ...tests, [i.id]: await api<Test>(`/api/connectors/${i.id}/test`, "POST", {}) }); } catch (e) { notify((e as Error).message); } } },
                  { key: "edit", label: "Изменить", icon: "edit", onSelect: () => { setVals({}); setEdit(i.id); } },
                  { key: "toggle", label: i.enabled ? "Выключить" : "Включить", icon: "power", onSelect: () => { void call(() => api(`/api/connectors/${i.id}/toggle`, "POST", { enabled: !i.enabled }), "Заявка создана: подтвердите её выше"); } },
                  { key: "delete", label: "Удалить", icon: "trash", danger: true, onSelect: () => { if (window.confirm(`Удалить коннектор «${i.id}»?`)) void call(() => api(`/api/connectors/${i.id}`, "DELETE"), "Заявка на удаление создана"); } },
                ]} />}
              </div>
            );
          })}
        </div>
      </Section>
      <Section title={`Каталог (${shown.length})`}>
        <div className="docs-tools">
          <input className="input" type="search" placeholder="Поиск по названию, описанию и меткам" aria-label="Поиск по каталогу" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <div className="tagbar" role="group" aria-label="Фильтр по меткам">
          <Button small kind={tag ? "ghost" : undefined} onClick={() => setTag("")}>Все</Button>
          {tags.map((x) => <Button key={x} small kind={tag === x ? undefined : "ghost"} onClick={() => setTag(tag === x ? "" : x)}>{x}</Button>)}
        </div>
        {!shown.length && <div className="panel empty">Ничего не найдено. Сбросьте поиск или метку.</div>}
        <div className="catalog">
          {shown.map((m) => (
            <div key={m.name} className="panel catalog-card">
              <div className="grow" style={{ display: "grid", gap: 10, alignContent: "start" }}>
                <div><b>{m.title}</b> {m.builtin ? <Badge kind="ok">встроено</Badge> : count(m.name) > 0 ? <Badge kind="ok">подключено: {count(m.name)}</Badge> : null}</div>
                <p className="muted" style={{ margin: 0 }}>{m.description}</p>
                <div className="tags">{m.tags.map((x) => <span className="tag" key={x}>{x}</span>)}</div>
                <details>
                  <summary className="meta">Инструкция по подключению</summary>
                  <div className="instr">{m.instructions}</div>
                </details>
              </div>
              {can && !m.builtin && <div className="actions"><Button small onClick={() => pick(m.name)}>Подключить</Button></div>}
            </div>
          ))}
        </div>
      </Section>
      {can && <Section title="Подключить новый">
        <div className="panel form" id="connect-form">
          <Field label="Тип коннектора"><select className="input" value={kind} onChange={(e) => { setKind(e.target.value); setVals({}); }}>
            <option value="">Выберите…</option>{d?.items.filter((m) => !m.builtin).map((m) => <option key={m.name} value={m.name}>{m.title}</option>)}</select></Field>
          {man && <>
            <Field label="Имя подключения (латиница, цифры, - и _)"><input className="input" value={id} onChange={(e) => setId(e.target.value.toLowerCase())} placeholder={`${man.name}-main`} /></Field>
            {man.settings.map((s) => <Field key={s.key} label={s.title}><input className="input" value={vals[s.key] ?? ""} onChange={(e) => setVals({ ...vals, [s.key]: e.target.value })} /></Field>)}
            {man.secrets.map((s) => secretField(s))}
            <p className="muted wide" style={{ margin: 0 }}>Секрет сохраняется зашифрованным сразу, но подключение включится только после подтверждения двух админов.</p>
            <div className="wide"><Button busy={busy} disabled={!id} onClick={async () => { if (await call(() => api("/api/connectors", "POST", { connector: man.name, id, ...split(man) }), "Заявка создана: подтвердите её выше")) { setId(""); setVals({}); setKind(""); } }}>Отправить на подтверждение</Button></div>
          </>}
        </div>
      </Section>}
    </Page>
  );
}

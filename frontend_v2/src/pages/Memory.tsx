import { useEffect, useState } from "react";
import { api, fmt } from "../api";
import { useApp } from "../ctx";
import { Badge, Button, Field, IconButton, Page, Section } from "../design/ui";
import { RequestCard } from "./Requests";

type Item = { id: number; scope: string; kind: string; text: string; version: number; updated_at: string;
  ttl_days: number | null; expires_at: string | null; stale: boolean };
type Term = { days: string; forever: boolean };
const DEFAULT_TERM = { days: "30", forever: false };
const valid = (t: Term) => t.forever || (/^\d+$/.test(t.days) && Number(t.days) >= 1 && Number(t.days) <= 365);
const ttl = (t: Term) => t.forever ? null : Number(t.days);
const KIND: Record<string, string> = { fact: "факт", incident: "инцидент", decision: "решение" };

function TermInput({ value, onChange }: { value: Term; onChange: (t: Term) => void }) {
  return <Field label="Срок в днях" hint={!valid(value) ? "Введите целое число от 1 до 365" : undefined}>
    <div className="actions">
      <input className="input memory-days" aria-label="Срок в днях" type="number" min={1} max={365} step={1}
        disabled={value.forever} value={value.forever ? "" : value.days} aria-invalid={!valid(value)}
        onChange={(e) => onChange({ ...value, days: e.target.value })} />
      <label><input type="checkbox" checked={value.forever} onChange={(e) => onChange({ ...value, forever: e.target.checked })} /> Бессрочно</label>
    </div>
  </Field>;
}

export default function Memory() {
  const { requests, me, notify, refresh } = useApp();
  const [items, setItems] = useState<Item[]>([]);
  const [text, setText] = useState(""); const [kind, setKind] = useState("fact");
  const [term, setTerm] = useState(DEFAULT_TERM);
  const [edit, setEdit] = useState<{ id: number; version: number; text: string; term: Term } | null>(null);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState(false);
  useEffect(() => {
    let active = true;
    api<{ items: Item[] }>("/api/memory").then((r) => {
      if (active) { setItems(r.items); setLoadError(false); }
    }).catch(() => { if (active) setLoadError(true); });
    return () => { active = false; };
  }, [requests]);
  const call = async (p: () => Promise<unknown>, done?: () => void) => {
    setBusy(true);
    try { await p(); done?.(); notify("Заявка создана. Проверьте её вверху страницы"); refresh(); }
    catch (e) { notify((e as Error).message); }
    finally { setBusy(false); }
  };
  const pending = requests.filter((r) => r.status === "pending" && r.action.startsWith("memory"));
  const guest = me.role === "guest";
  return (
    <Page title="Память" lead="Агент учитывает только актуальные записи. По умолчанию срок действия — 30 дней. Личные изменения подтверждаете вы, общие — по правилам команды.">
      {!!pending.length && <Section title="Ждут подтверждения"><div className="pending-strip">{pending.map((r) => <RequestCard key={r.id} r={r} />)}</div></Section>}
      <Section title="Записи">
        {loadError && <div className="error" role="alert">Не удалось обновить память. Повторим автоматически.</div>}
        <div className="panel rows">
          {!loadError && !items.length && <div className="empty">Памяти пока нет.</div>}
          {items.map((i) => (
            <div className="row memory-row" key={i.id}>
              <div className="grow">
                {edit?.id === i.id
                  ? <div className="actions">
                      <input className="input memory-text" value={edit.text} maxLength={500} onChange={(e) => setEdit({ ...edit, text: e.target.value })} aria-label="Новый текст записи" />
                      <TermInput value={edit.term} onChange={(term) => setEdit({ ...edit, term })} />
                      {edit.version !== i.version && <span className="error">Запись изменилась. Откройте её заново.</span>}
                      <Button small disabled={busy || !edit.text.trim() || !valid(edit.term) || edit.version !== i.version}
                        onClick={() => call(() => api(`/api/memory/${i.id}`, "PATCH", { scope: i.scope, version: edit.version, text: edit.text, ttl_days: ttl(edit.term) }), () => setEdit(null))}>Отправить</Button>
                      <Button small kind="ghost" onClick={() => setEdit(null)}>Отмена</Button></div>
                  : <>{i.text} <Badge>{KIND[i.kind] ?? i.kind}</Badge> {i.scope === "shared" && <Badge>общая</Badge>} {i.stale && <Badge kind="sign">Устарело</Badge>}</>}
                <div className="meta">Версия {i.version} · {fmt(i.updated_at)} · {i.expires_at ?
                  `${i.stale ? "Срок истёк" : "Действует до"} ${fmt(i.expires_at)} (${i.ttl_days} дн.)` : "Бессрочно"}</div>
              </div>
              {!guest && !edit && <div className="actions">
                {i.stale && <Button small disabled={busy || pending.some((r) => r.params.op === "renew" && r.params.id === i.id && r.params.version === i.version)}
                  onClick={() => call(() => api(`/api/memory/${i.id}/renew`, "POST", { scope: i.scope, version: i.version }))}>Всё ещё актуально</Button>}
                <IconButton small kind="ghost" icon="edit" label="Изменить запись" disabled={busy} onClick={() => setEdit({ id: i.id, version: i.version, text: i.text,
                  term: { days: String(i.ttl_days ?? 30), forever: i.ttl_days === null } })} />
                <IconButton small kind="danger" icon="trash" label="Удалить запись" disabled={busy} onClick={() => window.confirm("Удалить запись?") && call(() => api(`/api/memory/${i.id}?scope=${i.scope}&version=${i.version}`, "DELETE"))} /></div>}
            </div>
          ))}
        </div>
      </Section>
      {!guest && <Section title="Добавить запись">
        <div className="panel form">
          <Field label="Текст"><input className="input" aria-label="Текст" value={text} onChange={(e) => setText(e.target.value)} maxLength={500} /></Field>
          <Field label="Тип"><select className="input" aria-label="Тип" value={kind} onChange={(e) => setKind(e.target.value)}>{Object.entries(KIND).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
          <TermInput value={term} onChange={setTerm} />
          <Button disabled={busy || !text.trim() || !valid(term)} onClick={() => call(() => api("/api/memory", "POST", { text, kind, ttl_days: ttl(term) }),
            () => { setText(""); setTerm(DEFAULT_TERM); })}>Запомнить</Button>
        </div>
      </Section>}
    </Page>
  );
}

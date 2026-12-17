import { useEffect, useState } from "react";
import { api, fmt } from "../api";
import { useApp } from "../ctx";
import { Badge, Button, Field, Page, Section } from "../design/ui";
import { RequestCard } from "./Requests";

type Item = { id: number; scope: string; kind: string; text: string; version: number; updated_at: string; owner: number | null };
const KIND: Record<string, string> = { fact: "факт", incident: "инцидент", decision: "решение" };

export default function Memory() {
  const { requests, me, notify, refresh } = useApp();
  const [items, setItems] = useState<Item[]>([]);
  const [text, setText] = useState(""); const [kind, setKind] = useState("fact");
  const [edit, setEdit] = useState<{ id: number; text: string } | null>(null);
  useEffect(() => { api<{ items: Item[] }>("/api/memory").then((r) => setItems(r.items)); }, [requests]);
  const call = async (p: () => Promise<unknown>, ok: string) => { try { await p(); notify(ok); refresh(); } catch (e) { notify((e as Error).message); } };
  const pending = requests.filter((r) => r.status === "pending" && r.action.startsWith("memory"));
  const guest = me.role === "guest";
  return (
    <Page title="Память" lead="Факты об инфраструктуре, прошлые инциденты и решения. Запись, правка и удаление подтверждаются: свою память вы подтверждаете сами, общую двое. Записи, похожие на инструкции для агента, не принимаются.">
      {!!pending.length && <Section title="Ждут подтверждения"><div className="pending-strip">{pending.map((r) => <RequestCard key={r.id} r={r} />)}</div></Section>}
      <Section title="Записи">
        <div className="panel rows">
          {!items.length && <div className="empty">Памяти пока нет.</div>}
          {items.map((i) => (
            <div className="row" key={i.id}>
              <div className="grow">
                {edit?.id === i.id
                  ? <div className="actions"><input className="input" style={{ flex: 1 }} value={edit.text} onChange={(e) => setEdit({ id: i.id, text: e.target.value })} aria-label="Новый текст записи" />
                      <Button small onClick={() => call(() => api(`/api/memory/${i.id}`, "PATCH", { scope: i.scope, text: edit.text }), "Заявка на изменение создана").then(() => setEdit(null))}>Отправить</Button>
                      <Button small kind="ghost" onClick={() => setEdit(null)}>Отмена</Button></div>
                  : <>{i.text} <Badge>{KIND[i.kind] ?? i.kind}</Badge> {i.scope === "shared" && <Badge kind="sign">общая</Badge>}</>}
                <div className="meta">версия {i.version} · {fmt(i.updated_at)}</div>
              </div>
              {!guest && !edit && <div className="actions">
                <Button small kind="ghost" onClick={() => setEdit({ id: i.id, text: i.text })}>Изменить</Button>
                <Button small kind="danger" onClick={() => window.confirm("Удалить запись?") && call(() => api(`/api/memory/${i.id}?scope=${i.scope}`, "DELETE"), "Заявка на удаление создана")}>Удалить</Button></div>}
            </div>
          ))}
        </div>
      </Section>
      {!guest && <Section title="Добавить запись">
        <div className="panel form">
          <Field label="Текст"><input className="input" value={text} onChange={(e) => setText(e.target.value)} maxLength={500} /></Field>
          <Field label="Тип"><select className="input" value={kind} onChange={(e) => setKind(e.target.value)}>{Object.entries(KIND).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
          <Button disabled={!text.trim()} onClick={() => call(() => api("/api/memory", "POST", { text, kind }), "Заявка создана: подтвердите её выше").then(() => setText(""))}>Запомнить</Button>
        </div>
      </Section>}
    </Page>
  );
}

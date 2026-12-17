import { useEffect, useState } from "react";
import { ACTION_LABEL, api, fmt, Req } from "../api";
import { useApp } from "../ctx";
import { Button, Page, Section, StatusBadge } from "../design/ui";

type J = { ts: number; actor_name: string; actor: number | null; action: string; status: string; detail: string };

function Run({ r }: { r: Req }) {
  const { me, refresh, notify } = useApp();
  const act = (what: "sign" | "reject") => api(`/api/requests/${r.id}/${what}`, "POST", {}).then(() => { notify(what === "sign" ? "Подтверждено" : "Отклонено"); refresh(); }).catch((e) => notify(e.message));
  const mine = r.initiator === me.tg_id;
  return (
    <div className="panel row request">
      <div className="grow" style={{ display: "grid", gap: 4 }}>
        <div><b>{r.summary}</b> <StatusBadge status={r.status} /></div>
        <div className="meta">{ACTION_LABEL[r.action] ?? r.action} · {fmt(r.created)} · {r.signers.map((s) => s.name || `id ${s.tg_id}`).join(", ")}</div>
        {r.result && <div className={r.status === "failed" ? "error" : "muted"}>{r.result}</div>}
        {r.status === "pending" && <div className="muted">Подписей {r.signers.length} из {r.required}{mine ? ": подтвердить должен другой админ" : ""}</div>}
      </div>
      {r.status === "pending" && (
        <div className="actions">
          {!mine && <Button small onClick={() => window.confirm(`Подтвердить: ${r.summary}?`) && act("sign")}>Подтвердить</Button>}
          <Button small kind="ghost" onClick={() => act("reject")}>{mine ? "Отозвать" : "Отклонить"}</Button>
        </div>
      )}
    </div>
  );
}

export default function Operations() {
  const { requests } = useApp();
  const [j, setJ] = useState<J[]>([]);
  useEffect(() => { api<{ items: J[] }>("/api/journal?limit=100").then((r) => setJ(r.items)); }, [requests]);
  return (
    <Page title="Операции" lead="Что и кто запускал, и чем это закончилось. Секретные значения в журнал не попадают.">
      <Section title="Последние действия">
        {!requests.length && <div className="panel empty">Действий пока нет.</div>}
        <div className="pending-strip">{requests.map((r) => <Run key={r.id} r={r} />)}</div>
      </Section>
      <Section title="Журнал">
        <div className="panel scroll-x"><table>
          <thead><tr><th>Время</th><th>Кто</th><th>Действие</th><th>Итог</th><th>Детали</th></tr></thead>
          <tbody>{j.map((x, i) => <tr key={i}><td>{fmt(x.ts)}</td><td>{x.actor_name || x.actor || "—"}</td><td className="mono">{x.action}</td><td>{x.status}</td><td>{x.detail}</td></tr>)}</tbody>
        </table></div>
      </Section>
    </Page>
  );
}

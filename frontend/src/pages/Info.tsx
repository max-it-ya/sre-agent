import { useEffect, useState } from "react";
import GrantPanel from "./Grant";
import { api, fmt, rub } from "../api";
import { useApp } from "../ctx";
import { Badge, Page, Section, Loading } from "../design/ui";

type Cost = { total_tokens: number; total_cost: number; tokens_today: number; estimated_cost?: number | null; avg_per_1k?: number | null; tariffs_set?: boolean; conversations: { id: string; cost: number; tokens: number }[] };
type J = { ts: string; kind: string; name: string; status: string; actor: number | null; duration_ms: number | null; tokens_in: number | null; tokens_out: number | null; cost: number | null; request_id?: string | null; detail?: string };
const JOURNAL_STATUS: Record<string, string> = { queued: "в очереди", sending: "отправляется", retry: "повтор ожидается", sent: "доставлено", failed: "не доставлено" };

export function Costs() {
  const { me } = useApp();
  const [c, setC] = useState<Cost | null>(null);
  const [j, setJ] = useState<J[]>([]);
  useEffect(() => { api<Cost>("/api/costs").then(setC); if (me.role === "admin") api<{ items: J[] }>("/api/journal").then((r) => setJ(r.items)); }, [me.role]);
  if (!c) return <Loading />;
  return (
    <Page title="Расходы" lead="Токены и стоимость по ответам API провайдера моделей. Каждый вызов агентов и инструментов пишется в журнал без секретов.">
      <div className="panel hero">
        <span className="muted">Всего за всё время</span>
        <div className="version" style={{ fontSize: "clamp(28px,5vw,44px)" }}>{rub(c.total_cost)}</div>
        {c.tariffs_set === false && <p className="muted" style={{ margin: 0 }}>Тарифы моделей не внесены: сумма по старым ценам слотов. Внесите тарифы ниже, и вся история пересчитается.</p>}
        {!!c.estimated_cost && <p className="muted" style={{ margin: 0 }}>В том числе оценка {rub(c.estimated_cost)} для вызовов без тарифа или названия модели — по средней цене {c.avg_per_1k?.toLocaleString("ru-RU", { maximumFractionDigits: 3 })} ₽ за 1k токенов.</p>}
        <div className="actions"><Badge>{c.total_tokens.toLocaleString("ru-RU")} токенов</Badge><Badge>сегодня {c.tokens_today.toLocaleString("ru-RU")}{me.guest_limit ? ` из ${me.guest_limit.toLocaleString("ru-RU")}` : ""}</Badge></div>
      </div>
      {me.role === "admin" && <GrantPanel />}
      <Section title="По диалогам">
        <div className="panel rows">{!c.conversations.length && <div className="empty">Расходов пока нет.</div>}
          {c.conversations.map((x) => <div className="row" key={x.id}><span className="mono">{x.id.slice(0, 8)}</span><span>{x.tokens.toLocaleString("ru-RU")} токенов · {rub(x.cost)}</span></div>)}</div>
      </Section>
      {me.role === "admin" && <Section title="Журнал">
        <div className="panel scroll-x"><table><thead><tr><th>Время</th><th>Вид</th><th>Что</th><th>Итог</th><th>мс</th><th>Токены</th></tr></thead>
          <tbody>{j.map((x, i) => <tr key={i}><td>{fmt(x.ts)}</td><td>{x.kind === "telegram" ? "Уведомление" : x.kind}</td><td className="mono" title={x.detail || undefined}>{x.name}</td><td>{JOURNAL_STATUS[x.status] ?? x.status}</td><td>{x.duration_ms ?? "—"}</td><td>{(x.tokens_in ?? 0) + (x.tokens_out ?? 0) || "—"}</td></tr>)}</tbody></table></div>
      </Section>}
    </Page>
  );
}

import { useEffect, useState } from "react";
import GrantPanel from "./Grant";
import { api, fmt, rub } from "../api";
import { useApp } from "../ctx";
import { Badge, Page, Section, Loading } from "../design/ui";
import type { GrantSection } from "./Grant";

type Cost = { total_tokens: number; total_cost: number; tokens_today: number; estimated_cost?: number | null; avg_per_1k?: number | null; tariffs_set?: boolean; conversations: { id: string; cost: number; tokens: number }[] };
type J = { ts: string; kind: string; name: string; status: string; actor: number | null; duration_ms: number | null; tokens_in: number | null; tokens_out: number | null; cost: number | null; request_id?: string | null; detail?: string };
const JOURNAL_STATUS: Record<string, string> = { queued: "в очереди", sending: "отправляется", retry: "повтор ожидается", sent: "доставлено", failed: "не доставлено" };
type CostTab = "overview" | GrantSection | "dialogs" | "journal";
const COST_TABS: [CostTab, string][] = [
  ["overview", "Сводка"], ["accounts", "Счета гранта"], ["topups", "Пополнения"], ["tariffs", "Тарифы"],
  ["models", "Модели"], ["spend-accounts", "По счетам"], ["people", "По людям"], ["dialogs", "Диалоги"], ["journal", "Журнал"],
];

export function Costs() {
  const { me } = useApp();
  const isAdmin = me.role === "admin";
  const [c, setC] = useState<Cost | null>(null);
  const [j, setJ] = useState<J[]>([]);
  const [tab, setTab] = useState<CostTab>(() => {
    try { const value = localStorage.getItem("costs-tab"); return COST_TABS.some(([id]) => id === value) ? value as CostTab : "overview"; }
    catch { return "overview"; }
  });
  useEffect(() => { api<Cost>("/api/costs").then(setC); if (isAdmin) api<{ items: J[] }>("/api/journal").then((r) => setJ(r.items)); }, [isAdmin]);
  useEffect(() => { if (!isAdmin && !["overview", "dialogs"].includes(tab)) setTab("overview"); }, [isAdmin, tab]);
  if (!c) return <Loading />;
  const tabs = isAdmin ? COST_TABS : COST_TABS.filter(([id]) => id === "overview" || id === "dialogs");
  const pickTab = (id: CostTab) => { setTab(id); try { localStorage.setItem("costs-tab", id); } catch { /* настройки вкладки не запомнятся */ } };
  const grantSection: GrantSection | null = ["accounts", "topups", "tariffs", "models", "spend-accounts", "people"].includes(tab)
    ? tab as GrantSection : tab === "dialogs" && isAdmin ? "dialogs" : null;
  return (
    <Page title="Расходы" lead="Токены и стоимость по ответам API провайдера моделей. Каждый вызов агентов и инструментов пишется в журнал без секретов.">
      <div className="tabs costs-tabs" role="tablist" aria-label="Разделы расходов" onKeyDown={(e) => {
        const index = tabs.findIndex(([id]) => id === tab); const delta = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
        if (delta) { e.preventDefault(); const next = (index + delta + tabs.length) % tabs.length; pickTab(tabs[next][0]); (e.currentTarget.querySelectorAll("button")[next] as HTMLElement).focus(); }
      }}>
        {tabs.map(([id, label]) => <button key={id} type="button" role="tab" id={`cost-tab-${id}`} aria-selected={tab === id} aria-controls="cost-tab-panel" tabIndex={tab === id ? 0 : -1} onClick={() => pickTab(id)}>{label}</button>)}
      </div>
      <div id="cost-tab-panel" className="costs-tab-content" role="tabpanel" aria-labelledby={`cost-tab-${tab}`}>
        {tab === "overview" && <>
          <div className="panel hero">
            <span className="muted">Всего за всё время</span>
            <div className="version" style={{ fontSize: "clamp(28px,5vw,44px)" }}>{rub(c.total_cost)}</div>
            {c.tariffs_set === false && <p className="muted" style={{ margin: 0 }}>Тарифы моделей не внесены: сумма по старым ценам слотов. Внесите тарифы ниже, и вся история пересчитается.</p>}
            {!!c.estimated_cost && <p className="muted" style={{ margin: 0 }}>В том числе оценка {rub(c.estimated_cost)} для вызовов без тарифа или названия модели — по средней цене {c.avg_per_1k?.toLocaleString("ru-RU", { maximumFractionDigits: 3 })} ₽ за 1k токенов.</p>}
            <div className="actions"><Badge>{c.total_tokens.toLocaleString("ru-RU")} токенов</Badge><Badge>сегодня {c.tokens_today.toLocaleString("ru-RU")}{me.guest_limit ? ` из ${me.guest_limit.toLocaleString("ru-RU")}` : ""}</Badge></div>
          </div>
          {isAdmin && <GrantPanel section="overview" />}
        </>}
        {isAdmin && grantSection && tab !== "dialogs" && <GrantPanel section={grantSection} />}
        {tab === "dialogs" && <>
          <Section title="По диалогам">
            <div className="panel rows">{!c.conversations.length && <div className="empty">Расходов пока нет.</div>}
              {c.conversations.map((x) => <div className="row" key={x.id}><span className="mono">{x.id.slice(0, 8)}</span><span>{x.tokens.toLocaleString("ru-RU")} токенов · {rub(x.cost)}</span></div>)}</div>
          </Section>
          {isAdmin && <GrantPanel section="dialogs" />}
        </>}
        {tab === "journal" && isAdmin && <Section title="Журнал">
          <div className="panel scroll-x"><table><thead><tr><th>Время</th><th>Вид</th><th>Что</th><th>Итог</th><th>мс</th><th>Токены</th></tr></thead>
            <tbody>{j.map((x, i) => <tr key={i}><td>{fmt(x.ts)}</td><td>{x.kind === "telegram" ? "Уведомление" : x.kind}</td><td className="mono" title={x.detail || undefined}>{x.name}</td><td>{JOURNAL_STATUS[x.status] ?? x.status}</td><td>{x.duration_ms ?? "—"}</td><td>{(x.tokens_in ?? 0) + (x.tokens_out ?? 0) || "—"}</td></tr>)}</tbody></table></div>
        </Section>}
      </div>
    </Page>
  );
}

import { useCallback, useEffect, useState } from "react";
import { api, fmt } from "../api";
import { useApp } from "../ctx";
import { Badge, Button, DismissibleBanner, Page, Section, Loading } from "../design/ui";

type Step = { op: string; service: string; cmd?: string; repeat?: number; detach?: boolean; memory?: string };
type Scenario = { id: string; title: string; break: Step[]; restore: Step[] };
type Row = { ts: string; name: string; status: string; actor: number | null; detail: { project?: string; steps?: number; error?: string } | null };
type State = { project: string; enabled: boolean; reason?: string; scenarios: Scenario[]; journal: Row[] };

const describe = (s: Step) =>
  s.op === "exec" ? `exec ${s.service}: ${s.cmd}${(s.repeat ?? 1) > 1 ? ` (×${s.repeat})` : ""}${s.detach ? " — в фоне" : ""}`
  : s.op === "update_memory" ? `лимит памяти ${s.service}: ${s.memory}`
  : `${s.op} ${s.service}`;

function Steps({ title, steps }: { title: string; steps: Step[] }) {
  return (
    <div className="steps">
      <div className="meta">{title}</div>
      <ol>{steps.map((s, i) => <li key={i}><code>{describe(s)}</code></li>)}</ol>
    </div>
  );
}

export default function Offender() {
  const { notify, refresh } = useApp();
  const [st, setSt] = useState<State | null>(null);
  const [busy, setBusy] = useState("");
  const load = useCallback(() => { api<State>("/api/offender").then(setSt).catch((e) => notify((e as Error).message)); }, [notify]);
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, [load]);
  const run = async (scenario: string, mode: "break" | "restore") => {
    setBusy(scenario + mode);
    try { await api("/api/offender/run", "POST", { scenario, mode }); notify("Заявка создана: подтвердите её в разделе «Подтверждения»"); refresh(); load(); }
    catch (e) { notify((e as Error).message); } finally { setBusy(""); }
  };
  if (!st) return <Page title="Нарушитель"><Loading /></Page>;
  return (
    <Page title="Нарушитель" lead="Агент, который ломает стенд по сценариям из профиля, чтобы проверить, как дежурный агент разбирает сбои.">
      <DismissibleBanner key={`${st.enabled}:${st.reason ?? ""}`}>
        {st.enabled
          ? <>Работает только против стенда <b>{st.project}</b>. Боевой сервер, панель деплоя и входной Caddy ему недоступны: проект закреплен на хосте. Каждый запуск подтверждает админ.</>
          : <>Нарушитель выключен: {st.reason || "нет проекта стенда"}. Включить его можно в «Настройках».</>}
      </DismissibleBanner>
      <Section title={`Сценарии (${st.scenarios.length})`}>
        {!st.scenarios.length && <div className="panel empty">Сценариев нет. Добавьте раздел <code>chaos_scenarios</code> в профиль проекта.</div>}
        <div className="pending-strip">
          {st.scenarios.map((sc) => (
            <div key={sc.id} className="panel row request">
              <div className="grow" style={{ display: "grid", gap: 6 }}>
                <div><b>{sc.title}</b> <span className="meta">{sc.id}</span></div>
                <details>
                  <summary className="meta">Показать шаги (сухой прогон: ничего не выполняется)</summary>
                  <Steps title="Сломать" steps={sc.break} />
                  <Steps title="Восстановить" steps={sc.restore} />
                </details>
              </div>
              <div className="actions">
                <Button kind="danger" small busy={busy === sc.id + "break"} disabled={!st.enabled} onClick={() => run(sc.id, "break")}>Сломать</Button>
                <Button kind="ghost" small busy={busy === sc.id + "restore"} disabled={!st.enabled} onClick={() => run(sc.id, "restore")}>Восстановить</Button>
              </div>
            </div>
          ))}
        </div>
      </Section>
      <Section title="Журнал нарушителя">
        {!st.journal.length && <div className="panel empty">Запусков пока не было.</div>}
        <div className="pending-strip">
          {st.journal.map((r, i) => (
            <div key={i} className="panel row">
              <div className="grow"><code>{r.name}</code> <span className="meta">{fmt(r.ts)}{r.detail?.steps ? ` · шагов ${r.detail.steps}` : ""}</span>
                {r.detail?.error && <div className="error">{r.detail.error}</div>}</div>
              <Badge kind={r.status === "ok" ? "ok" : r.status === "failed" ? "bad" : "sign"}>{r.status === "ok" ? "выполнено" : r.status === "failed" ? "не удалось" : "ждёт подтверждения"}</Badge>
            </div>
          ))}
        </div>
      </Section>
    </Page>
  );
}

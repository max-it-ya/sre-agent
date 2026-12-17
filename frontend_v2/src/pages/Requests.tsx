import { ACTION_LABEL, api, fmt, Req } from "../api";
import { useApp } from "../ctx";
import { Button, DismissibleBanner, Keys, Page, Section, SignerAvatars, StatusBadge } from "../design/ui";
import { PolicyDiff, PolicyDiffItem } from "../design/PolicyDiff";
import { useState } from "react";

/** Карточка команды (ADR-029): точный текст, каталог, срок и причина. Агент мог получить эту команду из недоверенного лога, поэтому читайте целиком. */
function Command({ p }: { p: Record<string, unknown> }) {
  return (
    <div className="cmd">
      <pre className="cmd-text" tabIndex={0} aria-label="Текст команды">{String(p.command ?? "")}</pre>
      <div className="meta">Каталог {String(p.cwd ?? "/tmp")} · не дольше {String(p.timeout ?? 60)} с{p.reason ? ` · причина: ${String(p.reason)}` : ""}</div>
      <div className="meta">Подтверждение действует один раз и только на этот текст. Команда может быть подсказана строкой из лога: проверьте её, прежде чем разрешить.</div>
    </div>
  );
}

/** Публичный текст для статус-сайта (ADR-038): показывается ровно то, что увидят посетители; правка = новая заявка. */
function PublicReport({ p }: { p: Record<string, unknown> }) {
  return (
    <div className="cmd">
      <blockquote className="public-text">{String(p.text ?? "")}</blockquote>
      <div className="meta">Компонент статус-сайта: {String(p.component ?? "")}. Текст увидят все посетители публичной страницы. Если нужна правка, попросите агента переписать: появится новая заявка, эта отклонится.</div>
    </div>
  );
}

function ChaosSteps({ p }: { p: Record<string, unknown> }) {
  const steps = (Array.isArray(p.steps) ? p.steps : []) as { op: string; service: string; cmd?: string; repeat?: number; memory?: string }[];
  const line = (s: (typeof steps)[number]) => s.op === "exec" ? `exec ${s.service}: ${s.cmd}${(s.repeat ?? 1) > 1 ? ` (×${s.repeat})` : ""}` : s.op === "update_memory" ? `лимит памяти ${s.service}: ${s.memory}` : `${s.op} ${s.service}`;
  return (
    <div className="steps">
      <div className="meta">Проект стенда {String(p.project ?? "")}. Шаги выполнятся по порядку, подтверждение действует на эти шаги и один раз:</div>
      <ol>{steps.map((s, i) => <li key={i}><code>{line(s)}</code></li>)}</ol>
    </div>
  );
}

/** Заявка «в чате» (ADR-042): автоапрув отказал, решает человек прямо в диалоге; во вкладке подтверждений она не показывается. */
export const isInline = (r: Req) => r.params?.inline === true;

export function RequestCard({ r, inChat = false }: { r: Req; inChat?: boolean }) {
  const { me, refresh, notify } = useApp();
  const [busy, setBusy] = useState(false);
  const inline = isInline(r);
  const mine = r.signers.some((s) => s.tg_id === me.tg_id);
  const notificationLabel: Record<string, string> = { queued: "в очереди", sending: "отправляется", retry: "первая отправка не удалась, ожидается повтор", sent: "доставлено", failed: "не доставлено" };
  const policyDiff = Array.isArray(r.params.policy_diff) ? r.params.policy_diff as PolicyDiffItem[] : [];
  const act = async (path: string, ok: string) => { setBusy(true); try { await api(`/api/requests/${r.id}/${path}`, "POST", {}); notify(ok); } catch (e) { notify((e as Error).message); } finally { setBusy(false); refresh(); } };
  return (
    <div className={`panel row request ${r.status === "pending" ? "pending" : ""}`}>
      <div className="grow" style={{ display: "grid", gap: 6 }}>
        <div className="request-heading"><b>{r.summary}</b>
          {r.status === "pending"
            ? <span className="request-signers"><span className="muted signer-need">Нужно {r.required} {r.required === 1 ? "подтверждение" : r.required >= 2 && r.required <= 4 ? "подтверждения" : "подтверждений"}{r.signers.length > 0 ? ` · собрано ${r.signers.length}` : ""}</span><SignerAvatars req={r} /></span>
            : <StatusBadge status={r.status} />}
        </div>
        <div className="meta">{ACTION_LABEL[r.action] ?? r.action} · {fmt(r.created)}{r.conversation_id && !inChat && <> · <a href={`#/?conversation=${r.conversation_id}`}>открыть чат</a></>}</div>
        {inline && r.status === "pending" && <div className="meta">Автоматически подтвердить не удалось — решите сами. Причину отказа агент написал в чате.</div>}
        {r.action === "shell_exec" && <Command p={r.params} />}
        {r.action === "chaos_run" && <ChaosSteps p={r.params} />}
        {r.action === "publish_report" && <PublicReport p={r.params} />}
        {r.status === "pending" && r.action.startsWith("memory_") && typeof r.params.text === "string" && (
          <div>
            <div>{r.params.text}</div>
            <div className="meta">{r.params.ttl_days === null ? "Бессрочно" : `Срок после подтверждения — ${r.params.ttl_days ?? 30} дн.`}</div>
          </div>
        )}
        {r.action === "policy_set" && <PolicyDiff items={policyDiff} />}
        {r.status !== "pending" && <Keys req={r} />}
        {r.notification_status && Object.keys(r.notification_status).length > 0 && <div className="meta">Telegram: {Object.entries(r.notification_status).map(([status, count]) => `${notificationLabel[status] ?? status} — ${count}`).join(", ")}</div>}
        {r.result && <div className={r.status === "failed" ? "error" : "muted"}>{r.result}</div>}
      </div>
      {r.status === "pending" && me.role !== "guest" && (
        <div className="actions">
          <Button kind="sign" small busy={busy} disabled={mine} title={mine ? "Вы уже подтвердили: нужен другой человек" : ""} onClick={() => act("sign", inline ? "Разрешено" : "Подтверждено")}>{inline ? "Разрешить" : r.action === "shell_exec" ? "Разрешить один раз" : "Подтвердить"}</Button>
          <Button kind="danger" small busy={busy} onClick={() => act("reject", inline ? "Запрещено" : "Отклонено")}>{inline ? "Запретить" : "Отклонить"}</Button>
        </div>
      )}
    </div>
  );
}

export default function Requests() {
  const { requests: all, me } = useApp();
  const requests = all.filter((r) => !isInline(r));
  const pending = requests.filter((r) => r.status === "pending");
  return (
    <Page title="Подтверждения" lead="Любое изменяющее действие выполняется только после подтверждения людей. По умолчанию хватает подтверждения одного админа. Больше подписей можно потребовать в «Настройки → Сколько нужно подтверждений»: двое юзеров друг друга не подтвердят.">
      {me.role === "guest" && <DismissibleBanner>Гость-проверяющий не подтверждает действия, но видит, как устроен процесс.</DismissibleBanner>}
      <Section title={`Ждут подтверждения (${pending.length})`}>
        {!pending.length && <div className="panel empty">Заявок нет.</div>}
        <div className="pending-strip">{pending.map((r) => <RequestCard key={r.id} r={r} />)}</div>
      </Section>
      <Section title="История">
        <div className="pending-strip">{requests.filter((r) => r.status !== "pending").map((r) => <RequestCard key={r.id} r={r} />)}</div>
      </Section>
    </Page>
  );
}

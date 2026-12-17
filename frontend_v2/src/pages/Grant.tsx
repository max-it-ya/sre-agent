import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import { Badge, Button, DismissibleBanner, Field, IconButton, Section } from "../design/ui";

type Topup = { id: number; day: string; amount: number; note: string; account: number };
type Account = { id: number; name: string; enabled: boolean; has_key: boolean; key_mask: string; folder_id: string; position: number; topups_total: number; adjustment: number;
  spent: { total: number; today: number; d7: number; d30: number }; balance: number };
type Stat = { calls: number; tokens: number; cost: number };
type Stats = { people: (Stat & { actor: number; name: string })[]; dialogs: (Stat & { id: string })[] };
type Tariff = { id: number; model: string; price_in: number; price_out: number; price_cache: number | null; valid_from: string };
type Suggestion = { price_in: number; price_out: number; price_cache: number };
type Seen = { model: string; calls: number; has_tariff: boolean; suggestion: Suggestion | null };
type ModelCost = { model: string; calls: number; tokens_in: number; tokens_out: number; cached: number; cost: number; priced: boolean };
export type GrantView = {
  enabled: boolean; level: "off" | "ok" | "warn" | "stop"; blocked: boolean; unblock_until: number | null;
  thresholds: { warn: number; stop: number; resume: number }; not_ready: string[];
  spent: { total: number; today: number; d7: number; d30: number }; topups_total: number; adjustment: number; balance: number;
  models: ModelCost[]; missing_tariffs: string[]; topups: Topup[]; tariffs: Tariff[]; seen_models: Seen[];
  accounts: Account[]; active_account: number | null; stats: Stats; keys_ready: boolean;
};

const rub = (v: number) => `${v.toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ₽`;
const num = (v: number) => v.toLocaleString("ru-RU");
const LEVEL: Record<string, { text: string; kind?: "ok" | "bad" | "sign" }> = {
  off: { text: "контроль выключен" }, ok: { text: "в норме", kind: "ok" }, warn: { text: "заканчивается", kind: "sign" }, stop: { text: "исчерпан, агенты отключены", kind: "bad" },
};

/** Остаток гранта и плашка у шкалы: доля остатка от всех пополнений, отметки порогов блока и предупреждения. */
function Meter({ v }: { v: GrantView }) {
  const total = Math.max(v.topups_total, 1);
  const pct = (x: number) => `${Math.min(100, Math.max(0, (x / total) * 100))}%`;
  return (
    <div className="grant-meter" role="img" aria-label={`Остаток ${rub(v.balance)} из ${rub(v.topups_total)}`}>
      <i className={`grant-fill ${v.level}`} style={{ width: pct(v.balance) }} />
      <b className="grant-mark" style={{ left: pct(v.thresholds.stop) }} title={`Блок: ${v.thresholds.stop} ₽`} />
      <b className="grant-mark" style={{ left: pct(v.thresholds.warn) }} title={`Предупреждение: ${v.thresholds.warn} ₽`} />
    </div>
  );
}

export type GrantSection = "overview" | "accounts" | "topups" | "tariffs" | "models" | "spend-accounts" | "people" | "dialogs";

export default function GrantPanel({ section }: { section: GrantSection }) {
  const { notify, refresh } = useApp();
  const [v, setV] = useState<GrantView | null>(null);
  const [busy, setBusy] = useState("");
  const [topup, setTopup] = useState({ amount: "", note: "", day: "", account: "" });
  const [newFolder, setNewFolder] = useState<Record<number, string>>({});
  const [acc, setAcc] = useState({ name: "", key: "", folder: "" });
  const [newKey, setNewKey] = useState<Record<number, string>>({});
  const [reconAcc, setReconAcc] = useState("");
  const [bal, setBal] = useState("");
  const [t, setT] = useState({ model: "", price_in: "", price_out: "", price_cache: "", valid_from: "" });
  const load = useCallback(() => api<GrantView>("/api/grant").then(setV).catch(() => setV(null)), []);
  useEffect(() => { void load(); const i = setInterval(load, 60000); return () => clearInterval(i); }, [load]);

  const send = async (key: string, path: string, body?: unknown, done = "Заявка создана: подтвердите её в разделе «Подтверждения»") => {
    setBusy(key);
    try { await api(path, "POST", body); notify(done); refresh(); await load(); } catch (e) { notify((e as Error).message); } finally { setBusy(""); }
  };
  const ledger = (key: string, body: Record<string, unknown>) => send(key, "/api/grant/ledger", body);

  if (!v) return null;
  const s = v.spent;
  const lvl = LEVEL[v.level] ?? LEVEL.off;
  return (
    <>
      {section === "overview" && v.blocked && <DismissibleBanner className="bad grant-stop" role="alert">
        <div><b>Грант закончился, агенты отключены.</b> Вызовы моделей не выполняются. Статус, логи, заявки и ручные перезапуски работают.</div>
        <Button kind="danger" small busy={busy === "unblock"} onClick={() => send("unblock", "/api/grant/unblock")}>Снять блок на 24 часа</Button>
        <div className="muted wide">Заявка с подтверждением админа. Если на стороне Яндекса грант действительно закончился, вызовы всё равно могут отклоняться.</div>
      </DismissibleBanner>}
      {section === "overview" && !v.enabled && <DismissibleBanner role="status">
        <b>Контроль гранта выключен.</b> Включить его можно в «Настройках → Контроль гранта» после первого пополнения и тарифов для всех моделей.
        {v.not_ready.length > 0 && <ul className="grant-need">{v.not_ready.map((m) => <li key={m}>{m}</li>)}</ul>}
      </DismissibleBanner>}

      {section === "overview" && <Section title="Всего по счетам" aside={<Badge kind={lvl.kind}>{lvl.text}</Badge>}>
        <div className="panel hero">
          <span className="muted">Остаток по всем счетам</span>
          <div className="version">{rub(v.balance)}</div>
          <Meter v={v} />
          <div className="muted">Блок ниже {v.thresholds.stop} ₽ · предупреждение ниже {v.thresholds.warn} ₽ · блок снимается от {v.thresholds.resume} ₽</div>
          <div className="grant-stats">
            <div><span className="muted">Всего выдано</span><b>{rub(v.topups_total)}</b></div>
            <div><span className="muted">Полная цена</span><b>{rub(s.total)}</b></div>
            <div><span className="muted">Корректировка</span><b>{rub(v.adjustment)}</b></div>
            <div><span className="muted">Сегодня</span><b>{rub(s.today)}</b></div>
            <div><span className="muted">7 дней</span><b>{rub(s.d7)}</b></div>
            <div><span className="muted">30 дней</span><b>{rub(s.d30)}</b></div>
          </div>
          <p className="muted" style={{ margin: 0 }}>Расчёт оценочный: токены из журнала вызовов умножены на тарифы. Остаток = пополнения − полная цена + корректировка. Сверьте его с консолью Яндекса.</p>
        </div>
      </Section>}

      {section === "accounts" && <Section title="Счета гранта" aside={<Badge>{v.accounts.filter((a) => a.enabled).length} из {v.accounts.length} включено</Badge>}>
        <div className="grant-stack panel">
        <p className="grant-intro muted">Работает первый по порядку включённый счёт с остатком. Когда остаток падает ниже порога блока, агенты сами переходят на следующий счёт; блок включается, когда исчерпаны все.</p>
        <div className="grant-part rows">
          {v.accounts.map((a) => <div className="row grant-account" key={a.id}>
            <span className="grow">
              <b>{a.name}</b> {a.id === v.active_account && <Badge kind="ok">работает</Badge>} {!a.enabled && <Badge>выключен</Badge>}
              <span className="meta"> · ключ: {a.has_key ? a.key_mask : "из окружения (YANDEX_API_KEY)"} · каталог: {a.folder_id || "из окружения"}</span>
              <span className="meta"> · остаток {rub(a.balance)} · выдано {rub(a.topups_total)} · сегодня {rub(a.spent.today)}, 7 дн. {rub(a.spent.d7)}, 30 дн. {rub(a.spent.d30)}</span>
            </span>
            <input className="input mono" type="password" autoComplete="off" placeholder="Новый ключ" aria-label={`Новый ключ счёта ${a.name}`} style={{ maxWidth: 180 }}
              value={newKey[a.id] ?? ""} onChange={(e) => setNewKey({ ...newKey, [a.id]: e.target.value })} />
            <input className="input mono" placeholder="ID каталога" aria-label={`ID каталога счёта ${a.name}`} style={{ maxWidth: 160 }}
              value={newFolder[a.id] ?? ""} onChange={(e) => setNewFolder({ ...newFolder, [a.id]: e.target.value })} />
            <Button kind="ghost" small disabled={!(a.id in newFolder) || newFolder[a.id] === a.folder_id} busy={busy === `d${a.id}`}
              onClick={() => ledger(`d${a.id}`, { op: "account_update", account: a.id, folder_id: newFolder[a.id] }).then(() => setNewFolder({}))}>Сменить каталог</Button>
            <Button kind="ghost" small disabled={!newKey[a.id] || !v.keys_ready} busy={busy === `k${a.id}`}
              onClick={() => ledger(`k${a.id}`, { op: "account_update", account: a.id, key: newKey[a.id] }).then(() => setNewKey({ ...newKey, [a.id]: "" }))}>Заменить ключ</Button>
            {a.id !== v.accounts[0].id && <Button kind="ghost" small busy={busy === `f${a.id}`}
              onClick={() => ledger(`f${a.id}`, { op: "account_update", account: a.id, position: Math.min(...v.accounts.map((x) => x.position)) - 1 })}>Сделать первым</Button>}
            <IconButton kind="ghost" small icon="power" label={`${a.enabled ? "Выключить" : "Включить"} счёт ${a.name}`} busy={busy === `e${a.id}`} onClick={() => ledger(`e${a.id}`, { op: "account_update", account: a.id, enabled: !a.enabled })} />
            {a.id !== 1 && <IconButton kind="ghost" small icon="trash" label={`Удалить счёт ${a.name}`} busy={busy === `x${a.id}`} onClick={() => ledger(`x${a.id}`, { op: "account_delete", account: a.id })} />}
          </div>)}
        </div>
        <div className="grant-part form">
          <Field label="Название нового счёта"><input className="input" value={acc.name} maxLength={60} onChange={(e) => setAcc({ ...acc, name: e.target.value })} placeholder="Грант 2" /></Field>
          <Field label="Ключ доступа к модели (Yandex AI Studio)"><input className="input mono" type="password" autoComplete="off" value={acc.key} onChange={(e) => setAcc({ ...acc, key: e.target.value })} /></Field>
          <Field label="ID каталога Yandex Cloud (если отличается от основного)"><input className="input mono" autoComplete="off" value={acc.folder} onChange={(e) => setAcc({ ...acc, folder: e.target.value })} placeholder="b1g…" /></Field>
          <Button busy={busy === "acc"} disabled={!acc.name || !acc.key || !v.keys_ready}
            onClick={() => ledger("acc", { op: "account_add", name: acc.name, key: acc.key, folder_id: acc.folder.trim() }).then(() => setAcc({ name: "", key: "", folder: "" }))}>Добавить счёт</Button>
          <p className="muted wide" style={{ margin: 0 }}>{v.keys_ready
            ? "Ключ шифруется до создания заявки, в интерфейсе остаётся только его начало. Прочитать значение потом нельзя: чтобы сменить, введите новый."
            : "Ключи счетов сохранить нельзя: не задан SECRETS_ENCRYPTION_KEY (16 символов и больше)."}</p>
        </div>
        </div>
      </Section>}

      {section === "topups" && <Section title="Пополнения">
        <div className="grant-stack panel">
        <div className="grant-part rows">
          {!v.topups.length && <div className="empty">Пополнений пока нет. Внесите сумму гранта из консоли Яндекса.</div>}
          {v.topups.map((x) => <div className="row" key={x.id}>
            <span className="grow">{rub(x.amount)} <span className="meta">· {v.accounts.find((a) => a.id === x.account)?.name ?? `счёт №${x.account}`} · {x.day}{x.note ? ` · ${x.note}` : ""}</span></span>
            <IconButton kind="ghost" small icon="trash" label={`Удалить пополнение ${x.day} на ${rub(x.amount)}`} busy={busy === `d${x.id}`} onClick={() => ledger(`d${x.id}`, { op: "delete_topup", id: x.id })} />
          </div>)}
        </div>
        <div className="grant-part form">
          <Field label="Счёт"><select className="input" value={topup.account} onChange={(e) => setTopup({ ...topup, account: e.target.value })}>
            <option value="">{v.accounts[0]?.name ?? "Основной"} (первый)</option>
            {v.accounts.slice(1).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></Field>
          <Field label="Сумма, ₽"><input className="input" inputMode="decimal" value={topup.amount} onChange={(e) => setTopup({ ...topup, amount: e.target.value })} /></Field>
          <Field label="Дата (пусто — сегодня)"><input className="input" type="date" value={topup.day} onChange={(e) => setTopup({ ...topup, day: e.target.value })} /></Field>
          <Field label="Комментарий"><input className="input" value={topup.note} maxLength={200} onChange={(e) => setTopup({ ...topup, note: e.target.value })} /></Field>
          <Button busy={busy === "topup"} disabled={!topup.amount} onClick={() => ledger("topup", { op: "topup", amount: topup.amount, note: topup.note, day: topup.day || undefined, account: topup.account ? Number(topup.account) : undefined }).then(() => setTopup({ amount: "", note: "", account: topup.account, day: "" }))}>Внести пополнение</Button>
        </div>
        <div className="grant-part form">
          <Field label="Счёт для сверки"><select className="input" value={reconAcc} onChange={(e) => setReconAcc(e.target.value)}>
            <option value="">{v.accounts[0]?.name ?? "Основной"} (первый)</option>
            {v.accounts.slice(1).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></Field>
          <Field label="Остаток в консоли Яндекса, ₽"><input className="input" inputMode="decimal" value={bal} onChange={(e) => setBal(e.target.value)} /></Field>
          <Button kind="ghost" busy={busy === "recon"} disabled={!bal} onClick={() => ledger("recon", { op: "reconcile", balance: bal, account: reconAcc ? Number(reconAcc) : undefined }).then(() => setBal(""))}>Сверить</Button>
          <p className="muted wide" style={{ margin: 0 }}>Разница с расчётом запишется как корректировка. История пополнений не меняется.</p>
        </div>
        </div>
      </Section>}

      {section === "tariffs" && <Section title="Тарифы, ₽ за 1000 токенов">
        <div className="grant-stack panel">
        {v.missing_tariffs.length > 0 && <DismissibleBanner key={v.missing_tariffs.join("|")} role="status" style={{ marginBottom: 12 }}>
          Нет тарифа для моделей: <b>{v.missing_tariffs.join(", ")}</b>. Пока тарифа нет, расход занижен, а контроль гранта не включится.</DismissibleBanner>}
        <div className="grant-part scroll-x"><table><thead><tr><th>Модель</th><th>Вход</th><th>Исход</th><th>Кеш</th><th>Действует с</th><th /></tr></thead>
          <tbody>{!v.tariffs.length && <tr><td colSpan={6} className="muted">Тарифов нет.</td></tr>}
            {v.tariffs.map((x) => <tr key={x.id}><td className="mono">{x.model}</td><td>{x.price_in}</td><td>{x.price_out}</td><td>{x.price_cache ?? "как вход"}</td><td>{x.valid_from}</td>
              <td><IconButton kind="ghost" small icon="trash" label={`Удалить тариф ${x.model}`} busy={busy === `t${x.id}`} onClick={() => ledger(`t${x.id}`, { op: "delete_tariff", id: x.id })} /></td></tr>)}</tbody></table></div>
        {v.seen_models.filter((m) => !m.has_tariff).length > 0 && <div className="grant-part rows">
          {v.seen_models.filter((m) => !m.has_tariff).map((m) => <div className="row" key={m.model}>
            <span className="grow"><span className="mono">{m.model}</span> <span className="meta">· вызовов: {num(m.calls)}{m.suggestion ? ` · подсказка: ${m.suggestion.price_in} / ${m.suggestion.price_out} / ${m.suggestion.price_cache}` : ""}</span></span>
            <Button kind="ghost" small onClick={() => setT({ model: m.model, price_in: String(m.suggestion?.price_in ?? ""), price_out: String(m.suggestion?.price_out ?? ""), price_cache: String(m.suggestion?.price_cache ?? ""), valid_from: "" })}>Заполнить</Button>
          </div>)}
        </div>}
        <div className="grant-part form">
          <Field label="Название модели"><input className="input mono" value={t.model} onChange={(e) => setT({ ...t, model: e.target.value })} placeholder="deepseek-v4.1-flash/latest" /></Field>
          <Field label="Вход"><input className="input" inputMode="decimal" value={t.price_in} onChange={(e) => setT({ ...t, price_in: e.target.value })} /></Field>
          <Field label="Исход"><input className="input" inputMode="decimal" value={t.price_out} onChange={(e) => setT({ ...t, price_out: e.target.value })} /></Field>
          <Field label="Кеш (пусто — как вход)"><input className="input" inputMode="decimal" value={t.price_cache} onChange={(e) => setT({ ...t, price_cache: e.target.value })} /></Field>
          <Field label="Действует с (пусто — сегодня; более ранние вызовы считаются по первому тарифу)"><input className="input" type="date" value={t.valid_from} onChange={(e) => setT({ ...t, valid_from: e.target.value })} /></Field>
          <Button busy={busy === "tariff"} disabled={!t.model || !t.price_in || !t.price_out}
            onClick={() => ledger("tariff", { op: "tariff", model: t.model, price_in: t.price_in, price_out: t.price_out, price_cache: t.price_cache || null, valid_from: t.valid_from || undefined })
              .then(() => setT({ model: "", price_in: "", price_out: "", price_cache: "", valid_from: "" }))}>Сохранить тариф</Button>
        </div>
        </div>
      </Section>}

      {section === "models" && <Section title="Расход по моделям">
        <div className="panel scroll-x"><table><thead><tr><th>Модель</th><th>Вызовов</th><th>Вход</th><th>Из них кеш</th><th>Исход</th><th>Цена</th></tr></thead>
          <tbody>{!v.models.length && <tr><td colSpan={6} className="muted">Вызовов моделей пока нет.</td></tr>}
            {v.models.map((m) => <tr key={m.model}><td className="mono">{m.model}{!m.priced && <> <Badge kind="sign">нет тарифа</Badge></>}</td><td>{num(m.calls)}</td><td>{num(m.tokens_in)}</td><td>{num(m.cached)}</td><td>{num(m.tokens_out)}</td><td>{rub(m.cost)}</td></tr>)}</tbody></table></div>
      </Section>}
      {section === "spend-accounts" && <Section title="Расход по счетам">
        <div className="panel scroll-x"><table><thead><tr><th>Счёт</th><th>Выдано</th><th>Расход всего</th><th>Сегодня</th><th>7 дней</th><th>30 дней</th><th>Остаток</th></tr></thead>
          <tbody>{v.accounts.map((a) => <tr key={a.id}><td>{a.name}</td><td>{rub(a.topups_total)}</td><td>{rub(a.spent.total)}</td><td>{rub(a.spent.today)}</td><td>{rub(a.spent.d7)}</td><td>{rub(a.spent.d30)}</td><td><b>{rub(a.balance)}</b></td></tr>)}
            <tr><td><b>Все счета</b></td><td><b>{rub(v.topups_total)}</b></td><td><b>{rub(s.total)}</b></td><td><b>{rub(s.today)}</b></td><td><b>{rub(s.d7)}</b></td><td><b>{rub(s.d30)}</b></td><td><b>{rub(v.balance)}</b></td></tr></tbody></table></div>
      </Section>}

      {section === "people" && <Section title="Расход по людям">
        <div className="panel scroll-x"><table><thead><tr><th>Кто</th><th>Вызовов</th><th>Токенов</th><th>Цена</th></tr></thead>
          <tbody>{!v.stats.people.length && <tr><td colSpan={4} className="muted">Вызовов пока нет.</td></tr>}
            {v.stats.people.map((x) => <tr key={x.actor}><td>{x.name}</td><td>{num(x.calls)}</td><td>{num(x.tokens)}</td><td>{rub(x.cost)}</td></tr>)}</tbody></table></div>
      </Section>}

      {section === "dialogs" && <Section title="Расход по диалогам и запросам">
        <div className="panel scroll-x"><table><thead><tr><th>Диалог или запрос</th><th>Вызовов</th><th>Токенов</th><th>Цена</th></tr></thead>
          <tbody>{!v.stats.dialogs.length && <tr><td colSpan={4} className="muted">Вызовов пока нет.</td></tr>}
            {v.stats.dialogs.map((x) => <tr key={x.id}><td className="mono">{x.id}</td><td>{num(x.calls)}</td><td>{num(x.tokens)}</td><td>{rub(x.cost)}</td></tr>)}</tbody></table></div>
        <p className="muted" style={{ margin: "8px 0 0" }}>Показаны 30 самых дорогих.</p>
      </Section>}
    </>
  );
}

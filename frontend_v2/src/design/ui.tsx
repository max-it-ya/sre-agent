import { AlertTriangle, Archive, ArrowUp, Bell01, Check, CheckSquare, ChevronDown, ChevronLeft, ChevronRight, ChevronUp, Clock, CurrencyDollarCircle, Database01, Download01, DotsVertical, Edit01, File05, Link01, LogOut01, MessageChatSquare, Moon01, Paperclip, Pin01, Plus, Power01, ReverseLeft, SearchLg, Settings01, StopSquare, Sun, Trash01, Upload01, Users01, XClose, Zap } from "@untitledui/icons";
import { CitePill } from "./Source";
import { CSSProperties, Fragment, ReactNode, useMemo, useState } from "react";
import qrcode from "qrcode-generator";
import { Button as GButton, Label } from "@gravity-ui/uikit";
import { Req, STATUS_LABEL, TraceItem } from "../api";
import "@fontsource-variable/inter";
import "@fontsource/roboto-mono/400.css";
import "@gravity-ui/uikit/styles/styles.css";
import "./tokens.css";
import "./gravity.css";
import "./ui.css";
import "./redesign.css";

export const Page = ({ title, lead, children }: { title: string; lead?: string; children: ReactNode }) => (
  <div className="page"><div className="page-head"><h1>{title}</h1>{lead && <p>{lead}</p>}</div>{children}</div>
);
export function DismissibleBanner({ children, className = "", role, style }: { children: ReactNode; className?: string; role?: "alert" | "status"; style?: CSSProperties }) {
  const [visible, setVisible] = useState(true);
  if (!visible) return null;
  return <div className={`banner is-dismissible ${className}`.trim()} role={role} style={style}>
    {children}
    <button type="button" className="banner-dismiss" aria-label="Закрыть уведомление" title="Закрыть уведомление" onClick={() => setVisible(false)}><Icon name="close" /></button>
  </div>;
}
export const Section = ({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) => (
  <section className="section"><header><h2>{title}</h2>{aside}</header>{children}</section>
);
export const Badge = ({ kind, children }: { kind?: "ok" | "bad" | "sign"; children: ReactNode }) => (
  <Label className="app-badge" size="s" theme={kind === "ok" ? "success" : kind === "bad" ? "danger" : kind === "sign" ? "warning" : "normal"}>{children}</Label>
);
export const Led = ({ ok }: { ok: boolean | null }) => <span className={`led ${ok === null ? "" : ok ? "ok" : "bad"}`} aria-hidden />;

const VIEW = { ghost: "outlined", danger: "outlined-danger", sign: "action" } as const;
export function Button({ kind, small, busy, className, children, ...rest }: Omit<React.ButtonHTMLAttributes<HTMLButtonElement>, "type"> & { kind?: "ghost" | "danger" | "sign"; small?: boolean; busy?: boolean; type?: "button" | "submit" }) {
  // У вида `sign` (янтарная подпись) нет пары в Gravity: без своего класса кнопка выглядела бы как основная.
  const cls = [kind === "sign" ? "btn-sign" : "", className ?? ""].join(" ").trim();
  return <GButton {...rest} className={cls || undefined} view={kind ? VIEW[kind] : "action"} size={small ? "m" : "l"} disabled={rest.disabled} loading={busy}>{children}</GButton>;
}
export function IconButton({ icon, label, className, kind, small: _small, busy, disabled, ...rest }: Omit<React.ButtonHTMLAttributes<HTMLButtonElement>, "type" | "children"> & { icon: string; label: string; kind?: "ghost" | "danger" | "sign"; small?: boolean; busy?: boolean }) {
  return <button {...rest} type="button" className={`icon-action ${kind === "danger" ? "is-danger" : ""} ${busy ? "is-busy" : ""} ${className ?? ""}`} aria-label={label} title={label} aria-busy={busy || undefined} disabled={disabled || busy}>
    <Icon name={icon} />
  </button>;
}
export const Field = ({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) => <div className="field"><label>{label}</label>{children}{hint && <small className="field-hint">{hint}</small>}</div>;

/** Кружок-аватарка: картинка, если задана, иначе инициалы имени; пустой — место ещё не подписанта. */
export function Avatar({ name, src, size = 28, empty = false }: { name?: string; src?: string | null; size?: number; empty?: boolean }) {
  const initials = (name ?? "").split(/[\s-]+/).filter(Boolean).slice(0, 2).map((w) => w[0]!.toUpperCase()).join("");
  return (
    <span className={`avatar ${empty ? "is-empty" : ""}`} style={{ width: size, height: size, fontSize: Math.max(7, Math.round(size * 0.36)) }} title={empty ? undefined : name} aria-hidden={empty || undefined}>
      {src ? <img src={src} alt="" /> : initials}
    </span>
  );
}

/** Кружки подписантов у заголовка: заполненные — подписали, пунктирные — ещё ждут. */
export function SignerAvatars({ req }: { req: Req }) {
  const slots = Array.from({ length: Math.max(req.required, req.signers.length) });
  const names = req.signers.map((s) => s.name || `id ${s.tg_id}`);
  const size = slots.length <= 1 ? 22 : slots.length === 2 ? 20 : slots.length === 3 ? 18 : 16;
  return (
    <span className="signer-slots" title={names.length ? `Уже подтвердили: ${names.join(", ")}` : `Нужно подтверждений: ${req.required}`} aria-label={`Подтверждений ${req.signers.length} из ${req.required}`}>
      {slots.map((_, i) => { const s = req.signers[i]; return <Avatar key={i} name={s ? s.name || undefined : undefined} empty={!s} size={size} />; })}
    </span>
  );
}

/** Двойной ключ: слоты подтверждений заполняются по мере подписей. */
export function Keys({ req }: { req: Req }) {
  const slots = Array.from({ length: Math.max(req.required, req.signers.length) });
  return (
    <div className="keys" aria-label={`Подтверждений ${req.signers.length} из ${req.required}`}>
      {slots.map((_, i) => {
        const s = req.signers[i];
        return <span key={i} className={`key ${s ? "filled" : ""}`}><Avatar name={s ? s.name || undefined : undefined} empty={!s} size={18} />{s ? (s.name || `id ${s.tg_id}`) + (s.role === "admin" ? " · админ" : "") : "ждёт подписи"}</span>;
      })}
      <span className="muted">{Math.min(req.signers.length, req.required)} из {req.required}</span>
    </div>
  );
}
export const StatusBadge = ({ status }: { status: string }) => (
  <Badge kind={status === "done" ? "ok" : status === "failed" || status === "rejected" ? "bad" : status === "pending" ? "sign" : undefined}>{STATUS_LABEL[status] ?? status}</Badge>
);

/** Критичность инцидента (ADR-055): красный — срочно, жёлтый — важно, зелёный — подождёт. Оценку ставит агент. */
export const SEVERITY: Record<string, [string, "ok" | "bad" | "sign"]> = {
  red: ["срочно", "bad"], yellow: ["важно", "sign"], green: ["подождёт", "ok"],
};
export const SeverityBadge = ({ severity }: { severity?: string | null }) =>
  severity && SEVERITY[severity] ? <Badge kind={SEVERITY[severity][1]}>{SEVERITY[severity][0]}</Badge> : null;

/** «Что делал агент» (ADR-037): вызовы инструментов с аргументами, запросы подтверждения и их исходы. Секреты замаскированы сервером. */
export function Trace({ items, requests }: { items: TraceItem[]; requests: Req[] }) {
  if (!items.length) return null;
  return (
    <details className="trace">
      <summary>Что делал агент ({items.length})</summary>
      <ol>
        {items.map((t, i) => {
          const r = t.request_id ? requests.find((x) => x.id === t.request_id) : undefined;
          const args = t.args && Object.keys(t.args).length ? JSON.stringify(t.args) : "";
          return (
            <li key={i}>
              {t.type === "request"
                ? <><b>Запросил подтверждение</b> ({t.title}), заявка <code>{t.request_id}</code>{r && <> <StatusBadge status={r.status} />{r.signers.length > 0 && <span className="muted"> · подтвердил: {r.signers.map((g) => g.name || g.tg_id).join(", ")}</span>}</>}</>
                : <><b>Вызвал</b> <code>{t.name}</code>{!t.ok && <span className="error"> · ошибка</span>}</>}
              {args && <pre className="trace-args" tabIndex={0} aria-label="Аргументы вызова">{args}</pre>}
              {t.result && <details><summary>Результат</summary><pre className="trace-args" tabIndex={0}>{t.result}</pre></details>}
            </li>
          );
        })}
      </ol>
    </details>
  );
}

/** QR рисуется в браузере: ссылка с токеном входа не уходит на сторонние сервисы. */
export function QR({ value, size = 184, label, logo, busy }: { value: string; size?: number; label: string; logo?: boolean; busy?: boolean }) {
  const { n, d } = useMemo(() => {
    const q = qrcode(0, "Q"); q.addData(value); q.make();
    const n = q.getModuleCount(); let d = "";
    for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) if (q.isDark(y, x)) d += `M${x + 4} ${y + 4}h1v1h-1z`;
    return { n, d };
  }, [value]);
  const box = n + 8;
  const l = Math.round(n * 0.22), o = (box - l) / 2;   // логотип закрывает ~5% площади: запас коррекции ошибок "Q" это выдерживает
  return (
    <div className={"qr-wrap" + (busy ? " busy" : "")} style={{ width: size, height: size }}>
      <svg className="qr" role="img" aria-label={label} width={size} height={size} viewBox={`0 0 ${box} ${box}`} shapeRendering="crispEdges">
        <rect width={box} height={box} fill="#ffffff" /><path d={d} fill="#0e1b22" />
        {logo && <g shapeRendering="geometricPrecision">
          <rect x={o - 1} y={o - 1} width={l + 2} height={l + 2} rx={2.4} fill="#ffffff" />
          <rect x={o} y={o} width={l} height={l} rx={2} fill="var(--action)" />
          <path d={`M${o + l * 0.16} ${o + l * 0.53}h${l * 0.16}l${l * 0.09}-${l * 0.22} ${l * 0.125} ${l * 0.37} ${l * 0.09}-${l * 0.28} ${l * 0.06} ${l * 0.125}h${l * 0.16}`} fill="none" stroke="var(--on-action)" strokeWidth={l * 0.07} strokeLinecap="round" strokeLinejoin="round" />
        </g>}
      </svg>
      {busy && <svg className="qr-ring" viewBox="0 0 100 100" aria-hidden><rect x="1" y="1" width="98" height="98" rx="7" pathLength="100" /></svg>}
    </div>
  );
}

/* ---- безопасный markdown ---- */
/* Ответ агента приходит текстом от модели, то есть это недоверенные данные. Собираем разметку в React-элементы,
   без innerHTML; ссылки ограничиваем схемами, чтобы не протащить javascript:. */
const safeHref = (url: string) => (/^(https?:\/\/|mailto:|\/|#|\.\.?\/)/i.test(url.trim()) ? url.trim() : "#");
const INLINE_RE = /(\[#\d+\]|\*\*[^*\n]+\*\*|`[^`]+`|\*[^*\n]+\*|\[[^\]\n]+\]\([^)\s]+\))/;
const FENCE_RE = /^\s*```([\w+#.-]*)\s*$/;
const HEADING_RE = /^(#{1,6})\s+(.+)$/;
const UL_RE = /^\s*[-*+]\s+(.+)$/;
const OL_RE = /^\s*\d+[.)]\s+(.+)$/;
const QUOTE_RE = /^\s*>\s?(.*)$/;
const HR_RE = /^\s*(?:[*_-]\s*){3,}$/;
const TABLE_ROW_RE = /^\s*\|.*\|\s*$/;
const TABLE_SEP_RE = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;
const BLOCK_RE = [FENCE_RE, HEADING_RE, HR_RE, QUOTE_RE, UL_RE, OL_RE, TABLE_ROW_RE];

/** Ячейки строки таблицы: `| a | b |` → ["a", "b"]. Разделитель `|---|:--:|` задаёт выравнивание. */
const cells = (line: string) => line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
const aligns = (sep: string): ("left" | "center" | "right")[] =>
  cells(sep).map((c) => (/^:.*:$/.test(c) ? "center" : /:$/.test(c) ? "right" : "left"));

/** Инлайн: **жирный**, *курсив*, `код`, [ссылка](url). Только React-элементы, ключи уникальны в пределах строки. */
function inline(s: string, key: string): ReactNode[] {
  const out: ReactNode[] = [];
  let rest = s, i = 0, m: RegExpExecArray | null;
  while ((m = INLINE_RE.exec(rest))) {
    if (m.index > 0) out.push(rest.slice(0, m.index));
    const t = m[0], k = `${key}-${i++}`;
    if (/^\[#\d+\]$/.test(t)) out.push(<CitePill key={k} id={Number(t.slice(2, -1))} />);
    else if (t.startsWith("**")) out.push(<strong key={k}>{inline(t.slice(2, -2), k)}</strong>);
    else if (t.startsWith("`")) out.push(<code key={k}>{t.slice(1, -1)}</code>);
    else if (t.startsWith("[")) { const url = /\(([^)\s]+)\)$/.exec(t)![1]; out.push(<a key={k} href={safeHref(url)} rel="noreferrer noopener">{inline(t.slice(1, t.indexOf("]")), k)}</a>); }
    else out.push(<em key={k}>{inline(t.slice(1, -1), k)}</em>);
    rest = rest.slice(m.index + t.length);
  }
  if (rest) out.push(rest);
  return out;
}

/** Разметка ответа агента: заголовки, списки, код, цитаты, ссылки. Без innerHTML. */
export function Md({ text }: { text: string }) {
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  const out: ReactNode[] = [];
  let k = 0;
  const key = () => `md${k++}`;
  const isBlock = (l: string) => !l.trim() || BLOCK_RE.some((re) => re.test(l));
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    const fence = FENCE_RE.exec(line);
    if (fence) {
      const lang = fence[1], buf: string[] = [];
      for (i++; i < lines.length && !/^\s*```/.test(lines[i]); i++) buf.push(lines[i]);
      i++;
      out.push(<pre key={key()} className="md-code"><code className={lang ? `language-${lang}` : undefined}>{buf.join("\n")}</code></pre>);
      continue;
    }
    if (HR_RE.test(line)) { out.push(<hr key={key()} />); i++; continue; }
    if (TABLE_ROW_RE.test(line) && i + 1 < lines.length && TABLE_SEP_RE.test(lines[i + 1])) {
      const head = cells(line), al = aligns(lines[i + 1]);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && TABLE_ROW_RE.test(lines[i])) { rows.push(cells(lines[i])); i++; }
      out.push(
        <div className="md-table" key={key()}>
          <table>
            <thead><tr>{head.map((h, j) => <th key={j} style={{ textAlign: al[j] ?? "left" }}>{inline(h, key())}</th>)}</tr></thead>
            <tbody>{rows.map((r, ri) => <tr key={ri}>{head.map((_, j) => <td key={j} style={{ textAlign: al[j] ?? "left" }}>{inline(r[j] ?? "", key())}</td>)}</tr>)}</tbody>
          </table>
        </div>
      );
      continue;
    }
    const head = HEADING_RE.exec(line);
    if (head) {
      const lvl = head[1].length;
      const Tag = (lvl <= 2 ? "h3" : lvl <= 4 ? "h4" : "h5") as "h3" | "h4" | "h5";
      out.push(<Tag key={key()}>{inline(head[2], key())}</Tag>); i++; continue;
    }
    if (QUOTE_RE.test(line)) {
      const buf: string[] = [];
      while (i < lines.length && QUOTE_RE.test(lines[i])) { buf.push(QUOTE_RE.exec(lines[i])![1]); i++; }
      out.push(<blockquote key={key()}>{buf.map((b, n) => <p key={n}>{inline(b, key())}</p>)}</blockquote>);
      continue;
    }
    if (UL_RE.test(line) || OL_RE.test(line)) {
      const ordered = OL_RE.test(line), re = ordered ? OL_RE : UL_RE, items: string[] = [];
      while (i < lines.length && re.test(lines[i])) { items.push(re.exec(lines[i])![1]); i++; }
      const Tag = ordered ? "ol" : "ul";
      out.push(<Tag key={key()}>{items.map((it, n) => <li key={n}>{inline(it, key())}</li>)}</Tag>);
      continue;
    }
    const buf: string[] = [];
    while (i < lines.length && !isBlock(lines[i])) { buf.push(lines[i]); i++; }
    out.push(<p key={key()}>{buf.map((b, n) => <Fragment key={n}>{n > 0 && <br />}{inline(b, key())}</Fragment>)}</p>);
  }
  return <div className="md">{out}</div>;
}

/** Ответ агента: короткий вывод виден сразу, подробности — под кнопкой «Подробнее» (ADR-041).
    Вывод — первые maxSent предложений первого абзаца, но не длиннее maxLen знаков; остальной текст без изменений уходит
    в подробности (разметка, списки и блоки кода сохраняются). Если делить нечего, ответ показывается целиком. */
function splitBrief(text: string, maxSent = 2, maxLen = 280): { lead: string; rest: string } {
  const s = text.replace(/\r\n?/g, "\n").trim();
  const UPPER = /[A-ZА-ЯЁ«"“]/;
  const ends: number[] = [];
  for (let i = 0; i < s.length; i++) {
    if (!".!?…".includes(s[i])) continue;
    if (s[i] === "." && s[i - 1] >= "0" && s[i - 1] <= "9") continue;          // «1. шаг», «1.2.» — не конец предложения
    if (i + 1 >= s.length) { ends.push(i + 1); continue; }
    if (!/\s/.test(s[i + 1])) continue;
    let j = i + 1;
    while (j < s.length && /\s/.test(s[j])) j++;
    if (UPPER.test(s[j] ?? "") || s[j] === "[") {                            // «…память. Причина» — да; «т.е. foo» — нет
      let e = i + 1;
      const cite = /^\s*(\[#\d+\]\s*)+/.exec(s.slice(e));                      // метки источников [#12] остаются с предложением
      if (cite) e += cite[0].trimEnd().length;
      if (s[j] !== "[" || cite) ends.push(e);
    }
  }
  let cut = 0, n = 0;
  for (const e of ends) { if (n >= maxSent || (n > 0 && e > maxLen)) break; cut = e; n++; }
  if (!cut) { const sp = s.lastIndexOf(" ", maxLen); cut = sp > 40 ? sp : Math.min(s.length, maxLen); }
  let lead = s.slice(0, cut).trim();
  let rest = s.slice(cut).trim();
  if (lead.length > maxLen) {                       // одно длинное первое предложение — режем по последнему пробелу
    const sp = lead.lastIndexOf(" ", maxLen), at = sp > 40 ? sp : maxLen;
    rest = (lead.slice(at).trim() + " " + rest).trim();
    lead = lead.slice(0, at).trim();
  }
  return rest ? { lead, rest } : { lead: s, rest: "" };
}

export function Brief({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const { lead, rest } = useMemo(() => splitBrief(text), [text]);
  if (!rest) return <Md text={text} />;
  return (
    <div className="brief">
      <Md text={open ? text : lead} />
      <button className="brief-more" type="button" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <Icon name="chevron" />{open ? "Свернуть" : "Подробнее"}
      </button>
    </div>
  );
}

/** Итог разбора инцидента: зелёная карточка «что решили» — сервис, контейнер, причина, план (ADR-041). */
export type OutcomeHypothesis = { id: number; title: string; cause: string; confidence: number };
export function OutcomeCard({ tone = "ok", title, service, target, cause, plan, hypotheses, note, children }: {
  tone?: "ok" | "warn"; title: string; service?: string; target?: string | null; cause?: string;
  plan?: string[]; hypotheses?: OutcomeHypothesis[]; note?: string; children?: ReactNode;
}) {
  const varied = tone === "ok" ? "check" : "alert";
  return (
    <section className={`outcome-card ${tone}`}>
      <header>
        <span className="outcome-mark" aria-hidden><Icon name={varied} /></span>
        <b>{title}</b>
        {service && <span className="tag">{service}</span>}
        {target && <span className="tag">контейнер {target}</span>}
      </header>
      {cause ? <p className="outcome-cause">{cause}</p> : note && <p className="muted">{note}</p>}
      {!!plan?.length && <ul className="outcome-plan">{plan.map((x, i) => <li key={i}><Icon name="check" /><span>{x}</span></li>)}</ul>}
      {!!hypotheses?.length && <details className="outcome-hyps">
        <summary>Гипотезы ({hypotheses.length})</summary>
        <ul>{hypotheses.map((h) => <li key={h.id}><b>{h.title}</b> <span className="muted">уверенность {Math.round(h.confidence * 100)}%</span>{h.cause && <div className="muted">{h.cause}</div>}</li>)}</ul>
      </details>}
      {children}
    </section>
  );
}

/** Иконки Untitled UI (@untitledui/icons, MIT): линейные, цвет берут из currentColor. Ключи — пути разделов и служебные имена. */
const ICONS: Record<string, typeof Plus> = {
  "/": MessageChatSquare,
  "/requests": CheckSquare,
  "/people": Users01,
  "/memory": Database01,
  "/doc": File05,
  "/connectors": Link01,
  "/costs": CurrencyDollarCircle,
  "/settings": Settings01,
  "/incidents": AlertTriangle,
  "/offender": Zap,
  test: Zap,
  sun: Sun,
  moon: Moon01,
  collapse: ChevronLeft,
  expand: ChevronRight,
  out: LogOut01,
  plus: Plus,
  send: ArrowUp,
  stop: StopSquare,
  search: SearchLg,
  check: Check,
  chevron: ChevronDown,
  "chevron-up": ChevronUp,
  alert: AlertTriangle,
  clock: Clock,
  pin: Pin01,
  attach: Paperclip,
  dots: DotsVertical,
  edit: Edit01,
  archive: Archive,
  restore: ReverseLeft,
  trash: Trash01,
  download: Download01,
  power: Power01,
  bell: Bell01,
  close: XClose,
  upload: Upload01,
};
export const Icon = ({ name }: { name: string }) => {
  const Svg = ICONS[name] ?? ICONS["/"];
  return <Svg className="icon" size={20} />;
};
export const Logo = () => (
  <svg className="logo" width="32" height="32" viewBox="0 0 32 32" aria-hidden>
    <rect className="logo-plate" width="32" height="32" rx="8" />
    <path className="logo-wave" d="M5 17h5l3-7 4 12 3-9 2 4h5" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);

/** Индикатор загрузки: та же линия пульса, что на странице входа, рисуется и стирается по кругу. */
export const Loading = ({ text = "Загружаем…" }: { text?: string }) => (
  <p className="loading" role="status" aria-live="polite">
    <svg viewBox="0 0 60 24" width="60" height="24" aria-hidden><path d="M0 14h14l4-9 6 17 5-13 3 5h28" pathLength="1" /></svg>
    <span className="muted">{text}</span>
  </p>
);

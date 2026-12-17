import { ReactNode, useMemo, useState } from "react";
import qrcode from "qrcode-generator";
import { STATUS_LABEL } from "../api";
import "./tokens.css";
import "./ui.css";

export const Page = ({ title, lead, children }: { title: string; lead?: string; children: ReactNode }) => (
  <div className="page"><div className="page-head"><h1>{title}</h1>{lead && <p>{lead}</p>}</div>{children}</div>
);
export const Section = ({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) => (
  <section className="section"><header><h2>{title}</h2>{aside}</header>{children}</section>
);
export const Badge = ({ kind, children }: { kind?: "ok" | "bad" | "sign"; children: ReactNode }) => <span className={`badge ${kind ?? ""}`}>{children}</span>;
export const Led = ({ ok }: { ok: boolean | null }) => <span className={`led ${ok === null ? "" : ok ? "ok" : "bad"}`} aria-hidden />;

export function Button({ kind, small, busy, children, ...rest }: React.ButtonHTMLAttributes<HTMLButtonElement> & { kind?: "ghost" | "danger" | "sign"; small?: boolean; busy?: boolean }) {
  return <button {...rest} disabled={rest.disabled || busy} className={`btn ${kind ?? ""} ${small ? "small" : ""}`}>{busy ? "Подождите…" : children}</button>;
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return <div className="field"><label>{label}</label>{children}</div>;
}

export const StatusBadge = ({ status }: { status: string }) => (
  <Badge kind={status === "done" ? "ok" : status === "failed" ? "bad" : undefined}>{STATUS_LABEL[status] ?? status}</Badge>
);

export function useAction(onDone: () => void, notify: (m: string) => void) {
  const [busy, setBusy] = useState(false);
  return {
    busy,
    run: async (fn: () => Promise<unknown>, ok?: string) => {
      setBusy(true);
      try { await fn(); if (ok) notify(ok); onDone(); }
      catch (e) { notify((e as Error).message); }
      finally { setBusy(false); }
    },
  };
}

/** QR рисуется в браузере: ссылка с токеном входа не уходит на сторонние сервисы. Всегда тёмное на светлом, иначе сканеры не читают. */
export function QR({ value, size = 184, label }: { value: string; size?: number; label: string }) {
  const { n, d } = useMemo(() => {
    const q = qrcode(0, "M");
    q.addData(value);
    q.make();
    const n = q.getModuleCount();
    let d = "";
    for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) if (q.isDark(y, x)) d += `M${x + 4} ${y + 4}h1v1h-1z`;
    return { n, d };
  }, [value]);
  const box = n + 8; // тихая зона 4 модуля со всех сторон
  return (
    <svg className="qr" role="img" aria-label={label} width={size} height={size} viewBox={`0 0 ${box} ${box}`} shapeRendering="crispEdges">
      <rect width={box} height={box} fill="#ffffff" />
      <path d={d} fill="#0e1b22" />
    </svg>
  );
}

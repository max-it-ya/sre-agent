import { useEffect, useState } from "react";
import { api, Service } from "../api";
import { useApp } from "../ctx";
import { Badge, Button, Led, Page, Section } from "../design/ui";

export default function Services() {
  const { propose } = useApp();
  const [list, setList] = useState<Service[]>([]);
  const [err, setErr] = useState("");
  useEffect(() => {
    api<{ services: Service[]; ops_error: string | null }>("/api/overview").then((r) => { setList(r.services); setErr(r.ops_error ?? ""); }).catch((e) => setErr(e.message));
  }, []);
  const ask = (svc: string) => window.confirm(svc === "all" ? "Перезапустить все сервисы приложения?" : `Перезапустить ${svc}?`) && propose("restart", { service: svc }, "Перезапуск запущен");
  return (
    <Page title="Сервисы" lead="Перезапуск сервисов приложения. Выполняется сразу после подтверждения в диалоге.">
      <Section title="Сервисы приложения" aside={<Button small kind="danger" onClick={() => ask("all")}>Перезапустить всё</Button>}>
        <div className="panel rows">
          {err && <div className="row"><span className="error">{err}</span></div>}
          {!err && !list.length && <div className="empty">Сервисов нет: приложение ещё не выкатывали.</div>}
          {list.map((s) => (
            <div className="row" key={s.service}>
              <div className="grow"><Led ok={s.state === "running"} /> <b>{s.service}</b> <Badge kind={s.state === "running" ? "ok" : "bad"}>{s.state}</Badge><div className="meta">{s.status}</div></div>
              <Button small kind="ghost" onClick={() => ask(s.service)}>Перезапустить</Button>
            </div>
          ))}
        </div>
      </Section>
    </Page>
  );
}

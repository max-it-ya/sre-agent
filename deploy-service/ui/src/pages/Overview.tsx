import { useEffect, useState } from "react";
import { api, fmt, Service, TestResult } from "../api";
import { useApp } from "../ctx";
import { Badge, Button, Led, Page, Section } from "../design/ui";

type Ov = {
  current_tag: string | null; current_label: string | null; deployed_at: number | null; frozen: boolean; services: Service[]; ops_error: string | null;
  app_healthy: boolean; app_host: string; last_tests: { at: number; results: TestResult[] } | null; admins: number;
};

export default function Overview() {
  const { propose, refresh, requests } = useApp();
  const [o, setO] = useState<Ov | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    const load = () => api<Ov>("/api/overview").then(setO).catch((e) => setErr(e.message));
    load(); const t = setInterval(load, 6000); return () => clearInterval(t);
  }, [requests.length]);
  if (err) return <p className="error">{err}</p>;
  if (!o) return <p className="muted">Загружаем…</p>;
  const bad = o.last_tests?.results.filter((r) => !r.ok) ?? [];
  return (
    <Page title="Обзор" lead={`Что сейчас выкачено на ${o.app_host} и в каком оно состоянии.`}>
      {o.frozen && <div className="banner">Деплой заморожен: выкладки и перезапуски остановлены, пока заморозку не снимет админ.</div>}
      <div className="panel hero">
        <span className="muted">Текущая версия</span>
        <div className="version">{o.current_label ?? "ещё не выкатывали"}</div>
        <div className="actions">
          <Badge kind={o.app_healthy ? "ok" : "bad"}>{o.app_healthy ? "приложение отвечает" : "приложение не отвечает"}</Badge>
          {o.deployed_at && <span className="muted">выкачена {fmt(o.deployed_at)}</span>}
          <Button small kind="ghost" onClick={() => propose(o.frozen ? "unfreeze" : "freeze", {}, o.frozen ? "Заморозка снята" : "Деплой заморожен")}>
            {o.frozen ? "Снять заморозку" : "Заморозить деплой"}
          </Button>
          <a href="#/deploy"><Button small>Выкатить версию</Button></a>
        </div>
      </div>
      <Section title="Сервисы приложения" aside={<Button small kind="ghost" onClick={refresh}>Обновить</Button>}>
        <div className="panel rows">
          {o.ops_error && <div className="row"><span className="error grow">Docker недоступен: {o.ops_error}</span></div>}
          {!o.ops_error && o.services.length === 0 && <div className="empty">Сервисов пока нет. Они появятся после первой выкладки.</div>}
          {o.services.map((s) => (
            <div className="row" key={s.service}>
              <div className="grow"><Led ok={s.state === "running" && s.health !== "unhealthy"} /> <b>{s.service}</b> <span className="meta">{s.status}</span><div className="meta mono">{s.image}</div></div>
              <Badge kind={s.state === "running" ? "ok" : "bad"}>{s.state}{s.health ? `, ${s.health}` : ""}</Badge>
            </div>
          ))}
        </div>
      </Section>
      <Section title="Тесты" aside={<a href="#/tests">Все тесты</a>}>
        <div className="panel rows">
          {!o.last_tests && <div className="empty">Тесты ещё не запускали.</div>}
          {o.last_tests && <div className="row"><span>{bad.length ? `Провалено: ${bad.map((b) => b.name).join(", ")}` : `Все проверки пройдены (${o.last_tests.results.length})`}<div className="meta">{fmt(o.last_tests.at)}</div></span><Badge kind={bad.length ? "bad" : "ok"}>{bad.length ? "есть сбои" : "ок"}</Badge></div>}
        </div>
      </Section>
    </Page>
  );
}

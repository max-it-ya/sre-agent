import { useEffect, useState } from "react";
import { api, fmt, TestResult } from "../api";
import { useApp } from "../ctx";
import { Badge, Button, Led, Page, Section } from "../design/ui";

export default function Tests() {
  const { propose, requests } = useApp();
  const [t, setT] = useState<{ at: number; results: TestResult[] } | null>(null);
  useEffect(() => { api<{ last_tests: typeof t }>("/api/overview").then((r) => setT(r.last_tests)); }, [requests]);
  return (
    <Page title="Тесты" lead="Быстрые проверки без побочных эффектов: здоровье приложения, база данных и дополнительные адреса из настроек. После выкладки запускаются сами.">
      <Section title="Последний запуск" aside={<Button onClick={() => propose("run_tests", {}, "Тесты запущены")}>Запустить тесты</Button>}>
        <div className="panel rows">
          {!t && <div className="empty">Тесты ещё не запускали.</div>}
          {t?.results.map((r) => (
            <div className="row" key={r.name}><div className="grow"><Led ok={r.ok} /> {r.name}<div className="meta">{r.ms} мс</div></div><Badge kind={r.ok ? "ok" : "bad"}>{r.ok ? "пройден" : "провален"}</Badge></div>
          ))}
        </div>
        {t && <p className="muted">Запуск: {fmt(t.at)}</p>}
      </Section>
    </Page>
  );
}

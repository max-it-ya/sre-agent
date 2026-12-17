import { useEffect, useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import { Badge, Button, Page, Section } from "../design/ui";

type Ver = { id: number; short: string; tags: string[]; deploy_tag: string; created_at: string; newest: boolean; current: boolean };
type Status = { versions: Ver[]; newest: Ver | null; current: Ver | null; up_to_date: boolean | null };

function useStatus(kind: "app" | "deploy" | "status") {
  const { requests } = useApp();
  const [st, setSt] = useState<Status | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { api<Status>(`/api/tags?kind=${kind}`).then(setSt).catch((e) => setErr(e.message)); }, [kind, requests]);
  return { st, err };
}

function VersionList({ st, action, verb }: { st: Status; action: string; verb: string }) {
  const { propose } = useApp();
  return (
    <div className="panel rows">
      {st.versions.map((v) => (
        <div className="row" key={v.id}>
          <div className="grow">
            <span className="tag">{v.short}</span> {v.current && <Badge kind="ok">установлена</Badge>} {v.newest && <Badge kind="sign">актуальная</Badge>}
            <div className="meta">{v.created_at ? new Date(v.created_at).toLocaleString("ru-RU") : ""}{v.tags.length > 1 ? ` · ${v.tags.filter((t) => t !== v.deploy_tag).join(", ")}` : ""}</div>
          </div>
          <Button small kind={v.current ? "ghost" : undefined}
            onClick={() => window.confirm(`${verb} ${v.short}? Действие выполнится сразу.`) && propose(action, { tag: v.deploy_tag }, "Запущено")}>
            {v.current ? "Пересоздать" : verb}
          </Button>
        </div>
      ))}
    </div>
  );
}

function AppStatus({ st }: { st: Status }) {
  const { propose } = useApp();
  if (!st.newest) return <div className="panel empty">В реестре пока нет версий. Они появятся после первой сборки в CI.</div>;
  const upd = () => propose("deploy", { tag: st.newest!.deploy_tag }, "Запущено");
  if (st.up_to_date) {
    return <div className="panel hero"><span className="muted">Приложение</span><div className="version">{st.current!.short}</div>
      <div className="actions"><Badge kind="ok">установлена актуальная версия</Badge></div></div>;
  }
  return (
    <div className="panel hero">
      <span className="muted">{st.up_to_date === false ? "Есть новая версия" : "Какая версия установлена, определить не удалось"}</span>
      <div className="version">{st.newest.short}</div>
      <div className="actions">
        {st.up_to_date === false && <span className="muted">сейчас установлена {st.current?.short}</span>}
        <Button onClick={() => window.confirm(`Обновить до ${st.newest!.short}? Действие выполнится сразу.`) && upd()}>Обновить до актуальной</Button>
      </div>
    </div>
  );
}

function EdgeCard() {
  const { propose } = useApp();
  return (
    <div className="panel rows">
      <div className="row">
        <div className="grow">
          Caddyfile и compose edge-стека из версии панели
          <div className="meta">Перечитать Caddy и поднять сайт статуса, если контейнера ещё нет</div>
        </div>
        <Button small onClick={() => window.confirm("Обновить edge-стек (Caddy и страницу статуса)?") && propose("update_edge", {}, "Запущено")}>
          Обновить edge
        </Button>
      </div>
    </div>
  );
}

export default function Deploy() {
  const app = useStatus("app");
  const self = useStatus("deploy");
  const status = useStatus("status");
  return (
    <Page title="Выкладка" lead="Версии называются короткими кодами. Отката нет: чтобы вернуться к старой версии, выкатите её как любую другую.">
      {app.err && <div className="panel empty error">{app.err}</div>}
      {app.st && <AppStatus st={app.st} />}
      {app.st && app.st.versions.length > 1 && <Section title="Все версии приложения"><VersionList st={app.st} action="deploy" verb="Выкатить" /></Section>}
      <Section title="Сервис деплоя">
        {self.err ? <div className="panel empty error">{self.err}</div> : self.st && (self.st.versions.length
          ? <VersionList st={self.st} action="update_self" verb="Обновить" /> : <div className="panel empty">В реестре пока нет версий сервиса деплоя.</div>)}
      </Section>
      <Section title="Публичная страница статуса">
        {status.err ? <div className="panel empty error">{status.err}</div> : status.st && (status.st.versions.length
          ? <VersionList st={status.st} action="update_status" verb="Обновить" />
          : <div className="panel empty">В реестре пока нет версий страницы статуса.</div>)}
      </Section>
      <Section title="Edge-стек (Caddy и страница статуса)">
        <EdgeCard />
      </Section>
      <p className="muted">Перед выкладкой делается копия базы, после — проверка здоровья и тесты. Если версия не запустилась, всё остаётся как есть, причина попадает в журнал.</p>
    </Page>
  );
}

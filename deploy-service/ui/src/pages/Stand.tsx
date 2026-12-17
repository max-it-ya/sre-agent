import { useEffect, useState } from "react";
import { api, fmt, Service } from "../api";
import { useApp } from "../ctx";
import { Badge, Button, Field, Led, Page, Section } from "../design/ui";

type Info = { enabled: boolean; host?: string; url?: string; repo?: string; default_ref?: string; deployed?: { ref: string; commit: string; at: number } | null;
  code?: { commit: string; subject: string; date: string }; services?: Service[]; ops_error?: string | null; env_exists?: boolean; service_names?: string[] };
type Item = { key: string; value: string; secret: boolean };

export default function Stand() {
  const { propose, requests, notify } = useApp();
  const [info, setInfo] = useState<Info | null>(null);
  const [env, setEnv] = useState<Item[]>([]);
  const [ref, setRef] = useState("");
  const [key, setKey] = useState(""); const [value, setValue] = useState("");
  const [log, setLog] = useState<{ service: string; text: string } | null>(null);
  useEffect(() => {
    api<Info>("/api/stand").then((r) => { setInfo(r); if (r.enabled) { setRef((x) => x || r.default_ref || "main"); api<{ items: Item[] }>("/api/stand/env").then((e) => setEnv(e.items)); } }).catch((e) => notify((e as Error).message));
  }, [requests, notify]);
  if (!info) return <p className="muted">Загружаем…</p>;
  if (!info.enabled) {
    return (
      <Page title="Стенд" lead="Стенд Гоши, на котором агент учится находить причины сбоев.">
        <div className="panel empty">Стенд не включён. В <span className="mono">/opt/sre/.env</span> задайте <span className="mono">STAND_ENABLED=1</span> и запустите <span className="mono">sudo ./deploy/bootstrap.sh --env ./bootstrap.env</span> ещё раз (подробности — в разделе «Стенд» README сервиса деплоя).</div>
      </Page>
    );
  }
  const running = (info.services ?? []).filter((s) => s.state === "running").length;
  const askDeploy = () => window.confirm(`Забрать код «${ref}» из репозитория стенда, пересобрать образы и запустить? Сборка может занять десятки минут.`) && propose("stand_deploy", { ref: ref.trim() }, "Обновление стенда запущено: ход виден в «Операциях»");
  const showLog = async (service: string) => { try { setLog({ service, text: (await api<{ text: string }>(`/api/stand/logs?service=${service}&lines=200`)).text }); } catch (e) { notify((e as Error).message); } };
  return (
    <Page title="Стенд" lead="Стенд Гоши. Код берётся из его репозитория только на чтение, наши лимиты и закрытые порты задаёт override-файл. Снаружи доступен по адресу ниже за паролем.">
      <Section title="Состояние">
        <div className="panel rows">
          <div className="row"><span>Адрес</span><a href={info.url} target="_blank" rel="noreferrer">{info.host}</a></div>
          <div className="row"><span>Репозиторий</span><span className="mono">{info.repo}</span></div>
          <div className="row"><span>Код на сервере</span><span>{info.code?.commit ? <><b className="mono">{info.code.commit}</b> {info.code.subject}</> : "ещё не забирали"}</span></div>
          <div className="row"><span>Последняя выкладка</span><span>{info.deployed ? `${info.deployed.ref}, ${info.deployed.commit}, ${fmt(info.deployed.at)}` : "не было"}</span></div>
          <div className="row"><span>Сервисы</span><Badge kind={info.services?.length && running === info.services.length ? "ok" : undefined}>{info.services?.length ? `работают ${running} из ${info.services.length}` : "не запущены"}</Badge></div>
          {info.ops_error && <div className="row"><span className="error">{info.ops_error}</span></div>}
        </div>
      </Section>
      <Section title="Выкатить">
        <div className="panel form">
          <Field label="Ветка, тег или коммит репозитория стенда"><input className="input mono" value={ref} onChange={(e) => setRef(e.target.value)} autoComplete="off" /></Field>
          <div className="actions wide">
            <Button disabled={!ref.trim()} onClick={askDeploy}>Обновить и запустить</Button>
            <Button kind="danger" onClick={() => window.confirm("Остановить весь стенд?") && propose("stand_stop", {}, "Стенд остановлен")}>Остановить</Button>
          </div>
          <p className="muted wide" style={{ margin: 0 }}>При первом запуске файл окружения стенда создаётся из его <span className="mono">.env.example</span> с новыми паролями. Ключ модели (<span className="mono">LLM_API_KEY</span>) задайте ниже{info.env_exists ? "" : " после первой выкладки"}.</p>
        </div>
      </Section>
      <Section title="Сервисы стенда" aside={<Button small kind="ghost" onClick={() => window.confirm("Перезапустить весь стенд?") && propose("stand_restart", { service: "all" }, "Перезапуск запущен")}>Перезапустить всё</Button>}>
        <div className="panel rows">
          {!info.services?.length && <div className="empty">Сервисов пока нет: стенд ещё не запускали.</div>}
          {info.services?.map((s) => (
            <div className="row" key={s.service}>
              <div className="grow"><Led ok={s.state === "running"} /> <b>{s.service}</b> <Badge kind={s.state === "running" ? "ok" : "bad"}>{s.state}</Badge><div className="meta">{s.status}</div></div>
              <div className="actions"><Button small kind="ghost" onClick={() => showLog(s.service)}>Лог</Button>
                <Button small kind="ghost" onClick={() => window.confirm(`Перезапустить ${s.service}?`) && propose("stand_restart", { service: s.service }, "Перезапуск запущен")}>Перезапустить</Button></div>
            </div>
          ))}
        </div>
        {log && <div className="panel" style={{ marginTop: 16, padding: 16 }}><b>Лог {log.service}</b> <Button small kind="ghost" onClick={() => setLog(null)}>Закрыть</Button><pre className="mono" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxHeight: 360, overflow: "auto", margin: "12px 0 0" }}>{log.text || "(пусто)"}</pre></div>}
      </Section>
      <Section title="Окружение стенда">
        <div className="panel rows">
          {!env.length && <div className="empty">Файла пока нет: он создаётся при первой выкладке.</div>}
          {env.map((i) => (
            <div className="row" key={i.key}>
              <div className="grow"><span className="mono"><b>{i.key}</b></span> {i.secret && <Badge kind="sign">секрет</Badge>}<div className="mono meta">{i.value || "(пусто)"}</div></div>
              <div className="actions"><Button small kind="ghost" onClick={() => setKey(i.key)}>Заменить</Button>
                <Button small kind="danger" onClick={() => window.confirm(`Удалить ${i.key}?`) && propose("stand_env_delete", { key: i.key }, "Ключ удалён")}>Удалить</Button></div>
            </div>
          ))}
        </div>
        <div className="panel form" style={{ marginTop: 16 }}>
          <Field label="Имя"><input className="input mono" value={key} onChange={(e) => setKey(e.target.value.toUpperCase())} placeholder="LLM_API_KEY" autoComplete="off" /></Field>
          <Field label="Значение (после отправки не показывается)"><input className="input mono" type="password" value={value} onChange={(e) => setValue(e.target.value)} autoComplete="new-password" /></Field>
          <div className="wide"><Button disabled={!key.trim()} onClick={async () => { await propose("stand_env_set", { key: key.trim(), value }, "Значение изменено: применится после перезапуска стенда"); setValue(""); }}>Сохранить</Button></div>
        </div>
      </Section>
    </Page>
  );
}

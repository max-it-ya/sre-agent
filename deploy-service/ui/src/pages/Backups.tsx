import { useEffect, useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import { Badge, Button, Page, Section } from "../design/ui";

const kinds = { daily: "Ежедневная", deploy: "Перед выкладкой", manual: "Ручная", legacy: "Архив" };
const states = { creating: "Создаётся", checking: "Проверяется", ok: "Проверена", failed: "Ошибка", interrupted: "Прервана", legacy: "Без шифрования" };
type Settings = { enabled: boolean; time: string; daily: number; deploy: number; manual: number };
type Copy = {
  id: string; created: number; checked?: number; kind: keyof typeof kinds; state: keyof typeof states;
  size: number; detail: string; retry?: number; available: boolean;
};
type Overview = { settings: Settings; next: number | null; last: number | null; bytes: number; count: number; waiting: number; items: Copy[] };
const date = (ts?: number | null) => ts ? new Date(ts * 1000).toLocaleString("ru-RU", {
  timeZone: "Europe/Moscow", dateStyle: "short", timeStyle: "short",
}) : "—";
const size = (n: number) => n >= 1048576 ? (n / 1048576).toLocaleString("ru-RU", { maximumFractionDigits: 1 }) + " МБ"
  : n ? Math.ceil(n / 1024) + " КБ" : "—";

function Schedule({ current }: { current: Settings }) {
  const { propose } = useApp();
  const [form, set] = useState(current);
  return <Section title="Расписание и хранение">
    <form className="panel form" onSubmit={(e) => {
      e.preventDefault();
      if (window.confirm("Сохранить настройки? Новые лимиты применятся после успешной проверки копии соответствующего вида.")) {
        void propose("backup_settings", form);
      }
    }}>
      <label className="wide"><input type="checkbox" checked={form.enabled}
        onChange={e => set({ ...form, enabled: e.target.checked })} /> Создавать копию каждый день</label>
      <label className="field">Время (МСК)<input type="time" className="input" required disabled={!form.enabled}
        value={form.time} onChange={e => set({ ...form, time: e.target.value })} /></label>
      {(["daily", "deploy", "manual"] as const).map(k =>
        <label key={k} className="field">{{ daily: "Ежедневных", deploy: "Перед выкладкой", manual: "Ручных" }[k]}
          <input type="number" className="input" min={1} max={100} required value={form[k] || ""}
            onChange={e => set({ ...form, [k]: Number(e.target.value) })} />
        </label>)}
      <p className="muted wide">Хранится от 1 до 100 проверенных копий каждого вида. Старые файлы без шифрования сохраняются отдельно.</p>
      <Button>Сохранить</Button>
    </form>
  </Section>;
}

export default function Backups() {
  const { propose, requests } = useApp();
  const [data, set] = useState<Overview>();
  const [error, fail] = useState("");
  const [settings, toggle] = useState(false);
  useEffect(() => {
    let active = true;
    api<Overview>("/api/backups").then(r => { if (active) { set(r); fail(""); } })
      .catch(e => { if (active) fail(e.message); });
    return () => { active = false; };
  }, [requests]);
  const pending = requests.filter(r => r.status === "pending" && r.action.startsWith("backup"));
  const busy = data?.items.find(i => i.state === "checking" || i.state === "creating");
  return <Page title="Резервные копии" lead="База данных приложения. Восстановление проверяется в отдельном контейнере. Время указано по Москве.">
    {error && <div role="alert" className="banner bad">{error}</div>}
    {!data && !error && <p>Загружаем…</p>}
    {data && <div className="backups">
      <Section title="Состояние" aside={<Button onClick={() => window.confirm("Создать и проверить резервную копию БД?") && propose("backup")}>Создать копию</Button>}>
        <div className="panel rows">
          <div className="row"><span>Последняя успешная проверка</span><strong>{data.last ? date(data.last) : "Ещё не было"}</strong></div>
          <div className="row"><span>Следующая копия</span>{data.next ? date(data.next) : "Расписание выключено"}</div>
          <div className="row"><span>Копий на диске: {data.count}</span>{size(data.bytes)}</div>
        </div>
        {(busy || data.waiting > 0) && <div role="status" className="banner">
          {busy && <span>{states[busy.state]} копия · {date(busy.created)}. </span>}В очереди: {data.waiting}
        </div>}
        {pending.length > 0 && <a href="#/ops">Ждут подтверждения в «Операциях» ({pending.length})</a>}
      </Section>
      <div className="tabs" role="tablist" aria-label="Резервные копии">
        <button role="tab" aria-selected={!settings} onClick={() => toggle(false)}>История</button>
        <button role="tab" aria-selected={settings} onClick={() => toggle(true)}>Настройки</button>
      </div>
      {settings ? <Schedule key={JSON.stringify(data.settings)} current={data.settings} /> :
        !data.items.length ? <p className="panel empty">Копий ещё нет. Создайте первую вручную или включите расписание.</p> :
        <div className="panel scroll-x"><table>
          <thead><tr><th>Дата</th><th>Тип</th><th>Размер</th><th>Состояние</th><th>Проверка</th></tr></thead>
          <tbody>{data.items.map(i => <tr key={i.id}>
            <td>{date(i.created)}</td><td>{kinds[i.kind]}</td><td>{size(i.size)}</td>
            <td><Badge kind={i.state === "ok" ? "ok" : i.state === "failed" ? "bad" : "sign"}>{states[i.state]}</Badge>
              {i.retry && <p>Повтор в {date(i.retry)}</p>}</td>
            <td><details><summary>Подробнее</summary>
              <p>{i.detail || states[i.state]}</p>
              <p className="muted">{i.id.slice(0, 8)}{i.checked && " · Успешная проверка " + date(i.checked)}</p>
              {i.available && i.state !== "checking" && i.state !== "creating" &&
                <Button small kind="ghost" onClick={() => window.confirm("Повторить проверку копии от " + date(i.created) + "?") &&
                  propose("backup_verify", { id: i.id })}>Проверить ещё раз</Button>}
            </details></td>
          </tr>)}</tbody>
        </table></div>}
    </div>}
  </Page>;
}

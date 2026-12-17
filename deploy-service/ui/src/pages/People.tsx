import { useEffect, useState } from "react";
import { api, fmt } from "../api";
import { useApp } from "../ctx";
import { Button, Field, Page, Section } from "../design/ui";

type P = { admins: { tg_id: number; name: string; added_at: number }[]; users: { tg_id: number; role: string; expires: string | null }[]; users_available: boolean; me: number };

export default function People() {
  const { propose, requests } = useApp();
  const [p, setP] = useState<P | null>(null);
  const [tab, setTab] = useState<"admins" | "users">("admins");
  const [tg, setTg] = useState(""); const [name, setName] = useState("");
  const [uTg, setUTg] = useState(""); const [role, setRole] = useState("user"); const [hours, setHours] = useState("72");
  useEffect(() => { api<P>("/api/people").then(setP); }, [requests]);
  if (!p) return <p className="muted">Загружаем…</p>;
  return (
    <Page title="Люди" lead="Админы сервиса деплоя и доступ юзеров к приложению. Изменения выполняются сразу и записываются в журнал.">
      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === "admins"} onClick={() => setTab("admins")}>Админы</button>
        <button role="tab" aria-selected={tab === "users"} onClick={() => setTab("users")}>Юзеры приложения</button>
      </div>
      {tab === "admins" && <>
        <Section title={`Админы (${p.admins.length})`}>
          <div className="panel rows">
            {p.admins.map((a) => (
              <div className="row" key={a.tg_id}>
                <div className="grow"><b>{a.name || "без имени"}</b> <span className="mono muted">{a.tg_id}</span>{a.tg_id === p.me && <span className="muted"> (вы)</span>}<div className="meta">добавлен {fmt(a.added_at)}</div></div>
                <Button small kind="danger" onClick={() => window.confirm(`Удалить админа ${a.tg_id}?`) && propose("admin_remove", { tg_id: a.tg_id }, "Админ удалён")}>Удалить</Button>
              </div>
            ))}
          </div>
        </Section>
        <Section title="Добавить админа">
          <div className="panel form">
            <Field label="Telegram id"><input className="input mono" inputMode="numeric" value={tg} onChange={(e) => setTg(e.target.value)} /></Field>
            <Field label="Имя (необязательно)"><input className="input" value={name} onChange={(e) => setName(e.target.value)} /></Field>
            <Button disabled={!/^\d+$/.test(tg)} onClick={() => propose("admin_add", { tg_id: Number(tg), name }, "Выполнено").then(() => { setTg(""); setName(""); })}>Отправить на подтверждение</Button>
          </div>
          <p className="muted">Последнего админа удалить нельзя.</p>
        </Section>
      </>}
      {tab === "users" && <>
        {!p.users_available && <div className="banner bad">Приложение сейчас недоступно, список юзеров не загрузить. Админы управляются отдельно и работают.</div>}
        <Section title="Юзеры приложения">
          <div className="panel rows">
            {p.users_available && !p.users.length && <div className="empty">Юзеров пока нет.</div>}
            {p.users.map((u) => (
              <div className="row" key={u.tg_id}>
                <div className="grow"><span className="mono">{u.tg_id}</span> · {u.role}<div className="meta">{u.expires ? `доступ до ${u.expires}` : "без срока"}</div></div>
                <Button small kind="danger" onClick={() => window.confirm(`Отозвать доступ ${u.tg_id}?`) && propose("app_user", { op: "revoke", tg_id: u.tg_id }, "Выполнено")}>Отозвать</Button>
              </div>
            ))}
          </div>
        </Section>
        <Section title="Пригласить или сменить роль">
          <div className="panel form">
            <Field label="Telegram id"><input className="input mono" inputMode="numeric" value={uTg} onChange={(e) => setUTg(e.target.value)} /></Field>
            <Field label="Роль"><select className="input" value={role} onChange={(e) => setRole(e.target.value)}><option value="user">юзер</option><option value="guest">гость-проверяющий</option><option value="admin">админ приложения</option></select></Field>
            <Field label="Срок доступа, часов"><input className="input" inputMode="numeric" value={hours} onChange={(e) => setHours(e.target.value)} disabled={role === "admin"} /></Field>
            <Button disabled={!/^\d+$/.test(uTg)} onClick={() => propose("app_user", { op: "invite", tg_id: Number(uTg), role, hours: Number(hours) }, "Выполнено")}>Пригласить</Button>
          </div>
        </Section>
      </>}
    </Page>
  );
}

import { useEffect, useState } from "react";
import { api, fmt, ROLE_LABEL } from "../api";
import { useApp } from "../ctx";
import { Button, Field, IconButton, Section } from "../design/ui";

type U = { tg_id: number; name: string; role: string; expires_at: string | null };

export default function People() {
  const { me, notify, refresh, requests } = useApp();
  const [items, setItems] = useState<U[]>([]);
  const [tg, setTg] = useState(""); const [name, setName] = useState(""); const [role, setRole] = useState("user"); const [hours, setHours] = useState("72");
  const load = () => api<{ items: U[] }>("/api/users").then((r) => setItems(r.items));
  useEffect(() => { void load(); }, [requests]);
  const admin = me.role === "admin";
  const call = async (p: () => Promise<unknown>, ok: string) => { try { await p(); notify(ok); void load(); refresh(); } catch (e) { notify((e as Error).message); } };
  return (
    <>
      <Section title="Пользователи">
        <div className="panel rows">
          {items.map((u) => {
            const canChangeRole = admin && u.tg_id !== me.tg_id;
            return <div className="row" key={u.tg_id}>
              <div className="grow"><b>{u.name || "без имени"}</b> <span className="mono muted">{u.tg_id}</span>
                <div className="meta">{!canChangeRole && <>Роль: {ROLE_LABEL[u.role]} · </>}{u.expires_at ? `доступ до ${fmt(u.expires_at)}` : "без срока"}</div></div>
              {canChangeRole && <div className="actions">
                <select className="input" aria-label={`Роль пользователя ${u.name || u.tg_id}`} value={u.role} onChange={(e) => e.target.value !== u.role && call(() => api(`/api/users/${u.tg_id}/role`, "POST", { role: e.target.value }), "Заявка на смену роли создана")}>
                  <option value="admin">{ROLE_LABEL.admin}</option><option value="user">{ROLE_LABEL.user}</option><option value="guest">{ROLE_LABEL.guest}</option></select>
                {u.role !== "admin" && <IconButton small kind="danger" icon="trash" label={`Отозвать доступ ${u.name || u.tg_id}`} onClick={() => window.confirm(`Отозвать доступ ${u.tg_id}?`) && call(() => api(`/api/users/${u.tg_id}`, "DELETE"), "Заявка на отзыв доступа создана: подтвердите её")} />}
              </div>}
            </div>;
          })}
        </div>
      </Section>
      {admin && <GuestLink />}
      {admin && <Section title="Пригласить">
        <div className="panel form">
          <Field label="Telegram id"><input className="input mono" inputMode="numeric" value={tg} onChange={(e) => setTg(e.target.value)} /></Field>
          <Field label="Имя (необязательно)"><input className="input" value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Роль"><select className="input" value={role} onChange={(e) => setRole(e.target.value)}><option value="user">юзер</option><option value="guest">гость-проверяющий</option></select></Field>
          <Field label="Срок доступа, часов"><input className="input" inputMode="numeric" value={hours} onChange={(e) => setHours(e.target.value)} /></Field>
          <Button disabled={!/^\d+$/.test(tg) || !/^\d+$/.test(hours)} onClick={() => call(() => api("/api/users/invite", "POST", { tg_id: Number(tg), role, hours: Number(hours), name }), "Заявка на приглашение создана: подтвердите её").then(() => { setTg(""); setName(""); })}>Пригласить</Button>
        </div>
      </Section>}
    </>
  );
}

type GL = { active: boolean; visitors: number; created_at?: string };

/** Открытая гостевая ссылка (ADR-061): вход без регистрации, закрывается в любой момент. Токен виден один раз, в базе только хеш. */
function GuestLink() {
  const { notify } = useApp();
  const [st, setSt] = useState<GL | null>(null);
  const [url, setUrl] = useState("");
  const load = () => api<GL>("/api/guest-link").then(setSt).catch(() => {});
  useEffect(() => { void load(); }, []);
  const run = async (p: () => Promise<unknown>) => { try { await p(); void load(); } catch (e) { notify((e as Error).message); } };
  const make = () => run(async () => {
    if (st?.active && !window.confirm("Старая ссылка и все гостевые сессии будут закрыты. Продолжить?")) return;
    const r = await api<{ token: string }>("/api/guest-link", "POST", {});
    setUrl(`${location.origin}/#/guest/${r.token}`);
  });
  const close = () => run(async () => {
    if (!window.confirm("Закрыть ссылку? Все гости будут отключены сразу.")) return;
    await api("/api/guest-link", "DELETE"); setUrl(""); notify("Гостевая ссылка закрыта");
  });
  return (
    <Section title="Гостевая ссылка">
      <div className="panel form">
        <p className="muted">Любой, у кого есть ссылка, войдёт без регистрации как гость: чат с агентом и просмотр разделов. Подтверждать и менять нельзя, секреты и Telegram ID скрыты. У каждого браузера свой дневной лимит токенов.</p>
        <div className="meta">{st?.active ? `Ссылка открыта, гостей на ней: ${st.visitors}` : "Ссылка закрыта"}</div>
        {url && <Field label="Новая ссылка" hint="Показывается один раз: скопируйте её сейчас."><input className="input mono" readOnly value={url} onFocus={(e) => e.currentTarget.select()} /></Field>}
        <div className="actions">
          <Button onClick={make}>{st?.active ? "Пересоздать ссылку" : "Открыть ссылку"}</Button>
          {url && <Button kind="ghost" onClick={() => navigator.clipboard?.writeText(url).then(() => notify("Ссылка скопирована"))}>Скопировать</Button>}
          {st?.active && <Button kind="danger" onClick={close}>Закрыть доступ</Button>}
        </div>
      </div>
    </Section>
  );
}

import { useEffect, useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import { Badge, Button, Field, Page, Section } from "../design/ui";

type Item = { key: string; value: string; secret: boolean };

export default function Env() {
  const { propose, requests } = useApp();
  const [items, setItems] = useState<Item[]>([]);
  const [file, setFile] = useState("");
  const [key, setKey] = useState("");
  const [value, setValue] = useState("");
  useEffect(() => { api<{ items: Item[]; file: string }>("/api/env").then((r) => { setItems(r.items); setFile(r.file); }); }, [requests]);
  const submit = async () => {
    await propose("env_set", { key: key.trim(), value }, "Значение изменено");
    setValue(""); // значение в интерфейсе не остаётся
  };
  return (
    <Page title="Окружение" lead={`Файл ${file || ".env"} приложения. Секреты показываются только по краям, прочитать их целиком нельзя, можно только заменить.`}>
      <Section title="Значения">
        <div className="panel rows">
          {!items.length && <div className="empty">Файл пуст или ещё не создан.</div>}
          {items.map((i) => (
            <div className="row" key={i.key}>
              <div className="grow"><span className="mono"><b>{i.key}</b></span> {i.secret && <Badge kind="sign">секрет</Badge>}<div className="mono meta">{i.value || "(пусто)"}</div></div>
              <div className="actions">
                <Button small kind="ghost" onClick={() => setKey(i.key)}>Заменить</Button>
                <Button small kind="danger" onClick={() => window.confirm(`Удалить ${i.key}?`) && propose("env_delete", { key: i.key }, "Ключ удалён")}>Удалить</Button>
              </div>
            </div>
          ))}
        </div>
      </Section>
      <Section title="Добавить или заменить значение">
        <div className="panel form">
          <Field label="Имя"><input className="input mono" value={key} onChange={(e) => setKey(e.target.value.toUpperCase())} placeholder="APP_NAME" autoComplete="off" /></Field>
          <Field label="Значение (после отправки не показывается)"><input className="input mono" type="password" value={value} onChange={(e) => setValue(e.target.value)} autoComplete="new-password" /></Field>
          <Button disabled={!key.trim()} onClick={submit}>Сохранить</Button>
        </div>
        <p className="muted">Изменение вступит в силу после перезапуска нужных сервисов (раздел «Сервисы»).</p>
      </Section>
    </Page>
  );
}

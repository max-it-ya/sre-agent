import { useEffect, useState } from "react";
import { api } from "../api";
import { Button, QR } from "../design/ui";

type Start = { attempt_id: string; code: string; link: string; expires_in: number };

export default function Login({ onDone }: { onDone: () => void }) {
  const [s, setS] = useState<Start | null>(null);
  const [state, setState] = useState("pending");
  const [err, setErr] = useState("");

  const start = async () => {
    setErr(""); setState("pending");
    try { setS(await api<Start>("/api/auth/start", "POST", {})); } catch (e) { setErr((e as Error).message); }
  };
  useEffect(() => {
    // Вход по одноразовой ссылке из командной строки: токен в части после #, на сервер в адресе не уходит
    const m = /^#\/cli-login\?token=([A-Za-z0-9_-]+)$/.exec(location.hash);
    if (m) {
      history.replaceState(null, "", location.pathname);          // токен не остаётся в адресной строке и истории
      api("/api/auth/cli-login", "POST", { token: m[1] }).then(onDone).catch((e) => { setErr((e as Error).message); void start(); });
      return;
    }
    void start();
  }, []);
  useEffect(() => {
    if (!s) return;
    const t = setInterval(async () => {
      try {
        const r = await api<{ status: string }>(`/api/auth/poll/${s.attempt_id}`);
        setState(r.status);
        if (r.status === "approved") { clearInterval(t); onDone(); }
        if (["expired", "denied", "used", "unknown"].includes(r.status)) clearInterval(t);
      } catch { /* сеть моргнула: следующий опрос повторит */ }
    }, 2000);
    return () => clearInterval(t);
  }, [s, onDone]);

  const dead = ["expired", "denied", "used", "unknown"].includes(state);
  return (
    <div className="login"><div className="panel">
      <div><h1>Вход в сервис деплоя</h1><p className="muted">Только для админов из списка. Вход через Telegram.</p></div>
      {s && !dead && <>
        <div className="login-code">
          <div className="alt">
            <QR value={s.link} label="QR-код со ссылкой для входа через Telegram" />
            <span className="muted">Наведите камеру телефона, откроется бот</span>
          </div>
          <div className="alt">
            <div className="code" aria-label="Код входа">{s.code}</div>
            <span className="muted">Этот код выберите в боте</span>
          </div>
        </div>
        <p>Откройте бота по QR-коду или по кнопке и выберите в нём такой же код, как на экране. Ссылка действует {Math.round(s.expires_in / 60)} минут и срабатывает один раз.</p>
        <div className="actions"><a className="btn" href={s.link} target="_blank" rel="noreferrer" style={{ display: "inline-flex", alignItems: "center", textDecoration: "none" }}>Открыть в Telegram</a></div>
        <p className="muted">Ждём подтверждения в боте…</p>
      </>}
      {dead && <>
        <p className="error">{state === "denied" ? "Код не совпал, вход отклонён." : "Ссылка устарела."}</p>
        <Button onClick={start}>Начать заново</Button>
      </>}
      {err && <p className="error">{err}</p>}
    </div></div>
  );
}

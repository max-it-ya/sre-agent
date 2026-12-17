import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { Button, Loading, Logo, QR } from "../design/ui";
import "../design/auth.css";

type Start = { attempt_id: string; code: string; link: string; expires_in: number };
const DEAD_STATES = ["expired", "denied", "used", "unknown"];

export default function Login({ onDone }: { onDone: () => void }) {
  const [start, setStart] = useState<Start | null>(null);
  const [status, setStatus] = useState("pending");
  const [error, setError] = useState("");
  const done = useRef(onDone);
  const started = useRef(false);
  done.current = onDone;

  const requestCode = async () => {
    setError("");
    setStatus("pending");
    setStart(null);
    try { setStart(await api<Start>("/api/auth/start", "POST", {})); }
    catch (e) { setError((e as Error).message); }
  };

  useEffect(() => {
    // В StrictMode повтор эффекта не должен создавать второй код или повторять вход CLI.
    if (started.current) return;
    started.current = true;
    const cli = /^#\/cli-login\?token=([A-Za-z0-9_-]+)$/.exec(location.hash);
    const guest = /^#\/guest\/([A-Za-z0-9_-]+)$/.exec(location.hash);          // открытая гостевая ссылка (ADR-061)
    if (guest) {
      history.replaceState(null, "", location.pathname + location.search + "#/");
      api("/api/auth/guest", "POST", { token: guest[1] }).then(() => done.current()).catch((e) => { setError((e as Error).message); void requestCode(); });
      return;
    }
    if (cli) {
      history.replaceState(null, "", location.pathname + location.search);
      api("/api/auth/cli-login", "POST", { token: cli[1] }).then(() => done.current()).catch((e) => setError((e as Error).message));
      return;
    }
    void requestCode();
  }, []);

  useEffect(() => {
    if (!start) return;
    let active = true;
    const poll = async () => {
      if (!active) return;
      try {
        const result = await api<{ status: string }>(`/api/auth/poll/${start.attempt_id}`);
        if (!active) return;
        setStatus(result.status);
        if (result.status === "approved") { active = false; done.current(); }
        else if (DEAD_STATES.includes(result.status)) active = false;
      } catch { /* При кратком сетевом сбое следующий опрос повторит запрос. */ }
    };
    const timer = window.setInterval(() => void poll(), 2000);
    return () => { active = false; window.clearInterval(timer); };
  }, [start]);

  const dead = DEAD_STATES.includes(status);
  return (
    <main className="auth-page">
      <section className="auth-brand" aria-label="О сервисе">
        <a className="auth-home" href="/"><Logo />На главную</a>
        <div className="auth-pitch">
          <h1>Дежурный SRE-агент</h1>
          <p>Читает логи и состояние контейнеров, находит вероятную причину сбоя и предлагает исправление. Изменения проходят проверку по правилам проекта.</p>
        </div>
        <svg className="auth-pulse" viewBox="0 0 400 80" preserveAspectRatio="none" aria-hidden>
          <path d="M0 44h96l22-34 30 62 26-46 18 18h208" pathLength="1" />
        </svg>
      </section>

      <section className="auth-form" aria-live="polite">
        <header className="auth-form-head">
          <h2>Вход по приглашению</h2>
          <p className="muted">Подтвердите вход в Telegram-боте: пароль не нужен.</p>
        </header>

        <div className="auth-code">
          {start && !dead ? <>
            <QR value={start.link} logo label="QR-код со ссылкой для входа через Telegram" />
            <div className="auth-code-details">
              <span className="muted">Код входа</span>
              <strong className="auth-code-value" aria-label="Код входа">{start.code}</strong>
              {status === "choose" && <p className="auth-status" role="status">Выберите этот код в сообщении бота.</p>}
              {status === "approved" && <p className="auth-status" role="status">Вход подтверждён.</p>}
              <a className="btn auth-telegram" href={start.link} target="_blank" rel="noreferrer noopener">Открыть Telegram</a>
            </div>
          </> : dead ? <div className="auth-dead">
            <p className="error">{status === "denied" ? "Код не совпал, вход отклонён." : "Ссылка для входа истекла или уже использована."}</p>
            <Button onClick={() => void requestCode()}>Получить новый код</Button>
          </div> : error ? <p className="muted">Не удалось получить код входа.</p> : <Loading text="Готовим код входа…" />}
        </div>

        {start && !dead && <>
          <ol className="auth-steps">
            <li>Откройте бота: наведите камеру на QR-код или нажмите кнопку выше.</li>
            <li>Выберите в боте такой же код, как на экране.</li>
            <li>Страница откроется сама после подтверждения.</li>
          </ol>
          <p className="auth-expiry"><span className="auth-dot" aria-hidden />Одноразовая ссылка действует {Math.max(1, Math.ceil(start.expires_in / 60))} мин. и срабатывает один раз.</p>
        </>}

        {error && <p className="error" role="alert">{error}</p>}
        {error && !start && <Button kind="ghost" onClick={() => void requestCode()}>Повторить</Button>}
      </section>
    </main>
  );
}

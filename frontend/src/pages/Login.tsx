import { useEffect, useState } from "react";
import { api } from "../api";
import { Check, RefreshCw01, Send01 } from "@untitledui/icons";
import { Button, Logo, QR, Loading } from "../design/ui";

type Start = { attempt_id: string; code: string; link: string; expires_in: number };

/** Открывает бота в приложении Telegram через tg://, не создавая новую вкладку и не уходя со страницы входа. */
function openTelegram(e: React.MouseEvent, link: string) {
  const m = link.match(/^https:\/\/t\.me\/([^?/]+)\?start=(.+)$/);
  if (!m) return;
  e.preventDefault();
  window.location.href = `tg://resolve?domain=${m[1]}&start=${m[2]}`;
}

export default function Login({ onDone }: { onDone: () => void }) {
  const [s, setS] = useState<Start | null>(null);
  const [state, setState] = useState("pending");
  const [err, setErr] = useState("");
  const start = async () => { setErr(""); setState("pending"); try { setS(await api<Start>("/api/auth/start", "POST", {})); } catch (e) { setErr((e as Error).message); } };
  useEffect(() => {
    // Вход по одноразовой ссылке из командной строки: токен в части после #, на сервер в адресе не уходит
    const m = /^#\/cli-login\?token=([A-Za-z0-9_-]+)$/.exec(location.hash);
    const g = /^#\/guest\/([A-Za-z0-9_-]+)$/.exec(location.hash);          // открытая гостевая ссылка (ADR-061): токен в части после #, на сервер в адресе не уходит
    if (g) {
      history.replaceState(null, "", location.pathname + "#/");
      api("/api/auth/guest", "POST", { token: g[1] }).then(onDone).catch((e) => { setErr((e as Error).message); void start(); });
      return;
    }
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
        if (r.status === "approved") { clearInterval(t); setTimeout(onDone, 2800); }  // пауза: успеваем показать, что вход подтверждён
        if (["expired", "denied", "used", "unknown"].includes(r.status)) clearInterval(t);
      } catch { /* сеть моргнула: следующий опрос повторит */ }
    }, 2000);
    return () => clearInterval(t);
  }, [s, onDone]);
  const dead = ["expired", "denied", "used", "unknown"].includes(state);
  return (
    <main className="auth">
      <section className="auth-brand" aria-label="О сервисе">
        <Logo />
        <div className="auth-pitch">
          <h1>Дежурный SRE-агент</h1>
          <p>Читает логи и состояние контейнеров, находит вероятную причину сбоя и предлагает исправление. Любое действие выполняется только после подтверждения людей.</p>
        </div>
        <svg className="auth-pulse" viewBox="0 0 400 80" preserveAspectRatio="none" aria-hidden>
          <path d="M0 44h96l22-34 30 62 26-46 18 18h208" pathLength="1" />
        </svg>
      </section>

      <section className="auth-form" aria-live="polite">
        <div>
          <h2>Вход по приглашению</h2>
          <p className="muted">Подтвердите вход в Telegram-боте: пароль не нужен.</p>
        </div>

        {s && !dead && <>
          <div className={"auth-code" + (state === "approved" || state === "choose" ? " done" : "")}>
            <QR value={s.link} logo label="QR-код со ссылкой для входа через Telegram" />
            <div>
              <span className="muted">Код входа</span>
              <div className="code" aria-label="Код входа">{s.code}</div>
            </div>
            {(state === "choose" || state === "approved") && <div className={"auth-plate" + (state === "approved" ? " ok" : "")} role="status">
              {state === "approved"
                ? <><Check size={28} /><b>Вход подтверждён</b><small>Открываем приложение…</small></>
                : <><small>Вы в боте</small><b>Выберите код</b><span className="code-hint">{s.code}</span><small>Нажмите его в сообщении бота</small></>}
            </div>}
          </div>
          <ol className="auth-steps">
            <li>Откройте бота: наведите камеру на QR-код или нажмите кнопку ниже.</li>
            <li>Выберите в боте такой же код, как на экране.</li>
            <li>Страница откроется сама.</li>
          </ol>
          <div className="actions">
            <a className="btn" href={s.link} onClick={e => openTelegram(e, s.link)}><Send01 size={18} />Открыть в Telegram</a>
          </div>
          <p className="auth-wait"><span className="auth-dot" aria-hidden />Ждём подтверждения в боте. Ссылка действует {Math.round(s.expires_in / 60)} мин и срабатывает один раз.</p>
        </>}

        {!s && !dead && !err && <Loading text="Готовим код входа…" />}

        {dead && <div className="auth-dead">
          <p className="error">{state === "denied" ? "Код не совпал, вход отклонён." : "Время ссылки вышло."}</p>
          <Button onClick={start}><RefreshCw01 size={18} />Получить новый код</Button>
        </div>}
        {err && <p className="error">{err}</p>}
      </section>
    </main>
  );
}

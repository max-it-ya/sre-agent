import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError, Req } from "./api";
import { AppCtx, Ctx } from "./ctx";
import Login from "./pages/Login";
import Overview from "./pages/Overview";
import Deploy from "./pages/Deploy";
import Backups from "./pages/Backups";
import Services from "./pages/Services";
import Env from "./pages/Env";
import Tests from "./pages/Tests";
import People from "./pages/People";
import Operations from "./pages/Operations";
import Stand from "./pages/Stand";
import ReleaseBanner from "./pages/ReleaseBanner";

const ROUTES: [string, string, () => JSX.Element][] = [
  ["/", "Обзор", Overview], ["/deploy", "Выкладка", Deploy], ["/services", "Сервисы", Services], ["/stand", "Стенд", Stand], ["/env", "Окружение", Env],
  ["/backups", "Резервные копии", Backups], ["/tests", "Тесты", Tests], ["/people", "Люди", People], ["/ops", "Операции", Operations],
];
const useHash = () => {
  const [h, setH] = useState(location.hash.slice(1) || "/");
  useEffect(() => { const f = () => setH(location.hash.slice(1) || "/"); addEventListener("hashchange", f); return () => removeEventListener("hashchange", f); }, []);
  return h;
};

export default function App() {
  const [me, setMe] = useState<Ctx["me"] | null | undefined>(undefined);
  const [requests, setRequests] = useState<Req[]>([]);
  const [toast, setToast] = useState("");
  const route = useHash();

  const loadMe = useCallback(() => api<Ctx["me"]>("/api/me").then(setMe).catch((e) => setMe(e instanceof ApiError && e.status === 401 ? null : null)), []);
  useEffect(() => { void loadMe(); }, [loadMe]);

  const refresh = useCallback(() => { api<{ requests: Req[] }>("/api/requests").then((r) => setRequests(r.requests)).catch(() => {}); }, []);
  useEffect(() => { if (!me) return; refresh(); const t = setInterval(refresh, 4000); return () => clearInterval(t); }, [me, refresh]);

  const notify = useCallback((m: string) => { setToast(m); setTimeout(() => setToast(""), 5000); }, []);
  const propose = useCallback(async (action: string, params: Record<string, unknown> = {}, ok?: string) => {
    try {
      const r = await api<{ summary: string; status: string }>("/api/requests", "POST", { action, params });
      notify(r.status === "pending" ? "Заявка создана: её должен подтвердить другой админ (остальным админам ушло сообщение в Telegram)" : ok ?? `Запущено: ${r.summary}`);
      refresh();
    }
    catch (e) { notify((e as Error).message); }
  }, [notify, refresh]);

  const ctx = useMemo(() => me ? ({ me, requests, refresh, notify, propose }) : null, [me, requests, refresh, notify, propose]);

  if (me === undefined) return <p className="muted" style={{ padding: 24 }}>Загружаем…</p>;
  if (me === null) return <Login onDone={loadMe} />;

  const waiting = requests.filter((r) => r.status === "pending" && r.initiator !== me.tg_id).length;
  const Page = (ROUTES.find(([p]) => p === route) ?? ROUTES[0])[2];

  return (
    <AppCtx.Provider value={ctx!}>
      <div className="shell">
        <aside className="rail">
          <div className="brand"><b>Сервис деплоя</b><span>{me.deploy_host}</span></div>
          <nav className="nav" aria-label="Разделы">
            {ROUTES.map(([p, label]) => (
              <a key={p} href={`#${p}`} aria-current={route === p || (p === "/" && !ROUTES.some(([q]) => q === route)) ? "page" : undefined}>
                {label}{p === "/ops" && waiting > 0 && <span className="badge sign" style={{ marginLeft: 6 }}>{waiting}</span>}
              </a>
            ))}
          </nav>
          <div className="rail-foot">
            <span>{me.name || `id ${me.tg_id}`}</span>
            <a href="#/" onClick={async (e) => { e.preventDefault(); await api("/api/auth/logout", "POST", {}); setMe(null); }}>Выйти</a>
          </div>
        </aside>
        <main className="main">
          <ReleaseBanner />
          <Page />
        </main>
      </div>
      {toast && <div className="toast" role="status">{toast}</div>}
    </AppCtx.Provider>
  );
}

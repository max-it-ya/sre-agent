import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, isActive, Me, Req, ROLE_LABEL } from "./api";
import { AppCtx, Ctx } from "./ctx";
import { ThemeProvider } from "@gravity-ui/uikit";
import { Badge, Icon, Logo, StatusBadge, Loading } from "./design/ui";
import Chat from "./pages/Chat";
import Login from "./pages/Login";
import Memory from "./pages/Memory";
import Requests, { RequestCard } from "./pages/Requests";
import { Costs } from "./pages/Info";
import { Connectors } from "./pages/Connectors";
import Settings from "./pages/Settings";
import Docs from "./pages/Docs";
import Offender from "./pages/Offender";
import Incidents from "./pages/Incidents";

const ROUTES: [string, string, () => JSX.Element][] = [
  ["/", "Чат", Chat], ["/incidents", "Инциденты", Incidents], ["/requests", "Подтверждения", Requests], ["/memory", "Память", Memory],
  ["/doc", "Документы", Docs], ["/connectors", "Коннекторы", Connectors], ["/costs", "Расходы", Costs], ["/offender", "Нарушитель", Offender], ["/settings", "Настройки", Settings],
];
type Theme = "dark" | "light";
const saved = (k: string) => { try { return localStorage.getItem(k); } catch { return null; } };
const save = (k: string, v: string) => { try { localStorage.setItem(k, v); } catch { /* приватный режим: настройка не запомнится */ } };
const useHash = () => {
  const [h, setH] = useState(location.hash.slice(1) || "/");
  useEffect(() => { const f = () => setH(location.hash.slice(1) || "/"); addEventListener("hashchange", f); return () => removeEventListener("hashchange", f); }, []);
  return h;
};

function Shell({ theme, setTheme }: { theme: Theme; setTheme: (t: Theme) => void }) {
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  const [requests, setRequests] = useState<Req[]>([]);
  const [toast, setToast] = useState("");
  const [more, setMore] = useState(false);
  const route = useHash();
  useEffect(() => { setMore(false); }, [route]);
  const [compact, setCompact] = useState(() => saved("rail-compact") === "1");
  useEffect(() => { save("rail-compact", compact ? "1" : "0"); }, [compact]);
  const loadMe = useCallback(() => api<Me>("/api/me").then(setMe).catch(() => setMe(null)), []);
  useEffect(() => { void loadMe(); }, [loadMe]);
  useEffect(() => { if (!me) return; const t = setInterval(loadMe, 60000); return () => clearInterval(t); }, [me?.tg_id, loadMe]);       // ADR-046: плашка гранта обновляется раз в минуту
  const refresh = useCallback(() => { api<{ items: Req[] }>("/api/requests").then((r) => setRequests(r.items)).catch(() => {}); }, []);
  const hasLive = requests.some((r) => isActive(r.status));                       // пока есть ожидающая заявка, опрашиваем чаще (ADR-037)
  useEffect(() => { if (!me) return; refresh(); const t = setInterval(refresh, hasLive ? 2000 : 4000); return () => clearInterval(t); }, [me, refresh, hasLive]);
  // Плашка не исчезает молча: после решения на несколько секунд показываем итог заявки
  const [shown, setShown] = useState<Record<string, number>>({});
  const prevWaiting = useRef<string[]>([]);
  useEffect(() => {
    if (!me) return;
    const now = Date.now();
    const waitingNow = requests.filter((r) => r.status === "pending" && !r.conversation_id && me.role !== "guest" && !r.signers.some((g) => g.tg_id === me.tg_id)).map((r) => r.id);
    setShown((s) => {
      const next = { ...s };
      for (const id of prevWaiting.current) if (!waitingNow.includes(id) && !(id in next)) next[id] = now + 8000;
      for (const r of requests) if (r.id in next && (r.status === "approved" || r.status === "executing")) next[r.id] = now + 8000;     // ждём конечный итог
      return JSON.stringify(next) === JSON.stringify(s) ? s : next;
    });
    prevWaiting.current = waitingNow;
  }, [requests, me]);
  const [, tick] = useState(0);
  useEffect(() => { if (!Object.keys(shown).length) return; const t = setInterval(() => tick((n) => n + 1), 1000); return () => clearInterval(t); }, [shown]);
  const notify = useCallback((m: string) => { setToast(m); setTimeout(() => setToast(""), 5000); }, []);
  const ctx = useMemo<Ctx | null>(() => me ? { me, requests, refresh, notify } : null, [me, requests, refresh, notify]);

  if (me === undefined) return <div style={{ padding: 24 }}><Loading /></div>;
  if (me === null) return <Login onDone={loadMe} />;
  const pending = requests.filter((r) => r.status === "pending" && r.params?.inline !== true);      // заявки «в чате» (ADR-042) показываются только в диалоге
  // заявки из чата подтверждаются в самом чате и в плашку не попадают (ADR-037)
  const waiting = pending.filter((r) => !r.conversation_id && me.role !== "guest" && !r.signers.some((s) => s.tg_id === me.tg_id));
  const outcomes = requests.filter((r) => shown[r.id] && shown[r.id] > Date.now() && !waiting.some((w) => w.id === r.id));
  const ROUTES_ALLOWED = ROUTES.filter(([p]) => (p !== "/settings" && p !== "/offender") || me.role === "admin");
  const base = "/" + ((route.split("?")[0]).split("/")[1] ?? "");
  const active = ROUTES_ALLOWED.find(([p]) => p === base) ? base : "/";
  const Page = (ROUTES_ALLOWED.find(([p]) => p === active) ?? ROUTES[0])[2];
  // На телефоне — нижняя навигация: четыре главных раздела и «Ещё» с остальными (только там роль и тема)
  const MOBILE_TABS = ["/", "/requests", "/doc", "/costs"];
  const SHORT: Record<string, string> = { "/requests": "Заявки" };
  const primary = ROUTES_ALLOWED.filter(([p]) => MOBILE_TABS.includes(p));
  const rest = ROUTES_ALLOWED.filter(([p]) => !MOBILE_TABS.includes(p));
  return (
    <AppCtx.Provider value={ctx!}>
      <div className={`shell ${compact ? "compact" : ""}`}>
        <aside className={`rail ${compact ? "compact" : ""}`}>
          <div className="brand"><Logo /><div className="brand-text"><b>Дежурный SRE‑агент</b><span>{ROLE_LABEL[me.role]}</span></div></div>
          <nav className="nav" aria-label="Разделы">
            {ROUTES_ALLOWED.map(([p, label]) => (
              <a key={p} href={`#${p}`} title={label} aria-current={active === p ? "page" : undefined}>
                <Icon name={p} /><span className="nav-label">{label}</span>
                {p === "/requests" && pending.length > 0 && <span className="count">{pending.length}</span>}
              </a>
            ))}
          </nav>
          <div className="rail-foot">
            <div className="rail-user"><span>{me.name || `id ${me.tg_id}`}</span>{me.expires_at && <Badge>доступ ограничен по времени</Badge>}</div>
            <div className="rail-tools">
              <button className="icon-btn" title={theme === "dark" ? "Светлая тема" : "Тёмная тема"} aria-label={theme === "dark" ? "Включить светлую тему" : "Включить тёмную тему"} onClick={() => setTheme(theme === "dark" ? "light" : "dark")}><Icon name={theme === "dark" ? "sun" : "moon"} /></button>
              <button className="icon-btn" title="Выйти" aria-label="Выйти" onClick={async () => { await api("/api/auth/logout", "POST", {}); setMe(null); }}><Icon name="out" /></button>
              <button className="icon-btn" title={compact ? "Развернуть меню" : "Свернуть меню"} aria-label={compact ? "Развернуть меню" : "Свернуть меню"} aria-pressed={compact} onClick={() => setCompact(!compact)}><Icon name={compact ? "expand" : "collapse"} /></button>
            </div>
          </div>
        </aside>
        <main className={`main ${active === "/" ? "main-chat" : ""}`}>
          {me.guest_link && <div className="banner quiet" role="status" style={{ marginBottom: 24 }}><b>Гостевой доступ.</b> Можно общаться с агентом в чате и смотреть разделы. Подтверждать и менять что-либо нельзя, секреты и люди скрыты.</div>}
          {(me.grant?.level === "warn" || me.grant?.level === "stop") && (
            <div className={`banner grant-banner ${me.grant.level === "stop" ? "bad" : ""}`} role={me.grant.level === "stop" ? "alert" : "status"} style={{ marginBottom: 24 }}>
              {me.grant.level === "stop"
                ? <><b>Грант закончился, агенты отключены.</b> Увеличьте грант.{me.role === "admin" && <> Подробности и снятие блока: <a href="#/costs">«Расходы»</a>.</>}</>
                : <><b>Грант заканчивается.</b> Запросите новый грант и пополните, иначе будет блокировка.{me.role === "admin" && me.grant.balance !== undefined && <> Остаток: {me.grant.balance.toLocaleString("ru-RU", { minimumFractionDigits: 2 })} ₽ · <a href="#/costs">«Расходы»</a>.</>}</>}
            </div>
          )}
          {(waiting.length > 0 || outcomes.length > 0) && route !== "/requests" && (
            <div className="pending-strip" style={{ marginBottom: 24 }}>
              {waiting.length > 0 && <h2>Ждут вашего подтверждения</h2>}
              {waiting.slice(0, 2).map((r) => <RequestCard key={r.id} r={r} />)}
              {outcomes.map((r) => <div key={r.id} className={`panel outcome ${r.status === "done" ? "ok" : r.status === "failed" ? "bad" : ""}`} role="status">
                <span className="outcome-mark" aria-hidden><Icon name={r.status === "done" ? "check" : r.status === "failed" ? "alert" : "clock"} /></span>
                <b>{r.summary}</b><StatusBadge status={r.status} />
              </div>)}
            </div>
          )}
          <Page />
        </main>
      </div>
      <nav className="tabbar" aria-label="Разделы">
        {primary.map(([p, label]) => (
          <a key={p} href={`#${p}`} aria-current={active === p ? "page" : undefined}>
            <Icon name={p} /><span>{SHORT[p] ?? label}</span>
            {p === "/requests" && pending.length > 0 && <span className="count">{pending.length}</span>}
          </a>
        ))}
        <button type="button" className={rest.some(([p]) => p === active) ? "current" : ""} aria-expanded={more} onClick={() => setMore((v) => !v)}>
          <Icon name="expand" /><span>Ещё</span>
        </button>
      </nav>
      {more && (
        <div className="sheet" role="dialog" aria-modal="true" aria-label="Ещё">
          <button type="button" className="sheet-backdrop" aria-label="Закрыть" onClick={() => setMore(false)} />
          <div className="sheet-panel">
            <div className="sheet-head"><Logo /><div><b>{me.name || `id ${me.tg_id}`}</b><div className="muted">{ROLE_LABEL[me.role]}</div></div></div>
            <nav className="sheet-nav">
              {rest.map(([p, label]) => <a key={p} href={`#${p}`} aria-current={active === p ? "page" : undefined} onClick={() => setMore(false)}><Icon name={p} /><span>{label}</span></a>)}
            </nav>
            <div className="sheet-tools">
              <button type="button" onClick={() => { setTheme(theme === "dark" ? "light" : "dark"); setMore(false); }}><Icon name={theme === "dark" ? "sun" : "moon"} />{theme === "dark" ? "Светлая тема" : "Тёмная тема"}</button>
              <button type="button" onClick={async () => { await api("/api/auth/logout", "POST", {}); setMe(null); }}><Icon name="out" />Выйти</button>
            </div>
          </div>
        </div>
      )}
      {toast && <div className="toast" role="status">{toast}</div>}
    </AppCtx.Provider>
  );
}

export default function App() {
  const [theme, setTheme] = useState<Theme>(() => (saved("theme") === "light" ? "light" : "dark"));
  useEffect(() => { document.documentElement.dataset.theme = theme; save("theme", theme); }, [theme]);
  return <ThemeProvider theme={theme}><Shell theme={theme} setTheme={setTheme} /></ThemeProvider>;
}

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { isLanding, sessionTarget } from "./navigation";
import Landing from "./pages/Landing";
import { flushSync } from "react-dom";
import { api, ApiError, fmt, isActive, Me, Req, ROLE_LABEL } from "./api";
import { AppCtx, Ctx } from "./ctx";
import { ThemeProvider } from "@gravity-ui/uikit";
import { Avatar, Badge, Button, DismissibleBanner, Field, Icon, Loading, Logo, StatusBadge } from "./design/ui";
import { Popup } from "./design/Popup";
import Login from "./pages/Login";
import Chat from "./pages/Chat";
import Memory from "./pages/Memory";
import Requests, { RequestCard } from "./pages/Requests";
import { Costs } from "./pages/Info";
import { Connectors } from "./pages/Connectors";
import Settings from "./pages/Settings";
import Docs from "./pages/Docs";
import Offender from "./pages/Offender";
import Incidents from "./pages/Incidents";
import { getRequestStripClassName } from "./notificationVisibility.js";

const ROUTES: [string, string, () => JSX.Element][] = [
  ["/", "Чат", Chat], ["/incidents", "Инциденты", Incidents], ["/requests", "Подтверждения", Requests], ["/memory", "Память", Memory],
  ["/doc", "Документы", Docs], ["/connectors", "Коннекторы", Connectors], ["/costs", "Расходы", Costs], ["/offender", "Нарушитель", Offender], ["/settings", "Настройки", Settings],
];
type Theme = "dark" | "light";
type Palette = "lime" | "ocean" | "iris";
type NotifPrefs = { requests: boolean; outcomes: boolean; grant: boolean; incidents: boolean };
const NOTIF_DEFAULTS: NotifPrefs = { requests: true, outcomes: true, grant: true, incidents: true };
const NOTIF_KINDS: [keyof NotifPrefs, string][] = [["requests", "Заявки на подтверждение"], ["outcomes", "Итоги заявок"], ["grant", "Грант: предупреждение и блок"], ["incidents", "Открытые инциденты"]];
type BellNotice = { id: string; kind: keyof NotifPrefs; title: string; meta: string; href: string; requestId?: string; status?: string };
type SavedNotice = BellNotice & { receivedAt: number; unread: boolean; dismissed?: boolean };
const loadNoticeHistory = (): SavedNotice[] => {
  try {
    const value: unknown = JSON.parse(saved("notification-history") ?? "[]");
    if (!Array.isArray(value)) return [];
    return value.filter((n): n is SavedNotice => n && typeof n.id === "string" && typeof n.title === "string" && typeof n.meta === "string" && typeof n.href === "string" && typeof n.receivedAt === "number" && typeof n.unread === "boolean" && ["requests", "outcomes", "grant", "incidents"].includes(n.kind)).slice(0, 100);
  } catch { return []; }
};
type Profile = { first: string; last: string; nick: string; avatar: string | null };
const PROFILE_DEFAULTS: Profile = { first: "", last: "", nick: "", avatar: null };
const saved = (k: string) => { try { return localStorage.getItem(k); } catch { return null; } };
const save = (k: string, v: string) => { try { localStorage.setItem(k, v); } catch { /* приватный режим: настройка не запомнится */ } };
const loadProfile = (): Profile => {
  try {
    const value = JSON.parse(saved("profile") ?? "{}");
    if (value.first === "Демо" && value.last === "Админ" && value.nick === "demo_admin") return PROFILE_DEFAULTS;
    return {
      first: typeof value.first === "string" ? value.first : "",
      last: typeof value.last === "string" ? value.last : "",
      nick: typeof value.nick === "string" ? value.nick : "",
      avatar: typeof value.avatar === "string" ? value.avatar : null,
    };
  } catch { return PROFILE_DEFAULTS; }
};
const useHash = () => {
  const [h, setH] = useState(location.hash.slice(1) || "/");
  useEffect(() => { const f = () => setH(location.hash.slice(1) || "/"); addEventListener("hashchange", f); return () => removeEventListener("hashchange", f); }, []);
  return h;
};

/** Редактирование профиля: аватарка, имя, фамилия, ник и роль. Хранится локально. */
function ProfileEditor({ profile, role, onSave, onClose }: { profile: Profile; role: string; onSave: (p: Profile) => void; onClose: () => void }) {
  const [d, setD] = useState(profile);
  const [err, setErr] = useState("");
  const file = useRef<HTMLInputElement>(null);
  const full = [d.first, d.last].filter(Boolean).join(" ") || d.nick;
  const pick = (f: File | undefined) => {
    if (!f) return;
    if (!f.type.startsWith("image/")) { setErr("Нужен файл картинки"); return; }
    if (f.size > 512 * 1024) { setErr("Картинка больше 512 КБ"); return; }
    setErr("");
    const r = new FileReader();
    r.onload = () => setD((p) => ({ ...p, avatar: String(r.result) }));
    r.readAsDataURL(f);
  };
  return (
    <Popup title="Редактировать профиль" className="popup-profile" onClose={onClose} onConfirm={() => onSave({ ...d, nick: d.nick.replace(/^@+/, "").trim() })}>
      <div className="profile-edit">
        <div className="profile-top">
          <div className="profile-avatar-col">
            <button type="button" className="profile-avatar-btn" onClick={() => file.current?.click()} title="Загрузить аватар" aria-label="Загрузить аватар">
              <Avatar name={full} src={d.avatar} size={120} />
              <span className="profile-avatar-hover" aria-hidden><Icon name="upload" /></span>
              {d.avatar && <span className="profile-avatar-remove" role="button" tabIndex={0} title="Убрать аватар" aria-label="Убрать аватар" onClick={(e) => { e.stopPropagation(); setD({ ...d, avatar: null }); }} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); setD({ ...d, avatar: null }); } }}><Icon name="trash" /></span>}
            </button>
             <span className="profile-role-under">{ROLE_LABEL[role] ?? role}</span>
          </div>
          <div className="profile-fields">
            {err && <div className="error" role="alert">{err}</div>}
            <div className="profile-name-row">
              <Field label="Имя"><input className="input" size={Math.max(d.first.length + 2, 10)} value={d.first} maxLength={40} onChange={(e) => setD({ ...d, first: e.target.value })} /></Field>
              <Field label="Фамилия"><input className="input" size={Math.max(d.last.length + 2, 10)} value={d.last} maxLength={40} onChange={(e) => setD({ ...d, last: e.target.value })} /></Field>
            </div>
            <Field label="Ник" hint="Без @ — он добавляется сам"><input className="input" value={d.nick} maxLength={32} onChange={(e) => setD({ ...d, nick: e.target.value })} /></Field>
          </div>
        </div>
        <input ref={file} type="file" accept="image/*" hidden onChange={(e) => { pick(e.target.files?.[0]); e.target.value = ""; }} />
      </div>
    </Popup>
  );
}

function Shell({ me, setMe, onLogout, theme, setTheme, palette, setPalette }: { me: Me; setMe: (me: Me) => void; onLogout: () => void; theme: Theme; setTheme: (t: Theme) => void; palette: Palette; setPalette: (p: Palette) => void }) {
  const [requests, setRequests] = useState<Req[]>([]);
  const [toast, setToast] = useState("");
  const [more, setMore] = useState(false);
  const [mobileLayout, setMobileLayout] = useState(() => window.matchMedia("(max-width: 768px)").matches);
  useEffect(() => {
    const fit = () => setMobileLayout(window.matchMedia("(max-width: 768px)").matches);
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, []);
  useEffect(() => { if (!mobileLayout) setMore(false); }, [mobileLayout]);
  const route = useHash();
  useEffect(() => { setMore(false); }, [route]);
  const [compact, setCompact] = useState(() => saved("rail-compact") === "1");
  useEffect(() => { save("rail-compact", compact ? "1" : "0"); }, [compact]);
  const [profile, setProfile] = useState<Profile>(loadProfile);
  useEffect(() => { save("profile", JSON.stringify(profile)); }, [profile]);
  const [editProfile, setEditProfile] = useState(false);
  const switchTheme = (next: Theme, event?: React.MouseEvent<HTMLElement>) => {
    if (next === theme) return;
    const root = document.documentElement;
    if (event) {
      const rect = event.currentTarget.getBoundingClientRect();
      root.style.setProperty("--theme-origin-x", `${rect.left + rect.width / 2}px`);
      root.style.setProperty("--theme-origin-y", `${rect.top + rect.height / 2}px`);
    }
    const doc = document as Document & { startViewTransition?: (update: () => void) => { finished: Promise<void> } };
    if (doc.startViewTransition && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      doc.startViewTransition(() => flushSync(() => setTheme(next)));
    } else setTheme(next);
  };
  const fullName = [profile.first, profile.last].filter(Boolean).join(" ") || me.name || `id ${me.tg_id}`;
  const loadMe = useCallback(() => api<Me>("/api/me").then(setMe).catch(() => {}), [setMe]);
  useEffect(() => { const t = setInterval(loadMe, 60000); return () => clearInterval(t); }, [loadMe]);       // ADR-046: плашка гранта обновляется раз в минуту
  const refresh = useCallback(() => { api<{ items: Req[] }>("/api/requests").then((r) => setRequests(r.items)).catch(() => {}); }, []);
  const hasLive = requests.some((r) => isActive(r.status));                       // пока есть ожидающая заявка, опрашиваем чаще (ADR-037)
  useEffect(() => { refresh(); const t = setInterval(refresh, hasLive ? 2000 : 4000); return () => clearInterval(t); }, [refresh, hasLive]);
  // Плашка не исчезает молча: после решения на несколько секунд показываем итог заявки
  const [shown, setShown] = useState<Record<string, number>>({});
  const prevWaiting = useRef<string[]>([]);
  useEffect(() => {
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
  // Плашка уведомлений свёрнута пользователем для конкретного набора заявок;
  // новая заявка меняет подпись набора — плашка появляется снова (с анимацией выезда)
  const [stripDismissed, setStripDismissed] = useState<string | null>(null);
  // Какие уведомления приходят — выбирается шестерёнкой в списке колокольчика, помнится между заходами
  const [prefs, setPrefs] = useState<NotifPrefs>(() => { try { return { ...NOTIF_DEFAULTS, ...JSON.parse(saved("notif-prefs") ?? "{}") }; } catch { return NOTIF_DEFAULTS; } });
  useEffect(() => { save("notif-prefs", JSON.stringify(prefs)); }, [prefs]);
  const [noticeHistory, setNoticeHistory] = useState<SavedNotice[]>(loadNoticeHistory);
  useEffect(() => { save("notification-history", JSON.stringify(noticeHistory.slice(0, 100))); }, [noticeHistory]);
  const [bellOpen, setBellOpen] = useState(false);
  const [showPrefs, setShowPrefs] = useState(false);
  const [bellPos, setBellPos] = useState<{ left: number; bottom: number } | null>(null);
  const bellPopRef = useRef<HTMLDivElement>(null);
  const bellBtnRef = useRef<HTMLButtonElement>(null);
  const notifyStripRef = useRef<HTMLDivElement>(null);
  const [notifyPos, setNotifyPos] = useState<{ left: number; top: number; origin: string } | null>(null);
  const [openIncidents, setOpenIncidents] = useState<{ id: string; title: string; service: string }[]>([]);
  useEffect(() => {
    const load = () => { api<any>("/api/incidents").then((s) => setOpenIncidents((s.incidents ?? []).filter((i: any) => i.status === "open" && !i.merged_into))).catch(() => {}); };
    load(); const t = setInterval(load, 30000); return () => clearInterval(t);
  }, []);
  // Список колокольчика закрывается кликом мимо и по Escape; сам колокольчик ничего не переключает
  useEffect(() => {
    if (!bellOpen) return;
    const close = (e: MouseEvent) => { if (bellPopRef.current && !bellPopRef.current.contains(e.target as Node) && !(e.target as HTMLElement).closest(".bell-btn,.sheet-user-card")) setBellOpen(false); };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") setBellOpen(false); };
    document.addEventListener("mousedown", close); document.addEventListener("keydown", key);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", key); };
  }, [bellOpen]);
  const [, tick] = useState(0);
  useEffect(() => { if (!Object.keys(shown).length) return; const t = setInterval(() => tick((n) => n + 1), 1000); return () => clearInterval(t); }, [shown]);
  const notify = useCallback((m: string) => { setToast(m); setTimeout(() => setToast(""), 5000); }, []);
  const ctx = useMemo<Ctx>(() => ({ me, requests, refresh, notify }), [me, requests, refresh, notify]);

  const pending = requests.filter((r) => r.status === "pending" && r.params?.inline !== true);      // заявки «в чате» (ADR-042) показываются только в диалоге
  // заявки из чата подтверждаются в самом чате и в плашку не попадают (ADR-037)
  const waiting = pending.filter((r) => !r.conversation_id && me.role !== "guest" && !r.signers.some((s) => s.tg_id === me.tg_id));
  const outcomes = requests.filter((r) => shown[r.id] && shown[r.id] > Date.now() && !waiting.some((w) => w.id === r.id));
  // В «Памяти» все её заявки уже показаны над списком записей.
  const stripWaiting = prefs.requests
    ? waiting.filter((r) => route.split("?")[0] !== "/memory" || !r.action.startsWith("memory_"))
    : [];
  const stripOutcomes = prefs.outcomes ? outcomes : [];
  const stripSig = [...stripWaiting.map((r) => r.id), ...stripOutcomes.map((r) => `${r.id}:${r.status}`)].join(",");
  const stripHasItems = (stripWaiting.length > 0 || stripOutcomes.length > 0) && route !== "/requests";
  const stripVisible = stripHasItems && stripDismissed !== stripSig;
  const stripClassName = getRequestStripClassName(stripVisible, mobileLayout, route);
  const showStrip = stripClassName !== null;
  useLayoutEffect(() => {
    if (!showStrip) return;
    const place = () => {
      const vw = window.innerWidth, vh = window.innerHeight;
      if (vw <= 860) { setNotifyPos({ left: 12, top: 12, origin: "top left" }); return; }
      const anchor = bellBtnRef.current?.getBoundingClientRect();
      if (!anchor || !anchor.width) { setNotifyPos({ left: 12, top: 12, origin: "top left" }); return; }
      const width = Math.min(380, vw - 24);
      const height = notifyStripRef.current?.offsetHeight || 280;
      let left = anchor.right + 12;
      let origin = "left center";
      if (left + width > vw - 12) { left = Math.max(12, anchor.left - width - 12); origin = "right center"; }
      const maxTop = Math.max(12, vh - height - 12);
      const top = Math.max(12, Math.min(maxTop, anchor.top + (anchor.height - height) / 2));
      setNotifyPos({ left, top, origin });
    };
    place();
    window.addEventListener("resize", place);
    return () => window.removeEventListener("resize", place);
  }, [showStrip, stripSig, compact]);
  // Единый список для колокольчика: заявки, итоги, грант, инциденты — по настроенным видам
  const notifs: BellNotice[] = [
    ...(prefs.requests ? waiting.map((r) => ({ id: `r${r.id}`, kind: "requests" as const, title: r.summary, meta: `Ждёт подтверждения · ${fmt(r.created)}`, href: "#/requests", requestId: r.id })) : []),
    ...(prefs.outcomes ? outcomes.map((r) => ({ id: `o${r.id}:${r.status}`, kind: "outcomes" as const, title: r.summary, meta: `Итог заявки · ${r.result || r.status}`, href: "#/requests", requestId: r.id, status: r.status })) : []),
    ...(prefs.grant && (me.grant?.level === "warn" || me.grant?.level === "stop") ? [{ id: `grant:${me.grant.level}`, kind: "grant" as const, title: me.grant.level === "stop" ? "Грант закончился, агенты отключены" : "Грант заканчивается", meta: me.grant.balance !== undefined ? `Остаток: ${me.grant.balance.toLocaleString("ru-RU", { minimumFractionDigits: 2 })} ₽` : "Пополните грант", href: "#/costs" }] : []),
    ...(prefs.incidents ? openIncidents.map((i) => ({ id: `i${i.id}`, kind: "incidents" as const, title: i.title, meta: `Открытый инцидент${i.service ? ` · ${i.service}` : ""}`, href: `#/incidents?incident=${i.id}` })) : []),
  ];
  const noticesSignature = notifs.map((n) => [n.id, n.title, n.meta, n.href].join("\u001f")).join("\u001e");
  useEffect(() => {
    const latest = new Map(notifs.map((n) => [n.id, n]));
    const receivedAt = Date.now();
    setNoticeHistory((prev) => {
      let changed = false;
      const known = new Set(prev.map((n) => n.id));
      const additions: SavedNotice[] = [];
      for (const n of notifs) if (!known.has(n.id)) {
        additions.push({ ...n, receivedAt, unread: true });
        changed = true;
      }
      const updated = prev.map((old) => {
        const current = latest.get(old.id);
        if (!current || (current.title === old.title && current.meta === old.meta && current.href === old.href)) return old;
        changed = true;
        return { ...old, ...current };
      });
      return changed ? [...additions, ...updated].slice(0, 100) : prev;
    });
  // Signature prevents polling renders from rewriting or re-ordering unchanged notices.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [noticesSignature]);
  const visibleNoticeHistory = noticeHistory.filter((item) => !item.dismissed);
  const unreadCount = visibleNoticeHistory.reduce((n, item) => n + Number(item.unread), 0);
  const arrivalToken = visibleNoticeHistory[0] ? `${visibleNoticeHistory[0].id}:${visibleNoticeHistory[0].receivedAt}` : "none";
  // Колокольчик только показывает/прячет список у себя — вкладки при этом не переключаются
  const toggleBell = (e: React.MouseEvent<HTMLElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    setBellPos({ left: Math.max(12, Math.min(r.right + 10, window.innerWidth - 412)), bottom: Math.max(10, window.innerHeight - r.top + 10) });
    const opening = !bellOpen;
    if (opening && showStrip) setStripDismissed(stripSig);
    setBellOpen(opening);
  };
  const ROUTES_ALLOWED = ROUTES.filter(([p]) => (p !== "/settings" && p !== "/offender") || me.role === "admin");
  const base = "/" + ((route.split("?")[0]).split("/")[1] ?? "");
  const active = ROUTES_ALLOWED.find(([p]) => p === base) ? base : "/";
  const Page = (ROUTES_ALLOWED.find(([p]) => p === active) ?? ROUTES[0])[2];
  // На телефоне — нижняя навигация: четыре главных раздела и «Ещё» с остальными (только там роль и тема)
  const MOBILE_TABS = ["/", "/requests", "/doc", "/costs"];
  const SHORT: Record<string, string> = { "/requests": "Заявки" };
  const primary = ROUTES_ALLOWED.filter(([p]) => MOBILE_TABS.includes(p));
  const rest = ROUTES_ALLOWED.filter(([p]) => !MOBILE_TABS.includes(p));
  const logout = async () => {
    try { await api("/api/auth/logout", "POST", {}); onLogout(); }
    catch (e) { notify((e as Error).message); }
  };
  return (
    <AppCtx.Provider value={ctx!}>
      <div className={`shell ${compact ? "compact" : ""} ${more ? "nav-open" : ""}`}>
        <aside className={`rail ${compact ? "compact" : ""}`}>
          <div className="brand"><Logo /><div className="brand-text"><b>Дежурный SRE‑агент</b></div></div>
          <nav className="nav" aria-label="Разделы">
            {ROUTES_ALLOWED.map(([p, label]) => (
              <a key={p} href={`#${p}`} title={label} aria-current={active === p ? "page" : undefined}>
                <Icon name={p} /><span className="nav-label">{label}</span>
                {p === "/requests" && pending.length > 0 && <span className="count">{pending.length}</span>}
              </a>
            ))}
          </nav>
          <div className="rail-foot">
            <div className="user-card">
              <button type="button" className="user-main" title="Редактировать профиль" onClick={() => setEditProfile(true)}>
                <Avatar name={fullName} src={profile.avatar} size={30} />
                <span className="user-text"><b>{fullName}</b><span>@{profile.nick || me.tg_id}</span></span>
              </button>
               <button key={arrivalToken} ref={bellBtnRef} type="button" className={`icon-btn bell-btn user-icon ${unreadCount ? "notify-arrival" : ""}`} title={unreadCount ? `Новые уведомления (${unreadCount})` : "Уведомления"} aria-label={unreadCount ? `Новые уведомления (${unreadCount})` : "Уведомления"} aria-haspopup="dialog" aria-expanded={bellOpen} onClick={toggleBell}><Icon name="bell" />{unreadCount > 0 && <span className="count">{unreadCount > 99 ? "99+" : unreadCount}</span>}</button>
               <button type="button" className="icon-btn user-icon" title={theme === "dark" ? "Светлая тема" : "Тёмная тема"} aria-label={theme === "dark" ? "Включить светлую тему" : "Включить тёмную тему"} onClick={(e) => switchTheme(theme === "dark" ? "light" : "dark", e)}><Icon name={theme === "dark" ? "sun" : "moon"} /></button>
               <button type="button" className="icon-btn user-icon" title="Выйти" aria-label="Выйти" onClick={() => void logout()}><Icon name="out" /></button>
            </div>
            {me.expires_at && <Badge>доступ ограничен по времени</Badge>}
          </div>
        </aside>
        {(!mobileLayout || !more) && <button type="button" className="rail-toggle"
          title={mobileLayout ? "Открыть меню" : compact ? "Развернуть меню" : "Свернуть меню"}
          aria-label={mobileLayout ? "Открыть меню" : compact ? "Развернуть меню" : "Свернуть меню"}
          aria-expanded={mobileLayout ? false : undefined}
          aria-pressed={mobileLayout ? false : compact}
          onClick={() => mobileLayout ? setMore(true) : setCompact((value) => !value)}>
          {mobileLayout ? <span className="mobile-menu-icon" aria-hidden><i /><i /><i /></span> : <Icon name={compact ? "expand" : "collapse"} />}
        </button>}
        <main className={`main ${active === "/" ? "main-chat" : ""}`}>
          {me.guest_link && <DismissibleBanner role="status" style={{ marginBottom: 24 }}><b>Гостевой доступ.</b> Можно общаться с агентом в чате и смотреть разделы. Подтверждать и менять что-либо нельзя, секреты и люди скрыты.</DismissibleBanner>}
          {(me.grant?.level === "warn" || me.grant?.level === "stop") && (
            <DismissibleBanner key={me.grant.level} className={`grant-banner ${me.grant.level === "stop" ? "bad" : ""}`} role={me.grant.level === "stop" ? "alert" : "status"} style={{ marginBottom: 24 }}>
              {me.grant.level === "stop"
                ? <><b>Грант закончился, агенты отключены.</b> Увеличьте грант.{me.role === "admin" && <> Подробности и снятие блока: <a href="#/costs">«Расходы»</a>.</>}</>
                : <><b>Грант заканчивается.</b> Запросите новый грант и пополните, иначе будет блокировка.{me.role === "admin" && me.grant.balance !== undefined && <> Остаток: {me.grant.balance.toLocaleString("ru-RU", { minimumFractionDigits: 2 })} ₽ · <a href="#/costs">«Расходы»</a>.</>}</>}
            </DismissibleBanner>
          )}
          {active === "/settings"
            ? <Settings theme={theme} setTheme={switchTheme} palette={palette} setPalette={setPalette} />
            : <Page />}
        </main>
      </div>
      {/* Уведомления — поверх страницы (position: fixed), а не в потоке: в потоке
          плашка сдвигала чат и его боковую панель вниз от верхнего края окна */}
      {showStrip && (
        <div ref={notifyStripRef} key={stripSig} className={stripClassName} style={notifyPos ? { left: notifyPos.left, top: notifyPos.top, transformOrigin: notifyPos.origin } : undefined} role="region" aria-label="Уведомления о подтверждениях">
          <div className="notify-head">
            {stripWaiting.length > 0 ? <h2>Ждут вашего подтверждения</h2> : <h2>Заявки</h2>}
            <button type="button" className="icon-btn notify-close" title="Закрыть уведомление" aria-label="Закрыть уведомление" onClick={() => setStripDismissed(stripSig)}><Icon name="close" /></button>
          </div>
          <div className="notify-row">
            {stripWaiting.slice(0, 2).map((r) => <RequestCard key={r.id} r={r} />)}
            {stripOutcomes.map((r) => <div key={r.id} className={`panel outcome ${r.status === "done" ? "ok" : r.status === "failed" ? "bad" : ""}`} role="status">
              <span className="outcome-mark" aria-hidden><Icon name={r.status === "done" ? "check" : r.status === "failed" ? "alert" : "clock"} /></span>
              <b>{r.summary}</b><StatusBadge status={r.status} />
            </div>)}
          </div>
        </div>
      )}
      {/* Список колокольчика: разные уведомления + шестерёнка настроек видов; вкладки не переключает */}
      {bellOpen && bellPos && (
        <>
          {mobileLayout && <button type="button" className="bell-backdrop open" aria-label="Закрыть уведомления" onClick={() => setBellOpen(false)} />}
          <div ref={bellPopRef} className="bell-pop" style={{ left: bellPos.left, bottom: bellPos.bottom }} role="dialog" aria-modal={mobileLayout || undefined} aria-label="Уведомления">
          <div className="bell-pop-head">
            <b>Уведомления</b>
            {unreadCount > 0 && <span className="bell-unread-count">{unreadCount} новых</span>}
            <div className="bell-pop-actions">
              <button type="button" className="icon-btn bell-gear" title="Настроить уведомления" aria-label="Настроить уведомления" aria-pressed={showPrefs} onClick={() => setShowPrefs((v) => !v)}><Icon name="/settings" /></button>
              <button type="button" className="icon-btn bell-close" title="Закрыть уведомления" aria-label="Закрыть уведомления" onClick={() => setBellOpen(false)}><Icon name="close" /></button>
            </div>
          </div>
          {showPrefs && (
            <div className="bell-prefs" role="group" aria-label="Какие уведомления приходят">
              {NOTIF_KINDS.map(([k, label]) => <label key={k} className="check"><input type="checkbox" checked={prefs[k]} onChange={(e) => setPrefs((p) => ({ ...p, [k]: e.target.checked }))} />{label}</label>)}
            </div>
          )}
          {visibleNoticeHistory.length ? visibleNoticeHistory.map((n) => {
            const request = n.requestId ? requests.find((r) => r.id === n.requestId) : undefined;
            const markRead = () => { if (n.unread) setNoticeHistory((items) => items.map((item) => item.id === n.id ? { ...item, unread: false } : item)); };
            const dismiss = (e: React.MouseEvent<HTMLButtonElement>) => { e.stopPropagation(); setNoticeHistory((items) => items.map((item) => item.id === n.id ? { ...item, dismissed: true, unread: false } : item)); };
            const closeNotice = <button type="button" className="bell-entry-dismiss" title="Закрыть уведомление" aria-label={`Закрыть уведомление: ${n.title}`} onClick={dismiss}><Icon name="close" /></button>;
            const received = `Получено · ${fmt(new Date(n.receivedAt).toISOString())}`;
            const foot = <div className="bell-entry-foot"><span className="meta">{received}</span>{n.unread && <span className="bell-new-label">Новое</span>}<a href={n.href} onClick={() => { markRead(); setBellOpen(false); }}>Открыть</a></div>;
            if (request && n.kind === "requests") return <div key={n.id} className={`bell-history-entry ${n.unread ? "is-new" : ""}`} onClick={markRead}>{closeNotice}<RequestCard r={request} />{foot}</div>;
            if (n.kind === "outcomes") {
              const status = n.status ?? request?.status ?? "done";
              return <div key={n.id} className={`bell-history-entry ${n.unread ? "is-new" : ""}`} onClick={markRead}>
                {closeNotice}
                <div className={`panel outcome ${status === "done" ? "ok" : status === "failed" ? "bad" : ""}`}>
                  <span className="outcome-mark" aria-hidden><Icon name={status === "done" ? "check" : status === "failed" ? "alert" : "clock"} /></span>
                  <b>{n.title}</b><StatusBadge status={status} />
                </div>
                {foot}
              </div>;
            }
            return <div key={n.id} className={`bell-history-entry bell-history-simple ${n.unread ? "is-new" : ""}`}>
              <a className="bell-item" href={n.href} onClick={() => { markRead(); setBellOpen(false); }}>
                <span className={`bell-dot ${n.kind}`} aria-hidden />
                <span className="grow"><b>{n.title}{n.unread && <span className="bell-new-label">Новое</span>}</b><span className="meta">{n.meta}</span><span className="meta bell-received">{received}</span></span>
              </a>
              {closeNotice}
            </div>;
          }) : <p className="muted">Уведомлений пока нет.</p>}
          </div>
        </>
      )}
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
        <div className="sheet open" role="dialog" aria-modal="true" aria-label="Навигация">
          <button type="button" className="sheet-backdrop" aria-label="Закрыть" onClick={() => setMore(false)} />
          <div className="sheet-panel">
            <div className="sheet-brand"><Logo /><b>Дежурный SRE‑агент</b></div>
            <nav className="sheet-nav" aria-label="Разделы">
              {ROUTES_ALLOWED.map(([p, label]) => <a key={p} href={`#${p}`} aria-current={active === p ? "page" : undefined} onClick={() => setMore(false)}><Icon name={p} /><span>{label}</span></a>)}
            </nav>
            <div className="sheet-profile">
              <div className="user-card sheet-user-card">
                <button type="button" className="user-main" title="Редактировать профиль" onClick={() => { setMore(false); setEditProfile(true); }}>
                  <Avatar name={fullName} src={profile.avatar} size={30} />
                  <span className="user-text"><b>{fullName}</b><span>@{profile.nick || me.tg_id}</span></span>
                </button>
                <button key={arrivalToken} type="button" className={`icon-btn bell-btn user-icon ${unreadCount ? "notify-arrival" : ""}`} title={unreadCount ? `Новые уведомления (${unreadCount})` : "Уведомления"} aria-label={unreadCount ? `Новые уведомления (${unreadCount})` : "Уведомления"} aria-haspopup="dialog" aria-expanded={bellOpen} onClick={(e) => { setMore(false); toggleBell(e); }}><Icon name="bell" />{unreadCount > 0 && <span className="count">{unreadCount > 99 ? "99+" : unreadCount}</span>}</button>
                <button type="button" className="icon-btn user-icon" title={theme === "dark" ? "Светлая тема" : "Тёмная тема"} aria-label={theme === "dark" ? "Включить светлую тему" : "Включить тёмную тему"} onClick={(e) => { switchTheme(theme === "dark" ? "light" : "dark", e); setMore(false); }}><Icon name={theme === "dark" ? "sun" : "moon"} /></button>
                <button type="button" className="icon-btn user-icon" title="Выйти" aria-label="Выйти" onClick={() => { setMore(false); void logout(); }}><Icon name="out" /></button>
              </div>
              {me.expires_at && <Badge>доступ ограничен по времени</Badge>}
            </div>
          </div>
        </div>
      )}
      {editProfile && <ProfileEditor profile={profile} role={me.role} onSave={(p) => { setProfile(p); setEditProfile(false); notify("Профиль сохранён"); }} onClose={() => setEditProfile(false)} />}
      {toast && <div className="toast" role="status"><span>{toast}</span><button type="button" aria-label="Закрыть уведомление" title="Закрыть уведомление" onClick={() => setToast("")}><Icon name="close" /></button></div>}
    </AppCtx.Provider>
  );
}

function onRouteChange(update: () => void) {
  window.addEventListener("hashchange", update);
  return () => window.removeEventListener("hashchange", update);
}

export default function App() {
  const landing = useSyncExternalStore(onRouteChange, () => isLanding(location));
  const [theme, setTheme] = useState<Theme>(() => (saved("theme") === "light" ? "light" : "dark"));
  const [palette, setPalette] = useState<Palette>(() => {
    const value = saved("palette");
    return value === "ocean" || value === "iris" ? value : "lime";
  });
  const [session, setSession] = useState<{ state: "loading" } | { state: "guest" } | { state: "error"; message: string } | { state: "ready"; me: Me }>({ state: "loading" });
  const checkSession = useCallback(async () => {
    setSession({ state: "loading" });
    try { setSession({ state: "ready", me: await api<Me>("/api/me") }); }
    catch (e) {
      if (e instanceof ApiError && e.status === 401) setSession({ state: "guest" });
      else setSession({ state: "error", message: (e as Error).message });
    }
  }, []);
  const updateMe = useCallback((me: Me) => setSession({ state: "ready", me }), []);
  useLayoutEffect(() => {
    if (landing || (session.state !== "ready" && session.state !== "guest")) return;
    const target = sessionTarget(location, session.state === "ready");
    if (target && target !== location.pathname + location.search + location.hash) {
      history.replaceState(null, "", target);
    }
  }, [landing, session.state]);
  useEffect(() => {
    void checkSession();
    const expired = () => setSession({ state: "guest" });
    window.addEventListener("sre:unauthorized", expired);
    return () => window.removeEventListener("sre:unauthorized", expired);
  }, [checkSession]);
  useLayoutEffect(() => { document.documentElement.dataset.theme = theme; save("theme", theme); }, [theme]);
  useLayoutEffect(() => { document.documentElement.dataset.palette = palette; save("palette", palette); }, [palette]);
  if (landing) return <ThemeProvider theme={theme}>
    <Landing signedIn={session.state === "ready"} dark={theme === "dark"}
      toggleTheme={() => setTheme(theme === "dark" ? "light" : "dark")} />
  </ThemeProvider>;
  return <ThemeProvider theme={theme}>
    {session.state === "loading" && <Loading text="Подключаемся к серверу…" />}
    {session.state === "error" && <main className="session-error"><Logo /><h1>Нет связи с сервером</h1><p>{session.message}</p><Button onClick={() => void checkSession()}>Повторить</Button><a href="/">На главную</a></main>}
    {session.state === "guest" && <Login onDone={() => void checkSession()} />}
    {session.state === "ready" && <Shell me={session.me} setMe={updateMe} onLogout={() => setSession({ state: "guest" })} theme={theme} setTheme={setTheme} palette={palette} setPalette={setPalette} />}
  </ThemeProvider>;
}

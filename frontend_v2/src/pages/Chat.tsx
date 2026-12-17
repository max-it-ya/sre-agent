import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import { Button, Icon } from "../design/ui";
import { Menu, MenuItem } from "../design/Menu";
import Thread from "./Thread";

type Conv = { id: string; title: string; pinned?: boolean; archived?: boolean; deleted_at?: string | null; owner?: number; owner_name?: string };
type Tab = "active" | "archived" | "trash" | "audit";
const TABS: [Tab, string][] = [["active", "Диалоги"], ["archived", "Архив"], ["trash", "Корзина"]];
/* Как в App.tsx: выбор панели помнится между заходами; в приватном режиме просто не запомнится. */
const saved = (k: string) => { try { return localStorage.getItem(k); } catch { return null; } };
const save = (k: string, v: string) => { try { localStorage.setItem(k, v); } catch { /* приватный режим */ } };

/** Название диалога в списке: одна строка. Если имя не помещается, оно обрезается многоточием,
    а на наведении поверх едет лента с полным именем, как в новостной строке (ADR-053).
    Вторая копия текста в дорожке даёт бесшовный цикл; лента включается только когда имя не
    помещается целиком — короткое название уезжать из строки не должно. */
function ConvTitle({ text }: { text: string }) {
  const clip = useRef<HTMLSpanElement>(null);
  const [run, setRun] = useState(false);
  useEffect(() => {
    const el = clip.current;
    if (!el) return;
    const fit = () => {
      const idle = el.querySelector<HTMLElement>(".title-idle");
      if (idle) setRun(idle.scrollWidth > idle.clientWidth + 1);
    };
    fit();
    const ro = new ResizeObserver(fit);          // ширина панели меняется — мера пересчитывается
    ro.observe(el);
    return () => ro.disconnect();
  }, [text]);
  return (
    <span className={`title ${run ? "run" : ""}`} ref={clip}>
      <span className="title-idle">{text}</span>
      <span className="title-track">
        <span className="title-text">{text}</span>
        <span className="title-text" aria-hidden="true">{text}</span>
      </span>
    </span>
  );
}
const SUGGESTIONS: { icon: string; title: string; hint: string; prompt: string }[] = [
  { icon: "/connectors", title: "Проверить сервис", hint: "Состояние контейнеров и логи", prompt: "Проверь состояние контейнеров и покажи последние ошибки." },
  { icon: "/doc", title: "Найти в регламенте", hint: "Ответ по базе знаний", prompt: "Как проверить лимит памяти контейнера?" },
  { icon: "/incidents", title: "Разобрать сбой", hint: "Почему упал сервис", prompt: "Не работает поиск, api отвечает ошибкой. Разберись, в чём причина." },
  { icon: "/requests", title: "Предложить исправление", hint: "Заявка на подтверждение", prompt: "Предложи, как исправить падение qdrant." },
];

export default function Chat() {
  const { requests, notify, me } = useApp();
  const [tab, setTab] = useState<Tab>("active"); const [q, setQ] = useState("");
  const [convs, setConvs] = useState<Conv[]>([]);
  const [cid, setCid] = useState<string | null>(null);
  const [prefill, setPrefill] = useState<{ text: string; n: number; send?: boolean } | null>(null);
  const [showConvs, setShowConvs] = useState(false);
  const [mobileLayout, setMobileLayout] = useState(() => window.matchMedia("(max-width: 768px)").matches);
  useEffect(() => {
    const fit = () => setMobileLayout(window.matchMedia("(max-width: 768px)").matches);
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, []);
  useEffect(() => { if (!mobileLayout) setShowConvs(false); }, [mobileLayout]);
  // После обновления возвращаем панель диалогов для пользователей, у которых старое состояние было свёрнуто;
  // дальнейший выбор снова запоминается между заходами (ADR-052).
  const [side, setSide] = useState(() => {
    if (saved("chat-side-restored") !== "1") {
      save("chat-side-restored", "1");
      save("chat-side", "1");
      return true;
    }
    return saved("chat-side") !== "0";
  });
  useEffect(() => { save("chat-side", side ? "1" : "0"); }, [side]);
  const chatRef = useRef<HTMLDivElement>(null);
  const cidRef = useRef<string | null>(null); cidRef.current = cid;

  const loadConvs = useCallback(() => api<{ items: Conv[] }>(tab === "audit" ? "/api/audit/conversations" : `/api/conversations?state=${tab}&q=${encodeURIComponent(q)}`).then((r) => setConvs(r.items)).catch((e) => notify((e as Error).message)), [tab, q, notify]);
  // Адрес чтения сообщений стабилен между рендерами: иначе Thread перечитывает и обнуляет ленту на каждом опросе (T-* «прыгает лента»).
  const messagesUrl = useCallback((id: string) => tab === "audit" ? `/api/audit/conversations/${id}/messages` : `/api/conversations/${id}/messages`, [tab]);
  useEffect(() => { const t = setTimeout(() => void loadConvs(), q ? 250 : 0); return () => clearTimeout(t); }, [loadConvs, q]);
  // Лента занимает остаток экрана: высоту считаем от позиции чата, чтобы длинный ответ скроллился внутри, а не тянул страницу целиком
  useEffect(() => {
    const fit = () => {
      const el = chatRef.current;
      if (!el) return;
      if (window.innerWidth <= 860) { el.style.height = ""; return; }
      const pad = parseFloat(getComputedStyle(el.parentElement as HTMLElement).paddingBottom) || 0;
      el.style.height = `${Math.round(Math.max(360, window.innerHeight - el.getBoundingClientRect().top - pad))}px`;
    };
    fit();
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, [requests]);
  // Открытие диалога синхронно отражаем в адресе (replaceState, без hashchange): ссылки и перезагрузка указывают на тот же чат.
  // Раньше адрес не обновлялся, и старый `conversation=` заставлял эффект ниже возвращать прежний чат — «новый диалог» не создавался,
  // а переключение скакало обратно.
  const open = useCallback((id: string | null) => {
    setShowConvs(false); setCid(id);
    const [path, qs = ""] = location.hash.split("?");
    const params = new URLSearchParams(qs);
    if (id) params.set("conversation", id); else params.delete("conversation");
    const query = params.toString();
    try { history.replaceState(null, "", `${path || "#/"}${query ? `?${query}` : ""}`); } catch { /* песочница/ограниченный iframe: адрес просто не обновится */ }
  }, []);
  // Диалог из адреса открываем только при входе на страницу и при настоящей смене адреса, а не на каждый рендер.
  useEffect(() => {
    const apply = () => {
      const params = new URLSearchParams(location.hash.split("?")[1] ?? "");
      if (params.get("audit") === "1" && me.role === "admin") { setTab("audit"); return; }
      const target = params.get("conversation");
      if (target && target !== cidRef.current) open(target);
    };
    apply();
    window.addEventListener("hashchange", apply);
    return () => window.removeEventListener("hashchange", apply);
  }, [open, me.role]);
  const act = async (fn: () => Promise<unknown>, ok: string, closes = false) => { try { await fn(); notify(ok); if (closes) open(null); void loadConvs(); } catch (e) { notify((e as Error).message); } };
  const cur = convs.find((c) => c.id === cid);
  const readOnly = tab === "audit" || tab === "trash";

  const pick = (p: string) => setPrefill({ text: p, n: Date.now(), send: true });   // карточка-подсказка отправляет запрос сразу

  /* Действия над диалогом — в меню «три точки» на его плашке в списке (ADR-052).
     Раньше это были текстовые кнопки в шапке чата: теперь своё меню у каждой строки,
     внутри — те же действия иконками. Список после действия перечитывается (act).
     Раскрытый диалог закрываем только если действие сделано над ним самим. */
  const convActions = (c: Conv): MenuItem[] => {
    const url = `/api/conversations/${c.id}`;
    const closes = c.id === cid;
    if (tab === "trash") return [
      { key: "restore", label: "Восстановить", icon: "restore", onSelect: () => act(() => api(`${url}/restore`, "POST", {}), "Диалог восстановлен", closes) },
      { key: "forever", label: "Удалить навсегда", icon: "trash", danger: true, onSelect: () => { if (window.confirm("Удалить диалог навсегда?")) void act(() => api(`${url}?forever=true`, "DELETE"), "Диалог удалён навсегда", closes); } },
    ];
    const items: MenuItem[] = [
      { key: "rename", label: "Переименовать", icon: "edit", onSelect: () => { const n = window.prompt("Новое название диалога", c.title); if (n && n.trim()) void act(() => api(url, "PATCH", { title: n }), "Название изменено"); } },
    ];
    // Закрепление вынесено из меню отдельной кнопкой-иконкой на плашке (ADR-053).
    items.push({ key: "archive", label: tab === "active" ? "В архив" : "Вернуть из архива", icon: tab === "active" ? "archive" : "restore", onSelect: () => act(() => api(url, "PATCH", { archived: tab === "active" }), tab === "active" ? "В архиве" : "Возвращён из архива", closes) });
    items.push({ key: "delete", label: "Удалить", icon: "trash", danger: true, onSelect: () => { if (window.confirm("Переместить диалог в корзину?")) void act(() => api(url, "DELETE"), "Перемещён в корзину", closes); } });
    return items;
  };

  return (
    <div className={`chat ${showConvs ? "list" : "thread-view"} ${side ? "" : "no-side"}`} ref={chatRef}>
      {/* Ручка скрытия панели — язычок снаружи её левого края. Стоит вне панели намеренно:
          иначе вместе с панелью исчезла бы и ручка, и вернуть панель было бы нечем. */}
      <button className="chat-side-toggle" type="button" aria-controls="convs"
        title={mobileLayout ? (showConvs ? "Закрыть список диалогов" : "Открыть список диалогов") : side ? "Скрыть панель диалогов" : "Показать панель диалогов"}
        aria-label={mobileLayout ? (showConvs ? "Закрыть список диалогов" : "Открыть список диалогов") : side ? "Скрыть панель диалогов" : "Показать панель диалогов"}
        aria-expanded={mobileLayout ? showConvs : side}
        onClick={() => mobileLayout ? setShowConvs((value) => !value) : setSide((value) => !value)}><Icon name={mobileLayout ? "/" : side ? "expand" : "collapse"} /></button>
      {showConvs && mobileLayout && <button type="button" className="chat-side-backdrop open" aria-label="Закрыть список диалогов" onClick={() => setShowConvs(false)} />}

      <section className="chat-main">
        <h1 className="visually-hidden">Чат</h1>
        <header className="chat-head">
          <div className="chat-head-main">
            <div className="chat-toggle"><button type="button" className="chat-back" aria-controls="convs" onClick={() => setShowConvs(true)}><Icon name="collapse" />Диалоги</button></div>
            <span className="chat-title">{cur?.title ?? "Новый чат"}</span>
          </div>
        </header>

        <Thread cid={cid} onCid={open} readOnly={readOnly} paused={tab === "trash"} onSent={loadConvs} prefill={prefill}
          messagesUrl={messagesUrl}
          empty={readOnly ? <p className="chat-note">Сообщений нет.</p> : (
            <div className="chat-welcome">
              <h2>С чего начнём?</h2>
              <p>Опишите симптомы или задайте вопрос по регламентам — агент посмотрит логи, объяснит причину и предложит исправление.</p>
              <div className="chat-suggestions">
                {SUGGESTIONS.map((s) => (
                  <button key={s.title} className="chat-suggestion" onClick={() => pick(s.prompt)}>
                    <span className="symbol"><Icon name={s.icon} /></span><strong>{s.title}</strong><small>{s.hint}</small>
                  </button>
                ))}
              </div>
            </div>
          )} />
      </section>

      <aside id="convs" className={`chat-side ${showConvs ? "open" : ""}`} aria-hidden={!showConvs && mobileLayout} aria-label="Диалоги">
        <button className="chat-new" type="button" onClick={() => open(null)}><Icon name="plus" />Новый чат</button>
        {tab !== "audit" && <label className="chat-search"><Icon name="search" /><input className="input" type="search" placeholder="Поиск по чатам" aria-label="Поиск по чатам" value={q} onChange={(e) => setQ(e.target.value)} /></label>}
        <div className="tabs" role="tablist">
          {[...TABS, ...(me.role === "admin" ? [["audit", "Аудит"] as [Tab, string]] : [])].map(([k, l]) => <button key={k} role="tab" aria-selected={tab === k} onClick={() => { setTab(k); open(null); }}>{l}</button>)}
        </div>
        {tab === "audit" && <p className="chat-note">Чужие чаты только для чтения. Каждое открытие записывается в журнал.</p>}
        <div className="convs-list">
          {!convs.length && <p className="chat-note">{q ? "Ничего не найдено." : tab === "trash" ? "Корзина пуста." : tab === "archived" ? "Архив пуст." : "Диалогов пока нет."}</p>}
          {convs.map((c) => (
            <div key={c.id} className={`conv ${c.id === cid ? "current" : ""}`}>
              <button type="button" className="conv-open" aria-current={c.id === cid} onClick={() => open(c.id)} title={c.title}>
                <ConvTitle text={`${c.title}${tab === "audit" ? ` · ${c.owner_name || c.owner}` : ""}`} />
              </button>
              {tab === "active" && <button className="conv-pin" type="button" aria-pressed={!!c.pinned} title={c.pinned ? "Открепить" : "Закрепить"} aria-label={`${c.pinned ? "Открепить" : "Закрепить"}: ${c.title}`} onClick={() => act(() => api(`/api/conversations/${c.id}`, "PATCH", { pinned: !c.pinned }), c.pinned ? "Откреплён" : "Закреплён")}><Icon name="pin" /></button>}
              {tab !== "audit" && <Menu label={`Действия: ${c.title}`} items={convActions(c)} />}
            </div>
          ))}
        </div>
        {tab === "archived" && !!convs.length && <Button small kind="ghost" onClick={() => window.confirm("Переместить весь архив в корзину?") && act(() => api("/api/conversations/clear-archive", "POST", {}), "Архив перемещён в корзину")}>Очистить архив</Button>}
        {tab === "trash" && !!convs.length && <Button small kind="danger" onClick={() => window.confirm("Удалить всё из корзины навсегда? Расход токенов в статистике останется.") && act(() => api("/api/conversations/empty-trash", "POST", {}), "Корзина очищена")}>Очистить корзину</Button>}
        {tab === "trash" && <p className="chat-note">Диалоги в корзине удаляются сами через 30 дней.</p>}
      </aside>
    </div>
  );
}

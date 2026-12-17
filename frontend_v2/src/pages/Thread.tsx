import { ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { AttachChip, AttachView, AttachViewer } from "../design/Attach";
import { api, Attach, chatStream, FINAL_STATUSES, isActive, Msg, rub, Source, TraceItem } from "../api";
import { useApp } from "../ctx";
import { Badge, Brief, Icon, StatusBadge, Trace } from "../design/ui";
import { SourceList, SourcesProvider } from "../design/Source";
import { UiBlocks } from "../design/UiBlocks";
import { RequestCard } from "./Requests";

type Live = { content: string; sources: Source[]; tokens: number; cost: number; seconds?: number; proposals: { request_id?: string; error?: string }[]; trace?: TraceItem[] };

type Props = {
  cid: string | null;
  /** Диалог создан или определён самим потоком (первое сообщение в новом чате). */
  onCid?: (id: string) => void;
  /** Адрес чтения сообщений; по умолчанию обычный диалог. */
  messagesUrl?: (id: string) => string;
  /** Писать нельзя: аудит, корзина, чужой инцидент; причина показывается вместо поля ввода. */
  readOnly?: boolean;
  readOnlyNote?: string;
  /** Не перечитывать историю (корзина). */
  paused?: boolean;
  /** Периодическое перечитывание, мс: нужно там, где сообщения появляются без участия человека (инцидент). */
  refreshMs?: number;
  empty?: ReactNode;
  placeholder?: string;
  note?: string;
  /** После ответа: обновить список диалогов, счётчики. */
  onSent?: () => void;
  /** Высота задаётся снаружи (вкладка инцидента): поток не подгоняется под экран. */
  embedded?: boolean;
  /** Статус для шапки: идёт ли ответ и на каком он шаге. */
  onBusy?: (busy: boolean, step: string) => void;
  /** Подставить текст в поле ввода (подсказки на пустом чате); `n` меняется при каждой подстановке.
      `send` — отправить сразу, не дожидаясь нажатия кнопки (подсказка-карточка). */
  prefill?: { text: string; n: number; send?: boolean } | null;
};

/** Общий поток сообщений агента: обычный чат и чат инцидента — один компонент и один агент (ADR-039). */
export default function Thread({ cid, onCid, messagesUrl, readOnly = false, readOnlyNote, paused = false, refreshMs, empty, placeholder, note, onSent, embedded = false, onBusy, prefill }: Props) {
  const { requests, refresh, notify, me } = useApp();
  const [msgs, setMsgs] = useState<(Msg & { live?: Live })[]>([]);
  const [text, setText] = useState("");
  const [viewer, setViewer] = useState<AttachView | null>(null);                      // открытое вложение: картинка крупно или текст файла
  const [image, setImage] = useState<Attach | null>(null);                            // приложенный скриншот: его описывает модель зрения
  const file = useRef<HTMLInputElement>(null);
  const [step, setStep] = useState("");
  const [steps, setSteps] = useState<{ title: string; status?: string }[]>([]);   // шаги «думанья»: раскрываются под текущим шагом (ADR-054)
  const [openSteps, setOpenSteps] = useState(false);
  const [busy, setBusy] = useState(false);
  const [bgRunning, setBgRunning] = useState(false);                                // агент работает не по нашему запросу (продолжение после заявки, самопроверка)
  const streamCid = useRef<string | null>(null);                                    // диалог текущего потока: у первого сообщения известен раньше, чем cid
  const scrollRef = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);                                                 // держимся за низ, только если человек и так у низа
  const ta = useRef<HTMLTextAreaElement>(null);
  const own = useRef<string | null>(null);                                      // диалог, созданный первым сообщением: историю заново не грузим
  const shown = useRef<string | null | undefined>(undefined);                   // какой диалог сейчас показан: защита от повторной очистки ленты
  const liveByContent = useRef(new Map<string, Live>());                       // расход и ошибки заявок живого ответа переживают перечитывание истории
  const waitUntil = useRef(0);
  const url = useCallback((id: string) => (messagesUrl ? messagesUrl(id) : `/api/conversations/${id}/messages`), [messagesUrl]);

  const load = useCallback(async (id: string) => {
    const res = await api<{ items: Msg[]; running?: boolean }>(url(id));
    setBgRunning(!!res.running);
    const items = res.items;
    setMsgs((cur) => items.length === cur.length && items.every((m, i) => m.id === cur[i].id && JSON.stringify(m.meta) === JSON.stringify(cur[i].meta)) ? cur
      : items.map((m) => ({ ...m, live: m.role === "assistant" ? liveByContent.current.get(m.content) : undefined })));
  }, [url]);

  useEffect(() => {
    // Диалог не менялся — ничего не делаем. Отдельно проверяем, что диалог создан не этим потоком: иначе при cid=null
    // (новый диалог) лента не очищалась и старые сообщения оставались на экране — «новый чат» не появлялся.
    if (cid === shown.current) return;
    shown.current = cid;
    if (cid !== null && cid === own.current) return;                   // диалог, созданный первым сообщением: лента уже на месте
    own.current = null; setMsgs([]);
    if (cid && !paused) void load(cid).catch((e) => notify((e as Error).message));
  }, [cid, paused, load, notify]);
  // Прокрутка: за низ держимся только если человек и так у низа — наверх за собой не тянем (ADR-041).
  // Прокручиваем сам список (scrollTop), а не scrollIntoView: тот утаскивал за собой всю страницу, особенно на телефоне.
  const seen = useRef({ cid: null as string | null, n: 0, step: "" });
  const onScroll = () => {
    const el = scrollRef.current; if (!el) return;
    atBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
  };
  useEffect(() => {
    const el = scrollRef.current; if (!el) return;
    const prev = seen.current;
    const opened = prev.cid !== cid || prev.n === 0;
    const grew = msgs.length !== prev.n;
    const moved = !!step && step !== prev.step;
    seen.current = { cid, n: msgs.length, step };
    if (opened) { el.scrollTop = el.scrollHeight; atBottom.current = true; return; }   // открытие беседы — сразу вниз, без анимации
    if ((grew || moved) && atBottom.current) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [msgs, step, cid]);
  useEffect(() => { onBusy?.(busy, step); }, [busy, step, onBusy]);
  useEffect(() => {
    if (!prefill) return;
    setText(prefill.text);
    if (prefill.send) void send(prefill.text);                       // карточка-подсказка отправляется сразу
    else requestAnimationFrame(() => ta.current?.focus());
  }, [prefill]);
  const grow = useCallback(() => { const el = ta.current; if (el) { el.style.height = "auto"; el.style.height = Math.min(el.scrollHeight, 150) + "px"; } }, []);
  useEffect(() => { grow(); }, [text, grow]);

  // Результат заявки возвращается агенту сам (ADR-037): пока ждём решения или ответа агента, перечитываем беседу раз в 2 с
  const mine = requests.filter((r) => r.conversation_id === cid);
  const reported = (id: string) => msgs.some((m) => m.role === "event" && m.meta?.request_id === id);
  const traced = (id: string) => msgs.some((m) => m.meta?.trace?.some((t) => t.request_id === id));
  const waitingAgent = mine.some((r) => FINAL_STATUSES.includes(r.status) && traced(r.id) && !reported(r.id));
  useEffect(() => { if (mine.some((r) => isActive(r.status))) waitUntil.current = Date.now() + 90_000; }, [mine]);
  const fast = !!cid && !paused && !busy && (mine.some((r) => isActive(r.status)) || (waitingAgent && Date.now() < waitUntil.current) || msgs[msgs.length - 1]?.role === "event");
  useEffect(() => {
    if (!cid || paused || busy || (!fast && !refreshMs)) return;
    const t = setInterval(() => void load(cid).catch(() => {}), fast ? 2000 : refreshMs);
    return () => clearInterval(t);
  }, [fast, refreshMs, cid, paused, busy, load]);

  const TEXT_EXT = /\.(txt|log|md|json|ya?ml|csv|conf|ini|toml|xml|sql|sh)$/i;
  const pick = (f: File | undefined) => {
    if (!f) return;
    if (["image/png", "image/jpeg", "image/webp"].includes(f.type)) {
      if (f.size > 4 * 1024 * 1024) { notify("Картинка больше 4 МБ"); return; }
      const r = new FileReader();
      r.onload = () => { const url = String(r.result); setImage({ kind: "image", mime: f.type, data: url.split(",")[1] ?? "", name: f.name, preview: url }); };
      r.readAsDataURL(f);
    } else if (TEXT_EXT.test(f.name)) {
      if (f.size > 200 * 1024) { notify("Текстовый файл больше 200 КБ"); return; }
      void f.text().then((text) => {
        if (text.length > 100_000 || text.includes("\u0000")) { notify("Файл не текстовый или слишком длинный"); return; }
        setImage({ kind: "text", mime: f.type || "text/plain", data: "", name: f.name, text });
      });
    } else notify("Можно приложить картинку (PNG, JPEG, WebP) или текстовый файл (txt, log, md, json, yaml, csv, conf)");
  };
  /** Ctrl+V с картинкой в буфере (скриншот): приложить её так же, как через скрепку; обычный текст вставляется как всегда. */
  const paste = (e: React.ClipboardEvent) => {
    const f = Array.from(e.clipboardData.files).find(x => x.type.startsWith("image/"));
    if (!f) return;
    e.preventDefault();
    pick(new File([f], f.name && f.name !== "image.png" ? f.name : "Из буфера обмена", { type: f.type }));
  };
  const drop = (e: React.DragEvent) => { const f = e.dataTransfer.files?.[0]; if (!f) return; e.preventDefault(); pick(f); };
  const send = async (override?: string) => {
    const message = (override ?? text).trim() || (image ? (image.kind === "image" ? "Что на изображении?" : "Что в файле?") : "");
    if (!message || busy || readOnly) return;
    const att = image;
    setText(""); setImage(null); setBusy(true); setStep("Отправляю…"); setSteps([]); setOpenSteps(false);
    atBottom.current = true;                                   // своё сообщение всегда доводит ленту до низа
    setMsgs((m) => [...m, { role: "user", content: message, att: att ? { kind: att.kind, name: att.name, preview: att.preview, text: att.text } : undefined }]);
    try {
      await chatStream(message, cid, (ev, d) => {
        if (ev === "start") streamCid.current = d.conversation_id;
        if (ev === "step") { setStep(d.title); setSteps((s) => [...s, { title: d.title, status: d.status }]); }
        if (ev === "answer") {
          const live: Live = { content: d.content, sources: d.sources, tokens: d.tokens, cost: d.cost, seconds: d.seconds, proposals: d.proposals ?? [], trace: d.trace ?? [] };
          liveByContent.current.set(d.content, live);
          setMsgs((m) => [...m, { role: "assistant", content: d.content, sources: d.sources, meta: { ui_blocks: d.ui_blocks }, live }]);
        }
        if (ev === "error") notify(d.message);
        if (ev === "done") { if (d.conversation_id !== cid) { own.current = d.conversation_id; onCid?.(d.conversation_id); } void load(d.conversation_id).catch(() => {}); }
      }, att);
    } catch (e) { notify((e as Error).message); }
    finally { setBusy(false); setStep(""); streamCid.current = null; onSent?.(); refresh(); }
  };
  const working = busy || bgRunning;
  const stop = async () => {
    const id = streamCid.current ?? cid;
    if (!id) return;
    setStep("Останавливаю…");
    try { await api(`/api/chat/${id}/stop`, "POST", {}); } catch (e) { notify((e as Error).message); }
  };

  const author = (m: Msg) => m.role === "user" ? (m.meta?.author && m.meta.author !== me.tg_id ? "Другой админ" : "Вы") : "Агент";
  return (
    <>
      <div ref={scrollRef} className={`chat-scroll ${embedded ? "embedded" : ""}`} role="log" aria-live="polite" onScroll={onScroll}>
        <div className="chat-col">
          {!msgs.length ? (empty ?? <p className="chat-note">Сообщений нет.</p>) : msgs.map((m, i) => m.role === "event" ? (
            <div key={m.id ?? i} className="event-line" role="status">
              <span>{m.content}</span>{m.meta?.status && <StatusBadge status={m.meta.status} />}{m.meta?.auto && <Badge kind="ok">{m.meta.auto_free ? "свободный режим" : m.meta.auto_soft ? "автоматически, чтение" : "автоматически"}</Badge>}
              {(m.meta?.merged_into || m.meta?.merged_from) && <a href={`#/incidents?incident=${m.meta.merged_into ?? m.meta.merged_from}`}>открыть</a>}
              {m.meta?.result && <details><summary>Результат</summary><pre className="trace-args" tabIndex={0}>{m.meta.result}</pre></details>}
            </div>
          ) : (
            <div key={m.id ?? i} className={`msg ${m.role}`} aria-label={author(m)}>
              <div className="msg-body">
                {embedded && m.role === "user" && author(m) !== "Вы" && <div className="meta-line">{author(m)}</div>}
                <SourcesProvider sources={m.sources ?? []}>
                  {m.role === "user" && (m.att || m.meta?.file || m.meta?.image) && <div className="msg-att"><AttachChip att={m.att ?? { kind: m.meta?.file ? "text" : "image", name: m.meta?.file ?? "Изображение" }} onOpen={setViewer} /></div>}
                  <Brief text={m.content} />
                  {m.role === "assistant" && <UiBlocks blocks={m.meta?.ui_blocks} />}
                  {!!m.sources?.length && <div className="sources">Источники: <SourceList sources={m.sources} /></div>}
                </SourcesProvider>
                {m.live && <div className="meta-line">Расход: {m.live.tokens.toLocaleString("ru-RU")} токенов, {rub(m.live.cost)}{m.live.seconds != null && <>, {m.live.seconds.toLocaleString("ru-RU")} с</>}</div>}
                {(m.meta?.trace ?? m.live?.trace ?? []).filter((t) => t.type === "request").map((t) => {
                  const r = requests.find((x) => x.id === t.request_id);
                  return r ? <RequestCard key={t.request_id} r={r} inChat /> : null;
                })}
                {m.live?.proposals.filter((p) => p.error).map((p, j) => <div key={j} className="meta-line error">Действие отклонено правилами: {p.error}</div>)}
                <Trace items={m.meta?.trace ?? m.live?.trace ?? []} requests={requests} />
              </div>
            </div>
          ))}
          {busy && msgs[msgs.length - 1]?.role !== "assistant" && (
            <div className="thinking" role="status" aria-label="Агент отвечает">
              {steps.length ? (
                <button type="button" className="thinking-head" aria-expanded={openSteps} onClick={() => setOpenSteps((v) => !v)}>
                  <span className="thinking-now">{step || "Думаю…"}</span>
                  <Icon name="chevron" />
                </button>
              ) : <span className="thinking-now">{step || "Думаю…"}</span>}
              {openSteps && !!steps.length && (
                <ol className="thinking-list">
                  {steps.map((s, i) => <li key={i} className={s.status === "error" ? "error" : undefined}>{s.title}</li>)}
                </ol>
              )}
            </div>
          )}
          <div className="thread-end" />
        </div>
      </div>

      {!readOnly ? <div className="composer">
        {image && <div className="composer-attach">
          <AttachChip att={image} onOpen={setViewer} />
          <button type="button" aria-label="Убрать вложение" onClick={() => setImage(null)}>×</button>
        </div>}
        <div className="composer-inner">
          <input ref={file} type="file" accept="image/png,image/jpeg,image/webp,.txt,.log,.md,.json,.yaml,.yml,.csv,.conf,.ini,.toml,.xml,.sql,.sh" hidden onChange={(e) => { pick(e.target.files?.[0]); e.target.value = ""; }} />
          <button className="icon-btn attach" type="button" aria-label="Приложить файл" title="Приложить картинку (PNG, JPEG, WebP, до 4 МБ) или текстовый файл (txt, log, md, json, yaml, csv, до 200 КБ). Картинку можно вставить из буфера обмена: Ctrl+V" onClick={() => file.current?.click()}><Icon name="attach" /></button>
          <textarea ref={ta} rows={1} value={text} onChange={(e) => setText(e.target.value)} placeholder={placeholder ?? "Напишите агенту…"} aria-label="Сообщение агенту" onPaste={paste} onDrop={drop} onDragOver={(e) => e.preventDefault()}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(); } }} />
          {working
            ? <button className="send stop" type="button" aria-label="Остановить агента" title="Остановить агента" onClick={stop}><Icon name="stop" /></button>
            : <button className="send" type="button" aria-label="Отправить" disabled={!text.trim() && !image} onClick={() => void send()}><Icon name="send" /></button>}
        </div>
        {note && <p className="composer-note">{note}</p>}
        <p className="composer-ai-warning">ИИ может ошибаться или давать неполные ответы. Проверяйте важную информацию: корректность ответов не гарантируется.</p>
      </div> : readOnlyNote ? <p className="composer-note">{readOnlyNote}</p> : null}
      <AttachViewer att={viewer} onClose={() => setViewer(null)} />
    </>
  );
}

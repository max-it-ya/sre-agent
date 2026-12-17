import { useEffect, useMemo, useRef, useState } from "react";
import { api, fmt, upload } from "../api";
import { useApp } from "../ctx";
import { Menu } from "../design/Menu";
import { Button, DismissibleBanner, Field, Page, Section, Loading } from "../design/ui";
import { RequestCard } from "./Requests";
import { Popup } from "../design/Popup";
import type { Chunk } from "../design/Source";

type Doc = { category?: string; tags?: string[]; id: number; title: string; source: string; pages: number; filename: string; uploaded_at: string; flagged: boolean; flags?: string[]; builtin: boolean; size: number };
type Meta = Doc & { outline: { page: number; section: string }[]; has_file: boolean };
type List = { items: Doc[]; stats: { documents: number; pages: number; chunks: number; unindexed: number }; can_manage: boolean };

const size = (b: number) => b > 1048576 ? `${(b / 1048576).toFixed(1)} МБ` : `${Math.max(1, Math.round(b / 1024))} КБ`;
const parts = () => location.hash.replace(/^#\/doc\/?/, "").split("?")[0].split("/").filter(Boolean).map(Number);
const hlParam = () => Number(new URLSearchParams(location.hash.split("?")[1] ?? "").get("hl")) || 0;

export default function Docs() {
  const [id, page] = parts();
  return id ? <Reader id={id} page={page || 1} hl={hlParam()} /> : <Library />;
}

function Library() {
  const { requests, notify, refresh } = useApp();
  const [data, setData] = useState<List | null>(null);
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  useEffect(() => { api<List>("/api/docs").then(setData).catch((e) => notify((e as Error).message)); }, [requests, notify]);
  const [tag, setTag] = useState("");
  const [editing, setEditing] = useState<Doc | null>(null);
  const shown = useMemo(() => (data?.items ?? []).filter((d) => d.title.toLowerCase().includes(q.trim().toLowerCase()) && (!tag || (d.tags ?? []).includes(tag))), [data, q, tag]);
  const allTags = useMemo(() => [...new Set((data?.items ?? []).flatMap((d) => d.tags ?? []))].sort(), [data]);
  const groups = useMemo(() => {
    const order = ["Ранбуки", "Постмортемы", "Отчёты инцидентов", "Загруженные"];
    const by = new Map<string, Doc[]>();
    for (const d of shown) by.set(d.category || "Без раздела", [...(by.get(d.category || "Без раздела") ?? []), d]);
    return [...by.entries()].sort(([a], [b]) => (order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99) || a.localeCompare(b));
  }, [shown]);
  const pending = requests.filter((r) => r.status === "pending" && r.action === "rag_change");
  const can = data?.can_manage ?? false;
  const call = async (p: () => Promise<unknown>, ok: string) => { setBusy(true); try { await p(); notify(ok); refresh(); } catch (e) { notify((e as Error).message); } finally { setBusy(false); } };
  return (
    <Page title="Документы" lead="Всё, из чего агент берёт ответы: ранбуки, руководства, постмортемы. Каждый ответ в чате ссылается на документ и страницу отсюда. Загрузка и удаление подтверждаются админом.">
      {!!pending.length && <Section title="Ждут подтверждения"><div className="pending-strip">{pending.map((r) => <RequestCard key={r.id} r={r} />)}</div></Section>}
      <Section title={`Все документы${data ? `: ${data.stats.documents}, страниц ${data.stats.pages}` : ""}`}>
        {!!data?.stats.unindexed && <DismissibleBanner key={data.stats.unindexed}>У {data.stats.unindexed} фрагментов нет эмбеддингов, поиск их не видит. Админ запускает «Переиндексировать всё» в разделе «Настройки».</DismissibleBanner>}
        <div className="docs-tools">
          <input className="input" type="search" placeholder="Найти по названию" aria-label="Найти документ по названию" value={q} onChange={(e) => setQ(e.target.value)} />
          {can && <>
            <input ref={file} type="file" accept=".md,.txt,.pdf" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) void call(() => upload("/api/docs", f), "Файл принят: подтвердите загрузку выше"); }} />
            <Button busy={busy} onClick={() => file.current?.click()}>Загрузить файл</Button>
            <Button kind="ghost" busy={busy} onClick={() => call(() => api("/api/docs/dedupe", "POST", {}), "Если дубли есть, заявка на их удаление создана: подтвердите её выше")}>Удалить дубли</Button>
            <Button kind="ghost" busy={busy} onClick={() => call(() => api("/api/docs/builtin", "POST", {}), "Заявка создана: подтвердите её выше")}>Загрузить встроенные ранбуки</Button>
          </>}
        </div>
        {!!allTags.length && <div className="doc-chips" role="group" aria-label="Фильтр по плашкам" style={{ margin: "0 0 var(--space-3)" }}>
          {allTags.map((x) => <button key={x} type="button" className="chip" aria-pressed={tag === x} onClick={() => setTag(tag === x ? "" : x)}>{x}</button>)}
          {tag && <button type="button" className="chip" onClick={() => setTag("")}>сбросить</button>}
        </div>}
        {data && !shown.length && <div className="panel rows"><div className="empty">{data.items.length ? "Ничего не найдено." : can ? "Документов пока нет. Загрузите .md, .txt или .pdf (до 20 МБ) или встроенные ранбуки." : "Документов пока нет."}</div></div>}
        {groups.map(([cat, items]) => (
          <div className="doc-group" key={cat}>
            <h3>{cat} <span className="meta">{items.length}</span></h3>
            <div className="panel rows">
              {items.map((d) => (
                <div className="row" key={d.id}>
                  <div className="grow">
                    <a href={`#/doc/${d.id}/1`}><b>{d.title}</b></a>
                    <div className="meta">{d.pages} стр. · {size(d.size)} · {fmt(d.uploaded_at)}{d.filename ? ` · ${d.filename}` : ""}</div>
                    {!!d.tags?.length && <div className="doc-chips">{d.tags.map((x) => <button key={x} type="button" className="chip" aria-pressed={tag === x} onClick={() => setTag(tag === x ? "" : x)}>{x}</button>)}</div>}
                  </div>
                  {can && <Menu className="card-menu-trigger" label={`Действия с документом ${d.title}`} items={[
                    { key: "edit", label: "Изменить раздел и метки", icon: "edit", onSelect: () => setEditing(d) },
                    { key: "download", label: "Скачать документ", icon: "download", onSelect: () => { location.href = `/api/docs/${d.id}/file`; } },
                    { key: "delete", label: "Удалить", icon: "trash", danger: true, onSelect: () => { if (window.confirm(`Удалить «${d.title}» из базы знаний?`)) void call(() => api(`/api/docs/${d.id}`, "DELETE"), "Заявка на удаление создана"); } },
                  ]} />}
                </div>
              ))}
            </div>
          </div>
        ))}
        {editing && <MetaPopup doc={editing} cats={groups.map(([c]) => c)} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); api<List>("/api/docs").then(setData); }} />}
      </Section>
    </Page>
  );
}

function MetaPopup({ doc, cats, onClose, onSaved }: { doc: Doc; cats: string[]; onClose: () => void; onSaved: () => void }) {
  const { notify } = useApp();
  const [cat, setCat] = useState(doc.category ?? "");
  const [tags, setTags] = useState((doc.tags ?? []).join(", "));
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try { await api(`/api/docs/${doc.id}`, "PATCH", { category: cat, tags: tags.split(",").map((x) => x.trim()).filter(Boolean) }); notify("Сохранено"); onSaved(); }
    catch (e) { notify((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <Popup title={`Раздел и плашки: ${doc.title}`} onClose={onClose}>
      <div style={{ display: "grid", gap: "var(--space-4)", padding: "var(--space-4)" }}>
        <Field label="Раздел" hint="В каком разделе документ показывается в списке. Выберите существующий или впишите новый.">
          <input className="input" list="doc-cats" value={cat} maxLength={60} onChange={(e) => setCat(e.target.value)} />
          <datalist id="doc-cats">{cats.map((c) => <option key={c} value={c} />)}</datalist>
        </Field>
        <Field label="Плашки" hint="Короткие метки через запятую, до 8 штук: например, redis, память. По ним можно отфильтровать список.">
          <input className="input" value={tags} onChange={(e) => setTags(e.target.value)} />
        </Field>
        <div className="actions"><Button busy={busy} onClick={save}>Сохранить</Button></div>
      </div>
    </Popup>
  );
}

function Reader({ id, page, hl }: { id: number; page: number; hl: number }) {
  const { notify } = useApp();
  const [meta, setMeta] = useState<Meta | null>(null);
  const [text, setText] = useState<string>("");
  useEffect(() => { api<Meta>(`/api/docs/${id}`).then(setMeta).catch(() => { notify("Документ не найден"); location.hash = "#/doc"; }); }, [id, notify]);
  const [chunk, setChunk] = useState<Chunk | null>(null);
  const mark = useRef<HTMLDivElement>(null);
  useEffect(() => { setChunk(null); if (hl) api<Chunk>(`/api/docs/${id}/chunks/${hl}`).then(setChunk).catch(() => setChunk(null)); }, [id, hl]);
  useEffect(() => { if (chunk && chunk.page === page && chunk.start != null && text) setTimeout(() => mark.current?.scrollIntoView({ block: "center", behavior: "smooth" }), 80); }, [chunk, page, text]);
  useEffect(() => { setText(""); api<{ text: string }>(`/api/docs/${id}/pages/${page}`).then((r) => setText(r.text)).catch(() => setText("Такой страницы нет.")); if (!hl) window.scrollTo({ top: 0 }); }, [id, page]);   // eslint-disable-line react-hooks/exhaustive-deps
  if (!meta) return <Loading />;
  const nums = meta.outline.map((o) => o.page); const i = nums.indexOf(page);
  const go = (n: number) => `#/doc/${id}/${n}`;
  return (
    <Page title={meta.title} lead={`${meta.pages} стр.${meta.filename ? ` · ${meta.filename}` : ""}`}>
      <p><a href="#/doc">← Все документы</a></p>
      <div className="reader">
        <nav className="panel outline" aria-label="Страницы документа">
          {meta.outline.map((o) => <a key={o.page} href={go(o.page)} aria-current={o.page === page ? "page" : undefined}><span>{o.page}</span><span>{o.section || "без раздела"}</span></a>)}
        </nav>
        <article className="panel" style={{ padding: "var(--space-5)" }} aria-live="polite">
          <h2 style={{ marginTop: 0 }}>Страница {page}{meta.outline[i]?.section ? `. ${meta.outline[i].section}` : ""}</h2>
          <div className="doc-text">{!text ? <Loading /> : (() => {
            const lines = (s: string, p: string) => s.split("\n").map((l, k) => /^#{1,4}\s/.test(l) ? <strong key={p + k} style={{ display: "block", marginTop: 12 }}>{l.replace(/^#{1,4}\s+/, "")}</strong> : <span key={p + k} style={{ display: "block", minHeight: "1em" }}>{l}</span>);
            if (!chunk || chunk.page !== page || chunk.start == null || chunk.end == null || chunk.page_text.length !== text.length) return lines(text, "l");
            return <>{lines(text.slice(0, chunk.start), "a")}<div className="doc-hl" ref={mark}>{lines(text.slice(chunk.start, chunk.end), "b")}</div>{lines(text.slice(chunk.end), "c")}</>;
          })()}</div>
          <div className="pager">
            {i > 0 && <a className="btn ghost small" href={go(nums[i - 1])}>Назад</a>}
            {i >= 0 && i < nums.length - 1 && <a className="btn small" href={go(nums[i + 1])}>Дальше</a>}
          </div>
        </article>
      </div>
    </Page>
  );
}

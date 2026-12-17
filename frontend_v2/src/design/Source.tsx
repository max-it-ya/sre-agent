import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, Source } from "../api";
import { Popup } from "./Popup";
import { Button, Loading } from "./ui";

/** Фрагмент, на который сослался ответ, и страница с границами этого фрагмента (GET /api/docs/{id}/chunks/{chunk}). */
export type Chunk = { id: number; doc_id: number; document: string; page: number; section: string; chunk: string; page_text: string; start: number | null; end: number | null };

const Ctx = createContext<{ sources: Source[]; open: (s: Source) => void }>({ sources: [], open: () => {} });
export const useSources = () => useContext(Ctx);

/** Номер источника в ответе: порядок в списке «Источники» (с единицы). */
const numOf = (sources: Source[], s: Source) => sources.findIndex((x) => x === s || (x.chunk_id != null && x.chunk_id === s.chunk_id)) + 1;

/** Подвал «Источники»: один документ — одна плашка, номера его фрагментов — кружки внутри; без повторов названия и пустых мест. */
export function SourceList({ sources }: { sources: Source[] }) {
  const { open } = useSources();
  const groups: { key: string; doc: Source; items: { s: Source; n: number }[] }[] = [];
  sources.forEach((s, i) => {
    const key = s.doc_id != null ? `d${s.doc_id}` : `n${s.document}`;
    const g = groups.find((x) => x.key === key);
    if (g) g.items.push({ s, n: i + 1 }); else groups.push({ key, doc: s, items: [{ s, n: i + 1 }] });
  });
  return (
    <>
      {groups.map((g) => (
        <span className="src-pill" key={g.key}>
          {g.items.map(({ s, n }) => (
            <button key={n} type="button" className="src-num" title={`Страница ${s.page}${s.section ? `, ${s.section}` : ""}`} aria-label={`Источник ${n}, стр. ${s.page}`} onClick={() => open(s)}>{n}</button>
          ))}
          <button type="button" className="src-name" title={g.doc.document} onClick={() => open(g.items[0].s)}>{g.doc.document}</button>
        </span>
      ))}
    </>
  );
}

/** Метка [#123] в тексте ответа — зелёный кружок с номером источника без названия; неизвестная метка не показывается. */
export function CitePill({ id }: { id: number }) {
  const { sources, open } = useSources();
  const s = sources.find((x) => x.chunk_id === id);
  if (!s) return null;
  const n = numOf(sources, s);
  return <button type="button" className="src-num src-cite" title={`${s.document}, стр. ${s.page}`} aria-label={`Источник ${n}: ${s.document}`} onClick={() => open(s)}>{n}</button>;
}

/** Часть страницы вокруг фрагмента, чтобы окно не заливало весь текст. */
export function excerpt(c: Chunk, around = 600): { before: string; hit: string; after: string; cutStart: boolean; cutEnd: boolean } {
  if (c.start == null || c.end == null) return { before: "", hit: c.chunk, after: "", cutStart: false, cutEnd: false };
  const a = Math.max(0, c.start - around), b = Math.min(c.page_text.length, c.end + around);
  return { before: c.page_text.slice(a, c.start), hit: c.page_text.slice(c.start, c.end), after: c.page_text.slice(c.end, b), cutStart: a > 0, cutEnd: b < c.page_text.length };
}

function SourceWindow({ source, onClose }: { source: Source; onClose: () => void }) {
  const [c, setC] = useState<Chunk | null | undefined>(undefined);
  useEffect(() => {
    if (!source.doc_id || !source.chunk_id) { setC(null); return; }
    api<Chunk>(`/api/docs/${source.doc_id}/chunks/${source.chunk_id}`).then(setC).catch(() => setC(null));
  }, [source]);
  const x = c ? excerpt(c) : null;
  const href = source.doc_id ? `#/doc/${source.doc_id}/${source.page}${source.chunk_id ? `?hl=${source.chunk_id}` : ""}` : "#/doc";
  return (
    <Popup title={source.document} onClose={onClose}>
      <div className="src-window">
        <p className="meta">Страница {source.page}{source.section ? ` · ${source.section}` : ""}</p>
        {c === undefined && <Loading text="Загружаем фрагмент…" />}
        {c === null && <p className="muted">Текст фрагмента недоступен: документ изменён или удалён. Можно открыть документ целиком.</p>}
        {x && <div className="doc-text src-text">{x.cutStart && "… "}{x.before}<mark className="doc-hl">{x.hit}</mark>{x.after}{x.cutEnd && " …"}</div>}
        <div className="actions">
          {source.doc_id && <Button onClick={() => { onClose(); location.hash = href; }}>Открыть весь документ</Button>}
        </div>
      </div>
    </Popup>
  );
}

/** Даёт плашкам список источников сообщения и держит окно фрагмента. */
export function SourcesProvider({ sources, children }: { sources: Source[]; children: ReactNode }) {
  const [shown, setShown] = useState<Source | null>(null);
  const open = useCallback((s: Source) => setShown(s), []);
  const value = useMemo(() => ({ sources, open }), [sources, open]);
  return <Ctx.Provider value={value}>{children}{shown && <SourceWindow source={shown} onClose={() => setShown(null)} />}</Ctx.Provider>;
}

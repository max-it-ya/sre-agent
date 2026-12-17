import { UiBlock } from "../api";

/** Fixed, data-only chat blocks; model-provided markup is never interpreted as HTML. */
export function UiBlocks({ blocks }: { blocks?: UiBlock[] }) {
  if (!blocks?.length) return null;
  return <div className="chat-ui-blocks">{blocks.map((b, i) => b.type === "service_table" ? (
    <div className="md-table" key={i}><table><thead><tr><th>Сервис</th><th>Состояние</th><th>Ошибки</th></tr></thead>
      <tbody>{b.rows.map((r, n) => <tr key={n}><td>{r.service}</td><td>{r.status}</td><td>{r.errors}</td></tr>)}</tbody></table></div>
  ) : (
    <ul className="chat-checklist" key={i}>{b.items.map((x, n) => <li key={n}>
      <span className={`check-state ${x.status}`} role="img" aria-label={x.status === "passed" ? "Пройдено" : x.status === "failed" ? "Не пройдено" : "Неизвестно"}>
        {x.status === "passed" ? "✓" : x.status === "failed" ? "×" : ""}
      </span><span>{x.text}{x.status === "unknown" && <span className="check-unknown"> · Неизвестно</span>}</span></li>)}</ul>
  ))}</div>;
}

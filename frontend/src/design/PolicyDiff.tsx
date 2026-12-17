export type PolicyDiffItem = { key: string; label: string; before: number; after: number };

export function PolicyDiff({ items }: { items: PolicyDiffItem[] }) {
  if (!items.length) return null;
  return (
    <dl className="policy-diff" aria-label="Изменения политики подтверждений">
      {items.map((item) => (
        <div className="policy-diff-row" key={item.key}>
          <dt>{item.label}</dt>
          <dd><span className="meta">Было</span> <b>{item.before}</b><span className="policy-diff-arrow" aria-hidden="true">→</span><span className="meta">Станет</span> <b>{item.after}</b></dd>
        </div>
      ))}
    </dl>
  );
}

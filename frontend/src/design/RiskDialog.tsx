import { useEffect, useRef } from "react";
import { Button } from "./ui";

/** Окно подтверждения опасной настройки: знак бесконечности, что именно снимается и совет про резервные копии. */
export function RiskDialog({ title, lines, confirmLabel, onConfirm, onCancel }: { title: string; lines: string[]; confirmLabel: string; onConfirm: () => void; onCancel: () => void }) {
  const actions = useRef<HTMLDivElement>(null);
  useEffect(() => {
    actions.current?.querySelector("button")?.focus();                                                      // по умолчанию в фокусе безопасное действие
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onCancel(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onCancel]);
  return (
    <div className="risk-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) onCancel(); }}>
      <div className="risk-dialog" role="alertdialog" aria-modal="true" aria-labelledby="risk-title">
        <div className="risk-sign" aria-hidden>∞</div>
        <h2 id="risk-title">{title}</h2>
        {lines.map((l) => <p key={l}>{l}</p>)}
        <div className="risk-backup"><b>Храните резервные копии.</b> Сделайте копию баз, томов и файлов проекта до включения и держите её вне хоста, на котором работает агент: ошибку агента нельзя будет отменить.</div>
        <div className="risk-actions" ref={actions}>
          <Button kind="ghost" onClick={onCancel}>Отмена</Button>
          <Button kind="danger" onClick={onConfirm}>{confirmLabel}</Button>
        </div>
      </div>
    </div>
  );
}

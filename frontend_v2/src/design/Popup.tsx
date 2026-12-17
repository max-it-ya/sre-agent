import { ReactNode, useEffect } from "react";
import { Button, Icon } from "./ui";

/** Окно поверх страницы: закрывается кнопкой, Esc и щелчком по фону; прокручивается внутри, заголовок остаётся на месте.
 *  С onConfirm в шапке вместо «Закрыть» — галочка (подтвердить) и крестик (отмена). */
export function Popup({ title, onClose, onConfirm, className, children }: { title: string; onClose: () => void; onConfirm?: () => void; className?: string; children: ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="popup-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={`popup${className ? ` ${className}` : ""}`} role="dialog" aria-modal="true" aria-labelledby="popup-title">
        <header><h2 id="popup-title">{title}</h2>
          {onConfirm
            ? <div className="popup-head-actions">
                <button type="button" className="icon-btn popup-confirm" title="Сохранить" aria-label="Сохранить" onClick={onConfirm}><Icon name="check" /></button>
                <button type="button" className="icon-btn popup-cancel" title="Отмена" aria-label="Отмена" onClick={onClose}><Icon name="close" /></button>
              </div>
            : <Button kind="ghost" small onClick={onClose}>Закрыть</Button>}
        </header>
        <div className="popup-body">{children}</div>
      </div>
    </div>
  );
}

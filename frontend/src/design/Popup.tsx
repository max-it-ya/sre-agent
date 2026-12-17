import { ReactNode, useEffect } from "react";
import { Button } from "./ui";

/** Окно поверх страницы: закрывается кнопкой, Esc и щелчком по фону; прокручивается внутри, заголовок остаётся на месте. */
export function Popup({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="popup-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="popup" role="dialog" aria-modal="true" aria-labelledby="popup-title">
        <header><h2 id="popup-title">{title}</h2><Button kind="ghost" small onClick={onClose}>Закрыть</Button></header>
        <div className="popup-body">{children}</div>
      </div>
    </div>
  );
}

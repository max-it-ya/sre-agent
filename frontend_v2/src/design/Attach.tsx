import { useEffect } from "react";
import { Icon } from "./ui";

/** Вложение сообщения для показа: картинка (превью) или текстовый файл (содержимое). После перезагрузки страницы остаётся только имя. */
export type AttachView = { kind: "image" | "text"; name: string; preview?: string; text?: string };

/** Плашка вложения: миниатюра картинки или значок файла с размером; по клику открывается просмотр. */
export function AttachChip({ att, onOpen }: { att: AttachView; onOpen: (a: AttachView) => void }) {
  const can = !!(att.preview || att.text != null);
  const size = att.text != null ? (att.text.length < 1000 ? `${att.text.length} симв.` : `${Math.round(att.text.length / 1000)} тыс. симв.`) : "";
  const body = <>
    {att.preview ? <img src={att.preview} alt="" className="att-thumb" /> : <span className="att-ico"><Icon name="attach" /></span>}
    <span className="att-name">{att.name}</span>{size && <span className="att-size">{size}</span>}
  </>;
  return can
    ? <button type="button" className="att-chip" title="Открыть" onClick={() => onOpen(att)}>{body}</button>
    : <span className="att-chip static">{body}</span>;
}

/** Просмотр вложения поверх страницы: картинка крупно или текст файла. Закрывается Esc, кликом по фону и кнопкой. */
export function AttachViewer({ att, onClose }: { att: AttachView | null; onClose: () => void }) {
  useEffect(() => {
    if (!att) return;
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [att, onClose]);
  if (!att) return null;
  return (
    <div className="att-viewer" role="dialog" aria-modal="true" aria-label={att.name} onClick={onClose}>
      <div className="att-viewer-box" onClick={(e) => e.stopPropagation()}>
        <div className="att-viewer-head"><strong>{att.name}</strong><button type="button" aria-label="Закрыть" onClick={onClose}>×</button></div>
        {att.preview ? <img src={att.preview} alt={att.name} /> : <pre>{att.text}</pre>}
      </div>
    </div>
  );
}

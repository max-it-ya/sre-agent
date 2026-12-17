import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Icon } from "./ui";

export type MenuItem = { key: string; label: string; icon: string; danger?: boolean; onSelect: () => void };

/** Кнопка «три точки» с меню действий из иконок (ADR-052).
    Меню рисуется в портале: список чатов прокручивается (`overflow-y`), и выпадашка внутри него
    обрезалась бы. Позиция считается от кнопки; если снизу не хватает места, меню раскрывается вверх.
    Закрывается по Esc, щелчку мимо, прокрутке и изменению размера окна — иначе позиция устареет. */
export function Menu({ items, label, className = "conv-menu" }: { items: MenuItem[]; label: string; className?: string }) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ top?: number; bottom?: number; right: number } | null>(null);
  const btn = useRef<HTMLButtonElement>(null);
  const box = useRef<HTMLDivElement>(null);

  const close = () => { setOpen(false); setPos(null); };

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { close(); btn.current?.focus(); return; }
      if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
      e.preventDefault();
      const list = Array.from(box.current?.querySelectorAll<HTMLButtonElement>("button") ?? []);
      if (!list.length) return;
      const i = list.indexOf(document.activeElement as HTMLButtonElement);
      const next = e.key === "ArrowDown"
        ? (i < 0 ? 0 : (i + 1) % list.length)
        : (i < 0 ? list.length - 1 : (i - 1 + list.length) % list.length);
      list[next]?.focus();
    };
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node;
      if (!box.current?.contains(t) && !btn.current?.contains(t)) close();
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onDown);
    window.addEventListener("scroll", close, true);
    window.addEventListener("resize", close);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("scroll", close, true);
      window.removeEventListener("resize", close);
    };
  }, [open]);

  // Меню рисуется в портале, то есть в конце body: без переноса фокуса Tab ушёл бы по странице,
  // а не по пунктам меню.
  useEffect(() => {
    if (open) box.current?.querySelector<HTMLButtonElement>("button")?.focus();
  }, [open]);

  // Высоту меню узнаём только после отрисовки, поэтому позицию ставим в layout-эффекте — до показа кадра.
  useLayoutEffect(() => {
    if (!open || pos) return;
    const b = btn.current;
    if (!b) return;
    const r = b.getBoundingClientRect();
    const h = box.current?.offsetHeight ?? 0;
    const right = Math.max(8, window.innerWidth - r.right);
    setPos(r.bottom + 4 + h > window.innerHeight - 8
      ? { bottom: window.innerHeight - r.top + 4, right }
      : { top: r.bottom + 4, right });
  }, [open, pos]);

  return (
    <>
      <button className={className} type="button" aria-haspopup="menu" aria-expanded={open} aria-label={label} title={label}
        ref={btn} onClick={() => (open ? close() : setOpen(true))}><Icon name="dots" /></button>
      {open && createPortal(
        <div className="menu" role="menu" aria-label={label} ref={box}
          style={pos ? { position: "fixed", top: pos.top, bottom: pos.bottom, right: pos.right } : { position: "fixed", top: 0, left: 0, visibility: "hidden" }}>
          {items.map((it) => (
            <button key={it.key} type="button" role="menuitem" className={it.danger ? "danger" : undefined}
              onClick={() => { close(); it.onSelect(); }}>
              <Icon name={it.icon} /><span>{it.label}</span>
            </button>
          ))}
        </div>,
        document.body,
      )}
    </>
  );
}

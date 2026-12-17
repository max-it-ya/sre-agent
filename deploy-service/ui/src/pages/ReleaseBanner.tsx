import { useEffect, useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import { Button } from "../design/ui";

type Rel = { app: { short: string; tag: string; current: string | null } | null; self: { short: string; tag: string } | null; frozen: boolean };

/** Предложение выкатить свежую сборку: приложение и сервис деплоя. Кнопка создаёт заявку, её подтверждает другой админ; сервис деплоя обновляют после приложения: он перезапускается. */
export default function ReleaseBanner() {
  const { requests, propose } = useApp();
  const [rel, setRel] = useState<Rel | null>(null);
  const busy = requests.some((r) => ["pending", "approved", "executing"].includes(r.status));
  const load = () => api<Rel>("/api/release").then(setRel).catch(() => {});
  useEffect(() => { void load(); const t = setInterval(load, 30000); return () => clearInterval(t); }, []);
  useEffect(() => { void load(); }, [requests.length, busy]);

  if (!rel || (!rel.app && !rel.self)) return null;
  const run = (what: "app" | "self") => {
    const names = what === "app" ? "приложение" : "сервис деплоя";
    if (!window.confirm(`Выкатить ${names}? Действие выполнится сразу.`)) return;
    if (what === "self") return void propose("update_self", { tag: rel.self!.tag }, "Обновляем сервис деплоя: страница перезагрузится");
    void propose("deploy", { tag: rel.app!.tag }, "Запущено");
  };
  return (
    <div className="panel release" role="status">
      <div>
        <b>Вышла новая сборка</b>
        <div className="muted">
          {rel.app && <>Приложение {rel.app.short}{rel.app.current ? ` (сейчас ${rel.app.current})` : ""}. </>}
          {rel.self && <>Сервис деплоя {rel.self.short}. </>}
          {rel.frozen && "Деплой заморожен: снимите заморозку в «Обзоре»."}
        </div>
      </div>
      <div className="actions">
        {rel.app && <Button disabled={busy || rel.frozen} onClick={() => run("app")}>Выкатить приложение</Button>}
        {rel.self && <Button kind={rel.app ? "ghost" : undefined} disabled={busy} onClick={() => run("self")}>Обновить сервис деплоя</Button>}
      </div>
    </div>
  );
}

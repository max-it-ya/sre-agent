import { useEffect, useRef, useState } from "react";

/** Черновик формы поверх данных сервера. Данные приходят опросом каждые пару секунд, и обычный `useEffect(() => setF(server), [server])`
 *  затирает то, что человек ещё не отправил. Здесь черновик обновляется только если сервер реально поменялся и человек его не трогал. */
export function useDraft<T>(server: T) {
  const [draft, setDraft] = useState<T>(server);
  const last = useRef(JSON.stringify(server));
  useEffect(() => {
    const now = JSON.stringify(server);
    if (now === last.current) return;                                       // тот же снимок: правки человека не трогаем
    setDraft((d) => (JSON.stringify(d) === last.current ? server : d));     // правил — оставляем; не правил — подтягиваем новое
    last.current = now;
  }, [server]);
  return [draft, setDraft] as const;
}

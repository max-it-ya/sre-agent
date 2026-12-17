export type Signer = { tg_id: number; name: string };
export type Req = {
  id: string; action: string; summary: string; status: string; required: number; initiator: number;
  created: number; finished: number | null; result: string; params: Record<string, unknown>; signers: Signer[];
};
export type Service = { service: string; state: string; health: string; image: string; status: string };
export type TestResult = { name: string; ok: boolean; ms: number };

export class ApiError extends Error { status: number; constructor(m: string, s: number) { super(m); this.status = s; } }

export async function api<T = any>(path: string, method = "GET", body?: unknown): Promise<T> {
  const r = await fetch(path, {
    method, credentials: "same-origin",
    headers: { "X-Requested-With": "deploy-ui", ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new ApiError(data.detail || data.error || `Ошибка ${r.status}`, r.status);
  return data as T;
}

export const ACTION_LABEL: Record<string, string> = {
  backup: "Создание копии", backup_verify: "Проверка восстановления", backup_settings: "Настройки копирования",
  deploy: "Выкладка", restart: "Перезапуск", env_set: "Изменение env", env_delete: "Удаление из env", admin_add: "Новый админ",
  admin_remove: "Удаление админа", app_user: "Юзеры приложения", freeze: "Заморозка", unfreeze: "Снятие заморозки",
  run_tests: "Тесты", update_self: "Обновление сервиса деплоя", update_status: "Обновление страницы статуса",
  update_edge: "Обновление edge-стека (Caddy, статус)",
  stand_deploy: "Стенд: выкладка", stand_stop: "Стенд: остановка", stand_restart: "Стенд: перезапуск", stand_env_set: "Стенд: изменение env", stand_env_delete: "Стенд: удаление из env",
};
export const STATUS_LABEL: Record<string, string> = {
  pending: "ждёт подтверждения", rejected: "отклонена", expired: "истекла", approved: "подтверждена", executing: "выполняется", done: "выполнена", failed: "не удалась",
};
export const fmt = (ts?: number | null) => ts ? new Date(ts * 1000).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "medium" }) : "—";

export type Signer = { tg_id: number; name: string; role: string };
export type Req = { id: string; action: string; summary: string; status: string; required: number; created: string; expires: string; result: string; conversation_id?: string | null; params: Record<string, unknown>; signers: Signer[]; notification_status?: Record<string, number> };
export type Source = { doc_id?: number | null; chunk_id?: number | null; document: string; page: number; section: string };
/** Действие агента в трассе ответа (ADR-037): вызов инструмента или заявка. Аргументы и результат уже замаскированы на сервере. */
export type TraceItem = { type: "tool" | "request"; name: string; title: string; args?: Record<string, unknown>; result?: string; ok?: boolean; request_id?: string };
export type UiBlock = { type: "service_table"; rows: { service: string; status: string; errors: string }[] } | { type: "checklist"; items: { text: string; status: "passed" | "failed" | "unknown" }[] };
export type MsgMeta = { trace?: TraceItem[]; ui_blocks?: UiBlock[]; auto?: boolean; auto_reason?: string; auto_soft?: boolean; auto_free?: boolean; hidden?: number; request_id?: string; status?: string; summary?: string; result?: string; kind?: string; author?: number; file?: string; image?: boolean; merged_into?: string; merged_from?: string };
export type Msg = { id?: number; att?: { kind: "image" | "text"; name: string; preview?: string; text?: string }; role: "user" | "assistant" | "event"; meta?: MsgMeta | null; content: string; sources?: Source[] | null; tokens_in?: number; tokens_out?: number; cost?: number; proposals?: { request_id?: string; error?: string }[] };
export type Me = { tg_id: number; name: string; role: "admin" | "user" | "guest"; expires_at: string | null; guest_limit: number | null; guest_link?: boolean; tokens_today: number; grant?: { level: "off" | "ok" | "warn" | "stop"; blocked: boolean; balance?: number } };

export class ApiError extends Error { status: number; constructor(m: string, s: number) { super(m); this.status = s; } }

function unauthorized(path: string, status: number) {
  if (status === 401 && !path.startsWith("/api/auth/")) {
    window.dispatchEvent(new Event("sre:unauthorized"));
  }
}

async function responseData<T>(path: string, response: Response): Promise<T> {
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    unauthorized(path, response.status);
    throw new ApiError(data.detail || data.error || `Ошибка ${response.status}`, response.status);
  }
  return data as T;
}

export async function api<T = any>(path: string, method = "GET", body?: unknown): Promise<T> {
  try {
    const r = await fetch(path, { method, credentials: "same-origin",
      headers: { "X-Requested-With": "sre-ui", ...(body !== undefined ? { "Content-Type": "application/json" } : {}) }, body: body !== undefined ? JSON.stringify(body) : undefined });
    return await responseData<T>(path, r);
  } catch (e) {
    if (e instanceof ApiError) throw e;
    throw new ApiError("Нет соединения с сервером", 0);
  }
}

/** Загрузка файла «как есть» в теле запроса (без multipart): имя уходит в параметре. */
export async function upload<T = any>(path: string, file: File): Promise<T> {
  try {
    const r = await fetch(`${path}?filename=${encodeURIComponent(file.name)}`, { method: "POST", credentials: "same-origin", headers: { "X-Requested-With": "sre-ui" }, body: file });
    return await responseData<T>(path, r);
  } catch (e) {
    if (e instanceof ApiError) throw e;
    throw new ApiError("Нет соединения с сервером", 0);
  }
}

/** Чат по SSE через fetch: POST с телом, поэтому EventSource не подходит. */
/** Вложение чата: картинка (описывает модель зрения) или текстовый файл (агент читает содержимое как данные). */
export type Attach = { kind: "image" | "text"; name: string; mime: string; data: string; text?: string; preview?: string };
export async function chatStream(message: string, conversationId: string | null, on: (ev: string, data: any) => void, image?: Attach | null): Promise<void> {
  let r: Response;
  try {
    r = await fetch("/api/chat", { method: "POST", credentials: "same-origin", headers: { "X-Requested-With": "sre-ui", "Content-Type": "application/json" },
      body: JSON.stringify({ message, conversation_id: conversationId, ...(image?.kind === "image" ? { image: { mime: image.mime, data: image.data } } : {}), ...(image?.kind === "text" ? { file: { name: image.name, text: image.text } } : {}) }) });
  } catch { throw new ApiError("Нет соединения с сервером", 0); }
  if (!r.ok) await responseData("/api/chat", r);
  if (!r.body) throw new ApiError("Сервер не вернул поток ответа", r.status);
  const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i: number;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, i); buf = buf.slice(i + 2);
      const ev = /event: (\w+)/.exec(block)?.[1]; const data = /data: (.*)/.exec(block)?.[1];
      if (ev && data) on(ev, JSON.parse(data));
    }
  }
}

export const ACTION_LABEL: Record<string, string> = { restart: "Перезапуск", shell_exec: "Команда", chaos_run: "Нарушитель", incident_rules: "Правила инцидентов", restore: "Восстановление", publish: "Публикация", publish_report: "Публикация на статус-сайте", enable_auto: "Автоматический режим",
  role_change: "Смена роли", user_access: "Доступ юзера", policy_set: "Политика", memory_shared: "Общая память", memory_personal: "Моя память", connector_change: "Коннектор", rag_change: "База знаний", profile_change: "Профиль проекта", grant_ledger: "Учёт гранта", grant_unblock: "Снятие блока гранта" };
export const STATUS_LABEL: Record<string, string> = { pending: "ждёт подтверждения", approved: "подтверждена", executing: "выполняется", done: "выполнена", failed: "не удалась", rejected: "отклонена", expired: "истекла" };
export const ROLE_LABEL: Record<string, string> = { admin: "админ", user: "юзер", guest: "гость-проверяющий" };
export const fmt = (iso?: string | null) => iso ? new Date(iso).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" }) : "—";
export const FINAL_STATUSES = ["done", "failed", "rejected", "expired"];
export const isActive = (status: string) => status === "pending" || status === "approved" || status === "executing";
export const rub = (v?: number) => `${(v ?? 0).toLocaleString("ru-RU", { maximumFractionDigits: 2 })} ₽`;

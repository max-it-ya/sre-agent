"""Единственный клиент к моделям (Yandex AI Studio, OpenAI-совместимый API). Всё провайдер-зависимое закрыто здесь.

Тайм-аут на каждый вызов; повтор с задержкой только для временных ошибок (сеть, 429, 5xx) и с лимитом попыток;
токены считаются по ответу API и пишутся в журнал. Запросы к моделям не идемпотентны: «плохой ответ» не повторяется.
Формат авторизации и имён моделей не проверен против живого API: настраивается LLM_AUTH_SCHEME, LLM_BASE_URL, MODEL_*.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Callable

import httpx

from ..audit import Audit
from ..config import Settings


class LLMError(Exception):
    """Ошибка модели с понятным пользователю текстом."""


class BudgetExceeded(LLMError):
    pass


class GrantExhausted(LLMError):
    """Грант закончился (ADR-046): вызовы генерации текста не выполняются, пока блок не снят."""


@dataclass
class ToolCall:
    """Запрошенный моделью вызов инструмента (OpenAI-совместимый function-calling). Аргументы — сырая JSON-строка."""

    id: str
    name: str
    arguments: str = "{}"

    def args(self) -> dict:
        try:
            v = json.loads(self.arguments or "{}")
        except ValueError:
            return {}
        return v if isinstance(v, dict) else {}


@dataclass
class LLMResult:
    text: str
    tokens_in: int
    tokens_out: int
    cost: float
    model: str
    slot: str
    duration_ms: int
    tool_calls: list[ToolCall] | None = None      # пусто, если модель ответила текстом


class Budget:
    """Лимит токенов на расследование или запрос."""

    def __init__(self, limit: int):
        self.limit, self.used, self.cost = limit, 0, 0.0

    def check(self) -> None:
        if self.used >= self.limit:
            raise BudgetExceeded(f"лимит токенов исчерпан ({self.used} из {self.limit})")

    def add(self, r: LLMResult) -> None:
        self.used += r.tokens_in + r.tokens_out
        self.cost += r.cost


class LLMClient:
    def __init__(self, cfg: Settings, audit: Audit | None = None, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.cfg, self.audit, self.sleep = cfg, audit, sleep
        self.accounts = None                             # grant.GrantGuard: активный счёт и его ключ (ADR-051); None — ключ из окружения
        self.tariffs = None                              # grant.TariffCache: тарифы по моделям (ADR-046); задаётся при сборке приложения
        self.http = httpx.Client(timeout=cfg.llm_timeout, transport=transport)

    # ---- служебное
    def _model(self, slot: str, folder: str = "") -> str:
        if slot == "embed" and self.cfg.embed_base_url:
            if not self.cfg.model_embed:
                raise LLMError("модель для слота «embed» не настроена (MODEL_EMBED)")
            return self.cfg.model_embed                 # свой сервис: имя модели как есть, без gpt://
        name = {"cheap": self.cfg.model_cheap, "strong": self.cfg.model_strong, "embed": self.cfg.model_embed, "vision": self.cfg.model_vision}.get(slot, "")
        if not name:
            raise LLMError(f"модель для слота «{slot}» не настроена (MODEL_{slot.upper()})")
        return name if "://" in name else f"gpt://{folder or self.cfg.llm_folder_id}/{name}"

    def _account(self) -> tuple[int | None, str | None]:
        """Активный счёт гранта и его ключ; без счетов или без своего ключа у счёта — ключ из окружения."""
        try:
            return self.accounts.active() if self.accounts else (None, None)
        except Exception:
            return None, None

    def _folder(self) -> str:
        try:
            return (self.accounts.folder() if self.accounts else "") or ""
        except Exception:
            return ""

    def _headers(self, key: str | None = None, folder: str = "") -> dict[str, str]:
        key = key or self.cfg.llm_api_key
        if not key:
            raise LLMError("YANDEX_API_KEY не задан")
        h = {"Authorization": f"{self.cfg.llm_auth_scheme} {key}", "Content-Type": "application/json"}
        folder = folder or self.cfg.llm_folder_id
        if folder:
            h["x-folder-id"] = folder
        return h

    def _cost(self, slot: str, tin: int, tout: int, model: str = "", cached: int = 0) -> float:
        """Оценка цены вызова в рублях: тариф модели из «Расходов» (ADR-046); если его нет — цена слота из окружения."""
        t = self.tariffs.get(model) if self.tariffs and model else None
        if t:
            from ..grant import row_cost
            return round(row_cost(t, tin, tout, cached), 4)
        pin, pout = self.cfg.price_per_1k.get(slot, (0.0, 0.0))
        return round(tin / 1000 * pin + tout / 1000 * pout, 4)

    def _post(self, path: str, payload: dict, *, base: str | None = None, headers: dict | None = None) -> dict:
        url = f"{base or self.cfg.llm_base_url}{path}"
        last = "неизвестная ошибка"
        for attempt in range(self.cfg.llm_max_retries + 1):
            try:
                r = self.http.post(url, json=payload, headers=headers if headers is not None else self._headers(), timeout=self.cfg.llm_timeout)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last = f"сеть или тайм-аут ({type(e).__name__})"
            else:
                if r.status_code == 200:
                    return r.json()
                if r.status_code in (401, 403):
                    raise LLMError("провайдер отклонил ключ или права доступа")
                if r.status_code == 429 or r.status_code >= 500:
                    last = f"временная ошибка провайдера ({r.status_code})"
                    ra = r.headers.get("retry-after")
                    if ra and ra.isdigit() and attempt < self.cfg.llm_max_retries:
                        self.sleep(min(int(ra), 10))
                        continue
                else:
                    raise LLMError(f"запрос отклонён провайдером ({r.status_code})")
            if attempt < self.cfg.llm_max_retries:
                self.sleep(0.5 * (2 ** attempt))
        raise LLMError(f"модель недоступна: {last}")

    # ---- публичное
    @staticmethod
    def _tool_calls(msg: dict) -> list[ToolCall]:
        """Разбирает tool_calls из ответа модели; неполные записи молча пропускаются."""
        out: list[ToolCall] = []
        for i, c in enumerate(msg.get("tool_calls") or []):
            fn = c.get("function") if isinstance(c, dict) else None
            if not isinstance(fn, dict) or not fn.get("name"):
                continue
            out.append(ToolCall(str(c.get("id") or f"call_{i}"), str(fn["name"]), fn.get("arguments") or "{}"))
        return out

    def chat(self, slot: str, messages: list[dict], *, max_tokens: int = 1200, temperature: float = 0.2, json_mode: bool = False,
             tools: list[dict] | None = None, budget: Budget | None = None, actor: int | None = None,
             request_id: str | None = None, label: str = "chat") -> LLMResult:
        if getattr(self.cfg, "grant_blocked", False):
            raise GrantExhausted("Грант закончился, агенты отключены. Увеличьте грант (остаток ниже порога блока).")
        if budget:
            budget.check()
        folder = self._folder()
        model = self._model(slot, folder)
        payload: dict[str, Any] = {"model": model, "messages": messages, "max_tokens": max_tokens + max(0, self.cfg.llm_reasoning_tokens), "temperature": temperature}
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if tools:                                           # function-calling: модель выбирает инструменты сама
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        t0 = time.time()
        acc_id, acc_key = self._account()
        try:
            data = self._post("/chat/completions", payload, headers=self._headers(acc_key, folder))
            ch = data["choices"][0]
            msg = ch["message"]
            text = (msg.get("content") or "").strip()
            calls = self._tool_calls(msg)
            if not text and not calls and ch.get("finish_reason") == "length":
                raise LLMError("ответ обрезан: модели не хватило токенов на рассуждение (увеличьте LLM_REASONING_TOKENS)")
            u = data.get("usage") or {}
            cached = int(((u.get("prompt_tokens_details") or {}).get("cached_tokens")) or 0)         # если провайдер отдаёт: считаем по цене кеша
            tin = int(u.get("prompt_tokens") or sum(len(m.get("content") or "") for m in messages) // 4)
            tout = int(u.get("completion_tokens") or (len(text) + sum(len(c.arguments) for c in calls)) // 4)
        except LLMError as e:
            self._log(label, "error", t0, 0, 0, 0.0, actor, request_id, {"error": str(e), "slot": slot})
            raise
        except (KeyError, IndexError, ValueError, TypeError):
            self._log(label, "error", t0, 0, 0, 0.0, actor, request_id, {"error": "неожиданный ответ провайдера", "slot": slot})
            raise LLMError("провайдер вернул неожиданный ответ") from None
        res = LLMResult(text, tin, tout, self._cost(slot, tin, tout, model, cached), model, slot, int((time.time() - t0) * 1000), calls or None)
        if budget:
            budget.add(res)
        self._log(label, "ok", t0, tin, tout, res.cost, actor, request_id, {"slot": slot, "model": model, "tool_calls": len(calls), "cached": cached, **({"account": acc_id} if acc_id else {})})
        return res

    def embed(self, texts: list[str], *, actor: int | None = None, kind: str = "passage") -> list[list[float]]:
        """Эмбеддинги: свой сервис (EMBED_BASE_URL) или провайдер. kind — «passage» для документов, «query» для вопросов."""
        model = self._model("embed")
        local = bool(self.cfg.embed_base_url)
        if local and self.cfg.embed_prefix:
            texts = [f"{kind}: {t}" for t in texts]
        t0 = time.time()
        if local:
            h = {"Content-Type": "application/json"}
            if self.cfg.embed_api_key:
                h["Authorization"] = f"Bearer {self.cfg.embed_api_key}"
            data = self._post("/embeddings", {"model": model, "input": texts}, base=self.cfg.embed_base_url, headers=h)
        else:
            data = self._post("/embeddings", {"model": model, "input": texts})
        try:
            vecs = [d["embedding"] for d in sorted(data["data"], key=lambda d: d.get("index", 0))]
        except (KeyError, TypeError):
            raise LLMError("сервис эмбеддингов вернул неожиданный ответ") from None
        if vecs and len(vecs[0]) != self.cfg.embed_dim and local:
            raise LLMError(f"размерность эмбеддингов {len(vecs[0])}, а в настройках EMBED_DIM={self.cfg.embed_dim}")
        tin = int((data.get("usage") or {}).get("prompt_tokens") or sum(len(t) for t in texts) // 4)
        self._log("embed", "ok", t0, tin, 0, 0.0 if local else self._cost("embed", tin, 0), actor, None, {"n": len(texts), "local": local})
        return vecs

    def embed_status(self) -> dict:
        """Проверка сервиса эмбеддингов для «Настроек»: доступность, модель, размерность. Ключи не возвращаются."""
        try:
            v = self.embed(["проверка"], kind="query")[0]
            return {"ok": True, "model": self.cfg.model_embed, "dim": len(v), "expected_dim": self.cfg.embed_dim,
                    "where": "свой сервер" if self.cfg.embed_base_url else "провайдер", "error": ""}
        except LLMError as e:
            return {"ok": False, "model": self.cfg.model_embed, "dim": 0, "expected_dim": self.cfg.embed_dim,
                    "where": "свой сервер" if self.cfg.embed_base_url else "провайдер", "error": str(e)}

    def _log(self, label, status, t0, tin, tout, cost, actor, rid, detail) -> None:
        if self.audit:
            self.audit.log("llm", label, status, actor=actor, request_id=rid, duration_ms=int((time.time() - t0) * 1000),
                           tokens_in=tin, tokens_out=tout, cost=cost, detail=detail)


class FakeLLM:
    """Детерминированная подмена для тестов и офлайн-атак: модель не вызывается.

    Ответ задаётся строкой (текст) или объектом вида {"text": ..., "tool_calls": [{"name": ..., "arguments": {...}}]},
    чтобы в тестах воспроизводить цикл вызова инструментов.
    """

    def __init__(self, responder: Callable[[str, list[dict]], Any] | list[Any] | None = None):
        self.calls: list[tuple[str, list[dict]]] = []
        self.tool_schemas: list[dict] = []
        self._r = responder

    def _result(self, slot: str, messages: list[dict], out: Any) -> LLMResult:
        if isinstance(out, dict):
            text = str(out.get("text") or "")
            calls = [ToolCall(str(c.get("id") or f"call_{i}"), str(c["name"]), json.dumps(c.get("arguments") or {}, ensure_ascii=False))
                     for i, c in enumerate(out.get("tool_calls") or []) if isinstance(c, dict) and c.get("name")]
        else:
            text, calls = str(out), []
        tin = sum(len(m.get("content") or "") for m in messages if isinstance(m.get("content"), str)) // 4
        tout = (len(text) + sum(len(c.arguments) for c in calls)) // 4
        return LLMResult(text, tin, tout, 0.01, f"fake-{slot}", slot, 1, calls or None)

    def chat(self, slot, messages, *, budget=None, tools=None, **kw) -> LLMResult:
        self.calls.append((slot, messages))
        if tools:
            self.tool_schemas = tools
        if budget:
            budget.check()
        if callable(self._r):
            out = self._r(slot, messages)
        elif isinstance(self._r, list):
            out = self._r.pop(0) if self._r else "{}"
        else:
            out = "{}"
        res = self._result(slot, messages, out)
        if budget:
            budget.add(res)
        return res

    def embed(self, texts, **kw):
        from ..db import EMBED_DIM
        return [hash_embedding(t, EMBED_DIM) for t in texts]

    def embed_status(self) -> dict:
        from ..db import EMBED_DIM
        return {"ok": True, "model": "fake", "dim": EMBED_DIM, "expected_dim": EMBED_DIM, "where": "подставка", "error": ""}


def hash_embedding(text: str, dim: int = 256) -> list[float]:
    """Детерминированный «эмбеддинг» по словам для офлайн-тестов RAG (не для боя)."""
    import hashlib
    import math
    import re
    v = [0.0] * dim
    for w in re.findall(r"\w+", text.lower()):
        h = int(hashlib.sha256(w.encode()).hexdigest(), 16)
        v[h % dim] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]

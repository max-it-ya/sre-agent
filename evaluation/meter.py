"""Бюджет одного запуска. Все платные запросы проходят через клиент приложения."""
from __future__ import annotations

import json
from decimal import Decimal

from app.llm.client import LLMClient, LLMError


class StopRun(Exception):
    """Останавливаем весь запуск, в том числе при исчерпании бюджета во время оценки."""


def rates(cfg, slot):
    pair = tuple(Decimal(str(v)) for v in cfg.price_per_1k.get(slot, ()))
    if len(pair) != 2 or not all(v.is_finite() and v > 0 for v in pair):
        raise StopRun(f"Нужны положительные PRICE_{slot.upper()}_IN и PRICE_{slot.upper()}_OUT")
    return pair


class MeteredClient(LLMClient):
    def __init__(self, cfg, state, limit, save, transport=None):
        # Одна отправка на резерв. Повтор после сетевой ошибки может оплачиваться повторно.
        cfg.llm_max_retries = 0
        super().__init__(cfg, transport=transport)
        self.state, self.limit, self.save = state, limit, save

    def _post(self, path, payload, **kwargs):
        if path != "/chat/completions":
            raise StopRun("Поддерживаются только текстовые запросы")
        state = self.state
        pin, pout = rates(self.cfg, self.slot)
        # Консервативная оценка для текстового JSON, с запасом на обрамление сообщений.
        max_in = len(json.dumps(payload, ensure_ascii=False).encode()) + 256
        max_out = payload["max_tokens"]
        reserve = (pin * max_in + pout * max_out) / 1000
        spent = Decimal(state["cost"])
        if spent + reserve > self.limit:
            raise StopRun("Недостаточно бюджета для следующего запроса")
        state["reserve"] = str(reserve)
        self.save()
        try:
            data = super()._post(path, payload, **kwargs)
            usage = data["usage"]
            tin, tout = usage["prompt_tokens"], usage["completion_tokens"]
            if not all(type(v) is int and v >= 0 for v in (tin, tout)) or tin == 0:
                raise ValueError
        except (LLMError, TypeError, KeyError, ValueError):
            raise StopRun("Расход не подтверждён. Резерв сохранён, повтор автоматически не отправляем.") from None
        state["cost"] = str(spent + (pin * tin + pout * tout) / 1000)
        state["tokens"] += tin + tout
        state["reserve"] = "0"
        self.save()
        if tin > max_in or tout > max_out:
            raise StopRun("Расход превысил расчётный резерв. Проверьте тариф и лимиты.")
        return data

    def chat(self, slot, messages, **kwargs):
        self.slot = slot
        return super().chat(slot, messages, **kwargs)

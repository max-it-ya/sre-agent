# Postgres: исчерпаны соединения (утечка соединений)

## Симптомы
Приложение отвечает ошибками 500 или зависает; в логах backend: `FATAL: sorry, too many clients already`, `remaining connection slots are reserved`, `QueuePool limit of size N overflow M reached`, `connection timed out`. Контейнер Postgres при этом запущен и healthy, процессор почти не нагружен.

## Быстрая проверка
1. Число соединений: `SELECT count(*), state FROM pg_stat_activity GROUP BY state;` Много строк в состоянии `idle` или `idle in transaction` говорит об утечке.
2. Лимит: `SHOW max_connections;` На маленьком сервере он часто 20 или 100.
3. Кто держит: `SELECT pid, usename, application_name, state, now() - state_change AS idle_for, left(query, 80) FROM pg_stat_activity ORDER BY state_change;`
4. В логах приложения ищите повторяющиеся ошибки подключения и рост времени ответа до отказа.

## Вероятные причины
- Пул соединений приложения не возвращает соединения (не закрываются сессии, исключение до `close`).
- Фоновые воркеры открывают собственные пулы и вместе с API превышают `max_connections`.
- Транзакции остаются открытыми (`idle in transaction`) из-за ошибки в коде или долгого ожидания внешнего сервиса.
- Слишком большой размер пула при малом `max_connections`.

## Действия
- Зафиксируйте число соединений и источники (`application_name`) до вмешательства.
- Перезапуск приложения освобождает соединения. Это изменяющее действие: оно выполняется только после подтверждения двумя людьми.
- Завершать сессии вручную (`pg_terminate_backend`) без подтверждения нельзя.
- После восстановления: уменьшить `pool_size` и `max_overflow` так, чтобы сумма по всем сервисам была ниже `max_connections` с запасом на служебные соединения.

## Профилактика
Ограничить размер пулов, включить `idle_in_transaction_session_timeout`, добавить метрику числа соединений и оповещение при 80% от лимита.

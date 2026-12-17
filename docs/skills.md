# Скилы проекта

Лежат в `.claude/skills/` (для Codex — симлинк `.agents/skills`). Сторонние скилы скопированы без изменений;
перед обновлением сверяйте с источником и просматривайте diff.

| Скил | Источник | Лицензия | Назначение |
|---|---|---|---|
| `grill-me`, `grilling` | [mattpocock/skills](https://github.com/mattpocock/skills) | MIT | интервью перед фичей (только по `/grill-me` от пользователя) |
| `stageshow` | [benjitaylor/skills](https://github.com/benjitaylor/skills) | MIT | фейковый UI и демо-анимации |
| `frontend-design` | [anthropics/skills](https://github.com/anthropics/skills) | см. `LICENSE.txt` в папке | эстетическое направление UI |
| `design-system-patterns` | [wshobson/agents](https://github.com/wshobson/agents) (`plugins/ui-design`) | MIT | токены, темы, компоненты |
| `unslop` | [theclaymethod/unslop](https://github.com/theclaymethod/unslop) | MIT (по `SKILL.md`; файла LICENSE в репозитории нет) | чистка прозы от ИИ-паттернов: README, SDD, отчёты и разборы. Скопированы `SKILL.md`, `references`, `scripts`, `presets`, `assets` |

Обязательность применения при работе над UI — в `AGENTS.md`, раздел «Работа над интерфейсом».

## Каталог для поиска новых скилов

[GetBindu/awesome-claude-code-and-skills](https://github.com/GetBindu/awesome-claude-code-and-skills) — подборка
(CC0) скилов, агентов и плагинов. Это справочник, а не скил: в репозиторий не копируется. Новый скил из него
добавляем только после просмотра исходников и записи в таблицу выше.

## Заметки по безопасности

- `unslop`: `scripts/wiki_sync.py` ходит в Википедию (служебный скрипт обслуживания), `refresh_status.py` запускает подпроцессы; обычные команды `cleanup`/`rewrite` их не требуют.

## Удалено по решению команды

`impeccable`, `taste-skill` — исключены из проекта.

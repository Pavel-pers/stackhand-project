# Stackhand · Материалы для реализации

Снимок на 10 декабря 2026 года. Все пути отсчитываются от каталога `docs/`. Эта страница служит локальным оглавлением. Тексты групп сохранены в исходном виде. В локальной копии плана U ссылки ведут к файлам архива.

## С чего начать

1. [Инструкция для мультиагентной системы](AGENTS.md) · [Пример задания кодеру](sample.md) · [Карта владельцев](refactor/index.md).
2. [Дизайн v0.4](design_doc.md), в первую очередь §2. [README.md](README.md) взят из корня репозитория и содержит только название проекта.
3. [Исходная декомпозиция](stackhand-decomposition.md) задаёт области ответственности и номера задач. Для выдачи работы используйте файлы фаз ниже.
4. [Решения](refactor/decisions.md), [матрица проверок](refactor/TRACE.md), [запросы между секциями](chat/requests/index.md) и [передача работы](chat/handover.md) общие для групп.

## Планы групп

| Группа и план | Фазы в порядке группы |
|---|---|
| [A · Агенты и оркестрация](plans/A/index.md) | [A-01](plans/A/A-01.md) · [A-02](plans/A/A-02.md) · [A-03](plans/A/A-03.md) · [A-04](plans/A/A-04.md) · [A-05](plans/A/A-05.md) · [A-06](plans/A/A-06.md) · [A-07](plans/A/A-07.md) |
| [H · Ручки и тулкиты](plans/H/index.md) | [H-P1](plans/H/H-P1.md) · [H-P2](plans/H/H-P2.md) · [H-P3](plans/H/H-P3.md) · [H-P4](plans/H/H-P4.md) · [H-P5](plans/H/H-P5.md) · [H-P6](plans/H/H-P6.md) · [H-P7](plans/H/H-P7.md) |
| [I · Инференс](plans/I/index.md) | [I-1-native](plans/I/I-1-native.md) · [I-2-context](plans/I/I-2-context.md) · [I-3-turn](plans/I/I-3-turn.md) · [I-4-scripted](plans/I/I-4-scripted.md) · [I-5-stand](plans/I/I-5-stand.md) · [I-6-baseline](plans/I/I-6-baseline.md) |
| [U · Интерфейс и наблюдаемость](plans/U/index.md) | [U-P1](plans/U/U-P1.md) · [U-P2](plans/U/U-P2.md) · [U-P3](plans/U/U-P3.md) · [U-P4](plans/U/U-P4.md) · [U-P5](plans/U/U-P5.md) · [U-P6](plans/U/U-P6.md) · [U-P7](plans/U/U-P7.md) |
| [E · Eval и песочницы](plans/E/index.md) | [E-F01](plans/E/E-F01.md) · [E-F02](plans/E/E-F02.md) · [E-F03](plans/E/E-F03.md) · [E-F04](plans/E/E-F04.md) · [E-F05](plans/E/E-F05.md) · [E-F06](plans/E/E-F06.md) · [E-F07](plans/E/E-F07.md) |

Всего 34 фазы. План I находится в начале страницы группы. Для H, U и E в `plans/` лежат авторские файлы Markdown, а в `sources/pages/` сохранены копии страниц пространства.

**Группа U.** [План реализации и карта 104 проверок](plans/U/index.md) охватывают задачи U01–U15. Первое задание — [U-P1. Записи серверов, журнал и публичная история](plans/U/U-P1.md).

## Документы по группам

[Стартовая страница пространства](chat/readme.md) · [Разделы групп](chat/groups.md) · [Оригинал карты владельцев](refactor/index.md)

### A · Агенты и оркестрация

[Страница группы](chat/A/index.md) · [Рабочие материалы](chat/A/materials.md)

- **Архитектура**  [arch-agents.md](refactor/arch-agents.md)
- **Контракты**  [graph-session.md](refactor/contracts/graph-session.md) · [roles-context.md](refactor/contracts/roles-context.md) · [tool-dispatch.md](refactor/contracts/tool-dispatch.md)
- **Проектирование**  [context-assembly.md](refactor/design/context-assembly.md) · [graphs.md](refactor/design/graphs.md) · [retry-loop.md](refactor/design/retry-loop.md) · [validation-feedback.md](refactor/design/validation-feedback.md)
- **Промпты**  [curator.md](refactor/design/prompts/curator.md) · [inspector.md](refactor/design/prompts/inspector.md) · [local-agent.md](refactor/design/prompts/local-agent.md) · [orchestrator.md](refactor/design/prompts/orchestrator.md)

### H · Ручки и тулкиты

[Страница группы](chat/H/index.md) · [Рабочие материалы](chat/H/materials.md)

- **Архитектура**  [arch-handles.md](refactor/arch-handles.md)
- **Контракты**  [handles.md](refactor/contracts/handles.md) · [observation-source.md](refactor/contracts/observation-source.md) · [toolkit-lifecycle.md](refactor/contracts/toolkit-lifecycle.md)
- **Проектирование**  [handle-argument-errors.md](refactor/design/handle-argument-errors.md) · [handle-implementations.md](refactor/design/handle-implementations.md) · [telegraf-profiles.md](refactor/design/telegraf-profiles.md)
- **Промпты**  [handle-descriptions.md](refactor/design/prompts/handle-descriptions.md)

### I · Инференс

[Страница группы](plans/I/index.md)

- **Архитектура**  [arch-inference.md](refactor/arch-inference.md)
- **Контракты**  [inference-client.md](refactor/contracts/inference-client.md)
- **Проектирование**  [ollama-baseline.md](refactor/design/ollama-baseline.md)

### U · Интерфейс и наблюдаемость

[Страница группы](chat/U/index.md) · [План реализации](plans/U/index.md) · [План написания документации](chat/U/documentation-plan.md)

- **Архитектура**  [arch-interface-obs.md](refactor/arch-interface-obs.md)
- **Контракты**  [journal.md](refactor/contracts/journal.md) · [server-record.md](refactor/contracts/server-record.md) · [session-api.md](refactor/contracts/session-api.md)
- **Проектирование**  [frontend-chat.md](refactor/design/frontend-chat.md) · [frontend-scenarios.md](refactor/design/frontend-scenarios.md) · [frontend-servers.md](refactor/design/frontend-servers.md) · [frontend-shell.md](refactor/design/frontend-shell.md) · [frontend-state.md](refactor/design/frontend-state.md) · [operations.md](refactor/design/operations.md) · [screens.md](refactor/design/screens.md)

#### Макеты S00–S07

[Сценарии приёмки](refactor/design/frontend-scenarios.md). Откройте нужный HTML-файл в браузере после распаковки архива.

- [Stackhand-S00-Overview.html](stackhand-mockups-v1/Stackhand-S00-Overview.html)
- [Stackhand-S01-Server.html](stackhand-mockups-v1/Stackhand-S01-Server.html)
- [Stackhand-S02-Partial.html](stackhand-mockups-v1/Stackhand-S02-Partial.html)
- [Stackhand-S03-Limit.html](stackhand-mockups-v1/Stackhand-S03-Limit.html)
- [Stackhand-S04-Backup.html](stackhand-mockups-v1/Stackhand-S04-Backup.html)
- [Stackhand-S05-Period.html](stackhand-mockups-v1/Stackhand-S05-Period.html)
- [Stackhand-S06-Cancel.html](stackhand-mockups-v1/Stackhand-S06-Cancel.html)
- [Stackhand-S07-Revision.html](stackhand-mockups-v1/Stackhand-S07-Revision.html)

### E · Eval и песочницы

[Страница группы](chat/E/index.md) · [Рабочие материалы](chat/E/materials.md)

- **Архитектура**  [arch-eval.md](refactor/arch-eval.md)
- **Контракты**  [eval-case.md](refactor/contracts/eval-case.md) · [eval-results.md](refactor/contracts/eval-results.md)
- **Проектирование**  [runner.md](refactor/design/runner.md) · [sandbox.md](refactor/design/sandbox.md) · [scoring.md](refactor/design/scoring.md)
- **Промпты**  [judge.md](refactor/design/prompts/judge.md)

#### Каталог проверок

[Полный каталог одним файлом](refactor/eval-catalog.md) · [Указатель группы E](refactor/eval-catalog/index.md) · [Описания из репозитория](sources/github/tests/README.md) · [Сценарии](sources/github/tests/SCENARIOS.md)

- [Node-isolate · Оркестратор · Выбор действия](refactor/eval-catalog/orchestrator-actions.md)
- [Node-isolate · Оркестратор · Ответы и отчёты](refactor/eval-catalog/orchestrator-reports.md)
- [Node-isolate · Локальный агент](refactor/eval-catalog/local-agent.md)
- [Node-isolate · Инспектор](refactor/eval-catalog/inspector.md)
- [Node-isolate · Куратор](refactor/eval-catalog/curator.md)
- [E2E · Рабочий запрос](refactor/eval-catalog/e2e-main.md)
- [E2E · Добавление сервера](refactor/eval-catalog/e2e-init.md)
- [System · Системное поведение](refactor/eval-catalog/system.md)
- [Набор 0.5 · Узловые проверки](refactor/eval-catalog/v05-nodes.md)
- [Набор 0.5 · Сквозные и системные проверки](refactor/eval-catalog/v05-e2e-system.md)
- [Семь многотактовых цепочек](refactor/eval-catalog/chains.md)

## Границы снимка

- Ссылки внутри оригиналов ведут в пространство и GitHub. Для чтения без сети используйте это оглавление. [Карта ссылок](SOURCES.json) содержит соответствия адресов и путей по ключу `links`. Фрагмент после `#` отделяется перед поиском.
- В [реестре вложений](ATTACHMENTS.md) указано, что доступно локально. Вспомогательные материалы из `sources/` сохраняют контекст проверок. Патчи и прототипы не применялись.
- В дизайн-документе три ссылки на полные ADR. По этим путям добавлены указатели на строки §4.6. Отдельные оригиналы ADR-013, ADR-014 и ADR-015 в источниках не найдены.

[Репозиторий на закреплённом коммите](https://github.com/Pavel-pers/stackhand-project/tree/dfce642a24a194bd2b0660eec7950277f1cf0d28) · [Пространство stackhand](https://chatgpt.com/space/page_6b171fc67e708191af9f721f706698da) · [Контрольные суммы](SHA256SUMS)

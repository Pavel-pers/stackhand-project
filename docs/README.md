# Документация Stackhand

Stackhand помогает инженеру подключить сервер и ответить на вопрос о его состоянии. Оба сценария и ожидаемые результаты описаны в §2 [дизайна v0.4](design_doc.md).

## С чего начать

| Задача | Где искать |
|---|---|
| Разобраться в поведении продукта | [Дизайн](design_doc.md) и [сценарии интерфейса](canon/design/frontend-scenarios.md) |
| Найти владельца контракта | [Карта канона](canon/README.md) с привязкой к номерам задач |
| Подготовить реализацию | [Зависимости](plans/decomposition.md#handovers), [порядок интеграции](plans/decomposition.md#order) и [планы групп](plans/README.md) |
| Выдать задание кодеру | [Порядок работы](START.md), [инструкция](AGENTS.md) и [пример задания](sample.md) |
| Проверить результат | [Каталог проверок](evaluation/README.md), [тесты](../tests/README.md) и [макеты S00–S07](mockups/README.md) |
| Проследить принятое решение | [Журнал решений](canon/decisions.md) и [матрица проверок](canon/traceability.md) |

## Группы

| Группа | Архитектура | Спецификации | План |
|---|---|---|---|
| A | [Агенты и оркестрация](canon/architecture/agents.md) | [Канон A](canon/README.md#group-a) | [Фазы A](plans/A/README.md) |
| H | [Ручки и тулкиты](canon/architecture/handles.md) | [Канон H](canon/README.md#group-h) | [Фазы H](plans/H/README.md) |
| I | [Инференс](canon/architecture/inference.md) | [Канон I](canon/README.md#group-i) | [Фазы I](plans/I/README.md) |
| U | [Интерфейс и наблюдаемость](canon/architecture/interface-observability.md) | [Канон U](canon/README.md#group-u) | [Фазы U](plans/U/README.md) |
| E | [Оценка и песочницы](canon/architecture/evaluation.md) | [Канон E](canon/README.md#group-e) | [Фазы E](plans/E/README.md) |

## Источники

[Реестр материалов](sources/README.md) отделяет исходные вложения и снимки от действующих документов. [Карта источников](SOURCES.json) связывает исходные адреса с файлами в этом дереве. Для ADR-013, ADR-014 и ADR-015 в [разделе решений](adr/) доступны указатели на строки §4.6 дизайна.

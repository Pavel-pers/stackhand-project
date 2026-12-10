# Генератор набора

Весь набор — корневой `README.md`, `inventory.jsonl`, `SCENARIOS.md`, `scenarios.json`, `_registry.jsonl`, `init/README.md`, `main/README.md` и все `readme.md` тестов — собирается этими скриптами. Тест и уточнения сводных README правятся здесь, затем набор пересобирается в новый пустой каталог; правки, внесённые прямо в сгенерированные файлы, при пересборке теряются.

Сборка (Python 3.9+, без внешних зависимостей) — **строго в новый пустой каталог**, потому что модули генератора дописывают `_registry.jsonl` и `inventory.jsonl`:

```bash
python3 tests/_generator/build.py /путь/к/новой/пустой/папке
```

Эквивалентный пошаговый запуск:

```bash
export EVAL_OUT=/путь/к/новой/пустой/папке
for m in init_nodes init_e2e main_orch main_local main_e2e system readmes; do python3 tests/_generator/$m.py; done
```

`readmes.py` запускается последним: он сортирует и финализирует `inventory.jsonl` по байтам UTF-8 `path`, проверяет уникальность путей и связей `(path, code)`, читает `_registry.jsonl`, считает состав среза `0.4.1` и собирает `README.md`, `SCENARIOS.md` и `scenarios.json`.

| Файл | Что в нём |
|---|---|
| `build.py` | точка входа чистой сборки: запрещает непустой каталог и запускает все модули по порядку |
| `common.py` | общие блоки: коды сценариев, стенды, записи о серверах, документ контекста, каталог ручек и ошибки-enum, ручки и чек-лист инспектора, форма, функция `test()`, запись `_registry.jsonl` и `inventory.jsonl` |
| `inventory_meta.py` | источник разметки 160 листов и 232 пар `(path, variant)` среза `0.4.1`: ключ варианта, раздел `design_doc.md`, предварительная порция переноса, признак включения и причина |
| `main_fix.py` | фикстуры рабочего запроса: сводки и ошибки ручек, ответы агентов |
| `init_nodes.py`, `init_e2e.py` | тесты добавления сервера: инспектор и куратор (node-isolate), e2e |
| `main_orch.py`, `main_local.py`, `main_e2e.py` | тесты рабочего запроса: оркестратор и локальный агент (node-isolate), e2e |
| `system.py` | системные тесты вне eval-сета |
| `readmes.py` | финализация `inventory.jsonl`, корневой README, README групп, `SCENARIOS.md`, `scenarios.json` |

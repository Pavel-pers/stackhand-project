# Генератор набора 0.5

Весь исполняемый набор 0.5 — `tests/<test_id>/config.yaml`, `tests/<test_id>/fixtures/*`, `tests/<test_id>/readme.md`, сводные `README.md` (`README.md`, `init/README.md`, `main/README.md`, `chain/README.md`), `inventory.jsonl` (с контрактным `test_hash` каждого листа), `migration.json`, `_registry.jsonl`, `SCENARIOS.md` и `scenarios.json` — собирается этими скриптами. Все правки вносятся только здесь, затем набор пересобирается в новый пустой каталог; ручные правки в сгенерированных файлах недопустимы.

Сборка (Python 3.9+, без внешних зависимостей) — **строго в новый пустой каталог**, чтобы исключить дублирование строк в `_registry.jsonl` и `inventory.jsonl`:

```bash
python3 tests/_generator/build.py /путь/к/новой/пустой/папке
```

Эквивалентный пошаговый запуск:

```bash
export EVAL_OUT=/путь/к/новой/пустой/папке
for m in init_nodes init_e2e main_orch main_local main_e2e system v05_nodes v05_e2e_system v05_chains v05_packages readmes; do python3 tests/_generator/$m.py; done
```

| Файл | Что в нём |
|---|---|
| `build.py` | точка входа чистой сборки: запрещает непустой каталог (игнорируя `.DS_Store`) и запускает все модули по порядку |
| `common.py` | общие блоки: коды сценариев, стенды, записи о серверах, каталог ручек (базовый 21 для обратной совместимости), функции `test()` и `test_v05()`, перенос `limits/02` и `bad-ssh/01–02` в `system`, снятие `inspector/clarify/04` |
| `inventory_meta.py` | исходная разметка 160 листов и 232 пар `(path, variant)` среза `0.4.1` для трассируемости переноса |
| `main_fix.py` | базовые фикстуры рабочего запроса |
| `init_nodes.py`, `init_e2e.py` | тесты добавления сервера (инспектор, куратор, e2e) |
| `main_orch.py`, `main_local.py`, `main_e2e.py` | тесты рабочего запроса (оркестратор, локальный агент, e2e) |
| `system.py` | исходные системные тесты вне модельных долей |
| `v05_catalog.py` | детерминированный разбор 11 глав `docs/evaluation/` и `stackhand-E02-contract-examples.json` |
| `v05_nodes.py` | 13 новых узловых листов 0.5 (23 варианта: H12, уточнения B, `memory-recover`, 6 пар отказов минимума) |
| `v05_e2e_system.py` | 9 новых сквозных и системных листов 0.5 (13 вариантов: память, `min-eventlog`, сбой установки, права, потеря доступа, потолок 100/400) |
| `v05_chains.py` | 7 многотактовых цепочек §7.4 (8 вариантов) и 15 автономных тактов `chain/turns/` |
| `v05_packages.py` | сборка `config.yaml`, `fixtures/*.json`, расчёт контрактного `test_hash` в `inventory.jsonl` и выпуск `migration.json` |
| `yaml_emit.py` | детерминированный сериализатор канонического YAML без внешних зависимостей |
| `readmes.py` | финализация `inventory.jsonl`, сводные `README.md`, `SCENARIOS.md` и `scenarios.json` |

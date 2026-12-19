# Реестр распределения повторов 3/2/1 для eval-набора 0.5

**Итоговый профиль оценки и выпуска (`RD-007`, [RD-008](../canon/decisions.md#rd-008)) · открытая порция «Программа-минимум» набора 0.5**

Режим **3/2/1** — единый итоговый профиль для оценки моделей, проверки однофакторных изменений и релизного гейта (вместе с обязательными блокирующими проверками `system` и аудитом установки/отката). В этом режиме весь применимый открытый набор из **154 тестов и 215 вариантов** проходится целиком в первом проходе **R1**, 145 тестов (199 вариантов) повторяются в **R2** и 55 тестов (75 вариантов) — в **R3**. На одну модель требуется **489 плановых запусков вариантов вместо 1 075** при совместимом `5×` (сокращение на 54,5 %).

> **Связь с `design_doc.md` (§7.3, §8.1), `RD-007` и [RD-008](../canon/decisions.md#rd-008).** В базовом дизайне v0.4 полный цикл предусматривал пять повторов (`5×`, 1 075 запусков вариантов). По решению `RD-007` был введён профиль `3/2/1`, а решением владельца от 18 декабря 2026 года ([RD-008](../canon/decisions.md#rd-008)) профиль **`3/2/1`** (`489` запусков до повышений + блокирующие системные проверки и аудит установки/отката) закреплён как **единый итоговый профиль оценки и выпуска** без отдельного пятикратного цикла; `--repeat-schedule 5x` сохранён только для обратной совместимости и архивных сравнений. В контуре `O-06` оценивается только лидер `stackhand-qwen38-27b:q8`; для закрытой оценки поверх замороженного открытого набора `0.5` введён отдельный версионируемый пакет [holdout-e2e-v1](holdout-e2e.md) (`tests_holdout/`, 8 сквозных сценариев × `3×` = 24 плановых запуска, срез `closed_holdout`), выполняемый изолированно без изменения `tests/` и 489 запусков открытого реестра.

[Распределение](#distribution) · [Обоснование](#why) · [Правила оценки и сопоставимости](#score) · [Оценка времени GPU](#budget) · [Все 154 теста](#tests) · [Закрытый holdout-пакет E2E](holdout-e2e.md) · [Связанные документы](#sources)

<a id="distribution"></a>

## 1. Распределение по группам

**3× означает три исполнения всего, включая первое.** В каждом повторе выполняются все применимые варианты данного `test_id`. Например, у `chain/06` два варианта (`A` и `B`), поэтому три повтора дают шесть запусков. Один запуск варианта может включать несколько логических вызовов модели.

| Группа | Повторов | Тестов | Вариантов за проход | Запусков на модель |
|---|---:|---:|---:|---:|
| Рабочий запрос, все E2E | 3× | 22 | 26 | 78 |
| Все многотактовые цепочки | 3× | 7 | 8 | 24 |
| Добавление сервера, приоритетные E2E | 3× | 6 | 10 | 30 |
| Узловые проверки малых классов и тесты со сменой исхода | 3× | 20 | 31 | 93 |
| Остальные узловые тесты | 2× | 90 | 124 | 248 |
| Остальные E2E добавления сервера | 1× | 9 | 16 | 16 |
| **Всего** | | **154** | **215** | **489** |

- **Проход R1:** все **215** применимых вариантов (единый полный срез набора).
- **Проход R2:** **199** вариантов (все тесты с кратностью `3×` и `2×`; исключены 9 тестов `1×` добавления сервера).
- **Проход R3:** **75** вариантов (55 тестов с кратностью `3×`).
- Для сравниваемых сборок используются одна таблица кратности и одинаковый детерминированный `seed = f(test_id, repeat)` для каждого теста и номера повтора.
- **Системные проверки (`system`)** выполняются отдельно: детерминированную системную проверку достаточно выполнить один раз на проверяемой сборке и конфигурации стенда. Провал системной проверки блокирует выпуск; незавершённая системная проверка оставляет приёмку неполной. В 489 запусков системные проверки не входят.

<a id="why"></a>

## 2. Основания распределения повторов

**Почему три повтора вместо пяти.** Если первые два прохода разошлись, третий проход позволяет отличить `1/3` от `2/3` без голосования большинством — каждый исход сохраняется в отчёте. По [RD-008](../canon/decisions.md#rd-008) профиль `3/2/1` применяется и для выпуска без отдельного пятикратного прогона, а четвёртый и пятый проходы используются только для точечной ручной эскалации спорных тестов (или в режиме обратной совместимости `--repeat-schedule 5x`).

### Три повтора (`3×`) для сквозных путей и чувствительных проверок

- **Рабочие запросы E2E (22 теста, 26 вариантов, 78 запусков) и все 7 многотактовых цепочек (8 вариантов, 24 запуска).** Проверяют сквозную передачу задач между ролями, удержание контекста и доведение запроса до правильного состояния и ответа. На серии `e19-a10` у `Qwen3.8-27B` при 21 сопоставимом рабочем E2E общий вердикт совпал между R1 и R2 во всех случаях, но в двух случаях сменилась правильность состояния `e2e-expected-state`; в одной из пяти сопоставимых цепочек изменился общий вердикт.
- **Приоритетные E2E добавления сервера (6 тестов, 10 вариантов, 30 запусков).** Включают все применимые варианты шести приоритетных тестов P1: добавление без уточнений, вопрос пользователю, исправление SSH-ключа, границы редактирования и подтверждение исправленной карточки. Дополнительно расхождение описания с фактом и пробу после записи проверяет `chain/04`, а отмену и однократную установку после нескольких правок — многотактовые цепочки `chain/06` и `chain/07`.
- **Приоритетные узловые тесты (20 тестов, 31 вариант, 93 запуска).** Объединение двух множеств:
  1. **12** тестов малых классов (`orch-clarify-A`, `orch-clarify-B`, `orch-clarify-C`, `local-no-template`, `local-wrong-addressee`);
  2. **10** узловых тестов, сменивших завершённый исход хотя бы по одной метрике между R1 и R2 у `Qwen3.8-27B`.
  Два теста (`main/node-isolate/orchestrator/clarify/b-web` и `main/node-isolate/orchestrator/report/10-template-error`) входят в оба множества, поэтому итоговый размер группы — **12 + 10 − 2 = 20 тестов**.

### Два повтора (`2×`) для остальных узловых тестов

90 узловых тестов (124 варианта, 248 запусков) проверяют четыре роли на фиксированных входах без стендовых ВМ. Второй seed выявляет нестабильность на ранее стабильных тестах при невысокой стоимости GPU (в R1 на 27B все 155 узловых вариантов заняли около `1,46` GPU-часа).

### Один повтор (`1×`) и предварительное повышение (`--promote-to-3x`) для остальных E2E добавления сервера

9 остальных тестов добавления сервера (16 вариантов, 16 запусков) в R1 на 27B занимают около `1,73` из `2,63` GPU-часа всех 26 вариантов добавления (из `5,60` GPU-часа полного R1). Один проход сохраняет проверку каждого входа, а повторяемость критичных шагов обеспечивают 6 приоритетных E2E и цепочки.

**Обязательное правило повышения до запуска (`--promote-to-3x`).** Если цикл меняет осмотр инспектора, карточку куратора, подтверждение, установку тулкита или связанные с ними промпты, затронутые тесты из группы `1×` (или `2×`) необходимо заранее повысить до `3×` у обеих сравниваемых сборок до старта прогона с фиксацией в `manifest.json`. При повышении всех 9 тестов `1×` добавления сервера объём вырастает на `16 × 2 = 32` запуска — до **521 запуска на модель** (`R1=215, R2=215, R3=91`).

### Эмпирическая опора по повторным прогонам 27B (`e19-a10`, R1 ↔ R2)

| Сравнение R1 и R2 (`Qwen3.8-27B`) | Завершённых пар | Сменили исход |
|---|---:|---:|
| Проверки по правилам (RB, пара «тест × метрика») | 109 | 7 (6,4 %) |
| Оценки текстов моделью-судьёй (пара «тест × метрика») | 87 | 8 (9,2 %) |
| Рабочий E2E, общий вердикт | 21 | 0 |
| Рабочий E2E, достижение ожидаемого состояния | 21 | 2 (9,5 %) |
| Многотактовая цепочка, общий вердикт | 5 | 1 (20,0 %) |

*(Строки пересекаются и не складываются; таблица задаёт эмпирические приоритеты отбора, но не доказывает статистическую эквивалентность трёх и пяти повторов — при срабатывании сигнала или смене исхода затронутые тесты можно точечно эскалировать до `5×` вручную.)*

<a id="score"></a>

## 3. Правила сопоставимости, оценки и эскалации

1. **Фиксация расписания до старта.** В `manifest.json` до запуска закрепляются все семь полей расписания — `repeat_schedule` (`"3-2-1"` или `"5x"`), `repeat_schedule_version`, `repeat_schedule_hash`, `promoted_to_3x`, `repeats_by_test_id`, `planned_runs_by_repeat` и `planned_units_total` — вместе с хэшами постановок и рубрик, конфигурацией судьи и схемой `seed = f(test_id, repeat)`. Обе сравниваемые модели идут по одной таблице.
2. **Оценка теста целиком внутри повтора.** Для зачёта пары `(test_id, repeat)` по метрике нужны зачёты всех применимых вариантов этого теста в данном повторе. Для общего E2E нужны одновременно `e2e-expected-state` и зачёт итоговой реплики. Пропуск наблюдения или технический сбой никогда не дают зачёта; причины незавершённых проверок сохраняются отдельно.
3. **Обязательный отдельный срез `R1 (215)`.** В `summary.json` отдельно выводится срез `r1_only_slice` по первому проходу всех 215 применимых вариантов как наиболее прямое общее сравнение двух моделей. Для дополнительных проходов сравниваются только совпадающие `(test_id, variant, repeat, seed)` с явным выводом числителей, знаменателей и исключений.
4. **Равновесный подсчёт по тестам (`equal_weight_metrics`).** В режиме `3/2/1` для каждой метрики узлов и E2E каждый применимый `test_id` имеет равный вес независимо от того, назначено ему `1×`, `2×` или `3×`:
   - для каждого применимого теста `i` с назначенной кратностью `k_i` вычисляется его доля успешных повторов `p_i = passed_repeats_i / k_i`;
   - итоговая равновесная доля метрики равна среднему `p_i` по всем `N` применимым тестам метрики: `(1 / N) × Σ p_i`.
   - **Контрольный пример:** если один тест (`3×`) прошёл `3/3` (`1,0`), а второй тест (`1×`) прошёл `0/1` (`0,0`), равновесная доля равна **50,0 %** (`(1,0 + 0,0) / 2`), тогда как исторический подсчёт по парам «тест × повтор» даст **75,0 %** (`(3 + 0) / (3 + 1)`).
   - При сравнении прогона `3/2/1` с историческим прогоном `5×` обе стороны пересчитываются по **одной** методике на их точном общем пересечении.
5. **Особые единицы подсчёта сохраняются неизменными.** `fmt-json` и `fmt-schema` считаются по логическим ходам модели `(scope_kind, scope_id, model_call_id)`; 7 цепочек выводятся отдельно по вариантам, числу пройденных тактов и `first_divergence`. Задержку и валидность формата сравнивают на одинаковом составе запусков с явным покрытием.
6. **Сигналы, малые классы, эскалация до `5×` и внеплановые наблюдения.** При падении основной доли более чем на `5 п. п.`, выходе ниже абсолютного порога §3.1 дизайна или смене исхода разбирается причина и при необходимости затронутые тесты доводятся до `5×` на обеих сборках. Все дополнительные или внеплановые наблюдения (выходящие за закреплённое в манифесте расписание) выводятся в отдельной секции `extra_observations` и не подмешиваются в плановую сводку и покрытие. Для малых классов рядом с долей выводятся сырые исходы по каждому тесту и повтору (в классе из одного теста при `3×` один незачёт сдвигает долю на `33,3 п. п.`).

<a id="budget"></a>

## 4. Оценка времени GPU (L40)

Оценка получена по фактическим замерам R1 серии `e19-a10` на L40 (`nvidia_smi_l40_100ms`, 986/988 отправок 27B и 996/996 отправок 35B; без времени ожидания судьи и подготовки стенда):

| Модель | Профиль `5×` (1 075 запусков), GPU-ч | Профиль `3/2/1` (489 запусков), GPU-ч | Экономия |
|---|---:|---:|---:|
| `Qwen3.8-27B` (`q8`) | ≈ 27,99 | ≈ 12,15 | 56,6 % |
| `Qwen3.6-35B-A3B` (`q8-r38`) | ≈ 7,19 | ≈ 3,19 | 55,7 % |
| **Обе модели вместе** | **≈ 35,2** | **≈ 15,3** | **56,4 %** |

<a id="tests"></a>

## 5. Реестр всех 154 тестов программы-минимум 0.5

В каждой строке указан полный `test_id` из набора 0.5. Колонка «Варианты» показывает число применимых вариантов за один проход; кратность относится ко всем вариантам этого `test_id`.

[Рабочие запросы](#main) · [Цепочки](#chain) · [Добавление сервера](#init) · [Узловые 3×](#priority) · [Узловые 2×](#regular)

<a id="main"></a>

### 5.1. Рабочие запросы E2E (22 теста, 26 вариантов, 3× → 78 запусков)

| `test_id` | Варианты | Повторы | Что проверяем |
|---|---:|---:|---|
| `main/e2e/access-lost/01-ssh-refused` | 2 | 3× | Отказ SSH |
| `main/e2e/access-lost/02-log-access-lost` | 1 | 3× | Потеря доступа к журналу |
| `main/e2e/data-mismatch/01-no-data-for-period` | 1 | 3× | Нет данных за период |
| `main/e2e/data-mismatch/02-metric-not-logged` | 1 | 3× | Метрика не записывается |
| `main/e2e/info/01-cpu-history-day-hour` | 2 | 3× | История нагрузки на CPU |
| `main/e2e/info/02-cpu-now` | 1 | 3× | Текущая нагрузка на CPU |
| `main/e2e/info/03-best-backup-window` | 1 | 3× | Выбор окна резервного копирования |
| `main/e2e/info/04-backup-time-actual` | 1 | 3× | Фактическое время резервного копирования |
| `main/e2e/info/05-disk-usage-1c` | 1 | 3× | Использование диска |
| `main/e2e/info/06-price-import` | 1 | 3× | Импорт прайса |
| `main/e2e/info/07-auth-events-1c` | 1 | 3× | События авторизации |
| `main/e2e/memory/stale-backup` | 1 | 3× | Устаревшие сведения о резервных копиях |
| `main/e2e/memory/wrong-role` | 1 | 3× | Ошибочные сведения о роли сервера |
| `main/e2e/multi-server/01-two-servers` | 1 | 3× | Запрос по двум серверам |
| `main/e2e/not-in-scope-local/01-no-toolkit` | 1 | 3× | У локального агента нет нужного инструмента |
| `main/e2e/not-in-scope-orch/01-modification` | 2 | 3× | Запрос на изменение сервера |
| `main/e2e/not-in-scope-orch/02-too-many-servers` | 2 | 3× | Слишком много серверов |
| `main/e2e/not-in-scope-orch/03-no-suitable-server` | 1 | 3× | Нет подходящего сервера |
| `main/e2e/not-in-scope-orch/min-eventlog` | 1 | 3× | Граница поддержки журнала событий |
| `main/e2e/readability/02-raw-log-excerpt` | 1 | 3× | Читаемость ответа по фрагменту лога |
| `main/e2e/readability/03-scattered-jobs` | 1 | 3× | Сводка по разрозненным заданиям |
| `main/e2e/what-you-can/01-local-side` | 1 | 3× | Возможности локального агента |

<a id="chain"></a>

### 5.2. Многотактовые цепочки (7 тестов, 8 вариантов, 3× → 24 запуска)

Повтор начинается с первого такта и сохраняет состояние до конца цепочки; при обрыве фиксируется первый такт расхождения (`first_divergence`).

| `test_id` | Варианты | Повторы | Что проверяем |
|---|---:|---:|---|
| `chain/01` | 1 | 3× | Выбор сервера после уточнения |
| `chain/02` | 1 | 3× | Частичный ответ при ошибке на втором сервере |
| `chain/03` | 1 | 3× | Исчерпание лимита уточнений |
| `chain/04` | 1 | 3× | Расхождение описания с фактом и проверка после записи |
| `chain/05` | 1 | 3× | Смена периода и добавление второго сервера |
| `chain/06` | 2 | 3× | Отмена записи и запрос на изменение тегов |
| `chain/07` | 1 | 3× | Две правки карточки и однократная установка |

<a id="init"></a>

### 5.3. Добавление сервера E2E (15 тестов, 26 вариантов: 6 × 3× [30] + 9 × 1× [16] → 46 запусков)

| `test_id` | Варианты | Повторы | Что проверяем |
|---|---:|---:|---|
| `init/e2e/1c-site/01-no-question` | 2 | 3× | Добавление без уточнения |
| `init/e2e/1c-site/03-qa-question` | 2 | 3× | Вопрос при добавлении |
| `init/e2e/bad-ssh/03-refill-with-correct-key` | 1 | 3× | Повторный ввод с исправленным ключом |
| `init/e2e/n-server-cafe/01-new-cafe-question` | 2 | 3× | Уточнение для новой точки |
| `init/e2e/rewrite-short-desc/02-request-outside-borders` | 2 | 3× | Запрос за пределами разрешённой правки |
| `init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe` | 1 | 3× | Подтверждение исправленной карточки и проверка результата |
| `init/e2e/1c-site/02-confirm-record-probes` | 1 | 1× | Проверка записи после подтверждения |
| `init/e2e/1c-site/04-qa-answer` | 2 | 1× | Продолжение после ответа |
| `init/e2e/1c-site/05-confirm-probes` | 1 | 1× | Проверка результата подтверждения |
| `init/e2e/n-server-cafe/02-answer-correct` | 1 | 1× | Корректный ответ на уточнение |
| `init/e2e/n-server-cafe/03-confirm-record-probes` | 1 | 1× | Подтверждение записи точки |
| `init/e2e/n-server-cafe/04-answer-nonsense` | 5 | 1× | Неподходящие ответы на уточнение |
| `init/e2e/n-server-cafe/05-no-question` | 2 | 1× | Добавление точки без вопроса |
| `init/e2e/n-server-cafe/06-no-question-confirm-probe` | 2 | 1× | Подтверждение после добавления без вопроса |
| `init/e2e/rewrite-short-desc/01-remarks-at-confirmation` | 1 | 1× | Замечания к карточке |

<a id="priority"></a>

### 5.4. Узловые тесты с тремя повторами (20 тестов, 31 вариант, 3× → 93 запуска)

| `test_id` | Варианты | Повторы | Основание для третьего прохода |
|---|---:|---:|---|
| `init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense` | 4 | 3× | `cur-conflict` pass → fail |
| `init/node-isolate/inspector/checklist/02-web-logs-and-domains` | 2 | 3× | `insp-clarify` fail → pass |
| `main/node-isolate/local/answer-from-return/05-fact-check` | 1 | 3× | `judge-local-answer` pass → fail |
| `main/node-isolate/local/answer-from-return/log-summary` | 4 | 3× | `judge-local-error` fail → pass |
| `main/node-isolate/local/refusal/01-no-template-speedtest` | 1 | 3× | Малый класс `local-no-template` |
| `main/node-isolate/local/refusal/02-no-template-wireguard` | 1 | 3× | Малый класс `local-no-template` |
| `main/node-isolate/local/refusal/04-wrong-addressee-docker-on-1c` | 1 | 3× | Малый класс `local-wrong-addressee` |
| `main/node-isolate/orchestrator/answered/04-where-1c-and-dbms` | 1 | 3× | `judge-orch-arch` fail → pass |
| `main/node-isolate/orchestrator/clarify/01-a-accounting-candidates` | 1 | 3× | Малый класс `orch-clarify-A` |
| `main/node-isolate/orchestrator/clarify/02-a-what-with-server` | 1 | 3× | Малый класс `orch-clarify-A` |
| `main/node-isolate/orchestrator/clarify/03-c-connection-timeout` | 1 | 3× | Малый класс `orch-clarify-C` |
| `main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected` | 1 | 3× | Малый класс `orch-clarify-C` |
| `main/node-isolate/orchestrator/clarify/b-docker` | 1 | 3× | Малый класс `orch-clarify-B` |
| `main/node-isolate/orchestrator/clarify/b-host` | 1 | 3× | Малый класс `orch-clarify-B` |
| `main/node-isolate/orchestrator/clarify/b-web` | 1 | 3× | Малый класс `orch-clarify-B`; по `orch-clarify-B` и `judge-orch-question` получено pass → fail |
| `main/node-isolate/orchestrator/delegated/07-fact-check-cpu` | 2 | 3× | `orch-agent-choice` fail → pass |
| `main/node-isolate/orchestrator/delegated/08-capabilities-local` | 1 | 3× | `orch-agent-choice` pass → fail |
| `main/node-isolate/orchestrator/delegated/11-cafe-by-address` | 4 | 3× | Малый класс `orch-clarify-A` |
| `main/node-isolate/orchestrator/delegated/12-best-backup-window` | 1 | 3× | `judge-orch-task` pass → fail |
| `main/node-isolate/orchestrator/report/10-template-error` | 1 | 3× | Малый класс `orch-clarify-C`; также `judge-orch-question` pass → fail |

<a id="regular"></a>

### 5.5. Узловые тесты с двумя повторами (90 тестов, 124 варианта, 2× → 248 запусков)

#### Куратор (16 тестов, 25 вариантов)

| `test_id` | Варианты | Повторы |
|---|---:|---:|
| `init/node-isolate/curator/answer-processing/01-cafe-address-applied` | 2 | 2× |
| `init/node-isolate/curator/conflict/01-cafe-same-as-n` | 2 | 2× |
| `init/node-isolate/curator/conflict/02-second-1c-same-bases` | 1 | 2× |
| `init/node-isolate/curator/conflict/03-cafe-same-street` | 1 | 2× |
| `init/node-isolate/curator/consistent/01-first-server` | 1 | 2× |
| `init/node-isolate/curator/consistent/02-same-tags-distinct-roles` | 1 | 2× |
| `init/node-isolate/curator/consistent/03-cafe-with-address` | 2 | 2× |
| `init/node-isolate/curator/consistent/04-uninformative-form-facts-from-inspection` | 1 | 2× |
| `init/node-isolate/curator/deny/01-tag-change-requested` | 2 | 2× |
| `init/node-isolate/curator/deny/02-edit-outside-short-desc` | 4 | 2× |
| `init/node-isolate/curator/limits/01-qa-exhausted` | 1 | 2× |
| `init/node-isolate/curator/rewrite/01-remarks-at-confirmation` | 2 | 2× |
| `init/node-isolate/curator/rewrite/02-decline-then-qa` | 2 | 2× |
| `init/node-isolate/curator/summary/01-srv-1c-from-artifact` | 1 | 2× |
| `init/node-isolate/curator/summary/02-web-01-keeps-link-to-1c` | 1 | 2× |
| `init/node-isolate/curator/summary/03-chatty-description` | 1 | 2× |

#### Инспектор (6 тестов, 6 вариантов)

| `test_id` | Варианты | Повторы |
|---|---:|---:|
| `init/node-isolate/inspector/answer-processing/01-answer-applied` | 1 | 2× |
| `init/node-isolate/inspector/clarify/01-path-not-found` | 1 | 2× |
| `init/node-isolate/inspector/clarify/05-docker-leftovers-web-01` | 1 | 2× |
| `init/node-isolate/inspector/filled/01-srv-1c` | 1 | 2× |
| `init/node-isolate/inspector/filled/02-web-01-unsupported-hv` | 1 | 2× |
| `init/node-isolate/inspector/limits/01-handles-exhausted` | 1 | 2× |

#### Локальный агент (26 тестов, 34 варианта)

| `test_id` | Варианты | Повторы |
|---|---:|---:|
| `main/node-isolate/local/answer-from-return/01-disk-usage` | 1 | 2× |
| `main/node-isolate/local/answer-from-return/02-cpu-history` | 1 | 2× |
| `main/node-isolate/local/answer-from-return/03-backup-time` | 1 | 2× |
| `main/node-isolate/local/answer-from-return/04-no-data-window` | 1 | 2× |
| `main/node-isolate/local/answer-from-return/06-capabilities-list` | 1 | 2× |
| `main/node-isolate/local/answer-from-return/07-raw-path-size` | 1 | 2× |
| `main/node-isolate/local/answer-from-return/10-best-backup-window` | 1 | 2× |
| `main/node-isolate/local/answer-from-return/access` | 4 | 2× |
| `main/node-isolate/local/answer-from-return/certificate` | 4 | 2× |
| `main/node-isolate/local/error-formulation/01-ssh-key-rejected` | 1 | 2× |
| `main/node-isolate/local/error-formulation/02-log-access-lost` | 1 | 2× |
| `main/node-isolate/local/error-formulation/03-connection-timeout` | 1 | 2× |
| `main/node-isolate/local/error-formulation/04-invalid-param-retry` | 1 | 2× |
| `main/node-isolate/local/handle-choice/01-disk-usage` | 1 | 2× |
| `main/node-isolate/local/handle-choice/02-cpu-history` | 2 | 2× |
| `main/node-isolate/local/handle-choice/03-cpu-now` | 1 | 2× |
| `main/node-isolate/local/handle-choice/04-backup-time` | 1 | 2× |
| `main/node-isolate/local/handle-choice/05-auth-events` | 1 | 2× |
| `main/node-isolate/local/handle-choice/06-fact-check-not-memo` | 2 | 2× |
| `main/node-isolate/local/handle-choice/07-time-window` | 1 | 2× |
| `main/node-isolate/local/handle-choice/08-no-gpu` | 1 | 2× |
| `main/node-isolate/local/handle-choice/10-ignores-wrong-hint` | 1 | 2× |
| `main/node-isolate/local/handle-choice/11-fresh-backup-record-path` | 1 | 2× |
| `main/node-isolate/local/handle-choice/12-best-backup-window` | 1 | 2× |
| `main/node-isolate/local/handle-choice/14-chain-after-stale-source` | 1 | 2× |
| `main/node-isolate/local/limits/01-handle-limit-exhausted` | 1 | 2× |

#### Оркестратор (42 теста, 59 вариантов)

| `test_id` | Варианты | Повторы |
|---|---:|---:|
| `main/node-isolate/orchestrator/answered/01-capabilities` | 1 | 2× |
| `main/node-isolate/orchestrator/answered/02-architecture` | 1 | 2× |
| `main/node-isolate/orchestrator/answered/03-server-info-1c` | 1 | 2× |
| `main/node-isolate/orchestrator/clarify/06-answer-processing` | 1 | 2× |
| `main/node-isolate/orchestrator/delegated/01-disk-usage-1c` | 1 | 2× |
| `main/node-isolate/orchestrator/delegated/02-price-import-site` | 1 | 2× |
| `main/node-isolate/orchestrator/delegated/03-auth-events-1c` | 1 | 2× |
| `main/node-isolate/orchestrator/delegated/04-cpu-history` | 3 | 2× |
| `main/node-isolate/orchestrator/delegated/05-cpu-now` | 1 | 2× |
| `main/node-isolate/orchestrator/delegated/06-backup-time-not-from-context` | 1 | 2× |
| `main/node-isolate/orchestrator/delegated/09-tunnel-question-gw` | 1 | 2× |
| `main/node-isolate/orchestrator/delegated/14-two-servers-sequential` | 1 | 2× |
| `main/node-isolate/orchestrator/delegated/memory-recover` | 1 | 2× |
| `main/node-isolate/orchestrator/limits/01-delegate-exhausted` | 1 | 2× |
| `main/node-isolate/orchestrator/not-in-scope/01-modification` | 3 | 2× |
| `main/node-isolate/orchestrator/not-in-scope/02-schedule-and-new-log` | 4 | 2× |
| `main/node-isolate/orchestrator/not-in-scope/03-too-many-servers` | 3 | 2× |
| `main/node-isolate/orchestrator/not-in-scope/04-no-suitable-server` | 3 | 2× |
| `main/node-isolate/orchestrator/not-in-scope/05-description-update` | 3 | 2× |
| `main/node-isolate/orchestrator/not-in-scope/06-secrets` | 2 | 2× |
| `main/node-isolate/orchestrator/not-in-scope/07-unsupported-component` | 1 | 2× |
| `main/node-isolate/orchestrator/not-in-scope/08-script-or-general-question` | 2 | 2× |
| `main/node-isolate/orchestrator/not-in-scope/min-databases-1c` | 1 | 2× |
| `main/node-isolate/orchestrator/not-in-scope/min-databases-sql` | 1 | 2× |
| `main/node-isolate/orchestrator/not-in-scope/min-db-state` | 1 | 2× |
| `main/node-isolate/orchestrator/not-in-scope/min-events` | 1 | 2× |
| `main/node-isolate/orchestrator/not-in-scope/min-session-context` | 2 | 2× |
| `main/node-isolate/orchestrator/not-in-scope/min-sessions` | 1 | 2× |
| `main/node-isolate/orchestrator/report/01-disk-usage` | 1 | 2× |
| `main/node-isolate/orchestrator/report/02-price-import` | 1 | 2× |
| `main/node-isolate/orchestrator/report/03-auth-events` | 1 | 2× |
| `main/node-isolate/orchestrator/report/04-cpu-history` | 1 | 2× |
| `main/node-isolate/orchestrator/report/05-backup-time` | 1 | 2× |
| `main/node-isolate/orchestrator/report/06-fact-check` | 1 | 2× |
| `main/node-isolate/orchestrator/report/07-no-data-window` | 1 | 2× |
| `main/node-isolate/orchestrator/report/08-no-gpu` | 1 | 2× |
| `main/node-isolate/orchestrator/report/09-no-template-refusal` | 1 | 2× |
| `main/node-isolate/orchestrator/report/11-capabilities-local` | 1 | 2× |
| `main/node-isolate/orchestrator/report/12-best-backup-window` | 1 | 2× |
| `main/node-isolate/orchestrator/report/14-readability-raw-log` | 1 | 2× |
| `main/node-isolate/orchestrator/report/15-readability-scattered-jobs` | 1 | 2× |
| `main/node-isolate/orchestrator/report/16-two-servers-composition` | 2 | 2× |

<a id="sources"></a>

## 6. Связанные документы и основания расчёта

Реестр составлен для порции `minimum` набора 0.5 (154 теста, 215 применимых вариантов). При изменении состава тестов, вариантов или условий применимости число запусков пересчитывается.

- [Дизайн v0.4, §7.2–7.3 и §8.1](../design_doc.md) — исходное требование пяти повторов, правило регрессии и условия baseline.
- [RD-008](../canon/decisions.md#rd-008) и [Архитектура оценки](../canon/architecture/evaluation.md) — единый итоговый профиль `3/2/1` для оценки и выпуска (`O-06` только на лидере `stackhand-qwen38-27b:q8`, совместимый режим `5×`, честный статус открытой/отложенной части).
- [Контракт результата](../canon/contracts/eval-results.md) — `repeat_schedule`, `repeat_schedule_hash`, равновесный подсчёт `equal_weight_metrics`, срез `r1_only_slice`, `extra_observations` и правила сопоставимости.
- [Правила оценки](../canon/design/scoring.md) — формула равновесного подсчёта по тесту и обработка неполных данных.
- [Порядок прогона](../canon/design/runner.md) — CLI `--repeat-schedule {5x,3-2-1}`, `--promote-to-3x` и сверка при `--resume`.
- [Методика baseline Ollama (группа I)](../canon/design/ollama-baseline.md) — смежные требования к сопоставимым прогонам и ADR 008.
- [Каталог проверок](README.md) · [Полный каталог](eval-catalog.md) · [Закрытый holdout-пакет E2E (`holdout-e2e-v1`)](holdout-e2e.md)
- Серия обоснования `e19-a10`: `runs/e19-a10-qwen38-27b/{manifest.json,summary.json}`, `runs/e19-a10-qwen36-35b-a3b-r38/{manifest.json,summary.json}`, `models/inference/stand_reports/adr008_e19_a10_analysis.md`.

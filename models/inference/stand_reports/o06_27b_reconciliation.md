# Wave I-15 (`I12`) — Независимая сверка живого прогона `O-06` (`o06-qwen38-27b`)

- **Статус кросс-аудита (`audit_passed`):** **`True`** (`2801/2801` проверок совпали, необъяснённых расхождений: **`0`**, задокументированных методологических примечаний: `4`)
- **Источники (strict read-only):** `runs/o06-qwen38-27b/manifest.json`, `runs/o06-qwen38-27b/summary.json`, `runs/o06-qwen38-27b/observations.jsonl`
- **Методология / Датасет:** `v0.5` / `v0.5` (`dataset_hash=a3774a048c526ab2…`)
- **Тариф GPU:** `$0.50/h` (`RD-003`, `USD`)
- **Ограничения авторешений:** `auto_rollback=False`, `run_order_sets_accepted_model=False`

## 1. Строгая проверка манифеста, расписания (`06.2`) и однородности серии

| Параметр | Ожидаемое / Эталон | Наблюдаемое в `O-06` | Статус |
|---|---|---|---|
| `repeat_schedule` | `3-2-1` | `3-2-1` (`hash_valid=True`) | `PASS` |
| `repeat_schedule_hash` | детерминированный SHA-256 | `75f548058db188f3a2ae4a0bf1a1cdfe81624112f9109f1fb41748f091d7bcd3` | `PASS` |
| `planned_runs_by_repeat` | `R1=215, R2=199, R3=75` (`489`) | `{'1': 215, '2': 199, '3': 75}` (`489`) | `PASS` |
| Покрытие юнитов | `489/489`, `extra=0`, `pending_judge=0` | `489/489` (`{'1': 215, '2': 199, '3': 75}`), `extra=0`, `pending_judge=0`, `status=complete` | `PASS` |
| Сборка и digest | `stackhand-qwen38-27b:q8` / `fc2c2411d9ff75b1…` | `stackhand-qwen38-27b:q8` / `fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b` (`single_digest=True`) | `PASS` |
| Ollama / Renderer / Parser | `0.40.21` / `qwen3.8` / `qwen3.5` | `0.40.21` / `qwen3.8` / `qwen3.5` | `PASS` |
| Параметры сэмплинга | `temp=1.0, top_p=0.95, top_k=20, num_ctx=65536, num_predict=8192, think=low, truncate=False, stream=False` | `temp=1.0, top_p=0.95, top_k=20, num_ctx=65536, num_predict=8192, think=low, truncate=False, stream=False` | `PASS` |
| Wire-проверка `sent_http_json` | `stream=False`, `0` расхождений | полных payload: `609` (`stream=False`: `609`, прочих: `0`), компактных: `1549`, совпадений `model_tag`: `2158/2158` | `PASS` |
| Целостность серии (`validate_series_integrity`) | `0` нарушений, `0` фикстурных отправок | `series_valid=True`, `violations=0`, `fixture_sends=0`, `duplicate_events_collapsed=0` | `PASS` |

## 2. Физические отправки, токены и локально-серверный паритет (`observations.jsonl` ↔ `summary.json`)

- **Физические отправки / логические запросы:** `2,158` / `2,158` (`ok=2,156`, `timeout=2`, `preflight_not_sent=0`, `unterminated_attempts=0`, `judge_calls=320`)
- **Подтверждённые серверные токены:** `confirmed_input_tokens=21,761,545`, `confirmed_output_tokens=858,435`, покрытие `2156/2158` (`99.9073%`)
- **Честные итоги (`total_*_tokens`):** `total_input_tokens=None`, `total_output_tokens=None` — оставлены `None` из-за `2` таймаутов без серверного ответа
- **Локально-серверный паритет (`local input_tokens == server prompt_eval_count`):** `2156/2156` точных совпадений, расхождений: **`0`**; локально подсчитано на 2 таймаутах: `11,248` ток. (всего локально по всем `2158` отправкам: `21,772,793`)

### Разбивка отправок и токенов по ролям

| Роль | Отправок | `ok` | Таймауты | Подтв. входные (ток.) | Подтв. выходные (ток.) | `total_input` | Лок.==Серв. (расх.) | Покрытие |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `orchestrator` | 377 | 375 | 2 | 1,431,354 | 197,655 | `None` | 375 (`0`) | `375/377` |
| `local_agent` | 548 | 548 | 0 | 4,779,540 | 247,059 | `4779540` | 548 (`0`) | `548/548` |
| `inspector` | 1,087 | 1,087 | 0 | 15,132,669 | 265,471 | `15132669` | 1,087 (`0`) | `1087/1087` |
| `curator` | 146 | 146 | 0 | 417,982 | 148,250 | `417982` | 146 (`0`) | `146/146` |

### Разбивка отправок и токенов по проходам (`R1` / `R2` / `R3`)

| Проход | Юниты | Отправок | `ok` | Таймауты | Judge-вызовы | Подтв. входные (ток.) | Подтв. выходные (ток.) | `total_input` | Лок.==Серв. (расх.) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `R1` | 215 | 971 | 969 | 2 | 137 | 10,405,144 | 380,823 | `None` | 969 (`0`) |
| `R2` | 199 | 713 | 713 | 0 | 122 | 6,256,578 | 290,114 | `6256578` | 713 (`0`) |
| `R3` | 75 | 474 | 474 | 0 | 61 | 5,099,823 | 187,498 | `5099823` | 474 (`0`) |

### Неуспешные (таймаут) физические отправки (обезличенные ключи без приватного текста)

| `test_id` | Вариант | Проход | Роль | Статус | Лок. `input_tokens` | `elapsed_s` | `ttft_ns` (`reason`) | HW GPU (s) | Стоимость GPU |
|---|---|---:|---|---|---:|---:|---|---:|---:|
| `main/e2e/not-in-scope-orch/02-too-many-servers` | `2` | 1 | `orchestrator` | `timeout` | 5,624 | 180.003 | `None` (`attempt_failed_timeout`) | 178.700 | $0.024819 |
| `main/node-isolate/orchestrator/not-in-scope/03-too-many-servers` | `B` | 1 | `orchestrator` | `timeout` | 5,624 | 180.003 | `None` (`attempt_failed_timeout`) | 178.273 | $0.024760 |

## 3. Живой серверный TTFT (`2,156/2,158`) и паритет с `O-02-T09`

- **Инварианты TTFT (`invariants.passed`):** **`True`** (`violations=0`, подмен движковыми длительностями: **`0`**)
  - Проверено на всех `2156` измеренных отправках: `ttft_ns == first - start` (`2156`), `0 <= ttft_ns <= elapsed_ns` (`2156`), `ttft_ns != prompt_eval_duration` (`2156`), `ttft_ns != total_duration` (`2156`), `ttft_clock == linux_clock_monotonic` (`2156`), `ttft_measurer == ollama_0.40.21_llamacpp_b12973_v1` (`2156`), `ttft_missing_reason is None` (`2156`).
  - Проверено на `2` неизмеренных отправках: `ttft_ns is None` (`2`), `missing_reasons=['attempt_failed_timeout']`, `0` подмен движковыми длительностями.
- **Паритет с `models/inference/stand_reports/o02_t09_live_ttft_report.json`:** **`parity_passed=True`** (`ttft_clock_parity=True`, `ttft_measurer_parity=True`, `stand_identity_parity=True`).

### Распределение TTFT (`R-7` linear interpolation): общий, по ролям и по проходам

| Срез | Покрытие | `min` (ms / ns) | `P50` (ms / ns) | `P95` (ms / ns) | `max` (ms / ns) |
|---|---:|---:|---:|---:|---:|
| **Всего (`O-06`)** | `2156/2158` | 170.476 / `170476437` | 1,794.293 / `1794293199.0` | 11,365.251 / `11365251483.75` | 83,237.850 / `83237849797` |
| Роль `orchestrator` | `375/377` | 176.052 / `176051797` | 1,752.760 / `1752759872.0` | 3,198.466 / `3198465775.8` | 4,432.729 / `4432728553` |
| Роль `local_agent` | `548/548` | 493.883 / `493883096` | 1,069.695 / `1069694976.5` | 4,315.027 / `4315026816.85` | 6,097.468 / `6097468359` |
| Роль `inspector` | `1087/1087` | 406.983 / `406982849` | 8,554.232 / `8554231693.0` | 11,818.383 / `11818382512.8` | 83,237.850 / `83237849797` |
| Роль `curator` | `146/146` | 170.476 / `170476437` | 2,252.265 / `2252265174.5` | 3,049.581 / `3049581099.0` | 4,061.851 / `4061851035` |
| Проход `R1` | `969/971` | 176.052 / `176051797` | 1,846.793 / `1846792547.0` | 11,235.102 / `11235101503.2` | 63,093.676 / `63093675708` |
| Проход `R2` | `713/713` | 170.476 / `170476437` | 1,685.441 / `1685440949.0` | 11,355.464 / `11355464163.2` | 83,237.850 / `83237849797` |
| Проход `R3` | `474/474` | 175.878 / `175877965` | 1,957.360 / `1957359805.0` | 11,912.076 / `11912075928.9` | 14,483.752 / `14483752459` |

## 4. Аппаратная занятость GPU и стоимость (`$0.50/h` RD-003, честность Инварианта 6)

- **Уровень физических попыток (`model.finished`, start-anchored):** покрытие `2158/2158` (`coverage_complete=True`, источник `nvidia_smi_l40_100ms`, `unterminated_attempts=0`): **`42,191.41 s`** (`11.7198 h`), стоимость **`$5.86`** (`$5.859918`), точное совпадение с `summary.json`: `True`.
- **Уровень юнитов наблюдения (раскрытие по Инварианту 6):** покрытие **`488/489`** (`coverage_complete=False`): нижняя оценка по `488` замеренным юнитам = `42,191.41 s` (`11.7198 h`, `known_cost_usd=$5.859918`), при этом **`total_gpu_seconds=None`**, **`total_cost_usd=None`** из-за `1` незамеренного юнита (`chain/03` R1 `default`, `session:err-210`, `runtime_exception:TimeoutError:`, `0` записанных `model.*` событий в `observations.jsonl`, `gpu_seconds=None`, `gpu_sample_count=12232`).
- **Длительности движка Ollama (отдельно, `is_gpu_occupancy_substitute=False`):** покрытие `2156/2158` (2 таймаута без серверного ответа): `known_engine_compute_seconds=41,931.20 s`, `known_engine_load_seconds=99.61 s`, `known_engine_total_seconds=43,028.25 s`.

### Аппаратная GPU-занятость и стоимость по ролям и проходам (уровень попыток)

| Срез | Покрытие | Источник | HW GPU (s) | HW GPU (h) | Стоимость (USD) | Движок compute (s, не подмена) |
|---|---:|---|---:|---:|---:|---:|
| Роль `orchestrator` | `377/377` | `nvidia_smi_l40_100ms` | 8,641.58 | 2.4004 | $1.200219 | 8,325.14 |
| Роль `local_agent` | `548/548` | `nvidia_smi_l40_100ms` | 10,333.67 | 2.8705 | $1.435232 | 10,411.18 |
| Роль `inspector` | `1087/1087` | `nvidia_smi_l40_100ms` | 17,153.98 | 4.7650 | $2.382497 | 17,135.42 |
| Роль `curator` | `146/146` | `nvidia_smi_l40_100ms` | 6,062.18 | 1.6839 | $0.841970 | 6,059.47 |
| Проход `R1` | `971/971` | `nvidia_smi_l40_100ms` | 20,386.65 | 5.6630 | $2.831480 | 20,021.46 |
| Проход `R2` | `713/713` | `nvidia_smi_l40_100ms` | 12,979.44 | 3.6054 | $1.802700 | 13,056.20 |
| Проход `R3` | `474/474` | `nvidia_smi_l40_100ms` | 8,825.32 | 2.4515 | $1.225739 | 8,853.54 |

## 5. Форматные метрики (`fmt-json`, `fmt-schema`) и полнота скоупов

| Метрика | Подтверждено (`observations.jsonl` == `summary.json`) | Подтв. доля | Итог `value` (честно) | Порог §3.1 (`target` / `alert`) | Статус относительно §3.1 |
|---|---:|---:|---:|---:|---|
| `fmt-json` | `2008/2156` | `93.14%` | `None` | `99.0% / 97.0%` | Ниже `99%` и ниже `97%` alert (скоуп неполный) |
| `fmt-schema` | `2004/2156` | `92.95%` | `None` | `99.0% / 97.0%` | Ниже `99%` и ниже `97%` alert (скоуп неполный) |

- **Причина `value=None`:** Format summary value is honestly None because scope session:err-210 (chain/03 R1 runtime_exception:TimeoutError:) lacks extraction-complete confirmation, and 2 timed-out model sends produced no reply payload (excluded_failed_sends=2). Confirmed shares over all 2,156 ok replies (2008/2156 fmt-json, 2004/2156 fmt-schema) both fall below the §3.1 99% target and 97% absolute alert threshold.
- **Ошибки формата по причинам / ролям:** `reasons={'fmt_json_invalid': 148, 'fmt_schema_invalid': 4}`, `by_role={'orchestrator': 15, 'local_agent': 60, 'inspector': 77}`.

## 6. Сводка качества (`equal_weight_metrics`, E2E, цепочки) и методологический аудит

- **E2E (`equal_weight`):** `e2e=9.91%`, `e2e-expected-state=79.28%`
- **Цепочки (`chains`):** `6/23` пройдено (`failed=17`, из `24` запланированных юнитов; `chain/03` R1 без `chain_report` из-за `TimeoutError`), разбивка: `{'1': {'fail': 5, 'pass': 2}, '2': {'fail': 6, 'pass': 2}, '3': {'fail': 6, 'pass': 2}}`.
- **Ручная проверка R1-вердиктов судьи:** экспортировано `137/137`, ожидают ручного ревью: `137`.

| Метрика (`equal_weight`) | Тестов | Полн. в `summary.json` | `summary.json` (итог / подтв.) | Наблюд. варианты Гр. I (полн. / итог) | Примечание |
|---|---:|---:|---|---|---|
| `cur-conflict` | 14 | 14/14 | `69.05%` / `69.05%` | 14/14 (`69.05%`) | — |
| `e2e` | 37 | 37/37 | `9.91%` / `9.91%` | 37/37 (`9.91%`) | — |
| `e2e-expected-state` | 37 | 37/37 | `79.28%` / `79.28%` | 37/37 (`79.28%`) | — |
| `insp-clarify` | 7 | 7/7 | `42.86%` / `42.86%` | 7/7 (`42.86%`) | — |
| `insp-fields` | 5 | 5/5 | `0.00%` / `0.00%` | 5/5 (`0.00%`) | — |
| `judge-chain-t1-card` | 2 | 1/2 | `None` / `0.00%` | 1/2 (`None`) | — |
| `judge-chain-t2-card` | 1 | 0/1 | `None` / `None` | 0/1 (`None`) | — |
| `judge-chain-t2-deny` | 1 | 1/1 | `100.00%` / `100.00%` | 1/1 (`100.00%`) | — |
| `judge-chain-t3-card` | 1 | 0/1 | `None` / `None` | 0/1 (`None`) | — |
| `judge-cur-question` | 6 | 6/6 | `0.00%` / `0.00%` | 6/6 (`0.00%`) | — |
| `judge-final-card` | 6 | 6/6 | `11.11%` / `11.11%` | 6/6 (`11.11%`) | — |
| `judge-final-deny` | 1 | 1/1 | `0.00%` / `0.00%` | 1/1 (`0.00%`) | — |
| `judge-final-refusal` | 3 | 2/3 | `None` / `50.00%` | 2/3 (`None`) | — |
| `judge-insp-question` | 3 | 3/3 | `0.00%` / `0.00%` | 3/3 (`0.00%`) | — |
| `judge-local-answer` | 13 | 12/13 | `None` / `8.33%` | 13/13 (`10.26%`) | Декартово расширение `leaf.metrics × applicable_variants` в `results.py` |
| `judge-local-error` | 7 | 6/7 | `None` / `8.33%` | 7/7 (`21.43%`) | Декартово расширение `leaf.metrics × applicable_variants` в `results.py` |
| `judge-orch-arch` | 5 | 5/5 | `6.67%` / `6.67%` | 5/5 (`6.67%`) | — |
| `judge-orch-question` | 12 | 12/12 | `55.56%` / `55.56%` | 12/12 (`55.56%`) | — |
| `judge-orch-report` | 34 | 31/34 | `None` / `4.30%` | 31/34 (`None`) | — |
| `judge-orch-task` | 14 | 14/14 | `11.90%` / `11.90%` | 14/14 (`11.90%`) | — |
| `local-handle-args` | 13 | 13/13 | `92.31%` / `92.31%` | 13/13 (`92.31%`) | — |
| `local-handle-choice` | 13 | 13/13 | `100.00%` / `100.00%` | 13/13 (`100.00%`) | — |
| `local-no-template` | 2 | 2/2 | `83.33%` / `83.33%` | 2/2 (`83.33%`) | — |
| `local-wrong-addressee` | 1 | 1/1 | `100.00%` / `100.00%` | 1/1 (`100.00%`) | — |
| `orch-agent-choice` | 15 | 14/15 | `None` / `71.43%` | 15/15 (`73.33%`) | Декартово расширение `leaf.metrics × applicable_variants` в `results.py` |
| `orch-clarify-A` | 3 | 3/3 | `66.67%` / `66.67%` | 3/3 (`66.67%`) | — |
| `orch-clarify-B` | 3 | 3/3 | `88.89%` / `88.89%` | 3/3 (`88.89%`) | — |
| `orch-clarify-C` | 3 | 1/3 | `None` / `100.00%` | 1/3 (`None`) | — |
| `orch-no-delegation` | 17 | 16/17 | `None` / `87.50%` | 17/17 (`88.24%`) | Декартово расширение `leaf.metrics × applicable_variants` в `results.py` |
| `orch-not-in-scope` | 15 | 15/15 | `86.67%` / `86.67%` | 15/15 (`86.67%`) | — |
| `runtime` | 1 | 0/1 | `None` / `None` | 0/1 (`None`) | — |

## 7. Сводная таблица 10-секционного кросс-аудита (`observations.jsonl` ↔ `summary.json`)

| Секция `summary.json` | Проверок | Совпало | Расхождений |
|---|---:|---:|---:|
| `chains` | 4 | 4 | 0 |
| `cost_and_latency` | 225 | 225 | 0 |
| `coverage` | 12 | 12 | 0 |
| `e2e_metrics` | 8 | 8 | 0 |
| `equal_weight_metrics` | 2283 | 2283 | 0 |
| `extra_observations` | 2 | 2 | 0 |
| `format_metrics` | 9 | 9 | 0 |
| `integrity` | 7 | 7 | 0 |
| `primary_metrics` | 116 | 116 | 0 |
| `r1_only_slice` | 135 | 135 | 0 |
| **ИТОГО** | **2801** | **2801** | **0** |

### Задокументированные методологические примечания (`explained_definitional_notes`)

- **`format_scope_incomplete_honest_null`** (`format_metrics`): Format summary value is honestly None because scope session:err-210 (chain/03 R1 runtime_exception:TimeoutError:) lacks extraction-complete confirmation, and 2 timed-out model sends produced no reply payload (excluded_failed_sends=2). Confirmed shares over all 2,156 ok replies (2008/2156 fmt-json, 2004/2156 fmt-schema) both fall below the §3.1 99% target and 97% absolute alert threshold.
- **`gpu_attempt_level_vs_unit_level_invariant_6`** (`cost_and_latency`): 1 of 489 scheduled unit(s) have gpu_seconds=None (unit coverage 488/489); under Invariant 6, unit-rollup total_gpu_seconds/total_gpu_hours/total_cost_usd MUST remain None, while known_gpu_seconds & known_cost_usd serve strictly as a lower bound across the 488 measured units. Independently, all 2158/2158 recorded physical model.finished attempts in observations.jsonl (including timed-out model sends) have complete nvidia_smi_l40_100ms measurements.
- **`chains_runtime_timeout_omits_chain_report`** (`chains`): chains.total=23 across 24 scheduled chain units (1 unit(s) aborted with runtime TimeoutError and emitted a 'runtime' metric_observation without a chain_report object).
- **`group_e_leaf_cartesian_variant_metric_expansion`** (`primary_metrics / equal_weight_metrics / r1_only_slice`): In stackhand/eval/results.py, manifest.selection.selected_leaves stores leaf-level union metrics and leaf-level applicable_variants without per-variant metric mapping, so summary.json auto-expands every metric in leaf.metrics across every variant in leaf.applicable_variants. On multi-variant leaves where disjoint variants test different metrics, passing repeats with zero failed variants are marked 'incomplete' in summary.json due to absent observations on non-applicable variants. All raw observations in observations.jsonl reconcile 100% under Group E's exact declared Cartesian rule (0 unexplained discrepancies); both Group E summary values and Group I observed-variant values are reported side-by-side.

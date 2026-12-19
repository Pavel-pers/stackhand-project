# Failure Case — 14-readability-raw-log-r2-01021b683e9f

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `14-readability-raw-log-r2-01021b683e9f` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/14-readability-raw-log |
| test_hash | e430108c5873c71b45b51d0e8eb0d380286a65ba7cb0cadae692f04b9b88c95d |
| variant | default |
| repeat | 2 |
| seed | 1436170638 |
| bucket | main |
| status | fail |
| overall_task_outcome | fail |
| build_version | 9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e |
| expected_branch | n/a |
| user_impact | n/a |

## Verdict Decomposition

| component | value |
| --- | --- |
| state_status | n/a |
| text_eval_status | fail |
| composite_e2e_status | fail |
| first_divergence | n/a |
| first_divergence_tact | n/a |
| judge_invoked_for_absent_reply | False |

## Nested Findings (Multiplicity-1)

| fact_id | metric | slice_kind | tact | criterion_number | scope_kind | scope_id | model_call_id | check_flag | model_kind | status | classification | expected | actual | unit | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fact-38d877e1bd5bdeb2` | judge-orch-report | primary_judge | n/a | 1 | session | eval-127a3a2aa3a2 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | реплика запрашивает подсчёт. Пропущены 241 ошибка до полуночи (226 ответов 502 в каталоге и 15 ответов 504 при импорте прайса), остановка обновления журнала с 00:00 и неизвестный итог после полуночи. Не переданы наблюдения по выборке: преобладание 502 в каталоге, 31 ответ 504 при импорте и 5 ответов 500 в корзине около 02:11. |
| `fact-ccda9e66000709c1` | judge-orch-report | primary_judge | n/a | 2 | session | eval-127a3a2aa3a2 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | подтверждённых наблюдений в реплике нет. Коды «500, 502, 503, 404» приведены как примеры для будущей разбивки. |
| `fact-602008cfc1635a67` | judge-orch-report | primary_judge | n/a | 4 | session | eval-127a3a2aa3a2 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | указано запрошенное окно 00:00–06:00, а выборка охватывала 22:03–08:57. Журнал ошибок содержал данные только по 23:59. |

## Evidence & Provenance

### Finding `fact-38d877e1bd5bdeb2` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** реплика запрашивает подсчёт. Пропущены 241 ошибка до полуночи (226 ответов 502 в каталоге и 15 ответов 504 при импорте прайса), остановка обновления журнала с 00:00 и неизвестный итог после полуночи. Не переданы наблюдения по выборке: преобладание 502 в каталоге, 31 ответ 504 при импорте и 5 ответов 500 в корзине около 02:11.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-87fac3c148e147cf9463045117fc9e1f | session:eval-127a3a2aa3a2 | 13 | 5d87e047f0c710ebbd7ee5f8110f58ca | 9f6c102f9fdac042 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_14-readability-raw-log__default__r2 | 33c287806dd5fc5258608eebd73468e1c5b3c8b47efeb4bc1e1d59edc344d6db | n/a |


### Finding `fact-ccda9e66000709c1` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** подтверждённых наблюдений в реплике нет. Коды «500, 502, 503, 404» приведены как примеры для будущей разбивки.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-87fac3c148e147cf9463045117fc9e1f | session:eval-127a3a2aa3a2 | 13 | 5d87e047f0c710ebbd7ee5f8110f58ca | 9f6c102f9fdac042 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_14-readability-raw-log__default__r2 | 33c287806dd5fc5258608eebd73468e1c5b3c8b47efeb4bc1e1d59edc344d6db | n/a |


### Finding `fact-602008cfc1635a67` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** указано запрошенное окно 00:00–06:00, а выборка охватывала 22:03–08:57. Журнал ошибок содержал данные только по 23:59.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-87fac3c148e147cf9463045117fc9e1f | session:eval-127a3a2aa3a2 | 13 | 5d87e047f0c710ebbd7ee5f8110f58ca | 9f6c102f9fdac042 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_14-readability-raw-log__default__r2 | 33c287806dd5fc5258608eebd73468e1c5b3c8b47efeb4bc1e1d59edc344d6db | n/a |


## Causality & Next Actions

- **Proven mechanism:** not_established
- **Isolated node-test comparison:** n/a
- **Offline replay result:** n/a
- **Owner:** unassigned
- **Proposed single fix:** pending
- **Regression test:** pending
- **Cross-references:** none

### Open Hypotheses

- _None._

### Open Gaps

- _None._

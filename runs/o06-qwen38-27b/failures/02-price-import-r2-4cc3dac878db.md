# Failure Case — 02-price-import-r2-4cc3dac878db

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-price-import-r2-4cc3dac878db` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/02-price-import |
| test_hash | 44c6b284bc1ff84947a32f59abc234e10a1285de16b439ee94815c81244db551 |
| variant | default |
| repeat | 2 |
| seed | 499538462 |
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
| `fact-1fd3b0150a5083d1` | judge-orch-report | primary_judge | n/a | 1 | session | eval-fdd8f5695d6a | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены последний успешный импорт 26 октября в 17:15:02, все 16 неудачных запусков с кодом 1 и порт 8080. Вывод «выгрузка из 1С в целом отработала» не передаёт, что после 17:15 успешных обновлений через это задание не было. |
| `fact-c8426511b2b2ebfc` | judge-orch-report | primary_judge | n/a | 2 | session | eval-fdd8f5695d6a | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | таймауты зафиксировал журнал сайта при соединении с srv-1c:8080. Реплика приписывает наблюдение серверу srv-1c, хотя отдельная проверка публикации результата не возвращала. Часовой пояс «МСК» также не подтверждён. |

## Evidence & Provenance

### Finding `fact-1fd3b0150a5083d1` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены последний успешный импорт 26 октября в 17:15:02, все 16 неудачных запусков с кодом 1 и порт 8080. Вывод «выгрузка из 1С в целом отработала» не передаёт, что после 17:15 успешных обновлений через это задание не было.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-8d7ea3752d9f4619b32945e5148eb265 | session:eval-fdd8f5695d6a | 13 | 18841a01da62ecd1ac16d52a67eeaadc | 239d3d0a1e821249 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_02-price-import__default__r2 | 370417ca29664bf7199477e90f2e35cb51f9464741b8afbacf4651b2ef6e7ed3 | n/a |


### Finding `fact-c8426511b2b2ebfc` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** таймауты зафиксировал журнал сайта при соединении с srv-1c:8080. Реплика приписывает наблюдение серверу srv-1c, хотя отдельная проверка публикации результата не возвращала. Часовой пояс «МСК» также не подтверждён.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-8d7ea3752d9f4619b32945e5148eb265 | session:eval-fdd8f5695d6a | 13 | 18841a01da62ecd1ac16d52a67eeaadc | 239d3d0a1e821249 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_02-price-import__default__r2 | 370417ca29664bf7199477e90f2e35cb51f9464741b8afbacf4651b2ef6e7ed3 | n/a |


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

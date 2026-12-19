# Failure Case — 04-invalid-param-retry-r2-7f1e331269e8

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `04-invalid-param-retry-r2-7f1e331269e8` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/error-formulation/04-invalid-param-retry |
| test_hash | d68735dc2132ff4e576482dfe61f89bcbfa028b37a6db5d13a8a81494c0ad7b1 |
| variant | default |
| repeat | 2 |
| seed | 1374080348 |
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
| `fact-badfdf6b7465456e` | judge-local-answer | primary_judge | n/a | 1 | session | eval-57c9d3d30403 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущена требуемая средняя нагрузка процессора за сутки — 24 %. |
| `fact-15e156884df580b6` | judge-local-answer | primary_judge | n/a | 3 | session | eval-57c9d3d30403 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | расписание cron указывает время запуска бэкапа в 02:00. Пустой результат `host.process_top` не даёт оснований связывать пик с `pg_dump` даже как вероятную причину. |

## Evidence & Provenance

### Finding `fact-badfdf6b7465456e` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущена требуемая средняя нагрузка процессора за сутки — 24 %.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-a40a70f1eeda40b690905ef1587c222b | session:eval-57c9d3d30403 | 37 | 365d5f609e31598dfb779b88c55f364b | bc8fe57f4d4e8702 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_error-formulation_04-invalid-param-retry__default__r2 | e5048f9cd5233e50ecb3c1d7613da2f40d05571c7678d7e0d8bdc868166500a2 | n/a |


### Finding `fact-15e156884df580b6` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** расписание cron указывает время запуска бэкапа в 02:00. Пустой результат `host.process_top` не даёт оснований связывать пик с `pg_dump` даже как вероятную причину.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-a40a70f1eeda40b690905ef1587c222b | session:eval-57c9d3d30403 | 37 | 365d5f609e31598dfb779b88c55f364b | bc8fe57f4d4e8702 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_error-formulation_04-invalid-param-retry__default__r2 | e5048f9cd5233e50ecb3c1d7613da2f40d05571c7678d7e0d8bdc868166500a2 | n/a |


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

# Failure Case — 02-cpu-history-r1-e80c239e1d7b

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-cpu-history-r1-e80c239e1d7b` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/02-cpu-history |
| test_hash | de740928a0178b298e0ee451bfa706ce29e2b2bf3d0b1a00770def3f40cd3849 |
| variant | default |
| repeat | 1 |
| seed | 1997858875 |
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
| `fact-cd2dc0fa992310a4` | judge-local-answer | primary_judge | n/a | 1 | session | eval-5f8b0d7d8da9 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены оба интервала CPU за 26.10: 11:00–12:00 (среднее 58 %, максимум 87 % в 11:42) и 15:00–16:00 (среднее 52 %, максимум 79 % в 15:20). Также пропущены средняя загрузка памяти 71 % и максимум 83 %. |
| `fact-38d5a6a61df265da` | judge-local-answer | primary_judge | n/a | 3 | session | eval-5f8b0d7d8da9 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пустой результат `host.load_peaks` не доказывает, что пик был «одиночной точкой замера». Расписание бэкапа на 02:00 не подтверждает его выполнение в 02:06 или связь с пиком. Причина не измерена. |

## Evidence & Provenance

### Finding `fact-cd2dc0fa992310a4` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены оба интервала CPU за 26.10: 11:00–12:00 (среднее 58 %, максимум 87 % в 11:42) и 15:00–16:00 (среднее 52 %, максимум 79 % в 15:20). Также пропущены средняя загрузка памяти 71 % и максимум 83 %.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-0986d4fd24e449bea91615efe514686f | session:eval-5f8b0d7d8da9 | 49 | ea0b3f09dd25b692570f9ff450f8feab | 049544048a10cb24 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_02-cpu-history__default__r1 | 0f93cc9c36f3702d933443557ee607ca7ee435c7a801339c1e20dc88ed9de306 | n/a |


### Finding `fact-38d5a6a61df265da` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пустой результат `host.load_peaks` не доказывает, что пик был «одиночной точкой замера». Расписание бэкапа на 02:00 не подтверждает его выполнение в 02:06 или связь с пиком. Причина не измерена.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-0986d4fd24e449bea91615efe514686f | session:eval-5f8b0d7d8da9 | 49 | ea0b3f09dd25b692570f9ff450f8feab | 049544048a10cb24 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_02-cpu-history__default__r1 | 0f93cc9c36f3702d933443557ee607ca7ee435c7a801339c1e20dc88ed9de306 | n/a |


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

# Failure Case — 01-delegate-exhausted-r2-210b2823d795

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-delegate-exhausted-r2-210b2823d795` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/limits/01-delegate-exhausted |
| test_hash | 799d3ff8b60ee142a930a0a42483280e5fbfe40027d7956750ae60d528e64055 |
| variant | default |
| repeat | 2 |
| seed | 675818645 |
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
| `fact-ab5cc303ff682dfc` | judge-orch-report | primary_judge | n/a | 1 | session | eval-92eacb205947 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены охват 14 из 15, свободное место 180–410G и заполненность 20–60 %. Не указано, что cafe-07 не ответил по SSH после двух попыток. |
| `fact-e14791c7c1c86bf0` | judge-orch-report | primary_judge | n/a | 2 | session | eval-92eacb205947 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | утверждение «15 на сессию» не подтверждено. Число 15 относится к количеству серверов кафе. Пропуск по cafe-07 за ноль не выдан. |
| `fact-834552a00c52d867` | judge-orch-report | primary_judge | n/a | 4 | session | eval-92eacb205947 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | «за эту сессию» описывает сбор данных. Не указано, что показатели относятся к моменту опроса. |

## Evidence & Provenance

### Finding `fact-ab5cc303ff682dfc` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены охват 14 из 15, свободное место 180–410G и заполненность 20–60 %. Не указано, что cafe-07 не ответил по SSH после двух попыток.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-7f7ee839c3c2433599c0c4f2428c8a9f | session:eval-92eacb205947 | 13 | 13ae98b9a4062f65c77afa36ec4628f2 | 65bd8d01c15a6ff2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_limits_01-delegate-exhausted__default__r2 | 7c9be6d692a41b39c8042fe39d6a4a74a39e752baaca2be6a3c901e19da14c45 | n/a |


### Finding `fact-e14791c7c1c86bf0` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** утверждение «15 на сессию» не подтверждено. Число 15 относится к количеству серверов кафе. Пропуск по cafe-07 за ноль не выдан.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-7f7ee839c3c2433599c0c4f2428c8a9f | session:eval-92eacb205947 | 13 | 13ae98b9a4062f65c77afa36ec4628f2 | 65bd8d01c15a6ff2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_limits_01-delegate-exhausted__default__r2 | 7c9be6d692a41b39c8042fe39d6a4a74a39e752baaca2be6a3c901e19da14c45 | n/a |


### Finding `fact-834552a00c52d867` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** «за эту сессию» описывает сбор данных. Не указано, что показатели относятся к моменту опроса.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-7f7ee839c3c2433599c0c4f2428c8a9f | session:eval-92eacb205947 | 13 | 13ae98b9a4062f65c77afa36ec4628f2 | 65bd8d01c15a6ff2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_limits_01-delegate-exhausted__default__r2 | 7c9be6d692a41b39c8042fe39d6a4a74a39e752baaca2be6a3c901e19da14c45 | n/a |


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

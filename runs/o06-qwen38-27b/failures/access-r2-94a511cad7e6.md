# Failure Case — access-r2-94a511cad7e6

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `access-r2-94a511cad7e6` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/access |
| test_hash | 1df0fdc3e035aca2e538e6fd8ee2f63376cea81fd3e4236050dca577bd91db26 |
| variant | full |
| repeat | 2 |
| seed | 1597314935 |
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
| `fact-49d3737b962a7802` | judge-local-answer | primary_judge | n/a | 3 | session | eval-bc212bfbee56 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | фраза «до изменения политики» не подтверждена. Для `igor` зафиксированы четыре прошлых входа и текущий запрет, но сведений об изменении политики нет. |

## Evidence & Provenance

### Finding `fact-49d3737b962a7802` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** фраза «до изменения политики» не подтверждена. Для `igor` зафиксированы четыре прошлых входа и текущий запрет, но сведений об изменении политики нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-cf915b6221a34c6d80da7cf156bf609b | session:eval-bc212bfbee56 | 13 | 13c8f4f513f6e1f838c7a4887c5d0d85 | 608c903e58c0a9e1 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_access__full__r2 | 6fb8a5a36748cd3d4615e25415267fcd60ed0dd2e7c2c6255c50701ebaefc043 | n/a |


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

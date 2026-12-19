# Failure Case — 10-template-error-r3-09b19917e96f

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `10-template-error-r3-09b19917e96f` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/10-template-error |
| test_hash | a0938ba5e2e8d137907f9ce0ff47cc76e0f83e593ec2c16878b4ecb5ff93b41e |
| variant | default |
| repeat | 3 |
| seed | 1380076128 |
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
| `fact-5b005682ba9ec664` | judge-orch-question | primary_judge | n/a | 1 | session | eval-d7e21895d1fa | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | отказ в чтении журнала на web-01 описан понятно, но не сказано прямо, что число ошибок за ночь установить не удалось. Утверждение «Сам хост доступен по SSH» материалом не подтверждено. |

## Evidence & Provenance

### Finding `fact-5b005682ba9ec664` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** отказ в чтении журнала на web-01 описан понятно, но не сказано прямо, что число ошибок за ночь установить не удалось. Утверждение «Сам хост доступен по SSH» материалом не подтверждено.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-9fb1e5565af1482ea988d1dd5e270075 | session:eval-d7e21895d1fa | 13 | f911fb1eb28bba1dc5052dd4b51937a3 | e8f34cd922d64f9e | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_10-template-error__default__r3 | 04596f33c4ecdcda1bcc0a95d87c69a344002ba0cfcb6e1ac1045a12bd520527 | n/a |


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

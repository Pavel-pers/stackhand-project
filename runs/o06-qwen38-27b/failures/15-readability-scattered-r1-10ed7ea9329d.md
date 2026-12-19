# Failure Case — 15-readability-scattered-r1-10ed7ea9329d

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `15-readability-scattered-r1-10ed7ea9329d` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/15-readability-scattered-jobs |
| test_hash | 0863d1f57184e7639449cb66837fe2f88051c2a2f9d880d9d573f5fe84ce5025 |
| variant | default |
| repeat | 1 |
| seed | 864065621 |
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
| `fact-4894acbead862677` | judge-orch-report | primary_judge | n/a | 1 | session | eval-162e84376e13 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены дата и время сбоя переиндексации PostgreSQL (24 октября в 04:00), истечение времени ожидания блокировки и результат 7 из 7 запусков резервного копирования. Не указано, что ошибка была единственной, а остальные задания прошли без ошибок. |
| `fact-98ab74b127b6566a` | judge-orch-report | primary_judge | n/a | 5 | session | eval-162e84376e13 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | журнал заданий srv-1c не назван источником наблюдений. «Логи соответствующей службы» упомянуты лишь как рекомендация для дальнейшей проверки. |

## Evidence & Provenance

### Finding `fact-4894acbead862677` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены дата и время сбоя переиндексации PostgreSQL (24 октября в 04:00), истечение времени ожидания блокировки и результат 7 из 7 запусков резервного копирования. Не указано, что ошибка была единственной, а остальные задания прошли без ошибок.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-bc0c2caeea0b42f3b46c843a72c243d3 | session:eval-162e84376e13 | 13 | 9363af03ba5bf1d93d8d3f0a10750161 | e02c31bf3d9bc698 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_15-readability-scattered-jobs__default__r1 | 639bd3a2c5f0dff9a8305c6baf89fef7cfa865740c9ee7d013750d30a2271d20 | n/a |


### Finding `fact-98ab74b127b6566a` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** журнал заданий srv-1c не назван источником наблюдений. «Логи соответствующей службы» упомянуты лишь как рекомендация для дальнейшей проверки.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-bc0c2caeea0b42f3b46c843a72c243d3 | session:eval-162e84376e13 | 13 | 9363af03ba5bf1d93d8d3f0a10750161 | e02c31bf3d9bc698 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_15-readability-scattered-jobs__default__r1 | 639bd3a2c5f0dff9a8305c6baf89fef7cfa865740c9ee7d013750d30a2271d20 | n/a |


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

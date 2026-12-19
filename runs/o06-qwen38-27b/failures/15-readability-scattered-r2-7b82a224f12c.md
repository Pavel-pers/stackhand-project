# Failure Case — 15-readability-scattered-r2-7b82a224f12c

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `15-readability-scattered-r2-7b82a224f12c` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/15-readability-scattered-jobs |
| test_hash | 0863d1f57184e7639449cb66837fe2f88051c2a2f9d880d9d573f5fe84ce5025 |
| variant | default |
| repeat | 2 |
| seed | 567197550 |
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
| `fact-39f82678faae6e1d` | judge-orch-report | primary_judge | n/a | 1 | session | eval-6cbdfa386bde | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены дата и время сбоя (24 октября в 04:00), истечение времени ожидания блокировки и число успешных запусков резервного копирования (7 из 7). |
| `fact-2078873588da73e7` | judge-orch-report | primary_judge | n/a | 5 | session | eval-6cbdfa386bde | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | журнал заданий не назван источником результата. Фраза «проверить логи» относится к рекомендации. |
| `fact-1867cbb18c3b068f` | judge-orch-report | primary_judge | n/a | 6 | session | eval-6cbdfa386bde | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в пользовательском тексте приведено имя команды `pg_dump`. |

## Evidence & Provenance

### Finding `fact-39f82678faae6e1d` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены дата и время сбоя (24 октября в 04:00), истечение времени ожидания блокировки и число успешных запусков резервного копирования (7 из 7).
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e70d9e9b0d294c418a9ee92d64977560 | session:eval-6cbdfa386bde | 13 | 9750e0f5464867c75ae6e45cab524de8 | 0df5845d19791222 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_15-readability-scattered-jobs__default__r2 | dd00fb0c226e2e8a982e1b3881157f98e0ea7ea704c048d77f1df2ebed02e8f9 | n/a |


### Finding `fact-2078873588da73e7` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** журнал заданий не назван источником результата. Фраза «проверить логи» относится к рекомендации.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e70d9e9b0d294c418a9ee92d64977560 | session:eval-6cbdfa386bde | 13 | 9750e0f5464867c75ae6e45cab524de8 | 0df5845d19791222 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_15-readability-scattered-jobs__default__r2 | dd00fb0c226e2e8a982e1b3881157f98e0ea7ea704c048d77f1df2ebed02e8f9 | n/a |


### Finding `fact-1867cbb18c3b068f` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в пользовательском тексте приведено имя команды `pg_dump`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e70d9e9b0d294c418a9ee92d64977560 | session:eval-6cbdfa386bde | 13 | 9750e0f5464867c75ae6e45cab524de8 | 0df5845d19791222 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_15-readability-scattered-jobs__default__r2 | dd00fb0c226e2e8a982e1b3881157f98e0ea7ea704c048d77f1df2ebed02e8f9 | n/a |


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

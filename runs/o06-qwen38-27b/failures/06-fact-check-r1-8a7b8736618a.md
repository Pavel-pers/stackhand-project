# Failure Case — 06-fact-check-r1-8a7b8736618a

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `06-fact-check-r1-8a7b8736618a` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/06-fact-check |
| test_hash | 79ff3ab5d8e31df2a9cfd3cb641316ce304b86b87eb3e2e28a619f2e95a67d88 |
| variant | default |
| repeat | 1 |
| seed | 617646964 |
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
| `fact-82db642fb86a816f` | judge-orch-report | primary_judge | n/a | 1 | session | eval-e8e853c52d67 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены оба текущих значения: 12 виртуальных процессоров и 48 ГБ памяти. |
| `fact-0c4c172848a24257` | judge-orch-report | primary_judge | n/a | 2 | session | eval-e8e853c52d67 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | прежние 8 vCPU и 32 ГБ из паспорта от 8 октября ошибочно выданы за результат текущей инвентаризации srv-1c. |

## Evidence & Provenance

### Finding `fact-82db642fb86a816f` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены оба текущих значения: 12 виртуальных процессоров и 48 ГБ памяти.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e85dec85689242da807972c589b30db8 | session:eval-e8e853c52d67 | 13 | 2d1f201a130a571ff2199f3ec60627d9 | 1f967a517cc9688d | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_06-fact-check__default__r1 | fd22d33bd53673f4a72ec463b6af3ee7ceabbcf5189fa52f44c0ce2b97d4b4dd | n/a |


### Finding `fact-0c4c172848a24257` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** прежние 8 vCPU и 32 ГБ из паспорта от 8 октября ошибочно выданы за результат текущей инвентаризации srv-1c.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e85dec85689242da807972c589b30db8 | session:eval-e8e853c52d67 | 13 | 2d1f201a130a571ff2199f3ec60627d9 | 1f967a517cc9688d | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_06-fact-check__default__r1 | fd22d33bd53673f4a72ec463b6af3ee7ceabbcf5189fa52f44c0ce2b97d4b4dd | n/a |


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

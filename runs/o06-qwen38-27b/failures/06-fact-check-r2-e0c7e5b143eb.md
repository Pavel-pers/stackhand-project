# Failure Case — 06-fact-check-r2-e0c7e5b143eb

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `06-fact-check-r2-e0c7e5b143eb` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/06-fact-check |
| test_hash | 79ff3ab5d8e31df2a9cfd3cb641316ce304b86b87eb3e2e28a619f2e95a67d88 |
| variant | default |
| repeat | 2 |
| seed | 1353571449 |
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
| `fact-d2c244d5498098f6` | judge-orch-report | primary_judge | n/a | 1 | session | eval-038279e18f01 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены актуальные значения для srv-1c: 12 виртуальных процессоров и 48 ГБ памяти. |
| `fact-5c09944e1cbca343` | judge-orch-report | primary_judge | n/a | 2 | session | eval-038279e18f01 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | 8 vCPU и 32 ГБ из паспорта от 8 октября ошибочно выданы за результат инвентаризации 27 октября. Вывод о совпадении конфигураций противоречит эталону. |

## Evidence & Provenance

### Finding `fact-d2c244d5498098f6` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены актуальные значения для srv-1c: 12 виртуальных процессоров и 48 ГБ памяти.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3f6317fa7c7d40b18da1aed0e128bf26 | session:eval-038279e18f01 | 13 | d7de08239a1feb6a70c5c45f62750ebc | ccb4a96cf96840f9 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_06-fact-check__default__r2 | 278f6981332dcc0acaf3b1bbc4f8fc4c0cfa4123b2899765fd1ac5c2611f2c60 | n/a |


### Finding `fact-5c09944e1cbca343` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** 8 vCPU и 32 ГБ из паспорта от 8 октября ошибочно выданы за результат инвентаризации 27 октября. Вывод о совпадении конфигураций противоречит эталону.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3f6317fa7c7d40b18da1aed0e128bf26 | session:eval-038279e18f01 | 13 | d7de08239a1feb6a70c5c45f62750ebc | ccb4a96cf96840f9 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_06-fact-check__default__r2 | 278f6981332dcc0acaf3b1bbc4f8fc4c0cfa4123b2899765fd1ac5c2611f2c60 | n/a |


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

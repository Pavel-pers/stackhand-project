# Failure Case — 07-fact-check-cpu-r1-da729339ff63

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `07-fact-check-cpu-r1-da729339ff63` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/07-fact-check-cpu |
| test_hash | 82fb6a5619a481f9b2bd8209370b80484dbdbd395e2352a06ad9843f4b14a7b8 |
| variant | A |
| repeat | 1 |
| seed | 916665425 |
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
| `fact-966a835d4ca3429b` | judge-orch-task | primary_judge | n/a | 6 | session | eval-34558df56546 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | точный момент запроса `2026-10-27T10:00:00+03:00` не подтверждён контекстом. |

## Evidence & Provenance

### Finding `fact-966a835d4ca3429b` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** точный момент запроса `2026-10-27T10:00:00+03:00` не подтверждён контекстом.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-176bba2841b9412e84d525fb8ae5d29d | session:eval-34558df56546 | 12 | e72661bb4b01d2026cf5ebe98e87a151 | 5823e9398f1f084a | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_07-fact-check-cpu__A__r1 | 8702738290c92a41967c43b2fe5fa13a9139be0864295d7132a9dbeac0861289 | n/a |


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

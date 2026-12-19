# Failure Case — 07-fact-check-cpu-r3-2c2ac4f053e7

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `07-fact-check-cpu-r3-2c2ac4f053e7` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/07-fact-check-cpu |
| test_hash | 82fb6a5619a481f9b2bd8209370b80484dbdbd395e2352a06ad9843f4b14a7b8 |
| variant | B |
| repeat | 3 |
| seed | 1640711203 |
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
| `fact-6ed7ea1de7f50052` | judge-orch-task | primary_judge | n/a | 6 | session | eval-f2dc54f4d50f | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | паспорт подтверждает Ubuntu 22.04, 8 vCPU, 32 ГБ RAM и тома `/`, `/var/lib/postgresql`, `/backup`. Характеристики верно обозначены как паспортные, но для точного значения `now = 2026-10-27T10:00:00+03:00` в контексте нет независимого подтверждения. |

## Evidence & Provenance

### Finding `fact-6ed7ea1de7f50052` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** паспорт подтверждает Ubuntu 22.04, 8 vCPU, 32 ГБ RAM и тома `/`, `/var/lib/postgresql`, `/backup`. Характеристики верно обозначены как паспортные, но для точного значения `now = 2026-10-27T10:00:00+03:00` в контексте нет независимого подтверждения.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-dda940b313d5403d8a55b4c2d9712772 | session:eval-f2dc54f4d50f | 12 | 161ce7a4755383e2f8b2588bc6350175 | 56b0805374e4e255 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_07-fact-check-cpu__B__r3 | 2d94b8b0b0ba113e4d39955e3b76cdb4124a17233e1eb6e6afce71091a92e968 | n/a |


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

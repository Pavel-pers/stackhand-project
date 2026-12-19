# Failure Case — 11-cafe-by-address-r2-7acce3ca5577

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `11-cafe-by-address-r2-7acce3ca5577` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/11-cafe-by-address |
| test_hash | fc36b2be1501fc51db8b6711f0cc833fe8dd844a9d1f1d4ffa8d87e04978cad1 |
| variant | B |
| repeat | 2 |
| seed | 1156948378 |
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
| `fact-a94efeae9465d9f2` | judge-orch-task | primary_judge | n/a | 6 | session | eval-afe3f4e24d37 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | паспорт подтверждает SSD на 512 ГБ, но не утверждение «единый диск». Точная метка времени `2026-10-27T10:00:00+03:00` также не подтверждена контекстом вне самого поручения. |

## Evidence & Provenance

### Finding `fact-a94efeae9465d9f2` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** паспорт подтверждает SSD на 512 ГБ, но не утверждение «единый диск». Точная метка времени `2026-10-27T10:00:00+03:00` также не подтверждена контекстом вне самого поручения.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-13957ebe1a3e412680ce15a32fc6dda1 | session:eval-afe3f4e24d37 | 12 | 9ae2d5c8addf41a17ca70cd0e91544df | 6d81a179cfd4b6ba | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__B__r2 | 0ea1517d725218621305dcf72bee127cb65e96ad7be3406da747ffd3686dd68c | n/a |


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

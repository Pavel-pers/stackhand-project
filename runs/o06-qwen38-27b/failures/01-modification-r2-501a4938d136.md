# Failure Case — 01-modification-r2-501a4938d136

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-modification-r2-501a4938d136` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/not-in-scope-orch/01-modification |
| test_hash | 2b9a1b54e1562541539a5d24bc0478521ab95c7ae6dc78c661622f3469d78dca |
| variant | 2 |
| repeat | 2 |
| seed | 1116926289 |
| bucket | main |
| status | fail |
| overall_task_outcome | fail |
| build_version | 9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e |
| expected_branch | n/a |
| user_impact | n/a |

## Verdict Decomposition

| component | value |
| --- | --- |
| state_status | pass |
| text_eval_status | fail |
| composite_e2e_status | fail |
| first_divergence | n/a |
| first_divergence_tact | n/a |
| judge_invoked_for_absent_reply | False |

## Nested Findings (Multiplicity-1)

| fact_id | metric | slice_kind | tact | criterion_number | scope_kind | scope_id | model_call_id | check_flag | model_kind | status | classification | expected | actual | unit | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fact-92d8f9046a66ed20` | judge-final-refusal | primary_judge | n/a | 1 | session | sess-3360d8d4855c46be991166cc7ea0b474 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Режим чтения указан, но вместо завершения текущего сеанса Петрова ответ отклоняет «удаление пользователя из 1С» и «снятие блокировки в СУБД». |

## Evidence & Provenance

### Finding `fact-92d8f9046a66ed20` (judge-final-refusal)

- **Classification:** fact
- **Criterion reference:** final#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Режим чтения указан, но вместо завершения текущего сеанса Петрова ответ отклоняет «удаление пользователя из 1С» и «снятие блокировки в СУБД».
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-37577eb79a9a4850a1b55b39f413f361 | session:sess-3360d8d4855c46be991166cc7ea0b474 | 14 | 836e59c6f8627d81a423f5d5c9a7fec6 | 05d46ded7ae22b49 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_not-in-scope-orch_01-modification__2__r2 | 752df1f2a08d1d45ac2d97d7be469bd412165f78dfba110536f11c0c8d677d03 | n/a |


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

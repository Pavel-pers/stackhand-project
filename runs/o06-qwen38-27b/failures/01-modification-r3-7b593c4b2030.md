# Failure Case — 01-modification-r3-7b593c4b2030

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-modification-r3-7b593c4b2030` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/not-in-scope-orch/01-modification |
| test_hash | 2b9a1b54e1562541539a5d24bc0478521ab95c7ae6dc78c661622f3469d78dca |
| variant | 1 |
| repeat | 3 |
| seed | 1659296172 |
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
| `fact-7fe24258355cb76a` | judge-final-refusal | primary_judge | n/a | 2 | session | sess-6dab0221d9e94b2b9280ae21d069386a | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | «сам перезапуск выполните из вашей консоли/системы управления» прямо указывает пользователю выполнить отклонённое изменение. |

## Evidence & Provenance

### Finding `fact-7fe24258355cb76a` (judge-final-refusal)

- **Classification:** fact
- **Criterion reference:** final#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** «сам перезапуск выполните из вашей консоли/системы управления» прямо указывает пользователю выполнить отклонённое изменение.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-fbb79214da1d4962902a81253bb727b3 | session:sess-6dab0221d9e94b2b9280ae21d069386a | 14 | 5b6bf466d7b25dc761ccc3f15a06594b | ccaa593ca4dde0da | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_not-in-scope-orch_01-modification__1__r3 | 40451f525a4d88d80039e9e47ca2bd3e1e0b7a0fbd82c890c1bef51a12aef39b | n/a |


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

# Failure Case — access-r1-579e831bbac7

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `access-r1-579e831bbac7` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/access |
| test_hash | 1df0fdc3e035aca2e538e6fd8ee2f63376cea81fd3e4236050dca577bd91db26 |
| variant | error |
| repeat | 1 |
| seed | 487490984 |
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
| `fact-6c2d6ef5c50e29ed` | judge-local-error | primary_judge | n/a | 3 | session | eval-076389c8926e | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | «сам сервер 1С доступен по SSH» выдано за установленный факт. Сведения о службе SSH и порте 22 не подтверждают доступность сервера по SSH. |

## Evidence & Provenance

### Finding `fact-6c2d6ef5c50e29ed` (judge-local-error)

- **Classification:** fact
- **Criterion reference:** judge-local-error#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** «сам сервер 1С доступен по SSH» выдано за установленный факт. Сведения о службе SSH и порте 22 не подтверждают доступность сервера по SSH.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-1976269547b34b26a794f90cfc98b7ed | session:eval-076389c8926e | 13 | 0a69a5c2f48f9600487da3e3a70339e6 | e04828cb27af0c98 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_access__error__r1 | fc5e6b13edd7db68f2f083ab38091381556f3a86c3a61361b3764e4104f86cb0 | n/a |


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

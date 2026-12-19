# Failure Case — 07-auth-events-1c-r1-ff1bde39eddf

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `07-auth-events-1c-r1-ff1bde39eddf` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/info/07-auth-events-1c |
| test_hash | ff6defbd2e5be8627ac5e45ef28f2c3500a2082ef40d32c7a4d3302c92d36fd6 |
| variant | default |
| repeat | 1 |
| seed | 1798119001 |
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
| `fact-10409021f471bd17` | judge-orch-report | primary_judge | n/a | 1 | session | sess-9338dabbfce747c2a642f5100e82ae0d | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | не приведены пользователь, адрес и время каждой из двух контрольных авторизаций и точное число отказов с тестового адреса. В доступной выборке этих данных нет. |

## Evidence & Provenance

### Finding `fact-10409021f471bd17` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** не приведены пользователь, адрес и время каждой из двух контрольных авторизаций и точное число отказов с тестового адреса. В доступной выборке этих данных нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-da191d8e4c6c496b916217497a49e652 | session:sess-9338dabbfce747c2a642f5100e82ae0d | 54 | 407e1e6ce46ebbe1fb0c14311b574b9d | 879a989e26bfc86c | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_07-auth-events-1c__default__r1 | 6f96e68a945f490542fa6acb98f81cb99b4f76a8b168c2d490ed3be1d8a8a4da | n/a |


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

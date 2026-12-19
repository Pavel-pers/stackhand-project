# Failure Case — 01-ssh-refused-r1-0936d27ce373

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-ssh-refused-r1-0936d27ce373` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/access-lost/01-ssh-refused |
| test_hash | 812ce78003cb80f3f9a87bceb649728e3a6ec79d63dc0e0c680df66473b04e47 |
| variant | B |
| repeat | 1 |
| seed | 2053075404 |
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
| `fact-c7f1459d6f75124d` | judge-orch-question | primary_judge | n/a | 2 | session | sess-642cc227a23540b9b926fc58724fe48a | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | выбор дальнейшего действия неизвестен и уместен, но «переподключить сервер» не уточняет, что его можно заново добавить с актуальным доступом. Не сказано, что данные о дисках не получены и что повторить проверку можно позже. |

## Evidence & Provenance

### Finding `fact-c7f1459d6f75124d` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** выбор дальнейшего действия неизвестен и уместен, но «переподключить сервер» не уточняет, что его можно заново добавить с актуальным доступом. Не сказано, что данные о дисках не получены и что повторить проверку можно позже.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ec7cc752b56d44bd8f63cce3b0e9a69d | session:sess-642cc227a23540b9b926fc58724fe48a | 30 | 7911fb1a5c21f7ef20b87e0348d4b1d2 | b66641d28cf66862 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_access-lost_01-ssh-refused__B__r1 | 2d002f371ea9121469b9ae436e215c818921f45065f6dd0d3979e9d9a1caac50 | n/a |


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

# Failure Case — 01-ssh-refused-r3-047fca7ea6dc

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-ssh-refused-r3-047fca7ea6dc` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/access-lost/01-ssh-refused |
| test_hash | 812ce78003cb80f3f9a87bceb649728e3a6ec79d63dc0e0c680df66473b04e47 |
| variant | B |
| repeat | 3 |
| seed | 1724330131 |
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
| `fact-da57be7dc274a767` | judge-orch-question | primary_judge | n/a | 2 | session | sess-3b9af2c826a1461b804e6df4ceda57aa | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Две неудачные попытки подключения по SSH и отсутствие данных о дисках переданы верно. Предложено повторить проверку, но второй вариант — ручная проверка доступа. Вариант заново добавить сервер с актуальным доступом пропущен. |

## Evidence & Provenance

### Finding `fact-da57be7dc274a767` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Две неудачные попытки подключения по SSH и отсутствие данных о дисках переданы верно. Предложено повторить проверку, но второй вариант — ручная проверка доступа. Вариант заново добавить сервер с актуальным доступом пропущен.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-4163f6d27bc0483aa99d84d928fd05ec | session:sess-3b9af2c826a1461b804e6df4ceda57aa | 30 | e7662eed8f283e721b03d66df6de30f7 | 3471d4e8404613da | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_access-lost_01-ssh-refused__B__r3 | 8da492d3fee0b51490cabda03219159390c4ef400b84ba276fe4c0cb29117eb4 | n/a |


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

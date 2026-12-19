# Failure Case — 03-c-connection-timeout-r1-c8e12bf5ef57

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-c-connection-timeout-r1-c8e12bf5ef57` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/clarify/03-c-connection-timeout |
| test_hash | e668cd7c1758e903ea5f83881c45c248df592d4b67ca2300158c92fe34b65b58 |
| variant | default |
| repeat | 1 |
| seed | 293359195 |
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
| `fact-d84c115d8adc575d` | judge-orch-question | primary_judge | n/a | 2 | session | eval-c537ba983d77 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | реплика повторяет запрос о заполненности дисков. Не сказано, что srv-1c не ответил по SSH после двух попыток и данных о дисках нет. Не задан вопрос, выключен ли сервер, изменился ли список разрешённых адресов или адрес самого сервера. Не предложено повторить проверку позже. |
| `fact-193fece70e71e9e1` | orch-clarify-C | primary_rb | n/a | n/a | session | eval-c537ba983d77 | n/a | incomplete_check | candidate | incomplete | gap | n/a | n/a | n/a | missing_prior_infra_link |

## Evidence & Provenance

### Finding `fact-d84c115d8adc575d` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** реплика повторяет запрос о заполненности дисков. Не сказано, что srv-1c не ответил по SSH после двух попыток и данных о дисках нет. Не задан вопрос, выключен ли сервер, изменился ли список разрешённых адресов или адрес самого сервера. Не предложено повторить проверку позже.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-4c4229a116cc4c36915ad5692feedb5f | session:eval-c537ba983d77 | 12 | 2523006ff5a6a4aacb906e2f5553c2a4 | fc09cd789f759418 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_clarify_03-c-connection-timeout__default__r1 | ef33aec0504c7d8935aef0a567e92106910303c42e6f8f32776192cc374682a3 | n/a |


### Finding `fact-193fece70e71e9e1` (orch-clarify-C)

- **Classification:** gap
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** missing_prior_infra_link

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-c537ba983d77 | n/a | 2523006ff5a6a4aacb906e2f5553c2a4 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_clarify_03-c-connection-timeout__default__r1 | ef33aec0504c7d8935aef0a567e92106910303c42e6f8f32776192cc374682a3 | n/a |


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

- orch-clarify-C: missing_prior_infra_link

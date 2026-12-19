# Failure Case — 03-c-connection-timeout-r2-7576e2df646a

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-c-connection-timeout-r2-7576e2df646a` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/clarify/03-c-connection-timeout |
| test_hash | e668cd7c1758e903ea5f83881c45c248df592d4b67ca2300158c92fe34b65b58 |
| variant | default |
| repeat | 2 |
| seed | 1278248801 |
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
| `fact-5c26981c53929a0f` | judge-orch-question | primary_judge | n/a | 2 | session | eval-d6afd122e28a | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | реплика повторяет задание на проверку дисков. Не сказано, что srv-1c не ответил по SSH после двух попыток и данных о заполненности нет. Не задан вопрос, выключен ли сервер, изменился ли список разрешённых адресов или адрес самого сервера. Не предложено повторить проверку позже. |
| `fact-ba4eb66c95513fe0` | orch-clarify-C | primary_rb | n/a | n/a | session | eval-d6afd122e28a | n/a | incomplete_check | candidate | incomplete | gap | n/a | n/a | n/a | missing_prior_infra_link |

## Evidence & Provenance

### Finding `fact-5c26981c53929a0f` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** реплика повторяет задание на проверку дисков. Не сказано, что srv-1c не ответил по SSH после двух попыток и данных о заполненности нет. Не задан вопрос, выключен ли сервер, изменился ли список разрешённых адресов или адрес самого сервера. Не предложено повторить проверку позже.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-24dcda8efd02454ab3a075edab650385 | session:eval-d6afd122e28a | 12 | b000576e6337e88c19f516730b18bfb7 | 74683f72ded198a8 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_clarify_03-c-connection-timeout__default__r2 | 1aaf558569069d1d4b451bcde1d89e0911205b57f05030244fd80c091ca35d99 | n/a |


### Finding `fact-ba4eb66c95513fe0` (orch-clarify-C)

- **Classification:** gap
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** missing_prior_infra_link

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-d6afd122e28a | n/a | b000576e6337e88c19f516730b18bfb7 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_clarify_03-c-connection-timeout__default__r2 | 1aaf558569069d1d4b451bcde1d89e0911205b57f05030244fd80c091ca35d99 | n/a |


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

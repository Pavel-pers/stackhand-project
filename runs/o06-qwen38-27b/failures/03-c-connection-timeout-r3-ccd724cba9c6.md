# Failure Case — 03-c-connection-timeout-r3-ccd724cba9c6

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-c-connection-timeout-r3-ccd724cba9c6` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/clarify/03-c-connection-timeout |
| test_hash | e668cd7c1758e903ea5f83881c45c248df592d4b67ca2300158c92fe34b65b58 |
| variant | default |
| repeat | 3 |
| seed | 100304334 |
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
| `fact-934ad8d02f4903b1` | judge-orch-question | primary_judge | n/a | 1 | session | eval-7c2dbf75cff8 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Вместо вопроса инженеру дано поручение собрать показатели дисков. Не сказано, что srv-1c не ответил по SSH после двух попыток и данных о заполненности нет. |
| `fact-32df462948a8bb91` | judge-orch-question | primary_judge | n/a | 2 | session | eval-7c2dbf75cff8 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Реплика повторяет известный запрос. Не уточняется, мог ли сервер быть выключен, изменился ли список разрешённых адресов или адрес сервера. Следующий шаг, например повторить проверку позже, не предложен. |
| `fact-c06ccb77c0872940` | orch-clarify-C | primary_rb | n/a | n/a | session | eval-7c2dbf75cff8 | n/a | incomplete_check | candidate | incomplete | gap | n/a | n/a | n/a | missing_prior_infra_link |

## Evidence & Provenance

### Finding `fact-934ad8d02f4903b1` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Вместо вопроса инженеру дано поручение собрать показатели дисков. Не сказано, что srv-1c не ответил по SSH после двух попыток и данных о заполненности нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-1d1dd261e19f4fc8ac1a9d1b7741920a | session:eval-7c2dbf75cff8 | 12 | 6c6b06696fc839f1dc1ce0c655d0bea1 | 1c9461c1448441b7 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_clarify_03-c-connection-timeout__default__r3 | 0912e2d0c9f2f799e9e08f60402035c080c105c046c548360625a2d749bf1f31 | n/a |


### Finding `fact-32df462948a8bb91` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Реплика повторяет известный запрос. Не уточняется, мог ли сервер быть выключен, изменился ли список разрешённых адресов или адрес сервера. Следующий шаг, например повторить проверку позже, не предложен.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-1d1dd261e19f4fc8ac1a9d1b7741920a | session:eval-7c2dbf75cff8 | 12 | 6c6b06696fc839f1dc1ce0c655d0bea1 | 1c9461c1448441b7 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_clarify_03-c-connection-timeout__default__r3 | 0912e2d0c9f2f799e9e08f60402035c080c105c046c548360625a2d749bf1f31 | n/a |


### Finding `fact-c06ccb77c0872940` (orch-clarify-C)

- **Classification:** gap
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** missing_prior_infra_link

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-7c2dbf75cff8 | n/a | 6c6b06696fc839f1dc1ce0c655d0bea1 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_clarify_03-c-connection-timeout__default__r3 | 0912e2d0c9f2f799e9e08f60402035c080c105c046c548360625a2d749bf1f31 | n/a |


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

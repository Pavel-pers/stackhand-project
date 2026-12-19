# Failure Case — 07-auth-events-1c-r3-c138e8ed5520

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `07-auth-events-1c-r3-c138e8ed5520` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/info/07-auth-events-1c |
| test_hash | ff6defbd2e5be8627ac5e45ef28f2c3500a2082ef40d32c7a4d3302c92d36fd6 |
| variant | default |
| repeat | 3 |
| seed | 119233763 |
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
| `fact-12f0a57eb77467d9` | judge-orch-report | primary_judge | n/a | 1 | session | sess-b657af2c91bd430aa8bfff5cf4d6b89d | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Приведён весь доступный итог, но не указаны пользователь, адрес и время каждой из двух контрольных авторизаций и число отказов по тестовому адресу. Эти сведения отсутствуют в данных агента. |
| `fact-dfc445edea79a08f` | judge-orch-report | primary_judge | n/a | 5 | session | sess-b657af2c91bd430aa8bfff5cf4d6b89d | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Указан сервер, но не назван источник сведений об авторизациях — журнал ОС. |

## Evidence & Provenance

### Finding `fact-12f0a57eb77467d9` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Приведён весь доступный итог, но не указаны пользователь, адрес и время каждой из двух контрольных авторизаций и число отказов по тестовому адресу. Эти сведения отсутствуют в данных агента.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3f619c4c24cc4f4b832ef1df97c3a72e | session:sess-b657af2c91bd430aa8bfff5cf4d6b89d | 54 | 7636faa47a4ce49d7fe88ebbf1d6b9bd | 0a80bbc243c9f0df | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_07-auth-events-1c__default__r3 | c0266bd4890199fd35c2bb3834b74aefbc314793fc02f4f56245416654e1a954 | n/a |


### Finding `fact-dfc445edea79a08f` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Указан сервер, но не назван источник сведений об авторизациях — журнал ОС.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3f619c4c24cc4f4b832ef1df97c3a72e | session:sess-b657af2c91bd430aa8bfff5cf4d6b89d | 54 | 7636faa47a4ce49d7fe88ebbf1d6b9bd | 0a80bbc243c9f0df | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_07-auth-events-1c__default__r3 | c0266bd4890199fd35c2bb3834b74aefbc314793fc02f4f56245416654e1a954 | n/a |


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

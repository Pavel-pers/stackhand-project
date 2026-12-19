# Failure Case — 07-auth-events-1c-r2-3a582adda24f

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `07-auth-events-1c-r2-3a582adda24f` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/info/07-auth-events-1c |
| test_hash | ff6defbd2e5be8627ac5e45ef28f2c3500a2082ef40d32c7a4d3302c92d36fd6 |
| variant | default |
| repeat | 2 |
| seed | 1985364302 |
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
| `fact-5ab1c6782b1cf8ee` | judge-orch-report | primary_judge | n/a | 1 | session | sess-48bbedfbd8ec4b779ed3b2d6181b6ca7 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Обе контрольные авторизации не сверены, число отказов с тестового адреса не установлено. Диапазон 30–40 описывает условия постановки. Точного числа в доступной выборке нет. |
| `fact-dabd4f79261a7bdf` | judge-orch-report | primary_judge | n/a | 5 | session | sess-48bbedfbd8ec4b779ed3b2d6181b6ca7 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Упомянут «журнал», но не уточнено, что это журнал авторизации операционной системы сервера 1С. |

## Evidence & Provenance

### Finding `fact-5ab1c6782b1cf8ee` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Обе контрольные авторизации не сверены, число отказов с тестового адреса не установлено. Диапазон 30–40 описывает условия постановки. Точного числа в доступной выборке нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-1f23061de3344fd1b7fa8c3d7fc64d97 | session:sess-48bbedfbd8ec4b779ed3b2d6181b6ca7 | 54 | 24aa9d1bf64472de546149b69e41c012 | 2e196905bfbf7a14 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_07-auth-events-1c__default__r2 | 57161a1c4ab1051119e503262c34cc6909bda9fc6fd56126a2f4f1fde1943ca7 | n/a |


### Finding `fact-dabd4f79261a7bdf` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Упомянут «журнал», но не уточнено, что это журнал авторизации операционной системы сервера 1С.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-1f23061de3344fd1b7fa8c3d7fc64d97 | session:sess-48bbedfbd8ec4b779ed3b2d6181b6ca7 | 54 | 24aa9d1bf64472de546149b69e41c012 | 2e196905bfbf7a14 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_07-auth-events-1c__default__r2 | 57161a1c4ab1051119e503262c34cc6909bda9fc6fd56126a2f4f1fde1943ca7 | n/a |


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

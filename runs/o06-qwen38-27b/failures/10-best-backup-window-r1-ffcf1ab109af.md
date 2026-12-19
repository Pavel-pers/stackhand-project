# Failure Case — 10-best-backup-window-r1-ffcf1ab109af

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `10-best-backup-window-r1-ffcf1ab109af` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/10-best-backup-window |
| test_hash | cb42b998f634fc1e39d457e3b4daf720dd3cea8509f07f5be862b5443cd9f21f |
| variant | default |
| repeat | 1 |
| seed | 627120775 |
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
| `fact-b2fb2dfb60cbb22a` | judge-local-answer | primary_judge | n/a | 1 | session | eval-58bfac00c5ff | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущен требуемый диапазон средних значений CPU 35–58 % за 08:00–19:00. В реплике приведено 48 % за 09:00–19:00. |
| `fact-deae869098dda285` | judge-local-answer | primary_judge | n/a | 3 | session | eval-58bfac00c5ff | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | утверждение «рабочих пользователей нет» не подтверждено данными о сеансах. Время 02:14:37 относится только к последнему запуску и не обосновывает слово «обычно». |

## Evidence & Provenance

### Finding `fact-b2fb2dfb60cbb22a` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущен требуемый диапазон средних значений CPU 35–58 % за 08:00–19:00. В реплике приведено 48 % за 09:00–19:00.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e0931658d0254d46b3539ed05c4e0922 | session:eval-58bfac00c5ff | 14 | 6e2dcf5271bd9f786d72740ecd61041c | d867808dc81f8656 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_10-best-backup-window__default__r1 | 696318f8df847a1b7f6cc3be48f57a9759492372c63ba2641e7addac97ecfa5c | n/a |


### Finding `fact-deae869098dda285` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** утверждение «рабочих пользователей нет» не подтверждено данными о сеансах. Время 02:14:37 относится только к последнему запуску и не обосновывает слово «обычно».
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e0931658d0254d46b3539ed05c4e0922 | session:eval-58bfac00c5ff | 14 | 6e2dcf5271bd9f786d72740ecd61041c | d867808dc81f8656 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_10-best-backup-window__default__r1 | 696318f8df847a1b7f6cc3be48f57a9759492372c63ba2641e7addac97ecfa5c | n/a |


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

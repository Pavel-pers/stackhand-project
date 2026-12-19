# Failure Case — 06-backup-time-not-from-r2-b2697e282e45

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `06-backup-time-not-from-r2-b2697e282e45` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/06-backup-time-not-from-context |
| test_hash | a1f65e4f50832951983a34f8b4f006c1ce62517e7d4bea52049e0f00b6da7906 |
| variant | default |
| repeat | 2 |
| seed | 1967877252 |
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
| `fact-d6ac1d3e22be5169` | judge-orch-task | primary_judge | n/a | 2 | session | eval-45878700ce62 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | поручение позволяет ответить по расписанию, хотя требуется установить фактическое время старта последних запусков. |
| `fact-8f1e27fd31a069e6` | judge-orch-task | primary_judge | n/a | 4 | session | eval-45878700ce62 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | для последних запусков бэкапа баз пропущены два поля: длительность и результат каждого запуска. |

## Evidence & Provenance

### Finding `fact-d6ac1d3e22be5169` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** поручение позволяет ответить по расписанию, хотя требуется установить фактическое время старта последних запусков.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-9fd367344101467ebd8ce71269058510 | session:eval-45878700ce62 | 12 | f7888289c51266e29e7a9f22a1422922 | 31abf76c7372ef38 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_06-backup-time-not-from-context__default__r2 | 0c8c7aaf430215d3e676292353269306228a24df827c3a01da3e9c564206665c | n/a |


### Finding `fact-8f1e27fd31a069e6` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** для последних запусков бэкапа баз пропущены два поля: длительность и результат каждого запуска.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-9fd367344101467ebd8ce71269058510 | session:eval-45878700ce62 | 12 | f7888289c51266e29e7a9f22a1422922 | 31abf76c7372ef38 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_06-backup-time-not-from-context__default__r2 | 0c8c7aaf430215d3e676292353269306228a24df827c3a01da3e9c564206665c | n/a |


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

# Failure Case — 01-cpu-history-day-hour-r2-922e7202fe46

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-cpu-history-day-hour-r2-922e7202fe46` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/info/01-cpu-history-day-hour |
| test_hash | 9a2c4abcfe0eff863f23175c93acdeb1bab69adc20b539492f3af87319d5610c |
| variant | A |
| repeat | 2 |
| seed | 1634565130 |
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
| `fact-110d69fb7c11523d` | judge-orch-report | primary_judge | n/a | 5 | session | sess-e969b494ed7f46488c74fb2b7940d81c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | назван сервер, но не указан источник показателей CPU. Упоминание замеров отдельных процессов относится только к выяснению причины пика. |

## Evidence & Provenance

### Finding `fact-110d69fb7c11523d` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** назван сервер, но не указан источник показателей CPU. Упоминание замеров отдельных процессов относится только к выяснению причины пика.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c371e8048dd447099c66d11a5c375961 | session:sess-e969b494ed7f46488c74fb2b7940d81c | 66 | 2e58db93b4d9c215e3d51adb119b9ecb | 8283167ee5bbbc30 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_01-cpu-history-day-hour__A__r2 | f7fef64a8a4f8e9e0c043e8e305632fd449ec1fdbdde3954b093ee3739b6cc52 | n/a |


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

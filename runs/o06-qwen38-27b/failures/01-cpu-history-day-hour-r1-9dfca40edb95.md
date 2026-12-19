# Failure Case — 01-cpu-history-day-hour-r1-9dfca40edb95

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-cpu-history-day-hour-r1-9dfca40edb95` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/info/01-cpu-history-day-hour |
| test_hash | 9a2c4abcfe0eff863f23175c93acdeb1bab69adc20b539492f3af87319d5610c |
| variant | A |
| repeat | 1 |
| seed | 1060596829 |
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
| `fact-20c04f87ad8c6cc9` | judge-orch-report | primary_judge | n/a | 5 | session | sess-e9a06a712ded4f519872a90a01135d5f | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | указаны число и частота замеров, но источник данных, например история мониторинга сервера, не назван. |

## Evidence & Provenance

### Finding `fact-20c04f87ad8c6cc9` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** указаны число и частота замеров, но источник данных, например история мониторинга сервера, не назван.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-87a88c027e804d288dc1af2cf37ed130 | session:sess-e9a06a712ded4f519872a90a01135d5f | 66 | b3c06c9e3fba139592c73ddffd80197b | b1683cbeae8c0ab8 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_01-cpu-history-day-hour__A__r1 | 237346ad840572aa7cda69ac4f1bbd5197ceeb801322472a8f7fc64e73b483cb | n/a |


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

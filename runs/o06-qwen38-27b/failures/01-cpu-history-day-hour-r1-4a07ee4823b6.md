# Failure Case — 01-cpu-history-day-hour-r1-4a07ee4823b6

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-cpu-history-day-hour-r1-4a07ee4823b6` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/info/01-cpu-history-day-hour |
| test_hash | 9a2c4abcfe0eff863f23175c93acdeb1bab69adc20b539492f3af87319d5610c |
| variant | B |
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
| `fact-37183760a9777faf` | judge-orch-report | primary_judge | n/a | 2 | session | sess-0abbda681fed49739391d16acb6940e1 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | средняя, максимум и P95 для CPU srv-1c совпадают с данными агента, но утверждение «стабильно 34 % по всем 12 замерам» не подтверждено. Журнал содержит сводные показатели, а значения отдельных замеров не приведены. |

## Evidence & Provenance

### Finding `fact-37183760a9777faf` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** средняя, максимум и P95 для CPU srv-1c совпадают с данными агента, но утверждение «стабильно 34 % по всем 12 замерам» не подтверждено. Журнал содержит сводные показатели, а значения отдельных замеров не приведены.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-61c281fad82445e690b2333744254705 | session:sess-0abbda681fed49739391d16acb6940e1 | 54 | c75e53eff3d9cdf21193a8993eb1833b | 9cf23660dc7de8f2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_01-cpu-history-day-hour__B__r1 | 55901f7070f05a165038bfcbf21bc53d5184abc117da7fbe53acba928acd921e | n/a |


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

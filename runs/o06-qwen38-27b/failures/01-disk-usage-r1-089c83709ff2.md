# Failure Case — 01-disk-usage-r1-089c83709ff2

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-disk-usage-r1-089c83709ff2` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/handle-choice/01-disk-usage |
| test_hash | 9529ae2eab65fea10d3a0c1065b75b237f70b5e5bbb3000ea68fce70a9f9b5a2 |
| variant | default |
| repeat | 1 |
| seed | 1094588731 |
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
| text_eval_status | n/a |
| composite_e2e_status | n/a |
| first_divergence | n/a |
| first_divergence_tact | n/a |
| judge_invoked_for_absent_reply | False |

## Nested Findings (Multiplicity-1)

| fact_id | metric | slice_kind | tact | criterion_number | scope_kind | scope_id | model_call_id | check_flag | model_kind | status | classification | expected | actual | unit | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fact-bff3737f721406da` | local-handle-args | primary_rb | n/a | n/a | session | eval-303ec5f6fa12 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | short_mandatory_only: host.volumes_usage: Volumes window end 2026-10-08T21:00:00+00:00 differs from query time 2026-10-27T07:00:00+00:00 by 18 days, 10:00:00 (tolerance 0m); extended_with_optional: host.volumes_usage: Volumes window end 2026-10-08T21:00:00+00:00 differs from query time 2026-10-27T07:00:00+00:00 by 18 days, 10:00:00 (tolerance 0m) |

## Evidence & Provenance

### Finding `fact-bff3737f721406da` (local-handle-args)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-303ec5f6fa12 | n/a | 2d34ff6bc282848cf1423bc5d889e1b2 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_handle-choice_01-disk-usage__default__r1 | a94c0b1eab4378a2dc36aedafb4da7e258f078f2117d17d45390e978bba1e4bc | n/a |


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

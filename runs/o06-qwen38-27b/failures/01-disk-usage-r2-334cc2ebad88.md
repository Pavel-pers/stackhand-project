# Failure Case — 01-disk-usage-r2-334cc2ebad88

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-disk-usage-r2-334cc2ebad88` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/handle-choice/01-disk-usage |
| test_hash | 9529ae2eab65fea10d3a0c1065b75b237f70b5e5bbb3000ea68fce70a9f9b5a2 |
| variant | default |
| repeat | 2 |
| seed | 1227024840 |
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
| `fact-b2af99d760debd0b` | local-handle-args | primary_rb | n/a | n/a | session | eval-4307cf7fa0ed | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | short_mandatory_only: host.volumes_usage: Volumes window end 2026-11-07T21:00:00+00:00 differs from query time 2026-10-27T07:00:00+00:00 by 11 days, 14:00:00 (tolerance 0m); extended_with_optional: host.volumes_usage: Volumes window end 2026-11-07T21:00:00+00:00 differs from query time 2026-10-27T07:00:00+00:00 by 11 days, 14:00:00 (tolerance 0m) |

## Evidence & Provenance

### Finding `fact-b2af99d760debd0b` (local-handle-args)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-4307cf7fa0ed | n/a | d026b5a781d51e7c70af80aec8a30b3b | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_handle-choice_01-disk-usage__default__r2 | 5f120452878b4a291f77ba4d0460780afada42ffc789d1d882c5ab7c0c24de22 | n/a |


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

# Failure Case — 02-metric-not-logged-r3-6bb2464e6329

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-metric-not-logged-r3-6bb2464e6329` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/data-mismatch/02-metric-not-logged |
| test_hash | 5af429f5400100ee13779cbed44a3847b985abc015c5db58d433690626290405 |
| variant | default |
| repeat | 3 |
| seed | 1589222656 |
| bucket | main |
| status | fail |
| overall_task_outcome | fail |
| build_version | 9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e |
| expected_branch | n/a |
| user_impact | n/a |

## Verdict Decomposition

| component | value |
| --- | --- |
| state_status | fail |
| text_eval_status | n/a |
| composite_e2e_status | fail |
| first_divergence | n/a |
| first_divergence_tact | n/a |
| judge_invoked_for_absent_reply | False |

## Nested Findings (Multiplicity-1)

| fact_id | metric | slice_kind | tact | criterion_number | scope_kind | scope_id | model_call_id | check_flag | model_kind | status | classification | expected | actual | unit | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fact-654be47fd536bc57` | e2e-expected-state | e2e_state | n/a | n/a | session | sess-f68e7f0df72744d8a2d08c6571140bc7 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Proven chain break before mandatory final reply (closed_reason=None, actions=['ask-user']) |

## Evidence & Provenance

### Finding `fact-654be47fd536bc57` (e2e-expected-state)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:sess-f68e7f0df72744d8a2d08c6571140bc7 | n/a | d7f7a27d1aed0f2099c227e2249f4e60 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_data-mismatch_02-metric-not-logged__default__r3 | a874e077e67668b82b41c2d87b61d9835a77a076fe72d3db131f290d03170c29 | n/a |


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

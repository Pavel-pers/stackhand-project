# Failure Case — 02-decline-then-qa-r1-7e2650331a22

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-decline-then-qa-r1-7e2650331a22` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/curator/rewrite/02-decline-then-qa |
| test_hash | de1245e4ed19a3043d07220df8970da567af50e88ed77ad5c3817dfcdb4b5597 |
| variant | A |
| repeat | 1 |
| seed | 9432165 |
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
| `fact-39581dfdff0f1f95` | cur-conflict | primary_rb | n/a | n/a | session | eval-b474c29b8d5c | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | False positive curator QA on consistent servers |

## Evidence & Provenance

### Finding `fact-39581dfdff0f1f95` (cur-conflict)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-b474c29b8d5c | n/a | e9cc92d3edd71835aa56a5b1a546455a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_curator_rewrite_02-decline-then-qa__A__r1 | 9a4ee5a0029fff2c410c4254b9e67f21e8ba5144b4e0d3441157c1997539f419 | n/a |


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

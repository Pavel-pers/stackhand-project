# Failure Case — 02-decline-then-qa-r2-e8e0e9e2bdd4

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-decline-then-qa-r2-e8e0e9e2bdd4` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/curator/rewrite/02-decline-then-qa |
| test_hash | de1245e4ed19a3043d07220df8970da567af50e88ed77ad5c3817dfcdb4b5597 |
| variant | B |
| repeat | 2 |
| seed | 1932125608 |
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
| `fact-9e6089a5563dcec0` | cur-conflict | primary_rb | n/a | n/a | session | eval-c7b62be0429d | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | False positive curator QA on consistent servers |

## Evidence & Provenance

### Finding `fact-9e6089a5563dcec0` (cur-conflict)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-c7b62be0429d | n/a | 8e57c3815788ffc3012007cafa15471d | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_curator_rewrite_02-decline-then-qa__B__r2 | 19a72510d274451e87eb41cd34a18285a8845004cb84eca717af846ae9fd8ca8 | n/a |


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

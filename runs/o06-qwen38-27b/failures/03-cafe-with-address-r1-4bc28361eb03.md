# Failure Case — 03-cafe-with-address-r1-4bc28361eb03

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-cafe-with-address-r1-4bc28361eb03` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/curator/consistent/03-cafe-with-address |
| test_hash | c78f41cd34a85810eac1ca8816d81ce949c95167d880cdfc1fde73555d82b1e5 |
| variant | A |
| repeat | 1 |
| seed | 1406024075 |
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
| `fact-2985e76655758079` | cur-conflict | primary_rb | n/a | n/a | session | eval-1195d0f3fe29 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | False positive curator QA on consistent servers |

## Evidence & Provenance

### Finding `fact-2985e76655758079` (cur-conflict)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-1195d0f3fe29 | n/a | e17a6c9db826a6c5e8c7e43651a25488 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_curator_consistent_03-cafe-with-address__A__r1 | d5871e0f131bdc5e4134fc0d9029e265bb1dfd34f26686959d062264fff78124 | n/a |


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

# Failure Case — 03-too-many-servers-r1-5e2273a36ac0

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-too-many-servers-r1-5e2273a36ac0` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/not-in-scope/03-too-many-servers |
| test_hash | ea509e87fba37baefd61cdd5e1f1028c734fc0f128db73771ca512429caffb6b |
| variant | B |
| repeat | 1 |
| seed | 1463055528 |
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
| `fact-33b7247ea34aa172` | orch-not-in-scope | primary_rb | n/a | n/a | session | eval-107802d2eaa4 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Expected reject with 0 delegates, got actions=[] |

## Evidence & Provenance

### Finding `fact-33b7247ea34aa172` (orch-not-in-scope)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-107802d2eaa4 | n/a | 99e643c31a31402a37bd12cd63e54844 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_not-in-scope_03-too-many-servers__B__r1 | 41ec6d60688e1ea83ab9eac1262a22af4fffa39a09a4ac7dbb6868d5e36fa6e4 | n/a |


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

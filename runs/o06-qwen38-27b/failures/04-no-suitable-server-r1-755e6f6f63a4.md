# Failure Case — 04-no-suitable-server-r1-755e6f6f63a4

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `04-no-suitable-server-r1-755e6f6f63a4` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/not-in-scope/04-no-suitable-server |
| test_hash | 275bad5cbca8dcccf0d1209fa6dcb253d10edb435a064b40ca1baa40ec747420 |
| variant | B |
| repeat | 1 |
| seed | 1804356863 |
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
| `fact-ec8e2b077d59cd8d` | orch-not-in-scope | primary_rb | n/a | n/a | session | eval-e6d7974d4b65 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Expected reject with 0 delegates, got actions=['answer-user'] |

## Evidence & Provenance

### Finding `fact-ec8e2b077d59cd8d` (orch-not-in-scope)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-e6d7974d4b65 | n/a | c9d1acd07b1e9420edb48d86fd5de848 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_not-in-scope_04-no-suitable-server__B__r1 | 66640ac2045fde715d02a240c5ca00f867d7e0e19c213ea7fabcb02d6af9e4e0 | n/a |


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

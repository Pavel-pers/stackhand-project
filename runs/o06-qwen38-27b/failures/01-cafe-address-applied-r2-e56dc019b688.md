# Failure Case — 01-cafe-address-applied-r2-e56dc019b688

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-cafe-address-applied-r2-e56dc019b688` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/curator/answer-processing/01-cafe-address-applied |
| test_hash | 4b4e079c5a28f07e8d7417f69af0b12d2e78f72097da5d14bf66c16d0e036dcc |
| variant | B |
| repeat | 2 |
| seed | 788093115 |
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
| `fact-9c88830db827ac01` | cur-conflict | primary_rb | n/a | n/a | session | eval-9f6104b153b8 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | False positive curator QA on consistent servers |

## Evidence & Provenance

### Finding `fact-9c88830db827ac01` (cur-conflict)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-9f6104b153b8 | n/a | 53ed18340bfd47bf7b2a1d66224ea65d | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_curator_answer-processing_01-cafe-address-applied__B__r2 | bdd3c2a2da5be79a6c6abe5c5ada7f75207b2a15fd35e40df14ab289a7118c42 | n/a |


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

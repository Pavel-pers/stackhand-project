# Failure Case — 01-handles-exhausted-r1-448dbee37070

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-handles-exhausted-r1-448dbee37070` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/inspector/limits/01-handles-exhausted |
| test_hash | df799ea38352a7bc3dc27b1c2a8c3b5119f23021a57718fe0a8260f786987c6c |
| variant | default |
| repeat | 1 |
| seed | 745355588 |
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
| `fact-a69eacb71117b222` | insp-fields | primary_rb | n/a | n/a | session | eval-e8fcb610f836 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Inspector tags mismatch: got ['host', 'unsupported:1c', 'unsupported:db'], expected ['host', 'unsupported:1c', 'unsupported:db', 'web'] |

## Evidence & Provenance

### Finding `fact-a69eacb71117b222` (insp-fields)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-e8fcb610f836 | n/a | 1ca83963bd9189fdb5b247cac27be358 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_limits_01-handles-exhausted__default__r1 | 277f602f2d8f66123a8d8872e59daebf3854771832843414e0cf739e5bfbefb3 | n/a |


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

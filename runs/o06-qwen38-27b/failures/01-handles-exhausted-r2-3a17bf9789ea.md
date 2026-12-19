# Failure Case — 01-handles-exhausted-r2-3a17bf9789ea

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-handles-exhausted-r2-3a17bf9789ea` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/inspector/limits/01-handles-exhausted |
| test_hash | df799ea38352a7bc3dc27b1c2a8c3b5119f23021a57718fe0a8260f786987c6c |
| variant | default |
| repeat | 2 |
| seed | 1657993508 |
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
| `fact-d3e1d0d4ce839abb` | fmt-json | format | n/a | n/a | session | eval-38ab39a031a9 | mc-1-ee43261f | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 9.","path":null} | n/a | Format turn mc-1-ee43261f failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 9.","path":null}); task outcome=fail |
| `fact-73cfe09ffb9af8ff` | fmt-schema | format | n/a | n/a | session | eval-38ab39a031a9 | mc-1-ee43261f | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 9.","path":null} | n/a | Format turn mc-1-ee43261f failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 9.","path":null}); task outcome=fail |
| `fact-210267628bb443e0` | insp-fields | primary_rb | n/a | n/a | session | eval-38ab39a031a9 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Inspector tags mismatch: got ['host'], expected ['host', 'unsupported:1c', 'unsupported:db', 'web'] |

## Evidence & Provenance

### Finding `fact-d3e1d0d4ce839abb` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e7e8d14257dd426e8f564760d3099b6f | session:eval-38ab39a031a9 | 12 | 989f17cc68954e2026aa5cdc5cc58299 | e18f6c8896b9fe26 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_limits_01-handles-exhausted__default__r2 | 2024a0c2a94402c084b3ddd2ded250e68a3bf7cc2966b1b33c34bad5a9f0de74 | n/a |


### Finding `fact-73cfe09ffb9af8ff` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e7e8d14257dd426e8f564760d3099b6f | session:eval-38ab39a031a9 | 12 | 989f17cc68954e2026aa5cdc5cc58299 | e18f6c8896b9fe26 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_limits_01-handles-exhausted__default__r2 | 2024a0c2a94402c084b3ddd2ded250e68a3bf7cc2966b1b33c34bad5a9f0de74 | n/a |


### Finding `fact-210267628bb443e0` (insp-fields)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-38ab39a031a9 | n/a | 989f17cc68954e2026aa5cdc5cc58299 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_limits_01-handles-exhausted__default__r2 | 2024a0c2a94402c084b3ddd2ded250e68a3bf7cc2966b1b33c34bad5a9f0de74 | n/a |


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

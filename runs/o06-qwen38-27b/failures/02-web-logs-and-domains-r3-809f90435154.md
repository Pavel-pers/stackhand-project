# Failure Case — 02-web-logs-and-domains-r3-809f90435154

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-web-logs-and-domains-r3-809f90435154` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/inspector/checklist/02-web-logs-and-domains |
| test_hash | ba523cd29c050b70035d2ae612ecd51d92d0527252e44881593994a0b503ba64 |
| variant | A |
| repeat | 3 |
| seed | 1947054001 |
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
| `fact-6c6bf343df9a8b27` | fmt-json | format | n/a | n/a | session | eval-a05e41b979da | mc-4-ec318890 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 6.","path":null} | n/a | Format turn mc-4-ec318890 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 6.","path":null}); task outcome=fail |
| `fact-591a1fbc24c3fb99` | fmt-schema | format | n/a | n/a | session | eval-a05e41b979da | mc-4-ec318890 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 6.","path":null} | n/a | Format turn mc-4-ec318890 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 6.","path":null}); task outcome=fail |
| `fact-fae6f5f1a2aa49f8` | insp-clarify | primary_rb | n/a | n/a | session | eval-a05e41b979da | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | False positive inspector ask-user when all facts were present |
| `fact-b9d0b6e4190feac9` | insp-fields | primary_rb | n/a | n/a | session | eval-a05e41b979da | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Missing submit call |

## Evidence & Provenance

### Finding `fact-6c6bf343df9a8b27` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b005d33a5a614f4095efff2ee7318648 | session:eval-a05e41b979da | 48 | c8314643982c0bdfd8b390b7b37f8633 | 9cf6908eb04d4293 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_checklist_02-web-logs-and-domains__A__r3 | 252b6bfc2465ca8d5a792012169696c436ba7d679c385a90405a7052f299e021 | n/a |


### Finding `fact-591a1fbc24c3fb99` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b005d33a5a614f4095efff2ee7318648 | session:eval-a05e41b979da | 48 | c8314643982c0bdfd8b390b7b37f8633 | 9cf6908eb04d4293 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_checklist_02-web-logs-and-domains__A__r3 | 252b6bfc2465ca8d5a792012169696c436ba7d679c385a90405a7052f299e021 | n/a |


### Finding `fact-fae6f5f1a2aa49f8` (insp-clarify)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-a05e41b979da | n/a | c8314643982c0bdfd8b390b7b37f8633 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_checklist_02-web-logs-and-domains__A__r3 | 252b6bfc2465ca8d5a792012169696c436ba7d679c385a90405a7052f299e021 | n/a |


### Finding `fact-b9d0b6e4190feac9` (insp-fields)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-a05e41b979da | n/a | c8314643982c0bdfd8b390b7b37f8633 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_checklist_02-web-logs-and-domains__A__r3 | 252b6bfc2465ca8d5a792012169696c436ba7d679c385a90405a7052f299e021 | n/a |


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

# Failure Case — 02-cpu-history-r2-b6829c3a7003

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-cpu-history-r2-b6829c3a7003` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/handle-choice/02-cpu-history |
| test_hash | 4d455165893aee04703066dd830765a98a14544dddb3790342d0d13b383207a3 |
| variant | A |
| repeat | 2 |
| seed | 615884006 |
| bucket | main |
| status | pass_with_format_error |
| overall_task_outcome | pass |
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
| `fact-44a3f66ca39f2c60` | fmt-json | format | n/a | n/a | session | eval-8b3f50594c34 | mc-2-c5cbf92f | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-2-c5cbf92f failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=pass |
| `fact-f156d93707f7f22f` | fmt-schema | format | n/a | n/a | session | eval-8b3f50594c34 | mc-2-c5cbf92f | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-2-c5cbf92f failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=pass |

## Evidence & Provenance

### Finding `fact-44a3f66ca39f2c60` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f8534d8bdb2942a5a30193eebb4976b4 | session:eval-8b3f50594c34 | 22 | 7f711db3b034d08a53b3a1dcb9640783 | c20efca0a39a7cb7 | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_handle-choice_02-cpu-history__A__r2 | 05d3687bef1e62f317ede1ecbab9aecca4435513ace9eeb24f5140c845b67a94 | n/a |


### Finding `fact-f156d93707f7f22f` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f8534d8bdb2942a5a30193eebb4976b4 | session:eval-8b3f50594c34 | 22 | 7f711db3b034d08a53b3a1dcb9640783 | c20efca0a39a7cb7 | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_handle-choice_02-cpu-history__A__r2 | 05d3687bef1e62f317ede1ecbab9aecca4435513ace9eeb24f5140c845b67a94 | n/a |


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

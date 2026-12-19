# Failure Case — 04-backup-time-r2-24195aad5307

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `04-backup-time-r2-24195aad5307` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/handle-choice/04-backup-time |
| test_hash | cf49c9b192dcff170532b218c79d6a27869e458b71c63894b4ce1e2e957d3017 |
| variant | default |
| repeat | 2 |
| seed | 1682447839 |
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
| `fact-7840d436d62c96b8` | fmt-json | format | n/a | n/a | session | eval-83266565beb2 | mc-1-b549f9b7 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-1-b549f9b7 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=pass |
| `fact-4441e553a6aabf81` | fmt-schema | format | n/a | n/a | session | eval-83266565beb2 | mc-1-b549f9b7 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-1-b549f9b7 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=pass |

## Evidence & Provenance

### Finding `fact-7840d436d62c96b8` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-1687d5eae43a41e8b93c87ea54c34733 | session:eval-83266565beb2 | 10 | bb78be6ed5d5a8494e86da3bb2f54fc2 | 25674fdafca6b5bb | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_handle-choice_04-backup-time__default__r2 | 6d696e6451de630a4a2c6f55ace9a6e5263bb71b6ee766030eb6adc1cc378f27 | n/a |


### Finding `fact-4441e553a6aabf81` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-1687d5eae43a41e8b93c87ea54c34733 | session:eval-83266565beb2 | 10 | bb78be6ed5d5a8494e86da3bb2f54fc2 | 25674fdafca6b5bb | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_handle-choice_04-backup-time__default__r2 | 6d696e6451de630a4a2c6f55ace9a6e5263bb71b6ee766030eb6adc1cc378f27 | n/a |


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

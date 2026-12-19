# Failure Case — 12-best-backup-window-r1-058047a0e5d0

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `12-best-backup-window-r1-058047a0e5d0` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/handle-choice/12-best-backup-window |
| test_hash | 9b06b6673a5b708c92bbe4db84f5d186d0e64aebb928f62c5f98611b125730d7 |
| variant | default |
| repeat | 1 |
| seed | 2113333041 |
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
| `fact-3d4409c4d9ae0f3e` | fmt-json | format | n/a | n/a | session | eval-6610338e54aa | mc-1-02fc8e9d | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-1-02fc8e9d failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=pass |
| `fact-bf39d8c1c7632134` | fmt-schema | format | n/a | n/a | session | eval-6610338e54aa | mc-1-02fc8e9d | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-1-02fc8e9d failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=pass |

## Evidence & Provenance

### Finding `fact-3d4409c4d9ae0f3e` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-0a75489176a540a1a1ebe570c2eb6706 | session:eval-6610338e54aa | 10 | 6e3a169e253db413f88e7b190d9b9be0 | 994886dc55912802 | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_handle-choice_12-best-backup-window__default__r1 | 3edb54b1a4b42e903fe59e0409049658f854611733cb4d7ffd3de0de6c2482b3 | n/a |


### Finding `fact-bf39d8c1c7632134` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-0a75489176a540a1a1ebe570c2eb6706 | session:eval-6610338e54aa | 10 | 6e3a169e253db413f88e7b190d9b9be0 | 994886dc55912802 | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_handle-choice_12-best-backup-window__default__r1 | 3edb54b1a4b42e903fe59e0409049658f854611733cb4d7ffd3de0de6c2482b3 | n/a |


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

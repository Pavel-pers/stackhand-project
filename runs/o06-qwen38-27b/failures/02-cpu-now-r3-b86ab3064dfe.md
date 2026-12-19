# Failure Case — 02-cpu-now-r3-b86ab3064dfe

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-cpu-now-r3-b86ab3064dfe` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/info/02-cpu-now |
| test_hash | bd8df8e69cbdd642e0aaae2ea541422dc24ab2d0bf0f7ff414255027e3ec69f3 |
| variant | default |
| repeat | 3 |
| seed | 1497598832 |
| bucket | main |
| status | fail |
| overall_task_outcome | fail |
| build_version | 9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e |
| expected_branch | n/a |
| user_impact | n/a |

## Verdict Decomposition

| component | value |
| --- | --- |
| state_status | fail |
| text_eval_status | n/a |
| composite_e2e_status | fail |
| first_divergence | n/a |
| first_divergence_tact | n/a |
| judge_invoked_for_absent_reply | False |

## Nested Findings (Multiplicity-1)

| fact_id | metric | slice_kind | tact | criterion_number | scope_kind | scope_id | model_call_id | check_flag | model_kind | status | classification | expected | actual | unit | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fact-2e442b937155a3d6` | e2e-expected-state | e2e_state | n/a | n/a | session | sess-974dcc3d43cd4a04adcd172954c252cb | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Proven chain break before mandatory final reply (closed_reason=None, actions=['host.now_resources', 'host.process_top', 'escalate', 'delegate', 'ask-user']) |
| `fact-efae5ff02a9a7ccf` | fmt-json | format | n/a | n/a | session | sess-974dcc3d43cd4a04adcd172954c252cb | mc-11a06087884e4edf8f306aebc52f9661 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-11a06087884e4edf8f306aebc52f9661 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-61aa2d0f5075ab13` | fmt-schema | format | n/a | n/a | session | sess-974dcc3d43cd4a04adcd172954c252cb | mc-11a06087884e4edf8f306aebc52f9661 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-11a06087884e4edf8f306aebc52f9661 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |

## Evidence & Provenance

### Finding `fact-2e442b937155a3d6` (e2e-expected-state)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:sess-974dcc3d43cd4a04adcd172954c252cb | n/a | db6f7d505d4fbec7bbd0740d559afaab | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_02-cpu-now__default__r3 | 9f77fc34317fed61e957d71d6a648e8474d506e30fde468fcb492f48db65faf9 | n/a |


### Finding `fact-efae5ff02a9a7ccf` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-6e27bbc8ea6743e390985d23f520c0e4 | session:sess-974dcc3d43cd4a04adcd172954c252cb | 26 | db6f7d505d4fbec7bbd0740d559afaab | d389d3943c614ac7 | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_02-cpu-now__default__r3 | 9f77fc34317fed61e957d71d6a648e8474d506e30fde468fcb492f48db65faf9 | n/a |


### Finding `fact-61aa2d0f5075ab13` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-6e27bbc8ea6743e390985d23f520c0e4 | session:sess-974dcc3d43cd4a04adcd172954c252cb | 26 | db6f7d505d4fbec7bbd0740d559afaab | d389d3943c614ac7 | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_02-cpu-now__default__r3 | 9f77fc34317fed61e957d71d6a648e8474d506e30fde468fcb492f48db65faf9 | n/a |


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

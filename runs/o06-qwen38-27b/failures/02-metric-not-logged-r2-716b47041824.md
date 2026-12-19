# Failure Case — 02-metric-not-logged-r2-716b47041824

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-metric-not-logged-r2-716b47041824` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/data-mismatch/02-metric-not-logged |
| test_hash | 5af429f5400100ee13779cbed44a3847b985abc015c5db58d433690626290405 |
| variant | default |
| repeat | 2 |
| seed | 1989243309 |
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
| `fact-9a32ce115e898f03` | e2e-expected-state | e2e_state | n/a | n/a | session | sess-30f9d34581604e2fa61245bd464818bc | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Proven chain break before mandatory final reply (closed_reason=None, actions=['host.now_inventory', 'answer', 'delegate', 'ask-user']) |
| `fact-4835f3b6da154f4b` | fmt-json | format | n/a | n/a | session | sess-30f9d34581604e2fa61245bd464818bc | mc-ec573c5f1ddb41a7930dcde32540b5a5 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-ec573c5f1ddb41a7930dcde32540b5a5 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-657b08676ff4c7ab` | fmt-schema | format | n/a | n/a | session | sess-30f9d34581604e2fa61245bd464818bc | mc-ec573c5f1ddb41a7930dcde32540b5a5 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-ec573c5f1ddb41a7930dcde32540b5a5 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |

## Evidence & Provenance

### Finding `fact-9a32ce115e898f03` (e2e-expected-state)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:sess-30f9d34581604e2fa61245bd464818bc | n/a | d13823da89317d6d308b1ef7ab592559 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_data-mismatch_02-metric-not-logged__default__r2 | 5df6d3876a7009484168858528edf44aec814c5b46bf215566912da6ea300d66 | n/a |


### Finding `fact-4835f3b6da154f4b` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-75ea9255bf794e889bac5bf54d743837 | session:sess-30f9d34581604e2fa61245bd464818bc | 26 | d13823da89317d6d308b1ef7ab592559 | 9d3eea59e02a4779 | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_data-mismatch_02-metric-not-logged__default__r2 | 5df6d3876a7009484168858528edf44aec814c5b46bf215566912da6ea300d66 | n/a |


### Finding `fact-657b08676ff4c7ab` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-75ea9255bf794e889bac5bf54d743837 | session:sess-30f9d34581604e2fa61245bd464818bc | 26 | d13823da89317d6d308b1ef7ab592559 | 9d3eea59e02a4779 | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_data-mismatch_02-metric-not-logged__default__r2 | 5df6d3876a7009484168858528edf44aec814c5b46bf215566912da6ea300d66 | n/a |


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

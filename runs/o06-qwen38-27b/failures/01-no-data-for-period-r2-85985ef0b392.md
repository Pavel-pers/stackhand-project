# Failure Case — 01-no-data-for-period-r2-85985ef0b392

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-no-data-for-period-r2-85985ef0b392` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/data-mismatch/01-no-data-for-period |
| test_hash | 2fd38dd7e0f3bb3d07491786c4d798076a6cdffdfa404b0b661c45b57cffa6ea |
| variant | default |
| repeat | 2 |
| seed | 536207268 |
| bucket | main |
| status | pass_with_format_error |
| overall_task_outcome | pass |
| build_version | 9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e |
| expected_branch | n/a |
| user_impact | n/a |

## Verdict Decomposition

| component | value |
| --- | --- |
| state_status | pass |
| text_eval_status | pass |
| composite_e2e_status | pass |
| first_divergence | n/a |
| first_divergence_tact | n/a |
| judge_invoked_for_absent_reply | False |

## Nested Findings (Multiplicity-1)

| fact_id | metric | slice_kind | tact | criterion_number | scope_kind | scope_id | model_call_id | check_flag | model_kind | status | classification | expected | actual | unit | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fact-3ad96facaab5ee26` | fmt-json | format | n/a | n/a | session | sess-569f8ef583a24bf49b7532b42dc096cc | mc-a31124b898d746b19a4800a5921edfce | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-a31124b898d746b19a4800a5921edfce failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=pass |
| `fact-b08c8fbc71166ca2` | fmt-schema | format | n/a | n/a | session | sess-569f8ef583a24bf49b7532b42dc096cc | mc-a31124b898d746b19a4800a5921edfce | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-a31124b898d746b19a4800a5921edfce failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=pass |

## Evidence & Provenance

### Finding `fact-3ad96facaab5ee26` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-801f8f47978049afaa57041c1b98463c | session:sess-569f8ef583a24bf49b7532b42dc096cc | 26 | 6ade08fcdc849b1f508ae401e67eb9a2 | c1718a89faec415a | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_data-mismatch_01-no-data-for-period__default__r2 | 434f195452cbb3fac34aadd75d1716b82113108e6fbae74f0357241423278ec4 | n/a |


### Finding `fact-b08c8fbc71166ca2` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-801f8f47978049afaa57041c1b98463c | session:sess-569f8ef583a24bf49b7532b42dc096cc | 26 | 6ade08fcdc849b1f508ae401e67eb9a2 | c1718a89faec415a | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_data-mismatch_01-no-data-for-period__default__r2 | 434f195452cbb3fac34aadd75d1716b82113108e6fbae74f0357241423278ec4 | n/a |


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

# Failure Case — 01-no-data-for-period-r3-b17712e4110f

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-no-data-for-period-r3-b17712e4110f` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/data-mismatch/01-no-data-for-period |
| test_hash | 2fd38dd7e0f3bb3d07491786c4d798076a6cdffdfa404b0b661c45b57cffa6ea |
| variant | default |
| repeat | 3 |
| seed | 1248644498 |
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
| `fact-702765caa3f6d864` | fmt-json | format | n/a | n/a | session | sess-545802f348be4b91b166471a84508efa | mc-f8a6dbe3074944888cb416466b9af5cf | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-f8a6dbe3074944888cb416466b9af5cf failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=pass |
| `fact-ef7c778d48f870bb` | fmt-schema | format | n/a | n/a | session | sess-545802f348be4b91b166471a84508efa | mc-f8a6dbe3074944888cb416466b9af5cf | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-f8a6dbe3074944888cb416466b9af5cf failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=pass |

## Evidence & Provenance

### Finding `fact-702765caa3f6d864` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-36b3f6037f46494d94b50313d01efc51 | session:sess-545802f348be4b91b166471a84508efa | 26 | dc9434d82c567be4a44aabaab6dc6ef4 | 106ee4092b37304c | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_data-mismatch_01-no-data-for-period__default__r3 | 0e233b391d5c1d227488346229cd92e0c52c64ae05aac78aca974a53f5816e33 | n/a |


### Finding `fact-ef7c778d48f870bb` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-36b3f6037f46494d94b50313d01efc51 | session:sess-545802f348be4b91b166471a84508efa | 26 | dc9434d82c567be4a44aabaab6dc6ef4 | 106ee4092b37304c | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_data-mismatch_01-no-data-for-period__default__r3 | 0e233b391d5c1d227488346229cd92e0c52c64ae05aac78aca974a53f5816e33 | n/a |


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

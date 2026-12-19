# Failure Case — 01-no-data-for-period-r1-522484576849

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-no-data-for-period-r1-522484576849` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/data-mismatch/01-no-data-for-period |
| test_hash | 2fd38dd7e0f3bb3d07491786c4d798076a6cdffdfa404b0b661c45b57cffa6ea |
| variant | default |
| repeat | 1 |
| seed | 227376624 |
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
| `fact-2258816f6560eb5b` | fmt-json | format | n/a | n/a | session | sess-dc9e8bb525af4b9b8f820e745ff5859c | mc-9efc3ccecf18448fb9e709ab8f1ffc34 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-9efc3ccecf18448fb9e709ab8f1ffc34 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=pass |
| `fact-0e58c65f43e1f91a` | fmt-schema | format | n/a | n/a | session | sess-dc9e8bb525af4b9b8f820e745ff5859c | mc-9efc3ccecf18448fb9e709ab8f1ffc34 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-9efc3ccecf18448fb9e709ab8f1ffc34 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=pass |

## Evidence & Provenance

### Finding `fact-2258816f6560eb5b` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-392e6412dc3549c1bee960201e99d8e9 | session:sess-dc9e8bb525af4b9b8f820e745ff5859c | 26 | f44aa8caf6e0edb4d08aa0e77a844029 | f6e108333251e7b5 | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_data-mismatch_01-no-data-for-period__default__r1 | e0db1591300e5ad319c1a4b6d9c7a559499f3c76d0976900378b46936642cccb | n/a |


### Finding `fact-0e58c65f43e1f91a` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-392e6412dc3549c1bee960201e99d8e9 | session:sess-dc9e8bb525af4b9b8f820e745ff5859c | 26 | f44aa8caf6e0edb4d08aa0e77a844029 | f6e108333251e7b5 | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_data-mismatch_01-no-data-for-period__default__r1 | e0db1591300e5ad319c1a4b6d9c7a559499f3c76d0976900378b46936642cccb | n/a |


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

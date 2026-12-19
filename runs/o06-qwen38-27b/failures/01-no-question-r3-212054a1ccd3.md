# Failure Case — 01-no-question-r3-212054a1ccd3

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-no-question-r3-212054a1ccd3` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/1c-site/01-no-question |
| test_hash | cb8a93bdff8960312c69df7012338825dac4c5367b5393acd50d801d54a63757 |
| variant | srv-1c |
| repeat | 3 |
| seed | 448443899 |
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
| `fact-0de2246bd6474b2f` | fmt-json | format | n/a | n/a | session | sess-6a6ede48f1b34675bb1402b9f59175b4 | mc-c345ffd81b4f49ed923a77659c43ae1c | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-c345ffd81b4f49ed923a77659c43ae1c failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=pass |
| `fact-4a6ed0ba2adf2a7d` | fmt-schema | format | n/a | n/a | session | sess-6a6ede48f1b34675bb1402b9f59175b4 | mc-c345ffd81b4f49ed923a77659c43ae1c | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-c345ffd81b4f49ed923a77659c43ae1c failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=pass |

## Evidence & Provenance

### Finding `fact-0de2246bd6474b2f` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ba6e087b017e42c0a8d1d251499b7671 | session:sess-6a6ede48f1b34675bb1402b9f59175b4 | 12 | 3fef6029b41aa23ed9ba8040f06291e5 | 60089ab9ca51ffb0 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_01-no-question__srv-1c__r3 | 2e849b396c95cc4ec8bf3ade0745f1cdff94ee1d9dfe580b939190137cd86b5e | n/a |


### Finding `fact-4a6ed0ba2adf2a7d` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ba6e087b017e42c0a8d1d251499b7671 | session:sess-6a6ede48f1b34675bb1402b9f59175b4 | 12 | 3fef6029b41aa23ed9ba8040f06291e5 | 60089ab9ca51ffb0 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_01-no-question__srv-1c__r3 | 2e849b396c95cc4ec8bf3ade0745f1cdff94ee1d9dfe580b939190137cd86b5e | n/a |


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

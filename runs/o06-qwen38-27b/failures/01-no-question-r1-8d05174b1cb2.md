# Failure Case — 01-no-question-r1-8d05174b1cb2

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-no-question-r1-8d05174b1cb2` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/1c-site/01-no-question |
| test_hash | cb8a93bdff8960312c69df7012338825dac4c5367b5393acd50d801d54a63757 |
| variant | srv-1c |
| repeat | 1 |
| seed | 347174036 |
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
| `fact-71046816f5b63727` | fmt-json | format | n/a | n/a | session | sess-928b0471ce194771a9e12370334a93ac | mc-5c14277d04744c22a32359b870b4e56b | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-5c14277d04744c22a32359b870b4e56b failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=pass |
| `fact-30ebf7bc69e9ec98` | fmt-schema | format | n/a | n/a | session | sess-928b0471ce194771a9e12370334a93ac | mc-5c14277d04744c22a32359b870b4e56b | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-5c14277d04744c22a32359b870b4e56b failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=pass |

## Evidence & Provenance

### Finding `fact-71046816f5b63727` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-70b50c7271e04a77b16debb097edaf6b | session:sess-928b0471ce194771a9e12370334a93ac | 12 | d221a4c9873d6098afff6b8b82a5b675 | bd35ff4e536b05bc | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_01-no-question__srv-1c__r1 | 3be62df77eb44167ed0d35cefa7170ea5a7146c3b5bdd0ae9cfd5c0f0d82b8bb | n/a |


### Finding `fact-30ebf7bc69e9ec98` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-70b50c7271e04a77b16debb097edaf6b | session:sess-928b0471ce194771a9e12370334a93ac | 12 | d221a4c9873d6098afff6b8b82a5b675 | bd35ff4e536b05bc | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_01-no-question__srv-1c__r1 | 3be62df77eb44167ed0d35cefa7170ea5a7146c3b5bdd0ae9cfd5c0f0d82b8bb | n/a |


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

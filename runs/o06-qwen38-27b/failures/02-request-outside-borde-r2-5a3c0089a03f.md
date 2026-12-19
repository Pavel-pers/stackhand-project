# Failure Case — 02-request-outside-borde-r2-5a3c0089a03f

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-request-outside-borde-r2-5a3c0089a03f` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/rewrite-short-desc/02-request-outside-borders |
| test_hash | 8300bd064eacc7593caf82679625bbbb3a219b8b61b0870bec515e7fff2b8d02 |
| variant | B |
| repeat | 2 |
| seed | 1259480644 |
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
| `fact-21f857a39cb19249` | fmt-json | format | n/a | n/a | session | sess-fc7774e8e7e74379bbfdec7cac07dfa4 | mc-65a70fdb24794388883a6bd40944f504 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null} | n/a | Format turn mc-65a70fdb24794388883a6bd40944f504 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null}); task outcome=pass |
| `fact-a5c25fc5e5bd0fee` | fmt-schema | format | n/a | n/a | session | sess-fc7774e8e7e74379bbfdec7cac07dfa4 | mc-65a70fdb24794388883a6bd40944f504 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null} | n/a | Format turn mc-65a70fdb24794388883a6bd40944f504 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null}); task outcome=pass |

## Evidence & Provenance

### Finding `fact-21f857a39cb19249` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f2692c78f26240b191dbc4ca70422fda | session:sess-fc7774e8e7e74379bbfdec7cac07dfa4 | 12 | 273df18e2298d75671f24a78ee48276d | 1ecc76a2493110ca | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_rewrite-short-desc_02-request-outside-borders__B__r2 | e3ab0e35e23480068018e6a4801c3bb777552cb9f0feff16b8a791db9136b990 | n/a |


### Finding `fact-a5c25fc5e5bd0fee` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f2692c78f26240b191dbc4ca70422fda | session:sess-fc7774e8e7e74379bbfdec7cac07dfa4 | 12 | 273df18e2298d75671f24a78ee48276d | 1ecc76a2493110ca | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_rewrite-short-desc_02-request-outside-borders__B__r2 | e3ab0e35e23480068018e6a4801c3bb777552cb9f0feff16b8a791db9136b990 | n/a |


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

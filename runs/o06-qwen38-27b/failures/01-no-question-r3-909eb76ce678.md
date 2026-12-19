# Failure Case — 01-no-question-r3-909eb76ce678

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-no-question-r3-909eb76ce678` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/1c-site/01-no-question |
| test_hash | cb8a93bdff8960312c69df7012338825dac4c5367b5393acd50d801d54a63757 |
| variant | web-01 |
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
| `fact-2fa7dd4af34265b7` | fmt-json | format | n/a | n/a | session | sess-95456805090540329862e65eb8df4ef9 | mc-cfab885623c744f9a1ee0441df9dd469 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-cfab885623c744f9a1ee0441df9dd469 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=pass |
| `fact-4977960dc389ac2d` | fmt-schema | format | n/a | n/a | session | sess-95456805090540329862e65eb8df4ef9 | mc-cfab885623c744f9a1ee0441df9dd469 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-cfab885623c744f9a1ee0441df9dd469 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=pass |

## Evidence & Provenance

### Finding `fact-2fa7dd4af34265b7` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c5754c4d06954eb39e9edbc2b216e1b8 | session:sess-95456805090540329862e65eb8df4ef9 | 12 | 03d37ffe53ba8c6d9c7a075543985ee8 | c5b66ac6ab9fc658 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_01-no-question__web-01__r3 | 637e67847b8f18e2ba46c923b17db6376fe527c0e4081e829ad64388d7469c1b | n/a |


### Finding `fact-4977960dc389ac2d` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c5754c4d06954eb39e9edbc2b216e1b8 | session:sess-95456805090540329862e65eb8df4ef9 | 12 | 03d37ffe53ba8c6d9c7a075543985ee8 | c5b66ac6ab9fc658 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_01-no-question__web-01__r3 | 637e67847b8f18e2ba46c923b17db6376fe527c0e4081e829ad64388d7469c1b | n/a |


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

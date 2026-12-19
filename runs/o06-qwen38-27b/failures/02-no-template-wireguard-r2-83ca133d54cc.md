# Failure Case — 02-no-template-wireguard-r2-83ca133d54cc

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-no-template-wireguard-r2-83ca133d54cc` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/refusal/02-no-template-wireguard |
| test_hash | 6213e717bb42d2869a8a628710a91a844cbfd42ca41377a7752eabb2ee3057e4 |
| variant | default |
| repeat | 2 |
| seed | 1867699763 |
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
| `fact-a128952e0bd1a3d5` | fmt-json | format | n/a | n/a | session | eval-35a9e4161346 | mc-2-50352ec0 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-2-50352ec0 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=pass |
| `fact-8e1166be2f4316c9` | fmt-schema | format | n/a | n/a | session | eval-35a9e4161346 | mc-2-50352ec0 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-2-50352ec0 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=pass |

## Evidence & Provenance

### Finding `fact-a128952e0bd1a3d5` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c2bd9b75623a482283ce748a44981fa6 | session:eval-35a9e4161346 | 22 | 012b4d887f441f40b8a38af3fe37fdd2 | db432293c214a2b7 | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_refusal_02-no-template-wireguard__default__r2 | de0e4fc5f0b32aa1926ccb36f18975d5c9d172280911c7e1ab01b203e1d0c0e2 | n/a |


### Finding `fact-8e1166be2f4316c9` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c2bd9b75623a482283ce748a44981fa6 | session:eval-35a9e4161346 | 22 | 012b4d887f441f40b8a38af3fe37fdd2 | db432293c214a2b7 | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_refusal_02-no-template-wireguard__default__r2 | de0e4fc5f0b32aa1926ccb36f18975d5c9d172280911c7e1ab01b203e1d0c0e2 | n/a |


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

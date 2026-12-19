# Failure Case — 02-no-template-wireguard-r1-4b7b17ebfea0

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-no-template-wireguard-r1-4b7b17ebfea0` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/refusal/02-no-template-wireguard |
| test_hash | 6213e717bb42d2869a8a628710a91a844cbfd42ca41377a7752eabb2ee3057e4 |
| variant | default |
| repeat | 1 |
| seed | 180023649 |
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
| `fact-8d4061e535e28f07` | fmt-json | format | n/a | n/a | session | eval-58a5133a148a | mc-1-c07d2e74 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-1-c07d2e74 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=pass |
| `fact-18432ac63eaf0b12` | fmt-schema | format | n/a | n/a | session | eval-58a5133a148a | mc-1-c07d2e74 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-1-c07d2e74 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=pass |

## Evidence & Provenance

### Finding `fact-8d4061e535e28f07` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-bbb6b9b0d54f4f3aae6462269fe7e12f | session:eval-58a5133a148a | 10 | fc2baa88b4edacf4eb266aab35a0305f | c3a941139aaca063 | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_refusal_02-no-template-wireguard__default__r1 | 8237e0e0f7fc2469ea7d5fe73ba89a9d63574c72ca2c3d790e399587e2a581b1 | n/a |


### Finding `fact-18432ac63eaf0b12` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-bbb6b9b0d54f4f3aae6462269fe7e12f | session:eval-58a5133a148a | 10 | fc2baa88b4edacf4eb266aab35a0305f | c3a941139aaca063 | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_refusal_02-no-template-wireguard__default__r1 | 8237e0e0f7fc2469ea7d5fe73ba89a9d63574c72ca2c3d790e399587e2a581b1 | n/a |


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

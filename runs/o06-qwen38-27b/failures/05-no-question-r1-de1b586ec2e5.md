# Failure Case — 05-no-question-r1-de1b586ec2e5

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `05-no-question-r1-de1b586ec2e5` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/n-server-cafe/05-no-question |
| test_hash | 104fe9118a7af0cc2cd6f949970638dd22fe88f5e57a5a08ccaba1bdc255830d |
| variant | A |
| repeat | 1 |
| seed | 1493548485 |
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
| `fact-4c5d09112b2f5343` | fmt-json | format | n/a | n/a | session | sess-37dd6f0805f14cf3a4da489cbcdf142b | mc-869fb36bc5924bb0aed07c8fbfc84b85 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-869fb36bc5924bb0aed07c8fbfc84b85 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=pass |
| `fact-373884506cd97de5` | fmt-schema | format | n/a | n/a | session | sess-37dd6f0805f14cf3a4da489cbcdf142b | mc-869fb36bc5924bb0aed07c8fbfc84b85 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-869fb36bc5924bb0aed07c8fbfc84b85 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=pass |

## Evidence & Provenance

### Finding `fact-4c5d09112b2f5343` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-46f56a8e0c644f279d51ec05fc523c50 | session:sess-37dd6f0805f14cf3a4da489cbcdf142b | 12 | fbe0049dc1230a9ecfef080e777ba75b | aa36e2d6fd05ccdf | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_05-no-question__A__r1 | 1f964a829f8e4753acbf1844ef7fa5b55699ebf415b1a8427fa98bdcfe9f3aba | n/a |


### Finding `fact-373884506cd97de5` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-46f56a8e0c644f279d51ec05fc523c50 | session:sess-37dd6f0805f14cf3a4da489cbcdf142b | 12 | fbe0049dc1230a9ecfef080e777ba75b | aa36e2d6fd05ccdf | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_05-no-question__A__r1 | 1f964a829f8e4753acbf1844ef7fa5b55699ebf415b1a8427fa98bdcfe9f3aba | n/a |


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

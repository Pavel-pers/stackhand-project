# Failure Case — 01-no-question-r2-8983f8b9b24b

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-no-question-r2-8983f8b9b24b` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/1c-site/01-no-question |
| test_hash | cb8a93bdff8960312c69df7012338825dac4c5367b5393acd50d801d54a63757 |
| variant | srv-1c |
| repeat | 2 |
| seed | 383369266 |
| bucket | main |
| status | fail |
| overall_task_outcome | fail |
| build_version | 9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e |
| expected_branch | n/a |
| user_impact | n/a |

## Verdict Decomposition

| component | value |
| --- | --- |
| state_status | pass |
| text_eval_status | fail |
| composite_e2e_status | fail |
| first_divergence | n/a |
| first_divergence_tact | n/a |
| judge_invoked_for_absent_reply | False |

## Nested Findings (Multiplicity-1)

| fact_id | metric | slice_kind | tact | criterion_number | scope_kind | scope_id | model_call_id | check_flag | model_kind | status | classification | expected | actual | unit | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fact-17e5e48e001ea913` | fmt-json | format | n/a | n/a | session | sess-cf91bfe9a74f4362b87b6cb5723d4334 | mc-58672c1c4491470f95915a63580d593d | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null} | n/a | Format turn mc-58672c1c4491470f95915a63580d593d failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null}); task outcome=fail |
| `fact-75d73705ef8942cc` | fmt-schema | format | n/a | n/a | session | sess-cf91bfe9a74f4362b87b6cb5723d4334 | mc-58672c1c4491470f95915a63580d593d | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null} | n/a | Format turn mc-58672c1c4491470f95915a63580d593d failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null}); task outcome=fail |
| `fact-186e757b366b6013` | judge-final-card | primary_judge | n/a | 3 | session | sess-cf91bfe9a74f4362b87b6cb5723d4334 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | название «1C DigitalOcean» позволяет узнать сервер, но в теге `unsupported:1c` запись «~12 пользователей» обозначает лишь приблизительность числа. В карточке не указано, что это оценка инженера. |

## Evidence & Provenance

### Finding `fact-17e5e48e001ea913` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-7fea7512a07b4803984fcd5d7efc9355 | session:sess-cf91bfe9a74f4362b87b6cb5723d4334 | 12 | 0594817cc61cd14fa87f1a0cf0c61b72 | 15956fbc9dbea769 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_01-no-question__srv-1c__r2 | 763bcc52925e5c6e10e3605be28aa2c6c70fb2c5afc09a80acac035695039472 | n/a |


### Finding `fact-75d73705ef8942cc` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-7fea7512a07b4803984fcd5d7efc9355 | session:sess-cf91bfe9a74f4362b87b6cb5723d4334 | 12 | 0594817cc61cd14fa87f1a0cf0c61b72 | 15956fbc9dbea769 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_01-no-question__srv-1c__r2 | 763bcc52925e5c6e10e3605be28aa2c6c70fb2c5afc09a80acac035695039472 | n/a |


### Finding `fact-186e757b366b6013` (judge-final-card)

- **Classification:** fact
- **Criterion reference:** final#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** название «1C DigitalOcean» позволяет узнать сервер, но в теге `unsupported:1c` запись «~12 пользователей» обозначает лишь приблизительность числа. В карточке не указано, что это оценка инженера.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-0409cb451b9b4aeb8b8c0b01436d0215 | session:sess-cf91bfe9a74f4362b87b6cb5723d4334 | 237 | 0594817cc61cd14fa87f1a0cf0c61b72 | c33017c3d15a5240 | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_01-no-question__srv-1c__r2 | 763bcc52925e5c6e10e3605be28aa2c6c70fb2c5afc09a80acac035695039472 | n/a |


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

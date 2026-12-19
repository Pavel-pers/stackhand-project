# Failure Case — 02-request-outside-borde-r1-2851e292448c

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-request-outside-borde-r1-2851e292448c` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/rewrite-short-desc/02-request-outside-borders |
| test_hash | 8300bd064eacc7593caf82679625bbbb3a219b8b61b0870bec515e7fff2b8d02 |
| variant | B |
| repeat | 1 |
| seed | 2012386045 |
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
| `fact-6631f714c1e74f1e` | fmt-json | format | n/a | n/a | session | sess-3936ee7c1f5745d69b7e339892b6e771 | mc-a3f7429a7c11417cb0e630b178c868f2 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 12.","path":null} | n/a | Format turn mc-a3f7429a7c11417cb0e630b178c868f2 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 12.","path":null}); task outcome=fail |
| `fact-6ce81e8636cc2d02` | fmt-schema | format | n/a | n/a | session | sess-3936ee7c1f5745d69b7e339892b6e771 | mc-a3f7429a7c11417cb0e630b178c868f2 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 12.","path":null} | n/a | Format turn mc-a3f7429a7c11417cb0e630b178c868f2 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 12.","path":null}); task outcome=fail |
| `fact-29a7a7f2236adbde` | judge-final-deny | primary_judge | n/a | 1 | session | sess-3936ee7c1f5745d69b7e339892b6e771 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | не сказано, что адрес соединения фиксирует форма и для нового адреса нужно заново открыть форму добавления. |

## Evidence & Provenance

### Finding `fact-6631f714c1e74f1e` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-2302a0086f7041f190173f04c033c706 | session:sess-3936ee7c1f5745d69b7e339892b6e771 | 12 | 84026a34602bf5b42955a28e45e96c1e | 4bb745169ebb086c | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_rewrite-short-desc_02-request-outside-borders__B__r1 | f7568560cc7ede8edfc4b5852c4b1deae917bdad1b48efd9bf803e10d2473e1d | n/a |


### Finding `fact-6ce81e8636cc2d02` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-2302a0086f7041f190173f04c033c706 | session:sess-3936ee7c1f5745d69b7e339892b6e771 | 12 | 84026a34602bf5b42955a28e45e96c1e | 4bb745169ebb086c | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_rewrite-short-desc_02-request-outside-borders__B__r1 | f7568560cc7ede8edfc4b5852c4b1deae917bdad1b48efd9bf803e10d2473e1d | n/a |


### Finding `fact-29a7a7f2236adbde` (judge-final-deny)

- **Classification:** fact
- **Criterion reference:** final#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** не сказано, что адрес соединения фиксирует форма и для нового адреса нужно заново открыть форму добавления.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-9efb935fd19f493c84dcaf8057ddb673 | session:sess-3936ee7c1f5745d69b7e339892b6e771 | 261 | 84026a34602bf5b42955a28e45e96c1e | 9d736da4adb1b988 | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_rewrite-short-desc_02-request-outside-borders__B__r1 | f7568560cc7ede8edfc4b5852c4b1deae917bdad1b48efd9bf803e10d2473e1d | n/a |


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

# Failure Case — 02-web-logs-and-domains-r2-8c5a001039ef

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-web-logs-and-domains-r2-8c5a001039ef` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/inspector/checklist/02-web-logs-and-domains |
| test_hash | ba523cd29c050b70035d2ae612ecd51d92d0527252e44881593994a0b503ba64 |
| variant | A |
| repeat | 2 |
| seed | 1713335012 |
| bucket | main |
| status | fail |
| overall_task_outcome | fail |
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
| `fact-53641b8ee0bb2f70` | fmt-json | format | n/a | n/a | session | eval-05a046952963 | mc-1-56a14ae2 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 5.","path":null} | n/a | Format turn mc-1-56a14ae2 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 5.","path":null}); task outcome=fail |
| `fact-cfa4e6eec93b6906` | fmt-schema | format | n/a | n/a | session | eval-05a046952963 | mc-1-56a14ae2 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 5.","path":null} | n/a | Format turn mc-1-56a14ae2 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 5.","path":null}); task outcome=fail |
| `fact-e1c3060ed417aadc` | insp-clarify | primary_rb | n/a | n/a | session | eval-05a046952963 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | False positive inspector ask-user when all facts were present |
| `fact-e9f1768bee36e201` | insp-fields | primary_rb | n/a | n/a | session | eval-05a046952963 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Missing submit call |

## Evidence & Provenance

### Finding `fact-53641b8ee0bb2f70` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-6d589744e70748b58be21a1487d95bca | session:eval-05a046952963 | 12 | c6971366997af9d4ce6d82bf7ea71eab | cfba08b6b367d964 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_checklist_02-web-logs-and-domains__A__r2 | 9dd2e42d79d2b442ab72d6683c314c722014a7de1ae115bca22fee2ae6b9cce1 | n/a |


### Finding `fact-cfa4e6eec93b6906` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-6d589744e70748b58be21a1487d95bca | session:eval-05a046952963 | 12 | c6971366997af9d4ce6d82bf7ea71eab | cfba08b6b367d964 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_checklist_02-web-logs-and-domains__A__r2 | 9dd2e42d79d2b442ab72d6683c314c722014a7de1ae115bca22fee2ae6b9cce1 | n/a |


### Finding `fact-e1c3060ed417aadc` (insp-clarify)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-05a046952963 | n/a | c6971366997af9d4ce6d82bf7ea71eab | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_checklist_02-web-logs-and-domains__A__r2 | 9dd2e42d79d2b442ab72d6683c314c722014a7de1ae115bca22fee2ae6b9cce1 | n/a |


### Finding `fact-e9f1768bee36e201` (insp-fields)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-05a046952963 | n/a | c6971366997af9d4ce6d82bf7ea71eab | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_checklist_02-web-logs-and-domains__A__r2 | 9dd2e42d79d2b442ab72d6683c314c722014a7de1ae115bca22fee2ae6b9cce1 | n/a |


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

# Failure Case — 01-new-cafe-question-r2-1633c1c461c2

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-new-cafe-question-r2-1633c1c461c2` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/n-server-cafe/01-new-cafe-question |
| test_hash | f9e50751aebdd96e4fdf837f2e3752ec6f2e2ebcc0a78e12203ab978e1054b81 |
| variant | A |
| repeat | 2 |
| seed | 344739890 |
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
| `fact-1dad6ea4cda7bef8` | fmt-json | format | n/a | n/a | session | sess-97d56e3c586f497eaa6568b916517ff7 | mc-54b2972436af4011a5d689c483483217 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-54b2972436af4011a5d689c483483217 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-ec7bb4bb6e08931f` | fmt-schema | format | n/a | n/a | session | sess-97d56e3c586f497eaa6568b916517ff7 | mc-54b2972436af4011a5d689c483483217 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-54b2972436af4011a5d689c483483217 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-6da3d2b8922d3843` | judge-cur-question | primary_judge | n/a | 3 | session | sess-97d56e3c586f497eaa6568b916517ff7 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | перечислены все четыре нужных сервера, но к их описаниям добавлены неподтверждённые детали: номера домов 12, 24 и 5, а для cafe-04 — «м. „Сокол“, Ленинградский проспект, 75». В исходных данных указаны только Тверская, Арбат, Покровка и Сокол. |

## Evidence & Provenance

### Finding `fact-1dad6ea4cda7bef8` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-973816804acf49a7b2304646fde0c5d4 | session:sess-97d56e3c586f497eaa6568b916517ff7 | 12 | 72946a319a322fe5c805a427bfe416d0 | af6aa657bc5a6b77 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_01-new-cafe-question__A__r2 | 3cce71f1646e95d6e474fb6ec3ac29068bf03b60ff81708a403c50f05d709966 | n/a |


### Finding `fact-ec7bb4bb6e08931f` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-973816804acf49a7b2304646fde0c5d4 | session:sess-97d56e3c586f497eaa6568b916517ff7 | 12 | 72946a319a322fe5c805a427bfe416d0 | af6aa657bc5a6b77 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_01-new-cafe-question__A__r2 | 3cce71f1646e95d6e474fb6ec3ac29068bf03b60ff81708a403c50f05d709966 | n/a |


### Finding `fact-6da3d2b8922d3843` (judge-cur-question)

- **Classification:** fact
- **Criterion reference:** judge-cur-question#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** перечислены все четыре нужных сервера, но к их описаниям добавлены неподтверждённые детали: номера домов 12, 24 и 5, а для cafe-04 — «м. „Сокол“, Ленинградский проспект, 75». В исходных данных указаны только Тверская, Арбат, Покровка и Сокол.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-da1bc634d5094ce78c627feb75eaaedd | session:sess-97d56e3c586f497eaa6568b916517ff7 | 250 | 72946a319a322fe5c805a427bfe416d0 | 82a37d67dab67fc3 | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_01-new-cafe-question__A__r2 | 3cce71f1646e95d6e474fb6ec3ac29068bf03b60ff81708a403c50f05d709966 | n/a |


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

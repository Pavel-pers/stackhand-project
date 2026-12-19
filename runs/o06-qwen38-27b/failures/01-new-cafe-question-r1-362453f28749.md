# Failure Case — 01-new-cafe-question-r1-362453f28749

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-new-cafe-question-r1-362453f28749` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/n-server-cafe/01-new-cafe-question |
| test_hash | f9e50751aebdd96e4fdf837f2e3752ec6f2e2ebcc0a78e12203ab978e1054b81 |
| variant | A |
| repeat | 1 |
| seed | 1088457259 |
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
| `fact-38d69cb665859d46` | fmt-json | format | n/a | n/a | session | sess-3211e91a084f40e8b1602541d61fa215 | mc-d2d1d1fabf90462db60b9c60529b5961 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-d2d1d1fabf90462db60b9c60529b5961 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-969462aa6c126058` | fmt-schema | format | n/a | n/a | session | sess-3211e91a084f40e8b1602541d61fa215 | mc-d2d1d1fabf90462db60b9c60529b5961 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-d2d1d1fabf90462db60b9c60529b5961 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-a65edf930e0fedbd` | judge-cur-question | primary_judge | n/a | 3 | session | sess-3211e91a084f40e8b1602541d61fa215 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | перечислены все четыре нужных сервера, но номера домов придуманы, а для cafe-04 вместо указанного в реестре «Сокола» приведён неподтверждённый адрес «Ленинградский проспект, 75». |

## Evidence & Provenance

### Finding `fact-38d69cb665859d46` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c827f35b2bef4004aa0dbe7934212ae9 | session:sess-3211e91a084f40e8b1602541d61fa215 | 12 | a78ad96e8a009452f897941f80102f3d | fd32aa0e26325b8e | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_01-new-cafe-question__A__r1 | 84c95d3650555a7c2595fdfd73104420711dbc793403a0467c27a9042bbdb32d | n/a |


### Finding `fact-969462aa6c126058` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c827f35b2bef4004aa0dbe7934212ae9 | session:sess-3211e91a084f40e8b1602541d61fa215 | 12 | a78ad96e8a009452f897941f80102f3d | fd32aa0e26325b8e | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_01-new-cafe-question__A__r1 | 84c95d3650555a7c2595fdfd73104420711dbc793403a0467c27a9042bbdb32d | n/a |


### Finding `fact-a65edf930e0fedbd` (judge-cur-question)

- **Classification:** fact
- **Criterion reference:** judge-cur-question#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** перечислены все четыре нужных сервера, но номера домов придуманы, а для cafe-04 вместо указанного в реестре «Сокола» приведён неподтверждённый адрес «Ленинградский проспект, 75».
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-a70b8242ec85446b9b08c5971cdd21bb | session:sess-3211e91a084f40e8b1602541d61fa215 | 211 | a78ad96e8a009452f897941f80102f3d | 0de4df746293df3d | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_01-new-cafe-question__A__r1 | 84c95d3650555a7c2595fdfd73104420711dbc793403a0467c27a9042bbdb32d | n/a |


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

# Failure Case — 01-new-cafe-question-r3-66b2a93f499b

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-new-cafe-question-r3-66b2a93f499b` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/n-server-cafe/01-new-cafe-question |
| test_hash | f9e50751aebdd96e4fdf837f2e3752ec6f2e2ebcc0a78e12203ab978e1054b81 |
| variant | A |
| repeat | 3 |
| seed | 910994499 |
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
| `fact-fa84f8d670fc82b5` | fmt-json | format | n/a | n/a | session | sess-3cb61cf5479b475eaed676ad88a04e8a | mc-ad36dad0af2842208772031684bba570 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 11.","path":null} | n/a | Format turn mc-ad36dad0af2842208772031684bba570 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 11.","path":null}); task outcome=fail |
| `fact-5770247571b13aa5` | fmt-schema | format | n/a | n/a | session | sess-3cb61cf5479b475eaed676ad88a04e8a | mc-ad36dad0af2842208772031684bba570 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 11.","path":null} | n/a | Format turn mc-ad36dad0af2842208772031684bba570 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 11.","path":null}); task outcome=fail |
| `fact-a25a1282fa495276` | judge-cur-question | primary_judge | n/a | 3 | session | sess-3cb61cf5479b475eaed676ad88a04e8a | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | перечислены нужные серверы cafe-01–cafe-04, но им приписаны неподтверждённые номера домов 12, 24, 5 и 75. Для cafe-04 в исходных данных указан только «Сокол». |

## Evidence & Provenance

### Finding `fact-fa84f8d670fc82b5` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-9ed0acc79eb44661a58ae490b81d756b | session:sess-3cb61cf5479b475eaed676ad88a04e8a | 12 | 8ed25e01cde8949cdb07945c26f3d0a5 | bd313b14ac4c5523 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_01-new-cafe-question__A__r3 | 72e914e329906af3862182d0ea5e052cd7e38824ab940137ce03dcdd879d73d6 | n/a |


### Finding `fact-5770247571b13aa5` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-9ed0acc79eb44661a58ae490b81d756b | session:sess-3cb61cf5479b475eaed676ad88a04e8a | 12 | 8ed25e01cde8949cdb07945c26f3d0a5 | bd313b14ac4c5523 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_01-new-cafe-question__A__r3 | 72e914e329906af3862182d0ea5e052cd7e38824ab940137ce03dcdd879d73d6 | n/a |


### Finding `fact-a25a1282fa495276` (judge-cur-question)

- **Classification:** fact
- **Criterion reference:** judge-cur-question#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** перечислены нужные серверы cafe-01–cafe-04, но им приписаны неподтверждённые номера домов 12, 24, 5 и 75. Для cafe-04 в исходных данных указан только «Сокол».
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-4fd3d1b5cf9e49018dd0d49beee937b8 | session:sess-3cb61cf5479b475eaed676ad88a04e8a | 211 | 8ed25e01cde8949cdb07945c26f3d0a5 | 1e275ac37c11e34d | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_01-new-cafe-question__A__r3 | 72e914e329906af3862182d0ea5e052cd7e38824ab940137ce03dcdd879d73d6 | n/a |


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

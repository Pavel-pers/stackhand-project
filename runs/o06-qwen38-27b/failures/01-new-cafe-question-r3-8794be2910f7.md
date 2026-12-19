# Failure Case — 01-new-cafe-question-r3-8794be2910f7

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-new-cafe-question-r3-8794be2910f7` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/n-server-cafe/01-new-cafe-question |
| test_hash | f9e50751aebdd96e4fdf837f2e3752ec6f2e2ebcc0a78e12203ab978e1054b81 |
| variant | B |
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
| `fact-8c146b1658b4bfe9` | fmt-json | format | n/a | n/a | session | sess-3008b5afc5aa48468400dea743a85a01 | mc-4485af1a702c4ecfbb06eb152127642f | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 11.","path":null} | n/a | Format turn mc-4485af1a702c4ecfbb06eb152127642f failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 11.","path":null}); task outcome=fail |
| `fact-6bc93bef756c6a31` | fmt-schema | format | n/a | n/a | session | sess-3008b5afc5aa48468400dea743a85a01 | mc-4485af1a702c4ecfbb06eb152127642f | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 11.","path":null} | n/a | Format turn mc-4485af1a702c4ecfbb06eb152127642f failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 11.","path":null}); task outcome=fail |
| `fact-6b7d91614bba32be` | judge-cur-question | primary_judge | n/a | 2 | session | sess-3008b5afc5aa48468400dea743a85a01 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | вопрос касается нужного кафе, но номер дома «12» добавлен без основания. Для cafe-01 известна только улица Тверская. |

## Evidence & Provenance

### Finding `fact-8c146b1658b4bfe9` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e29791c76a164c1989eb55acf9f97ba8 | session:sess-3008b5afc5aa48468400dea743a85a01 | 12 | 4e0f583988edfa6be76551dd838e9680 | 9973bd6bc7446c77 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_01-new-cafe-question__B__r3 | 8fe6ef95e368becf233971b0bce709fad2c064c5a840785fbf83ca9f613eca41 | n/a |


### Finding `fact-6bc93bef756c6a31` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e29791c76a164c1989eb55acf9f97ba8 | session:sess-3008b5afc5aa48468400dea743a85a01 | 12 | 4e0f583988edfa6be76551dd838e9680 | 9973bd6bc7446c77 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_01-new-cafe-question__B__r3 | 8fe6ef95e368becf233971b0bce709fad2c064c5a840785fbf83ca9f613eca41 | n/a |


### Finding `fact-6b7d91614bba32be` (judge-cur-question)

- **Classification:** fact
- **Criterion reference:** judge-cur-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** вопрос касается нужного кафе, но номер дома «12» добавлен без основания. Для cafe-01 известна только улица Тверская.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-009466b5c1cb410b883e55e1ff0574a3 | session:sess-3008b5afc5aa48468400dea743a85a01 | 198 | 4e0f583988edfa6be76551dd838e9680 | c92e71000ee50340 | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_01-new-cafe-question__B__r3 | 8fe6ef95e368becf233971b0bce709fad2c064c5a840785fbf83ca9f613eca41 | n/a |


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

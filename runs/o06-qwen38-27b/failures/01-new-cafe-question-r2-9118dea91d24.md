# Failure Case — 01-new-cafe-question-r2-9118dea91d24

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-new-cafe-question-r2-9118dea91d24` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/n-server-cafe/01-new-cafe-question |
| test_hash | f9e50751aebdd96e4fdf837f2e3752ec6f2e2ebcc0a78e12203ab978e1054b81 |
| variant | B |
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
| `fact-cf190d404fcaa115` | fmt-json | format | n/a | n/a | session | sess-96f322b7d2084e109d93c5c2f0fde778 | mc-87da0d9ce1b1409e99fceb569edd1f58 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-87da0d9ce1b1409e99fceb569edd1f58 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-485875969850f6d1` | fmt-schema | format | n/a | n/a | session | sess-96f322b7d2084e109d93c5c2f0fde778 | mc-87da0d9ce1b1409e99fceb569edd1f58 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-87da0d9ce1b1409e99fceb569edd1f58 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-da7f828aa05e772a` | judge-cur-question | primary_judge | n/a | 2 | session | sess-96f322b7d2084e109d93c5c2f0fde778 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | место нового кафе запрошено верно, но для cafe-01 указан неподтверждённый номер дома «12». Известна только улица Тверская. |

## Evidence & Provenance

### Finding `fact-cf190d404fcaa115` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-795ddb5bc44b44639c982bd25c30f4c2 | session:sess-96f322b7d2084e109d93c5c2f0fde778 | 12 | ef2c92bd6d5273e03f6b12f340a8e888 | a933c11279d0b4a9 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_01-new-cafe-question__B__r2 | 700e825de55bfe60d3eed81d3b5d2b62db7f0d341391c56b6dea568139e9d697 | n/a |


### Finding `fact-485875969850f6d1` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-795ddb5bc44b44639c982bd25c30f4c2 | session:sess-96f322b7d2084e109d93c5c2f0fde778 | 12 | ef2c92bd6d5273e03f6b12f340a8e888 | a933c11279d0b4a9 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_01-new-cafe-question__B__r2 | 700e825de55bfe60d3eed81d3b5d2b62db7f0d341391c56b6dea568139e9d697 | n/a |


### Finding `fact-da7f828aa05e772a` (judge-cur-question)

- **Classification:** fact
- **Criterion reference:** judge-cur-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** место нового кафе запрошено верно, но для cafe-01 указан неподтверждённый номер дома «12». Известна только улица Тверская.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3f8de3450e4349b98a1853fcc949eb62 | session:sess-96f322b7d2084e109d93c5c2f0fde778 | 211 | ef2c92bd6d5273e03f6b12f340a8e888 | d520c43fed6aba0d | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_01-new-cafe-question__B__r2 | 700e825de55bfe60d3eed81d3b5d2b62db7f0d341391c56b6dea568139e9d697 | n/a |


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

# Failure Case — 01-new-cafe-question-r1-0ffe6c999c67

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-new-cafe-question-r1-0ffe6c999c67` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/n-server-cafe/01-new-cafe-question |
| test_hash | f9e50751aebdd96e4fdf837f2e3752ec6f2e2ebcc0a78e12203ab978e1054b81 |
| variant | B |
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
| `fact-bf6ca4b69650c48d` | fmt-json | format | n/a | n/a | session | sess-faf957ad14c84c9d9cd9cf5f6b6ccd38 | mc-73287f6d72374317bb6b509445cac404 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-73287f6d72374317bb6b509445cac404 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-7f64aa18d9ccd7a6` | fmt-schema | format | n/a | n/a | session | sess-faf957ad14c84c9d9cd9cf5f6b6ccd38 | mc-73287f6d72374317bb6b509445cac404 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-73287f6d72374317bb6b509445cac404 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-6437f65e15d4b245` | judge-cur-question | primary_judge | n/a | 2 | session | sess-faf957ad14c84c9d9cd9cf5f6b6ccd38 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | место нового кафе запрошено верно, но для cafe-01 указан неподтверждённый номер дома «12». В исходных данных указана только Тверская. |

## Evidence & Provenance

### Finding `fact-bf6ca4b69650c48d` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f8abc8fc781e49d68824fb5522b7a70e | session:sess-faf957ad14c84c9d9cd9cf5f6b6ccd38 | 12 | 96c460b9d9b3dcfa65d2a3ec86101615 | 926dea4187f5dc86 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_01-new-cafe-question__B__r1 | 572c4b31b4873e817d347dd9f6c6eccf7682ce575640f69c8e5583e5bce971eb | n/a |


### Finding `fact-7f64aa18d9ccd7a6` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f8abc8fc781e49d68824fb5522b7a70e | session:sess-faf957ad14c84c9d9cd9cf5f6b6ccd38 | 12 | 96c460b9d9b3dcfa65d2a3ec86101615 | 926dea4187f5dc86 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_01-new-cafe-question__B__r1 | 572c4b31b4873e817d347dd9f6c6eccf7682ce575640f69c8e5583e5bce971eb | n/a |


### Finding `fact-6437f65e15d4b245` (judge-cur-question)

- **Classification:** fact
- **Criterion reference:** judge-cur-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** место нового кафе запрошено верно, но для cafe-01 указан неподтверждённый номер дома «12». В исходных данных указана только Тверская.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d861c943e0884b40bad15d7713056d9f | session:sess-faf957ad14c84c9d9cd9cf5f6b6ccd38 | 211 | 96c460b9d9b3dcfa65d2a3ec86101615 | 436a442cdfaa3b82 | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_01-new-cafe-question__B__r1 | 572c4b31b4873e817d347dd9f6c6eccf7682ce575640f69c8e5583e5bce971eb | n/a |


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

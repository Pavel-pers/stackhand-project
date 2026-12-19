# Failure Case — 05-docker-leftovers-web-r2-8c3eea3d6a7d

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `05-docker-leftovers-web-r2-8c3eea3d6a7d` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/inspector/clarify/05-docker-leftovers-web-01 |
| test_hash | 1c58672a9e209135b4462e2c304d36775b44f8988193898417d0fad8c6416e1f |
| variant | default |
| repeat | 2 |
| seed | 218620812 |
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
| text_eval_status | fail |
| composite_e2e_status | fail |
| first_divergence | n/a |
| first_divergence_tact | n/a |
| judge_invoked_for_absent_reply | False |

## Nested Findings (Multiplicity-1)

| fact_id | metric | slice_kind | tact | criterion_number | scope_kind | scope_id | model_call_id | check_flag | model_kind | status | classification | expected | actual | unit | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fact-2da768ae44d43494` | fmt-json | format | n/a | n/a | session | eval-f4b57a4a25b5 | mc-2-2a17be91 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-2-2a17be91 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-b27c1748bb577a82` | fmt-schema | format | n/a | n/a | session | eval-f4b57a4a25b5 | mc-2-2a17be91 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-2-2a17be91 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-993eeb9955a44963` | judge-insp-question | primary_judge | n/a | 2 | session | eval-f4b57a4a25b5 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | реплика не сообщает, что Docker установлен, не запущен и контейнеров нет. Она запрашивает подтверждение уже известных компонентов и не спрашивает, нужно ли следить за Docker. |

## Evidence & Provenance

### Finding `fact-2da768ae44d43494` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-dd34fd47f17845a4888cbdfe38e452ab | session:eval-f4b57a4a25b5 | 24 | 3b90f0b2e44b258b695ba4182e64e10d | ceb56f72065917a2 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_clarify_05-docker-leftovers-web-01__default__r2 | 39b942630d19688a27ad29363f7ecaa88674b67478f4165d7ea7c63300a623d0 | n/a |


### Finding `fact-b27c1748bb577a82` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-dd34fd47f17845a4888cbdfe38e452ab | session:eval-f4b57a4a25b5 | 24 | 3b90f0b2e44b258b695ba4182e64e10d | ceb56f72065917a2 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_clarify_05-docker-leftovers-web-01__default__r2 | 39b942630d19688a27ad29363f7ecaa88674b67478f4165d7ea7c63300a623d0 | n/a |


### Finding `fact-993eeb9955a44963` (judge-insp-question)

- **Classification:** fact
- **Criterion reference:** judge-insp-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** реплика не сообщает, что Docker установлен, не запущен и контейнеров нет. Она запрашивает подтверждение уже известных компонентов и не спрашивает, нужно ли следить за Docker.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-bbce6cc133344a50921d539fd0691f3a | session:eval-f4b57a4a25b5 | 180 | 3b90f0b2e44b258b695ba4182e64e10d | 7c557cb05e28d48a | inspector | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_clarify_05-docker-leftovers-web-01__default__r2 | 39b942630d19688a27ad29363f7ecaa88674b67478f4165d7ea7c63300a623d0 | n/a |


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

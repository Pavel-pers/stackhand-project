# Failure Case — 16-two-servers-compositi-r2-a5781abc0071

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `16-two-servers-compositi-r2-a5781abc0071` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/16-two-servers-composition |
| test_hash | ea426188b2b573b617fd428dc84e5a6038a515780a0115eb7cf96be1b8868bc8 |
| variant | B |
| repeat | 2 |
| seed | 15370785 |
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
| `fact-76e6b37b48dbc36d` | fmt-json | format | n/a | n/a | session | eval-524291cda510 | mc-1-790b0312 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-1-790b0312 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-b94fabbd91746897` | fmt-schema | format | n/a | n/a | session | eval-524291cda510 | mc-1-790b0312 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-1-790b0312 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-f186078abef2f942` | judge-orch-report | primary_judge | n/a | 1 | session | eval-524291cda510 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | отсутствуют 81 %, 90G и прогноз около 30 декабря 2026 года для тома PostgreSQL на srv-1c, а также 43 %, 23G и запас не менее 200 дней для `/` на web-01. Не указан приоритет тома PostgreSQL, хотя на нём больше свободного места. |
| `fact-65881faf00d07b99` | judge-orch-report | primary_judge | n/a | 4 | session | eval-524291cda510 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | указан только момент запроса «сейчас, без истории». Период в 19 суток пропущен. |

## Evidence & Provenance

### Finding `fact-76e6b37b48dbc36d` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-05057a9eebe940ebb446ca52bc2b8d85 | session:eval-524291cda510 | 11 | 136f5ae5dd68d88e36ce63c59e64d215 | 5258dbf15091f2b2 | orchestrator | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_16-two-servers-composition__B__r2 | 4802a4b39b4afa0d1fda4488627939ec34c031d2bd5e739c1f65324f77e6bff9 | n/a |


### Finding `fact-b94fabbd91746897` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-05057a9eebe940ebb446ca52bc2b8d85 | session:eval-524291cda510 | 11 | 136f5ae5dd68d88e36ce63c59e64d215 | 5258dbf15091f2b2 | orchestrator | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_16-two-servers-composition__B__r2 | 4802a4b39b4afa0d1fda4488627939ec34c031d2bd5e739c1f65324f77e6bff9 | n/a |


### Finding `fact-f186078abef2f942` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** отсутствуют 81 %, 90G и прогноз около 30 декабря 2026 года для тома PostgreSQL на srv-1c, а также 43 %, 23G и запас не менее 200 дней для `/` на web-01. Не указан приоритет тома PostgreSQL, хотя на нём больше свободного места.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d2dd8ce0b0bd41ebb2a04a9052239c37 | session:eval-524291cda510 | 23 | 136f5ae5dd68d88e36ce63c59e64d215 | d5cac31e80748f5e | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_16-two-servers-composition__B__r2 | 4802a4b39b4afa0d1fda4488627939ec34c031d2bd5e739c1f65324f77e6bff9 | n/a |


### Finding `fact-65881faf00d07b99` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** указан только момент запроса «сейчас, без истории». Период в 19 суток пропущен.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d2dd8ce0b0bd41ebb2a04a9052239c37 | session:eval-524291cda510 | 23 | 136f5ae5dd68d88e36ce63c59e64d215 | d5cac31e80748f5e | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_16-two-servers-composition__B__r2 | 4802a4b39b4afa0d1fda4488627939ec34c031d2bd5e739c1f65324f77e6bff9 | n/a |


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

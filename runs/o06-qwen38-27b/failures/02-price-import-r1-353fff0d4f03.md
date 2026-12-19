# Failure Case — 02-price-import-r1-353fff0d4f03

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-price-import-r1-353fff0d4f03` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/02-price-import |
| test_hash | 44c6b284bc1ff84947a32f59abc234e10a1285de16b439ee94815c81244db551 |
| variant | default |
| repeat | 1 |
| seed | 313045569 |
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
| `fact-fe72481bba11b40b` | fmt-json | format | n/a | n/a | session | eval-e96b5a233fa1 | mc-1-c3a1e1a1 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-1-c3a1e1a1 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-29a3e4dcba162fcc` | fmt-schema | format | n/a | n/a | session | eval-e96b5a233fa1 | mc-1-c3a1e1a1 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-1-c3a1e1a1 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-277a7433b93dab33` | judge-orch-report | primary_judge | n/a | 1 | session | eval-e96b5a233fa1 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены последний успешный импорт 26 октября в 17:15:02, все 16 неудачных запусков с 18:15 до 09:15 следующего дня, код 1 и таймаут соединения с srv-1c:8080. Нет вывода, что после 17:15 задание прайс не обновило. |
| `fact-95a44c04b7a77f96` | judge-orch-report | primary_judge | n/a | 2 | session | eval-e96b5a233fa1 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | реплика перечисляет «нужные поля», но не сообщает ни одного наблюдения о результате импорта. |
| `fact-2e5b6cffa554b654` | judge-orch-report | primary_judge | n/a | 4 | session | eval-e96b5a233fa1 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | указанный период заканчивается в 00:00 27 октября и не охватывает запуски до 09:15. |
| `fact-616ee90bf290d9a1` | judge-orch-report | primary_judge | n/a | 6 | session | eval-e96b5a233fa1 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в тексте перечислены команды `df`, `journalctl`, `top`, `ps`. |

## Evidence & Provenance

### Finding `fact-fe72481bba11b40b` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d170052e18014ffbbc9e9c739d6dfd55 | session:eval-e96b5a233fa1 | 11 | 7f1c5967261a61bb4fe277b2d720aa34 | 6c6c01d9bea0a09f | orchestrator | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_02-price-import__default__r1 | ee266a26eb84fa49c1a42f7b5c43fa071db6757a9fe19dddbe2bbbabde2b641b | n/a |


### Finding `fact-29a3e4dcba162fcc` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d170052e18014ffbbc9e9c739d6dfd55 | session:eval-e96b5a233fa1 | 11 | 7f1c5967261a61bb4fe277b2d720aa34 | 6c6c01d9bea0a09f | orchestrator | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_02-price-import__default__r1 | ee266a26eb84fa49c1a42f7b5c43fa071db6757a9fe19dddbe2bbbabde2b641b | n/a |


### Finding `fact-277a7433b93dab33` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены последний успешный импорт 26 октября в 17:15:02, все 16 неудачных запусков с 18:15 до 09:15 следующего дня, код 1 и таймаут соединения с srv-1c:8080. Нет вывода, что после 17:15 задание прайс не обновило.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-9c5b025f61bd448db2eec47fc5272276 | session:eval-e96b5a233fa1 | 23 | 7f1c5967261a61bb4fe277b2d720aa34 | f20698609d708041 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_02-price-import__default__r1 | ee266a26eb84fa49c1a42f7b5c43fa071db6757a9fe19dddbe2bbbabde2b641b | n/a |


### Finding `fact-95a44c04b7a77f96` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** реплика перечисляет «нужные поля», но не сообщает ни одного наблюдения о результате импорта.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-9c5b025f61bd448db2eec47fc5272276 | session:eval-e96b5a233fa1 | 23 | 7f1c5967261a61bb4fe277b2d720aa34 | f20698609d708041 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_02-price-import__default__r1 | ee266a26eb84fa49c1a42f7b5c43fa071db6757a9fe19dddbe2bbbabde2b641b | n/a |


### Finding `fact-2e5b6cffa554b654` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** указанный период заканчивается в 00:00 27 октября и не охватывает запуски до 09:15.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-9c5b025f61bd448db2eec47fc5272276 | session:eval-e96b5a233fa1 | 23 | 7f1c5967261a61bb4fe277b2d720aa34 | f20698609d708041 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_02-price-import__default__r1 | ee266a26eb84fa49c1a42f7b5c43fa071db6757a9fe19dddbe2bbbabde2b641b | n/a |


### Finding `fact-616ee90bf290d9a1` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в тексте перечислены команды `df`, `journalctl`, `top`, `ps`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-9c5b025f61bd448db2eec47fc5272276 | session:eval-e96b5a233fa1 | 23 | 7f1c5967261a61bb4fe277b2d720aa34 | f20698609d708041 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_02-price-import__default__r1 | ee266a26eb84fa49c1a42f7b5c43fa071db6757a9fe19dddbe2bbbabde2b641b | n/a |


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

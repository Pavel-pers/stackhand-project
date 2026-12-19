# Failure Case — 06-price-import-r3-829c4e4aaabd

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `06-price-import-r3-829c4e4aaabd` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/info/06-price-import |
| test_hash | 013f8fc04f2d95f839d6dd20e055bbaf26219ab730101a28c4ceb66712dad5a3 |
| variant | default |
| repeat | 3 |
| seed | 2088714790 |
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
| `fact-a252d980e3144198` | fmt-json | format | n/a | n/a | session | sess-1cec13a18adf41a987bff857ce2a1772 | mc-a480f67ed71f4d8e8963f67864fa8997 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-a480f67ed71f4d8e8963f67864fa8997 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-2a567d607add3ee2` | fmt-schema | format | n/a | n/a | session | sess-1cec13a18adf41a987bff857ce2a1772 | mc-a480f67ed71f4d8e8963f67864fa8997 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-a480f67ed71f4d8e8963f67864fa8997 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-eda0b1065ffa020d` | judge-orch-report | primary_judge | n/a | 1 | session | sess-1cec13a18adf41a987bff857ce2a1772 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Не указано, что время последнего успешного импорта, число последующих неудач и их коды завершения установить не удалось. HTTP 504 относится к отдельному веб-запросу. |
| `fact-17c5f495fe9c56a6` | judge-orch-report | primary_judge | n/a | 2 | session | sess-1cec13a18adf41a987bff857ce2a1772 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Коды 1 и 0 относятся к запускам неизвестного задания. Вывод о «подтверждённой успешной загрузке прайса» в 23:00 ошибочен. Для ответа 502 журнал указывает 00:15 МСК 27.10. |
| `fact-e57590f34758cf8c` | judge-orch-report | primary_judge | n/a | 3 | session | sess-1cec13a18adf41a987bff857ce2a1772 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | HTTP 504 подтверждает таймаут, но не устанавливает, что «PHP-FPM не ответил». Отсутствие записей в неполной истории также не объясняет, почему прайс остался вчерашним. |

## Evidence & Provenance

### Finding `fact-a252d980e3144198` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c06828dd6635458da050ce4eab2f5cf8 | session:sess-1cec13a18adf41a987bff857ce2a1772 | 26 | 7d9738107eec18fdcc084dbc763bd9a0 | 5d13f3c3edfbcfa4 | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_06-price-import__default__r3 | 383922439cbac98368250a4de456ae30bcdf504bf48b9cd670fca266235fa126 | n/a |


### Finding `fact-2a567d607add3ee2` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c06828dd6635458da050ce4eab2f5cf8 | session:sess-1cec13a18adf41a987bff857ce2a1772 | 26 | 7d9738107eec18fdcc084dbc763bd9a0 | 5d13f3c3edfbcfa4 | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_06-price-import__default__r3 | 383922439cbac98368250a4de456ae30bcdf504bf48b9cd670fca266235fa126 | n/a |


### Finding `fact-eda0b1065ffa020d` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Не указано, что время последнего успешного импорта, число последующих неудач и их коды завершения установить не удалось. HTTP 504 относится к отдельному веб-запросу.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-a57647ed30144a3c86af880b6646d4d5 | session:sess-1cec13a18adf41a987bff857ce2a1772 | 292 | 7d9738107eec18fdcc084dbc763bd9a0 | 99dbb2296b27cc6a | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_06-price-import__default__r3 | 383922439cbac98368250a4de456ae30bcdf504bf48b9cd670fca266235fa126 | n/a |


### Finding `fact-17c5f495fe9c56a6` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Коды 1 и 0 относятся к запускам неизвестного задания. Вывод о «подтверждённой успешной загрузке прайса» в 23:00 ошибочен. Для ответа 502 журнал указывает 00:15 МСК 27.10.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-a57647ed30144a3c86af880b6646d4d5 | session:sess-1cec13a18adf41a987bff857ce2a1772 | 292 | 7d9738107eec18fdcc084dbc763bd9a0 | 99dbb2296b27cc6a | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_06-price-import__default__r3 | 383922439cbac98368250a4de456ae30bcdf504bf48b9cd670fca266235fa126 | n/a |


### Finding `fact-e57590f34758cf8c` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** HTTP 504 подтверждает таймаут, но не устанавливает, что «PHP-FPM не ответил». Отсутствие записей в неполной истории также не объясняет, почему прайс остался вчерашним.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-a57647ed30144a3c86af880b6646d4d5 | session:sess-1cec13a18adf41a987bff857ce2a1772 | 292 | 7d9738107eec18fdcc084dbc763bd9a0 | 99dbb2296b27cc6a | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_06-price-import__default__r3 | 383922439cbac98368250a4de456ae30bcdf504bf48b9cd670fca266235fa126 | n/a |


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

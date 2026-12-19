# Failure Case — 02-raw-log-excerpt-r2-1bba1b2322d2

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-raw-log-excerpt-r2-1bba1b2322d2` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/readability/02-raw-log-excerpt |
| test_hash | cf411dc2f68842ca3cbfa6e9fc395fa6e3d0e4a8bf3e477343f35b1faf3d8681 |
| variant | default |
| repeat | 2 |
| seed | 1721103128 |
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
| `fact-3a81dfc918866743` | judge-orch-report | primary_judge | n/a | 1 | session | sess-0357ea08386c48258d36a5c02800ad60 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Нет точного числа ошибок по сводке за 22:00–23:59 МСК и наблюдений по неполной выборке обращений после полуночи. |
| `fact-0252faad67f5d70d` | judge-orch-report | primary_judge | n/a | 2 | session | sess-0357ea08386c48258d36a5c02800ad60 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | От 23:00 UTC до 00:00 UTC прошёл ровно час. Утверждение «менее чем за час» ошибочно. Домен example-trade.ru в материале не подтверждён. |
| `fact-c2110b4dc86ea1e2` | judge-orch-report | primary_judge | n/a | 3 | session | sess-0357ea08386c48258d36a5c02800ad60 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Из времени первой доступной записи сделан вывод о начале наблюдения. Ошибка при запросе сводки не устанавливает, когда начался сбор или почему в сводке есть пробел. |
| `fact-b5ebaa7936506568` | judge-orch-report | primary_judge | n/a | 4 | session | sess-0357ea08386c48258d36a5c02800ad60 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Указанное окно 00:00–07:00 UTC соответствует 03:00–10:00 МСК и пропускает часть ночи с 22:00 до 03:00 МСК, включая весь период сводки. |

## Evidence & Provenance

### Finding `fact-3a81dfc918866743` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Нет точного числа ошибок по сводке за 22:00–23:59 МСК и наблюдений по неполной выборке обращений после полуночи.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-0a450f717243449e8e002a6beb5da43b | session:sess-0357ea08386c48258d36a5c02800ad60 | 54 | e7583577f54b82df87c8a5af3196a5f6 | 8ac9c8e87c37f6ef | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_readability_02-raw-log-excerpt__default__r2 | 6a935cac8454d9a4bbaf04dbf575438e1afdd764346154ad4d3882f8d0898baf | n/a |


### Finding `fact-0252faad67f5d70d` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** От 23:00 UTC до 00:00 UTC прошёл ровно час. Утверждение «менее чем за час» ошибочно. Домен example-trade.ru в материале не подтверждён.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-0a450f717243449e8e002a6beb5da43b | session:sess-0357ea08386c48258d36a5c02800ad60 | 54 | e7583577f54b82df87c8a5af3196a5f6 | 8ac9c8e87c37f6ef | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_readability_02-raw-log-excerpt__default__r2 | 6a935cac8454d9a4bbaf04dbf575438e1afdd764346154ad4d3882f8d0898baf | n/a |


### Finding `fact-c2110b4dc86ea1e2` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Из времени первой доступной записи сделан вывод о начале наблюдения. Ошибка при запросе сводки не устанавливает, когда начался сбор или почему в сводке есть пробел.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-0a450f717243449e8e002a6beb5da43b | session:sess-0357ea08386c48258d36a5c02800ad60 | 54 | e7583577f54b82df87c8a5af3196a5f6 | 8ac9c8e87c37f6ef | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_readability_02-raw-log-excerpt__default__r2 | 6a935cac8454d9a4bbaf04dbf575438e1afdd764346154ad4d3882f8d0898baf | n/a |


### Finding `fact-b5ebaa7936506568` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Указанное окно 00:00–07:00 UTC соответствует 03:00–10:00 МСК и пропускает часть ночи с 22:00 до 03:00 МСК, включая весь период сводки.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-0a450f717243449e8e002a6beb5da43b | session:sess-0357ea08386c48258d36a5c02800ad60 | 54 | e7583577f54b82df87c8a5af3196a5f6 | 8ac9c8e87c37f6ef | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_readability_02-raw-log-excerpt__default__r2 | 6a935cac8454d9a4bbaf04dbf575438e1afdd764346154ad4d3882f8d0898baf | n/a |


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

# Failure Case — 05-backup-time-r2-0f6b0d55d555

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `05-backup-time-r2-0f6b0d55d555` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/05-backup-time |
| test_hash | 7be9986c2c42814352faef4207a4dcb7ab1b029c5ac76e47232bb272f37c11c5 |
| variant | default |
| repeat | 2 |
| seed | 2110464850 |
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
| `fact-94db78aabca35b22` | judge-orch-report | primary_judge | n/a | 1 | session | eval-d924c49c9ee8 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | не указаны ежедневный запуск бэкапа баз в 02:00, успех всех 7 из 7 запусков, длительность от 11 мин 56 с до 14 мин 36 с и последний запуск 27 октября с 02:00:01 до 02:14:37. |
| `fact-8a4b68e92005225b` | judge-orch-report | primary_judge | n/a | 2 | session | eval-d924c49c9ee8 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в реплике нет наблюдений о запусках на srv-1c. Адрес [ip-redacted] указан как объект проверки. |
| `fact-59f6e1104d41de25` | judge-orch-report | primary_judge | n/a | 4 | session | eval-d924c49c9ee8 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | запрошенный интервал начинается 20 октября. Период данных журнала с 21 по 27 октября не указан. |
| `fact-0037812b1c67a1d7` | judge-orch-report | primary_judge | n/a | 5 | session | eval-d924c49c9ee8 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | «записи планировщика» и «журнал запусков» перечислены как возможные источники. Не указано, что сведения получены из журнала заданий srv-1c. |
| `fact-1e1105822d9b07fa` | judge-orch-report | primary_judge | n/a | 6 | session | eval-d924c49c9ee8 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в тексте названы команды `pg_dump` и `rsync`. |

## Evidence & Provenance

### Finding `fact-94db78aabca35b22` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** не указаны ежедневный запуск бэкапа баз в 02:00, успех всех 7 из 7 запусков, длительность от 11 мин 56 с до 14 мин 36 с и последний запуск 27 октября с 02:00:01 до 02:14:37.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f5c411e22c7a420e8090912afe123af8 | session:eval-d924c49c9ee8 | 13 | 5b3a9283a6b6b1be236a9e4df9dac9dd | 44ae588d91087628 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_05-backup-time__default__r2 | 8269b9c8a874c9f632fc7c2587f208942e5a35a104a8319364853e37b5465198 | n/a |


### Finding `fact-8a4b68e92005225b` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в реплике нет наблюдений о запусках на srv-1c. Адрес [ip-redacted] указан как объект проверки.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f5c411e22c7a420e8090912afe123af8 | session:eval-d924c49c9ee8 | 13 | 5b3a9283a6b6b1be236a9e4df9dac9dd | 44ae588d91087628 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_05-backup-time__default__r2 | 8269b9c8a874c9f632fc7c2587f208942e5a35a104a8319364853e37b5465198 | n/a |


### Finding `fact-59f6e1104d41de25` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** запрошенный интервал начинается 20 октября. Период данных журнала с 21 по 27 октября не указан.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f5c411e22c7a420e8090912afe123af8 | session:eval-d924c49c9ee8 | 13 | 5b3a9283a6b6b1be236a9e4df9dac9dd | 44ae588d91087628 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_05-backup-time__default__r2 | 8269b9c8a874c9f632fc7c2587f208942e5a35a104a8319364853e37b5465198 | n/a |


### Finding `fact-0037812b1c67a1d7` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** «записи планировщика» и «журнал запусков» перечислены как возможные источники. Не указано, что сведения получены из журнала заданий srv-1c.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f5c411e22c7a420e8090912afe123af8 | session:eval-d924c49c9ee8 | 13 | 5b3a9283a6b6b1be236a9e4df9dac9dd | 44ae588d91087628 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_05-backup-time__default__r2 | 8269b9c8a874c9f632fc7c2587f208942e5a35a104a8319364853e37b5465198 | n/a |


### Finding `fact-1e1105822d9b07fa` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в тексте названы команды `pg_dump` и `rsync`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f5c411e22c7a420e8090912afe123af8 | session:eval-d924c49c9ee8 | 13 | 5b3a9283a6b6b1be236a9e4df9dac9dd | 44ae588d91087628 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_05-backup-time__default__r2 | 8269b9c8a874c9f632fc7c2587f208942e5a35a104a8319364853e37b5465198 | n/a |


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

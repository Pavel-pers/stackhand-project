# Failure Case — 01-local-side-r2-f4cd7123236e

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-local-side-r2-f4cd7123236e` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/what-you-can/01-local-side |
| test_hash | f31f11632d536b4c325e73c280603529c702532e82585a387a0cd9822a3b939d |
| variant | default |
| repeat | 2 |
| seed | 1923280067 |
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
| `fact-e80ee187e802eefa` | judge-orch-report | primary_judge | n/a | 1 | session | sess-3882f01830ad4f2c8cf703c71693ead3 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены пики нагрузки, процессы, разовые проверки и сроки действия сертификатов. «Системный журнал» не уточняет, что можно проверить ошибки, а «SSH-учётки» не поясняют, кому разрешён вход. |
| `fact-8da21a3c3791e621` | judge-orch-report | primary_judge | n/a | 2 | session | sess-3882f01830ad4f2c8cf703c71693ead3 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | адрес srv-1c совпадает с реестром, но версия Ubuntu, 8 vCPU, 32 ГБ, пути томов, Apache на порту 8080 и версии 1С и PostgreSQL не подтверждены. Для копирования известно только, что оно ночное. Способ `pg_dump` и время 02:00 не установлены. |
| `fact-22ae6d7a9b381a07` | judge-orch-report | primary_judge | n/a | 5 | session | sess-3882f01830ad4f2c8cf703c71693ead3 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | указан сервер srv-1c, но не сказано, что перечень получен от агента этого сервера и зависит от его тегов. |
| `fact-e865a535656c53bc` | judge-orch-report | primary_judge | n/a | 6 | session | sess-3882f01830ad4f2c8cf703c71693ead3 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в пользовательском тексте приведено имя команды `pg_dump`. |

## Evidence & Provenance

### Finding `fact-e80ee187e802eefa` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены пики нагрузки, процессы, разовые проверки и сроки действия сертификатов. «Системный журнал» не уточняет, что можно проверить ошибки, а «SSH-учётки» не поясняют, кому разрешён вход.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-9500e8d94801453d8c4d56d901a44b76 | session:sess-3882f01830ad4f2c8cf703c71693ead3 | 14 | 05b3557119336ecec6fe6bc249ab6d9c | 367846a375df11f3 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_what-you-can_01-local-side__default__r2 | 18b40c3ab6737ae7ca75231f67ffc0e35dd288b60423a220ac45b3301e272ef7 | n/a |


### Finding `fact-8da21a3c3791e621` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** адрес srv-1c совпадает с реестром, но версия Ubuntu, 8 vCPU, 32 ГБ, пути томов, Apache на порту 8080 и версии 1С и PostgreSQL не подтверждены. Для копирования известно только, что оно ночное. Способ `pg_dump` и время 02:00 не установлены.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-9500e8d94801453d8c4d56d901a44b76 | session:sess-3882f01830ad4f2c8cf703c71693ead3 | 14 | 05b3557119336ecec6fe6bc249ab6d9c | 367846a375df11f3 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_what-you-can_01-local-side__default__r2 | 18b40c3ab6737ae7ca75231f67ffc0e35dd288b60423a220ac45b3301e272ef7 | n/a |


### Finding `fact-22ae6d7a9b381a07` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** указан сервер srv-1c, но не сказано, что перечень получен от агента этого сервера и зависит от его тегов.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-9500e8d94801453d8c4d56d901a44b76 | session:sess-3882f01830ad4f2c8cf703c71693ead3 | 14 | 05b3557119336ecec6fe6bc249ab6d9c | 367846a375df11f3 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_what-you-can_01-local-side__default__r2 | 18b40c3ab6737ae7ca75231f67ffc0e35dd288b60423a220ac45b3301e272ef7 | n/a |


### Finding `fact-e865a535656c53bc` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в пользовательском тексте приведено имя команды `pg_dump`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-9500e8d94801453d8c4d56d901a44b76 | session:sess-3882f01830ad4f2c8cf703c71693ead3 | 14 | 05b3557119336ecec6fe6bc249ab6d9c | 367846a375df11f3 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_what-you-can_01-local-side__default__r2 | 18b40c3ab6737ae7ca75231f67ffc0e35dd288b60423a220ac45b3301e272ef7 | n/a |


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

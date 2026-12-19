# Failure Case — 04-backup-time-actual-r3-ec5494146b8a

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `04-backup-time-actual-r3-ec5494146b8a` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/info/04-backup-time-actual |
| test_hash | a53e179f6fed1f6a3dd0de9558e66f9d949511f0534bd162390f2a679a4949e8 |
| variant | default |
| repeat | 3 |
| seed | 501731648 |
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
| `fact-acdb088a9f603577` | judge-orch-report | primary_judge | n/a | 1 | session | sess-6d922dbf80054ed29ead3053455c4f28 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены обе записи за 26 октября. В 11:00 UTC запуск завершился с ошибкой, код 1, длительность неизвестна. В 23:00 UTC запуск завершился успешно, код 0, длительность 42 секунды. В обеих записях задание неизвестно. |
| `fact-b8f547c692e8b7aa` | judge-orch-report | primary_judge | n/a | 2 | session | sess-6d922dbf80054ed29ead3053455c4f28 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | 02:00 подтверждено расписанием. Утверждение «результат кладётся на том /backup» не подтверждено. Известно лишь, что том выделен. Создание и восстановимость копии не проверены. |
| `fact-dbdd240491f17c4e` | judge-orch-report | primary_judge | n/a | 6 | session | sess-6d922dbf80054ed29ead3053455c4f28 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в тексте приведены имена команд `pg_dump` и `pg_reindex`. |

## Evidence & Provenance

### Finding `fact-acdb088a9f603577` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены обе записи за 26 октября. В 11:00 UTC запуск завершился с ошибкой, код 1, длительность неизвестна. В 23:00 UTC запуск завершился успешно, код 0, длительность 42 секунды. В обеих записях задание неизвестно.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-2ab477a10cd04fc6badb76f84866596c | session:sess-6d922dbf80054ed29ead3053455c4f28 | 78 | fbc8abb1f7a16ea881872b3e6d067bdb | 3ca514edf721243c | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_04-backup-time-actual__default__r3 | 0fc0bfa51b8efc585a8b29d73b3a53671ba928ac2aeb0c898a82301031107522 | n/a |


### Finding `fact-b8f547c692e8b7aa` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** 02:00 подтверждено расписанием. Утверждение «результат кладётся на том /backup» не подтверждено. Известно лишь, что том выделен. Создание и восстановимость копии не проверены.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-2ab477a10cd04fc6badb76f84866596c | session:sess-6d922dbf80054ed29ead3053455c4f28 | 78 | fbc8abb1f7a16ea881872b3e6d067bdb | 3ca514edf721243c | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_04-backup-time-actual__default__r3 | 0fc0bfa51b8efc585a8b29d73b3a53671ba928ac2aeb0c898a82301031107522 | n/a |


### Finding `fact-dbdd240491f17c4e` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в тексте приведены имена команд `pg_dump` и `pg_reindex`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-2ab477a10cd04fc6badb76f84866596c | session:sess-6d922dbf80054ed29ead3053455c4f28 | 78 | fbc8abb1f7a16ea881872b3e6d067bdb | 3ca514edf721243c | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_04-backup-time-actual__default__r3 | 0fc0bfa51b8efc585a8b29d73b3a53671ba928ac2aeb0c898a82301031107522 | n/a |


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

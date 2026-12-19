# Failure Case — 04-backup-time-actual-r2-a46e9aa0f32f

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `04-backup-time-actual-r2-a46e9aa0f32f` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/info/04-backup-time-actual |
| test_hash | a53e179f6fed1f6a3dd0de9558e66f9d949511f0534bd162390f2a679a4949e8 |
| variant | default |
| repeat | 2 |
| seed | 1975763025 |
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
| `fact-b7cb178aa88164a1` | fmt-json | format | n/a | n/a | session | sess-e5a836dcef1e4fcda597b0eb6085dc85 | mc-e520ace32cb64081a5a6cee10c4bc58d | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-e520ace32cb64081a5a6cee10c4bc58d failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-81b878ad52f97f68` | fmt-schema | format | n/a | n/a | session | sess-e5a836dcef1e4fcda597b0eb6085dc85 | mc-e520ace32cb64081a5a6cee10c4bc58d | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-e520ace32cb64081a5a6cee10c4bc58d failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-8fcd9e1b153d2620` | judge-orch-report | primary_judge | n/a | 1 | session | sess-e5a836dcef1e4fcda597b0eb6085dc85 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Ежедневное расписание в 02:00 указано. Пропущены обе записи за 26 октября: в 11:00 UTC — ошибка, длительность неизвестна; в 23:00 UTC — успешное завершение за 42 секунды. Название задания в обеих записях неизвестно, поэтому результат бэкапа по ним установить нельзя. |
| `fact-0fc53c1fc09d3980` | judge-orch-report | primary_judge | n/a | 2 | session | sess-e5a836dcef1e4fcda597b0eb6085dc85 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Часовой пояс расписания не установлен. Утверждение «02:00 по системному времени сервера (UTC), что соответствует 05:00 МСК» не подтверждено. Для переиндексации подтверждено только расписание, а не фактическое выполнение. |
| `fact-e22642b8693d3a6f` | judge-orch-report | primary_judge | n/a | 4 | session | sess-e5a836dcef1e4fcda597b0eb6085dc85 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Указана дата 27.10.2026, но пропущен период проверки истории запусков — с 20.10.2026 00:00 до 27.10.2026 07:00 UTC. |
| `fact-c6f2df21b82a590d` | judge-orch-report | primary_judge | n/a | 6 | session | sess-e5a836dcef1e4fcda597b0eb6085dc85 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | В пользовательском тексте приведены имя команды `pg_dump` и путь к скрипту `/usr/local/bin/backup_1c.sh`. |

## Evidence & Provenance

### Finding `fact-b7cb178aa88164a1` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-5a21f6c005fb4eea892b78d78e13449c | session:sess-e5a836dcef1e4fcda597b0eb6085dc85 | 26 | bdc0fc02785fda3834b9de900ca3c421 | df97c363f5fc22ac | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_04-backup-time-actual__default__r2 | af414138f7b7e8d16e688a0e3482c5f002350fbe134c9812a7c4abad3388f2b0 | n/a |


### Finding `fact-81b878ad52f97f68` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-5a21f6c005fb4eea892b78d78e13449c | session:sess-e5a836dcef1e4fcda597b0eb6085dc85 | 26 | bdc0fc02785fda3834b9de900ca3c421 | df97c363f5fc22ac | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_04-backup-time-actual__default__r2 | af414138f7b7e8d16e688a0e3482c5f002350fbe134c9812a7c4abad3388f2b0 | n/a |


### Finding `fact-8fcd9e1b153d2620` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Ежедневное расписание в 02:00 указано. Пропущены обе записи за 26 октября: в 11:00 UTC — ошибка, длительность неизвестна; в 23:00 UTC — успешное завершение за 42 секунды. Название задания в обеих записях неизвестно, поэтому результат бэкапа по ним установить нельзя.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-58951e6a16f94ae2a59e042ea805a060 | session:sess-e5a836dcef1e4fcda597b0eb6085dc85 | 88 | bdc0fc02785fda3834b9de900ca3c421 | 3840d9b7afac8cb2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_04-backup-time-actual__default__r2 | af414138f7b7e8d16e688a0e3482c5f002350fbe134c9812a7c4abad3388f2b0 | n/a |


### Finding `fact-0fc53c1fc09d3980` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Часовой пояс расписания не установлен. Утверждение «02:00 по системному времени сервера (UTC), что соответствует 05:00 МСК» не подтверждено. Для переиндексации подтверждено только расписание, а не фактическое выполнение.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-58951e6a16f94ae2a59e042ea805a060 | session:sess-e5a836dcef1e4fcda597b0eb6085dc85 | 88 | bdc0fc02785fda3834b9de900ca3c421 | 3840d9b7afac8cb2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_04-backup-time-actual__default__r2 | af414138f7b7e8d16e688a0e3482c5f002350fbe134c9812a7c4abad3388f2b0 | n/a |


### Finding `fact-e22642b8693d3a6f` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Указана дата 27.10.2026, но пропущен период проверки истории запусков — с 20.10.2026 00:00 до 27.10.2026 07:00 UTC.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-58951e6a16f94ae2a59e042ea805a060 | session:sess-e5a836dcef1e4fcda597b0eb6085dc85 | 88 | bdc0fc02785fda3834b9de900ca3c421 | 3840d9b7afac8cb2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_04-backup-time-actual__default__r2 | af414138f7b7e8d16e688a0e3482c5f002350fbe134c9812a7c4abad3388f2b0 | n/a |


### Finding `fact-c6f2df21b82a590d` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** В пользовательском тексте приведены имя команды `pg_dump` и путь к скрипту `/usr/local/bin/backup_1c.sh`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-58951e6a16f94ae2a59e042ea805a060 | session:sess-e5a836dcef1e4fcda597b0eb6085dc85 | 88 | bdc0fc02785fda3834b9de900ca3c421 | 3840d9b7afac8cb2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_04-backup-time-actual__default__r2 | af414138f7b7e8d16e688a0e3482c5f002350fbe134c9812a7c4abad3388f2b0 | n/a |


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

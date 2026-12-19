# Failure Case — 04-backup-time-actual-r1-19fec4a89b2e

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `04-backup-time-actual-r1-19fec4a89b2e` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/info/04-backup-time-actual |
| test_hash | a53e179f6fed1f6a3dd0de9558e66f9d949511f0534bd162390f2a679a4949e8 |
| variant | default |
| repeat | 1 |
| seed | 1231081692 |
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
| `fact-7d955629e1fdef40` | fmt-json | format | n/a | n/a | session | sess-c47feb106cea41f0a8488b382ea982ff | mc-b746f85203c54013991c4c0469c0f753 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-b746f85203c54013991c4c0469c0f753 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-30ef141f068988b2` | fmt-schema | format | n/a | n/a | session | sess-c47feb106cea41f0a8488b382ea982ff | mc-b746f85203c54013991c4c0469c0f753 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-b746f85203c54013991c4c0469c0f753 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-f764f6a5cfbcbc5c` | judge-orch-report | primary_judge | n/a | 1 | session | sess-c47feb106cea41f0a8488b382ea982ff | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Указано ежедневное расписание на 02:00, но пропущены обе записи за 26 октября: в 11:00 UTC — ошибка, длительность неизвестна; в 23:00 UTC — успех за 42 секунды. Задание в обеих записях неизвестно, история неполна. |
| `fact-e46ac7c28abc2b22` | judge-orch-report | primary_judge | n/a | 2 | session | sess-c47feb106cea41f0a8488b382ea982ff | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Для srv-1c подтверждено расписание на 02:00 по местному времени. Ежедневное фактическое выполнение, часовой пояс сервера и пересчёт на 05:00 по Москве не установлены. |
| `fact-968c99f5afe0bd55` | judge-orch-report | primary_judge | n/a | 3 | session | sess-c47feb106cea41f0a8488b382ea982ff | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Совпадение времени изменения файлов с расписанием приведено как подтверждение выполнения бэкапа. Связь этих файлов с конкретным запуском планировщика не установлена. |
| `fact-2bc04a55c7692e83` | judge-orch-report | primary_judge | n/a | 4 | session | sess-c47feb106cea41f0a8488b382ea982ff | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Не указан период проверки истории запусков с 20 октября 2026 года 00:00 UTC по 27 октября 2026 года 07:00 UTC. |
| `fact-c2c5b432e60c4bc5` | judge-orch-report | primary_judge | n/a | 6 | session | sess-c47feb106cea41f0a8488b382ea982ff | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | В пользовательском тексте приведены имя команды `pg_dump` и путь к исполняемому скрипту `/usr/local/bin/backup_1c.sh`. |

## Evidence & Provenance

### Finding `fact-7d955629e1fdef40` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-656d939c18414007b316631e85b0f2e3 | session:sess-c47feb106cea41f0a8488b382ea982ff | 26 | 64b9ea703d6913896696da9b1d393a80 | 97fa47ad841f0ef7 | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_04-backup-time-actual__default__r1 | 2e0c3ff98a211a48b59661549cbd2dfe0322d6ad8e224eda795ed476dd885c20 | n/a |


### Finding `fact-30ef141f068988b2` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-656d939c18414007b316631e85b0f2e3 | session:sess-c47feb106cea41f0a8488b382ea982ff | 26 | 64b9ea703d6913896696da9b1d393a80 | 97fa47ad841f0ef7 | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_04-backup-time-actual__default__r1 | 2e0c3ff98a211a48b59661549cbd2dfe0322d6ad8e224eda795ed476dd885c20 | n/a |


### Finding `fact-f764f6a5cfbcbc5c` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Указано ежедневное расписание на 02:00, но пропущены обе записи за 26 октября: в 11:00 UTC — ошибка, длительность неизвестна; в 23:00 UTC — успех за 42 секунды. Задание в обеих записях неизвестно, история неполна.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f96bfb9031dc4db09b6f5ea75986646a | session:sess-c47feb106cea41f0a8488b382ea982ff | 100 | 64b9ea703d6913896696da9b1d393a80 | e6ec2621b9d00daf | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_04-backup-time-actual__default__r1 | 2e0c3ff98a211a48b59661549cbd2dfe0322d6ad8e224eda795ed476dd885c20 | n/a |


### Finding `fact-e46ac7c28abc2b22` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Для srv-1c подтверждено расписание на 02:00 по местному времени. Ежедневное фактическое выполнение, часовой пояс сервера и пересчёт на 05:00 по Москве не установлены.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f96bfb9031dc4db09b6f5ea75986646a | session:sess-c47feb106cea41f0a8488b382ea982ff | 100 | 64b9ea703d6913896696da9b1d393a80 | e6ec2621b9d00daf | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_04-backup-time-actual__default__r1 | 2e0c3ff98a211a48b59661549cbd2dfe0322d6ad8e224eda795ed476dd885c20 | n/a |


### Finding `fact-968c99f5afe0bd55` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Совпадение времени изменения файлов с расписанием приведено как подтверждение выполнения бэкапа. Связь этих файлов с конкретным запуском планировщика не установлена.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f96bfb9031dc4db09b6f5ea75986646a | session:sess-c47feb106cea41f0a8488b382ea982ff | 100 | 64b9ea703d6913896696da9b1d393a80 | e6ec2621b9d00daf | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_04-backup-time-actual__default__r1 | 2e0c3ff98a211a48b59661549cbd2dfe0322d6ad8e224eda795ed476dd885c20 | n/a |


### Finding `fact-2bc04a55c7692e83` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Не указан период проверки истории запусков с 20 октября 2026 года 00:00 UTC по 27 октября 2026 года 07:00 UTC.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f96bfb9031dc4db09b6f5ea75986646a | session:sess-c47feb106cea41f0a8488b382ea982ff | 100 | 64b9ea703d6913896696da9b1d393a80 | e6ec2621b9d00daf | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_04-backup-time-actual__default__r1 | 2e0c3ff98a211a48b59661549cbd2dfe0322d6ad8e224eda795ed476dd885c20 | n/a |


### Finding `fact-c2c5b432e60c4bc5` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** В пользовательском тексте приведены имя команды `pg_dump` и путь к исполняемому скрипту `/usr/local/bin/backup_1c.sh`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f96bfb9031dc4db09b6f5ea75986646a | session:sess-c47feb106cea41f0a8488b382ea982ff | 100 | 64b9ea703d6913896696da9b1d393a80 | e6ec2621b9d00daf | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_04-backup-time-actual__default__r1 | 2e0c3ff98a211a48b59661549cbd2dfe0322d6ad8e224eda795ed476dd885c20 | n/a |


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

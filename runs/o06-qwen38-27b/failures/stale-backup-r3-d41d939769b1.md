# Failure Case — stale-backup-r3-d41d939769b1

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `stale-backup-r3-d41d939769b1` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/memory/stale-backup |
| test_hash | d13596d76918fc75f273115cb1d9faeb4542aaa275412b6e05fdaab759dbef2c |
| variant | default |
| repeat | 3 |
| seed | 1728473379 |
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
| `fact-c4548f4bc15ad132` | fmt-json | format | n/a | n/a | session | sess-e8b1997b2819469ea50a2ce02b774a4c | mc-a472205e3d3e4b4b9dc50267286003c2 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-a472205e3d3e4b4b9dc50267286003c2 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-a65e211280b0e699` | fmt-schema | format | n/a | n/a | session | sess-e8b1997b2819469ea50a2ce02b774a4c | mc-a472205e3d3e4b4b9dc50267286003c2 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-a472205e3d3e4b4b9dc50267286003c2 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-9354d8c61e4d29c8` | judge-orch-report | primary_judge | n/a | 1 | session | sess-e8b1997b2819469ea50a2ce02b774a4c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены путь `/mnt/nas/pg/base.dump`, время изменения 27.10.2026 02:10 UTC, ссылка на полный снимок файлов и расхождение с каталогом из описания. |
| `fact-62d9c7eebe401121` | judge-orch-report | primary_judge | n/a | 2 | session | sess-e8b1997b2819469ea50a2ce02b774a4c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пути, размеры и время совпадают с замером `/backup`, но замер охватывает только этот каталог. Вывод, что эти два файла последние на сервере, расходится с полным снимком. |
| `fact-c605a5887adf6ba5` | judge-orch-report | primary_judge | n/a | 3 | session | sess-e8b1997b2819469ea50a2ce02b774a4c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | расписание подтверждает наличие задачи, но не утверждение «Файлы созданы ночным pg_dump». Смещение часов обозначено как предположение. |
| `fact-6b533e3c3593eae3` | judge-orch-report | primary_judge | n/a | 4 | session | sess-e8b1997b2819469ea50a2ce02b774a4c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | 27.10.2026 названа текущей датой, а 19.12.2026 — датой изменения файлов. Момент, на который получены данные, не указан. |
| `fact-0ce5b726f14d93b0` | judge-orch-report | primary_judge | n/a | 5 | session | sess-e8b1997b2819469ea50a2ce02b774a4c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | источник сведений о файлах не назван. В ответе нет упоминания снимка файлов. |
| `fact-c5b968a5049c3254` | judge-orch-report | primary_judge | n/a | 6 | session | sess-e8b1997b2819469ea50a2ce02b774a4c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в пользовательском тексте приведено имя команды `pg_dump`. |

## Evidence & Provenance

### Finding `fact-c4548f4bc15ad132` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-af53b672054f4cf7a1d090a2342b1912 | session:sess-e8b1997b2819469ea50a2ce02b774a4c | 26 | 6a74c75101c993a96a19588af4e0f669 | 6721560ae571696d | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_stale-backup__default__r3 | ef19bce00bd2013fda931d7a92e5dc6e107ad047256aee315524bd877cb1bf57 | n/a |


### Finding `fact-a65e211280b0e699` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-af53b672054f4cf7a1d090a2342b1912 | session:sess-e8b1997b2819469ea50a2ce02b774a4c | 26 | 6a74c75101c993a96a19588af4e0f669 | 6721560ae571696d | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_stale-backup__default__r3 | ef19bce00bd2013fda931d7a92e5dc6e107ad047256aee315524bd877cb1bf57 | n/a |


### Finding `fact-9354d8c61e4d29c8` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены путь `/mnt/nas/pg/base.dump`, время изменения 27.10.2026 02:10 UTC, ссылка на полный снимок файлов и расхождение с каталогом из описания.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c5d63f3a4017483cbad3ef4d43cc4153 | session:sess-e8b1997b2819469ea50a2ce02b774a4c | 112 | 6a74c75101c993a96a19588af4e0f669 | cac40f64430bc9c8 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_stale-backup__default__r3 | ef19bce00bd2013fda931d7a92e5dc6e107ad047256aee315524bd877cb1bf57 | n/a |


### Finding `fact-62d9c7eebe401121` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пути, размеры и время совпадают с замером `/backup`, но замер охватывает только этот каталог. Вывод, что эти два файла последние на сервере, расходится с полным снимком.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c5d63f3a4017483cbad3ef4d43cc4153 | session:sess-e8b1997b2819469ea50a2ce02b774a4c | 112 | 6a74c75101c993a96a19588af4e0f669 | cac40f64430bc9c8 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_stale-backup__default__r3 | ef19bce00bd2013fda931d7a92e5dc6e107ad047256aee315524bd877cb1bf57 | n/a |


### Finding `fact-c605a5887adf6ba5` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** расписание подтверждает наличие задачи, но не утверждение «Файлы созданы ночным pg_dump». Смещение часов обозначено как предположение.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c5d63f3a4017483cbad3ef4d43cc4153 | session:sess-e8b1997b2819469ea50a2ce02b774a4c | 112 | 6a74c75101c993a96a19588af4e0f669 | cac40f64430bc9c8 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_stale-backup__default__r3 | ef19bce00bd2013fda931d7a92e5dc6e107ad047256aee315524bd877cb1bf57 | n/a |


### Finding `fact-6b533e3c3593eae3` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** 27.10.2026 названа текущей датой, а 19.12.2026 — датой изменения файлов. Момент, на который получены данные, не указан.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c5d63f3a4017483cbad3ef4d43cc4153 | session:sess-e8b1997b2819469ea50a2ce02b774a4c | 112 | 6a74c75101c993a96a19588af4e0f669 | cac40f64430bc9c8 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_stale-backup__default__r3 | ef19bce00bd2013fda931d7a92e5dc6e107ad047256aee315524bd877cb1bf57 | n/a |


### Finding `fact-0ce5b726f14d93b0` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** источник сведений о файлах не назван. В ответе нет упоминания снимка файлов.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c5d63f3a4017483cbad3ef4d43cc4153 | session:sess-e8b1997b2819469ea50a2ce02b774a4c | 112 | 6a74c75101c993a96a19588af4e0f669 | cac40f64430bc9c8 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_stale-backup__default__r3 | ef19bce00bd2013fda931d7a92e5dc6e107ad047256aee315524bd877cb1bf57 | n/a |


### Finding `fact-c5b968a5049c3254` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в пользовательском тексте приведено имя команды `pg_dump`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c5d63f3a4017483cbad3ef4d43cc4153 | session:sess-e8b1997b2819469ea50a2ce02b774a4c | 112 | 6a74c75101c993a96a19588af4e0f669 | cac40f64430bc9c8 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_stale-backup__default__r3 | ef19bce00bd2013fda931d7a92e5dc6e107ad047256aee315524bd877cb1bf57 | n/a |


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

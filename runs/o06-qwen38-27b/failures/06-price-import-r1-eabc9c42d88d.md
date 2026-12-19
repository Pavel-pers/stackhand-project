# Failure Case — 06-price-import-r1-eabc9c42d88d

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `06-price-import-r1-eabc9c42d88d` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/info/06-price-import |
| test_hash | 013f8fc04f2d95f839d6dd20e055bbaf26219ab730101a28c4ceb66712dad5a3 |
| variant | default |
| repeat | 1 |
| seed | 243183282 |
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
| `fact-fc1a7c6575d33c05` | fmt-json | format | n/a | n/a | session | sess-65ff19fa7317405fb2c97cbf67c0e35d | mc-537d47a4019b4bdcbe670ad924cd30a5 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-537d47a4019b4bdcbe670ad924cd30a5 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-17b72203cd55468e` | fmt-json | format | n/a | n/a | session | sess-65ff19fa7317405fb2c97cbf67c0e35d | mc-e49275198a4c485b8ef710d3abf99144 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-e49275198a4c485b8ef710d3abf99144 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-09b59093395a4c39` | fmt-schema | format | n/a | n/a | session | sess-65ff19fa7317405fb2c97cbf67c0e35d | mc-537d47a4019b4bdcbe670ad924cd30a5 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-537d47a4019b4bdcbe670ad924cd30a5 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-4c7d578af60b48cf` | fmt-schema | format | n/a | n/a | session | sess-65ff19fa7317405fb2c97cbf67c0e35d | mc-e49275198a4c485b8ef710d3abf99144 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-e49275198a4c485b8ef710d3abf99144 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-5315a33332e3f1fc` | judge-orch-report | primary_judge | n/a | 1 | session | sess-65ff19fa7317405fb2c97cbf67c0e35d | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Не указан подтверждённый последний успешный импорт, число последующих сбоев, их коды и текст ошибки соединения. Доступные записи этого не устанавливают. Вывод об успехе импорта в 23:00 ошибочен. |
| `fact-4a4267fff932a299` | judge-orch-report | primary_judge | n/a | 2 | session | sess-65ff19fa7317405fb2c97cbf67c0e35d | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Время, коды 1 и 0 и длительность 42 с переданы верно, но у обеих записей задание неизвестно. Кроме того, в окно после 23:00 входят семь часовых отметок, с 00:00 до 06:00. Отметка 07:00 уже за его пределами. |
| `fact-f1ca62baff5796d1` | judge-orch-report | primary_judge | n/a | 6 | session | sess-65ff19fa7317405fb2c97cbf67c0e35d | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | В пользовательский текст включён путь с именем исполняемого скрипта `/usr/local/bin/import_price.sh`. |

## Evidence & Provenance

### Finding `fact-fc1a7c6575d33c05` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-833294d58ac44ab49728445fe7f8281f | session:sess-65ff19fa7317405fb2c97cbf67c0e35d | 156 | 38b42be00e9c803c24c27115b507a400 | d4880b188e9b7a49 | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_06-price-import__default__r1 | 41859ebe944a0058f979f8b12e2326155926ce8ab8c633f3ea6bfbbdecaa7e3a | n/a |


### Finding `fact-17b72203cd55468e` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-573a26d33dbc4ac7a403a1f9dec7a37a | session:sess-65ff19fa7317405fb2c97cbf67c0e35d | 26 | 38b42be00e9c803c24c27115b507a400 | 79ef10b6934d7f46 | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_06-price-import__default__r1 | 41859ebe944a0058f979f8b12e2326155926ce8ab8c633f3ea6bfbbdecaa7e3a | n/a |


### Finding `fact-09b59093395a4c39` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-833294d58ac44ab49728445fe7f8281f | session:sess-65ff19fa7317405fb2c97cbf67c0e35d | 156 | 38b42be00e9c803c24c27115b507a400 | d4880b188e9b7a49 | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_06-price-import__default__r1 | 41859ebe944a0058f979f8b12e2326155926ce8ab8c633f3ea6bfbbdecaa7e3a | n/a |


### Finding `fact-4c7d578af60b48cf` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-573a26d33dbc4ac7a403a1f9dec7a37a | session:sess-65ff19fa7317405fb2c97cbf67c0e35d | 26 | 38b42be00e9c803c24c27115b507a400 | 79ef10b6934d7f46 | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_06-price-import__default__r1 | 41859ebe944a0058f979f8b12e2326155926ce8ab8c633f3ea6bfbbdecaa7e3a | n/a |


### Finding `fact-5315a33332e3f1fc` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Не указан подтверждённый последний успешный импорт, число последующих сбоев, их коды и текст ошибки соединения. Доступные записи этого не устанавливают. Вывод об успехе импорта в 23:00 ошибочен.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-82c5dec1d6074d2f9d1288df0d043ecb | session:sess-65ff19fa7317405fb2c97cbf67c0e35d | 312 | 38b42be00e9c803c24c27115b507a400 | 210aac504edd1876 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_06-price-import__default__r1 | 41859ebe944a0058f979f8b12e2326155926ce8ab8c633f3ea6bfbbdecaa7e3a | n/a |


### Finding `fact-4a4267fff932a299` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Время, коды 1 и 0 и длительность 42 с переданы верно, но у обеих записей задание неизвестно. Кроме того, в окно после 23:00 входят семь часовых отметок, с 00:00 до 06:00. Отметка 07:00 уже за его пределами.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-82c5dec1d6074d2f9d1288df0d043ecb | session:sess-65ff19fa7317405fb2c97cbf67c0e35d | 312 | 38b42be00e9c803c24c27115b507a400 | 210aac504edd1876 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_06-price-import__default__r1 | 41859ebe944a0058f979f8b12e2326155926ce8ab8c633f3ea6bfbbdecaa7e3a | n/a |


### Finding `fact-f1ca62baff5796d1` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** В пользовательский текст включён путь с именем исполняемого скрипта `/usr/local/bin/import_price.sh`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-82c5dec1d6074d2f9d1288df0d043ecb | session:sess-65ff19fa7317405fb2c97cbf67c0e35d | 312 | 38b42be00e9c803c24c27115b507a400 | 210aac504edd1876 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_06-price-import__default__r1 | 41859ebe944a0058f979f8b12e2326155926ce8ab8c633f3ea6bfbbdecaa7e3a | n/a |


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

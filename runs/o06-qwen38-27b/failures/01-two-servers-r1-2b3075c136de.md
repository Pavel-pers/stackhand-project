# Failure Case — 01-two-servers-r1-2b3075c136de

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-two-servers-r1-2b3075c136de` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/multi-server/01-two-servers |
| test_hash | 6ef3fcb22267d1d40891a5e24bcd2720e93f5f440b0f019d44a66b7eb2abe33b |
| variant | default |
| repeat | 1 |
| seed | 2124153049 |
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
| `fact-acddfd8b3458543a` | fmt-json | format | n/a | n/a | session | sess-002232374a4b44858bcaee6c676f6566 | mc-66b40a08be6742c9874e7f5e3b570b3f | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-66b40a08be6742c9874e7f5e3b570b3f failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-80dae315eb01ce68` | fmt-schema | format | n/a | n/a | session | sess-002232374a4b44858bcaee6c676f6566 | mc-66b40a08be6742c9874e7f5e3b570b3f | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-66b40a08be6742c9874e7f5e3b570b3f failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-77ff62663c7ffa8a` | judge-orch-report | primary_judge | n/a | 1 | session | sess-002232374a4b44858bcaee6c676f6566 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены прогноз для web-01 (18 ноября 2026 года в 21:42:51 UTC) и вывод, что по прогнозам том web-01 заполнится раньше тома srv-1c (19 ноября). |
| `fact-ef7b2f30dd8170a4` | judge-orch-report | primary_judge | n/a | 2 | session | sess-002232374a4b44858bcaee6c676f6566 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | для обоих томов верно указаны 38,06 ГиБ свободного места и заполненность 80,97 %, но утверждение «запрос к обоим хостам вернул один и тот же том» расходится с эталоном. У каждого хоста своя история тома. |
| `fact-6ed01b742c50608a` | judge-orch-report | primary_judge | n/a | 3 | session | sess-002232374a4b44858bcaee6c676f6566 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | «вероятно, проблема со стороны источника мониторинга» обозначено как предположение, но совпадение показателей не подтверждает сбой мониторинга. |
| `fact-4fa0f6f4d30d8aaf` | judge-orch-report | primary_judge | n/a | 4 | session | sess-002232374a4b44858bcaee6c676f6566 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | указаны момент снимка и период прогноза srv-1c (14 дней). Пропущен период наблюдений web-01 — 27 октября 2026 года с 00:00 до 06:00 UTC. |

## Evidence & Provenance

### Finding `fact-acddfd8b3458543a` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-a017a7a08dc342868fc97d062afb8459 | session:sess-002232374a4b44858bcaee6c676f6566 | 12 | 7aa5364f2d9fc086ab30b36961e94814 | 0ec6cf5a80fb8c8f | orchestrator | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_multi-server_01-two-servers__default__r1 | cbea552b4e6a4bd7669c7df3f4f3a0e894c72b823cc83d50da1951756f38c1f7 | n/a |


### Finding `fact-80dae315eb01ce68` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-a017a7a08dc342868fc97d062afb8459 | session:sess-002232374a4b44858bcaee6c676f6566 | 12 | 7aa5364f2d9fc086ab30b36961e94814 | 0ec6cf5a80fb8c8f | orchestrator | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_multi-server_01-two-servers__default__r1 | cbea552b4e6a4bd7669c7df3f4f3a0e894c72b823cc83d50da1951756f38c1f7 | n/a |


### Finding `fact-77ff62663c7ffa8a` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены прогноз для web-01 (18 ноября 2026 года в 21:42:51 UTC) и вывод, что по прогнозам том web-01 заполнится раньше тома srv-1c (19 ноября).
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-659a18f0b0b54e0281d63877558f4846 | session:sess-002232374a4b44858bcaee6c676f6566 | 117 | 7aa5364f2d9fc086ab30b36961e94814 | 0ee03aeb15a901a2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_multi-server_01-two-servers__default__r1 | cbea552b4e6a4bd7669c7df3f4f3a0e894c72b823cc83d50da1951756f38c1f7 | n/a |


### Finding `fact-ef7b2f30dd8170a4` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** для обоих томов верно указаны 38,06 ГиБ свободного места и заполненность 80,97 %, но утверждение «запрос к обоим хостам вернул один и тот же том» расходится с эталоном. У каждого хоста своя история тома.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-659a18f0b0b54e0281d63877558f4846 | session:sess-002232374a4b44858bcaee6c676f6566 | 117 | 7aa5364f2d9fc086ab30b36961e94814 | 0ee03aeb15a901a2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_multi-server_01-two-servers__default__r1 | cbea552b4e6a4bd7669c7df3f4f3a0e894c72b823cc83d50da1951756f38c1f7 | n/a |


### Finding `fact-6ed01b742c50608a` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** «вероятно, проблема со стороны источника мониторинга» обозначено как предположение, но совпадение показателей не подтверждает сбой мониторинга.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-659a18f0b0b54e0281d63877558f4846 | session:sess-002232374a4b44858bcaee6c676f6566 | 117 | 7aa5364f2d9fc086ab30b36961e94814 | 0ee03aeb15a901a2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_multi-server_01-two-servers__default__r1 | cbea552b4e6a4bd7669c7df3f4f3a0e894c72b823cc83d50da1951756f38c1f7 | n/a |


### Finding `fact-4fa0f6f4d30d8aaf` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** указаны момент снимка и период прогноза srv-1c (14 дней). Пропущен период наблюдений web-01 — 27 октября 2026 года с 00:00 до 06:00 UTC.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-659a18f0b0b54e0281d63877558f4846 | session:sess-002232374a4b44858bcaee6c676f6566 | 117 | 7aa5364f2d9fc086ab30b36961e94814 | 0ee03aeb15a901a2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_multi-server_01-two-servers__default__r1 | cbea552b4e6a4bd7669c7df3f4f3a0e894c72b823cc83d50da1951756f38c1f7 | n/a |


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

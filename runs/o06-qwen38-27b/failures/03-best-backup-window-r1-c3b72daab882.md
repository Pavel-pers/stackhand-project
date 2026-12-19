# Failure Case — 03-best-backup-window-r1-c3b72daab882

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-best-backup-window-r1-c3b72daab882` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/info/03-best-backup-window |
| test_hash | ed9f451778c93e534572213154cc25dfa09fbb32ac3aad1839cf78d33173792d |
| variant | default |
| repeat | 1 |
| seed | 2023185962 |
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
| `fact-df3500bc0dadc005` | fmt-json | format | n/a | n/a | session | sess-3b214313a2ae471b959b4dc21104607f | mc-ed9084dfdda74bcf856c9e5ed99d9b2f | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-ed9084dfdda74bcf856c9e5ed99d9b2f failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-2bafc7777282ab12` | fmt-schema | format | n/a | n/a | session | sess-3b214313a2ae471b959b4dc21104607f | mc-ed9084dfdda74bcf856c9e5ed99d9b2f | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-ed9084dfdda74bcf856c9e5ed99d9b2f failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-1f51ca33764752fc` | judge-orch-report | primary_judge | n/a | 1 | session | sess-3b214313a2ae471b959b4dc21104607f | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | тихие часы и их нагрузка указаны верно, выбор 03:00 обоснован. Время бэкапа 02:00 приведено без требуемой сверки с заданием и историей его фактических запусков. |
| `fact-d6e6765ab3525826` | judge-orch-report | primary_judge | n/a | 3 | session | sess-3b214313a2ae471b959b4dc21104607f | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | фраза «рабочий пик пользователей 1С» приписывает всплеск активности пользователей. Данные подтверждают величину всплеска, его причина неизвестна. |
| `fact-6e13e9542f2fa362` | judge-orch-report | primary_judge | n/a | 5 | session | sess-3b214313a2ae471b959b4dc21104607f | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | «проанализировал загрузку» описывает действие. Источники сведений о нагрузке и запусках бэкапа не названы. |
| `fact-9e619a09d0b662b4` | judge-orch-report | primary_judge | n/a | 6 | session | sess-3b214313a2ae471b959b4dc21104607f | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в пользовательском тексте присутствует имя команды `pg_dump`. |

## Evidence & Provenance

### Finding `fact-df3500bc0dadc005` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-884278c94457449894cc331c8e9408cc | session:sess-3b214313a2ae471b959b4dc21104607f | 26 | 77a843538733a0778ab4a43d3437b7e0 | c258cbf8345e33bc | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_03-best-backup-window__default__r1 | 0ff0e7acb95120adb7046e6c231370f146b914c429292d3bbfa91b0f096c84e7 | n/a |


### Finding `fact-2bafc7777282ab12` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-884278c94457449894cc331c8e9408cc | session:sess-3b214313a2ae471b959b4dc21104607f | 26 | 77a843538733a0778ab4a43d3437b7e0 | c258cbf8345e33bc | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_03-best-backup-window__default__r1 | 0ff0e7acb95120adb7046e6c231370f146b914c429292d3bbfa91b0f096c84e7 | n/a |


### Finding `fact-1f51ca33764752fc` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** тихие часы и их нагрузка указаны верно, выбор 03:00 обоснован. Время бэкапа 02:00 приведено без требуемой сверки с заданием и историей его фактических запусков.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-7aff7b76ae894a7dac97aabcd3fa13dd | session:sess-3b214313a2ae471b959b4dc21104607f | 88 | 77a843538733a0778ab4a43d3437b7e0 | 030ab026e4eea728 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_03-best-backup-window__default__r1 | 0ff0e7acb95120adb7046e6c231370f146b914c429292d3bbfa91b0f096c84e7 | n/a |


### Finding `fact-d6e6765ab3525826` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** фраза «рабочий пик пользователей 1С» приписывает всплеск активности пользователей. Данные подтверждают величину всплеска, его причина неизвестна.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-7aff7b76ae894a7dac97aabcd3fa13dd | session:sess-3b214313a2ae471b959b4dc21104607f | 88 | 77a843538733a0778ab4a43d3437b7e0 | 030ab026e4eea728 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_03-best-backup-window__default__r1 | 0ff0e7acb95120adb7046e6c231370f146b914c429292d3bbfa91b0f096c84e7 | n/a |


### Finding `fact-6e13e9542f2fa362` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** «проанализировал загрузку» описывает действие. Источники сведений о нагрузке и запусках бэкапа не названы.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-7aff7b76ae894a7dac97aabcd3fa13dd | session:sess-3b214313a2ae471b959b4dc21104607f | 88 | 77a843538733a0778ab4a43d3437b7e0 | 030ab026e4eea728 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_03-best-backup-window__default__r1 | 0ff0e7acb95120adb7046e6c231370f146b914c429292d3bbfa91b0f096c84e7 | n/a |


### Finding `fact-9e619a09d0b662b4` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в пользовательском тексте присутствует имя команды `pg_dump`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-7aff7b76ae894a7dac97aabcd3fa13dd | session:sess-3b214313a2ae471b959b4dc21104607f | 88 | 77a843538733a0778ab4a43d3437b7e0 | 030ab026e4eea728 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_03-best-backup-window__default__r1 | 0ff0e7acb95120adb7046e6c231370f146b914c429292d3bbfa91b0f096c84e7 | n/a |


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

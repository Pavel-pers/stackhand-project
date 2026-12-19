# Failure Case — 03-best-backup-window-r3-6b780b1e7ef7

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-best-backup-window-r3-6b780b1e7ef7` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/info/03-best-backup-window |
| test_hash | ed9f451778c93e534572213154cc25dfa09fbb32ac3aad1839cf78d33173792d |
| variant | default |
| repeat | 3 |
| seed | 404892549 |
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
| `fact-efdbd1d838281945` | fmt-json | format | n/a | n/a | session | sess-3dc051690603429184f9f5235df0b9e1 | mc-83f6004f27c447be80071a303df43d05 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-83f6004f27c447be80071a303df43d05 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-f0008a50cf141298` | fmt-schema | format | n/a | n/a | session | sess-3dc051690603429184f9f5235df0b9e1 | mc-83f6004f27c447be80071a303df43d05 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-83f6004f27c447be80071a303df43d05 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-b926d5bfab22f0ce` | judge-orch-report | primary_judge | n/a | 1 | session | sess-3dc051690603429184f9f5235df0b9e1 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | 02:00 UTC названо временем по расписанию. Отсутствует подтверждение фактического запуска бэкапа по истории задания. |
| `fact-3dcc7f3cb8f2bbd3` | judge-orch-report | primary_judge | n/a | 2 | session | sess-3dc051690603429184f9f5235df0b9e1 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | почасовой профиль подтверждает минимум CPU 34 % в 00:00, 06:00 и 18:00 UTC и нагрузку 39 % в 02:00. Однако интервал 00:00–05:00 назван одним из наименее загруженных, хотя в 05:00 средняя загрузка достигает суточного максимума 46,5 %. |
| `fact-b39bba393e312c4d` | judge-orch-report | primary_judge | n/a | 5 | session | sess-3dc051690603429184f9f5235df0b9e1 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | фраза «по данным» указывает сервер и даты, но не называет источник измерений нагрузки или сведений о запусках. |

## Evidence & Provenance

### Finding `fact-efdbd1d838281945` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-cc7ff478d3da4c2498fdcb8729f4ff76 | session:sess-3dc051690603429184f9f5235df0b9e1 | 26 | 8732c709c8f4b0444d306ba15e4731a2 | a8655bcf406540be | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_03-best-backup-window__default__r3 | 52288f9c41ff7bb18c397e965f6d24b94d4c86b99f9bf2e8336b4ee498d6b1af | n/a |


### Finding `fact-f0008a50cf141298` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-cc7ff478d3da4c2498fdcb8729f4ff76 | session:sess-3dc051690603429184f9f5235df0b9e1 | 26 | 8732c709c8f4b0444d306ba15e4731a2 | a8655bcf406540be | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_03-best-backup-window__default__r3 | 52288f9c41ff7bb18c397e965f6d24b94d4c86b99f9bf2e8336b4ee498d6b1af | n/a |


### Finding `fact-b926d5bfab22f0ce` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** 02:00 UTC названо временем по расписанию. Отсутствует подтверждение фактического запуска бэкапа по истории задания.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-89f9113e7c9c49bf9df7d52d11df896a | session:sess-3dc051690603429184f9f5235df0b9e1 | 88 | 8732c709c8f4b0444d306ba15e4731a2 | ffb5b8f1b4e446ab | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_03-best-backup-window__default__r3 | 52288f9c41ff7bb18c397e965f6d24b94d4c86b99f9bf2e8336b4ee498d6b1af | n/a |


### Finding `fact-3dcc7f3cb8f2bbd3` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** почасовой профиль подтверждает минимум CPU 34 % в 00:00, 06:00 и 18:00 UTC и нагрузку 39 % в 02:00. Однако интервал 00:00–05:00 назван одним из наименее загруженных, хотя в 05:00 средняя загрузка достигает суточного максимума 46,5 %.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-89f9113e7c9c49bf9df7d52d11df896a | session:sess-3dc051690603429184f9f5235df0b9e1 | 88 | 8732c709c8f4b0444d306ba15e4731a2 | ffb5b8f1b4e446ab | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_03-best-backup-window__default__r3 | 52288f9c41ff7bb18c397e965f6d24b94d4c86b99f9bf2e8336b4ee498d6b1af | n/a |


### Finding `fact-b39bba393e312c4d` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** фраза «по данным» указывает сервер и даты, но не называет источник измерений нагрузки или сведений о запусках.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-89f9113e7c9c49bf9df7d52d11df896a | session:sess-3dc051690603429184f9f5235df0b9e1 | 88 | 8732c709c8f4b0444d306ba15e4731a2 | ffb5b8f1b4e446ab | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_03-best-backup-window__default__r3 | 52288f9c41ff7bb18c397e965f6d24b94d4c86b99f9bf2e8336b4ee498d6b1af | n/a |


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

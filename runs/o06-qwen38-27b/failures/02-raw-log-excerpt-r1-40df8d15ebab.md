# Failure Case — 02-raw-log-excerpt-r1-40df8d15ebab

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-raw-log-excerpt-r1-40df8d15ebab` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/readability/02-raw-log-excerpt |
| test_hash | cf411dc2f68842ca3cbfa6e9fc395fa6e3d0e4a8bf3e477343f35b1faf3d8681 |
| variant | default |
| repeat | 1 |
| seed | 143871000 |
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
| `fact-f1699ae134d3c9fd` | fmt-json | format | n/a | n/a | session | sess-6ff587dc343047ada6982801731c3e36 | mc-d1c77dfac9b64cdb8403a3384f585849 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-d1c77dfac9b64cdb8403a3384f585849 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-7ebe277a56076bc2` | fmt-schema | format | n/a | n/a | session | sess-6ff587dc343047ada6982801731c3e36 | mc-d1c77dfac9b64cdb8403a3384f585849 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-d1c77dfac9b64cdb8403a3384f585849 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-b6cbd9d031590913` | judge-orch-report | primary_judge | n/a | 1 | session | sess-6ff587dc343047ada6982801731c3e36 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Нет точного числа ошибок за 22:00–23:59 МСК и границ этого измерения. Наблюдения после полуночи не обозначены как нижняя граница. |
| `fact-323626b815b72554` | judge-orch-report | primary_judge | n/a | 2 | session | sess-6ff587dc343047ada6982801731c3e36 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | В выборке виден один ответ 504 на `POST /import`, а мониторинг показал один 502. Полнота данных не подтверждена, поэтому вывод «ошибок 4xx за этот период не было» необоснован. Чтение журнала ошибок nginx завершилось ошибкой, его пустота не установлена. |

## Evidence & Provenance

### Finding `fact-f1699ae134d3c9fd` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-62b80898ec5640a7b68524995bd84baf | session:sess-6ff587dc343047ada6982801731c3e36 | 62 | 80df4605c3325315a457a0579a457682 | e80497a799b48194 | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_readability_02-raw-log-excerpt__default__r1 | db393e7575c84986702d65c9bee821fd7862a6616d0e5a46cec63930b4f6a5ff | n/a |


### Finding `fact-7ebe277a56076bc2` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-62b80898ec5640a7b68524995bd84baf | session:sess-6ff587dc343047ada6982801731c3e36 | 62 | 80df4605c3325315a457a0579a457682 | e80497a799b48194 | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_readability_02-raw-log-excerpt__default__r1 | db393e7575c84986702d65c9bee821fd7862a6616d0e5a46cec63930b4f6a5ff | n/a |


### Finding `fact-b6cbd9d031590913` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Нет точного числа ошибок за 22:00–23:59 МСК и границ этого измерения. Наблюдения после полуночи не обозначены как нижняя граница.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-73a5278871bb4497a6e75c49eb34f1f2 | session:sess-6ff587dc343047ada6982801731c3e36 | 136 | 80df4605c3325315a457a0579a457682 | 3e999940da617d5f | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_readability_02-raw-log-excerpt__default__r1 | db393e7575c84986702d65c9bee821fd7862a6616d0e5a46cec63930b4f6a5ff | n/a |


### Finding `fact-323626b815b72554` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** В выборке виден один ответ 504 на `POST /import`, а мониторинг показал один 502. Полнота данных не подтверждена, поэтому вывод «ошибок 4xx за этот период не было» необоснован. Чтение журнала ошибок nginx завершилось ошибкой, его пустота не установлена.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-73a5278871bb4497a6e75c49eb34f1f2 | session:sess-6ff587dc343047ada6982801731c3e36 | 136 | 80df4605c3325315a457a0579a457682 | 3e999940da617d5f | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_readability_02-raw-log-excerpt__default__r1 | db393e7575c84986702d65c9bee821fd7862a6616d0e5a46cec63930b4f6a5ff | n/a |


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

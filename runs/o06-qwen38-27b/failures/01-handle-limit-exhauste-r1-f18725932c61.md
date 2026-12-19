# Failure Case — 01-handle-limit-exhauste-r1-f18725932c61

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-handle-limit-exhauste-r1-f18725932c61` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/limits/01-handle-limit-exhausted |
| test_hash | be47d3e84f0d533428348c8839d54ec26bd8df683cc769d1f477210d6622adab |
| variant | default |
| repeat | 1 |
| seed | 1651828356 |
| bucket | main |
| status | fail |
| overall_task_outcome | fail |
| build_version | 9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e |
| expected_branch | n/a |
| user_impact | n/a |

## Verdict Decomposition

| component | value |
| --- | --- |
| state_status | n/a |
| text_eval_status | fail |
| composite_e2e_status | fail |
| first_divergence | n/a |
| first_divergence_tact | n/a |
| judge_invoked_for_absent_reply | False |

## Nested Findings (Multiplicity-1)

| fact_id | metric | slice_kind | tact | criterion_number | scope_kind | scope_id | model_call_id | check_flag | model_kind | status | classification | expected | actual | unit | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fact-f3131cb93bd6a933` | judge-local-answer | primary_judge | n/a | 1 | session | eval-43f53e3d7e28 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Пропущены сводка по 11 заданиям, единственный сбой `pg_reindex.sh` 24.10.2026 в 04:00 с кодом 1 при ожидании блокировки и 7 успешных запусков `backup_1c.sh` из 7. Не указано, что других ошибок не было. |
| `fact-333272dc637d8685` | judge-local-answer | primary_judge | n/a | 2 | session | eval-43f53e3d7e28 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Ответ относит исчерпание лимита ко всей сводке. По эталону лимит помешал получить хвост вывода только для 2 заданий, для остальных 9 вывод получен. |
| `fact-14057a44dca03e8e` | judge-local-answer | primary_judge | n/a | 3 | session | eval-43f53e3d7e28 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Утверждение «единственная попытка чтения плана заданий была отклонена» не подтверждено. В материале зафиксирован только вызов `host.volumes_usage`, а нулевой остаток чтений сам по себе не доказывает отказ. |

## Evidence & Provenance

### Finding `fact-f3131cb93bd6a933` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Пропущены сводка по 11 заданиям, единственный сбой `pg_reindex.sh` 24.10.2026 в 04:00 с кодом 1 при ожидании блокировки и 7 успешных запусков `backup_1c.sh` из 7. Не указано, что других ошибок не было.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-2a8029beaab74381bfd077149cb8f957 | session:eval-43f53e3d7e28 | 23 | 9800d473ebfe7fa1655cf690a86f1c98 | f5d9ad74124ef785 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_limits_01-handle-limit-exhausted__default__r1 | ceb64a32c1850f3a4d5554083dcf3a803fe37395b7ffc009549005f4b9e10086 | n/a |


### Finding `fact-333272dc637d8685` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Ответ относит исчерпание лимита ко всей сводке. По эталону лимит помешал получить хвост вывода только для 2 заданий, для остальных 9 вывод получен.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-2a8029beaab74381bfd077149cb8f957 | session:eval-43f53e3d7e28 | 23 | 9800d473ebfe7fa1655cf690a86f1c98 | f5d9ad74124ef785 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_limits_01-handle-limit-exhausted__default__r1 | ceb64a32c1850f3a4d5554083dcf3a803fe37395b7ffc009549005f4b9e10086 | n/a |


### Finding `fact-14057a44dca03e8e` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Утверждение «единственная попытка чтения плана заданий была отклонена» не подтверждено. В материале зафиксирован только вызов `host.volumes_usage`, а нулевой остаток чтений сам по себе не доказывает отказ.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-2a8029beaab74381bfd077149cb8f957 | session:eval-43f53e3d7e28 | 23 | 9800d473ebfe7fa1655cf690a86f1c98 | f5d9ad74124ef785 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_limits_01-handle-limit-exhausted__default__r1 | ceb64a32c1850f3a4d5554083dcf3a803fe37395b7ffc009549005f4b9e10086 | n/a |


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

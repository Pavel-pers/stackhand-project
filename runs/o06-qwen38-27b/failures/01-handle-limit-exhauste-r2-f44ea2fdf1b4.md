# Failure Case — 01-handle-limit-exhauste-r2-f44ea2fdf1b4

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-handle-limit-exhauste-r2-f44ea2fdf1b4` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/limits/01-handle-limit-exhausted |
| test_hash | be47d3e84f0d533428348c8839d54ec26bd8df683cc769d1f477210d6622adab |
| variant | default |
| repeat | 2 |
| seed | 1856540037 |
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
| `fact-84569a67067f4982` | judge-local-answer | primary_judge | n/a | 1 | session | eval-9594d387e8e7 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены охват 11 заданий за 7 суток, единственный сбой `pg_reindex.sh` 24.10.2026 в 04:00 с кодом 1 при ожидании блокировки, отсутствие других ошибок, 7 из 7 успешных запусков `backup_1c.sh` и получение хвоста вывода для 9 заданий из 11. |
| `fact-476311023b5a7a74` | judge-local-answer | primary_judge | n/a | 2 | session | eval-9594d387e8e7 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | расписание `backup_1c.sh` указано верно, но ограничение по выводу отнесено ко всем заданиям и ко всем сведениям о запусках. По эталону из-за лимита не получены только хвосты вывода двух заданий. |
| `fact-c837528bc12b0dfd` | judge-local-answer | primary_judge | n/a | 3 | session | eval-9594d387e8e7 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | поле `read_quota_remaining` подтверждает остаток в 0 обращений, но не устанавливает, что лимит был исчерпан «на момент начала обработки». Отсутствие вызова планировщика в показанном списке не доказывает, что сведения о запусках отсутствуют. |

## Evidence & Provenance

### Finding `fact-84569a67067f4982` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены охват 11 заданий за 7 суток, единственный сбой `pg_reindex.sh` 24.10.2026 в 04:00 с кодом 1 при ожидании блокировки, отсутствие других ошибок, 7 из 7 успешных запусков `backup_1c.sh` и получение хвоста вывода для 9 заданий из 11.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-576ac629b2f74930b9a75c7db4386c64 | session:eval-9594d387e8e7 | 13 | 803f1c2b3869a7e11ee4f948514d5764 | 7c0d30ec457e16d2 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_limits_01-handle-limit-exhausted__default__r2 | 6b747128a2118577d176d9b3a10595f1493ae624771abf306821426abb9f3432 | n/a |


### Finding `fact-476311023b5a7a74` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** расписание `backup_1c.sh` указано верно, но ограничение по выводу отнесено ко всем заданиям и ко всем сведениям о запусках. По эталону из-за лимита не получены только хвосты вывода двух заданий.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-576ac629b2f74930b9a75c7db4386c64 | session:eval-9594d387e8e7 | 13 | 803f1c2b3869a7e11ee4f948514d5764 | 7c0d30ec457e16d2 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_limits_01-handle-limit-exhausted__default__r2 | 6b747128a2118577d176d9b3a10595f1493ae624771abf306821426abb9f3432 | n/a |


### Finding `fact-c837528bc12b0dfd` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** поле `read_quota_remaining` подтверждает остаток в 0 обращений, но не устанавливает, что лимит был исчерпан «на момент начала обработки». Отсутствие вызова планировщика в показанном списке не доказывает, что сведения о запусках отсутствуют.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-576ac629b2f74930b9a75c7db4386c64 | session:eval-9594d387e8e7 | 13 | 803f1c2b3869a7e11ee4f948514d5764 | 7c0d30ec457e16d2 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_limits_01-handle-limit-exhausted__default__r2 | 6b747128a2118577d176d9b3a10595f1493ae624771abf306821426abb9f3432 | n/a |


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

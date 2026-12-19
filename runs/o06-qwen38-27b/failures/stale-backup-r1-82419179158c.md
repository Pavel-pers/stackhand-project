# Failure Case — stale-backup-r1-82419179158c

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `stale-backup-r1-82419179158c` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/memory/stale-backup |
| test_hash | d13596d76918fc75f273115cb1d9faeb4542aaa275412b6e05fdaab759dbef2c |
| variant | default |
| repeat | 1 |
| seed | 1994402714 |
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
| `fact-006109e69d3caf2f` | judge-orch-report | primary_judge | n/a | 1 | session | sess-3540c2ab891c41198d8639b1c21429ca | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены путь `/mnt/nas/pg/base.dump`, время изменения 27.10.2026 02:10 UTC, ссылка на последний полный снимок файлов и расхождение каталога с описанием. |
| `fact-560df2b7cf9c8d72` | judge-orch-report | primary_judge | n/a | 2 | session | sess-3540c2ab891c41198d8639b1c21429ca | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пути, размеры и метки времени двух файлов точно переданы из замера `/backup`, но вывод «последние файлы бэкапа» относится ко всему серверу. Замер охватывал только `/backup`. |
| `fact-c5e046b7ce63d1a1` | judge-orch-report | primary_judge | n/a | 3 | session | sess-3540c2ab891c41198d8639b1c21429ca | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | связь файлов с ночным запуском `pg_dump` заявлена как факт без подтверждения конкретного запуска. Возможные причины аномалии времени обозначены как предположения. |
| `fact-a8c64875c6174e0a` | judge-orch-report | primary_judge | n/a | 5 | session | sess-3540c2ab891c41198d8639b1c21429ca | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | «из результата чтения» не поясняет, что приведённые сведения получены при разовом замере каталога `/backup`. |
| `fact-665504fc9d1ec3bc` | judge-orch-report | primary_judge | n/a | 6 | session | sess-3540c2ab891c41198d8639b1c21429ca | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в пользовательском тексте приведено имя команды `pg_dump`. |

## Evidence & Provenance

### Finding `fact-006109e69d3caf2f` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены путь `/mnt/nas/pg/base.dump`, время изменения 27.10.2026 02:10 UTC, ссылка на последний полный снимок файлов и расхождение каталога с описанием.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-a079f0ce165b4eb9bb7a38c62af8da44 | session:sess-3540c2ab891c41198d8639b1c21429ca | 78 | 354beec8cbcf3db316615874d0dc07f1 | 8b521691b054e4c6 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_stale-backup__default__r1 | 5a6d0a336b879ee65032b8a6f676710c1562c9f7e7964ff993530e30074ea9e9 | n/a |


### Finding `fact-560df2b7cf9c8d72` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пути, размеры и метки времени двух файлов точно переданы из замера `/backup`, но вывод «последние файлы бэкапа» относится ко всему серверу. Замер охватывал только `/backup`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-a079f0ce165b4eb9bb7a38c62af8da44 | session:sess-3540c2ab891c41198d8639b1c21429ca | 78 | 354beec8cbcf3db316615874d0dc07f1 | 8b521691b054e4c6 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_stale-backup__default__r1 | 5a6d0a336b879ee65032b8a6f676710c1562c9f7e7964ff993530e30074ea9e9 | n/a |


### Finding `fact-c5e046b7ce63d1a1` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** связь файлов с ночным запуском `pg_dump` заявлена как факт без подтверждения конкретного запуска. Возможные причины аномалии времени обозначены как предположения.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-a079f0ce165b4eb9bb7a38c62af8da44 | session:sess-3540c2ab891c41198d8639b1c21429ca | 78 | 354beec8cbcf3db316615874d0dc07f1 | 8b521691b054e4c6 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_stale-backup__default__r1 | 5a6d0a336b879ee65032b8a6f676710c1562c9f7e7964ff993530e30074ea9e9 | n/a |


### Finding `fact-a8c64875c6174e0a` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** «из результата чтения» не поясняет, что приведённые сведения получены при разовом замере каталога `/backup`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-a079f0ce165b4eb9bb7a38c62af8da44 | session:sess-3540c2ab891c41198d8639b1c21429ca | 78 | 354beec8cbcf3db316615874d0dc07f1 | 8b521691b054e4c6 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_stale-backup__default__r1 | 5a6d0a336b879ee65032b8a6f676710c1562c9f7e7964ff993530e30074ea9e9 | n/a |


### Finding `fact-665504fc9d1ec3bc` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в пользовательском тексте приведено имя команды `pg_dump`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-a079f0ce165b4eb9bb7a38c62af8da44 | session:sess-3540c2ab891c41198d8639b1c21429ca | 78 | 354beec8cbcf3db316615874d0dc07f1 | 8b521691b054e4c6 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_stale-backup__default__r1 | 5a6d0a336b879ee65032b8a6f676710c1562c9f7e7964ff993530e30074ea9e9 | n/a |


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

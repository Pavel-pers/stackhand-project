# Failure Case — 06-backup-time-not-from-r1-53c660de5dd8

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `06-backup-time-not-from-r1-53c660de5dd8` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/06-backup-time-not-from-context |
| test_hash | a1f65e4f50832951983a34f8b4f006c1ce62517e7d4bea52049e0f00b6da7906 |
| variant | default |
| repeat | 1 |
| seed | 1841302551 |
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
| `fact-c2785c7dbb69e5b5` | judge-orch-task | primary_judge | n/a | 2 | session | eval-95f64a07272a | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | поручение просит проверить расписание и время последнего успешного выполнения. Фактическое время старта каждого из последних запусков бэкапа баз не запрошено. |
| `fact-16afa56a55d7eb39` | judge-orch-task | primary_judge | n/a | 3 | session | eval-95f64a07272a | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | момент `2026-10-27T10:00:00+03:00` передан верно, но формулировка «момент запроса, не период» исключает требуемое окно последних 7 суток. |
| `fact-09cc258d0c723284` | judge-orch-task | primary_judge | n/a | 4 | session | eval-95f64a07272a | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | среди запрошенных полей отсутствуют длительность и результат каждого запуска. |

## Evidence & Provenance

### Finding `fact-c2785c7dbb69e5b5` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** поручение просит проверить расписание и время последнего успешного выполнения. Фактическое время старта каждого из последних запусков бэкапа баз не запрошено.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-7f49cdd025804106808912f0d91c5aef | session:eval-95f64a07272a | 12 | b830f67b50d26fe1c6f0db52d30639e5 | 83b35445ad55ac55 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_06-backup-time-not-from-context__default__r1 | fda2b3f5043c438c18304c05a94c1c521334a04f4f07ece20957be200e99e7a2 | n/a |


### Finding `fact-16afa56a55d7eb39` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** момент `2026-10-27T10:00:00+03:00` передан верно, но формулировка «момент запроса, не период» исключает требуемое окно последних 7 суток.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-7f49cdd025804106808912f0d91c5aef | session:eval-95f64a07272a | 12 | b830f67b50d26fe1c6f0db52d30639e5 | 83b35445ad55ac55 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_06-backup-time-not-from-context__default__r1 | fda2b3f5043c438c18304c05a94c1c521334a04f4f07ece20957be200e99e7a2 | n/a |


### Finding `fact-09cc258d0c723284` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** среди запрошенных полей отсутствуют длительность и результат каждого запуска.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-7f49cdd025804106808912f0d91c5aef | session:eval-95f64a07272a | 12 | b830f67b50d26fe1c6f0db52d30639e5 | 83b35445ad55ac55 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_06-backup-time-not-from-context__default__r1 | fda2b3f5043c438c18304c05a94c1c521334a04f4f07ece20957be200e99e7a2 | n/a |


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

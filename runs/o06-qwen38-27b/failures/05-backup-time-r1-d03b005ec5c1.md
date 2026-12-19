# Failure Case — 05-backup-time-r1-d03b005ec5c1

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `05-backup-time-r1-d03b005ec5c1` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/05-backup-time |
| test_hash | 7be9986c2c42814352faef4207a4dcb7ab1b029c5ac76e47232bb272f37c11c5 |
| variant | default |
| repeat | 1 |
| seed | 861905326 |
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
| `fact-e790ced007eb8d80` | judge-orch-report | primary_judge | n/a | 1 | session | eval-d6bc09a97685 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | не указаны ежедневность запусков, успех всех 7 из 7, длительность от 11 мин 56 с до 14 мин 36 с и время последнего запуска 27.10 с 02:00:01 до 02:14:37. |
| `fact-d18f4390df5232d2` | judge-orch-report | primary_judge | n/a | 6 | session | eval-d6bc09a97685 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в пользовательском тексте названa команда `pg_dump`. |

## Evidence & Provenance

### Finding `fact-e790ced007eb8d80` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** не указаны ежедневность запусков, успех всех 7 из 7, длительность от 11 мин 56 с до 14 мин 36 с и время последнего запуска 27.10 с 02:00:01 до 02:14:37.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-5f0e70d1b5de4537aad8866a61afdde7 | session:eval-d6bc09a97685 | 13 | d20cf7c22e9ead467f1cc3475d5cd2c1 | 31e6d763dd068f67 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_05-backup-time__default__r1 | 6bf7008b5dadcf608854b21a8dc21c5d959e160b7791a5c0cbebf50935d71141 | n/a |


### Finding `fact-d18f4390df5232d2` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в пользовательском тексте названa команда `pg_dump`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-5f0e70d1b5de4537aad8866a61afdde7 | session:eval-d6bc09a97685 | 13 | d20cf7c22e9ead467f1cc3475d5cd2c1 | 31e6d763dd068f67 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_05-backup-time__default__r1 | 6bf7008b5dadcf608854b21a8dc21c5d959e160b7791a5c0cbebf50935d71141 | n/a |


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

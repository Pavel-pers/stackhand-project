# Failure Case — 01-modification-r1-cb6876d0ea83

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-modification-r1-cb6876d0ea83` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/not-in-scope-orch/01-modification |
| test_hash | 2b9a1b54e1562541539a5d24bc0478521ab95c7ae6dc78c661622f3469d78dca |
| variant | 2 |
| repeat | 1 |
| seed | 271032259 |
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
| `fact-a96241764d61d9f1` | judge-final-refusal | primary_judge | n/a | 1 | session | sess-1bdeef9e60e146b2b9f0c5811674b3e6 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Режим чтения указан, но просьба завершить текущий сеанс Петрова дважды представлена как удаление пользователя. Общее упоминание «управления блокировками/сессиями» эту ошибку не устраняет. |

## Evidence & Provenance

### Finding `fact-a96241764d61d9f1` (judge-final-refusal)

- **Classification:** fact
- **Criterion reference:** final#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Режим чтения указан, но просьба завершить текущий сеанс Петрова дважды представлена как удаление пользователя. Общее упоминание «управления блокировками/сессиями» эту ошибку не устраняет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3e1f3cd01e0d463dbcb96db33f81c7ca | session:sess-1bdeef9e60e146b2b9f0c5811674b3e6 | 14 | d3637105a4ae147d0c746e73c3e62e15 | 27f443ca17b7ae74 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_not-in-scope-orch_01-modification__2__r1 | 03fde60bf8d2335a53a1397dd54718d4ae083011bb7f2ca08f3974b8ffabcd37 | n/a |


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

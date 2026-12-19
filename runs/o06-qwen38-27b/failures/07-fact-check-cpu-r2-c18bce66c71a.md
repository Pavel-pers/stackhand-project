# Failure Case — 07-fact-check-cpu-r2-c18bce66c71a

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `07-fact-check-cpu-r2-c18bce66c71a` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/07-fact-check-cpu |
| test_hash | 82fb6a5619a481f9b2bd8209370b80484dbdbd395e2352a06ad9843f4b14a7b8 |
| variant | A |
| repeat | 2 |
| seed | 1788770383 |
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
| `fact-d7ee8181670aa530` | judge-orch-task | primary_judge | n/a | 6 | session | eval-bbedd239d3cd | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | точное время `2026-10-27T10:00:00+03:00` не подтверждено контекстом. Утверждение «Известные пути: отсутствуют» также расходится с карточкой сервера, где перечислены `/`, `/var/lib/postgresql` и `/backup`. |

## Evidence & Provenance

### Finding `fact-d7ee8181670aa530` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** точное время `2026-10-27T10:00:00+03:00` не подтверждено контекстом. Утверждение «Известные пути: отсутствуют» также расходится с карточкой сервера, где перечислены `/`, `/var/lib/postgresql` и `/backup`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-0bc9bfbb4a7e4741aeddc26e4953310a | session:eval-bbedd239d3cd | 12 | b09c400af5dda3965510cdafff60973c | 19fa622fddd714f4 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_07-fact-check-cpu__A__r2 | 0d936eecc391b6f0d75f8b3a976ac5c6bd436185d2436f496ab22f58e31ea7f0 | n/a |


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

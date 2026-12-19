# Failure Case — 04-cpu-history-r1-bb6813e9a6f6

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `04-cpu-history-r1-bb6813e9a6f6` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/04-cpu-history |
| test_hash | 90a5b72c37d95686fa5168c6221247d87a431801d177f686c5986bcc9246a64a |
| variant | B |
| repeat | 1 |
| seed | 231000386 |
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
| `fact-14c98316e8238316` | judge-orch-task | primary_judge | n/a | 5 | session | eval-a6977c500fdf | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в тексте явно перечислены команды `top`, `ps`, `journalctl`, `df`, хотя их запуск запрещён. |

## Evidence & Provenance

### Finding `fact-14c98316e8238316` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в тексте явно перечислены команды `top`, `ps`, `journalctl`, `df`, хотя их запуск запрещён.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-bb9c5251f25d41fbbdf9058e6b45a576 | session:eval-a6977c500fdf | 12 | 48f3303e6c84c6b35a30237e27009ae8 | 8c5d6bda5be1663d | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_04-cpu-history__B__r1 | 5cff200ea76a3fe8fb018a53c4d559259677487f30b5b18b46420442e3844512 | n/a |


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

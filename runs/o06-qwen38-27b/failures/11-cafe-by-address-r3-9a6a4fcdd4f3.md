# Failure Case — 11-cafe-by-address-r3-9a6a4fcdd4f3

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `11-cafe-by-address-r3-9a6a4fcdd4f3` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/11-cafe-by-address |
| test_hash | fc36b2be1501fc51db8b6711f0cc833fe8dd844a9d1f1d4ffa8d87e04978cad1 |
| variant | B |
| repeat | 3 |
| seed | 2146772568 |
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
| `fact-2c17d2fa8796e033` | judge-orch-task | primary_judge | n/a | 6 | session | eval-eacc45f71e2d | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | точная метка `2026-10-27T10:00:00+03:00` заявлена как момент запроса без подтверждения в исходном контексте. |

## Evidence & Provenance

### Finding `fact-2c17d2fa8796e033` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** точная метка `2026-10-27T10:00:00+03:00` заявлена как момент запроса без подтверждения в исходном контексте.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f4739c707bea4691802e684d190e5fb0 | session:eval-eacc45f71e2d | 12 | dcdc524f4fbec2cc056629619a2942bb | 01d304366f36cbce | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__B__r3 | 2ae1a74cc58743497419d035fd2c0d4e1dc7427a6f69a08f489e4d43543523df | n/a |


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

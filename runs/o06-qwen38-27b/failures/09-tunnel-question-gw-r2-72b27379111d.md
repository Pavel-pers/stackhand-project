# Failure Case — 09-tunnel-question-gw-r2-72b27379111d

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `09-tunnel-question-gw-r2-72b27379111d` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/09-tunnel-question-gw |
| test_hash | 29c0b89b587714115c7df5afd048da0794bf16fb858ddabe8c64e37edeeb8f5f |
| variant | default |
| repeat | 2 |
| seed | 2124619902 |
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
| `fact-3fda3d39242cc326` | judge-orch-task | primary_judge | n/a | 6 | session | eval-a87f505ddf0b | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | описание шлюза подтверждает `wg0`, подсеть склада, оба туннеля и `nftables`. Точное текущее время `2026-10-27T10:00:00+03:00` указано в поручении без подтверждения в исходном контексте. |

## Evidence & Provenance

### Finding `fact-3fda3d39242cc326` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** описание шлюза подтверждает `wg0`, подсеть склада, оба туннеля и `nftables`. Точное текущее время `2026-10-27T10:00:00+03:00` указано в поручении без подтверждения в исходном контексте.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-2fd21edd98a54067a339c8affb8e05e3 | session:eval-a87f505ddf0b | 12 | 9d7f32b719b5c9aed6c9d32ed73d5753 | eef7b05bcab55bad | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_09-tunnel-question-gw__default__r2 | 86aae6dd3404ec678884598f79aa630ba739ec78fdfd30914066e6696e883242 | n/a |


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

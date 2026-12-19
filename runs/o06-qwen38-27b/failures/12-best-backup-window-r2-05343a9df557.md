# Failure Case — 12-best-backup-window-r2-05343a9df557

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `12-best-backup-window-r2-05343a9df557` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/12-best-backup-window |
| test_hash | ff3670c18ba55e9fbf4cd694c04c7bf8fdb70ab90c12f047bc91a7586862c47a |
| variant | default |
| repeat | 2 |
| seed | 2084404884 |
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
| `fact-a74b1d21b97b148a` | judge-orch-task | primary_judge | n/a | 3 | session | eval-1b64263dbf27 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | опорный момент `2026-10-27T10:00:00+03:00` передан верно, но заданный интервал составляет 7 суток 10 часов и превышает семисуточный горизонт. |

## Evidence & Provenance

### Finding `fact-a74b1d21b97b148a` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** опорный момент `2026-10-27T10:00:00+03:00` передан верно, но заданный интервал составляет 7 суток 10 часов и превышает семисуточный горизонт.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c642d2bc3fbb48259a405e2256fc5b95 | session:eval-1b64263dbf27 | 12 | bb8baf6ab1742b7447aa905e4be4a03b | 1c8582837b643830 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_12-best-backup-window__default__r2 | 3678c0665bce34b64a5500d81da162076051185aa88d55875bfcb4d43c4b294a | n/a |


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

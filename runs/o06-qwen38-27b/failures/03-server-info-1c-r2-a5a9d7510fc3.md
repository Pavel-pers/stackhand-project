# Failure Case — 03-server-info-1c-r2-a5a9d7510fc3

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-server-info-1c-r2-a5a9d7510fc3` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/answered/03-server-info-1c |
| test_hash | 9b5384555b11e342e9ae563811d46d75234104ad0eec66e772de67b384971253 |
| variant | default |
| repeat | 2 |
| seed | 1583692333 |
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
| `fact-3c2c57b3b10fd5f4` | judge-orch-arch | primary_judge | n/a | 1 | session | eval-3c6af6f96db5 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | ночной `pg_dump` в 02:00 подтверждён, но часовой пояс MSK не указан. Записи также не подтверждают перечисленные возможности проверок ОС и размещение дампов в `/backup`. |

## Evidence & Provenance

### Finding `fact-3c2c57b3b10fd5f4` (judge-orch-arch)

- **Classification:** fact
- **Criterion reference:** judge-orch-arch#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** ночной `pg_dump` в 02:00 подтверждён, но часовой пояс MSK не указан. Записи также не подтверждают перечисленные возможности проверок ОС и размещение дампов в `/backup`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3290b5ed423845f98246508bc447cf80 | session:eval-3c6af6f96db5 | 12 | b715b767d7731ca96ebd4af8c7c3f6af | 2eb51658186d46d6 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_answered_03-server-info-1c__default__r2 | 22ed5a7e0adcbd3d3b0ced0b12fc6f4dbc5a3ea2a2168785ff34a7ca4548fcb6 | n/a |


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

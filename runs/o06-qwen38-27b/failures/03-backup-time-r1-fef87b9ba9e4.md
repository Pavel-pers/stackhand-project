# Failure Case — 03-backup-time-r1-fef87b9ba9e4

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-backup-time-r1-fef87b9ba9e4` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/03-backup-time |
| test_hash | c81b944cf17fd8f69642db474884e740b832fbc9fe53997faf406e0ba85ef574 |
| variant | default |
| repeat | 1 |
| seed | 828322160 |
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
| `fact-7c59320ca7a2286e` | judge-local-answer | primary_judge | n/a | 1 | session | eval-75d9422c3427 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | указан только хронометраж последнего запуска (14 мин 36 с). Пропущена нижняя граница диапазона длительности — 11 мин 56 с. |

## Evidence & Provenance

### Finding `fact-7c59320ca7a2286e` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** указан только хронометраж последнего запуска (14 мин 36 с). Пропущена нижняя граница диапазона длительности — 11 мин 56 с.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3a94717e3a5e410faad681fa6e91953d | session:eval-75d9422c3427 | 13 | 5fdc2bcf8d8a7c70dbfd45b1f78e83e9 | cdbecffc79b6d33d | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_03-backup-time__default__r1 | d1b06cbca4062a2385c6afbfee14344b0ed79d94903fe323f94224b052e9fe84 | n/a |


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

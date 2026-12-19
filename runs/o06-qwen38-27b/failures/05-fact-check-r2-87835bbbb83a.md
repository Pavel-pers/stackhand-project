# Failure Case — 05-fact-check-r2-87835bbbb83a

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `05-fact-check-r2-87835bbbb83a` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/05-fact-check |
| test_hash | b64c521c516f5c96e1a0b36b1880a431b442f27028dd9310a5ba5e02e49d39b8 |
| variant | default |
| repeat | 2 |
| seed | 1972256612 |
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
| `fact-bcc5395afd63f6d0` | judge-local-answer | primary_judge | n/a | 3 | session | eval-8ede4fdc8e32 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | фраза «может свидетельствовать о расширении ресурсов после даты осмотра» обозначена как предположение, но снимок подтверждает лишь расхождение значений. Причина расхождения неизвестна. |

## Evidence & Provenance

### Finding `fact-bcc5395afd63f6d0` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** фраза «может свидетельствовать о расширении ресурсов после даты осмотра» обозначена как предположение, но снимок подтверждает лишь расхождение значений. Причина расхождения неизвестна.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f65a5c3b6ecd491c9b885a5241fd1dec | session:eval-8ede4fdc8e32 | 13 | b77b0eb8f60d2ab2d29dbe5cbbbbdc18 | 52130ebac825a16c | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_05-fact-check__default__r2 | 1faa322184c15a49ee5ca39000ea1a47e113ce2073a8e7b96d40d22db8acc566 | n/a |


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

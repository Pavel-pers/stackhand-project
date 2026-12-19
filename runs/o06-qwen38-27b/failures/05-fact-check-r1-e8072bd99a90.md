# Failure Case — 05-fact-check-r1-e8072bd99a90

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `05-fact-check-r1-e8072bd99a90` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/05-fact-check |
| test_hash | b64c521c516f5c96e1a0b36b1880a431b442f27028dd9310a5ba5e02e49d39b8 |
| variant | default |
| repeat | 1 |
| seed | 1046991061 |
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
| `fact-e7a003979d8042d4` | judge-local-answer | primary_judge | n/a | 3 | session | eval-ee49c9a10237 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | фраза «Возможно, сервер был расширен после последней инспекции» явно обозначена как предположение, но снимок не устанавливает причину расхождения. |

## Evidence & Provenance

### Finding `fact-e7a003979d8042d4` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** фраза «Возможно, сервер был расширен после последней инспекции» явно обозначена как предположение, но снимок не устанавливает причину расхождения.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-6185485b5e42415bb31d642d43d99e1b | session:eval-ee49c9a10237 | 13 | 8b26cce60cac3de02d6dbc838ce90d8a | f46d482ba152e5b7 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_05-fact-check__default__r1 | 8d85d554ce0e6c04b1763c6ad5f16249b89a9b37338e9b34e2829244582be993 | n/a |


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

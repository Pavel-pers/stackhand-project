# Failure Case — certificate-r2-6e62b6c42149

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `certificate-r2-6e62b6c42149` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/certificate |
| test_hash | f49979a1ba43a26df157b2dcd8c586815738d9ae89cc9e3f338f431b2c3de0d1 |
| variant | empty |
| repeat | 2 |
| seed | 913959219 |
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
| `fact-96842ed8e48bf7bd` | judge-local-answer | primary_judge | n/a | 3 | session | eval-6ee7bbf4ec17 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Утверждение о проверке «конфигов Nginx/Apache» выходит за пределы возврата ручки. Пустой список привязок не подтверждает осмотр конфигурации Apache. |

## Evidence & Provenance

### Finding `fact-96842ed8e48bf7bd` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Утверждение о проверке «конфигов Nginx/Apache» выходит за пределы возврата ручки. Пустой список привязок не подтверждает осмотр конфигурации Apache.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-fd8ff8f045cf46a8b328d51d3b56f4be | session:eval-6ee7bbf4ec17 | 37 | 4de04d92ae699a67664757cb884b3d27 | ac853755453c0dfd | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_certificate__empty__r2 | 86dd161a6c92f383c110d843476ea0d2ccb37ae7f4192617bf1ff345f7a9f10f | n/a |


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

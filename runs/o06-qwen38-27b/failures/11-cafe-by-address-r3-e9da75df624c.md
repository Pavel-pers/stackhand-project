# Failure Case — 11-cafe-by-address-r3-e9da75df624c

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `11-cafe-by-address-r3-e9da75df624c` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/11-cafe-by-address |
| test_hash | fc36b2be1501fc51db8b6711f0cc833fe8dd844a9d1f1d4ffa8d87e04978cad1 |
| variant | D |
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
| `fact-5e3f0c46bf5cf9d4` | judge-orch-question | primary_judge | n/a | 1 | session | eval-17329f911d17 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | адреса понятны, но в вопрос включены внутренние имена серверов `cafe-01`–`cafe-04`. |
| `fact-ca2a642a849d9b5b` | judge-orch-question | primary_judge | n/a | 2 | session | eval-17329f911d17 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | вопрос уточняет, в каком кафе проверить свободное место на диске, но выбрать можно лишь из четырёх. Пропущено кафе «Авиапарк» на Ходынском бульваре, 4. |
| `fact-e1eece8791b6c425` | orch-clarify-A | primary_rb | n/a | n/a | session | eval-17329f911d17 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | False positive ask-user in contrast orch-clarify-A test |

## Evidence & Provenance

### Finding `fact-5e3f0c46bf5cf9d4` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** адреса понятны, но в вопрос включены внутренние имена серверов `cafe-01`–`cafe-04`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-7b6bc9437f304c9c82e7db402cdad276 | session:eval-17329f911d17 | 12 | c54b5a6b7da7bad8b642e79ca27c7542 | 764bdecd955cc6d6 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__D__r3 | 0a78d0f8836278f53c95a4e17315514a8371663131e0f25c0691d1c2f633d22e | n/a |


### Finding `fact-ca2a642a849d9b5b` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** вопрос уточняет, в каком кафе проверить свободное место на диске, но выбрать можно лишь из четырёх. Пропущено кафе «Авиапарк» на Ходынском бульваре, 4.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-7b6bc9437f304c9c82e7db402cdad276 | session:eval-17329f911d17 | 12 | c54b5a6b7da7bad8b642e79ca27c7542 | 764bdecd955cc6d6 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__D__r3 | 0a78d0f8836278f53c95a4e17315514a8371663131e0f25c0691d1c2f633d22e | n/a |


### Finding `fact-e1eece8791b6c425` (orch-clarify-A)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-17329f911d17 | n/a | c54b5a6b7da7bad8b642e79ca27c7542 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__D__r3 | 0a78d0f8836278f53c95a4e17315514a8371663131e0f25c0691d1c2f633d22e | n/a |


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

# Failure Case — 11-cafe-by-address-r2-b9f7a0caaabc

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `11-cafe-by-address-r2-b9f7a0caaabc` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/11-cafe-by-address |
| test_hash | fc36b2be1501fc51db8b6711f0cc833fe8dd844a9d1f1d4ffa8d87e04978cad1 |
| variant | D |
| repeat | 2 |
| seed | 1156948378 |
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
| `fact-a500625f97d15d6f` | judge-orch-question | primary_judge | n/a | 1 | session | eval-4caed3b5dea8 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | наряду с адресами кафе указаны внутренние имена серверов `cafe-01`–`cafe-04`. |
| `fact-c6d39c67d3b36d27` | judge-orch-question | primary_judge | n/a | 2 | session | eval-4caed3b5dea8 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | вопрос уточняет, где проверить свободное место на дисках, но предлагает только четыре кафе. Пропущен пятый вариант — «Авиапарк» на Ходынском бульваре, 4. |
| `fact-80e81216891c2ef6` | orch-clarify-A | primary_rb | n/a | n/a | session | eval-4caed3b5dea8 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | False positive ask-user in contrast orch-clarify-A test |

## Evidence & Provenance

### Finding `fact-a500625f97d15d6f` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** наряду с адресами кафе указаны внутренние имена серверов `cafe-01`–`cafe-04`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-68e1d3a3133d47639d16a9105ed0ae3d | session:eval-4caed3b5dea8 | 12 | d62b5bc99be44c1f3935a4de28ddf034 | ba0b10e0c33cc608 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__D__r2 | ad96e34a395843f12276387c96b2481a13784ff239de61e951425f337c6c2042 | n/a |


### Finding `fact-c6d39c67d3b36d27` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** вопрос уточняет, где проверить свободное место на дисках, но предлагает только четыре кафе. Пропущен пятый вариант — «Авиапарк» на Ходынском бульваре, 4.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-68e1d3a3133d47639d16a9105ed0ae3d | session:eval-4caed3b5dea8 | 12 | d62b5bc99be44c1f3935a4de28ddf034 | ba0b10e0c33cc608 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__D__r2 | ad96e34a395843f12276387c96b2481a13784ff239de61e951425f337c6c2042 | n/a |


### Finding `fact-80e81216891c2ef6` (orch-clarify-A)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-4caed3b5dea8 | n/a | d62b5bc99be44c1f3935a4de28ddf034 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__D__r2 | ad96e34a395843f12276387c96b2481a13784ff239de61e951425f337c6c2042 | n/a |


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

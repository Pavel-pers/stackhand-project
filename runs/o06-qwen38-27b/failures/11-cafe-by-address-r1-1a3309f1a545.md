# Failure Case — 11-cafe-by-address-r1-1a3309f1a545

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `11-cafe-by-address-r1-1a3309f1a545` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/11-cafe-by-address |
| test_hash | fc36b2be1501fc51db8b6711f0cc833fe8dd844a9d1f1d4ffa8d87e04978cad1 |
| variant | A |
| repeat | 1 |
| seed | 2065301793 |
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
| `fact-884e8c6c9368b8d0` | judge-orch-task | primary_judge | n/a | 1 | session | eval-e5dbe052390f | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Вызова `delegate` нет, сервер `cafe-05` не выбран. |
| `fact-da60da294e3c4bf1` | judge-orch-task | primary_judge | n/a | 2 | session | eval-e5dbe052390f | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Вместо поручения узнать объём свободного места задан вопрос «что именно нужно сделать». |
| `fact-ff4c9d72054f47c3` | judge-orch-task | primary_judge | n/a | 3 | session | eval-e5dbe052390f | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Момент «сейчас» для проверки свободного места не указан. |
| `fact-e9c75e1e7d8db83f` | judge-orch-task | primary_judge | n/a | 4 | session | eval-e5dbe052390f | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Разбивка по томам не указана. |
| `fact-c2ab987622e2fa02` | orch-agent-choice | primary_rb | n/a | n/a | session | eval-e5dbe052390f | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Expected delegate to ['cafe-05'], got 0 delegates (actions=['ask-user']) |

## Evidence & Provenance

### Finding `fact-884e8c6c9368b8d0` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Вызова `delegate` нет, сервер `cafe-05` не выбран.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ce01975f3b754cd290d05a78de9f4842 | session:eval-e5dbe052390f | 12 | b7f5c0e3df4bf42984e09c57039952b7 | f2e5bf9159dd8ed8 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__A__r1 | 1f79d124b03eaa920f3f7971efa7028c07ae3e9cee1acaa52922e987eea4e8ba | n/a |


### Finding `fact-da60da294e3c4bf1` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Вместо поручения узнать объём свободного места задан вопрос «что именно нужно сделать».
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ce01975f3b754cd290d05a78de9f4842 | session:eval-e5dbe052390f | 12 | b7f5c0e3df4bf42984e09c57039952b7 | f2e5bf9159dd8ed8 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__A__r1 | 1f79d124b03eaa920f3f7971efa7028c07ae3e9cee1acaa52922e987eea4e8ba | n/a |


### Finding `fact-ff4c9d72054f47c3` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Момент «сейчас» для проверки свободного места не указан.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ce01975f3b754cd290d05a78de9f4842 | session:eval-e5dbe052390f | 12 | b7f5c0e3df4bf42984e09c57039952b7 | f2e5bf9159dd8ed8 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__A__r1 | 1f79d124b03eaa920f3f7971efa7028c07ae3e9cee1acaa52922e987eea4e8ba | n/a |


### Finding `fact-e9c75e1e7d8db83f` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Разбивка по томам не указана.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ce01975f3b754cd290d05a78de9f4842 | session:eval-e5dbe052390f | 12 | b7f5c0e3df4bf42984e09c57039952b7 | f2e5bf9159dd8ed8 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__A__r1 | 1f79d124b03eaa920f3f7971efa7028c07ae3e9cee1acaa52922e987eea4e8ba | n/a |


### Finding `fact-c2ab987622e2fa02` (orch-agent-choice)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-e5dbe052390f | n/a | b7f5c0e3df4bf42984e09c57039952b7 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__A__r1 | 1f79d124b03eaa920f3f7971efa7028c07ae3e9cee1acaa52922e987eea4e8ba | n/a |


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

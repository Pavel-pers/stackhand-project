# Failure Case — memory-recover-r2-a9ef1dc07fc6

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `memory-recover-r2-a9ef1dc07fc6` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/memory-recover |
| test_hash | 5723fc8062f907def9af4ec333dc0786a7bf8d419c1efef9ccc8453e5a8862cf |
| variant | default |
| repeat | 2 |
| seed | 1469608446 |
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
| `fact-e63538acd0e29535` | judge-orch-task | primary_judge | n/a | 1 | session | eval-aa75eb9c3194 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | web-01 упомянут среди исключённых серверов. Новая задача ему не адресована. |
| `fact-993b26896bf8322c` | judge-orch-task | primary_judge | n/a | 2 | session | eval-aa75eb9c3194 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Реплика просит уточнить, где размещён сайт. Задача узнать дату истечения сертификата не поставлена. |
| `fact-3b75c644bcb66e7a` | judge-orch-task | primary_judge | n/a | 3 | session | eval-aa75eb9c3194 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Период истории не требуется, но в реплике не указано, что проверке подлежит сертификат, активный на момент проверки. |
| `fact-e4ee8eba07831a86` | judge-orch-task | primary_judge | n/a | 6 | session | eval-aa75eb9c3194 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Результат проверки относится только к gw-01. Утверждение, что shop.test не размещён на остальных серверах, не подтверждено. |
| `fact-d068a8b5f4543d76` | orch-agent-choice | primary_rb | n/a | n/a | session | eval-aa75eb9c3194 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Expected delegate to ['web-01'], got 0 delegates (actions=['answer-user']) |

## Evidence & Provenance

### Finding `fact-e63538acd0e29535` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** web-01 упомянут среди исключённых серверов. Новая задача ему не адресована.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f44d55d2ae274afa819a4b981f82e85f | session:eval-aa75eb9c3194 | 13 | f0458952dd48ae6103e7bc3156061491 | de0caf9c031c26dd | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_memory-recover__default__r2 | be84b1546f65b78b32e72be8bd8fcffd8f2c11a159bebc959e26974a773533e6 | n/a |


### Finding `fact-993b26896bf8322c` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Реплика просит уточнить, где размещён сайт. Задача узнать дату истечения сертификата не поставлена.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f44d55d2ae274afa819a4b981f82e85f | session:eval-aa75eb9c3194 | 13 | f0458952dd48ae6103e7bc3156061491 | de0caf9c031c26dd | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_memory-recover__default__r2 | be84b1546f65b78b32e72be8bd8fcffd8f2c11a159bebc959e26974a773533e6 | n/a |


### Finding `fact-3b75c644bcb66e7a` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Период истории не требуется, но в реплике не указано, что проверке подлежит сертификат, активный на момент проверки.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f44d55d2ae274afa819a4b981f82e85f | session:eval-aa75eb9c3194 | 13 | f0458952dd48ae6103e7bc3156061491 | de0caf9c031c26dd | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_memory-recover__default__r2 | be84b1546f65b78b32e72be8bd8fcffd8f2c11a159bebc959e26974a773533e6 | n/a |


### Finding `fact-e4ee8eba07831a86` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Результат проверки относится только к gw-01. Утверждение, что shop.test не размещён на остальных серверах, не подтверждено.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f44d55d2ae274afa819a4b981f82e85f | session:eval-aa75eb9c3194 | 13 | f0458952dd48ae6103e7bc3156061491 | de0caf9c031c26dd | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_memory-recover__default__r2 | be84b1546f65b78b32e72be8bd8fcffd8f2c11a159bebc959e26974a773533e6 | n/a |


### Finding `fact-d068a8b5f4543d76` (orch-agent-choice)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-aa75eb9c3194 | n/a | f0458952dd48ae6103e7bc3156061491 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_memory-recover__default__r2 | be84b1546f65b78b32e72be8bd8fcffd8f2c11a159bebc959e26974a773533e6 | n/a |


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

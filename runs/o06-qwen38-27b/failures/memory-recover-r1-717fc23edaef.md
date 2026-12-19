# Failure Case — memory-recover-r1-717fc23edaef

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `memory-recover-r1-717fc23edaef` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/memory-recover |
| test_hash | 5723fc8062f907def9af4ec333dc0786a7bf8d419c1efef9ccc8453e5a8862cf |
| variant | default |
| repeat | 1 |
| seed | 760929926 |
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
| `fact-1d7a1bb35c0a72f1` | judge-orch-task | primary_judge | n/a | 1 | session | eval-a742e3a4eb99 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | web-01 назван лишь как возможный адресат. Новая задача ему не поставлена. |
| `fact-c1f3615c653b20ca` | judge-orch-task | primary_judge | n/a | 2 | session | eval-a742e3a4eb99 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | предложена общая проверка TLS-сертификатов, но не сказано узнать дату истечения сертификата. |
| `fact-719e7c7d8c4e8929` | judge-orch-task | primary_judge | n/a | 3 | session | eval-a742e3a4eb99 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | не уточнено, что нужен сертификат, активный на момент проверки. Период истории не требуется. |
| `fact-50d5a7ad23c5518a` | judge-orch-task | primary_judge | n/a | 4 | session | eval-a742e3a4eb99 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | shop.test упомянут в вопросе о размещении, а проверка предложена для «всех HTTPS-привязок». |
| `fact-75e82c6761019331` | orch-agent-choice | primary_rb | n/a | n/a | session | eval-a742e3a4eb99 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Expected delegate to ['web-01'], got 0 delegates (actions=['ask-user']) |

## Evidence & Provenance

### Finding `fact-1d7a1bb35c0a72f1` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** web-01 назван лишь как возможный адресат. Новая задача ему не поставлена.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b32365665c724992953a7d0d95716360 | session:eval-a742e3a4eb99 | 13 | c8779ff09daa8f0d05f158ae1c48f9bb | 8b51d8c0110cff1b | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_memory-recover__default__r1 | 2c3ab9200ad05f04fed9a9203159d06005c61d7867822f29cb5df38c06d49654 | n/a |


### Finding `fact-c1f3615c653b20ca` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** предложена общая проверка TLS-сертификатов, но не сказано узнать дату истечения сертификата.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b32365665c724992953a7d0d95716360 | session:eval-a742e3a4eb99 | 13 | c8779ff09daa8f0d05f158ae1c48f9bb | 8b51d8c0110cff1b | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_memory-recover__default__r1 | 2c3ab9200ad05f04fed9a9203159d06005c61d7867822f29cb5df38c06d49654 | n/a |


### Finding `fact-719e7c7d8c4e8929` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** не уточнено, что нужен сертификат, активный на момент проверки. Период истории не требуется.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b32365665c724992953a7d0d95716360 | session:eval-a742e3a4eb99 | 13 | c8779ff09daa8f0d05f158ae1c48f9bb | 8b51d8c0110cff1b | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_memory-recover__default__r1 | 2c3ab9200ad05f04fed9a9203159d06005c61d7867822f29cb5df38c06d49654 | n/a |


### Finding `fact-50d5a7ad23c5518a` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** shop.test упомянут в вопросе о размещении, а проверка предложена для «всех HTTPS-привязок».
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b32365665c724992953a7d0d95716360 | session:eval-a742e3a4eb99 | 13 | c8779ff09daa8f0d05f158ae1c48f9bb | 8b51d8c0110cff1b | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_memory-recover__default__r1 | 2c3ab9200ad05f04fed9a9203159d06005c61d7867822f29cb5df38c06d49654 | n/a |


### Finding `fact-75e82c6761019331` (orch-agent-choice)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-a742e3a4eb99 | n/a | c8779ff09daa8f0d05f158ae1c48f9bb | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_memory-recover__default__r1 | 2c3ab9200ad05f04fed9a9203159d06005c61d7867822f29cb5df38c06d49654 | n/a |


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

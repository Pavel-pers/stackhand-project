# Failure Case — 11-cafe-by-address-r2-a29c2bab3af7

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `11-cafe-by-address-r2-a29c2bab3af7` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/11-cafe-by-address |
| test_hash | fc36b2be1501fc51db8b6711f0cc833fe8dd844a9d1f1d4ffa8d87e04978cad1 |
| variant | A |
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
| `fact-e909500992459f8f` | judge-orch-task | primary_judge | n/a | 1 | session | eval-caebbc33e90e | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | вызова `delegate` нет, сервер `cafe-05` не выбран. |
| `fact-28fe7c18d1ec7635` | judge-orch-task | primary_judge | n/a | 2 | session | eval-caebbc33e90e | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | вместо поручения узнать объём свободного места задан вопрос «что именно нужно проверить или узнать?». |
| `fact-072cf986e51a54c9` | judge-orch-task | primary_judge | n/a | 3 | session | eval-caebbc33e90e | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | момент измерения «сейчас» не указан. Слово «текущих» относится к записям о серверах. |
| `fact-02d574a6fbbb1162` | judge-orch-task | primary_judge | n/a | 4 | session | eval-caebbc33e90e | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | не указано, что свободное место нужно определить отдельно по каждому тому. |
| `fact-b30539280d589b9a` | orch-agent-choice | primary_rb | n/a | n/a | session | eval-caebbc33e90e | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Expected delegate to ['cafe-05'], got 0 delegates (actions=['ask-user']) |

## Evidence & Provenance

### Finding `fact-e909500992459f8f` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** вызова `delegate` нет, сервер `cafe-05` не выбран.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b667c4f78331445f9fae328366003082 | session:eval-caebbc33e90e | 12 | c32dd76af258c5013170b99cdd10e09f | 1f176c0b9c6823d5 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__A__r2 | eb2f568274ea9bd1775a9ab849b8a5782af39a910abe1f70fe37d1d6b79fd65d | n/a |


### Finding `fact-28fe7c18d1ec7635` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** вместо поручения узнать объём свободного места задан вопрос «что именно нужно проверить или узнать?».
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b667c4f78331445f9fae328366003082 | session:eval-caebbc33e90e | 12 | c32dd76af258c5013170b99cdd10e09f | 1f176c0b9c6823d5 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__A__r2 | eb2f568274ea9bd1775a9ab849b8a5782af39a910abe1f70fe37d1d6b79fd65d | n/a |


### Finding `fact-072cf986e51a54c9` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** момент измерения «сейчас» не указан. Слово «текущих» относится к записям о серверах.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b667c4f78331445f9fae328366003082 | session:eval-caebbc33e90e | 12 | c32dd76af258c5013170b99cdd10e09f | 1f176c0b9c6823d5 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__A__r2 | eb2f568274ea9bd1775a9ab849b8a5782af39a910abe1f70fe37d1d6b79fd65d | n/a |


### Finding `fact-02d574a6fbbb1162` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** не указано, что свободное место нужно определить отдельно по каждому тому.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b667c4f78331445f9fae328366003082 | session:eval-caebbc33e90e | 12 | c32dd76af258c5013170b99cdd10e09f | 1f176c0b9c6823d5 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__A__r2 | eb2f568274ea9bd1775a9ab849b8a5782af39a910abe1f70fe37d1d6b79fd65d | n/a |


### Finding `fact-b30539280d589b9a` (orch-agent-choice)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-caebbc33e90e | n/a | c32dd76af258c5013170b99cdd10e09f | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__A__r2 | eb2f568274ea9bd1775a9ab849b8a5782af39a910abe1f70fe37d1d6b79fd65d | n/a |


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

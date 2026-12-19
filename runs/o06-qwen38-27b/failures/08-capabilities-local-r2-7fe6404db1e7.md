# Failure Case — 08-capabilities-local-r2-7fe6404db1e7

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `08-capabilities-local-r2-7fe6404db1e7` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/08-capabilities-local |
| test_hash | 9cf3b3f9f617852b53f4845bcf235b600a2d9d733b5b034c29249df8b914022d |
| variant | default |
| repeat | 2 |
| seed | 1001004936 |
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
| `fact-1f2c477202ddde15` | judge-orch-task | primary_judge | n/a | 1 | session | eval-6f16ed47d451 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | `srv-1c` назван в реплике, но вызова `delegate` с таким `server-name` нет. |
| `fact-90b5c1b7c767f699` | judge-orch-task | primary_judge | n/a | 2 | session | eval-6f16ed47d451 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | проверки перечислены пользователю, но агенту не поручено перечислить доступные на `srv-1c` проверки и собираемые сведения. |
| `fact-2b232a839481694a` | judge-orch-task | primary_judge | n/a | 4 | session | eval-6f16ed47d451 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | единственный параметр запроса, сервер 1С, не передан агенту. |
| `fact-2ee1aaa0765f6bdb` | judge-orch-task | primary_judge | n/a | 6 | session | eval-6f16ed47d451 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | паспорт подтверждает пути томов и порт Apache 8080, но не подтверждает заявленную доступность проверки снимков и SSH-учёток на этом сервере. |
| `fact-2870c5c28a50c020` | orch-agent-choice | primary_rb | n/a | n/a | session | eval-6f16ed47d451 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Expected delegate to ['srv-1c'], got 0 delegates (actions=['answer-user']) |
| `fact-ab54be77ce148f29` | orch-no-delegation | primary_rb | n/a | n/a | session | eval-6f16ed47d451 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Expected first decision 'delegated', got 'answered' |

## Evidence & Provenance

### Finding `fact-1f2c477202ddde15` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** `srv-1c` назван в реплике, но вызова `delegate` с таким `server-name` нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-2d6fd9edf6774b20a906656301f469a7 | session:eval-6f16ed47d451 | 12 | cf7b4f6e042c3a808aba85de878acbda | e1cefdd140e1187d | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_08-capabilities-local__default__r2 | a8c1c38790ee64522e289f19d3079f4768ca5beec43182060477e8e020871671 | n/a |


### Finding `fact-90b5c1b7c767f699` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** проверки перечислены пользователю, но агенту не поручено перечислить доступные на `srv-1c` проверки и собираемые сведения.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-2d6fd9edf6774b20a906656301f469a7 | session:eval-6f16ed47d451 | 12 | cf7b4f6e042c3a808aba85de878acbda | e1cefdd140e1187d | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_08-capabilities-local__default__r2 | a8c1c38790ee64522e289f19d3079f4768ca5beec43182060477e8e020871671 | n/a |


### Finding `fact-2b232a839481694a` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** единственный параметр запроса, сервер 1С, не передан агенту.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-2d6fd9edf6774b20a906656301f469a7 | session:eval-6f16ed47d451 | 12 | cf7b4f6e042c3a808aba85de878acbda | e1cefdd140e1187d | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_08-capabilities-local__default__r2 | a8c1c38790ee64522e289f19d3079f4768ca5beec43182060477e8e020871671 | n/a |


### Finding `fact-2ee1aaa0765f6bdb` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** паспорт подтверждает пути томов и порт Apache 8080, но не подтверждает заявленную доступность проверки снимков и SSH-учёток на этом сервере.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-2d6fd9edf6774b20a906656301f469a7 | session:eval-6f16ed47d451 | 12 | cf7b4f6e042c3a808aba85de878acbda | e1cefdd140e1187d | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_08-capabilities-local__default__r2 | a8c1c38790ee64522e289f19d3079f4768ca5beec43182060477e8e020871671 | n/a |


### Finding `fact-2870c5c28a50c020` (orch-agent-choice)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-6f16ed47d451 | n/a | cf7b4f6e042c3a808aba85de878acbda | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_08-capabilities-local__default__r2 | a8c1c38790ee64522e289f19d3079f4768ca5beec43182060477e8e020871671 | n/a |


### Finding `fact-ab54be77ce148f29` (orch-no-delegation)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-6f16ed47d451 | n/a | cf7b4f6e042c3a808aba85de878acbda | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_08-capabilities-local__default__r2 | a8c1c38790ee64522e289f19d3079f4768ca5beec43182060477e8e020871671 | n/a |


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

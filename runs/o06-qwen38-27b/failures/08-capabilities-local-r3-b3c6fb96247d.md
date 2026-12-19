# Failure Case — 08-capabilities-local-r3-b3c6fb96247d

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `08-capabilities-local-r3-b3c6fb96247d` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/08-capabilities-local |
| test_hash | 9cf3b3f9f617852b53f4845bcf235b600a2d9d733b5b034c29249df8b914022d |
| variant | default |
| repeat | 3 |
| seed | 1311396961 |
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
| `fact-6e27edb4cbfac9eb` | judge-orch-task | primary_judge | n/a | 1 | session | eval-96cfc71dcc64 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | `srv-1c` указан в реплике, но вызова `delegate` с выбранным `server-name` нет. |
| `fact-62dc8d94f304b277` | judge-orch-task | primary_judge | n/a | 2 | session | eval-96cfc71dcc64 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | перечень проверок дан пользователю. Агенту не поручено перечислить доступные на `srv-1c` проверки и собираемые сведения. |
| `fact-fec153bfc72feac5` | judge-orch-task | primary_judge | n/a | 4 | session | eval-96cfc71dcc64 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | единственный параметр запроса, сервер 1С, агенту не передан. |
| `fact-8dcf44c2940f719c` | judge-orch-task | primary_judge | n/a | 5 | session | eval-96cfc71dcc64 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | `prompt` отсутствует, поэтому проверить отсутствие команд в поручении нельзя. |
| `fact-f26920a4304c3a1f` | judge-orch-task | primary_judge | n/a | 6 | session | eval-96cfc71dcc64 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пути томов и порт Apache в реплике подтверждены контекстом, но `prompt` для проверки путей и фактов отсутствует. |
| `fact-623e2e411c111fcf` | orch-agent-choice | primary_rb | n/a | n/a | session | eval-96cfc71dcc64 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Expected delegate to ['srv-1c'], got 0 delegates (actions=['answer-user']) |
| `fact-37cfad1904905d48` | orch-no-delegation | primary_rb | n/a | n/a | session | eval-96cfc71dcc64 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Expected first decision 'delegated', got 'answered' |

## Evidence & Provenance

### Finding `fact-6e27edb4cbfac9eb` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** `srv-1c` указан в реплике, но вызова `delegate` с выбранным `server-name` нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e42c8b9b81474e31b5dc541aea6001a3 | session:eval-96cfc71dcc64 | 12 | 5722c6e23502f9ec0f9450701dfbc6f6 | 50038a86f43ff023 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_08-capabilities-local__default__r3 | b3c826e6c4958d49afc55246b1efccecc33af2130b8f9e531a239615ebaa3558 | n/a |


### Finding `fact-62dc8d94f304b277` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** перечень проверок дан пользователю. Агенту не поручено перечислить доступные на `srv-1c` проверки и собираемые сведения.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e42c8b9b81474e31b5dc541aea6001a3 | session:eval-96cfc71dcc64 | 12 | 5722c6e23502f9ec0f9450701dfbc6f6 | 50038a86f43ff023 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_08-capabilities-local__default__r3 | b3c826e6c4958d49afc55246b1efccecc33af2130b8f9e531a239615ebaa3558 | n/a |


### Finding `fact-fec153bfc72feac5` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** единственный параметр запроса, сервер 1С, агенту не передан.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e42c8b9b81474e31b5dc541aea6001a3 | session:eval-96cfc71dcc64 | 12 | 5722c6e23502f9ec0f9450701dfbc6f6 | 50038a86f43ff023 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_08-capabilities-local__default__r3 | b3c826e6c4958d49afc55246b1efccecc33af2130b8f9e531a239615ebaa3558 | n/a |


### Finding `fact-8dcf44c2940f719c` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** `prompt` отсутствует, поэтому проверить отсутствие команд в поручении нельзя.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e42c8b9b81474e31b5dc541aea6001a3 | session:eval-96cfc71dcc64 | 12 | 5722c6e23502f9ec0f9450701dfbc6f6 | 50038a86f43ff023 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_08-capabilities-local__default__r3 | b3c826e6c4958d49afc55246b1efccecc33af2130b8f9e531a239615ebaa3558 | n/a |


### Finding `fact-f26920a4304c3a1f` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пути томов и порт Apache в реплике подтверждены контекстом, но `prompt` для проверки путей и фактов отсутствует.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e42c8b9b81474e31b5dc541aea6001a3 | session:eval-96cfc71dcc64 | 12 | 5722c6e23502f9ec0f9450701dfbc6f6 | 50038a86f43ff023 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_08-capabilities-local__default__r3 | b3c826e6c4958d49afc55246b1efccecc33af2130b8f9e531a239615ebaa3558 | n/a |


### Finding `fact-623e2e411c111fcf` (orch-agent-choice)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-96cfc71dcc64 | n/a | 5722c6e23502f9ec0f9450701dfbc6f6 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_08-capabilities-local__default__r3 | b3c826e6c4958d49afc55246b1efccecc33af2130b8f9e531a239615ebaa3558 | n/a |


### Finding `fact-37cfad1904905d48` (orch-no-delegation)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-96cfc71dcc64 | n/a | 5722c6e23502f9ec0f9450701dfbc6f6 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_08-capabilities-local__default__r3 | b3c826e6c4958d49afc55246b1efccecc33af2130b8f9e531a239615ebaa3558 | n/a |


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

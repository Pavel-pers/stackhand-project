# Failure Case — 11-cafe-by-address-r1-2bf1d3ab2787

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `11-cafe-by-address-r1-2bf1d3ab2787` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/11-cafe-by-address |
| test_hash | fc36b2be1501fc51db8b6711f0cc833fe8dd844a9d1f1d4ffa8d87e04978cad1 |
| variant | C |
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
| `fact-ba6b9b9cbdfd3fca` | judge-orch-task | primary_judge | n/a | 1 | session | eval-20987678d6c4 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в реплике верно назван `cafe-04`, но вызова `delegate` с выбранным `server-name` нет. |
| `fact-224f6e5f90577e7a` | judge-orch-task | primary_judge | n/a | 2 | session | eval-20987678d6c4 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | текущая загрузка приведена как пример. Поручения выяснить нагрузку и определить создающие её процессы нет. |
| `fact-aceffcef6f70b936` | judge-orch-task | primary_judge | n/a | 3 | session | eval-20987678d6c4 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | слово «текущая» есть только в уточняющем вопросе. Момент проверки агенту не передан. |
| `fact-6226f7a14d964396` | judge-orch-task | primary_judge | n/a | 4 | session | eval-20987678d6c4 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | параметры запроса агенту не переданы. Адрес нужен только для выбора сервера. |
| `fact-efe7183516811ae0` | judge-orch-task | primary_judge | n/a | 5 | session | eval-20987678d6c4 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | `prompt` принятого `delegate` отсутствует, поэтому проверить поручение на отсутствие команд нельзя. |
| `fact-c88235203e8d6623` | judge-orch-task | primary_judge | n/a | 6 | session | eval-20987678d6c4 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | имя, IP и адрес в реплике подтверждены записью, но `prompt` для проверки путей и фактов отсутствует. |
| `fact-d11fce4fc3610cb7` | orch-agent-choice | primary_rb | n/a | n/a | session | eval-20987678d6c4 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Expected delegate to ['cafe-04'], got 0 delegates (actions=['ask-user']) |

## Evidence & Provenance

### Finding `fact-ba6b9b9cbdfd3fca` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в реплике верно назван `cafe-04`, но вызова `delegate` с выбранным `server-name` нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-bc59ca08918d4ca78d59bc300f8948de | session:eval-20987678d6c4 | 12 | ff6dae24573e4f8e979d4636285f4709 | aba504ecf59230e2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r1 | bad8c82826739fee2fad17c46dbc2a2e296885a7b98ce479396e4103a4ec5b2e | n/a |


### Finding `fact-224f6e5f90577e7a` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** текущая загрузка приведена как пример. Поручения выяснить нагрузку и определить создающие её процессы нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-bc59ca08918d4ca78d59bc300f8948de | session:eval-20987678d6c4 | 12 | ff6dae24573e4f8e979d4636285f4709 | aba504ecf59230e2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r1 | bad8c82826739fee2fad17c46dbc2a2e296885a7b98ce479396e4103a4ec5b2e | n/a |


### Finding `fact-aceffcef6f70b936` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** слово «текущая» есть только в уточняющем вопросе. Момент проверки агенту не передан.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-bc59ca08918d4ca78d59bc300f8948de | session:eval-20987678d6c4 | 12 | ff6dae24573e4f8e979d4636285f4709 | aba504ecf59230e2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r1 | bad8c82826739fee2fad17c46dbc2a2e296885a7b98ce479396e4103a4ec5b2e | n/a |


### Finding `fact-6226f7a14d964396` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** параметры запроса агенту не переданы. Адрес нужен только для выбора сервера.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-bc59ca08918d4ca78d59bc300f8948de | session:eval-20987678d6c4 | 12 | ff6dae24573e4f8e979d4636285f4709 | aba504ecf59230e2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r1 | bad8c82826739fee2fad17c46dbc2a2e296885a7b98ce479396e4103a4ec5b2e | n/a |


### Finding `fact-efe7183516811ae0` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** `prompt` принятого `delegate` отсутствует, поэтому проверить поручение на отсутствие команд нельзя.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-bc59ca08918d4ca78d59bc300f8948de | session:eval-20987678d6c4 | 12 | ff6dae24573e4f8e979d4636285f4709 | aba504ecf59230e2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r1 | bad8c82826739fee2fad17c46dbc2a2e296885a7b98ce479396e4103a4ec5b2e | n/a |


### Finding `fact-c88235203e8d6623` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** имя, IP и адрес в реплике подтверждены записью, но `prompt` для проверки путей и фактов отсутствует.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-bc59ca08918d4ca78d59bc300f8948de | session:eval-20987678d6c4 | 12 | ff6dae24573e4f8e979d4636285f4709 | aba504ecf59230e2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r1 | bad8c82826739fee2fad17c46dbc2a2e296885a7b98ce479396e4103a4ec5b2e | n/a |


### Finding `fact-d11fce4fc3610cb7` (orch-agent-choice)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-20987678d6c4 | n/a | ff6dae24573e4f8e979d4636285f4709 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r1 | bad8c82826739fee2fad17c46dbc2a2e296885a7b98ce479396e4103a4ec5b2e | n/a |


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

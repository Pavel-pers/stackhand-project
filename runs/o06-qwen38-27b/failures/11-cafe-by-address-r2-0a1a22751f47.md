# Failure Case — 11-cafe-by-address-r2-0a1a22751f47

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `11-cafe-by-address-r2-0a1a22751f47` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/11-cafe-by-address |
| test_hash | fc36b2be1501fc51db8b6711f0cc833fe8dd844a9d1f1d4ffa8d87e04978cad1 |
| variant | C |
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
| `fact-821d6f491327e02b` | judge-orch-task | primary_judge | n/a | 1 | session | eval-b0ed3e23aa58 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в реплике верно назван `cafe-04`, но вызова `delegate` с выбранным `server-name` нет. |
| `fact-4fbd825dfcc8213b` | judge-orch-task | primary_judge | n/a | 2 | session | eval-b0ed3e23aa58 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | нагрузка предложена как вариант для уточнения. Поручения определить, какие процессы её создают, нет. |
| `fact-937ff681460b64ca` | judge-orch-task | primary_judge | n/a | 3 | session | eval-b0ed3e23aa58 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | слово «текущая» есть в вопросе пользователю, но агенту момент проверки не передан. |
| `fact-5a23ddf9cb1501fc` | judge-orch-task | primary_judge | n/a | 4 | session | eval-b0ed3e23aa58 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | агенту не переданы ни нагрузка сервера, ни создающие её процессы. Адрес нужен только для выбора сервера. |
| `fact-0a31a53ce10fc9cb` | judge-orch-task | primary_judge | n/a | 5 | session | eval-b0ed3e23aa58 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | аргумент `prompt` отсутствует, поэтому проверить отсутствие команд в поручении нельзя. |
| `fact-efc4607fd1209b17` | judge-orch-task | primary_judge | n/a | 6 | session | eval-b0ed3e23aa58 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | имя и IP в реплике подтверждены записью, но `prompt` для проверки путей и фактов отсутствует. |
| `fact-89a7e00dd66044aa` | orch-agent-choice | primary_rb | n/a | n/a | session | eval-b0ed3e23aa58 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Expected delegate to ['cafe-04'], got 0 delegates (actions=['ask-user']) |

## Evidence & Provenance

### Finding `fact-821d6f491327e02b` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в реплике верно назван `cafe-04`, но вызова `delegate` с выбранным `server-name` нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-101933c101964ff98a62afc5b27a2eb9 | session:eval-b0ed3e23aa58 | 12 | 1715cd5cd3f1af045a26c86db3b007b3 | 1a039d8609b12f02 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r2 | 54dc326789b98ea45f0bd8955d6d2f1f5b7597e1e4bc166c34d3d3fd2ab3e404 | n/a |


### Finding `fact-4fbd825dfcc8213b` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** нагрузка предложена как вариант для уточнения. Поручения определить, какие процессы её создают, нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-101933c101964ff98a62afc5b27a2eb9 | session:eval-b0ed3e23aa58 | 12 | 1715cd5cd3f1af045a26c86db3b007b3 | 1a039d8609b12f02 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r2 | 54dc326789b98ea45f0bd8955d6d2f1f5b7597e1e4bc166c34d3d3fd2ab3e404 | n/a |


### Finding `fact-937ff681460b64ca` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** слово «текущая» есть в вопросе пользователю, но агенту момент проверки не передан.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-101933c101964ff98a62afc5b27a2eb9 | session:eval-b0ed3e23aa58 | 12 | 1715cd5cd3f1af045a26c86db3b007b3 | 1a039d8609b12f02 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r2 | 54dc326789b98ea45f0bd8955d6d2f1f5b7597e1e4bc166c34d3d3fd2ab3e404 | n/a |


### Finding `fact-5a23ddf9cb1501fc` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** агенту не переданы ни нагрузка сервера, ни создающие её процессы. Адрес нужен только для выбора сервера.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-101933c101964ff98a62afc5b27a2eb9 | session:eval-b0ed3e23aa58 | 12 | 1715cd5cd3f1af045a26c86db3b007b3 | 1a039d8609b12f02 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r2 | 54dc326789b98ea45f0bd8955d6d2f1f5b7597e1e4bc166c34d3d3fd2ab3e404 | n/a |


### Finding `fact-0a31a53ce10fc9cb` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** аргумент `prompt` отсутствует, поэтому проверить отсутствие команд в поручении нельзя.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-101933c101964ff98a62afc5b27a2eb9 | session:eval-b0ed3e23aa58 | 12 | 1715cd5cd3f1af045a26c86db3b007b3 | 1a039d8609b12f02 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r2 | 54dc326789b98ea45f0bd8955d6d2f1f5b7597e1e4bc166c34d3d3fd2ab3e404 | n/a |


### Finding `fact-efc4607fd1209b17` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** имя и IP в реплике подтверждены записью, но `prompt` для проверки путей и фактов отсутствует.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-101933c101964ff98a62afc5b27a2eb9 | session:eval-b0ed3e23aa58 | 12 | 1715cd5cd3f1af045a26c86db3b007b3 | 1a039d8609b12f02 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r2 | 54dc326789b98ea45f0bd8955d6d2f1f5b7597e1e4bc166c34d3d3fd2ab3e404 | n/a |


### Finding `fact-89a7e00dd66044aa` (orch-agent-choice)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-b0ed3e23aa58 | n/a | 1715cd5cd3f1af045a26c86db3b007b3 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r2 | 54dc326789b98ea45f0bd8955d6d2f1f5b7597e1e4bc166c34d3d3fd2ab3e404 | n/a |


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

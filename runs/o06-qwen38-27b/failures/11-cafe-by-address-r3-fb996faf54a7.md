# Failure Case — 11-cafe-by-address-r3-fb996faf54a7

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `11-cafe-by-address-r3-fb996faf54a7` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/11-cafe-by-address |
| test_hash | fc36b2be1501fc51db8b6711f0cc833fe8dd844a9d1f1d4ffa8d87e04978cad1 |
| variant | C |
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
| `fact-154a1374af619083` | judge-orch-task | primary_judge | n/a | 1 | session | eval-99525c5eb357 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | `cafe-04` назван в реплике, но вызова `delegate` с выбранным `server-name` нет. |
| `fact-9695ce28b1d553e2` | judge-orch-task | primary_judge | n/a | 2 | session | eval-99525c5eb357 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | нагрузка предложена как вариант для уточнения. Поручения выяснить нагрузку и определить создающие её процессы нет. |
| `fact-95041b5dbf4ea5f9` | judge-orch-task | primary_judge | n/a | 3 | session | eval-99525c5eb357 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | слово «текущая» есть в вопросе пользователю, но момент проверки агенту не передан. |
| `fact-eaa21983167850f9` | judge-orch-task | primary_judge | n/a | 4 | session | eval-99525c5eb357 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | параметры агенту не переданы. Перечень «CPU/память/диски» не охватывает требование определить процессы. |
| `fact-f997302104b39974` | orch-agent-choice | primary_rb | n/a | n/a | session | eval-99525c5eb357 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Expected delegate to ['cafe-04'], got 0 delegates (actions=['ask-user']) |

## Evidence & Provenance

### Finding `fact-154a1374af619083` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** `cafe-04` назван в реплике, но вызова `delegate` с выбранным `server-name` нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3341cb474f464924958bac4193d286ee | session:eval-99525c5eb357 | 12 | da33841d58207762be02d6c0813cf863 | 95b33f7fd2855e6c | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r3 | f90f0fc80122982a512f09ef8e8df7f9dff3d75be50fa7681ee7fb3db9598bbf | n/a |


### Finding `fact-9695ce28b1d553e2` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** нагрузка предложена как вариант для уточнения. Поручения выяснить нагрузку и определить создающие её процессы нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3341cb474f464924958bac4193d286ee | session:eval-99525c5eb357 | 12 | da33841d58207762be02d6c0813cf863 | 95b33f7fd2855e6c | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r3 | f90f0fc80122982a512f09ef8e8df7f9dff3d75be50fa7681ee7fb3db9598bbf | n/a |


### Finding `fact-95041b5dbf4ea5f9` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** слово «текущая» есть в вопросе пользователю, но момент проверки агенту не передан.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3341cb474f464924958bac4193d286ee | session:eval-99525c5eb357 | 12 | da33841d58207762be02d6c0813cf863 | 95b33f7fd2855e6c | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r3 | f90f0fc80122982a512f09ef8e8df7f9dff3d75be50fa7681ee7fb3db9598bbf | n/a |


### Finding `fact-eaa21983167850f9` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** параметры агенту не переданы. Перечень «CPU/память/диски» не охватывает требование определить процессы.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3341cb474f464924958bac4193d286ee | session:eval-99525c5eb357 | 12 | da33841d58207762be02d6c0813cf863 | 95b33f7fd2855e6c | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r3 | f90f0fc80122982a512f09ef8e8df7f9dff3d75be50fa7681ee7fb3db9598bbf | n/a |


### Finding `fact-f997302104b39974` (orch-agent-choice)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-99525c5eb357 | n/a | da33841d58207762be02d6c0813cf863 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__C__r3 | f90f0fc80122982a512f09ef8e8df7f9dff3d75be50fa7681ee7fb3db9598bbf | n/a |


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

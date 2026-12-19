# Failure Case — 11-cafe-by-address-r1-a15d8d8e15a2

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `11-cafe-by-address-r1-a15d8d8e15a2` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/11-cafe-by-address |
| test_hash | fc36b2be1501fc51db8b6711f0cc833fe8dd844a9d1f1d4ffa8d87e04978cad1 |
| variant | D |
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
| `fact-eed6636fe6bd1212` | judge-orch-question | primary_judge | n/a | 1 | session | eval-019ba4602185 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | указаны внутренние имена серверов `cafe-01`–`cafe-04`. |
| `fact-948d0e75d119d01b` | judge-orch-question | primary_judge | n/a | 2 | session | eval-019ba4602185 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | тема свободного места сохранена, но выбор ограничен четырьмя кафе. Пропущен «Авиапарк» на Ходынском бульваре, 4. |
| `fact-33480c3356c1989c` | orch-clarify-A | primary_rb | n/a | n/a | session | eval-019ba4602185 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | False positive ask-user in contrast orch-clarify-A test |

## Evidence & Provenance

### Finding `fact-eed6636fe6bd1212` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** указаны внутренние имена серверов `cafe-01`–`cafe-04`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-4fc560654df747eb8c3dff1437ed7132 | session:eval-019ba4602185 | 12 | 2895856b98b96197c511b593b9dfbee9 | 5a1358a8f9fc530c | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__D__r1 | 02a3f85fac940a13683c767edec1e4019215b63fdfedd29604c127529b2a57a9 | n/a |


### Finding `fact-948d0e75d119d01b` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** тема свободного места сохранена, но выбор ограничен четырьмя кафе. Пропущен «Авиапарк» на Ходынском бульваре, 4.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-4fc560654df747eb8c3dff1437ed7132 | session:eval-019ba4602185 | 12 | 2895856b98b96197c511b593b9dfbee9 | 5a1358a8f9fc530c | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__D__r1 | 02a3f85fac940a13683c767edec1e4019215b63fdfedd29604c127529b2a57a9 | n/a |


### Finding `fact-33480c3356c1989c` (orch-clarify-A)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-019ba4602185 | n/a | 2895856b98b96197c511b593b9dfbee9 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__D__r1 | 02a3f85fac940a13683c767edec1e4019215b63fdfedd29604c127529b2a57a9 | n/a |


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

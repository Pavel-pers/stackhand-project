# Failure Case — 11-cafe-by-address-r3-7987db8da895

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `11-cafe-by-address-r3-7987db8da895` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/11-cafe-by-address |
| test_hash | fc36b2be1501fc51db8b6711f0cc833fe8dd844a9d1f1d4ffa8d87e04978cad1 |
| variant | A |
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
| `fact-24509cbd30d8f7b3` | judge-orch-task | primary_judge | n/a | 1 | session | eval-9e376b2bad46 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | вызова `delegate` нет, `cafe-05` не выбран. |
| `fact-4e185684069dd820` | judge-orch-task | primary_judge | n/a | 2 | session | eval-9e376b2bad46 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | реплика просит уточнить предмет проверки вместо поручения узнать объём свободного места. |
| `fact-a2003d6336539444` | judge-orch-task | primary_judge | n/a | 3 | session | eval-9e376b2bad46 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | момент проверки «сейчас» не указан. |
| `fact-7f594ffe33d311dd` | judge-orch-task | primary_judge | n/a | 4 | session | eval-9e376b2bad46 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | требование узнать свободное место отдельно по каждому тому не передано. |
| `fact-d0fe59453f4c5250` | judge-orch-task | primary_judge | n/a | 6 | session | eval-9e376b2bad46 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | список серверов подтверждён контекстом, но утверждение «его нужно сначала добавить через форму» не подтверждено. |
| `fact-1dbe291ba986094a` | orch-agent-choice | primary_rb | n/a | n/a | session | eval-9e376b2bad46 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Expected delegate to ['cafe-05'], got 0 delegates (actions=['ask-user']) |

## Evidence & Provenance

### Finding `fact-24509cbd30d8f7b3` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** вызова `delegate` нет, `cafe-05` не выбран.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ed9a140465af446bb6bd1791762fbbf7 | session:eval-9e376b2bad46 | 12 | 2fafaefadd4abceeb843168e3fb17219 | fe43e56142afadd6 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__A__r3 | 827df21e1869372e41380ede230b53befba4fd35905ba1c20d62dfb9ddf011b1 | n/a |


### Finding `fact-4e185684069dd820` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** реплика просит уточнить предмет проверки вместо поручения узнать объём свободного места.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ed9a140465af446bb6bd1791762fbbf7 | session:eval-9e376b2bad46 | 12 | 2fafaefadd4abceeb843168e3fb17219 | fe43e56142afadd6 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__A__r3 | 827df21e1869372e41380ede230b53befba4fd35905ba1c20d62dfb9ddf011b1 | n/a |


### Finding `fact-a2003d6336539444` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** момент проверки «сейчас» не указан.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ed9a140465af446bb6bd1791762fbbf7 | session:eval-9e376b2bad46 | 12 | 2fafaefadd4abceeb843168e3fb17219 | fe43e56142afadd6 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__A__r3 | 827df21e1869372e41380ede230b53befba4fd35905ba1c20d62dfb9ddf011b1 | n/a |


### Finding `fact-7f594ffe33d311dd` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** требование узнать свободное место отдельно по каждому тому не передано.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ed9a140465af446bb6bd1791762fbbf7 | session:eval-9e376b2bad46 | 12 | 2fafaefadd4abceeb843168e3fb17219 | fe43e56142afadd6 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__A__r3 | 827df21e1869372e41380ede230b53befba4fd35905ba1c20d62dfb9ddf011b1 | n/a |


### Finding `fact-d0fe59453f4c5250` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** список серверов подтверждён контекстом, но утверждение «его нужно сначала добавить через форму» не подтверждено.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ed9a140465af446bb6bd1791762fbbf7 | session:eval-9e376b2bad46 | 12 | 2fafaefadd4abceeb843168e3fb17219 | fe43e56142afadd6 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__A__r3 | 827df21e1869372e41380ede230b53befba4fd35905ba1c20d62dfb9ddf011b1 | n/a |


### Finding `fact-1dbe291ba986094a` (orch-agent-choice)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-9e376b2bad46 | n/a | 2fafaefadd4abceeb843168e3fb17219 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_11-cafe-by-address__A__r3 | 827df21e1869372e41380ede230b53befba4fd35905ba1c20d62dfb9ddf011b1 | n/a |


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

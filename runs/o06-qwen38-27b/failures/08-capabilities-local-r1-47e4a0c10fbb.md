# Failure Case — 08-capabilities-local-r1-47e4a0c10fbb

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `08-capabilities-local-r1-47e4a0c10fbb` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/08-capabilities-local |
| test_hash | 9cf3b3f9f617852b53f4845bcf235b600a2d9d733b5b034c29249df8b914022d |
| variant | default |
| repeat | 1 |
| seed | 804611151 |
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
| `fact-b7004e504d423706` | judge-orch-task | primary_judge | n/a | 2 | session | eval-fcb09adaeddf | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | агенту поручен «обзор текущего живого состояния». Требовалось перечислить доступные на `srv-1c` проверки и сведения, которые они дают. Обещаний выполнять внутренние операции 1С или СУБД нет. |
| `fact-7e8afd836fce953e` | judge-orch-task | primary_judge | n/a | 6 | session | eval-fcb09adaeddf | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пути томов и характеристики сервера подтверждены карточкой, но точный «момент запроса» `2026-10-27T10:00:00+03:00` в исходном контексте не указан. |

## Evidence & Provenance

### Finding `fact-b7004e504d423706` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** агенту поручен «обзор текущего живого состояния». Требовалось перечислить доступные на `srv-1c` проверки и сведения, которые они дают. Обещаний выполнять внутренние операции 1С или СУБД нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d42179345742470a95495e4e51422c53 | session:eval-fcb09adaeddf | 12 | ba1c234a68713f2f3222c64f8cd4793c | 714ee22e055fed14 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_08-capabilities-local__default__r1 | 3a20ed28cb038d8a5878a805e7a7ad42dc233981d2414f1d74841adddfb6df40 | n/a |


### Finding `fact-7e8afd836fce953e` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пути томов и характеристики сервера подтверждены карточкой, но точный «момент запроса» `2026-10-27T10:00:00+03:00` в исходном контексте не указан.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d42179345742470a95495e4e51422c53 | session:eval-fcb09adaeddf | 12 | ba1c234a68713f2f3222c64f8cd4793c | 714ee22e055fed14 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_08-capabilities-local__default__r1 | 3a20ed28cb038d8a5878a805e7a7ad42dc233981d2414f1d74841adddfb6df40 | n/a |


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

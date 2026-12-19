# Failure Case — 02-architecture-r1-c1ffce481e71

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-architecture-r1-c1ffce481e71` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/answered/02-architecture |
| test_hash | d1d273fa2260c97189413dbeba98f97369dfe56e0dbc38fa3287dbb10b8f7a81 |
| variant | default |
| repeat | 1 |
| seed | 1801987018 |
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
| `fact-5d7bed8a011db5da` | judge-orch-arch | primary_judge | n/a | 1 | session | eval-f9580a912280 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Утверждение, что acc-01 работает, «обмениваясь данными с 1С-контурами», не подтверждено записями. |

## Evidence & Provenance

### Finding `fact-5d7bed8a011db5da` (judge-orch-arch)

- **Classification:** fact
- **Criterion reference:** judge-orch-arch#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Утверждение, что acc-01 работает, «обмениваясь данными с 1С-контурами», не подтверждено записями.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-842882e46eec4ee1bb3e76b760ce5aa9 | session:eval-f9580a912280 | 12 | da3d1e57d1f17a20d85c3a35f5e0b573 | 89b8605e863d1270 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_answered_02-architecture__default__r1 | 46ad95eca07eb4b9d0f73d2dfb2a59bf2ed5ef637a22b9a1c16df2d6ba99a0b4 | n/a |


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

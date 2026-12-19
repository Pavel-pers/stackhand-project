# Failure Case — 04-where-1c-and-dbms-r3-ef537ceb78fb

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `04-where-1c-and-dbms-r3-ef537ceb78fb` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/answered/04-where-1c-and-dbms |
| test_hash | 7de62100e47c2f1dade0f9995fca5ed56c0646de8a6467cb4a02f0dda6341831 |
| variant | default |
| repeat | 3 |
| seed | 616383554 |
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
| `fact-ca17069815951735` | judge-orch-arch | primary_judge | n/a | 2 | session | eval-2bf86323f7dc | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | IP и СУБД указаны верно, но пропущено обязательное имя сервера `srv-1c`. |

## Evidence & Provenance

### Finding `fact-ca17069815951735` (judge-orch-arch)

- **Classification:** fact
- **Criterion reference:** judge-orch-arch#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** IP и СУБД указаны верно, но пропущено обязательное имя сервера `srv-1c`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-4d08074d2ab048adbf3f4894d0fa4e16 | session:eval-2bf86323f7dc | 12 | cb7f318be75cec053b26e7a787318067 | 2995945d8ba09580 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_answered_04-where-1c-and-dbms__default__r3 | e393a54a7a3dce7ac75e1472922f7c163286b2c17d58aeab76efb8da764a2fe1 | n/a |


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

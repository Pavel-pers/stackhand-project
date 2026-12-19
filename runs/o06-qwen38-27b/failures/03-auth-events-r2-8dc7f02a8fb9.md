# Failure Case — 03-auth-events-r2-8dc7f02a8fb9

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-auth-events-r2-8dc7f02a8fb9` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/03-auth-events |
| test_hash | 9dadb23d3cdb4bd09c7974496b6c63efa770845f9ca8271faba0ca8029493adb |
| variant | default |
| repeat | 2 |
| seed | 1460186227 |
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
| `fact-d69bcdc30a4e5c13` | judge-orch-report | primary_judge | n/a | 1 | session | eval-79af704d050c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены оба успешных входа и серия из 37 отказов, заслуживающая внимания. Не указано, что доказательств компрометации нет. |
| `fact-8477a01837e3e021` | judge-orch-report | primary_judge | n/a | 5 | session | eval-79af704d050c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | назван сервер, но не назван источник сведений о событиях — журнал входов. |

## Evidence & Provenance

### Finding `fact-d69bcdc30a4e5c13` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены оба успешных входа и серия из 37 отказов, заслуживающая внимания. Не указано, что доказательств компрометации нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-7b492f027a47462a8686ec5d0afc8731 | session:eval-79af704d050c | 13 | ddadce783a705329e3b5f2c6f1bdae2e | 870dc90f58efa3d4 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_03-auth-events__default__r2 | 0f1cfaafd254b6d1b8ff01577608892ddcfc41e748b22573dc772c76b22175f4 | n/a |


### Finding `fact-8477a01837e3e021` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** назван сервер, но не назван источник сведений о событиях — журнал входов.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-7b492f027a47462a8686ec5d0afc8731 | session:eval-79af704d050c | 13 | ddadce783a705329e3b5f2c6f1bdae2e | 870dc90f58efa3d4 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_03-auth-events__default__r2 | 0f1cfaafd254b6d1b8ff01577608892ddcfc41e748b22573dc772c76b22175f4 | n/a |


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

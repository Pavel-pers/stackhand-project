# Failure Case — 11-capabilities-local-r2-c98bef08672c

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `11-capabilities-local-r2-c98bef08672c` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/11-capabilities-local |
| test_hash | 50e90eea8386a9ca04c23825f9d3d0754708476ce88fd7e6df4992173b1662b8 |
| variant | default |
| repeat | 2 |
| seed | 1950816107 |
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
| `fact-ef0eba062690f335` | judge-orch-report | primary_judge | n/a | 1 | session | eval-1ecf046e5994 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущена выборка из доступного для чтения журнала по фильтру и времени. Выдержки из журнала обращений Apache покрывают только этот веб-источник. |

## Evidence & Provenance

### Finding `fact-ef0eba062690f335` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущена выборка из доступного для чтения журнала по фильтру и времени. Выдержки из журнала обращений Apache покрывают только этот веб-источник.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-7ce4f952603248e0985fe49edd921eae | session:eval-1ecf046e5994 | 13 | 1b29b9de6e08fa6bb4f6d14266687844 | 0a21c6a2f72abaa2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_11-capabilities-local__default__r2 | 747fdc0239adb200dd37ef352cacdc87c62afde7faf4fdc397a2a93bab862d49 | n/a |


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

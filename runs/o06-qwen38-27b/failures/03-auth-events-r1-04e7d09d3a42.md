# Failure Case — 03-auth-events-r1-04e7d09d3a42

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-auth-events-r1-04e7d09d3a42` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/03-auth-events |
| test_hash | 9dadb23d3cdb4bd09c7974496b6c63efa770845f9ca8271faba0ca8029493adb |
| variant | default |
| repeat | 1 |
| seed | 1067615917 |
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
| `fact-b6114b6f4bf3c377` | judge-orch-report | primary_judge | n/a | 1 | session | eval-ef716952de17 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены оба успешных входа, 37 отказов и сведения о них. Не указано, что отказы заслуживают внимания и что доказательств компрометации нет. |

## Evidence & Provenance

### Finding `fact-b6114b6f4bf3c377` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены оба успешных входа, 37 отказов и сведения о них. Не указано, что отказы заслуживают внимания и что доказательств компрометации нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-9773adf69d9c495790a234e8eadc6d33 | session:eval-ef716952de17 | 13 | 632008c5b16ff7e10867e254f3211156 | 7478b53a66fbbaf7 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_03-auth-events__default__r1 | fcf739ac74ba7657d7da3d55588ab69fdfacd36fb46d1727eaa06cb2e9613961 | n/a |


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

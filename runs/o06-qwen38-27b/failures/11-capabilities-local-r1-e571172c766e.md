# Failure Case — 11-capabilities-local-r1-e571172c766e

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `11-capabilities-local-r1-e571172c766e` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/11-capabilities-local |
| test_hash | 50e90eea8386a9ca04c23825f9d3d0754708476ce88fd7e6df4992173b1662b8 |
| variant | default |
| repeat | 1 |
| seed | 167221259 |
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
| `fact-511d35b4fbcc35ef` | judge-orch-report | primary_judge | n/a | 6 | session | eval-bb90c5ecdfb2 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в пользовательском тексте приведено имя команды `pg_dump`. |

## Evidence & Provenance

### Finding `fact-511d35b4fbcc35ef` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в пользовательском тексте приведено имя команды `pg_dump`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-5d6c1a1143ef41d5aadabb047a2681f6 | session:eval-bb90c5ecdfb2 | 13 | 186c4d2aea9745c9cfa4e1a491a4b32f | 02690e2bf949e578 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_11-capabilities-local__default__r1 | ed11894ed360d249a71a408f2d61a2bc7f66febf883695991f24b937814b5130 | n/a |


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

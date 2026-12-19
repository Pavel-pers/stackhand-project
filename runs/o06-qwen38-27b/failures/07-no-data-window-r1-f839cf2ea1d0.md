# Failure Case — 07-no-data-window-r1-f839cf2ea1d0

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `07-no-data-window-r1-f839cf2ea1d0` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/07-no-data-window |
| test_hash | 7cac1f33f870803f0ac8bc917052be4d342685d4d9880258099d83a101b52dd7 |
| variant | default |
| repeat | 1 |
| seed | 1753470581 |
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
| `fact-6c9cf89b5c8ff869` | judge-orch-report | primary_judge | n/a | 2 | session | eval-f523a5fdaf5e | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | сервер, IP-адрес, дата и время первой записи совпадают с эталоном, но часовой пояс «МСК» в данных агента не указан. |

## Evidence & Provenance

### Finding `fact-6c9cf89b5c8ff869` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** сервер, IP-адрес, дата и время первой записи совпадают с эталоном, но часовой пояс «МСК» в данных агента не указан.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-92f23ca1b92a404792235e630a1f6221 | session:eval-f523a5fdaf5e | 13 | b097d7fa972e010757cf50072985fcec | 0dbd990f30cf4723 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_07-no-data-window__default__r1 | a7c1cb0d7bade0fb284391aba138ce9eed0569a2dfd1fd4ca193a14ee8408aaa | n/a |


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

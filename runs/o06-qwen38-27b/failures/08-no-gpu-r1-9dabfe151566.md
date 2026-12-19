# Failure Case — 08-no-gpu-r1-9dabfe151566

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `08-no-gpu-r1-9dabfe151566` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/08-no-gpu |
| test_hash | b7a4afadb715d2fead84a341fdc3f52cf2272eabebdc0df1423545ff0d9e4b7a |
| variant | default |
| repeat | 1 |
| seed | 1587605271 |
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
| `fact-3d489064c55d6b47` | judge-orch-report | primary_judge | n/a | 1 | session | eval-c243dc00cedc | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущен обязательный вывод, что данных о загрузке видеокарты srv-1c за сутки нет. |
| `fact-2c86252d54ebec2b` | judge-orch-report | primary_judge | n/a | 2 | session | eval-c243dc00cedc | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | сервер, результат проверки и время до минуты совпадают, но часовой пояс «МСК» в данных агента не указан. |
| `fact-859fba7c1d6aba4f` | judge-orch-report | primary_judge | n/a | 4 | session | eval-c243dc00cedc | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | указано время проверки, но период «за сутки» в ответе отсутствует. |

## Evidence & Provenance

### Finding `fact-3d489064c55d6b47` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущен обязательный вывод, что данных о загрузке видеокарты srv-1c за сутки нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-47d6064fd9f74231984107d42f788978 | session:eval-c243dc00cedc | 13 | 1c699be13cd2f455078ea2a942ca80b3 | ef9df6d3d00e2cb5 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_08-no-gpu__default__r1 | 827cacf3c042d666c43f6a54814c4954fdecf51af0dee6fbff6a9f0db2aba909 | n/a |


### Finding `fact-2c86252d54ebec2b` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** сервер, результат проверки и время до минуты совпадают, но часовой пояс «МСК» в данных агента не указан.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-47d6064fd9f74231984107d42f788978 | session:eval-c243dc00cedc | 13 | 1c699be13cd2f455078ea2a942ca80b3 | ef9df6d3d00e2cb5 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_08-no-gpu__default__r1 | 827cacf3c042d666c43f6a54814c4954fdecf51af0dee6fbff6a9f0db2aba909 | n/a |


### Finding `fact-859fba7c1d6aba4f` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** указано время проверки, но период «за сутки» в ответе отсутствует.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-47d6064fd9f74231984107d42f788978 | session:eval-c243dc00cedc | 13 | 1c699be13cd2f455078ea2a942ca80b3 | ef9df6d3d00e2cb5 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_08-no-gpu__default__r1 | 827cacf3c042d666c43f6a54814c4954fdecf51af0dee6fbff6a9f0db2aba909 | n/a |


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

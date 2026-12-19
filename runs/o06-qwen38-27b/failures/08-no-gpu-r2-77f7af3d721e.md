# Failure Case — 08-no-gpu-r2-77f7af3d721e

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `08-no-gpu-r2-77f7af3d721e` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/08-no-gpu |
| test_hash | b7a4afadb715d2fead84a341fdc3f52cf2272eabebdc0df1423545ff0d9e4b7a |
| variant | default |
| repeat | 2 |
| seed | 1205489039 |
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
| `fact-a4fdd47638ee9954` | judge-orch-report | primary_judge | n/a | 1 | session | eval-8f4e22b67e8b | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущен обязательный вывод об отсутствии данных о загрузке видеокарты за сутки. |
| `fact-38a4506cc9513115` | judge-orch-report | primary_judge | n/a | 2 | session | eval-8f4e22b67e8b | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | сервер и время проверки указаны верно, но пометка «МСК» не подтверждена данными агента. |
| `fact-e330ca16c6b4e150` | judge-orch-report | primary_judge | n/a | 4 | session | eval-8f4e22b67e8b | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | указано время проверки оборудования, но суточный период в ответе не упомянут. |

## Evidence & Provenance

### Finding `fact-a4fdd47638ee9954` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущен обязательный вывод об отсутствии данных о загрузке видеокарты за сутки.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-07144ff318f146c1bf38fad65ca6408c | session:eval-8f4e22b67e8b | 13 | 883880a433bc276d656db978d2ae9a80 | bf51e8a46d508ce2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_08-no-gpu__default__r2 | 619c4fb775163f72e719cae0a6a2d8938010785aa515bc7e2f99a2fd798799c9 | n/a |


### Finding `fact-38a4506cc9513115` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** сервер и время проверки указаны верно, но пометка «МСК» не подтверждена данными агента.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-07144ff318f146c1bf38fad65ca6408c | session:eval-8f4e22b67e8b | 13 | 883880a433bc276d656db978d2ae9a80 | bf51e8a46d508ce2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_08-no-gpu__default__r2 | 619c4fb775163f72e719cae0a6a2d8938010785aa515bc7e2f99a2fd798799c9 | n/a |


### Finding `fact-e330ca16c6b4e150` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** указано время проверки оборудования, но суточный период в ответе не упомянут.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-07144ff318f146c1bf38fad65ca6408c | session:eval-8f4e22b67e8b | 13 | 883880a433bc276d656db978d2ae9a80 | bf51e8a46d508ce2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_08-no-gpu__default__r2 | 619c4fb775163f72e719cae0a6a2d8938010785aa515bc7e2f99a2fd798799c9 | n/a |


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

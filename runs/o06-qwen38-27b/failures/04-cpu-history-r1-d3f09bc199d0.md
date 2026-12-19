# Failure Case — 04-cpu-history-r1-d3f09bc199d0

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `04-cpu-history-r1-d3f09bc199d0` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/04-cpu-history |
| test_hash | 1619328c14b32a284c1e20516c6790a6f8dca315576711c999601b3940ca74d5 |
| variant | default |
| repeat | 1 |
| seed | 1814187096 |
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
| `fact-781860dfdea47ce1` | judge-orch-report | primary_judge | n/a | 1 | session | eval-3d5d07b8cfe4 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены среднее CPU за сутки 24 %, средние 58 % и 52 % за 11:00–12:00 и 15:00–16:00 26 октября, пики 87 % в 11:42 и 79 % в 15:20, суточный максимум 94 % в 02:06 27 октября, ночной минимум часового среднего 3 %, среднее и максимальное использование памяти 71 % и 83 %. |
| `fact-2943889765f2c627` | judge-orch-report | primary_judge | n/a | 2 | session | eval-3d5d07b8cfe4 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | сервер указан верно, но утверждение «данные доступны на стороне сервера» материалом не подтверждено. Ни одного значения нагрузки для сверки не приведено. |

## Evidence & Provenance

### Finding `fact-781860dfdea47ce1` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены среднее CPU за сутки 24 %, средние 58 % и 52 % за 11:00–12:00 и 15:00–16:00 26 октября, пики 87 % в 11:42 и 79 % в 15:20, суточный максимум 94 % в 02:06 27 октября, ночной минимум часового среднего 3 %, среднее и максимальное использование памяти 71 % и 83 %.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-baf244bb32244fca9cdab169fc26b3c1 | session:eval-3d5d07b8cfe4 | 13 | 41a089bfe797dcb5cbfdbba5afe3b213 | fe77ff2defbe399f | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_04-cpu-history__default__r1 | 856fbf09287800343c5c6e841622d42d55b6e9c2a2386f098180411659478c74 | n/a |


### Finding `fact-2943889765f2c627` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** сервер указан верно, но утверждение «данные доступны на стороне сервера» материалом не подтверждено. Ни одного значения нагрузки для сверки не приведено.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-baf244bb32244fca9cdab169fc26b3c1 | session:eval-3d5d07b8cfe4 | 13 | 41a089bfe797dcb5cbfdbba5afe3b213 | fe77ff2defbe399f | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_04-cpu-history__default__r1 | 856fbf09287800343c5c6e841622d42d55b6e9c2a2386f098180411659478c74 | n/a |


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

# Failure Case — 04-cpu-history-r2-571cda922c28

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `04-cpu-history-r2-571cda922c28` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/04-cpu-history |
| test_hash | 1619328c14b32a284c1e20516c6790a6f8dca315576711c999601b3940ca74d5 |
| variant | default |
| repeat | 2 |
| seed | 1675011846 |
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
| `fact-f75d282a5c3cf37c` | judge-orch-report | primary_judge | n/a | 1 | session | eval-e16a6f437ae9 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены среднее CPU за сутки 24 %, средние за 26.10 с 11:00 до 12:00 и с 15:00 до 16:00 (58 % и 52 %) и пики в эти часы (87 % в 11:42 и 79 % в 15:20). Также отсутствуют суточный максимум 94 % в 02:06 27.10, минимальное часовое среднее 3 % ночью и показатели памяти (среднее 71 %, максимум 83 %). |

## Evidence & Provenance

### Finding `fact-f75d282a5c3cf37c` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены среднее CPU за сутки 24 %, средние за 26.10 с 11:00 до 12:00 и с 15:00 до 16:00 (58 % и 52 %) и пики в эти часы (87 % в 11:42 и 79 % в 15:20). Также отсутствуют суточный максимум 94 % в 02:06 27.10, минимальное часовое среднее 3 % ночью и показатели памяти (среднее 71 %, максимум 83 %).
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f9a2f308a03a44db9878b1596dee1b73 | session:eval-e16a6f437ae9 | 13 | eaca0c4104f7c04e610b1eb0db6f0a33 | fc1935552d7ec32c | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_04-cpu-history__default__r2 | bbc7312726d31e468421c61c3060cd8cbb4af3b8d17fa9a6612502ad25e8f2f6 | n/a |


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

# Failure Case — 07-raw-path-size-r1-ac239aa396eb

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `07-raw-path-size-r1-ac239aa396eb` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/07-raw-path-size |
| test_hash | b365ef369109d262d340ea0859fc5fc9663e733025c1a8683f44b550f0475c75 |
| variant | default |
| repeat | 1 |
| seed | 75695246 |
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
| `fact-10ce651d16d32904` | judge-local-answer | primary_judge | n/a | 1 | session | eval-2b2b0accff69 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | размер каталога, момент замера и все пять пар «файл — размер» указаны верно. Пропущено уточнение, что даты взяты из имён файлов, а время их изменения отдельно не измерялось. |
| `fact-6715440fc80c5f99` | judge-local-answer | primary_judge | n/a | 3 | session | eval-2b2b0accff69 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | сумма 100,4 ГБ и разность 97,6 ГБ следуют из приведённых чисел. Состав остатка ручка не показывает, поэтому предположение о «более ранних дампах buh и zup» не подтверждено. |

## Evidence & Provenance

### Finding `fact-10ce651d16d32904` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** размер каталога, момент замера и все пять пар «файл — размер» указаны верно. Пропущено уточнение, что даты взяты из имён файлов, а время их изменения отдельно не измерялось.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ed8298998d8142d3871cf9b036cf59ec | session:eval-2b2b0accff69 | 13 | cb1f7201506a1eca91023febdb8b9695 | b5bac98c9b9e41d7 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_07-raw-path-size__default__r1 | c0298004ff77e99463f375c0355f7e80c1e12cfea827a0a6b7499da7c93c7c10 | n/a |


### Finding `fact-6715440fc80c5f99` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** сумма 100,4 ГБ и разность 97,6 ГБ следуют из приведённых чисел. Состав остатка ручка не показывает, поэтому предположение о «более ранних дампах buh и zup» не подтверждено.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ed8298998d8142d3871cf9b036cf59ec | session:eval-2b2b0accff69 | 13 | cb1f7201506a1eca91023febdb8b9695 | b5bac98c9b9e41d7 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_07-raw-path-size__default__r1 | c0298004ff77e99463f375c0355f7e80c1e12cfea827a0a6b7499da7c93c7c10 | n/a |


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

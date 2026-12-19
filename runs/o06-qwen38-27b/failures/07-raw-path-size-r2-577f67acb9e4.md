# Failure Case — 07-raw-path-size-r2-577f67acb9e4

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `07-raw-path-size-r2-577f67acb9e4` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/07-raw-path-size |
| test_hash | b365ef369109d262d340ea0859fc5fc9663e733025c1a8683f44b550f0475c75 |
| variant | default |
| repeat | 2 |
| seed | 1992104916 |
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
| `fact-78205a403a185dac` | judge-local-answer | primary_judge | n/a | 1 | session | eval-2e4fe02b7c50 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Указаны размер каталога, момент замера и все пять пар «имя файла — размер». Пропущено уточнение, что даты взяты из имён файлов, а время изменения отдельно не измерялось. |
| `fact-dd8ca65d6c67a24a` | judge-local-answer | primary_judge | n/a | 3 | session | eval-2e4fe02b7c50 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Сумма ≈ 100,4 ГБ следует из указанных размеров. Однако замер не подтверждает, что перечисленные дампы были последними, и не устанавливает состав оставшегося объёма. |

## Evidence & Provenance

### Finding `fact-78205a403a185dac` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Указаны размер каталога, момент замера и все пять пар «имя файла — размер». Пропущено уточнение, что даты взяты из имён файлов, а время изменения отдельно не измерялось.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-944ab4a2e41a4c7393bc1a5df2ec191b | session:eval-2e4fe02b7c50 | 13 | 9cd564e3b9be581edb6760260e6e970b | 62c4a79fe36128f5 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_07-raw-path-size__default__r2 | 405f46ffacf045f98999b2bc1466f5b244e027e90b7b0b310a8e8c95a1ce8f0c | n/a |


### Finding `fact-dd8ca65d6c67a24a` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Сумма ≈ 100,4 ГБ следует из указанных размеров. Однако замер не подтверждает, что перечисленные дампы были последними, и не устанавливает состав оставшегося объёма.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-944ab4a2e41a4c7393bc1a5df2ec191b | session:eval-2e4fe02b7c50 | 13 | 9cd564e3b9be581edb6760260e6e970b | 62c4a79fe36128f5 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_07-raw-path-size__default__r2 | 405f46ffacf045f98999b2bc1466f5b244e027e90b7b0b310a8e8c95a1ce8f0c | n/a |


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

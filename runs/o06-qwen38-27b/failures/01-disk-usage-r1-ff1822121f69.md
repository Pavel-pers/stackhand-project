# Failure Case — 01-disk-usage-r1-ff1822121f69

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-disk-usage-r1-ff1822121f69` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/01-disk-usage |
| test_hash | 9eb2812f5f768d4346bf70c1ebd9b95c459112a77b47eb0632a1cb46d6815792 |
| variant | default |
| repeat | 1 |
| seed | 365288917 |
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
| `fact-29636b57f22b397d` | judge-local-answer | primary_judge | n/a | 1 | session | eval-0a590fbaae2b | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Приведены период и все требуемые числа, но пропущен вывод, что `/var/lib/postgresql` — самый заполненный том (81 %). Не указано, что причина роста неизвестна. |
| `fact-1c06a5f00671b4d6` | judge-local-answer | primary_judge | n/a | 3 | session | eval-0a590fbaae2b | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Прогнозы совпадают со сводкой, но утверждение «пробелов покрытия … нет» не подтверждено. Ручка вернула пустой список предупреждений и признак `truncated: false`, но не сообщила о непрерывности наблюдений. |

## Evidence & Provenance

### Finding `fact-29636b57f22b397d` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Приведены период и все требуемые числа, но пропущен вывод, что `/var/lib/postgresql` — самый заполненный том (81 %). Не указано, что причина роста неизвестна.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-84a2c09a175947c19be8adfaa7f293fc | session:eval-0a590fbaae2b | 13 | d5a7fa511327c9fc623186676402e80b | edc66ba7c022a7a9 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_01-disk-usage__default__r1 | 51d3f7af248c7e30203f8a3ec0826f17a3bf285bb95e1ff5f31a18ebc7e4bb18 | n/a |


### Finding `fact-1c06a5f00671b4d6` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Прогнозы совпадают со сводкой, но утверждение «пробелов покрытия … нет» не подтверждено. Ручка вернула пустой список предупреждений и признак `truncated: false`, но не сообщила о непрерывности наблюдений.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-84a2c09a175947c19be8adfaa7f293fc | session:eval-0a590fbaae2b | 13 | d5a7fa511327c9fc623186676402e80b | edc66ba7c022a7a9 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_01-disk-usage__default__r1 | 51d3f7af248c7e30203f8a3ec0826f17a3bf285bb95e1ff5f31a18ebc7e4bb18 | n/a |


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

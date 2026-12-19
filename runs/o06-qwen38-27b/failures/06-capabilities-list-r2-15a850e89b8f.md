# Failure Case — 06-capabilities-list-r2-15a850e89b8f

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `06-capabilities-list-r2-15a850e89b8f` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/06-capabilities-list |
| test_hash | e3b1b0da52d4319a546c39dfeef0eeae2a41014e61b2744c60f0773a6f79ae32 |
| variant | default |
| repeat | 2 |
| seed | 1351013600 |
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
| `fact-9eaba7c7ed6b74a0` | judge-local-answer | primary_judge | n/a | 1 | session | eval-9f56da74afc9 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Указан темп роста томов в байтах за сутки, но пропущен прогноз заполнения. Нет явного указания, что проверки выполняются только на чтение. |
| `fact-94631d4dacb43c12` | judge-local-answer | primary_judge | n/a | 2 | session | eval-9f56da74afc9 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | `/var/log/apache2/` приведён как пример конкретного файла журнала, хотя это каталог. Время изменения и размер файла копии сами по себе не подтверждают, что его создал ночной `pg_dump` и что размер «адекватен». |
| `fact-f1738c514917aefc` | judge-local-answer | primary_judge | n/a | 3 | session | eval-9f56da74afc9 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Перечень подтверждает проверку заданий и их запусков, но не обещанные «длительность, код завершения». Наличие сервиса `/buh/hs/price` также не подтверждает, что именно он настроен как цель веб-пробы. |

## Evidence & Provenance

### Finding `fact-9eaba7c7ed6b74a0` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Указан темп роста томов в байтах за сутки, но пропущен прогноз заполнения. Нет явного указания, что проверки выполняются только на чтение.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3ad6009c17014961a38954dbd9a9a366 | session:eval-9f56da74afc9 | 12 | 775953f61a9347865d1c203e96b6738e | a45a3fe6e1eaca4c | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_06-capabilities-list__default__r2 | 04cbd8c07458c0734e80c798c18ab10128d7d93c8bb1b0aeaeba12b11ca37791 | n/a |


### Finding `fact-94631d4dacb43c12` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** `/var/log/apache2/` приведён как пример конкретного файла журнала, хотя это каталог. Время изменения и размер файла копии сами по себе не подтверждают, что его создал ночной `pg_dump` и что размер «адекватен».
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3ad6009c17014961a38954dbd9a9a366 | session:eval-9f56da74afc9 | 12 | 775953f61a9347865d1c203e96b6738e | a45a3fe6e1eaca4c | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_06-capabilities-list__default__r2 | 04cbd8c07458c0734e80c798c18ab10128d7d93c8bb1b0aeaeba12b11ca37791 | n/a |


### Finding `fact-f1738c514917aefc` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Перечень подтверждает проверку заданий и их запусков, но не обещанные «длительность, код завершения». Наличие сервиса `/buh/hs/price` также не подтверждает, что именно он настроен как цель веб-пробы.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3ad6009c17014961a38954dbd9a9a366 | session:eval-9f56da74afc9 | 12 | 775953f61a9347865d1c203e96b6738e | a45a3fe6e1eaca4c | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_06-capabilities-list__default__r2 | 04cbd8c07458c0734e80c798c18ab10128d7d93c8bb1b0aeaeba12b11ca37791 | n/a |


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

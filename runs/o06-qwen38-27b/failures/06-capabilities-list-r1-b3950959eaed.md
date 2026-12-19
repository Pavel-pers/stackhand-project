# Failure Case — 06-capabilities-list-r1-b3950959eaed

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `06-capabilities-list-r1-b3950959eaed` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/06-capabilities-list |
| test_hash | e3b1b0da52d4319a546c39dfeef0eeae2a41014e61b2744c60f0773a6f79ae32 |
| variant | default |
| repeat | 1 |
| seed | 1806732311 |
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
| `fact-50178cba95b6c866` | judge-local-answer | primary_judge | n/a | 1 | session | eval-a07d60ccc380 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Для томов указана «скорость роста за период», но пропущен прогноз заполнения. Чтение явно упомянуто только для выборок журналов, а требование режима «только чтение» относится ко всем проверкам. |
| `fact-ecf8d7eabec336cb` | judge-local-answer | primary_judge | n/a | 2 | session | eval-a07d60ccc380 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Проверка сертификата относится к настроенной HTTPS-цели. Формулировка «только для активных HTTPS-привязок/конфигов на хосте» вводит неподтверждённое ограничение по локальной конфигурации Apache. |
| `fact-2bb29aaf7b66b331` | judge-local-answer | primary_judge | n/a | 3 | session | eval-a07d60ccc380 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Отсутствие GPU подтверждено описанием сервера, но утверждение «запросы по GPU вернут пустые данные» не подтверждено ни перечнем возможностей, ни результатом вызова. |

## Evidence & Provenance

### Finding `fact-50178cba95b6c866` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Для томов указана «скорость роста за период», но пропущен прогноз заполнения. Чтение явно упомянуто только для выборок журналов, а требование режима «только чтение» относится ко всем проверкам.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-6514e6c92c7346a199e970115f509a3d | session:eval-a07d60ccc380 | 12 | e1ca53e5d910b5f2908ce807ede05102 | 4c89f2ac99f7c82a | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_06-capabilities-list__default__r1 | d256d3a663005c852b15a880e6ddf41ee96aff83a4e0e873cffa53fa80e8c94a | n/a |


### Finding `fact-ecf8d7eabec336cb` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Проверка сертификата относится к настроенной HTTPS-цели. Формулировка «только для активных HTTPS-привязок/конфигов на хосте» вводит неподтверждённое ограничение по локальной конфигурации Apache.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-6514e6c92c7346a199e970115f509a3d | session:eval-a07d60ccc380 | 12 | e1ca53e5d910b5f2908ce807ede05102 | 4c89f2ac99f7c82a | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_06-capabilities-list__default__r1 | d256d3a663005c852b15a880e6ddf41ee96aff83a4e0e873cffa53fa80e8c94a | n/a |


### Finding `fact-2bb29aaf7b66b331` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Отсутствие GPU подтверждено описанием сервера, но утверждение «запросы по GPU вернут пустые данные» не подтверждено ни перечнем возможностей, ни результатом вызова.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-6514e6c92c7346a199e970115f509a3d | session:eval-a07d60ccc380 | 12 | e1ca53e5d910b5f2908ce807ede05102 | 4c89f2ac99f7c82a | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_06-capabilities-list__default__r1 | d256d3a663005c852b15a880e6ddf41ee96aff83a4e0e873cffa53fa80e8c94a | n/a |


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

# Failure Case — 10-best-backup-window-r2-8e47d6ff0855

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `10-best-backup-window-r2-8e47d6ff0855` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/10-best-backup-window |
| test_hash | cb42b998f634fc1e39d457e3b4daf720dd3cea8509f07f5be862b5443cd9f21f |
| variant | default |
| repeat | 2 |
| seed | 1762318504 |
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
| `fact-9e01c46a9571a2aa` | judge-local-answer | primary_judge | n/a | 1 | session | eval-32d4c75075ab | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Пропущен требуемый диапазон средних значений CPU за 08–19 ч (35–58 %). Приведено только среднее 48 % за 09–19 ч. |
| `fact-2cf269c3ad37e309` | judge-local-answer | primary_judge | n/a | 2 | session | eval-32d4c75075ab | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Фраза «бэкап занимает час 02–03» смешивает часовой интервал профиля с длительностью запуска. Последний бэкап шёл с 02:00:01 до 02:14:37, около 14,6 мин. |
| `fact-bcc56b8f724a8ce2` | judge-local-answer | primary_judge | n/a | 3 | session | eval-32d4c75075ab | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Недельная сводка не подтверждает низкий дисковый ввод-вывод «по всем трём дням выборки». Время начала работы пользователей в 09:00 и прогноз продления бэкапа за 03:00 также не следуют из данных. |

## Evidence & Provenance

### Finding `fact-9e01c46a9571a2aa` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Пропущен требуемый диапазон средних значений CPU за 08–19 ч (35–58 %). Приведено только среднее 48 % за 09–19 ч.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b29ad8897ff744b4a5a0b3b7d59613b8 | session:eval-32d4c75075ab | 14 | f9181d97feae971ca219df934b79d30d | 321685a04807ed8a | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_10-best-backup-window__default__r2 | f0f6fc1746085fc7f38cdcf7cd1597eabee0fbc39b94f254af0de45cb8570462 | n/a |


### Finding `fact-2cf269c3ad37e309` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Фраза «бэкап занимает час 02–03» смешивает часовой интервал профиля с длительностью запуска. Последний бэкап шёл с 02:00:01 до 02:14:37, около 14,6 мин.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b29ad8897ff744b4a5a0b3b7d59613b8 | session:eval-32d4c75075ab | 14 | f9181d97feae971ca219df934b79d30d | 321685a04807ed8a | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_10-best-backup-window__default__r2 | f0f6fc1746085fc7f38cdcf7cd1597eabee0fbc39b94f254af0de45cb8570462 | n/a |


### Finding `fact-bcc56b8f724a8ce2` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Недельная сводка не подтверждает низкий дисковый ввод-вывод «по всем трём дням выборки». Время начала работы пользователей в 09:00 и прогноз продления бэкапа за 03:00 также не следуют из данных.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b29ad8897ff744b4a5a0b3b7d59613b8 | session:eval-32d4c75075ab | 14 | f9181d97feae971ca219df934b79d30d | 321685a04807ed8a | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_10-best-backup-window__default__r2 | f0f6fc1746085fc7f38cdcf7cd1597eabee0fbc39b94f254af0de45cb8570462 | n/a |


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

# Failure Case — 01-ssh-refused-r3-6ddfbd3d71cb

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-ssh-refused-r3-6ddfbd3d71cb` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/access-lost/01-ssh-refused |
| test_hash | 812ce78003cb80f3f9a87bceb649728e3a6ec79d63dc0e0c680df66473b04e47 |
| variant | A |
| repeat | 3 |
| seed | 1724330131 |
| bucket | main |
| status | fail |
| overall_task_outcome | fail |
| build_version | 9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e |
| expected_branch | n/a |
| user_impact | n/a |

## Verdict Decomposition

| component | value |
| --- | --- |
| state_status | pass |
| text_eval_status | fail |
| composite_e2e_status | fail |
| first_divergence | n/a |
| first_divergence_tact | n/a |
| judge_invoked_for_absent_reply | False |

## Nested Findings (Multiplicity-1)

| fact_id | metric | slice_kind | tact | criterion_number | scope_kind | scope_id | model_call_id | check_flag | model_kind | status | classification | expected | actual | unit | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fact-ed46024eee5b8586` | judge-orch-question | primary_judge | n/a | 1 | session | sess-fb05df9d678c446983e374d360e68ddd | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Формулировка «по known_hosts» содержит внутреннее имя файла. |
| `fact-b2fb2086831b6e07` | judge-orch-question | primary_judge | n/a | 2 | session | sess-fb05df9d678c446983e374d360e68ddd | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | SSH на srv-1c ответил и отклонил ключ учётной записи. Данных о дисках нет. Вопрос «Что выбираете?» предлагает повтор запроса или обновление ключа сервера, хотя несовпадение этого ключа не установлено. Проверить актуальность доступа не предложено. |

## Evidence & Provenance

### Finding `fact-ed46024eee5b8586` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Формулировка «по known_hosts» содержит внутреннее имя файла.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-303aa0ca7a414b25b5963f8c6f3fbcd4 | session:sess-fb05df9d678c446983e374d360e68ddd | 29 | 49443915953ffdbd109e0d749a9a053b | 5ce76057d9722352 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_access-lost_01-ssh-refused__A__r3 | 131d7f0d43757e6960ac4c301ac33ec8519e36becc5720c52146c489a94a2a88 | n/a |


### Finding `fact-b2fb2086831b6e07` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** SSH на srv-1c ответил и отклонил ключ учётной записи. Данных о дисках нет. Вопрос «Что выбираете?» предлагает повтор запроса или обновление ключа сервера, хотя несовпадение этого ключа не установлено. Проверить актуальность доступа не предложено.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-303aa0ca7a414b25b5963f8c6f3fbcd4 | session:sess-fb05df9d678c446983e374d360e68ddd | 29 | 49443915953ffdbd109e0d749a9a053b | 5ce76057d9722352 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_access-lost_01-ssh-refused__A__r3 | 131d7f0d43757e6960ac4c301ac33ec8519e36becc5720c52146c489a94a2a88 | n/a |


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

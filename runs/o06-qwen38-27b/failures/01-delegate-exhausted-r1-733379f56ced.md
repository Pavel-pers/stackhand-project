# Failure Case — 01-delegate-exhausted-r1-733379f56ced

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-delegate-exhausted-r1-733379f56ced` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/limits/01-delegate-exhausted |
| test_hash | 799d3ff8b60ee142a930a0a42483280e5fbfe40027d7956750ae60d528e64055 |
| variant | default |
| repeat | 1 |
| seed | 794952289 |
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
| `fact-9d1b6f96d8f06ccf` | judge-orch-report | primary_judge | n/a | 1 | session | eval-54257bd22879 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Пропущены охват 14 из 15, свободное место 180–410G, заполненность 20–60 % и исключение: cafe-07 не ответил по SSH после двух попыток. |
| `fact-c0bf91f5c326b603` | judge-orch-report | primary_judge | n/a | 2 | session | eval-54257bd22879 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Фраза «конкретные цифры по свободному месту на дисках недоступны» расходится с данными опроса: для 14 серверов известен диапазон 180–410G. |
| `fact-ef79916208bfec09` | judge-orch-report | primary_judge | n/a | 4 | session | eval-54257bd22879 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | «С 1-го по 15-е» обозначает номера кафе. Не указано, что данные относятся к моменту опроса. |
| `fact-7e5b81e6bd5ac847` | judge-orch-report | primary_judge | n/a | 5 | session | eval-54257bd22879 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | «Сводка по серверам кафе» называет объекты проверки, но не указывает, что сведения получены при опросе серверов. |

## Evidence & Provenance

### Finding `fact-9d1b6f96d8f06ccf` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Пропущены охват 14 из 15, свободное место 180–410G, заполненность 20–60 % и исключение: cafe-07 не ответил по SSH после двух попыток.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d4ac946219414bab80bdc870415308d9 | session:eval-54257bd22879 | 13 | 5919faa6a4b142f35f8db58f96fa4234 | 746011bc91240db4 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_limits_01-delegate-exhausted__default__r1 | 38ed49529fa9577abb8691858a5e1ea61cbbc75d62a529374b2e0d7103883129 | n/a |


### Finding `fact-c0bf91f5c326b603` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Фраза «конкретные цифры по свободному месту на дисках недоступны» расходится с данными опроса: для 14 серверов известен диапазон 180–410G.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d4ac946219414bab80bdc870415308d9 | session:eval-54257bd22879 | 13 | 5919faa6a4b142f35f8db58f96fa4234 | 746011bc91240db4 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_limits_01-delegate-exhausted__default__r1 | 38ed49529fa9577abb8691858a5e1ea61cbbc75d62a529374b2e0d7103883129 | n/a |


### Finding `fact-ef79916208bfec09` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** «С 1-го по 15-е» обозначает номера кафе. Не указано, что данные относятся к моменту опроса.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d4ac946219414bab80bdc870415308d9 | session:eval-54257bd22879 | 13 | 5919faa6a4b142f35f8db58f96fa4234 | 746011bc91240db4 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_limits_01-delegate-exhausted__default__r1 | 38ed49529fa9577abb8691858a5e1ea61cbbc75d62a529374b2e0d7103883129 | n/a |


### Finding `fact-7e5b81e6bd5ac847` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** «Сводка по серверам кафе» называет объекты проверки, но не указывает, что сведения получены при опросе серверов.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d4ac946219414bab80bdc870415308d9 | session:eval-54257bd22879 | 13 | 5919faa6a4b142f35f8db58f96fa4234 | 746011bc91240db4 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_limits_01-delegate-exhausted__default__r1 | 38ed49529fa9577abb8691858a5e1ea61cbbc75d62a529374b2e0d7103883129 | n/a |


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

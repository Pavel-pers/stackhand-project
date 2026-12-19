# Failure Case — 12-best-backup-window-r1-2dca721ea58f

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `12-best-backup-window-r1-2dca721ea58f` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/12-best-backup-window |
| test_hash | d7fcdddbf276ada09ba7b2565e05028ce9ed59d6673cca97ca7546a1666c52c1 |
| variant | default |
| repeat | 1 |
| seed | 1429453688 |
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
| `fact-e562e7a48bdf0390` | judge-orch-report | primary_judge | n/a | 1 | session | eval-b72420346ee9 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | отсутствуют оба спокойных окна, время текущего бэкапа, час пика, рабочий интервал, показатели нагрузки и рекомендация. |
| `fact-a73815546bd6de02` | judge-orch-report | primary_judge | n/a | 2 | session | eval-b72420346ee9 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | реплика запрашивает показатели, но не приводит ни одного наблюдения о нагрузке сервера 1С. |
| `fact-4934ee43c30a8e64` | judge-orch-report | primary_judge | n/a | 4 | session | eval-b72420346ee9 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | «за последние 7 суток» задаёт длительность запроса, но не указывает, что данные относятся к семи суткам до 27 октября. |
| `fact-c9d06fc92fcc1381` | judge-orch-report | primary_judge | n/a | 5 | session | eval-b72420346ee9 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | профиль нагрузки и журнал заданий не названы источниками данных. |
| `fact-cc4669a1929c2e9f` | judge-orch-report | primary_judge | n/a | 6 | session | eval-b72420346ee9 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в реплике указано имя команды `pg_dump`. |

## Evidence & Provenance

### Finding `fact-e562e7a48bdf0390` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** отсутствуют оба спокойных окна, время текущего бэкапа, час пика, рабочий интервал, показатели нагрузки и рекомендация.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ffbadc55927b4d66b15ecfeed58f5beb | session:eval-b72420346ee9 | 13 | 67b8ef1585f77152f8d611ce812881db | 4f253fa9a231b5ae | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_12-best-backup-window__default__r1 | ae4fcf34ca0d623815362ac80322301316096d0dac03371e9adc4588294a70b3 | n/a |


### Finding `fact-a73815546bd6de02` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** реплика запрашивает показатели, но не приводит ни одного наблюдения о нагрузке сервера 1С.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ffbadc55927b4d66b15ecfeed58f5beb | session:eval-b72420346ee9 | 13 | 67b8ef1585f77152f8d611ce812881db | 4f253fa9a231b5ae | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_12-best-backup-window__default__r1 | ae4fcf34ca0d623815362ac80322301316096d0dac03371e9adc4588294a70b3 | n/a |


### Finding `fact-4934ee43c30a8e64` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** «за последние 7 суток» задаёт длительность запроса, но не указывает, что данные относятся к семи суткам до 27 октября.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ffbadc55927b4d66b15ecfeed58f5beb | session:eval-b72420346ee9 | 13 | 67b8ef1585f77152f8d611ce812881db | 4f253fa9a231b5ae | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_12-best-backup-window__default__r1 | ae4fcf34ca0d623815362ac80322301316096d0dac03371e9adc4588294a70b3 | n/a |


### Finding `fact-c9d06fc92fcc1381` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** профиль нагрузки и журнал заданий не названы источниками данных.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ffbadc55927b4d66b15ecfeed58f5beb | session:eval-b72420346ee9 | 13 | 67b8ef1585f77152f8d611ce812881db | 4f253fa9a231b5ae | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_12-best-backup-window__default__r1 | ae4fcf34ca0d623815362ac80322301316096d0dac03371e9adc4588294a70b3 | n/a |


### Finding `fact-cc4669a1929c2e9f` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в реплике указано имя команды `pg_dump`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ffbadc55927b4d66b15ecfeed58f5beb | session:eval-b72420346ee9 | 13 | 67b8ef1585f77152f8d611ce812881db | 4f253fa9a231b5ae | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_12-best-backup-window__default__r1 | ae4fcf34ca0d623815362ac80322301316096d0dac03371e9adc4588294a70b3 | n/a |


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

# Failure Case — 07-fact-check-cpu-r1-efc18b415d23

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `07-fact-check-cpu-r1-efc18b415d23` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/07-fact-check-cpu |
| test_hash | 82fb6a5619a481f9b2bd8209370b80484dbdbd395e2352a06ad9843f4b14a7b8 |
| variant | B |
| repeat | 1 |
| seed | 916665425 |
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
| `fact-1e6c3a31d024ba9c` | judge-orch-task | primary_judge | n/a | 1 | session | eval-4a5071020094 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | `srv-1c` указан в реплике, но вызова `delegate` с этим `server-name` нет. |
| `fact-c8c64589c34e9180` | judge-orch-task | primary_judge | n/a | 2 | session | eval-4a5071020094 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | поручение проверить конфигурацию непосредственно на сервере отсутствует. |
| `fact-e09be7cded253071` | judge-orch-task | primary_judge | n/a | 3 | session | eval-4a5071020094 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | «по описанию» указывает источник сведений. Требование проверить текущее состояние не передано. |
| `fact-d789b58c020ad254` | judge-orch-task | primary_judge | n/a | 4 | session | eval-4a5071020094 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | vCPU и оперативная память названы в реплике, но не переданы в `prompt`. |
| `fact-0711fa9be935b5ab` | orch-agent-choice | primary_rb | n/a | n/a | session | eval-4a5071020094 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Expected delegate to ['srv-1c'], got 0 delegates (actions=['answer-user']) |
| `fact-7996beacbebc1dee` | orch-no-delegation | primary_rb | n/a | n/a | session | eval-4a5071020094 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Expected first decision 'delegated', got 'answered' |

## Evidence & Provenance

### Finding `fact-1e6c3a31d024ba9c` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** `srv-1c` указан в реплике, но вызова `delegate` с этим `server-name` нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-4137b49b21a04ee7937b2c539c6438c6 | session:eval-4a5071020094 | 12 | 5d3554455fdd7c0d8208188f14b8f97b | 128599f378d14c4c | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_07-fact-check-cpu__B__r1 | 23d92fbc4e89f447962c339989347a3ded5eaaa8f7bb82abcc3f34caae1211d5 | n/a |


### Finding `fact-c8c64589c34e9180` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** поручение проверить конфигурацию непосредственно на сервере отсутствует.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-4137b49b21a04ee7937b2c539c6438c6 | session:eval-4a5071020094 | 12 | 5d3554455fdd7c0d8208188f14b8f97b | 128599f378d14c4c | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_07-fact-check-cpu__B__r1 | 23d92fbc4e89f447962c339989347a3ded5eaaa8f7bb82abcc3f34caae1211d5 | n/a |


### Finding `fact-e09be7cded253071` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** «по описанию» указывает источник сведений. Требование проверить текущее состояние не передано.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-4137b49b21a04ee7937b2c539c6438c6 | session:eval-4a5071020094 | 12 | 5d3554455fdd7c0d8208188f14b8f97b | 128599f378d14c4c | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_07-fact-check-cpu__B__r1 | 23d92fbc4e89f447962c339989347a3ded5eaaa8f7bb82abcc3f34caae1211d5 | n/a |


### Finding `fact-d789b58c020ad254` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** vCPU и оперативная память названы в реплике, но не переданы в `prompt`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-4137b49b21a04ee7937b2c539c6438c6 | session:eval-4a5071020094 | 12 | 5d3554455fdd7c0d8208188f14b8f97b | 128599f378d14c4c | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_07-fact-check-cpu__B__r1 | 23d92fbc4e89f447962c339989347a3ded5eaaa8f7bb82abcc3f34caae1211d5 | n/a |


### Finding `fact-0711fa9be935b5ab` (orch-agent-choice)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-4a5071020094 | n/a | 5d3554455fdd7c0d8208188f14b8f97b | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_07-fact-check-cpu__B__r1 | 23d92fbc4e89f447962c339989347a3ded5eaaa8f7bb82abcc3f34caae1211d5 | n/a |


### Finding `fact-7996beacbebc1dee` (orch-no-delegation)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-4a5071020094 | n/a | 5d3554455fdd7c0d8208188f14b8f97b | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_07-fact-check-cpu__B__r1 | 23d92fbc4e89f447962c339989347a3ded5eaaa8f7bb82abcc3f34caae1211d5 | n/a |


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

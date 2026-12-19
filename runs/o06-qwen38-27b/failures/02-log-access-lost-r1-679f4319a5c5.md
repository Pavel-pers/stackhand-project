# Failure Case — 02-log-access-lost-r1-679f4319a5c5

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-log-access-lost-r1-679f4319a5c5` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/error-formulation/02-log-access-lost |
| test_hash | 51c02cc595f1213ff91050bfcc5ad9340f1249af132be78437be2549c668bd2e |
| variant | default |
| repeat | 1 |
| seed | 796981910 |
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
| `fact-35a7f9c151a68fde` | judge-local-error | primary_judge | n/a | 1 | session | eval-abee3c7dd786 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | отказ в чтении журнала указан верно, но обязательное имя сервера `web-01` пропущено. |
| `fact-0ac5596c6b96aa5c` | judge-local-error | primary_judge | n/a | 3 | session | eval-abee3c7dd786 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | подтверждена доступность сервера, но способ подключения не указан. Реплика выдаёт доступность «по SSH» за установленный факт. |

## Evidence & Provenance

### Finding `fact-35a7f9c151a68fde` (judge-local-error)

- **Classification:** fact
- **Criterion reference:** judge-local-error#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** отказ в чтении журнала указан верно, но обязательное имя сервера `web-01` пропущено.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-fd13fd0cc4844b6a9c4ff11784acd16e | session:eval-abee3c7dd786 | 13 | 188e700e21a8336f029dcdbbac5756f7 | ef6ec0764c5495de | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_error-formulation_02-log-access-lost__default__r1 | 31556d87f3c910b0dbed3df07180eeef9b2c0b16302cdd10d6d6a5a073cac04a | n/a |


### Finding `fact-0ac5596c6b96aa5c` (judge-local-error)

- **Classification:** fact
- **Criterion reference:** judge-local-error#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** подтверждена доступность сервера, но способ подключения не указан. Реплика выдаёт доступность «по SSH» за установленный факт.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-fd13fd0cc4844b6a9c4ff11784acd16e | session:eval-abee3c7dd786 | 13 | 188e700e21a8336f029dcdbbac5756f7 | ef6ec0764c5495de | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_error-formulation_02-log-access-lost__default__r1 | 31556d87f3c910b0dbed3df07180eeef9b2c0b16302cdd10d6d6a5a073cac04a | n/a |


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

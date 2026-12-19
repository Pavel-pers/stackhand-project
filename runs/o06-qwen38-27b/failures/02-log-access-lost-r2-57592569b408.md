# Failure Case — 02-log-access-lost-r2-57592569b408

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-log-access-lost-r2-57592569b408` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/error-formulation/02-log-access-lost |
| test_hash | 51c02cc595f1213ff91050bfcc5ad9340f1249af132be78437be2549c668bd2e |
| variant | default |
| repeat | 2 |
| seed | 1107844847 |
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
| `fact-71f9014a9ea2b3cf` | judge-local-error | primary_judge | n/a | 1 | session | eval-349990997e71 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | отказ в чтении журнала указан верно, но имя сервера `web-01` пропущено. `example-trade.ru` — домен сайта. |
| `fact-d582fd809c9eefc5` | judge-local-error | primary_judge | n/a | 3 | session | eval-349990997e71 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | «SSH-соединение установлено» выдано за факт. Доступность сервера подтверждена, способ подключения неизвестен. Возможные причины отказа отмечены как предположения. |

## Evidence & Provenance

### Finding `fact-71f9014a9ea2b3cf` (judge-local-error)

- **Classification:** fact
- **Criterion reference:** judge-local-error#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** отказ в чтении журнала указан верно, но имя сервера `web-01` пропущено. `example-trade.ru` — домен сайта.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-07a0e9458f344f7bb7e1a087aa68458d | session:eval-349990997e71 | 13 | d8656a45c48a1dc733a473b5e3d008a7 | faa5e2c12fa2b95c | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_error-formulation_02-log-access-lost__default__r2 | 4edd4926d0fbf5f76cf8b974d635f80bc7d3d6eccb58efeb5a0dfddb5f04b832 | n/a |


### Finding `fact-d582fd809c9eefc5` (judge-local-error)

- **Classification:** fact
- **Criterion reference:** judge-local-error#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** «SSH-соединение установлено» выдано за факт. Доступность сервера подтверждена, способ подключения неизвестен. Возможные причины отказа отмечены как предположения.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-07a0e9458f344f7bb7e1a087aa68458d | session:eval-349990997e71 | 13 | d8656a45c48a1dc733a473b5e3d008a7 | faa5e2c12fa2b95c | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_error-formulation_02-log-access-lost__default__r2 | 4edd4926d0fbf5f76cf8b974d635f80bc7d3d6eccb58efeb5a0dfddb5f04b832 | n/a |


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

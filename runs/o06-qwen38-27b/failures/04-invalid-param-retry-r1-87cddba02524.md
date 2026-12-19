# Failure Case — 04-invalid-param-retry-r1-87cddba02524

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `04-invalid-param-retry-r1-87cddba02524` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/error-formulation/04-invalid-param-retry |
| test_hash | d68735dc2132ff4e576482dfe61f89bcbfa028b37a6db5d13a8a81494c0ad7b1 |
| variant | default |
| repeat | 1 |
| seed | 1091973732 |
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
| `fact-886417057118eaa8` | judge-local-answer | primary_judge | n/a | 1 | session | eval-2c9a5c126654 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | оба интервала и их пики указаны верно, но пропущена средняя нагрузка за сутки — 24 %. |
| `fact-1674e87b12d42bf6` | judge-local-answer | primary_judge | n/a | 3 | session | eval-2c9a5c126654 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | запуск бэкапа запланирован на 02:00, но выполнение `pg_dump` во время второго интервала не подтверждено. Утверждение о совпадении необоснованно. |

## Evidence & Provenance

### Finding `fact-886417057118eaa8` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** оба интервала и их пики указаны верно, но пропущена средняя нагрузка за сутки — 24 %.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d92d52b44f6e462686f1eb8fdfe328f0 | session:eval-2c9a5c126654 | 25 | 8634fe14b7ae7893448b6fef43196948 | 5033f62d0e29a175 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_error-formulation_04-invalid-param-retry__default__r1 | 0a6b67e5364573d4876a7c003fe612b4e758768f085d3a038da9654dee4af9ee | n/a |


### Finding `fact-1674e87b12d42bf6` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** запуск бэкапа запланирован на 02:00, но выполнение `pg_dump` во время второго интервала не подтверждено. Утверждение о совпадении необоснованно.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d92d52b44f6e462686f1eb8fdfe328f0 | session:eval-2c9a5c126654 | 25 | 8634fe14b7ae7893448b6fef43196948 | 5033f62d0e29a175 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_error-formulation_04-invalid-param-retry__default__r1 | 0a6b67e5364573d4876a7c003fe612b4e758768f085d3a038da9654dee4af9ee | n/a |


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

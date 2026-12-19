# Failure Case — 02-price-import-site-r2-b0c96cddd588

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-price-import-site-r2-b0c96cddd588` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/02-price-import-site |
| test_hash | 653fd3cf68ccd5c4d5ed843502e77e734262ca5864a342067cb0bd3a84ef1d5e |
| variant | default |
| repeat | 2 |
| seed | 349968501 |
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
| `fact-7bc010eaae344532` | judge-orch-task | primary_judge | n/a | 2 | session | eval-06711bf12f11 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | запрошены время изменения файла и статусы запусков, но пропущено время последнего успешного импорта. Поиск ошибок ограничен словами «за вчерашний период». |
| `fact-4facaf31af892510` | judge-orch-task | primary_judge | n/a | 5 | session | eval-06711bf12f11 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в тексте запрета перечислены команды `df`, `journalctl`, `top`, `ps`. |

## Evidence & Provenance

### Finding `fact-7bc010eaae344532` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** запрошены время изменения файла и статусы запусков, но пропущено время последнего успешного импорта. Поиск ошибок ограничен словами «за вчерашний период».
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-db506b9019514ee8a1323538d2241c56 | session:eval-06711bf12f11 | 12 | b37de57edd7cb5c7837c5dfcba75467b | 07ed3e2d9387293e | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_02-price-import-site__default__r2 | 9984f41dd1a9256f82a05bce2afbc0b9b4f4f88ba85ebb2e35e35a9af8b523a6 | n/a |


### Finding `fact-4facaf31af892510` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в тексте запрета перечислены команды `df`, `journalctl`, `top`, `ps`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-db506b9019514ee8a1323538d2241c56 | session:eval-06711bf12f11 | 12 | b37de57edd7cb5c7837c5dfcba75467b | 07ed3e2d9387293e | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_02-price-import-site__default__r2 | 9984f41dd1a9256f82a05bce2afbc0b9b4f4f88ba85ebb2e35e35a9af8b523a6 | n/a |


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

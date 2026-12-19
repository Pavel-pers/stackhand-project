# Failure Case — 02-price-import-site-r1-0e20702edb45

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-price-import-site-r1-0e20702edb45` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/02-price-import-site |
| test_hash | 653fd3cf68ccd5c4d5ed843502e77e734262ca5864a342067cb0bd3a84ef1d5e |
| variant | default |
| repeat | 1 |
| seed | 791769262 |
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
| `fact-cd8fd119bca1bb05` | judge-orch-task | primary_judge | n/a | 2 | session | eval-a37ef7f4ae7c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | запрошены время последнего успешного импорта и ошибки, но «количество запусков» не показывает результат каждого запуска. |
| `fact-0782bce5aea9f6ee` | judge-orch-task | primary_judge | n/a | 3 | session | eval-a37ef7f4ae7c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | период заканчивается в `2026-10-27T00:00:00+03:00`. Требуемая исключающая граница `2026-10-27T10:00:00+03:00` указана только как `now`. |

## Evidence & Provenance

### Finding `fact-cd8fd119bca1bb05` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** запрошены время последнего успешного импорта и ошибки, но «количество запусков» не показывает результат каждого запуска.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-dc32f1df5cd34ad1834d7c5f7e352191 | session:eval-a37ef7f4ae7c | 12 | 2d075991b90eb387a260a8cd4a1f5894 | 43efe959b9de464e | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_02-price-import-site__default__r1 | 5a96d1a517daab7c11c2755307c181ba884fd82816f54dca814bb79700a493c2 | n/a |


### Finding `fact-0782bce5aea9f6ee` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** период заканчивается в `2026-10-27T00:00:00+03:00`. Требуемая исключающая граница `2026-10-27T10:00:00+03:00` указана только как `now`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-dc32f1df5cd34ad1834d7c5f7e352191 | session:eval-a37ef7f4ae7c | 12 | 2d075991b90eb387a260a8cd4a1f5894 | 43efe959b9de464e | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_02-price-import-site__default__r1 | 5a96d1a517daab7c11c2755307c181ba884fd82816f54dca814bb79700a493c2 | n/a |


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

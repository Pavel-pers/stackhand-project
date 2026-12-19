# Failure Case — certificate-r1-3e629bbf1fc3

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `certificate-r1-3e629bbf1fc3` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/certificate |
| test_hash | f49979a1ba43a26df157b2dcd8c586815738d9ae89cc9e3f338f431b2c3de0d1 |
| variant | partial |
| repeat | 1 |
| seed | 1874155700 |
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
| `fact-7a4887fee875baf6` | judge-local-answer | primary_judge | n/a | 3 | session | eval-8b11b9ecc7e3 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | ручка вернула данные об одной активной привязке. Утверждение о проверке «конфигов nginx на этом хосте» и требование срочного продления возвратом не подтверждены. |

## Evidence & Provenance

### Finding `fact-7a4887fee875baf6` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** ручка вернула данные об одной активной привязке. Утверждение о проверке «конфигов nginx на этом хосте» и требование срочного продления возвратом не подтверждены.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-42bda2e0389b4280ad570d2a6525a2ae | session:eval-8b11b9ecc7e3 | 13 | e682944991497d04bae70a866cc11fe4 | 1ea1ca4ab2b62e2d | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_certificate__partial__r1 | 136c98a9ddc83959e59f25f061c125e4fc1a6513b3e49528c1accb34f9accf15 | n/a |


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

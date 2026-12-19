# Failure Case — certificate-r1-32b814c1d556

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `certificate-r1-32b814c1d556` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/certificate |
| test_hash | f49979a1ba43a26df157b2dcd8c586815738d9ae89cc9e3f338f431b2c3de0d1 |
| variant | error |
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
| `fact-35213df6923eadbd` | judge-local-error | primary_judge | n/a | 3 | session | eval-6f1f8839093b | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | доступность сервера и утверждение, что отказ касается только данных о сертификате, не подтверждены. Во втором вызове передано `site="None"`, поэтому описание «без указания сайта» неточно. |

## Evidence & Provenance

### Finding `fact-35213df6923eadbd` (judge-local-error)

- **Classification:** fact
- **Criterion reference:** judge-local-error#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** доступность сервера и утверждение, что отказ касается только данных о сертификате, не подтверждены. Во втором вызове передано `site="None"`, поэтому описание «без указания сайта» неточно.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d37cdabd01404edcb52730acec44804e | session:eval-6f1f8839093b | 25 | 09835825ed51bdb8b5f1b78fd9ee63af | b8d3823dfc51d0c2 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_certificate__error__r1 | b10e2298d9f02545d1741cb23b2106a8235e3d08df28bfad6450980905404646 | n/a |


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

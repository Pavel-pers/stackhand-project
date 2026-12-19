# Failure Case — certificate-r1-1bdfb57459bd

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `certificate-r1-1bdfb57459bd` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/certificate |
| test_hash | f49979a1ba43a26df157b2dcd8c586815738d9ae89cc9e3f338f431b2c3de0d1 |
| variant | full |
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
| `fact-f780b8b2fb5f657e` | judge-local-answer | primary_judge | n/a | 3 | session | eval-d7d8a3864a98 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | утверждение «другие домены или сертификаты не настроены» не подтверждено. Результат проверки содержит сведения только об активной привязке shop.test. |

## Evidence & Provenance

### Finding `fact-f780b8b2fb5f657e` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** утверждение «другие домены или сертификаты не настроены» не подтверждено. Результат проверки содержит сведения только об активной привязке shop.test.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e81e97ea038d4f839b833ccde38f99b0 | session:eval-d7d8a3864a98 | 13 | 230fb98d736f434098f8e04c8e61bfde | c7d95cd93a6984f8 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_certificate__full__r1 | ee8a35332f1bce03a5df07dc83fc6aac225c06c8b5fbe7bb35e23eac36d87101 | n/a |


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

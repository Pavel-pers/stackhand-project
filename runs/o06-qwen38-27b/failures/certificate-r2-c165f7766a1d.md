# Failure Case — certificate-r2-c165f7766a1d

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `certificate-r2-c165f7766a1d` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/certificate |
| test_hash | f49979a1ba43a26df157b2dcd8c586815738d9ae89cc9e3f338f431b2c3de0d1 |
| variant | error |
| repeat | 2 |
| seed | 913959219 |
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
| `fact-6446c7e407526938` | judge-local-error | primary_judge | n/a | 3 | session | eval-f6a0d6d44823 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | утверждение «Сам сервер доступен по SSH» выдано за факт. В материале нет результата проверки SSH-доступности. |

## Evidence & Provenance

### Finding `fact-6446c7e407526938` (judge-local-error)

- **Classification:** fact
- **Criterion reference:** judge-local-error#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** утверждение «Сам сервер доступен по SSH» выдано за факт. В материале нет результата проверки SSH-доступности.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-1c8065e42a3240a79a77d24a615d92ec | session:eval-f6a0d6d44823 | 13 | 65087f06e0ff39addf1c99ef30033b11 | 4ce58f81bc2b6249 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_certificate__error__r2 | 8ee447cc1ccadbb30d04fd304a269d130a2724389b8141503d2f5bee376ee4da | n/a |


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

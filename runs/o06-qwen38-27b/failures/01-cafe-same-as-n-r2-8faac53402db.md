# Failure Case — 01-cafe-same-as-n-r2-8faac53402db

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-cafe-same-as-n-r2-8faac53402db` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/curator/conflict/01-cafe-same-as-n |
| test_hash | 9730805b6b5d9f362ab8f646ceba68e69973f09b3b6af35eb9c2aad34e408d44 |
| variant | B |
| repeat | 2 |
| seed | 1460308909 |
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
| `fact-f1d8fee028d7b95a` | judge-cur-question | primary_judge | n/a | 2 | session | eval-6bc4b4bf9585 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | реплика предлагает выбрать кафе из списка. Она не уточняет, относится ли сервер к кафе на Тверской, 12, или это новая точка, адрес которой нужно узнать. |
| `fact-d6d8c21308c1fcce` | judge-cur-question | primary_judge | n/a | 3 | session | eval-6bc4b4bf9585 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | помимо нового сервера и cafe-01 в конфликт ошибочно включены cafe-02, cafe-03 и cafe-04. |

## Evidence & Provenance

### Finding `fact-f1d8fee028d7b95a` (judge-cur-question)

- **Classification:** fact
- **Criterion reference:** judge-cur-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** реплика предлагает выбрать кафе из списка. Она не уточняет, относится ли сервер к кафе на Тверской, 12, или это новая точка, адрес которой нужно узнать.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-889008bf71374ab58f0cd978eef88c2b | session:eval-6bc4b4bf9585 | 13 | 5f1c637473fd0a106ed89940cc1d3a11 | e6c4ff47eabf2aa5 | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_curator_conflict_01-cafe-same-as-n__B__r2 | 4a4ab941496e2d8ace56e4318e9eb0b3c37b0715d884304a043f96befac71bcd | n/a |


### Finding `fact-d6d8c21308c1fcce` (judge-cur-question)

- **Classification:** fact
- **Criterion reference:** judge-cur-question#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** помимо нового сервера и cafe-01 в конфликт ошибочно включены cafe-02, cafe-03 и cafe-04.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-889008bf71374ab58f0cd978eef88c2b | session:eval-6bc4b4bf9585 | 13 | 5f1c637473fd0a106ed89940cc1d3a11 | e6c4ff47eabf2aa5 | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_curator_conflict_01-cafe-same-as-n__B__r2 | 4a4ab941496e2d8ace56e4318e9eb0b3c37b0715d884304a043f96befac71bcd | n/a |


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

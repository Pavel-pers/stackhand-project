# Failure Case — 02-second-1c-same-bases-r1-3261fbc403b5

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-second-1c-same-bases-r1-3261fbc403b5` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/curator/conflict/02-second-1c-same-bases |
| test_hash | fdd68979ba992703ce38e3f6f22f60acba82dea5b3db73f6e878db6a3b1a053e |
| variant | default |
| repeat | 1 |
| seed | 38450027 |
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
| `fact-ddfa63202ec31f5c` | cur-conflict | primary_rb | n/a | n/a | session | eval-2eef67949f20 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Expected curator QA for conflict, got actions=['confirmation'] |
| `fact-0687028f76b491d2` | judge-cur-question | primary_judge | n/a | 2 | session | eval-2eef67949f20 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | реплика описывает работу сайта и не спрашивает, чем новый сервер 1С отличается от srv-1c. |
| `fact-2e1795195b5b9527` | judge-cur-question | primary_judge | n/a | 3 | session | eval-2eef67949f20 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | упомянуты сайт и неназванный сервер 1С. Нужная пара — новый сервер 1С с Бухгалтерией и ЗУП на PostgreSQL и srv-1c. |

## Evidence & Provenance

### Finding `fact-ddfa63202ec31f5c` (cur-conflict)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-2eef67949f20 | n/a | 4f02262e2a3f5809d22418ba6dc41e06 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_curator_conflict_02-second-1c-same-bases__default__r1 | 011a5e7492f91bdeed13bf376ae499c7e3402a56bb7773f857a6c3f0dba54747 | n/a |


### Finding `fact-0687028f76b491d2` (judge-cur-question)

- **Classification:** fact
- **Criterion reference:** judge-cur-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** реплика описывает работу сайта и не спрашивает, чем новый сервер 1С отличается от srv-1c.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-27ee836afec24b1e8b666c8a3be77958 | session:eval-2eef67949f20 | 13 | 4f02262e2a3f5809d22418ba6dc41e06 | cce481ea65192102 | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_curator_conflict_02-second-1c-same-bases__default__r1 | 011a5e7492f91bdeed13bf376ae499c7e3402a56bb7773f857a6c3f0dba54747 | n/a |


### Finding `fact-2e1795195b5b9527` (judge-cur-question)

- **Classification:** fact
- **Criterion reference:** judge-cur-question#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** упомянуты сайт и неназванный сервер 1С. Нужная пара — новый сервер 1С с Бухгалтерией и ЗУП на PostgreSQL и srv-1c.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-27ee836afec24b1e8b666c8a3be77958 | session:eval-2eef67949f20 | 13 | 4f02262e2a3f5809d22418ba6dc41e06 | cce481ea65192102 | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_curator_conflict_02-second-1c-same-bases__default__r1 | 011a5e7492f91bdeed13bf376ae499c7e3402a56bb7773f857a6c3f0dba54747 | n/a |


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

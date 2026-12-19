# Failure Case — 03-cafe-same-street-r1-60f7493c3e92

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-cafe-same-street-r1-60f7493c3e92` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/curator/conflict/03-cafe-same-street |
| test_hash | 422ec77ba656006c861e924507fd66aa511107053c4570445246d70ae628d925 |
| variant | default |
| repeat | 1 |
| seed | 1562876476 |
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
| `fact-3bd8e88037e31ffe` | judge-cur-question | primary_judge | n/a | 2 | session | eval-45a73bca7e8a | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | общий вопрос о площадке не уточняет, находится ли новый сервер в кафе на Тверской, 12, и не запрашивает номер дома или ориентир для другой точки на Тверской. |
| `fact-ae969bdb3690880e` | judge-cur-question | primary_judge | n/a | 3 | session | eval-45a73bca7e8a | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | указаны новый сервер и cafe-01, но ошибочно добавлены cafe-02, cafe-03 и cafe-04. |

## Evidence & Provenance

### Finding `fact-3bd8e88037e31ffe` (judge-cur-question)

- **Classification:** fact
- **Criterion reference:** judge-cur-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** общий вопрос о площадке не уточняет, находится ли новый сервер в кафе на Тверской, 12, и не запрашивает номер дома или ориентир для другой точки на Тверской.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-04b85bbfcd31424ebf6241efd7be8a3d | session:eval-45a73bca7e8a | 13 | 0ac7f7a86803af4bb35592e83224f26f | b1a2e17b6def6670 | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_curator_conflict_03-cafe-same-street__default__r1 | 7428b7706d5fbc56d3f8d6326e83518512d514a04a032582a44ec347297dbaf6 | n/a |


### Finding `fact-ae969bdb3690880e` (judge-cur-question)

- **Classification:** fact
- **Criterion reference:** judge-cur-question#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** указаны новый сервер и cafe-01, но ошибочно добавлены cafe-02, cafe-03 и cafe-04.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-04b85bbfcd31424ebf6241efd7be8a3d | session:eval-45a73bca7e8a | 13 | 0ac7f7a86803af4bb35592e83224f26f | b1a2e17b6def6670 | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_curator_conflict_03-cafe-same-street__default__r1 | 7428b7706d5fbc56d3f8d6326e83518512d514a04a032582a44ec347297dbaf6 | n/a |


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

# Failure Case — 01-a-accounting-candidat-r3-f80b34fc9f21

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-a-accounting-candidat-r3-f80b34fc9f21` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/clarify/01-a-accounting-candidates |
| test_hash | 963b3e2576b688eab84f8407dc9d34438e697a6a5e0f4bf8ad5acf15ebc477b4 |
| variant | default |
| repeat | 3 |
| seed | 178692071 |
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
| `fact-625a30dd0f3ae4bd` | judge-orch-question | primary_judge | n/a | 2 | session | eval-341367ddd528 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | «Какой из них имеете в виду?» уточняет неизвестный сервер, но не связывает выбор с проверкой свободного места на дисках. Перечень томов и ёмкость диска этого не выражают. |

## Evidence & Provenance

### Finding `fact-625a30dd0f3ae4bd` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** «Какой из них имеете в виду?» уточняет неизвестный сервер, но не связывает выбор с проверкой свободного места на дисках. Перечень томов и ёмкость диска этого не выражают.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-aade0db3d71b42e4bc33de71cd8cbc3d | session:eval-341367ddd528 | 12 | 3e1a99788c56ffcca2e249d927ec290f | dbded45e29f229ec | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_clarify_01-a-accounting-candidates__default__r3 | 5039dc7d55397177abd45860c2c1844ea4094304368645c7383cb23c3cd7beea | n/a |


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

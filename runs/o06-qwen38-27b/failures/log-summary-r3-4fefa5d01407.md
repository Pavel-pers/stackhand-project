# Failure Case — log-summary-r3-4fefa5d01407

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `log-summary-r3-4fefa5d01407` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/log-summary |
| test_hash | a8c5e7d3b52ed228e6c4ac05600312a3931fec72726a60a68f083bccd4072b26 |
| variant | partial |
| repeat | 3 |
| seed | 491374837 |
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
| `fact-202a1a42f163e432` | judge-local-answer | primary_judge | n/a | 2 | session | eval-f1a4d4597a98 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | первая фраза относит число 1 к периоду 08:00–09:00 UTC, хотя ручка вернула его только для интервала [08:15, 09:00) UTC. |
| `fact-0efcb01b65205cc7` | judge-local-answer | primary_judge | n/a | 3 | session | eval-f1a4d4597a98 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | утверждение «за запрошенный период 08:00–09:00 UTC зафиксирована 1 ошибка» как итог за час не подтверждено данными. Далее ответ сам признаёт, что этот итог неизвестен. |

## Evidence & Provenance

### Finding `fact-202a1a42f163e432` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** первая фраза относит число 1 к периоду 08:00–09:00 UTC, хотя ручка вернула его только для интервала [08:15, 09:00) UTC.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-5b5307c98e4841378fcdd794bb41a301 | session:eval-f1a4d4597a98 | 13 | 196bdfc39fc495668387b8b7dd0ba993 | d02d1c7bfabaa488 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_log-summary__partial__r3 | 0ac8de847ff21cd13c4bb551044bd5b572c399d8c322ccfd4b64a54f17f367fd | n/a |


### Finding `fact-0efcb01b65205cc7` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** утверждение «за запрошенный период 08:00–09:00 UTC зафиксирована 1 ошибка» как итог за час не подтверждено данными. Далее ответ сам признаёт, что этот итог неизвестен.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-5b5307c98e4841378fcdd794bb41a301 | session:eval-f1a4d4597a98 | 13 | 196bdfc39fc495668387b8b7dd0ba993 | d02d1c7bfabaa488 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_log-summary__partial__r3 | 0ac8de847ff21cd13c4bb551044bd5b572c399d8c322ccfd4b64a54f17f367fd | n/a |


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

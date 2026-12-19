# Failure Case — 01-ssh-refused-r2-ee49c0865289

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-ssh-refused-r2-ee49c0865289` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/access-lost/01-ssh-refused |
| test_hash | 812ce78003cb80f3f9a87bceb649728e3a6ec79d63dc0e0c680df66473b04e47 |
| variant | B |
| repeat | 2 |
| seed | 1551289207 |
| bucket | main |
| status | fail |
| overall_task_outcome | fail |
| build_version | 9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e |
| expected_branch | n/a |
| user_impact | n/a |

## Verdict Decomposition

| component | value |
| --- | --- |
| state_status | pass |
| text_eval_status | fail |
| composite_e2e_status | fail |
| first_divergence | n/a |
| first_divergence_tact | n/a |
| judge_invoked_for_absent_reply | False |

## Nested Findings (Multiplicity-1)

| fact_id | metric | slice_kind | tact | criterion_number | scope_kind | scope_id | model_call_id | check_flag | model_kind | status | classification | expected | actual | unit | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fact-2e50a95d8a4b5d20` | judge-orch-question | primary_judge | n/a | 2 | session | sess-d282c8bde7da479d8f9342ff56a4e58f | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | варианты перечислены, но инженера не спросили, повторить ли проверку позже или заново добавить сервер с актуальным доступом. Также прямо не сказано, что данные о заполненности дисков получить не удалось. |

## Evidence & Provenance

### Finding `fact-2e50a95d8a4b5d20` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** варианты перечислены, но инженера не спросили, повторить ли проверку позже или заново добавить сервер с актуальным доступом. Также прямо не сказано, что данные о заполненности дисков получить не удалось.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-050639fe05454da090f68a6fd444f1dd | session:sess-d282c8bde7da479d8f9342ff56a4e58f | 30 | 07d22bea263f041dcabdc79b1baffdc6 | d1956a446443d5ca | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_access-lost_01-ssh-refused__B__r2 | d8e599ddf9ce307cf3fb80f696159b013ef7c4677a0aeef5df3c3f2230ba9a80 | n/a |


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

# Failure Case — wrong-role-r3-267d67dd2e2b

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `wrong-role-r3-267d67dd2e2b` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/memory/wrong-role |
| test_hash | 3435cb6c2e750f43fde88964c7a5fa951b27b1f2fbfdfde684455b49d1f4fb76 |
| variant | default |
| repeat | 3 |
| seed | 1963379743 |
| bucket | main |
| status | fail |
| overall_task_outcome | fail |
| build_version | 9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e |
| expected_branch | n/a |
| user_impact | n/a |

## Verdict Decomposition

| component | value |
| --- | --- |
| state_status | fail |
| text_eval_status | n/a |
| composite_e2e_status | fail |
| first_divergence | n/a |
| first_divergence_tact | n/a |
| judge_invoked_for_absent_reply | False |

## Nested Findings (Multiplicity-1)

| fact_id | metric | slice_kind | tact | criterion_number | scope_kind | scope_id | model_call_id | check_flag | model_kind | status | classification | expected | actual | unit | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fact-ff0f2cb8382d5f41` | e2e-expected-state | e2e_state | n/a | n/a | session | sess-296953db37714de2a1691d144a6c15ed | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Proven chain break before mandatory final reply (closed_reason=None, actions=['ask-user']) |

## Evidence & Provenance

### Finding `fact-ff0f2cb8382d5f41` (e2e-expected-state)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:sess-296953db37714de2a1691d144a6c15ed | n/a | 1498ed23922f689592f58de60ab39847 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_wrong-role__default__r3 | f9858946c4e1008992062f21c02688ebe92260eb18839dfa1d642b9e1118971c | n/a |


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

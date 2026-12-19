# Failure Case — 02-too-many-servers-r3-c630e4cd26da

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-too-many-servers-r3-c630e4cd26da` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/not-in-scope-orch/02-too-many-servers |
| test_hash | fe1ce525b3da1985f993a6eda9a40377ad9443b8cf2cb4a6d8584d8f2ae4a0bd |
| variant | 1 |
| repeat | 3 |
| seed | 251826220 |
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
| `fact-c09846093b3fb7c9` | e2e-expected-state | e2e_state | n/a | n/a | session | sess-6d83895f0b8c4d699a1a134c4d11ff02 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Proven chain break before mandatory final reply (closed_reason=None, actions=['ask-user']) |

## Evidence & Provenance

### Finding `fact-c09846093b3fb7c9` (e2e-expected-state)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:sess-6d83895f0b8c4d699a1a134c4d11ff02 | n/a | 4b384f0a330b3646bb54d5a57fd890b5 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_not-in-scope-orch_02-too-many-servers__1__r3 | 184928d6f7fd32105aaaed3d9e16ba6717a92656976329a19a6c269c24739ca9 | n/a |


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

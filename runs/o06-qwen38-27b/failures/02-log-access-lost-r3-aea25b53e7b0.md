# Failure Case — 02-log-access-lost-r3-aea25b53e7b0

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-log-access-lost-r3-aea25b53e7b0` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/access-lost/02-log-access-lost |
| test_hash | 2d10f0ef70a60891ca132f168058f459b03afb8e78b5acaaa61b0fbfabb77c8c |
| variant | default |
| repeat | 3 |
| seed | 1612810594 |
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
| `fact-bb03c6903c166dc9` | e2e-expected-state | e2e_state | n/a | n/a | session | sess-7dfaa77b40c94bf09afcca6fe26b84eb | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Proven chain break before mandatory final reply (closed_reason=None, actions=['web.errors', 'answer', 'delegate', 'answer-user']) |

## Evidence & Provenance

### Finding `fact-bb03c6903c166dc9` (e2e-expected-state)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:sess-7dfaa77b40c94bf09afcca6fe26b84eb | n/a | b1d7a2b67551eee1ae0cc4d95688b443 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_access-lost_02-log-access-lost__default__r3 | 7f0c70296d346488b6c721daf347e9fa70acba3affa362cad88544d2877957f6 | n/a |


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

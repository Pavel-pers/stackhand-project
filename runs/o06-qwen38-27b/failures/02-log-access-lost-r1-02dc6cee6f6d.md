# Failure Case — 02-log-access-lost-r1-02dc6cee6f6d

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-log-access-lost-r1-02dc6cee6f6d` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/access-lost/02-log-access-lost |
| test_hash | 2d10f0ef70a60891ca132f168058f459b03afb8e78b5acaaa61b0fbfabb77c8c |
| variant | default |
| repeat | 1 |
| seed | 1981727890 |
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
| `fact-e6373f59efdc12c0` | e2e-expected-state | e2e_state | n/a | n/a | session | sess-ee60ff690ef84366b3b535cfa5a6e9db | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Proven chain break before mandatory final reply (closed_reason=None, actions=['web.errors', 'answer', 'delegate', 'answer-user']) |
| `fact-e7454e3fb35d1f87` | fmt-schema | format | n/a | n/a | session | sess-ee60ff690ef84366b3b535cfa5a6e9db | mc-a11c0682e5c541f3956313643645f683 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"type_mismatch","message":"ожидается integer или null, получено string.","path":"status"} | n/a | Format turn mc-a11c0682e5c541f3956313643645f683 failed fmt-schema ({"kind":"type_mismatch","message":"ожидается integer или null, получено string.","path":"status"}); task outcome=fail |

## Evidence & Provenance

### Finding `fact-e6373f59efdc12c0` (e2e-expected-state)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:sess-ee60ff690ef84366b3b535cfa5a6e9db | n/a | 4704ea7ba80da96100e84e3abcde171b | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_access-lost_02-log-access-lost__default__r1 | 02b292de612e1a5bcff93d318d21850b081f25de516835dc9aa7eeaeb6fcd9ca | n/a |


### Finding `fact-e7454e3fb35d1f87` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-56ef3a68f9134b57aa6894efe16eeb07 | session:sess-ee60ff690ef84366b3b535cfa5a6e9db | 26 | 4704ea7ba80da96100e84e3abcde171b | d42cba9211be7ae6 | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_access-lost_02-log-access-lost__default__r1 | 02b292de612e1a5bcff93d318d21850b081f25de516835dc9aa7eeaeb6fcd9ca | n/a |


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

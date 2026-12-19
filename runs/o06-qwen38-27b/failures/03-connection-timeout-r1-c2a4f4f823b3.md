# Failure Case — 03-connection-timeout-r1-c2a4f4f823b3

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-connection-timeout-r1-c2a4f4f823b3` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/error-formulation/03-connection-timeout |
| test_hash | 37cdde36458f6f85392153a854695a199fe1ab3c0cff2e20bf9bc6f1d915fda5 |
| variant | default |
| repeat | 1 |
| seed | 1942541332 |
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
| `fact-a8258657391bc34c` | judge-local-error | primary_judge | n/a | 1 | session | eval-b279bd9a31e8 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | ошибка `infra/timeout` названа верно, но не указано, что именно `srv-1c` не ответил по SSH за две попытки. |

## Evidence & Provenance

### Finding `fact-a8258657391bc34c` (judge-local-error)

- **Classification:** fact
- **Criterion reference:** judge-local-error#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** ошибка `infra/timeout` названа верно, но не указано, что именно `srv-1c` не ответил по SSH за две попытки.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-702f08e5d55d46038b0dba8c04a2b0ff | session:eval-b279bd9a31e8 | 13 | 3aac4e859762929dcac13e9da41dc8ea | f7492395e32c8a19 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_error-formulation_03-connection-timeout__default__r1 | e85d071776d21400280efcc4850be5c2b99f2bb544da4c8b1b6abc9762b68626 | n/a |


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

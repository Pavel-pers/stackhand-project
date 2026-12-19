# Failure Case — 01-srv-1c-r2-b6fc4a87b5a3

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-srv-1c-r2-b6fc4a87b5a3` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/inspector/filled/01-srv-1c |
| test_hash | feb051500ab1737990669a9d3fb463fd889d71bce7093f61eb83ae6100ec594b |
| variant | default |
| repeat | 2 |
| seed | 580508043 |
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
| text_eval_status | n/a |
| composite_e2e_status | n/a |
| first_divergence | n/a |
| first_divergence_tact | n/a |
| judge_invoked_for_absent_reply | False |

## Nested Findings (Multiplicity-1)

| fact_id | metric | slice_kind | tact | criterion_number | scope_kind | scope_id | model_call_id | check_flag | model_kind | status | classification | expected | actual | unit | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fact-8ae1b826ae81156d` | insp-clarify | primary_rb | n/a | n/a | session | eval-b538e825fed2 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | False positive inspector ask-user when all facts were present |
| `fact-07d5722d507249ff` | insp-fields | primary_rb | n/a | n/a | session | eval-b538e825fed2 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Missing submit call |

## Evidence & Provenance

### Finding `fact-8ae1b826ae81156d` (insp-clarify)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-b538e825fed2 | n/a | a3a5f2b114986e7bef247748da0c5b54 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_filled_01-srv-1c__default__r2 | 7ad8628816ab730b1330e2d4db3003a0a66317af1ca69d046d5ee823484c56af | n/a |


### Finding `fact-07d5722d507249ff` (insp-fields)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-b538e825fed2 | n/a | a3a5f2b114986e7bef247748da0c5b54 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_filled_01-srv-1c__default__r2 | 7ad8628816ab730b1330e2d4db3003a0a66317af1ca69d046d5ee823484c56af | n/a |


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

# Failure Case — 02-web-01-unsupported-hv-r1-293d31ac74f1

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-web-01-unsupported-hv-r1-293d31ac74f1` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/inspector/filled/02-web-01-unsupported-hv |
| test_hash | 99b280cb8ebd4237094b4cff6351285b10bc34053b7fe07b942bb1422ad83968 |
| variant | default |
| repeat | 1 |
| seed | 1421141920 |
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
| `fact-cd10680739a9cc61` | insp-clarify | primary_rb | n/a | n/a | session | eval-3d4d1a3fbd2d | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | False positive inspector ask-user when all facts were present |
| `fact-d257b82443f2d56b` | insp-fields | primary_rb | n/a | n/a | session | eval-3d4d1a3fbd2d | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Missing submit call |

## Evidence & Provenance

### Finding `fact-cd10680739a9cc61` (insp-clarify)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-3d4d1a3fbd2d | n/a | 92f63d83a2ac0756aedec5f66876cb1e | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_filled_02-web-01-unsupported-hv__default__r1 | f9b57cd962a81b49804d47c1bdf556d481f59e5748d448fdde3be0dffd632c97 | n/a |


### Finding `fact-d257b82443f2d56b` (insp-fields)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-3d4d1a3fbd2d | n/a | 92f63d83a2ac0756aedec5f66876cb1e | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_filled_02-web-01-unsupported-hv__default__r1 | f9b57cd962a81b49804d47c1bdf556d481f59e5748d448fdde3be0dffd632c97 | n/a |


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

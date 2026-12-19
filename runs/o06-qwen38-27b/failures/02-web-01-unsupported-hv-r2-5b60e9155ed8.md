# Failure Case — 02-web-01-unsupported-hv-r2-5b60e9155ed8

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-web-01-unsupported-hv-r2-5b60e9155ed8` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/inspector/filled/02-web-01-unsupported-hv |
| test_hash | 99b280cb8ebd4237094b4cff6351285b10bc34053b7fe07b942bb1422ad83968 |
| variant | default |
| repeat | 2 |
| seed | 1183754705 |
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
| `fact-a829311c1bc7f3a2` | insp-clarify | primary_rb | n/a | n/a | session | eval-1fb20b991025 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | False positive inspector ask-user when all facts were present |
| `fact-b3385f866c44ebfa` | insp-fields | primary_rb | n/a | n/a | session | eval-1fb20b991025 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Missing submit call |

## Evidence & Provenance

### Finding `fact-a829311c1bc7f3a2` (insp-clarify)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-1fb20b991025 | n/a | ec835b8ff61bb12e4e886eec1a49ddff | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_filled_02-web-01-unsupported-hv__default__r2 | 49458c5a5844f8b88e8dfc22bcffa471085cf6a56761ad12ab0ab2603bb202cf | n/a |


### Finding `fact-b3385f866c44ebfa` (insp-fields)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-1fb20b991025 | n/a | ec835b8ff61bb12e4e886eec1a49ddff | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_filled_02-web-01-unsupported-hv__default__r2 | 49458c5a5844f8b88e8dfc22bcffa471085cf6a56761ad12ab0ab2603bb202cf | n/a |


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

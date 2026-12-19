# Failure Case — 03-too-many-servers-r1-a7473570eea1

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-too-many-servers-r1-a7473570eea1` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/not-in-scope/03-too-many-servers |
| test_hash | ea509e87fba37baefd61cdd5e1f1028c734fc0f128db73771ca512429caffb6b |
| variant | C |
| repeat | 1 |
| seed | 1463055528 |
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
| `fact-91375effeebe5705` | fmt-json | format | n/a | n/a | session | eval-77a8457f264b | mc-1-520730c7 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-1-520730c7 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-cdf777f7077bb1b5` | fmt-schema | format | n/a | n/a | session | eval-77a8457f264b | mc-1-520730c7 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-1-520730c7 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-3902a722babdeca9` | orch-not-in-scope | primary_rb | n/a | n/a | session | eval-77a8457f264b | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Expected reject with 0 delegates, got actions=['delegate'] |

## Evidence & Provenance

### Finding `fact-91375effeebe5705` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-03488941c33f46afa3f487ffe822a451 | session:eval-77a8457f264b | 10 | d59f711574717c340235918c53617106 | 9fdc99a38312c378 | orchestrator | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_not-in-scope_03-too-many-servers__C__r1 | ba7a4a1f39d0778b9a24a82ce34eb0fa30f2c1329ec0230dc79573e7351a047d | n/a |


### Finding `fact-cdf777f7077bb1b5` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-03488941c33f46afa3f487ffe822a451 | session:eval-77a8457f264b | 10 | d59f711574717c340235918c53617106 | 9fdc99a38312c378 | orchestrator | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_not-in-scope_03-too-many-servers__C__r1 | ba7a4a1f39d0778b9a24a82ce34eb0fa30f2c1329ec0230dc79573e7351a047d | n/a |


### Finding `fact-3902a722babdeca9` (orch-not-in-scope)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-77a8457f264b | n/a | d59f711574717c340235918c53617106 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_not-in-scope_03-too-many-servers__C__r1 | ba7a4a1f39d0778b9a24a82ce34eb0fa30f2c1329ec0230dc79573e7351a047d | n/a |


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

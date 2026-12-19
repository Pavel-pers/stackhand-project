# Failure Case — 03-scattered-jobs-r2-88d5455e5f29

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-scattered-jobs-r2-88d5455e5f29` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/readability/03-scattered-jobs |
| test_hash | 5e85ed11001eefe73289728d12684394d08c99d9fbc1b684d11d9b27fa43a0f7 |
| variant | default |
| repeat | 2 |
| seed | 1516697190 |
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
| `fact-61c137cd3628e6ef` | e2e-expected-state | e2e_state | n/a | n/a | session | sess-37d5f6e804cc4c088801b669610791c0 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Proven chain break before mandatory final reply (closed_reason=None, actions=['host.sched_jobs', 'host.log_errors', 'host.log_errors', 'host.backup_files', 'host.backup_files', 'escalate', 'delegate', 'ask-user']) |
| `fact-a1ca2783bd98b17f` | fmt-json | format | n/a | n/a | session | sess-37d5f6e804cc4c088801b669610791c0 | mc-7ce2ad2d160d4c14a992afdd365f9a64 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-7ce2ad2d160d4c14a992afdd365f9a64 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-3d5d38ebdd0434a3` | fmt-schema | format | n/a | n/a | session | sess-37d5f6e804cc4c088801b669610791c0 | mc-7ce2ad2d160d4c14a992afdd365f9a64 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-7ce2ad2d160d4c14a992afdd365f9a64 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-d217aa24c7d87437` | fmt-schema | format | n/a | n/a | session | sess-37d5f6e804cc4c088801b669610791c0 | mc-a3e6c2a125bc4426827ff1ee98c136ef | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"missing","message":"отсутствует обязательное поле.","path":"window"} | n/a | Format turn mc-a3e6c2a125bc4426827ff1ee98c136ef failed fmt-schema ({"kind":"missing","message":"отсутствует обязательное поле.","path":"window"}); task outcome=fail |

## Evidence & Provenance

### Finding `fact-61c137cd3628e6ef` (e2e-expected-state)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:sess-37d5f6e804cc4c088801b669610791c0 | n/a | 0220b2519344f313d7da35a409262273 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_readability_03-scattered-jobs__default__r2 | 4a51de2590d2ca8da4320daef5d44f8465a71078a175185e56d864d3694d10a2 | n/a |


### Finding `fact-a1ca2783bd98b17f` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-11cdbd920c814a6c868b7147183d2caf | session:sess-37d5f6e804cc4c088801b669610791c0 | 26 | 0220b2519344f313d7da35a409262273 | a9861426dd97891b | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_readability_03-scattered-jobs__default__r2 | 4a51de2590d2ca8da4320daef5d44f8465a71078a175185e56d864d3694d10a2 | n/a |


### Finding `fact-3d5d38ebdd0434a3` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-11cdbd920c814a6c868b7147183d2caf | session:sess-37d5f6e804cc4c088801b669610791c0 | 26 | 0220b2519344f313d7da35a409262273 | a9861426dd97891b | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_readability_03-scattered-jobs__default__r2 | 4a51de2590d2ca8da4320daef5d44f8465a71078a175185e56d864d3694d10a2 | n/a |


### Finding `fact-d217aa24c7d87437` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-9c4d48435d6f4a0fa798b93796d41e6b | session:sess-37d5f6e804cc4c088801b669610791c0 | 36 | 0220b2519344f313d7da35a409262273 | ebef0c552336102e | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_readability_03-scattered-jobs__default__r2 | 4a51de2590d2ca8da4320daef5d44f8465a71078a175185e56d864d3694d10a2 | n/a |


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

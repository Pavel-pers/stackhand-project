# Failure Case — 02-web-logs-and-domains-r1-8ee4b8dbd5ea

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-web-logs-and-domains-r1-8ee4b8dbd5ea` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/inspector/checklist/02-web-logs-and-domains |
| test_hash | ba523cd29c050b70035d2ae612ecd51d92d0527252e44881593994a0b503ba64 |
| variant | A |
| repeat | 1 |
| seed | 336967949 |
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
| `fact-7f1f0f78eea756ec` | fmt-json | format | n/a | n/a | session | eval-3fd0234fab38 | mc-1-e068ac84 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 9.","path":null} | n/a | Format turn mc-1-e068ac84 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 9.","path":null}); task outcome=fail |
| `fact-11f75c6ee7b4cdd6` | fmt-schema | format | n/a | n/a | session | eval-3fd0234fab38 | mc-1-e068ac84 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 9.","path":null} | n/a | Format turn mc-1-e068ac84 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 9.","path":null}); task outcome=fail |
| `fact-aede85ce8f16d427` | insp-clarify | primary_rb | n/a | n/a | session | eval-3fd0234fab38 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | False positive inspector ask-user when all facts were present |
| `fact-97acf59fdf3a97aa` | insp-fields | primary_rb | n/a | n/a | session | eval-3fd0234fab38 | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Missing submit call |

## Evidence & Provenance

### Finding `fact-7f1f0f78eea756ec` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-53d26b30742d4791b5ad778d2f8a7a99 | session:eval-3fd0234fab38 | 12 | fae4d971229cc4efc1a97aa2e09c3c9b | 61937bc90be68abc | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_checklist_02-web-logs-and-domains__A__r1 | cd61eca53f0cf410962605ae2c6c99d1fae0b722120b78542ed6c70722c9f166 | n/a |


### Finding `fact-11f75c6ee7b4cdd6` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-53d26b30742d4791b5ad778d2f8a7a99 | session:eval-3fd0234fab38 | 12 | fae4d971229cc4efc1a97aa2e09c3c9b | 61937bc90be68abc | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_checklist_02-web-logs-and-domains__A__r1 | cd61eca53f0cf410962605ae2c6c99d1fae0b722120b78542ed6c70722c9f166 | n/a |


### Finding `fact-aede85ce8f16d427` (insp-clarify)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-3fd0234fab38 | n/a | fae4d971229cc4efc1a97aa2e09c3c9b | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_checklist_02-web-logs-and-domains__A__r1 | cd61eca53f0cf410962605ae2c6c99d1fae0b722120b78542ed6c70722c9f166 | n/a |


### Finding `fact-97acf59fdf3a97aa` (insp-fields)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-3fd0234fab38 | n/a | fae4d971229cc4efc1a97aa2e09c3c9b | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_checklist_02-web-logs-and-domains__A__r1 | cd61eca53f0cf410962605ae2c6c99d1fae0b722120b78542ed6c70722c9f166 | n/a |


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

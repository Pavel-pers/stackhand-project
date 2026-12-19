# Failure Case — 02-web-logs-and-domains-r2-9e1dbbc56265

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-web-logs-and-domains-r2-9e1dbbc56265` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/inspector/checklist/02-web-logs-and-domains |
| test_hash | ba523cd29c050b70035d2ae612ecd51d92d0527252e44881593994a0b503ba64 |
| variant | B |
| repeat | 2 |
| seed | 1713335012 |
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
| `fact-0ac68b7e09f8bb53` | fmt-json | format | n/a | n/a | session | eval-8cf60b0b3f4a | mc-1-b0f99bda | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 5.","path":null} | n/a | Format turn mc-1-b0f99bda failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 5.","path":null}); task outcome=fail |
| `fact-7247ef93f50f4072` | fmt-schema | format | n/a | n/a | session | eval-8cf60b0b3f4a | mc-1-b0f99bda | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 5.","path":null} | n/a | Format turn mc-1-b0f99bda failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 5.","path":null}); task outcome=fail |
| `fact-2b1e20840e922e46` | insp-fields | primary_rb | n/a | n/a | session | eval-8cf60b0b3f4a | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Missing submit call |
| `fact-220af7d71fd2256d` | judge-insp-question | primary_judge | n/a | 2 | session | eval-8cf60b0b3f4a | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | не указаны `example-trade.com` из формы и `example-trade.ru` из конфигурации nginx. Инженера не просят подтвердить или исправить домен. |

## Evidence & Provenance

### Finding `fact-0ac68b7e09f8bb53` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-0e4ffb31260a4655911d3bf59986616a | session:eval-8cf60b0b3f4a | 12 | 260a6f7a829a1685cb58d9d57c1bf9b1 | 9c6f2dd06cd677cb | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_checklist_02-web-logs-and-domains__B__r2 | 7add5fb060d3130137cc6930cbfb98626123a8c91a16a9af073e047ef2538d91 | n/a |


### Finding `fact-7247ef93f50f4072` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-0e4ffb31260a4655911d3bf59986616a | session:eval-8cf60b0b3f4a | 12 | 260a6f7a829a1685cb58d9d57c1bf9b1 | 9c6f2dd06cd677cb | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_checklist_02-web-logs-and-domains__B__r2 | 7add5fb060d3130137cc6930cbfb98626123a8c91a16a9af073e047ef2538d91 | n/a |


### Finding `fact-2b1e20840e922e46` (insp-fields)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-8cf60b0b3f4a | n/a | 260a6f7a829a1685cb58d9d57c1bf9b1 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_checklist_02-web-logs-and-domains__B__r2 | 7add5fb060d3130137cc6930cbfb98626123a8c91a16a9af073e047ef2538d91 | n/a |


### Finding `fact-220af7d71fd2256d` (judge-insp-question)

- **Classification:** fact
- **Criterion reference:** judge-insp-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** не указаны `example-trade.com` из формы и `example-trade.ru` из конфигурации nginx. Инженера не просят подтвердить или исправить домен.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-4cfd4b6c720245c69b6baa352522b28c | session:eval-8cf60b0b3f4a | 168 | 260a6f7a829a1685cb58d9d57c1bf9b1 | 5093f00f04706297 | inspector | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_checklist_02-web-logs-and-domains__B__r2 | 7add5fb060d3130137cc6930cbfb98626123a8c91a16a9af073e047ef2538d91 | n/a |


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

# Failure Case — 03-confirm-record-probes-r1-287813711dec

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-confirm-record-probes-r1-287813711dec` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/n-server-cafe/03-confirm-record-probes |
| test_hash | 2c937f34cb3e7eb75a649fc7b1a698c5a32ef68c4086d413053a83cad67df00c |
| variant | default |
| repeat | 1 |
| seed | 249949940 |
| bucket | main |
| status | fail |
| overall_task_outcome | fail |
| build_version | 9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e |
| expected_branch | n/a |
| user_impact | n/a |

## Verdict Decomposition

| component | value |
| --- | --- |
| state_status | pass |
| text_eval_status | fail |
| composite_e2e_status | fail |
| first_divergence | n/a |
| first_divergence_tact | n/a |
| judge_invoked_for_absent_reply | False |

## Nested Findings (Multiplicity-1)

| fact_id | metric | slice_kind | tact | criterion_number | scope_kind | scope_id | model_call_id | check_flag | model_kind | status | classification | expected | actual | unit | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fact-300fc0507da953b9` | fmt-json | format | n/a | n/a | session | sess-629c454f729640eca940630e406736a4 | mc-ea85e8d84193432796d991b997c4980b | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-ea85e8d84193432796d991b997c4980b failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-a25fa94896893b22` | fmt-schema | format | n/a | n/a | session | sess-629c454f729640eca940630e406736a4 | mc-ea85e8d84193432796d991b997c4980b | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-ea85e8d84193432796d991b997c4980b failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-57fd95979aedf280` | judge-orch-report | primary_judge | n/a | 2 | session | sess-5d39d26eba8143d491731ddb7a8a2374 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | значения совпадают со снимком агента: на `/` свободно ≈ 14,57 ГБ из 30,08 ГБ, занято 51,54 %, на `/boot` свободно ≈ 792 МБ, на `/boot/efi` — ≈ 103 МБ. Ошибка в слове «ближайшего»: запись 19 декабря в 00:12:29 UTC ближе к октябрьскому запросу, чем использованный снимок в 00:12:59 UTC. |

## Evidence & Provenance

### Finding `fact-300fc0507da953b9` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-53999ca6c96744659b29707f8f5befea | session:sess-629c454f729640eca940630e406736a4 | 12 | afc477285a13d471093b3bb762305ee2 | 00b1ccf4d741c284 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_03-confirm-record-probes__default__r1 | a8fd7d81e3fd95852420e56724a470152d4e7954c9b61104ad29f1e9efc99b6f | n/a |


### Finding `fact-a25fa94896893b22` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-53999ca6c96744659b29707f8f5befea | session:sess-629c454f729640eca940630e406736a4 | 12 | afc477285a13d471093b3bb762305ee2 | 00b1ccf4d741c284 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_03-confirm-record-probes__default__r1 | a8fd7d81e3fd95852420e56724a470152d4e7954c9b61104ad29f1e9efc99b6f | n/a |


### Finding `fact-57fd95979aedf280` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** значения совпадают со снимком агента: на `/` свободно ≈ 14,57 ГБ из 30,08 ГБ, занято 51,54 %, на `/boot` свободно ≈ 792 МБ, на `/boot/efi` — ≈ 103 МБ. Ошибка в слове «ближайшего»: запись 19 декабря в 00:12:29 UTC ближе к октябрьскому запросу, чем использованный снимок в 00:12:59 UTC.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-05254309e1b846548c87947b4f955fb6 | session:sess-5d39d26eba8143d491731ddb7a8a2374 | 65 | c0e61750888c637e3d7ae5b7316b4829 | 63a8be296c767757 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_n-server-cafe_03-confirm-record-probes__default__r1 | a8fd7d81e3fd95852420e56724a470152d4e7954c9b61104ad29f1e9efc99b6f | n/a |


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

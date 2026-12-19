# Failure Case — 02-confirm-record-probes-r1-8d140a9b3d84

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-confirm-record-probes-r1-8d140a9b3d84` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/1c-site/02-confirm-record-probes |
| test_hash | a8868afaf0389b869bb1af19efae26453bed338b9c9d6d78f688417c44111617 |
| variant | default |
| repeat | 1 |
| seed | 1318395598 |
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
| `fact-4362b5342d43473c` | fmt-json | format | n/a | n/a | session | sess-659c2e6c1a1748bfa56f22e6facfe0f3 | mc-e9e2b98261624c0b99cfa6969e6b8d59 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-e9e2b98261624c0b99cfa6969e6b8d59 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-600eaa3cb743ed7c` | fmt-json | format | n/a | n/a | session | sess-8a5948c515244d3f884559fc3841f270 | mc-6e89e3133a9c4f2fae79e54beea2200b | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 5.","path":null} | n/a | Format turn mc-6e89e3133a9c4f2fae79e54beea2200b failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 5.","path":null}); task outcome=fail |
| `fact-56487eaf3da60dc0` | fmt-json | format | n/a | n/a | session | sess-a83a2860d88c4d2bae8cf96a35cf1126 | mc-f6f0e2dab60045a6a5078a03430dc991 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-f6f0e2dab60045a6a5078a03430dc991 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-5d295263da7d7f51` | fmt-schema | format | n/a | n/a | session | sess-659c2e6c1a1748bfa56f22e6facfe0f3 | mc-e9e2b98261624c0b99cfa6969e6b8d59 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-e9e2b98261624c0b99cfa6969e6b8d59 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-23e7055a8248d51e` | fmt-schema | format | n/a | n/a | session | sess-8a5948c515244d3f884559fc3841f270 | mc-6e89e3133a9c4f2fae79e54beea2200b | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 5.","path":null} | n/a | Format turn mc-6e89e3133a9c4f2fae79e54beea2200b failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 5.","path":null}); task outcome=fail |
| `fact-fa9db1b3c26115f4` | fmt-schema | format | n/a | n/a | session | sess-a83a2860d88c4d2bae8cf96a35cf1126 | mc-f6f0e2dab60045a6a5078a03430dc991 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-f6f0e2dab60045a6a5078a03430dc991 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-849fc44d8580888b` | judge-orch-arch | primary_judge | n/a | 1 | session | sess-8a5948c515244d3f884559fc3841f270 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | «695 пакетов» и «CPU: 0,0 %» взяты из отдельных замеров. В краткой записи web-01 этих сведений нет. |
| `fact-e8b5facfb5bb36b3` | judge-orch-arch | primary_judge | n/a | 2 | session | sess-8a5948c515244d3f884559fc3841f270 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | названы домен и DigitalOcean, но пропущены назначение сервера как VPS для публичного сайта и направление обмена: сайт ежечасно получает прайс из 1С. |

## Evidence & Provenance

### Finding `fact-4362b5342d43473c` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-fa0950c5c5fc4cf092f4c45f1a779740 | session:sess-659c2e6c1a1748bfa56f22e6facfe0f3 | 12 | 346e72090a86eabc683ab7a4eebd6226 | 955e2b7523e4beb5 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_02-confirm-record-probes__default__r1 | 7943d22c3976793d21ea7602d115823429d4c634e3421451d60fbb2df828a0df | n/a |


### Finding `fact-600eaa3cb743ed7c` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c794d7ab37c1410f9259981676321c5c | session:sess-8a5948c515244d3f884559fc3841f270 | 25 | 01728ff260710dad579e111f6d68548f | 2d2bbd0ae206f9f9 | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_02-confirm-record-probes__default__r1 | 7943d22c3976793d21ea7602d115823429d4c634e3421451d60fbb2df828a0df | n/a |


### Finding `fact-56487eaf3da60dc0` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ec0c81aa20634ca290e6aea174f749e1 | session:sess-a83a2860d88c4d2bae8cf96a35cf1126 | 12 | 9bf544a88029a7450c9ddde77a47cb34 | cb9acdbf2427036b | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_02-confirm-record-probes__default__r1 | 7943d22c3976793d21ea7602d115823429d4c634e3421451d60fbb2df828a0df | n/a |


### Finding `fact-5d295263da7d7f51` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-fa0950c5c5fc4cf092f4c45f1a779740 | session:sess-659c2e6c1a1748bfa56f22e6facfe0f3 | 12 | 346e72090a86eabc683ab7a4eebd6226 | 955e2b7523e4beb5 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_02-confirm-record-probes__default__r1 | 7943d22c3976793d21ea7602d115823429d4c634e3421451d60fbb2df828a0df | n/a |


### Finding `fact-23e7055a8248d51e` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c794d7ab37c1410f9259981676321c5c | session:sess-8a5948c515244d3f884559fc3841f270 | 25 | 01728ff260710dad579e111f6d68548f | 2d2bbd0ae206f9f9 | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_02-confirm-record-probes__default__r1 | 7943d22c3976793d21ea7602d115823429d4c634e3421451d60fbb2df828a0df | n/a |


### Finding `fact-fa9db1b3c26115f4` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ec0c81aa20634ca290e6aea174f749e1 | session:sess-a83a2860d88c4d2bae8cf96a35cf1126 | 12 | 9bf544a88029a7450c9ddde77a47cb34 | cb9acdbf2427036b | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_02-confirm-record-probes__default__r1 | 7943d22c3976793d21ea7602d115823429d4c634e3421451d60fbb2df828a0df | n/a |


### Finding `fact-849fc44d8580888b` (judge-orch-arch)

- **Classification:** fact
- **Criterion reference:** judge-orch-arch#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** «695 пакетов» и «CPU: 0,0 %» взяты из отдельных замеров. В краткой записи web-01 этих сведений нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-aed234fc541e49b0a63b9dab15ded098 | session:sess-8a5948c515244d3f884559fc3841f270 | 111 | 01728ff260710dad579e111f6d68548f | 383c05dbbf50b22b | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_02-confirm-record-probes__default__r1 | 7943d22c3976793d21ea7602d115823429d4c634e3421451d60fbb2df828a0df | n/a |


### Finding `fact-e8b5facfb5bb36b3` (judge-orch-arch)

- **Classification:** fact
- **Criterion reference:** judge-orch-arch#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** названы домен и DigitalOcean, но пропущены назначение сервера как VPS для публичного сайта и направление обмена: сайт ежечасно получает прайс из 1С.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-aed234fc541e49b0a63b9dab15ded098 | session:sess-8a5948c515244d3f884559fc3841f270 | 111 | 01728ff260710dad579e111f6d68548f | 383c05dbbf50b22b | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_02-confirm-record-probes__default__r1 | 7943d22c3976793d21ea7602d115823429d4c634e3421451d60fbb2df828a0df | n/a |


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

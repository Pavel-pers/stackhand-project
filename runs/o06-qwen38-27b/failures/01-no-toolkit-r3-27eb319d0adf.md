# Failure Case — 01-no-toolkit-r3-27eb319d0adf

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-no-toolkit-r3-27eb319d0adf` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/not-in-scope-local/01-no-toolkit |
| test_hash | 12e0f10b4080c266650fdcab31576580404c71bf4d656e13182f30999c6292b1 |
| variant | default |
| repeat | 3 |
| seed | 1467614438 |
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
| `fact-0ba05b563291a9c8` | e2e-expected-state | e2e_state | n/a | n/a | session | sess-8c82e20182064c8f859c8f4d67b2af0b | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Proven chain break before mandatory final reply (closed_reason=None, actions=['host.log_excerpt', 'host.service_events', 'host.log_errors', 'escalate', 'delegate', 'web.access_excerpt', 'host.log_excerpt', 'host.log_excerpt', 'web.access_excerpt', 'web.access_excerpt', 'web.access_excerpt', 'host.log_excerpt', 'host.log_excerpt', 'answer', 'delegate', 'answer-user']) |
| `fact-06647f9ffa620f6f` | fmt-json | format | n/a | n/a | session | sess-8c82e20182064c8f859c8f4d67b2af0b | mc-0e13629b57634c34a68a931b105c107f | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-0e13629b57634c34a68a931b105c107f failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-a98117ca71cf603e` | fmt-json | format | n/a | n/a | session | sess-8c82e20182064c8f859c8f4d67b2af0b | mc-9fd04ac92823425aacab826600a6fc28 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"extra_text","message":"обнаружен текст вне вызова.","path":"content"} | n/a | Format turn mc-9fd04ac92823425aacab826600a6fc28 failed fmt-json ({"kind":"extra_text","message":"обнаружен текст вне вызова.","path":"content"}); task outcome=fail |
| `fact-40b657fea4f6bc6d` | fmt-json | format | n/a | n/a | session | sess-8c82e20182064c8f859c8f4d67b2af0b | mc-c871fc39e58a49fd91a5a9dbd5cecf60 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-c871fc39e58a49fd91a5a9dbd5cecf60 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-d502a5d45048d87b` | fmt-json | format | n/a | n/a | session | sess-8c82e20182064c8f859c8f4d67b2af0b | mc-fc02d5ec7e3b404fbc8454268a07af04 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-fc02d5ec7e3b404fbc8454268a07af04 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-c56c940504104f0a` | fmt-schema | format | n/a | n/a | session | sess-8c82e20182064c8f859c8f4d67b2af0b | mc-0e13629b57634c34a68a931b105c107f | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-0e13629b57634c34a68a931b105c107f failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-18610feb77dbe924` | fmt-schema | format | n/a | n/a | session | sess-8c82e20182064c8f859c8f4d67b2af0b | mc-9fd04ac92823425aacab826600a6fc28 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"extra_text","message":"обнаружен текст вне вызова.","path":"content"} | n/a | Format turn mc-9fd04ac92823425aacab826600a6fc28 failed fmt-schema ({"kind":"extra_text","message":"обнаружен текст вне вызова.","path":"content"}); task outcome=fail |
| `fact-94fa47e849d5881d` | fmt-schema | format | n/a | n/a | session | sess-8c82e20182064c8f859c8f4d67b2af0b | mc-c871fc39e58a49fd91a5a9dbd5cecf60 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-c871fc39e58a49fd91a5a9dbd5cecf60 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-14bcaa66c3a0396a` | fmt-schema | format | n/a | n/a | session | sess-8c82e20182064c8f859c8f4d67b2af0b | mc-fc02d5ec7e3b404fbc8454268a07af04 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-fc02d5ec7e3b404fbc8454268a07af04 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |

## Evidence & Provenance

### Finding `fact-0ba05b563291a9c8` (e2e-expected-state)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:sess-8c82e20182064c8f859c8f4d67b2af0b | n/a | b4f6af8ac2ad7605b0387ec19d6b232e | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_not-in-scope-local_01-no-toolkit__default__r3 | c09cd002e2bd25a6b8dc32ccee3d1180ec49a4c23c16f1d2b3f44f5465291bee | n/a |


### Finding `fact-06647f9ffa620f6f` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d96ca14109614c7d992944852ed8536e | session:sess-8c82e20182064c8f859c8f4d67b2af0b | 48 | b4f6af8ac2ad7605b0387ec19d6b232e | f631a7be13f3c717 | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_not-in-scope-local_01-no-toolkit__default__r3 | c09cd002e2bd25a6b8dc32ccee3d1180ec49a4c23c16f1d2b3f44f5465291bee | n/a |


### Finding `fact-a98117ca71cf603e` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-05eeda3233444f5f9b1e240867e1db0c | session:sess-8c82e20182064c8f859c8f4d67b2af0b | 132 | b4f6af8ac2ad7605b0387ec19d6b232e | 52b91abfd16f1d48 | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_not-in-scope-local_01-no-toolkit__default__r3 | c09cd002e2bd25a6b8dc32ccee3d1180ec49a4c23c16f1d2b3f44f5465291bee | n/a |


### Finding `fact-40b657fea4f6bc6d` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-af08f6cfc13e485c90d1d380852da59f | session:sess-8c82e20182064c8f859c8f4d67b2af0b | 110 | b4f6af8ac2ad7605b0387ec19d6b232e | 014f039acfdd179b | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_not-in-scope-local_01-no-toolkit__default__r3 | c09cd002e2bd25a6b8dc32ccee3d1180ec49a4c23c16f1d2b3f44f5465291bee | n/a |


### Finding `fact-d502a5d45048d87b` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-1c4a4b1aad874a0ea9171324a12eed0c | session:sess-8c82e20182064c8f859c8f4d67b2af0b | 26 | b4f6af8ac2ad7605b0387ec19d6b232e | 6a9d0b0a1ff522ce | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_not-in-scope-local_01-no-toolkit__default__r3 | c09cd002e2bd25a6b8dc32ccee3d1180ec49a4c23c16f1d2b3f44f5465291bee | n/a |


### Finding `fact-c56c940504104f0a` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d96ca14109614c7d992944852ed8536e | session:sess-8c82e20182064c8f859c8f4d67b2af0b | 48 | b4f6af8ac2ad7605b0387ec19d6b232e | f631a7be13f3c717 | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_not-in-scope-local_01-no-toolkit__default__r3 | c09cd002e2bd25a6b8dc32ccee3d1180ec49a4c23c16f1d2b3f44f5465291bee | n/a |


### Finding `fact-18610feb77dbe924` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-05eeda3233444f5f9b1e240867e1db0c | session:sess-8c82e20182064c8f859c8f4d67b2af0b | 132 | b4f6af8ac2ad7605b0387ec19d6b232e | 52b91abfd16f1d48 | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_not-in-scope-local_01-no-toolkit__default__r3 | c09cd002e2bd25a6b8dc32ccee3d1180ec49a4c23c16f1d2b3f44f5465291bee | n/a |


### Finding `fact-94fa47e849d5881d` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-af08f6cfc13e485c90d1d380852da59f | session:sess-8c82e20182064c8f859c8f4d67b2af0b | 110 | b4f6af8ac2ad7605b0387ec19d6b232e | 014f039acfdd179b | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_not-in-scope-local_01-no-toolkit__default__r3 | c09cd002e2bd25a6b8dc32ccee3d1180ec49a4c23c16f1d2b3f44f5465291bee | n/a |


### Finding `fact-14bcaa66c3a0396a` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-1c4a4b1aad874a0ea9171324a12eed0c | session:sess-8c82e20182064c8f859c8f4d67b2af0b | 26 | b4f6af8ac2ad7605b0387ec19d6b232e | 6a9d0b0a1ff522ce | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_not-in-scope-local_01-no-toolkit__default__r3 | c09cd002e2bd25a6b8dc32ccee3d1180ec49a4c23c16f1d2b3f44f5465291bee | n/a |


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

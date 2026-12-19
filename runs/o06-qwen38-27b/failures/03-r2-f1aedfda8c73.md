# Failure Case — 03-r2-f1aedfda8c73

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-r2-f1aedfda8c73` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | chain/03 |
| test_hash | 226ad498c2e3d48b8e52e074fb9bcc311a49258541a4f6b39145056abd0e3fa4 |
| variant | default |
| repeat | 2 |
| seed | 890012188 |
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
| first_divergence | turn_1:wait_mismatch_step_3:Wait mismatch in session='sess-6bc41736fb1b47fabce2a422ec7768e1' at cursor=19: expected wait_kind='question', got wait_kind='prompt' (closed_reason=None); command was NOT sent. |
| first_divergence_tact | 1 |
| judge_invoked_for_absent_reply | False |

## Nested Findings (Multiplicity-1)

| fact_id | metric | slice_kind | tact | criterion_number | scope_kind | scope_id | model_call_id | check_flag | model_kind | status | classification | expected | actual | unit | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fact-c9f29ff2b1eda123` | chain | chain | 1 | n/a | session | sess-6bc41736fb1b47fabce2a422ec7768e1 | n/a | chain_divergence | candidate | fail | fact | n/a | n/a | n/a | Chain diverged at tact 1: turn_1:wait_mismatch_step_3:Wait mismatch in session='sess-6bc41736fb1b47fabce2a422ec7768e1' at cursor=19: expected wait_kind='question', got wait_kind='prompt' (closed_reason=None); command was NOT sent. |
| `fact-c04d7ed61f68cf6b` | fmt-json | format | n/a | n/a | session | sess-6bc41736fb1b47fabce2a422ec7768e1 | mc-2f81164cd2f2442f99d297800ac5d35a | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-2f81164cd2f2442f99d297800ac5d35a failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-b714f354a4f5ee98` | fmt-json | format | n/a | n/a | session | sess-6bc41736fb1b47fabce2a422ec7768e1 | mc-423308314071475fa60a2ac3d4449300 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-423308314071475fa60a2ac3d4449300 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-f2d8272697ee6870` | fmt-json | format | n/a | n/a | session | sess-6bc41736fb1b47fabce2a422ec7768e1 | mc-69206bfbdcb1481f92851ac611f275fb | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-69206bfbdcb1481f92851ac611f275fb failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-8a1e3025e0f7a712` | fmt-json | format | n/a | n/a | session | sess-6bc41736fb1b47fabce2a422ec7768e1 | mc-b5c1f75c33f2422190abebbd442eccc0 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-b5c1f75c33f2422190abebbd442eccc0 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-90423e02d86070ff` | fmt-json | format | n/a | n/a | session | sess-6bc41736fb1b47fabce2a422ec7768e1 | mc-ce3d1c28f1fa41478b3c578d8c33c828 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-ce3d1c28f1fa41478b3c578d8c33c828 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-1c157e511a5a1421` | fmt-json | format | n/a | n/a | session | sess-6bc41736fb1b47fabce2a422ec7768e1 | mc-d9b3ca3b4845432e806c99ab666c2851 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-d9b3ca3b4845432e806c99ab666c2851 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-a1db56285c576150` | fmt-schema | format | n/a | n/a | session | sess-6bc41736fb1b47fabce2a422ec7768e1 | mc-2f81164cd2f2442f99d297800ac5d35a | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-2f81164cd2f2442f99d297800ac5d35a failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-bc7c7ec917921d5d` | fmt-schema | format | n/a | n/a | session | sess-6bc41736fb1b47fabce2a422ec7768e1 | mc-423308314071475fa60a2ac3d4449300 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-423308314071475fa60a2ac3d4449300 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-93f7ef5851ddb096` | fmt-schema | format | n/a | n/a | session | sess-6bc41736fb1b47fabce2a422ec7768e1 | mc-69206bfbdcb1481f92851ac611f275fb | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-69206bfbdcb1481f92851ac611f275fb failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-2bfde46012a5d0ac` | fmt-schema | format | n/a | n/a | session | sess-6bc41736fb1b47fabce2a422ec7768e1 | mc-b5c1f75c33f2422190abebbd442eccc0 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-b5c1f75c33f2422190abebbd442eccc0 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-0c6c72115c49971d` | fmt-schema | format | n/a | n/a | session | sess-6bc41736fb1b47fabce2a422ec7768e1 | mc-ce3d1c28f1fa41478b3c578d8c33c828 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-ce3d1c28f1fa41478b3c578d8c33c828 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-ad5bb449f8c60fb5` | fmt-schema | format | n/a | n/a | session | sess-6bc41736fb1b47fabce2a422ec7768e1 | mc-d9b3ca3b4845432e806c99ab666c2851 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-d9b3ca3b4845432e806c99ab666c2851 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |

## Evidence & Provenance

### Finding `fact-c9f29ff2b1eda123` (chain)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** turn_1:wait_mismatch_step_3:Wait mismatch in session='sess-6bc41736fb1b47fabce2a422ec7768e1' at cursor=19: expected wait_kind='question', got wait_kind='prompt' (closed_reason=None); command was NOT sent.
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:sess-6bc41736fb1b47fabce2a422ec7768e1 | n/a | 3220f4a63867c2e06a77f4c73a398885 | n/a | n/a | 1 | n/a | n/a | n/a | n/a | n/a | n/a | bundles/chains__chain_03__default__r2 | 845470621f078dad7723acf41c4920a33b917a28d9147e3106ad242a3312cbce | n/a |


### Finding `fact-c04d7ed61f68cf6b` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c03eb987f3a34e4caddece42512d7fb2 | session:sess-6bc41736fb1b47fabce2a422ec7768e1 | 156 | 3220f4a63867c2e06a77f4c73a398885 | 6f4ecb228114803b | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/chains__chain_03__default__r2 | 845470621f078dad7723acf41c4920a33b917a28d9147e3106ad242a3312cbce | n/a |


### Finding `fact-b714f354a4f5ee98` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-4a64aaf696b8410cb0b5d46eae588381 | session:sess-6bc41736fb1b47fabce2a422ec7768e1 | 316 | 3220f4a63867c2e06a77f4c73a398885 | f11539722f3db6cc | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/chains__chain_03__default__r2 | 845470621f078dad7723acf41c4920a33b917a28d9147e3106ad242a3312cbce | n/a |


### Finding `fact-f2d8272697ee6870` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-1945a69c705b43bcb7e6dbeec9a47307 | session:sess-6bc41736fb1b47fabce2a422ec7768e1 | 71 | 3220f4a63867c2e06a77f4c73a398885 | eb61140295cc9fe6 | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/chains__chain_03__default__r2 | 845470621f078dad7723acf41c4920a33b917a28d9147e3106ad242a3312cbce | n/a |


### Finding `fact-8a1e3025e0f7a712` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-17fc1836087e42aa99167ac0b86ce24c | session:sess-6bc41736fb1b47fabce2a422ec7768e1 | 131 | 3220f4a63867c2e06a77f4c73a398885 | 280dc38558ab2579 | orchestrator | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/chains__chain_03__default__r2 | 845470621f078dad7723acf41c4920a33b917a28d9147e3106ad242a3312cbce | n/a |


### Finding `fact-90423e02d86070ff` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-da52b44fd76f4db3941722a32d553504 | session:sess-6bc41736fb1b47fabce2a422ec7768e1 | 46 | 3220f4a63867c2e06a77f4c73a398885 | 76f615387b7a5b59 | orchestrator | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/chains__chain_03__default__r2 | 845470621f078dad7723acf41c4920a33b917a28d9147e3106ad242a3312cbce | n/a |


### Finding `fact-1c157e511a5a1421` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c098442d59034d4a90b1ebb336f63058 | session:sess-6bc41736fb1b47fabce2a422ec7768e1 | 242 | 3220f4a63867c2e06a77f4c73a398885 | af948c495d8e7b88 | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/chains__chain_03__default__r2 | 845470621f078dad7723acf41c4920a33b917a28d9147e3106ad242a3312cbce | n/a |


### Finding `fact-a1db56285c576150` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c03eb987f3a34e4caddece42512d7fb2 | session:sess-6bc41736fb1b47fabce2a422ec7768e1 | 156 | 3220f4a63867c2e06a77f4c73a398885 | 6f4ecb228114803b | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/chains__chain_03__default__r2 | 845470621f078dad7723acf41c4920a33b917a28d9147e3106ad242a3312cbce | n/a |


### Finding `fact-bc7c7ec917921d5d` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-4a64aaf696b8410cb0b5d46eae588381 | session:sess-6bc41736fb1b47fabce2a422ec7768e1 | 316 | 3220f4a63867c2e06a77f4c73a398885 | f11539722f3db6cc | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/chains__chain_03__default__r2 | 845470621f078dad7723acf41c4920a33b917a28d9147e3106ad242a3312cbce | n/a |


### Finding `fact-93f7ef5851ddb096` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-1945a69c705b43bcb7e6dbeec9a47307 | session:sess-6bc41736fb1b47fabce2a422ec7768e1 | 71 | 3220f4a63867c2e06a77f4c73a398885 | eb61140295cc9fe6 | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/chains__chain_03__default__r2 | 845470621f078dad7723acf41c4920a33b917a28d9147e3106ad242a3312cbce | n/a |


### Finding `fact-2bfde46012a5d0ac` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-17fc1836087e42aa99167ac0b86ce24c | session:sess-6bc41736fb1b47fabce2a422ec7768e1 | 131 | 3220f4a63867c2e06a77f4c73a398885 | 280dc38558ab2579 | orchestrator | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/chains__chain_03__default__r2 | 845470621f078dad7723acf41c4920a33b917a28d9147e3106ad242a3312cbce | n/a |


### Finding `fact-0c6c72115c49971d` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-da52b44fd76f4db3941722a32d553504 | session:sess-6bc41736fb1b47fabce2a422ec7768e1 | 46 | 3220f4a63867c2e06a77f4c73a398885 | 76f615387b7a5b59 | orchestrator | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/chains__chain_03__default__r2 | 845470621f078dad7723acf41c4920a33b917a28d9147e3106ad242a3312cbce | n/a |


### Finding `fact-ad5bb449f8c60fb5` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c098442d59034d4a90b1ebb336f63058 | session:sess-6bc41736fb1b47fabce2a422ec7768e1 | 242 | 3220f4a63867c2e06a77f4c73a398885 | af948c495d8e7b88 | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/chains__chain_03__default__r2 | 845470621f078dad7723acf41c4920a33b917a28d9147e3106ad242a3312cbce | n/a |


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

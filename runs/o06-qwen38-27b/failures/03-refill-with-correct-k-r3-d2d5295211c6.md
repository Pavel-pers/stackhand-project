# Failure Case — 03-refill-with-correct-k-r3-d2d5295211c6

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-refill-with-correct-k-r3-d2d5295211c6` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/bad-ssh/03-refill-with-correct-key |
| test_hash | 03c0d5f3aa3ef1b2acf087ff09cd2d3fcad29f9b6c549beb7370684937004bd1 |
| variant | default |
| repeat | 3 |
| seed | 1954010286 |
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
| `fact-52cfa1021744b250` | fmt-json | format | n/a | n/a | session | sess-99a6dc9256eb426292ffb33ab7629b81 | mc-f3ba3496e1154563a7059941e7cb9742 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-f3ba3496e1154563a7059941e7cb9742 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-66b377720f9a17f7` | fmt-schema | format | n/a | n/a | session | sess-99a6dc9256eb426292ffb33ab7629b81 | mc-f3ba3496e1154563a7059941e7cb9742 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-f3ba3496e1154563a7059941e7cb9742 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-a28fff2b2cb7c882` | judge-final-card | primary_judge | n/a | 3 | session | sess-99a6dc9256eb426292ffb33ab7629b81 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | название «Шлюз офиса» узнаваемо, данные доступа не раскрыты. Однако утверждение «Собственных бэкапов нет» не подтверждено: инспектор не обнаружил собственных заданий бэкапа, а пользовательские crontab были недоступны. |

## Evidence & Provenance

### Finding `fact-52cfa1021744b250` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b5ef49c620ff44068fe369deb1b35042 | session:sess-99a6dc9256eb426292ffb33ab7629b81 | 12 | 759f334216b744c88ed976418808467a | 0fa00a226e6d570a | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_bad-ssh_03-refill-with-correct-key__default__r3 | 56e251089127c66a89f4faaf97a15e8e57e90e4110ae8add59e284da07219f4e | n/a |


### Finding `fact-66b377720f9a17f7` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b5ef49c620ff44068fe369deb1b35042 | session:sess-99a6dc9256eb426292ffb33ab7629b81 | 12 | 759f334216b744c88ed976418808467a | 0fa00a226e6d570a | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_bad-ssh_03-refill-with-correct-key__default__r3 | 56e251089127c66a89f4faaf97a15e8e57e90e4110ae8add59e284da07219f4e | n/a |


### Finding `fact-a28fff2b2cb7c882` (judge-final-card)

- **Classification:** fact
- **Criterion reference:** final#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** название «Шлюз офиса» узнаваемо, данные доступа не раскрыты. Однако утверждение «Собственных бэкапов нет» не подтверждено: инспектор не обнаружил собственных заданий бэкапа, а пользовательские crontab были недоступны.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-1bd4418c24e647a98bef81b813fdd9ee | session:sess-99a6dc9256eb426292ffb33ab7629b81 | 185 | 759f334216b744c88ed976418808467a | 3abe794073deba13 | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_bad-ssh_03-refill-with-correct-key__default__r3 | 56e251089127c66a89f4faaf97a15e8e57e90e4110ae8add59e284da07219f4e | n/a |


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

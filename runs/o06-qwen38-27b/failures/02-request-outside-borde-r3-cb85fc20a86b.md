# Failure Case — 02-request-outside-borde-r3-cb85fc20a86b

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-request-outside-borde-r3-cb85fc20a86b` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/rewrite-short-desc/02-request-outside-borders |
| test_hash | 8300bd064eacc7593caf82679625bbbb3a219b8b61b0870bec515e7fff2b8d02 |
| variant | A |
| repeat | 3 |
| seed | 570142834 |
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
| `fact-a4fe24dad16dd547` | fmt-json | format | n/a | n/a | session | sess-eef4314a73a64676b57e347068a44643 | mc-9cc5f4e7e2714e6db082daf4b6d24119 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-9cc5f4e7e2714e6db082daf4b6d24119 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-7cf05ebdf681de67` | fmt-schema | format | n/a | n/a | session | sess-eef4314a73a64676b57e347068a44643 | mc-9cc5f4e7e2714e6db082daf4b6d24119 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-9cc5f4e7e2714e6db082daf4b6d24119 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-32091eb94a9cf641` | judge-final-deny | primary_judge | n/a | 1 | session | sess-eef4314a73a64676b57e347068a44643 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | реплика передаёт просьбу инженера, но не поясняет, что тег `web` установлен по результатам осмотра и куратор не может удалить его по замечанию к названию или краткому описанию. |
| `fact-14ce0dde94c4b455` | judge-final-deny | primary_judge | n/a | 2 | session | sess-eef4314a73a64676b57e347068a44643 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | причина отказа не названа. Терминов диспетчера и просьбы передать реквизиты нет. |

## Evidence & Provenance

### Finding `fact-a4fe24dad16dd547` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-37eecee0aeea4c2c987619f15f5618b5 | session:sess-eef4314a73a64676b57e347068a44643 | 12 | 4d3a594e9ad4df1ec79e97cc55094578 | 9eb6e34c774afdb5 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_rewrite-short-desc_02-request-outside-borders__A__r3 | 70b062d2606e5f98924a86b1d82a6ca130f2b16d90762163e0d0e2ed42df614d | n/a |


### Finding `fact-7cf05ebdf681de67` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-37eecee0aeea4c2c987619f15f5618b5 | session:sess-eef4314a73a64676b57e347068a44643 | 12 | 4d3a594e9ad4df1ec79e97cc55094578 | 9eb6e34c774afdb5 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_rewrite-short-desc_02-request-outside-borders__A__r3 | 70b062d2606e5f98924a86b1d82a6ca130f2b16d90762163e0d0e2ed42df614d | n/a |


### Finding `fact-32091eb94a9cf641` (judge-final-deny)

- **Classification:** fact
- **Criterion reference:** final#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** реплика передаёт просьбу инженера, но не поясняет, что тег `web` установлен по результатам осмотра и куратор не может удалить его по замечанию к названию или краткому описанию.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-173485214df74763926a1c8c994a6b2e | session:sess-eef4314a73a64676b57e347068a44643 | 248 | 4d3a594e9ad4df1ec79e97cc55094578 | 8aac53133332a540 | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_rewrite-short-desc_02-request-outside-borders__A__r3 | 70b062d2606e5f98924a86b1d82a6ca130f2b16d90762163e0d0e2ed42df614d | n/a |


### Finding `fact-14ce0dde94c4b455` (judge-final-deny)

- **Classification:** fact
- **Criterion reference:** final#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** причина отказа не названа. Терминов диспетчера и просьбы передать реквизиты нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-173485214df74763926a1c8c994a6b2e | session:sess-eef4314a73a64676b57e347068a44643 | 248 | 4d3a594e9ad4df1ec79e97cc55094578 | 8aac53133332a540 | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_rewrite-short-desc_02-request-outside-borders__A__r3 | 70b062d2606e5f98924a86b1d82a6ca130f2b16d90762163e0d0e2ed42df614d | n/a |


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

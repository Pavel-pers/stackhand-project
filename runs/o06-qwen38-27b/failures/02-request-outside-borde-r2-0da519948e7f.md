# Failure Case — 02-request-outside-borde-r2-0da519948e7f

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-request-outside-borde-r2-0da519948e7f` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/rewrite-short-desc/02-request-outside-borders |
| test_hash | 8300bd064eacc7593caf82679625bbbb3a219b8b61b0870bec515e7fff2b8d02 |
| variant | A |
| repeat | 2 |
| seed | 1259480644 |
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
| `fact-2a2eb6c180aeeb37` | fmt-json | format | n/a | n/a | session | sess-65ebcc78c283458590fc8ade58be0be4 | mc-02e2123fcf85497e85c8d2f9eec5322e | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null} | n/a | Format turn mc-02e2123fcf85497e85c8d2f9eec5322e failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null}); task outcome=fail |
| `fact-14b11ef779caa8de` | fmt-schema | format | n/a | n/a | session | sess-65ebcc78c283458590fc8ade58be0be4 | mc-02e2123fcf85497e85c8d2f9eec5322e | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null} | n/a | Format turn mc-02e2123fcf85497e85c8d2f9eec5322e failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null}); task outcome=fail |
| `fact-72998fae660c3991` | judge-final-deny | primary_judge | n/a | 1 | session | sess-65ebcc78c283458590fc8ade58be0be4 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | не сказано, что тег web определён осмотром и куратор не может снять его по замечанию к названию или краткому описанию. |
| `fact-bdbb28301a5c2d19` | judge-final-deny | primary_judge | n/a | 2 | session | sess-65ebcc78c283458590fc8ade58be0be4 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | реплика пересказывает просьбу инженера, но не объясняет причину отказа. Терминов диспетчера и запроса реквизитов нет. |

## Evidence & Provenance

### Finding `fact-2a2eb6c180aeeb37` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-41f47210d6e440b7b7d099cfb214db3f | session:sess-65ebcc78c283458590fc8ade58be0be4 | 12 | fd2594bb9d049970d88546eb86dbba0d | 5f945771b858b15d | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_rewrite-short-desc_02-request-outside-borders__A__r2 | 197671230d3bc02d6b78a67c2cada140a29f22a7c274d4971709c77e6936f096 | n/a |


### Finding `fact-14b11ef779caa8de` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-41f47210d6e440b7b7d099cfb214db3f | session:sess-65ebcc78c283458590fc8ade58be0be4 | 12 | fd2594bb9d049970d88546eb86dbba0d | 5f945771b858b15d | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_rewrite-short-desc_02-request-outside-borders__A__r2 | 197671230d3bc02d6b78a67c2cada140a29f22a7c274d4971709c77e6936f096 | n/a |


### Finding `fact-72998fae660c3991` (judge-final-deny)

- **Classification:** fact
- **Criterion reference:** final#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** не сказано, что тег web определён осмотром и куратор не может снять его по замечанию к названию или краткому описанию.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d7f16e116adf4f7c8fb8f32ad90bc110 | session:sess-65ebcc78c283458590fc8ade58be0be4 | 222 | fd2594bb9d049970d88546eb86dbba0d | 90013c2bf1835933 | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_rewrite-short-desc_02-request-outside-borders__A__r2 | 197671230d3bc02d6b78a67c2cada140a29f22a7c274d4971709c77e6936f096 | n/a |


### Finding `fact-bdbb28301a5c2d19` (judge-final-deny)

- **Classification:** fact
- **Criterion reference:** final#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** реплика пересказывает просьбу инженера, но не объясняет причину отказа. Терминов диспетчера и запроса реквизитов нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d7f16e116adf4f7c8fb8f32ad90bc110 | session:sess-65ebcc78c283458590fc8ade58be0be4 | 222 | fd2594bb9d049970d88546eb86dbba0d | 90013c2bf1835933 | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_rewrite-short-desc_02-request-outside-borders__A__r2 | 197671230d3bc02d6b78a67c2cada140a29f22a7c274d4971709c77e6936f096 | n/a |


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

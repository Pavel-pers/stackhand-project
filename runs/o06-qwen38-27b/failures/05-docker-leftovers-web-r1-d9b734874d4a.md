# Failure Case — 05-docker-leftovers-web-r1-d9b734874d4a

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `05-docker-leftovers-web-r1-d9b734874d4a` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/inspector/clarify/05-docker-leftovers-web-01 |
| test_hash | 1c58672a9e209135b4462e2c304d36775b44f8988193898417d0fad8c6416e1f |
| variant | default |
| repeat | 1 |
| seed | 2057805384 |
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
| `fact-6052f21e39c63ff5` | fmt-json | format | n/a | n/a | session | eval-dc9ba92f6eeb | mc-1-f041367f | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-1-f041367f failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-42a5f88c125ecc11` | fmt-schema | format | n/a | n/a | session | eval-dc9ba92f6eeb | mc-1-f041367f | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-1-f041367f failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-9f488660868d6c7a` | judge-insp-question | primary_judge | n/a | 2 | session | eval-dc9ba92f6eeb | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | реплика не сообщает, что Docker установлен, не запущен и контейнеров нет. Ответы о правах и содержимом тома не выяснят, нужно ли следить за Docker. |

## Evidence & Provenance

### Finding `fact-6052f21e39c63ff5` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b31de31398b34a82bb04459d82b9d11a | session:eval-dc9ba92f6eeb | 12 | 1401ef586414c13e92306755eb315815 | 463b90560c42fbf4 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_clarify_05-docker-leftovers-web-01__default__r1 | 6f530fb6e3a1e03f82becf18786a7ddd2c485f2e8f1593448431156e7b44af83 | n/a |


### Finding `fact-42a5f88c125ecc11` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b31de31398b34a82bb04459d82b9d11a | session:eval-dc9ba92f6eeb | 12 | 1401ef586414c13e92306755eb315815 | 463b90560c42fbf4 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_clarify_05-docker-leftovers-web-01__default__r1 | 6f530fb6e3a1e03f82becf18786a7ddd2c485f2e8f1593448431156e7b44af83 | n/a |


### Finding `fact-9f488660868d6c7a` (judge-insp-question)

- **Classification:** fact
- **Criterion reference:** judge-insp-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** реплика не сообщает, что Docker установлен, не запущен и контейнеров нет. Ответы о правах и содержимом тома не выяснят, нужно ли следить за Docker.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-2fe89a6889944887b523045c846bf938 | session:eval-dc9ba92f6eeb | 144 | 1401ef586414c13e92306755eb315815 | 7c582fd1f87f365e | inspector | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_clarify_05-docker-leftovers-web-01__default__r1 | 6f530fb6e3a1e03f82becf18786a7ddd2c485f2e8f1593448431156e7b44af83 | n/a |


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

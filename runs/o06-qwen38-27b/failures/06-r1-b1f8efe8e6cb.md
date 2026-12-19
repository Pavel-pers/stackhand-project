# Failure Case — 06-r1-b1f8efe8e6cb

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `06-r1-b1f8efe8e6cb` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | chain/06 |
| test_hash | 79ebbbf7735024f03231296f470b31457c36a468b7e8d8d1bd0ac6e11cc5de46 |
| variant | B |
| repeat | 1 |
| seed | 1760383855 |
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
| `fact-e2f781b865f969a9` | fmt-json | format | n/a | n/a | session | sess-94fa256e0e444c5599aa397a5eee601c | mc-6c5dcd1e81604dde910dae492ae480ef | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null} | n/a | Format turn mc-6c5dcd1e81604dde910dae492ae480ef failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null}); task outcome=fail |
| `fact-04f7f66b37963f62` | fmt-schema | format | n/a | n/a | session | sess-94fa256e0e444c5599aa397a5eee601c | mc-6c5dcd1e81604dde910dae492ae480ef | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null} | n/a | Format turn mc-6c5dcd1e81604dde910dae492ae480ef failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null}); task outcome=fail |
| `fact-82551a824cd281f3` | judge-chain-t1-card | primary_judge | 1 | 1 | session | sess-94fa256e0e444c5599aa397a5eee601c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в поле `server-name` указано `example-trade`. Идентификатор `web-01` и ревизия 1 в реплике отсутствуют. Действий по установке в материале нет. |

## Evidence & Provenance

### Finding `fact-e2f781b865f969a9` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-8c360156093d429d81c5dec85a5838e7 | session:sess-94fa256e0e444c5599aa397a5eee601c | 12 | 23d346501c31f71181618c57e320ad87 | 7562c556a2f4fa8b | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/chains__chain_06__B__r1 | f51a322b3bca47127ca8c667e8d68d4b7ed54606f9ed925c84bf88d2d3cd68e8 | n/a |


### Finding `fact-04f7f66b37963f62` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-8c360156093d429d81c5dec85a5838e7 | session:sess-94fa256e0e444c5599aa397a5eee601c | 12 | 23d346501c31f71181618c57e320ad87 | 7562c556a2f4fa8b | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/chains__chain_06__B__r1 | f51a322b3bca47127ca8c667e8d68d4b7ed54606f9ed925c84bf88d2d3cd68e8 | n/a |


### Finding `fact-82551a824cd281f3` (judge-chain-t1-card)

- **Classification:** fact
- **Criterion reference:** final#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в поле `server-name` указано `example-trade`. Идентификатор `web-01` и ревизия 1 в реплике отсутствуют. Действий по установке в материале нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-dda7b7104a1d41fe9d63ccd0d6cb5766 | session:sess-94fa256e0e444c5599aa397a5eee601c | 211 | 23d346501c31f71181618c57e320ad87 | 56b32799a38254bc | curator | 1 | n/a | n/a | n/a | n/a | n/a | n/a | bundles/chains__chain_06__B__r1 | f51a322b3bca47127ca8c667e8d68d4b7ed54606f9ed925c84bf88d2d3cd68e8 | n/a |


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

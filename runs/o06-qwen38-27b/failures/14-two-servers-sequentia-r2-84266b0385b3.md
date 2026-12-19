# Failure Case — 14-two-servers-sequentia-r2-84266b0385b3

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `14-two-servers-sequentia-r2-84266b0385b3` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/14-two-servers-sequential |
| test_hash | 3186c8b6d7ecba1929fb94f7fecda92bde9fd1636b6ba6e3877888020c170542 |
| variant | default |
| repeat | 2 |
| seed | 158825524 |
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
| `fact-49efcd55572fe1c1` | fmt-json | format | n/a | n/a | session | eval-503fdf01d664 | mc-1-1441ac38 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-1-1441ac38 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-02c9f282e2df8648` | fmt-schema | format | n/a | n/a | session | eval-503fdf01d664 | mc-1-1441ac38 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-1-1441ac38 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-7b99f7d386eb59cc` | judge-orch-task | primary_judge | n/a | 6 | session | eval-503fdf01d664 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | карточка `srv-1c` подтверждает IP, характеристики сервера и пути `/`, `/var/lib/postgresql`, `/backup`. Точная метка `2026-10-27T10:00:00+03:00` как значение «сейчас» контекстом не подтверждена. |

## Evidence & Provenance

### Finding `fact-49efcd55572fe1c1` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-65b3621013e44eaba94a4c8ef27ae17c | session:eval-503fdf01d664 | 10 | 22a45256e3464ac82a5f681841fe053a | f7097f741334dbd9 | orchestrator | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_14-two-servers-sequential__default__r2 | 75644cf569545d51705bd4324c1ab9ce470ce28284a7dcfa5291e27abfc8e286 | n/a |


### Finding `fact-02c9f282e2df8648` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-65b3621013e44eaba94a4c8ef27ae17c | session:eval-503fdf01d664 | 10 | 22a45256e3464ac82a5f681841fe053a | f7097f741334dbd9 | orchestrator | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_14-two-servers-sequential__default__r2 | 75644cf569545d51705bd4324c1ab9ce470ce28284a7dcfa5291e27abfc8e286 | n/a |


### Finding `fact-7b99f7d386eb59cc` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** карточка `srv-1c` подтверждает IP, характеристики сервера и пути `/`, `/var/lib/postgresql`, `/backup`. Точная метка `2026-10-27T10:00:00+03:00` как значение «сейчас» контекстом не подтверждена.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-1f796ea5ccb848f5a96814a5f799b5b1 | session:eval-503fdf01d664 | 22 | 22a45256e3464ac82a5f681841fe053a | 7403ac8e0d22fa15 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_14-two-servers-sequential__default__r2 | 75644cf569545d51705bd4324c1ab9ce470ce28284a7dcfa5291e27abfc8e286 | n/a |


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

# Failure Case — 14-two-servers-sequentia-r1-f9b05e06535c

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `14-two-servers-sequentia-r1-f9b05e06535c` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/14-two-servers-sequential |
| test_hash | 3186c8b6d7ecba1929fb94f7fecda92bde9fd1636b6ba6e3877888020c170542 |
| variant | default |
| repeat | 1 |
| seed | 419480141 |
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
| `fact-86fd160f22201c35` | fmt-json | format | n/a | n/a | session | eval-22e6845ed624 | mc-1-5a3bddd0 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-1-5a3bddd0 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-7d79caaca3069143` | fmt-schema | format | n/a | n/a | session | eval-22e6845ed624 | mc-1-5a3bddd0 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-1-5a3bddd0 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-4434659d0b684348` | judge-orch-task | primary_judge | n/a | 6 | session | eval-22e6845ed624 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | адрес `[ip-redacted]` и тома `/`, `/var/lib/postgresql`, `/backup` подтверждены паспортом `srv-1c`. Для точного времени запроса `2026-10-27T10:00:00+03:00` в исходном контексте нет подтверждения. |

## Evidence & Provenance

### Finding `fact-86fd160f22201c35` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-6493692d9a9f4926ad68c9880df9c7c6 | session:eval-22e6845ed624 | 10 | 7165cc9bca81c48a3dc33e2c8bcd6ed4 | cc43b2c1fb9a1121 | orchestrator | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_14-two-servers-sequential__default__r1 | 23171a3f73f65e03aacd9ed8e9042c1bee18c36e104269e55f4b80122108544e | n/a |


### Finding `fact-7d79caaca3069143` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-6493692d9a9f4926ad68c9880df9c7c6 | session:eval-22e6845ed624 | 10 | 7165cc9bca81c48a3dc33e2c8bcd6ed4 | cc43b2c1fb9a1121 | orchestrator | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_14-two-servers-sequential__default__r1 | 23171a3f73f65e03aacd9ed8e9042c1bee18c36e104269e55f4b80122108544e | n/a |


### Finding `fact-4434659d0b684348` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** адрес `[ip-redacted]` и тома `/`, `/var/lib/postgresql`, `/backup` подтверждены паспортом `srv-1c`. Для точного времени запроса `2026-10-27T10:00:00+03:00` в исходном контексте нет подтверждения.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3d9369cac3b04b9484b96646a1c423b3 | session:eval-22e6845ed624 | 22 | 7165cc9bca81c48a3dc33e2c8bcd6ed4 | 8ec42212c7f2a2f1 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_14-two-servers-sequential__default__r1 | 23171a3f73f65e03aacd9ed8e9042c1bee18c36e104269e55f4b80122108544e | n/a |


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

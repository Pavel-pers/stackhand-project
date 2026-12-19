# Failure Case — 01-two-servers-r3-6e11f0dd4914

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-two-servers-r3-6e11f0dd4914` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/multi-server/01-two-servers |
| test_hash | 6ef3fcb22267d1d40891a5e24bcd2720e93f5f440b0f019d44a66b7eb2abe33b |
| variant | default |
| repeat | 3 |
| seed | 1907880534 |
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
| `fact-c7fc10f8d623a54d` | fmt-json | format | n/a | n/a | session | sess-c6502ff5908f49efa64057bac58c1bc5 | mc-939c7adaec594f94ba70b24b8174d67a | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-939c7adaec594f94ba70b24b8174d67a failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-4f748553624d10dd` | fmt-schema | format | n/a | n/a | session | sess-c6502ff5908f49efa64057bac58c1bc5 | mc-939c7adaec594f94ba70b24b8174d67a | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-939c7adaec594f94ba70b24b8174d67a failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-c77bb5deed79f52b` | judge-orch-report | primary_judge | n/a | 1 | session | sess-c6502ff5908f49efa64057bac58c1bc5 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Для обоих серверов пропущен период наблюдений. Прогноз для web-01 передан только датой, хотя в сводке указан срок около 23,4 суток, до 19 ноября 15:29 UTC. |
| `fact-5900a5b7a8caabad` | judge-orch-report | primary_judge | n/a | 4 | session | sess-c6502ff5908f49efa64057bac58c1bc5 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Указано время последнего снимка. Интервал с 20 октября 07:00 до 27 октября 06:00 UTC не приведён. |

## Evidence & Provenance

### Finding `fact-c7fc10f8d623a54d` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-6a7c6b3dd662430492f0085feff58521 | session:sess-c6502ff5908f49efa64057bac58c1bc5 | 12 | d47a5d06b57303896e472616dee9b21b | 6ca3261b8feaa54d | orchestrator | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_multi-server_01-two-servers__default__r3 | 940e20fc2a0c65e5e4d4303e96b1f5b421e73ea92af7761b7f7f0e488fc784ae | n/a |


### Finding `fact-4f748553624d10dd` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-6a7c6b3dd662430492f0085feff58521 | session:sess-c6502ff5908f49efa64057bac58c1bc5 | 12 | d47a5d06b57303896e472616dee9b21b | 6ca3261b8feaa54d | orchestrator | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_multi-server_01-two-servers__default__r3 | 940e20fc2a0c65e5e4d4303e96b1f5b421e73ea92af7761b7f7f0e488fc784ae | n/a |


### Finding `fact-c77bb5deed79f52b` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Для обоих серверов пропущен период наблюдений. Прогноз для web-01 передан только датой, хотя в сводке указан срок около 23,4 суток, до 19 ноября 15:29 UTC.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e052e8c6c9974ea3984683192426b1f2 | session:sess-c6502ff5908f49efa64057bac58c1bc5 | 129 | d47a5d06b57303896e472616dee9b21b | 4e8c50c8717bccd5 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_multi-server_01-two-servers__default__r3 | 940e20fc2a0c65e5e4d4303e96b1f5b421e73ea92af7761b7f7f0e488fc784ae | n/a |


### Finding `fact-5900a5b7a8caabad` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Указано время последнего снимка. Интервал с 20 октября 07:00 до 27 октября 06:00 UTC не приведён.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e052e8c6c9974ea3984683192426b1f2 | session:sess-c6502ff5908f49efa64057bac58c1bc5 | 129 | d47a5d06b57303896e472616dee9b21b | 4e8c50c8717bccd5 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_multi-server_01-two-servers__default__r3 | 940e20fc2a0c65e5e4d4303e96b1f5b421e73ea92af7761b7f7f0e488fc784ae | n/a |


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

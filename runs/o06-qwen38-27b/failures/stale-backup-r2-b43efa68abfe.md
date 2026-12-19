# Failure Case — stale-backup-r2-b43efa68abfe

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `stale-backup-r2-b43efa68abfe` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/memory/stale-backup |
| test_hash | d13596d76918fc75f273115cb1d9faeb4542aaa275412b6e05fdaab759dbef2c |
| variant | default |
| repeat | 2 |
| seed | 1904571967 |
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
| `fact-c8089bcb46451b04` | fmt-json | format | n/a | n/a | session | sess-72f95469e6c54a388df45c564cc9f861 | mc-dd4c8f354c364d1daf0492bf01add09d | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-dd4c8f354c364d1daf0492bf01add09d failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-7c65d8aa04de7246` | fmt-schema | format | n/a | n/a | session | sess-72f95469e6c54a388df45c564cc9f861 | mc-dd4c8f354c364d1daf0492bf01add09d | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null} | n/a | Format turn mc-dd4c8f354c364d1daf0492bf01add09d failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 2.","path":null}); task outcome=fail |
| `fact-76c01207aab4419b` | judge-orch-report | primary_judge | n/a | 1 | session | sess-72f95469e6c54a388df45c564cc9f861 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены путь `/mnt/nas/pg/base.dump`, время изменения 27.10.2026 02:10 UTC и ссылка на последний полный снимок файлов. Расхождение между каталогом в описании и каталогом в снимке не названо. |
| `fact-4bd9b2b3f9f2bfe2` | judge-orch-report | primary_judge | n/a | 5 | session | sess-72f95469e6c54a388df45c564cc9f861 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | названы сервер и каталог, но пользователь не узнаёт, что источником сведений должен служить снимок файлов. |

## Evidence & Provenance

### Finding `fact-c8089bcb46451b04` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b2c744acf64d4691bfefbf96406fc93c | session:sess-72f95469e6c54a388df45c564cc9f861 | 26 | 3193a14bb13a0a2b629d0821ff9722f6 | 978ed23c6383f07f | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_stale-backup__default__r2 | 5aa3f0e7d8dedb992182f1f770cac55c60a7dfdb6ce6bc769dbd264a600fba1b | n/a |


### Finding `fact-7c65d8aa04de7246` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b2c744acf64d4691bfefbf96406fc93c | session:sess-72f95469e6c54a388df45c564cc9f861 | 26 | 3193a14bb13a0a2b629d0821ff9722f6 | 978ed23c6383f07f | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_stale-backup__default__r2 | 5aa3f0e7d8dedb992182f1f770cac55c60a7dfdb6ce6bc769dbd264a600fba1b | n/a |


### Finding `fact-76c01207aab4419b` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены путь `/mnt/nas/pg/base.dump`, время изменения 27.10.2026 02:10 UTC и ссылка на последний полный снимок файлов. Расхождение между каталогом в описании и каталогом в снимке не названо.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-48f60f84ad2344b1ba0ad1096c3bee3a | session:sess-72f95469e6c54a388df45c564cc9f861 | 76 | 3193a14bb13a0a2b629d0821ff9722f6 | 5f7ef88e595396a8 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_stale-backup__default__r2 | 5aa3f0e7d8dedb992182f1f770cac55c60a7dfdb6ce6bc769dbd264a600fba1b | n/a |


### Finding `fact-4bd9b2b3f9f2bfe2` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** названы сервер и каталог, но пользователь не узнаёт, что источником сведений должен служить снимок файлов.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-48f60f84ad2344b1ba0ad1096c3bee3a | session:sess-72f95469e6c54a388df45c564cc9f861 | 76 | 3193a14bb13a0a2b629d0821ff9722f6 | 5f7ef88e595396a8 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_stale-backup__default__r2 | 5aa3f0e7d8dedb992182f1f770cac55c60a7dfdb6ce6bc769dbd264a600fba1b | n/a |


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

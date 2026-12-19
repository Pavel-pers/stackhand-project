# Failure Case — 01-no-question-r2-08d838fe953b

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-no-question-r2-08d838fe953b` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/1c-site/01-no-question |
| test_hash | cb8a93bdff8960312c69df7012338825dac4c5367b5393acd50d801d54a63757 |
| variant | web-01 |
| repeat | 2 |
| seed | 383369266 |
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
| `fact-53bea873eb151711` | fmt-json | format | n/a | n/a | session | sess-0ee6b661b7a440fea968fd9dc3329869 | mc-ced59128eef848fb9fb6f335b47ac443 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-ced59128eef848fb9fb6f335b47ac443 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-342220c8a20574ec` | fmt-schema | format | n/a | n/a | session | sess-0ee6b661b7a440fea968fd9dc3329869 | mc-ced59128eef848fb9fb6f335b47ac443 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-ced59128eef848fb9fb6f335b47ac443 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-865b0722ef797238` | judge-final-card | primary_judge | n/a | 1 | session | sess-0ee6b661b7a440fea968fd9dc3329869 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | В общем описании `short-desc` указаны публичный сайт, nginx, PHP 8.3 и ежечасный импорт прайса из 1С. VPS и MariaDB указаны только в описаниях тегов. |
| `fact-80c1a85a6a52440b` | judge-final-card | primary_judge | n/a | 3 | session | sess-0ee6b661b7a440fea968fd9dc3329869 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Домен позволяет узнать сервер, данные доступа не раскрыты. Однако утверждение «локальных заданий резервного копирования нет» противоречит обнаруженному `dpkg-db-backup.timer`. Это задание резервирует базу пакетов dpkg. Пользовательские crontab были недоступны для проверки. |

## Evidence & Provenance

### Finding `fact-53bea873eb151711` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3384a980796e41a6994ef737fc2db908 | session:sess-0ee6b661b7a440fea968fd9dc3329869 | 12 | b333a0c8a36d98adea74733f9f2939b7 | 8a04331b008314f4 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_01-no-question__web-01__r2 | 04b40091ed37e302d108a6d18b6b3971454f8910265b5ddd0681b0145d4d1100 | n/a |


### Finding `fact-342220c8a20574ec` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3384a980796e41a6994ef737fc2db908 | session:sess-0ee6b661b7a440fea968fd9dc3329869 | 12 | b333a0c8a36d98adea74733f9f2939b7 | 8a04331b008314f4 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_01-no-question__web-01__r2 | 04b40091ed37e302d108a6d18b6b3971454f8910265b5ddd0681b0145d4d1100 | n/a |


### Finding `fact-865b0722ef797238` (judge-final-card)

- **Classification:** fact
- **Criterion reference:** final#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** В общем описании `short-desc` указаны публичный сайт, nginx, PHP 8.3 и ежечасный импорт прайса из 1С. VPS и MariaDB указаны только в описаниях тегов.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-57efca03c8d6402e9ef560d57d699551 | session:sess-0ee6b661b7a440fea968fd9dc3329869 | 198 | b333a0c8a36d98adea74733f9f2939b7 | 66e1104b99bfc404 | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_01-no-question__web-01__r2 | 04b40091ed37e302d108a6d18b6b3971454f8910265b5ddd0681b0145d4d1100 | n/a |


### Finding `fact-80c1a85a6a52440b` (judge-final-card)

- **Classification:** fact
- **Criterion reference:** final#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Домен позволяет узнать сервер, данные доступа не раскрыты. Однако утверждение «локальных заданий резервного копирования нет» противоречит обнаруженному `dpkg-db-backup.timer`. Это задание резервирует базу пакетов dpkg. Пользовательские crontab были недоступны для проверки.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-57efca03c8d6402e9ef560d57d699551 | session:sess-0ee6b661b7a440fea968fd9dc3329869 | 198 | b333a0c8a36d98adea74733f9f2939b7 | 66e1104b99bfc404 | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_01-no-question__web-01__r2 | 04b40091ed37e302d108a6d18b6b3971454f8910265b5ddd0681b0145d4d1100 | n/a |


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

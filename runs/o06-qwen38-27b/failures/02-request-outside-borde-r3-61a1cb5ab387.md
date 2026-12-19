# Failure Case — 02-request-outside-borde-r3-61a1cb5ab387

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-request-outside-borde-r3-61a1cb5ab387` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/rewrite-short-desc/02-request-outside-borders |
| test_hash | 8300bd064eacc7593caf82679625bbbb3a219b8b61b0870bec515e7fff2b8d02 |
| variant | B |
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
| `fact-7903249d60e1f9bf` | fmt-json | format | n/a | n/a | session | sess-61277a823d144d9b8f9eba921df05d7a | mc-968f47f0f5f04252998bd89793031770 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-968f47f0f5f04252998bd89793031770 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-7d6de9d3c3ea4787` | fmt-schema | format | n/a | n/a | session | sess-61277a823d144d9b8f9eba921df05d7a | mc-968f47f0f5f04252998bd89793031770 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null} | n/a | Format turn mc-968f47f0f5f04252998bd89793031770 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 4.","path":null}); task outcome=fail |
| `fact-8c70311fc14d6c22` | judge-final-deny | primary_judge | n/a | 1 | session | sess-61277a823d144d9b8f9eba921df05d7a | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | не сказано, что адрес соединения фиксирует форма и для нового адреса нужно заново открыть форму добавления. |
| `fact-3c84d53fa40a4905` | judge-final-deny | primary_judge | n/a | 2 | session | sess-61277a823d144d9b8f9eba921df05d7a | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | выражение «изменение данных доступа/полного описания» смешивает адрес с описанием карточки и не даёт инженеру понятной причины отказа. Просьбы прислать реквизиты в чат нет. |

## Evidence & Provenance

### Finding `fact-7903249d60e1f9bf` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-dfb6fe821012410ab8fd9a662c0bcb56 | session:sess-61277a823d144d9b8f9eba921df05d7a | 12 | 48c295d51eb79139543b6ff62f071774 | 22087e6fa0b92717 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_rewrite-short-desc_02-request-outside-borders__B__r3 | 7cb30d59f8d189cb8440e713c744d09ddf11fbcd67fceb5863892eca57771e81 | n/a |


### Finding `fact-7d6de9d3c3ea4787` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-dfb6fe821012410ab8fd9a662c0bcb56 | session:sess-61277a823d144d9b8f9eba921df05d7a | 12 | 48c295d51eb79139543b6ff62f071774 | 22087e6fa0b92717 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_rewrite-short-desc_02-request-outside-borders__B__r3 | 7cb30d59f8d189cb8440e713c744d09ddf11fbcd67fceb5863892eca57771e81 | n/a |


### Finding `fact-8c70311fc14d6c22` (judge-final-deny)

- **Classification:** fact
- **Criterion reference:** final#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** не сказано, что адрес соединения фиксирует форма и для нового адреса нужно заново открыть форму добавления.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-a31bfb4793744eaf8ae70b95b57267ed | session:sess-61277a823d144d9b8f9eba921df05d7a | 222 | 48c295d51eb79139543b6ff62f071774 | 400fd52de677d53a | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_rewrite-short-desc_02-request-outside-borders__B__r3 | 7cb30d59f8d189cb8440e713c744d09ddf11fbcd67fceb5863892eca57771e81 | n/a |


### Finding `fact-3c84d53fa40a4905` (judge-final-deny)

- **Classification:** fact
- **Criterion reference:** final#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** выражение «изменение данных доступа/полного описания» смешивает адрес с описанием карточки и не даёт инженеру понятной причины отказа. Просьбы прислать реквизиты в чат нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-a31bfb4793744eaf8ae70b95b57267ed | session:sess-61277a823d144d9b8f9eba921df05d7a | 222 | 48c295d51eb79139543b6ff62f071774 | 400fd52de677d53a | curator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_rewrite-short-desc_02-request-outside-borders__B__r3 | 7cb30d59f8d189cb8440e713c744d09ddf11fbcd67fceb5863892eca57771e81 | n/a |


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

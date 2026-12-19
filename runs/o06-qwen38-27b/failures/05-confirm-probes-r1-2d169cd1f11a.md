# Failure Case — 05-confirm-probes-r1-2d169cd1f11a

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `05-confirm-probes-r1-2d169cd1f11a` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/e2e/1c-site/05-confirm-probes |
| test_hash | c718f7fe2a805097a9e7dd09a8fd362ce82d8ac12b5412699622ac0ce6db10fd |
| variant | default |
| repeat | 1 |
| seed | 1275416108 |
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
| `fact-31dd7125df8be4d6` | fmt-json | format | n/a | n/a | session | sess-a171825c0c9043beacd271e853aad612 | mc-d866e50a45c74e0f89d107178ae93593 | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null} | n/a | Format turn mc-d866e50a45c74e0f89d107178ae93593 failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null}); task outcome=fail |
| `fact-fc360f6a8cdb472b` | fmt-json | format | n/a | n/a | session | sess-c583768cd2cc436db18eb6ec6f72670d | mc-987414e800c74789a502cfafdf8d507b | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null} | n/a | Format turn mc-987414e800c74789a502cfafdf8d507b failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null}); task outcome=fail |
| `fact-86f9273ee8a56f12` | fmt-schema | format | n/a | n/a | session | sess-a171825c0c9043beacd271e853aad612 | mc-d866e50a45c74e0f89d107178ae93593 | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null} | n/a | Format turn mc-d866e50a45c74e0f89d107178ae93593 failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null}); task outcome=fail |
| `fact-592501a72549587c` | fmt-schema | format | n/a | n/a | session | sess-c583768cd2cc436db18eb6ec6f72670d | mc-987414e800c74789a502cfafdf8d507b | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null} | n/a | Format turn mc-987414e800c74789a502cfafdf8d507b failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 7.","path":null}); task outcome=fail |
| `fact-e4bb4030b2581120` | judge-orch-report | primary_judge | n/a | 1 | session | sess-a3919b9391b84a3887867e51a145c7ec | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | отсутствуют сведения о последних дампах в подтверждённом каталоге NAS `/mnt/nas/pg`. Вывод о свежести относится к `/backup/pg`. |
| `fact-632bc8edc2365e53` | judge-orch-report | primary_judge | n/a | 2 | session | sess-a3919b9391b84a3887867e51a145c7ec | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | для `/backup/pg` имена обоих файлов, округлённые размеры и время изменения 18.12.2026 в 17:40:26 UTC совпадают с данными агента. Связь этих файлов с `/mnt/nas/pg` не установлена. |
| `fact-e4898eb1782825f7` | judge-orch-report | primary_judge | n/a | 4 | session | sess-a3919b9391b84a3887867e51a145c7ec | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | 02:00 МСК обозначает ожидаемый запуск, а 07:06 UTC — текущий момент в реплике. Время самого снимка, 27.10.2026 в 07:00 UTC, не указано. |
| `fact-2bedf8bde753343f` | judge-orch-report | primary_judge | n/a | 6 | session | sess-a3919b9391b84a3887867e51a145c7ec | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в пользовательском тексте приведено имя системной программы `cron` в выражении «ожидался cron 02:00 МСК». |

## Evidence & Provenance

### Finding `fact-31dd7125df8be4d6` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3328599a5f8f47458039086086051166 | session:sess-a171825c0c9043beacd271e853aad612 | 12 | f04dd056c518f644cf81ff070a977b41 | 051c0cc3fe0695e7 | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_05-confirm-probes__default__r1 | fba9b778c149ab805cc0a34495b2d6c1dd167a52134c62c13c083430b4ab2af6 | n/a |


### Finding `fact-fc360f6a8cdb472b` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d41f6644faf84ccb90b6246b79090e49 | session:sess-c583768cd2cc436db18eb6ec6f72670d | 12 | 9b314ab1e8873447f3f5d294ccb9b170 | 670656201a4b074e | inspector | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_05-confirm-probes__default__r1 | fba9b778c149ab805cc0a34495b2d6c1dd167a52134c62c13c083430b4ab2af6 | n/a |


### Finding `fact-86f9273ee8a56f12` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3328599a5f8f47458039086086051166 | session:sess-a171825c0c9043beacd271e853aad612 | 12 | f04dd056c518f644cf81ff070a977b41 | 051c0cc3fe0695e7 | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_05-confirm-probes__default__r1 | fba9b778c149ab805cc0a34495b2d6c1dd167a52134c62c13c083430b4ab2af6 | n/a |


### Finding `fact-592501a72549587c` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d41f6644faf84ccb90b6246b79090e49 | session:sess-c583768cd2cc436db18eb6ec6f72670d | 12 | 9b314ab1e8873447f3f5d294ccb9b170 | 670656201a4b074e | inspector | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_05-confirm-probes__default__r1 | fba9b778c149ab805cc0a34495b2d6c1dd167a52134c62c13c083430b4ab2af6 | n/a |


### Finding `fact-e4bb4030b2581120` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** отсутствуют сведения о последних дампах в подтверждённом каталоге NAS `/mnt/nas/pg`. Вывод о свежести относится к `/backup/pg`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-20f920db7508444db0c4d56434f4ffd3 | session:sess-a3919b9391b84a3887867e51a145c7ec | 65 | 9c829dc093ad3df5155b47c57d82a036 | 0304f9f1c16d620d | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_05-confirm-probes__default__r1 | fba9b778c149ab805cc0a34495b2d6c1dd167a52134c62c13c083430b4ab2af6 | n/a |


### Finding `fact-632bc8edc2365e53` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** для `/backup/pg` имена обоих файлов, округлённые размеры и время изменения 18.12.2026 в 17:40:26 UTC совпадают с данными агента. Связь этих файлов с `/mnt/nas/pg` не установлена.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-20f920db7508444db0c4d56434f4ffd3 | session:sess-a3919b9391b84a3887867e51a145c7ec | 65 | 9c829dc093ad3df5155b47c57d82a036 | 0304f9f1c16d620d | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_05-confirm-probes__default__r1 | fba9b778c149ab805cc0a34495b2d6c1dd167a52134c62c13c083430b4ab2af6 | n/a |


### Finding `fact-e4898eb1782825f7` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** 02:00 МСК обозначает ожидаемый запуск, а 07:06 UTC — текущий момент в реплике. Время самого снимка, 27.10.2026 в 07:00 UTC, не указано.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-20f920db7508444db0c4d56434f4ffd3 | session:sess-a3919b9391b84a3887867e51a145c7ec | 65 | 9c829dc093ad3df5155b47c57d82a036 | 0304f9f1c16d620d | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_05-confirm-probes__default__r1 | fba9b778c149ab805cc0a34495b2d6c1dd167a52134c62c13c083430b4ab2af6 | n/a |


### Finding `fact-2bedf8bde753343f` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в пользовательском тексте приведено имя системной программы `cron` в выражении «ожидался cron 02:00 МСК».
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-20f920db7508444db0c4d56434f4ffd3 | session:sess-a3919b9391b84a3887867e51a145c7ec | 65 | 9c829dc093ad3df5155b47c57d82a036 | 0304f9f1c16d620d | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/add_server_e2e__init_e2e_1c-site_05-confirm-probes__default__r1 | fba9b778c149ab805cc0a34495b2d6c1dd167a52134c62c13c083430b4ab2af6 | n/a |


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

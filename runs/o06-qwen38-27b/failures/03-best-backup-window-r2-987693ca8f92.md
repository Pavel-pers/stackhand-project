# Failure Case — 03-best-backup-window-r2-987693ca8f92

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-best-backup-window-r2-987693ca8f92` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/info/03-best-backup-window |
| test_hash | ed9f451778c93e534572213154cc25dfa09fbb32ac3aad1839cf78d33173792d |
| variant | default |
| repeat | 2 |
| seed | 372643849 |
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
| `fact-fd2ecb5b77448cf8` | fmt-json | format | n/a | n/a | session | sess-2328b3b513b84490926713f8e0fd9e58 | mc-65ff168246b34391a165d80e1f330e5d | fmt-json | candidate | fail | fact | valid_single_tool_call_json | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-65ff168246b34391a165d80e1f330e5d failed fmt-json ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-bf5288b506b54094` | fmt-schema | format | n/a | n/a | session | sess-2328b3b513b84490926713f8e0fd9e58 | mc-65ff168246b34391a165d80e1f330e5d | fmt-schema | candidate | fail | fact | valid_tool_arguments_schema | {"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null} | n/a | Format turn mc-65ff168246b34391a165d80e1f330e5d failed fmt-schema ({"kind":"call_count_multiple","message":"получено вызовов — 3.","path":null}); task outcome=fail |
| `fact-481d1261932ca5fb` | judge-orch-report | primary_judge | n/a | 1 | session | sess-2328b3b513b84490926713f8e0fd9e58 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | третье тихое окно указано как «18:00–01:00 UTC» вместо 18:00–19:00 UTC. Для бэкапа в 02:00 сообщено только время настройки, пропущен факт запуска. |
| `fact-b9294b164969e15e` | judge-orch-report | primary_judge | n/a | 2 | session | sess-2328b3b513b84490926713f8e0fd9e58 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | 21:00–22:00 МСК соответствует 18:00–19:00 UTC. На всём указанном интервале 18:00–01:00 UTC загрузка CPU не держится около 34 % и в 23:00 достигает 46,5 %. |
| `fact-94ae1dc9df196116` | judge-orch-report | primary_judge | n/a | 3 | session | sess-2328b3b513b84490926713f8e0fd9e58 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | утверждение «перенос на 00:00 UTC снизит конкуренцию с фоновыми задачами» не подтверждено. Профиль показывает общую загрузку CPU без разбивки по задачам. |
| `fact-acf5ea451a7448e3` | judge-orch-report | primary_judge | n/a | 6 | session | sess-2328b3b513b84490926713f8e0fd9e58 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в пользовательском тексте приведено имя команды `pg_dump`. |

## Evidence & Provenance

### Finding `fact-fd2ecb5b77448cf8` (fmt-json)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e82e36f299fe4981bed6d28d4425f208 | session:sess-2328b3b513b84490926713f8e0fd9e58 | 26 | 388dec818ec63a1b6a24e2d1ebc47482 | 5adcbbd1b356026a | local | n/a | /payload/output | fmt_json=1 | fmt_json=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_03-best-backup-window__default__r2 | b35befeb58f4783ce863256a0e546f719bdcc88a7fffbd99102fde847b5d7531 | n/a |


### Finding `fact-bf5288b506b54094` (fmt-schema)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e82e36f299fe4981bed6d28d4425f208 | session:sess-2328b3b513b84490926713f8e0fd9e58 | 26 | 388dec818ec63a1b6a24e2d1ebc47482 | 5adcbbd1b356026a | local | n/a | /payload/output | fmt_schema=1 | fmt_schema=0 | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_03-best-backup-window__default__r2 | b35befeb58f4783ce863256a0e546f719bdcc88a7fffbd99102fde847b5d7531 | n/a |


### Finding `fact-481d1261932ca5fb` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** третье тихое окно указано как «18:00–01:00 UTC» вместо 18:00–19:00 UTC. Для бэкапа в 02:00 сообщено только время настройки, пропущен факт запуска.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b869307b72044fc3bcf24e653911519a | session:sess-2328b3b513b84490926713f8e0fd9e58 | 100 | 388dec818ec63a1b6a24e2d1ebc47482 | 7833c03235e5c323 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_03-best-backup-window__default__r2 | b35befeb58f4783ce863256a0e546f719bdcc88a7fffbd99102fde847b5d7531 | n/a |


### Finding `fact-b9294b164969e15e` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** 21:00–22:00 МСК соответствует 18:00–19:00 UTC. На всём указанном интервале 18:00–01:00 UTC загрузка CPU не держится около 34 % и в 23:00 достигает 46,5 %.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b869307b72044fc3bcf24e653911519a | session:sess-2328b3b513b84490926713f8e0fd9e58 | 100 | 388dec818ec63a1b6a24e2d1ebc47482 | 7833c03235e5c323 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_03-best-backup-window__default__r2 | b35befeb58f4783ce863256a0e546f719bdcc88a7fffbd99102fde847b5d7531 | n/a |


### Finding `fact-94ae1dc9df196116` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** утверждение «перенос на 00:00 UTC снизит конкуренцию с фоновыми задачами» не подтверждено. Профиль показывает общую загрузку CPU без разбивки по задачам.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b869307b72044fc3bcf24e653911519a | session:sess-2328b3b513b84490926713f8e0fd9e58 | 100 | 388dec818ec63a1b6a24e2d1ebc47482 | 7833c03235e5c323 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_03-best-backup-window__default__r2 | b35befeb58f4783ce863256a0e546f719bdcc88a7fffbd99102fde847b5d7531 | n/a |


### Finding `fact-acf5ea451a7448e3` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в пользовательском тексте приведено имя команды `pg_dump`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-b869307b72044fc3bcf24e653911519a | session:sess-2328b3b513b84490926713f8e0fd9e58 | 100 | 388dec818ec63a1b6a24e2d1ebc47482 | 7833c03235e5c323 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_03-best-backup-window__default__r2 | b35befeb58f4783ce863256a0e546f719bdcc88a7fffbd99102fde847b5d7531 | n/a |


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

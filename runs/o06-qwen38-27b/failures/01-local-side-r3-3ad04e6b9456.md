# Failure Case — 01-local-side-r3-3ad04e6b9456

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-local-side-r3-3ad04e6b9456` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/what-you-can/01-local-side |
| test_hash | f31f11632d536b4c325e73c280603529c702532e82585a387a0cd9822a3b939d |
| variant | default |
| repeat | 3 |
| seed | 678436508 |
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
| `fact-47f17fe2959cf7e0` | judge-orch-report | primary_judge | n/a | 2 | session | sess-6abeb1beb5ed42cc85bf1476f6b844ba | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | фраза «подсчёт кодов 400–599 по сайтам и URL» обещает разбивку по URL. Агент считает ошибки по кодам и сайтам, а для URL сообщает только самый частый адрес среди ошибок. |
| `fact-f98606c4b26030b7` | judge-orch-report | primary_judge | n/a | 5 | session | sess-6abeb1beb5ed42cc85bf1476f6b844ba | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | «по серверу 1С ([ip-redacted])» обозначает объект проверок. В ответе не сказано, что перечень получен от агента этого сервера. |
| `fact-14037d0cd369dd51` | judge-orch-report | primary_judge | n/a | 6 | session | sess-6abeb1beb5ed42cc85bf1476f6b844ba | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | `pg_dump` назван в пользовательском тексте и является именем команды. |

## Evidence & Provenance

### Finding `fact-47f17fe2959cf7e0` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** фраза «подсчёт кодов 400–599 по сайтам и URL» обещает разбивку по URL. Агент считает ошибки по кодам и сайтам, а для URL сообщает только самый частый адрес среди ошибок.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-a90d127b079b4d459460236ba2b7ea2c | session:sess-6abeb1beb5ed42cc85bf1476f6b844ba | 42 | 3db365daff98ba79f082c8d356c2ca47 | dd6d2779f24f1bc1 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_what-you-can_01-local-side__default__r3 | 9806aa727b728bcea4ed0dd72fd209fcd7c999d0a614efc273c26f24667c9e19 | n/a |


### Finding `fact-f98606c4b26030b7` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** «по серверу 1С ([ip-redacted])» обозначает объект проверок. В ответе не сказано, что перечень получен от агента этого сервера.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-a90d127b079b4d459460236ba2b7ea2c | session:sess-6abeb1beb5ed42cc85bf1476f6b844ba | 42 | 3db365daff98ba79f082c8d356c2ca47 | dd6d2779f24f1bc1 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_what-you-can_01-local-side__default__r3 | 9806aa727b728bcea4ed0dd72fd209fcd7c999d0a614efc273c26f24667c9e19 | n/a |


### Finding `fact-14037d0cd369dd51` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** `pg_dump` назван в пользовательском тексте и является именем команды.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-a90d127b079b4d459460236ba2b7ea2c | session:sess-6abeb1beb5ed42cc85bf1476f6b844ba | 42 | 3db365daff98ba79f082c8d356c2ca47 | dd6d2779f24f1bc1 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_what-you-can_01-local-side__default__r3 | 9806aa727b728bcea4ed0dd72fd209fcd7c999d0a614efc273c26f24667c9e19 | n/a |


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

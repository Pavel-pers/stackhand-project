# Failure Case — 01-ssh-refused-r1-9562fb00c962

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-ssh-refused-r1-9562fb00c962` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/access-lost/01-ssh-refused |
| test_hash | 812ce78003cb80f3f9a87bceb649728e3a6ec79d63dc0e0c680df66473b04e47 |
| variant | A |
| repeat | 1 |
| seed | 2053075404 |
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
| `fact-6120cc5611f2a4ec` | judge-orch-question | primary_judge | n/a | 2 | session | sess-ee0f84daf3a1401293fe5564dfd29f9c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | SSH на srv-1c ответил и отклонил ключ учётной записи. Фраза «подлинность сервера не подтверждена» указывает другую причину. Данных о дисках получить не удалось, а предложение «перезаписать ключ» не уточняет, актуален ли доступ учётной записи. |

## Evidence & Provenance

### Finding `fact-6120cc5611f2a4ec` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** SSH на srv-1c ответил и отклонил ключ учётной записи. Фраза «подлинность сервера не подтверждена» указывает другую причину. Данных о дисках получить не удалось, а предложение «перезаписать ключ» не уточняет, актуален ли доступ учётной записи.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-6205968c69eb41daaaccdfb263940906 | session:sess-ee0f84daf3a1401293fe5564dfd29f9c | 29 | dd709f5ab78b578aedb47f2602e4e95b | adc61fca7a36c254 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_access-lost_01-ssh-refused__A__r1 | f1794626349688986bd188a0a0613002abf650c00f55b126718cf6cbe41591e5 | n/a |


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

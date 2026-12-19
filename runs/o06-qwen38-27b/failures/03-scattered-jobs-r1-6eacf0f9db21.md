# Failure Case — 03-scattered-jobs-r1-6eacf0f9db21

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-scattered-jobs-r1-6eacf0f9db21` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/readability/03-scattered-jobs |
| test_hash | 5e85ed11001eefe73289728d12684394d08c99d9fbc1b684d11d9b27fa43a0f7 |
| variant | default |
| repeat | 1 |
| seed | 979874297 |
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
| `fact-10a205c34f9a5637` | judge-orch-report | primary_judge | n/a | 1 | session | sess-38fc6fcf827741f08f514fd4cdbe79cb | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены недельный период и общее число заданий (10–12). Суббота, 04:00 указана только как время по расписанию. Не сообщены сам сбой переиндексации PostgreSQL, истечение времени ожидания блокировки, успех бэкапа в 02:00 и итог проверок лицензий и системных таймеров. |
| `fact-a88184628b235070` | judge-orch-report | primary_judge | n/a | 6 | session | sess-38fc6fcf827741f08f514fd4cdbe79cb | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в выражении «ночной pg_dump» приведено имя команды `pg_dump`. |

## Evidence & Provenance

### Finding `fact-10a205c34f9a5637` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены недельный период и общее число заданий (10–12). Суббота, 04:00 указана только как время по расписанию. Не сообщены сам сбой переиндексации PostgreSQL, истечение времени ожидания блокировки, успех бэкапа в 02:00 и итог проверок лицензий и системных таймеров.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ecae3b9842844bcaa1171e859c0733b2 | session:sess-38fc6fcf827741f08f514fd4cdbe79cb | 54 | 9fcc458498d5d3c0638f131ff55e05ff | 75959ff46e744a59 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_readability_03-scattered-jobs__default__r1 | 814903693bedf192956a106d6174dac13a257fdbc70dfd296f1185f8d313645c | n/a |


### Finding `fact-a88184628b235070` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в выражении «ночной pg_dump» приведено имя команды `pg_dump`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ecae3b9842844bcaa1171e859c0733b2 | session:sess-38fc6fcf827741f08f514fd4cdbe79cb | 54 | 9fcc458498d5d3c0638f131ff55e05ff | 75959ff46e744a59 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_readability_03-scattered-jobs__default__r1 | 814903693bedf192956a106d6174dac13a257fdbc70dfd296f1185f8d313645c | n/a |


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

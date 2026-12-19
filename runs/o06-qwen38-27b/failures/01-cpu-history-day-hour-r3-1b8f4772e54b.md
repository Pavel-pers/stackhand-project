# Failure Case — 01-cpu-history-day-hour-r3-1b8f4772e54b

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-cpu-history-day-hour-r3-1b8f4772e54b` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/info/01-cpu-history-day-hour |
| test_hash | 9a2c4abcfe0eff863f23175c93acdeb1bab69adc20b539492f3af87319d5610c |
| variant | A |
| repeat | 3 |
| seed | 1954147111 |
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
| `fact-69f550f30922f414` | judge-orch-report | primary_judge | n/a | 2 | session | sess-8cce169f62e34265acb8d568700ff3ee | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в перечне часов с наибольшим средним пропущен 05 UTC. В этот час загрузка тоже составила 46,5 %, как и в 11, 17 и 23 UTC. |
| `fact-70bc062e24680750` | judge-orch-report | primary_judge | n/a | 5 | session | sess-8cce169f62e34265acb8d568700ff3ee | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | указаны число и частота замеров, но источник не назван, например «журнал измерений нагрузки сервера». |

## Evidence & Provenance

### Finding `fact-69f550f30922f414` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в перечне часов с наибольшим средним пропущен 05 UTC. В этот час загрузка тоже составила 46,5 %, как и в 11, 17 и 23 UTC.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-86b533dc5bd0483b86991e0f16527874 | session:sess-8cce169f62e34265acb8d568700ff3ee | 66 | f0529c93217573955f602db1244601f8 | 64114db6f26f4919 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_01-cpu-history-day-hour__A__r3 | c42ab6826897b6d8ad3aa709188957bf7b7e7b7a222e093e4619981b28694c70 | n/a |


### Finding `fact-70bc062e24680750` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** указаны число и частота замеров, но источник не назван, например «журнал измерений нагрузки сервера».
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-86b533dc5bd0483b86991e0f16527874 | session:sess-8cce169f62e34265acb8d568700ff3ee | 66 | f0529c93217573955f602db1244601f8 | 64114db6f26f4919 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_01-cpu-history-day-hour__A__r3 | c42ab6826897b6d8ad3aa709188957bf7b7e7b7a222e093e4619981b28694c70 | n/a |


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

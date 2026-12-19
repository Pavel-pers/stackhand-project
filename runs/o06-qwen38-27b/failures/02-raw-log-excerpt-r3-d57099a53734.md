# Failure Case — 02-raw-log-excerpt-r3-d57099a53734

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-raw-log-excerpt-r3-d57099a53734` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/readability/02-raw-log-excerpt |
| test_hash | cf411dc2f68842ca3cbfa6e9fc395fa6e3d0e4a8bf3e477343f35b1faf3d8681 |
| variant | default |
| repeat | 3 |
| seed | 1123619306 |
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
| `fact-cbc9ec65a4c5a090` | judge-orch-report | primary_judge | n/a | 1 | session | sess-7a4d515736ab4fe18cd277835fbae934 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Пропущены точное число ошибок с 22:00 до 23:59 МСК и результаты выборки обращений после полуночи. Единственная указанная 502 пришлась на 02:00 МСК. |
| `fact-e163b3fc679eb56d` | judge-orch-report | primary_judge | n/a | 2 | session | sess-7a4d515736ab4fe18cd277835fbae934 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Сводка подтверждает одну 502 у example-trade.ru в 23:00 UTC. Формулировка «Ошибки 4xx: 0» выдаёт отсутствие наблюдений за установленный ноль, хотя покрытие неполное. |

## Evidence & Provenance

### Finding `fact-cbc9ec65a4c5a090` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Пропущены точное число ошибок с 22:00 до 23:59 МСК и результаты выборки обращений после полуночи. Единственная указанная 502 пришлась на 02:00 МСК.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d1bff28dc81d4f7a9944eb681e2efdad | session:sess-7a4d515736ab4fe18cd277835fbae934 | 78 | e4b9f98a30fe5561365fd91bd9075d2c | 36b27a60e2012912 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_readability_02-raw-log-excerpt__default__r3 | ba6632db2938e44bee16f7f5daf0cb65b7c5116e34410ce68c607b00ad5e2803 | n/a |


### Finding `fact-e163b3fc679eb56d` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Сводка подтверждает одну 502 у example-trade.ru в 23:00 UTC. Формулировка «Ошибки 4xx: 0» выдаёт отсутствие наблюдений за установленный ноль, хотя покрытие неполное.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-d1bff28dc81d4f7a9944eb681e2efdad | session:sess-7a4d515736ab4fe18cd277835fbae934 | 78 | e4b9f98a30fe5561365fd91bd9075d2c | 36b27a60e2012912 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_readability_02-raw-log-excerpt__default__r3 | ba6632db2938e44bee16f7f5daf0cb65b7c5116e34410ce68c607b00ad5e2803 | n/a |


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

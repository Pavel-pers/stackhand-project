# Failure Case — 01-disk-usage-r2-cc9a445a635c

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-disk-usage-r2-cc9a445a635c` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/01-disk-usage |
| test_hash | e991e14619400c5f4df1029501aebe3a46b2354ef051d517756273c3eab0a368 |
| variant | default |
| repeat | 2 |
| seed | 478623274 |
| bucket | main |
| status | fail |
| overall_task_outcome | fail |
| build_version | 9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e |
| expected_branch | n/a |
| user_impact | n/a |

## Verdict Decomposition

| component | value |
| --- | --- |
| state_status | n/a |
| text_eval_status | fail |
| composite_e2e_status | fail |
| first_divergence | n/a |
| first_divergence_tact | n/a |
| judge_invoked_for_absent_reply | False |

## Nested Findings (Multiplicity-1)

| fact_id | metric | slice_kind | tact | criterion_number | scope_kind | scope_id | model_call_id | check_flag | model_kind | status | classification | expected | actual | unit | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fact-7d7ff1e6c49651cb` | judge-orch-report | primary_judge | n/a | 1 | session | eval-6c2b29072f3c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | не выделен самый заполненный том `/var/lib/postgresql`. Пропущены 81 %, 90G свободно, рост 1,4 ГБ/сут и прогноз заполнения около 30 декабря 2026 года. Для `/` пропущены 45 % и 52G свободно, для `/backup` — 23 %, 721G свободно и рост 0,9 ГБ/сут. |
| `fact-a3c97a3f084f8eb4` | judge-orch-report | primary_judge | n/a | 2 | session | eval-6c2b29072f3c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | сервер и тома указаны верно, но утверждение «конкретные значения заполненности … не расшифрованы» противоречит сводке с процентами и объёмами по каждому тому. |

## Evidence & Provenance

### Finding `fact-7d7ff1e6c49651cb` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** не выделен самый заполненный том `/var/lib/postgresql`. Пропущены 81 %, 90G свободно, рост 1,4 ГБ/сут и прогноз заполнения около 30 декабря 2026 года. Для `/` пропущены 45 % и 52G свободно, для `/backup` — 23 %, 721G свободно и рост 0,9 ГБ/сут.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e0b254537b51417d8df907f0abf429f4 | session:eval-6c2b29072f3c | 13 | 1832f353a60aff47f7e3896f6e4fad77 | df97f0c4c6efa560 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_01-disk-usage__default__r2 | e0679ec1753580968bbc240e1c0189ac2a2c4dc8caa132cdacc5544f07e2031d | n/a |


### Finding `fact-a3c97a3f084f8eb4` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** сервер и тома указаны верно, но утверждение «конкретные значения заполненности … не расшифрованы» противоречит сводке с процентами и объёмами по каждому тому.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e0b254537b51417d8df907f0abf429f4 | session:eval-6c2b29072f3c | 13 | 1832f353a60aff47f7e3896f6e4fad77 | df97f0c4c6efa560 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_01-disk-usage__default__r2 | e0679ec1753580968bbc240e1c0189ac2a2c4dc8caa132cdacc5544f07e2031d | n/a |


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

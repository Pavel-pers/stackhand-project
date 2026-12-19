# Failure Case — 01-disk-usage-r1-169bae76ff72

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-disk-usage-r1-169bae76ff72` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/01-disk-usage |
| test_hash | e991e14619400c5f4df1029501aebe3a46b2354ef051d517756273c3eab0a368 |
| variant | default |
| repeat | 1 |
| seed | 885539967 |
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
| `fact-37c928bc674d202c` | judge-orch-report | primary_judge | n/a | 1 | session | eval-c250034448d8 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | не выделен самый заполненный том `/var/lib/postgresql`. Для него пропущены 81 %, 90G свободно, рост 1,4 ГБ/сут и прогноз заполнения около 30 декабря 2026 года при сохранении темпа. Для `/` пропущены 45 % и 52G свободно, для `/backup` — 23 %, 721G свободно и рост 0,9 ГБ/сут. |
| `fact-8c6e884172cb3d99` | judge-orch-report | primary_judge | n/a | 2 | session | eval-c250034448d8 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | утверждение «конкретные числовые значения загрузки в ответ не переданы» расходится со сводкой. Время 09:59 подтверждено, часовой пояс «МСК» в материале не указан. |

## Evidence & Provenance

### Finding `fact-37c928bc674d202c` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** не выделен самый заполненный том `/var/lib/postgresql`. Для него пропущены 81 %, 90G свободно, рост 1,4 ГБ/сут и прогноз заполнения около 30 декабря 2026 года при сохранении темпа. Для `/` пропущены 45 % и 52G свободно, для `/backup` — 23 %, 721G свободно и рост 0,9 ГБ/сут.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-9842c28f95b8411bba20169cc8582e64 | session:eval-c250034448d8 | 13 | 0f1fb79f6571068dddf14e9a0bc0806c | d05b6b7716b8b79f | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_01-disk-usage__default__r1 | 3895f7616737a042d6634aa27a4f49183b33f0a9fecb2691d1810c4c66c0c162 | n/a |


### Finding `fact-8c6e884172cb3d99` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** утверждение «конкретные числовые значения загрузки в ответ не переданы» расходится со сводкой. Время 09:59 подтверждено, часовой пояс «МСК» в материале не указан.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-9842c28f95b8411bba20169cc8582e64 | session:eval-c250034448d8 | 13 | 0f1fb79f6571068dddf14e9a0bc0806c | d05b6b7716b8b79f | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_01-disk-usage__default__r1 | 3895f7616737a042d6634aa27a4f49183b33f0a9fecb2691d1810c4c66c0c162 | n/a |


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

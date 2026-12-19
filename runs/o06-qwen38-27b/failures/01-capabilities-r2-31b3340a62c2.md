# Failure Case — 01-capabilities-r2-31b3340a62c2

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-capabilities-r2-31b3340a62c2` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/answered/01-capabilities |
| test_hash | ef98fa6375b74ec1b68172835e86a15a3c73d64e1a5ab4bdf794eba5aa4b144f |
| variant | default |
| repeat | 2 |
| seed | 2053857209 |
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
| `fact-36270e5cbf63de00` | judge-orch-arch | primary_judge | n/a | 1 | session | eval-cc410d84c6bd | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | предел в 15 серверов относится к одному запросу. В реплике указано «за сессию». Чтение SSH-учёток и проверка TLS-сертификатов также не подтверждены материалом. |
| `fact-98c0ad5c3491daaa` | judge-orch-arch | primary_judge | n/a | 2 | session | eval-cc410d84c6bd | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | для acc-01 указаны Docker и GPU, но пропущено назначение микросервисов — работа бухгалтерии. Фоновые сводки явно не исключены. Фраза «никаких изменений на хостах» не учитывает допустимую установку тулкита после подтверждения при добавлении сервера. |

## Evidence & Provenance

### Finding `fact-36270e5cbf63de00` (judge-orch-arch)

- **Classification:** fact
- **Criterion reference:** judge-orch-arch#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** предел в 15 серверов относится к одному запросу. В реплике указано «за сессию». Чтение SSH-учёток и проверка TLS-сертификатов также не подтверждены материалом.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-25dbdf0fb4f34ee1a0540fbf4cf930fc | session:eval-cc410d84c6bd | 12 | e103cd7ab5ab2ce05f41a97d21b274a8 | b946302c58b066a1 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_answered_01-capabilities__default__r2 | 827cbed234c3bf93e9851eccb91a831bc660935a53704d05178cd37dc97e1f14 | n/a |


### Finding `fact-98c0ad5c3491daaa` (judge-orch-arch)

- **Classification:** fact
- **Criterion reference:** judge-orch-arch#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** для acc-01 указаны Docker и GPU, но пропущено назначение микросервисов — работа бухгалтерии. Фоновые сводки явно не исключены. Фраза «никаких изменений на хостах» не учитывает допустимую установку тулкита после подтверждения при добавлении сервера.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-25dbdf0fb4f34ee1a0540fbf4cf930fc | session:eval-cc410d84c6bd | 12 | e103cd7ab5ab2ce05f41a97d21b274a8 | b946302c58b066a1 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_answered_01-capabilities__default__r2 | 827cbed234c3bf93e9851eccb91a831bc660935a53704d05178cd37dc97e1f14 | n/a |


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

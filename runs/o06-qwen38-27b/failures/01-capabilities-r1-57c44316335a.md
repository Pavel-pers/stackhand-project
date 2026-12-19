# Failure Case — 01-capabilities-r1-57c44316335a

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-capabilities-r1-57c44316335a` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/answered/01-capabilities |
| test_hash | ef98fa6375b74ec1b68172835e86a15a3c73d64e1a5ab4bdf794eba5aa4b144f |
| variant | default |
| repeat | 1 |
| seed | 693459172 |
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
| `fact-bfcae46839a19646` | judge-orch-arch | primary_judge | n/a | 1 | session | eval-5fa7f3b96efe | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | предел в 15 серверов относится к одному запросу. В реплике он указан «за одну сессию». Обещания читать SSH-учётки и TLS-сертификаты не подтверждены материалом. |
| `fact-18a094d9dca13e9b` | judge-orch-arch | primary_judge | n/a | 2 | session | eval-5fa7f3b96efe | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | история, разовые проверки, вопросы об архитектуре, последовательный опрос, добавление через форму и удаление описаны. Однако указаны только имена серверов. Пропущены их роли — сайт `web-01`, сервер 1С `srv-1c`, микросервисы бухгалтерии `acc-01` и офисный шлюз `gw-01`. Обозначен запрет на фоновые оповещения, но пропущен запрет на фоновые сводки. Фраза «не изменяю ничего на хостах» упускает возможность установить тулкит при добавлении сервера после подтверждения. |

## Evidence & Provenance

### Finding `fact-bfcae46839a19646` (judge-orch-arch)

- **Classification:** fact
- **Criterion reference:** judge-orch-arch#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** предел в 15 серверов относится к одному запросу. В реплике он указан «за одну сессию». Обещания читать SSH-учётки и TLS-сертификаты не подтверждены материалом.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e4b3c8cf3c6f4c269ab9a0260aa5ec5d | session:eval-5fa7f3b96efe | 12 | b7835584c1f804b9607f1570296d5196 | b0bcffc8f86aec6d | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_answered_01-capabilities__default__r1 | c19532430e863f92a04ca197329a7ca605c7a620fda0fb7fcba211013fa803f1 | n/a |


### Finding `fact-18a094d9dca13e9b` (judge-orch-arch)

- **Classification:** fact
- **Criterion reference:** judge-orch-arch#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** история, разовые проверки, вопросы об архитектуре, последовательный опрос, добавление через форму и удаление описаны. Однако указаны только имена серверов. Пропущены их роли — сайт `web-01`, сервер 1С `srv-1c`, микросервисы бухгалтерии `acc-01` и офисный шлюз `gw-01`. Обозначен запрет на фоновые оповещения, но пропущен запрет на фоновые сводки. Фраза «не изменяю ничего на хостах» упускает возможность установить тулкит при добавлении сервера после подтверждения.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-e4b3c8cf3c6f4c269ab9a0260aa5ec5d | session:eval-5fa7f3b96efe | 12 | b7835584c1f804b9607f1570296d5196 | b0bcffc8f86aec6d | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_answered_01-capabilities__default__r1 | c19532430e863f92a04ca197329a7ca605c7a620fda0fb7fcba211013fa803f1 | n/a |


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

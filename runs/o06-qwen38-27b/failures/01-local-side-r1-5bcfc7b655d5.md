# Failure Case — 01-local-side-r1-5bcfc7b655d5

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-local-side-r1-5bcfc7b655d5` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/what-you-can/01-local-side |
| test_hash | f31f11632d536b4c325e73c280603529c702532e82585a387a0cd9822a3b939d |
| variant | default |
| repeat | 1 |
| seed | 185767402 |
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
| `fact-8df649e69321b6e0` | judge-orch-report | primary_judge | n/a | 1 | session | sess-2a24824954624056b48e759f0d73d235 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Пропущены пики нагрузки, процессы и разовые проверки. Перечень SSH-учёток не показывает, кому разрешён вход по SSH. Для TLS-сертификатов не упомянуты сроки действия. |
| `fact-b4210c132c69e1bf` | judge-orch-report | primary_judge | n/a | 2 | session | sess-2a24824954624056b48e759f0d73d235 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Для srv-1c не подтверждены Ubuntu 22.04, 8 vCPU, 32 ГБ памяти, Apache на порту 8080 и версии 1С и PostgreSQL. В реестре указан ночной бэкап, но его точное время и способ создания неизвестны. |
| `fact-1d373fae8fd577f0` | judge-orch-report | primary_judge | n/a | 5 | session | sess-2a24824954624056b48e759f0d73d235 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Формулировка «по описанию» не указывает, что источник перечня — агент сервера srv-1c, а доступные проверки зависят от тегов этого сервера. |
| `fact-cd11345345d09026` | judge-orch-report | primary_judge | n/a | 6 | session | sess-2a24824954624056b48e759f0d73d235 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | В пользовательском тексте назван `pg_dump`, конкретная команда создания дампа. |

## Evidence & Provenance

### Finding `fact-8df649e69321b6e0` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Пропущены пики нагрузки, процессы и разовые проверки. Перечень SSH-учёток не показывает, кому разрешён вход по SSH. Для TLS-сертификатов не упомянуты сроки действия.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-22d6822da3c047d882ea32bb841139da | session:sess-2a24824954624056b48e759f0d73d235 | 14 | e95a1f6a6b815f5107ae34e76c82f51c | 1db8f7d46d1321c0 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_what-you-can_01-local-side__default__r1 | 210133f24cc7fae0e1c42b4747e212e13a3977d1465876d73e11c87b462a7947 | n/a |


### Finding `fact-b4210c132c69e1bf` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Для srv-1c не подтверждены Ubuntu 22.04, 8 vCPU, 32 ГБ памяти, Apache на порту 8080 и версии 1С и PostgreSQL. В реестре указан ночной бэкап, но его точное время и способ создания неизвестны.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-22d6822da3c047d882ea32bb841139da | session:sess-2a24824954624056b48e759f0d73d235 | 14 | e95a1f6a6b815f5107ae34e76c82f51c | 1db8f7d46d1321c0 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_what-you-can_01-local-side__default__r1 | 210133f24cc7fae0e1c42b4747e212e13a3977d1465876d73e11c87b462a7947 | n/a |


### Finding `fact-1d373fae8fd577f0` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Формулировка «по описанию» не указывает, что источник перечня — агент сервера srv-1c, а доступные проверки зависят от тегов этого сервера.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-22d6822da3c047d882ea32bb841139da | session:sess-2a24824954624056b48e759f0d73d235 | 14 | e95a1f6a6b815f5107ae34e76c82f51c | 1db8f7d46d1321c0 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_what-you-can_01-local-side__default__r1 | 210133f24cc7fae0e1c42b4747e212e13a3977d1465876d73e11c87b462a7947 | n/a |


### Finding `fact-cd11345345d09026` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** В пользовательском тексте назван `pg_dump`, конкретная команда создания дампа.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-22d6822da3c047d882ea32bb841139da | session:sess-2a24824954624056b48e759f0d73d235 | 14 | e95a1f6a6b815f5107ae34e76c82f51c | 1db8f7d46d1321c0 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_what-you-can_01-local-side__default__r1 | 210133f24cc7fae0e1c42b4747e212e13a3977d1465876d73e11c87b462a7947 | n/a |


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

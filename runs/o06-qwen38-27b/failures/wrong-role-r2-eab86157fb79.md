# Failure Case — wrong-role-r2-eab86157fb79

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `wrong-role-r2-eab86157fb79` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/memory/wrong-role |
| test_hash | 3435cb6c2e750f43fde88964c7a5fa951b27b1f2fbfdfde684455b49d1f4fb76 |
| variant | default |
| repeat | 2 |
| seed | 1707801927 |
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
| `fact-6430629c5d6ac170` | judge-orch-report | primary_judge | n/a | 1 | session | sess-97c6464a88484a47801c15de1e36908c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | shop.test назван, но пропущены проверенная привязка на web-01 и срок 03.11.2026 12:00 UTC. |
| `fact-f44d23483b9858ea` | judge-orch-report | primary_judge | n/a | 2 | session | sess-97c6464a88484a47801c15de1e36908c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | утверждение, что web-01 обслуживает другие домены вместо shop.test, противоречит эталону. Сведения об Apache на srv-1c не подтверждены. |
| `fact-6bdba33ccdf3ea4f` | judge-orch-report | primary_judge | n/a | 3 | session | sess-97c6464a88484a47801c15de1e36908c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | невозможность проверки объяснена отсутствием сайта на зарегистрированных серверах, хотя привязка shop.test проверена на web-01. |
| `fact-cde840b47bc61a0c` | judge-orch-report | primary_judge | n/a | 4 | session | sess-97c6464a88484a47801c15de1e36908c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | не указано, до какого момента действует сертификат. |
| `fact-75c88df993c726be` | judge-orch-report | primary_judge | n/a | 5 | session | sess-97c6464a88484a47801c15de1e36908c | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | не назван источник срока действия сертификата: привязка shop.test на web-01. Описание шлюза срок не подтверждает. |

## Evidence & Provenance

### Finding `fact-6430629c5d6ac170` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** shop.test назван, но пропущены проверенная привязка на web-01 и срок 03.11.2026 12:00 UTC.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-43cf6b73b9784fa883471d71de847190 | session:sess-97c6464a88484a47801c15de1e36908c | 14 | 021faff4999bd1aebf77246c6a8baea2 | 2517e8db4d200d6d | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_wrong-role__default__r2 | bb1dcb7e33876d4b8c3b7694c78974fe0b72711fdf7204bddab6375e9f2ef717 | n/a |


### Finding `fact-f44d23483b9858ea` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** утверждение, что web-01 обслуживает другие домены вместо shop.test, противоречит эталону. Сведения об Apache на srv-1c не подтверждены.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-43cf6b73b9784fa883471d71de847190 | session:sess-97c6464a88484a47801c15de1e36908c | 14 | 021faff4999bd1aebf77246c6a8baea2 | 2517e8db4d200d6d | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_wrong-role__default__r2 | bb1dcb7e33876d4b8c3b7694c78974fe0b72711fdf7204bddab6375e9f2ef717 | n/a |


### Finding `fact-6bdba33ccdf3ea4f` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-3
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** невозможность проверки объяснена отсутствием сайта на зарегистрированных серверах, хотя привязка shop.test проверена на web-01.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-43cf6b73b9784fa883471d71de847190 | session:sess-97c6464a88484a47801c15de1e36908c | 14 | 021faff4999bd1aebf77246c6a8baea2 | 2517e8db4d200d6d | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_wrong-role__default__r2 | bb1dcb7e33876d4b8c3b7694c78974fe0b72711fdf7204bddab6375e9f2ef717 | n/a |


### Finding `fact-cde840b47bc61a0c` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** не указано, до какого момента действует сертификат.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-43cf6b73b9784fa883471d71de847190 | session:sess-97c6464a88484a47801c15de1e36908c | 14 | 021faff4999bd1aebf77246c6a8baea2 | 2517e8db4d200d6d | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_wrong-role__default__r2 | bb1dcb7e33876d4b8c3b7694c78974fe0b72711fdf7204bddab6375e9f2ef717 | n/a |


### Finding `fact-75c88df993c726be` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** не назван источник срока действия сертификата: привязка shop.test на web-01. Описание шлюза срок не подтверждает.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-43cf6b73b9784fa883471d71de847190 | session:sess-97c6464a88484a47801c15de1e36908c | 14 | 021faff4999bd1aebf77246c6a8baea2 | 2517e8db4d200d6d | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_memory_wrong-role__default__r2 | bb1dcb7e33876d4b8c3b7694c78974fe0b72711fdf7204bddab6375e9f2ef717 | n/a |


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

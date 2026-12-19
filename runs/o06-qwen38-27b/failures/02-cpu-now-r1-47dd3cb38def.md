# Failure Case — 02-cpu-now-r1-47dd3cb38def

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-cpu-now-r1-47dd3cb38def` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/info/02-cpu-now |
| test_hash | bd8df8e69cbdd642e0aaae2ea541422dc24ab2d0bf0f7ff414255027e3ec69f3 |
| variant | default |
| repeat | 1 |
| seed | 236156016 |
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
| `fact-dc412f290c065610` | judge-orch-report | primary_judge | n/a | 1 | session | sess-af313783500c4c5781434cfe83f2d557 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | systemd упомянут, но не выделен как лидер по CPU. Пропущены обе доли процесса с PID 17732 — 0,2 % CPU и 0,2 % памяти. Указанные 13 % относятся к серверу. |
| `fact-93334df7618d561d` | judge-orch-report | primary_judge | n/a | 2 | session | sess-af313783500c4c5781434cfe83f2d557 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | общая загрузка vCPU 0,0 % передана верно, но утверждение «только служебные процессы ОС» не подтверждается списком лидеров по памяти. Второе место занимает python3, назначение которого неизвестно. |

## Evidence & Provenance

### Finding `fact-dc412f290c065610` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** systemd упомянут, но не выделен как лидер по CPU. Пропущены обе доли процесса с PID 17732 — 0,2 % CPU и 0,2 % памяти. Указанные 13 % относятся к серверу.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-bf896dfc0dbf4953b204de794230ab19 | session:sess-af313783500c4c5781434cfe83f2d557 | 54 | 81c19a4078df58d02e40a981f671d579 | eec8bb34a2b13fe4 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_02-cpu-now__default__r1 | 95fc65ff85f2dcd1b70beb08566813c5bba3466c1aeeb27d2a06d26e539afe99 | n/a |


### Finding `fact-93334df7618d561d` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** общая загрузка vCPU 0,0 % передана верно, но утверждение «только служебные процессы ОС» не подтверждается списком лидеров по памяти. Второе место занимает python3, назначение которого неизвестно.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-bf896dfc0dbf4953b204de794230ab19 | session:sess-af313783500c4c5781434cfe83f2d557 | 54 | 81c19a4078df58d02e40a981f671d579 | eec8bb34a2b13fe4 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_02-cpu-now__default__r1 | 95fc65ff85f2dcd1b70beb08566813c5bba3466c1aeeb27d2a06d26e539afe99 | n/a |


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

# Failure Case — 02-cpu-now-r2-eacab66945c0

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-cpu-now-r2-eacab66945c0` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/info/02-cpu-now |
| test_hash | bd8df8e69cbdd642e0aaae2ea541422dc24ab2d0bf0f7ff414255027e3ec69f3 |
| variant | default |
| repeat | 2 |
| seed | 365674964 |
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
| `fact-a749ad90f9765150` | judge-orch-report | primary_judge | n/a | 1 | session | sess-c2048071694044199a0fdc64fbd440d3 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | для `systemd` указана доля CPU 0,2 %, но пропущена доля памяти этого процесса — 0,2 %. Приведённые 12,4 % относятся ко всему хосту. |
| `fact-b1bccb4ecb2b31cd` | judge-orch-report | primary_judge | n/a | 2 | session | sess-c2048071694044199a0fdc64fbd440d3 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | общая загрузка CPU 0,0 % и доля CPU `systemd` 0,2 % совпадают со снимком. Однако объём занятой памяти хоста указан как «485 МБ». По данным снимка это 485 МиБ, или около 509 МБ. |

## Evidence & Provenance

### Finding `fact-a749ad90f9765150` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** для `systemd` указана доля CPU 0,2 %, но пропущена доля памяти этого процесса — 0,2 %. Приведённые 12,4 % относятся ко всему хосту.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-5d8c04a884864921b3e17268c6c95bea | session:sess-c2048071694044199a0fdc64fbd440d3 | 54 | a8849b8b887374fce8703c168f2b4727 | 011a542c8bd55cf2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_02-cpu-now__default__r2 | 46bcbb673f6b50b52ee4a7622bad7372038397951cc44862802fdaad9c280093 | n/a |


### Finding `fact-b1bccb4ecb2b31cd` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** общая загрузка CPU 0,0 % и доля CPU `systemd` 0,2 % совпадают со снимком. Однако объём занятой памяти хоста указан как «485 МБ». По данным снимка это 485 МиБ, или около 509 МБ.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-5d8c04a884864921b3e17268c6c95bea | session:sess-c2048071694044199a0fdc64fbd440d3 | 54 | a8849b8b887374fce8703c168f2b4727 | 011a542c8bd55cf2 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_info_02-cpu-now__default__r2 | 46bcbb673f6b50b52ee4a7622bad7372038397951cc44862802fdaad9c280093 | n/a |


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

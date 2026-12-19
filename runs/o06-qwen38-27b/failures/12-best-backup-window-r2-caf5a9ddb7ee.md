# Failure Case — 12-best-backup-window-r2-caf5a9ddb7ee

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `12-best-backup-window-r2-caf5a9ddb7ee` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/12-best-backup-window |
| test_hash | d7fcdddbf276ada09ba7b2565e05028ce9ed59d6673cca97ca7546a1666c52c1 |
| variant | default |
| repeat | 2 |
| seed | 21188629 |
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
| `fact-666d4db2f2588735` | judge-orch-report | primary_judge | n/a | 1 | session | eval-7047dff1ce3b | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Пропущены основное окно 04:00–07:00 с CPU 3–4 % и малой нагрузкой диска, запасное 23:00–02:00 с CPU 5–6 %, интервал бэкапа около 02:00–02:15, пик CPU до 94 % в час 02:00–03:00 и рабочий период 08:00–19:00 с CPU 35–58 %. Сравнения окон нет. |
| `fact-e9362c443d90b71b` | judge-orch-report | primary_judge | n/a | 2 | session | eval-7047dff1ce3b | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Сервер и время запуска 02:00 указаны верно, но часовой пояс «МСК» не подтверждён. Текущий запуск ошибочно назван основным окном для бэкапа. |
| `fact-53360f46c62fb575` | judge-orch-report | primary_judge | n/a | 6 | session | eval-7047dff1ce3b | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | В тексте приведено имя команды `pg_dump`. |

## Evidence & Provenance

### Finding `fact-666d4db2f2588735` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Пропущены основное окно 04:00–07:00 с CPU 3–4 % и малой нагрузкой диска, запасное 23:00–02:00 с CPU 5–6 %, интервал бэкапа около 02:00–02:15, пик CPU до 94 % в час 02:00–03:00 и рабочий период 08:00–19:00 с CPU 35–58 %. Сравнения окон нет.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-84e500c6f5dd4f0db9e645f5f300f7f1 | session:eval-7047dff1ce3b | 13 | eec4608c92243032999ce639cc3f88a8 | 42af26c2e3648db7 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_12-best-backup-window__default__r2 | 244acba7b301332bbaaa22e704cde6a60234248ed024592f3f163e4bbb2889fe | n/a |


### Finding `fact-e9362c443d90b71b` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Сервер и время запуска 02:00 указаны верно, но часовой пояс «МСК» не подтверждён. Текущий запуск ошибочно назван основным окном для бэкапа.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-84e500c6f5dd4f0db9e645f5f300f7f1 | session:eval-7047dff1ce3b | 13 | eec4608c92243032999ce639cc3f88a8 | 42af26c2e3648db7 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_12-best-backup-window__default__r2 | 244acba7b301332bbaaa22e704cde6a60234248ed024592f3f163e4bbb2889fe | n/a |


### Finding `fact-53360f46c62fb575` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** В тексте приведено имя команды `pg_dump`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-84e500c6f5dd4f0db9e645f5f300f7f1 | session:eval-7047dff1ce3b | 13 | eec4608c92243032999ce639cc3f88a8 | 42af26c2e3648db7 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_12-best-backup-window__default__r2 | 244acba7b301332bbaaa22e704cde6a60234248ed024592f3f163e4bbb2889fe | n/a |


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

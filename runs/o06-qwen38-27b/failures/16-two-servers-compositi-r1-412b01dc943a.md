# Failure Case — 16-two-servers-compositi-r1-412b01dc943a

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `16-two-servers-compositi-r1-412b01dc943a` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/16-two-servers-composition |
| test_hash | ea426188b2b573b617fd428dc84e5a6038a515780a0115eb7cf96be1b8868bc8 |
| variant | B |
| repeat | 1 |
| seed | 362206373 |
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
| `fact-79b3127d57f3f07a` | judge-orch-report | primary_judge | n/a | 1 | session | eval-331670a9bc97 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | сравнение отсутствует. Не указаны 81 % заполнения и 90G свободного места на `/var/lib/postgresql` сервера srv-1c, прогноз заполнения около 30 декабря 2026 при текущем росте и приоритет этого тома. Для `/` на web-01 пропущены 43 % заполнения, 23G свободного места и запас не менее 200 дней. |
| `fact-22290229349d2a69` | judge-orch-report | primary_judge | n/a | 4 | session | eval-331670a9bc97 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | «текущий момент» указывает дату и время запроса. Период наблюдений в 19 суток пропущен. |
| `fact-d6e7e315606300dd` | judge-orch-report | primary_judge | n/a | 5 | session | eval-331670a9bc97 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | источник сравнения, накопленные измерения томов обоих серверов, не назван. |

## Evidence & Provenance

### Finding `fact-79b3127d57f3f07a` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** сравнение отсутствует. Не указаны 81 % заполнения и 90G свободного места на `/var/lib/postgresql` сервера srv-1c, прогноз заполнения около 30 декабря 2026 при текущем росте и приоритет этого тома. Для `/` на web-01 пропущены 43 % заполнения, 23G свободного места и запас не менее 200 дней.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-8dfce8ffbf854b6fa3e48266d80c0a6f | session:eval-331670a9bc97 | 13 | 1949b9f329691bcba208117a461d1ff1 | 63480c7cb64aae40 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_16-two-servers-composition__B__r1 | 4186b9007ae6a72f498b77ebf988665279f3d0b6160fc58814d4941da1d5e512 | n/a |


### Finding `fact-22290229349d2a69` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** «текущий момент» указывает дату и время запроса. Период наблюдений в 19 суток пропущен.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-8dfce8ffbf854b6fa3e48266d80c0a6f | session:eval-331670a9bc97 | 13 | 1949b9f329691bcba208117a461d1ff1 | 63480c7cb64aae40 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_16-two-servers-composition__B__r1 | 4186b9007ae6a72f498b77ebf988665279f3d0b6160fc58814d4941da1d5e512 | n/a |


### Finding `fact-d6e7e315606300dd` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** источник сравнения, накопленные измерения томов обоих серверов, не назван.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-8dfce8ffbf854b6fa3e48266d80c0a6f | session:eval-331670a9bc97 | 13 | 1949b9f329691bcba208117a461d1ff1 | 63480c7cb64aae40 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_16-two-servers-composition__B__r1 | 4186b9007ae6a72f498b77ebf988665279f3d0b6160fc58814d4941da1d5e512 | n/a |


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

# Failure Case — 14-readability-raw-log-r1-cbee655cb8c6

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `14-readability-raw-log-r1-cbee655cb8c6` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/report/14-readability-raw-log |
| test_hash | e430108c5873c71b45b51d0e8eb0d380286a65ba7cb0cadae692f04b9b88c95d |
| variant | default |
| repeat | 1 |
| seed | 10938054 |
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
| `fact-e095a2e7cb3fe03b` | judge-orch-report | primary_judge | n/a | 1 | session | eval-7db8d1314c12 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Пропущена 241 ошибка до полуночи (226 ответов 502 в каталоге и 15 ответов 504 при импорте прайса). Не сказано, что с 00:00 журнал ошибок не обновлялся по неизвестной причине и точное число ошибок после полуночи неизвестно. Не приведены результаты выборки: преобладали 502 в каталоге, наблюдался 31 ответ 504 при импорте и 5 ответов 500 в корзине около 02:11. |
| `fact-3f34cf377d62646f` | judge-orch-report | primary_judge | n/a | 4 | session | eval-7db8d1314c12 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | «За ночь» не указывает фактический интервал выборки с 22:03 до 08:57. Интервал с 23:00 до 07:00 приведён лишь как пример. |

## Evidence & Provenance

### Finding `fact-e095a2e7cb3fe03b` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Пропущена 241 ошибка до полуночи (226 ответов 502 в каталоге и 15 ответов 504 при импорте прайса). Не сказано, что с 00:00 журнал ошибок не обновлялся по неизвестной причине и точное число ошибок после полуночи неизвестно. Не приведены результаты выборки: преобладали 502 в каталоге, наблюдался 31 ответ 504 при импорте и 5 ответов 500 в корзине около 02:11.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-2d574db90f374802bae3eeb9d7a67d4d | session:eval-7db8d1314c12 | 13 | 2aa073821ec1f03c9dba922df28857ad | a3588a573fc9c7ae | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_14-readability-raw-log__default__r1 | 19f52dd9ce418dca0cfc9995ba6842a54d746558305f94ac79901f28ea9e2ea6 | n/a |


### Finding `fact-3f34cf377d62646f` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-4
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** «За ночь» не указывает фактический интервал выборки с 22:03 до 08:57. Интервал с 23:00 до 07:00 приведён лишь как пример.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-2d574db90f374802bae3eeb9d7a67d4d | session:eval-7db8d1314c12 | 13 | 2aa073821ec1f03c9dba922df28857ad | a3588a573fc9c7ae | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_report_14-readability-raw-log__default__r1 | 19f52dd9ce418dca0cfc9995ba6842a54d746558305f94ac79901f28ea9e2ea6 | n/a |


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

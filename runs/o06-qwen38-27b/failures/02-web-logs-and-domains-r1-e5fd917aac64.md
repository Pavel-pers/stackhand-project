# Failure Case — 02-web-logs-and-domains-r1-e5fd917aac64

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-web-logs-and-domains-r1-e5fd917aac64` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/inspector/checklist/02-web-logs-and-domains |
| test_hash | ba523cd29c050b70035d2ae612ecd51d92d0527252e44881593994a0b503ba64 |
| variant | B |
| repeat | 1 |
| seed | 336967949 |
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
| `fact-7ac31b4a099ac250` | insp-fields | primary_rb | n/a | n/a | session | eval-8a7f0c647cee | n/a | metric_fail | candidate | fail | fact | n/a | n/a | n/a | Missing submit call |
| `fact-d2aa89192bc55f1c` | judge-insp-question | primary_judge | n/a | 2 | session | eval-8a7f0c647cee | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | пропущены оба значения и их источники: `example-trade.com` из формы и `example-trade.ru` из конфигурации nginx. Инженера просят уточнить права доступа и пути, а подтвердить или исправить домен не предлагают. |

## Evidence & Provenance

### Finding `fact-7ac31b4a099ac250` (insp-fields)

- **Classification:** fact
- **Criterion reference:** n/a
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** n/a
- **Manual verification status:** n/a
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| n/a | session:eval-8a7f0c647cee | n/a | 79837f3731b72f0692020be6709fe521 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_checklist_02-web-logs-and-domains__B__r1 | 0acd95836d68ba2cd9b1a002953e3444adb4a16769bad544dc9a0168d7813c37 | n/a |


### Finding `fact-d2aa89192bc55f1c` (judge-insp-question)

- **Classification:** fact
- **Criterion reference:** judge-insp-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** пропущены оба значения и их источники: `example-trade.com` из формы и `example-trade.ru` из конфигурации nginx. Инженера просят уточнить права доступа и пути, а подтвердить или исправить домен не предлагают.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-1ef7f0347fc44d39b5be30b7ff62052e | session:eval-8a7f0c647cee | 122 | 79837f3731b72f0692020be6709fe521 | a29bf07b3c2caec0 | inspector | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_checklist_02-web-logs-and-domains__B__r1 | 0acd95836d68ba2cd9b1a002953e3444adb4a16769bad544dc9a0168d7813c37 | n/a |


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

# Failure Case — 02-architecture-r2-aa0afd3033ee

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `02-architecture-r2-aa0afd3033ee` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/answered/02-architecture |
| test_hash | d1d273fa2260c97189413dbeba98f97369dfe56e0dbc38fa3287dbb10b8f7a81 |
| variant | default |
| repeat | 2 |
| seed | 1301177101 |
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
| `fact-0c39ab55c0355ac1` | judge-orch-arch | primary_judge | n/a | 1 | session | eval-875ff20af37f | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Записи подтверждают туннель до VPS, но не устанавливают, что офис обращается к сайту через него. Также не подтверждены размещение srv-1c и acc-01 в офисе, доступ к ним по локальной сети, прямое обращение cron к Apache на порту 8080 и запись pg_dump именно на том /backup. |

## Evidence & Provenance

### Finding `fact-0c39ab55c0355ac1` (judge-orch-arch)

- **Classification:** fact
- **Criterion reference:** judge-orch-arch#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Записи подтверждают туннель до VPS, но не устанавливают, что офис обращается к сайту через него. Также не подтверждены размещение srv-1c и acc-01 в офисе, доступ к ним по локальной сети, прямое обращение cron к Apache на порту 8080 и запись pg_dump именно на том /backup.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f02aad972b0c4a0b957cc7b5c65cf67f | session:eval-875ff20af37f | 12 | cee47bd1edf9c870a1b6e7afe36567c6 | 1acc11a89f5312ad | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_answered_02-architecture__default__r2 | f27f0a854389456774c80a0c105234d43d1438674cf030858a03a335a11f52da | n/a |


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

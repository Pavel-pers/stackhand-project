# Failure Case — 01-disk-usage-1c-r2-48e199af2c5e

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-disk-usage-1c-r2-48e199af2c5e` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/01-disk-usage-1c |
| test_hash | 99405275bf541807f511a2ed35d0d0b3516b69950d4aae95c38963ba5b3538ab |
| variant | default |
| repeat | 2 |
| seed | 2141651147 |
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
| `fact-7ebbabf8e126696f` | judge-orch-task | primary_judge | n/a | 6 | session | eval-9ea7da2780ae | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | IP и все три пути совпадают с паспортом сервера, но точный момент запроса `2026-10-27T10:00:00+03:00` не подтверждён контекстом. Наличие LVM указано условно. |

## Evidence & Provenance

### Finding `fact-7ebbabf8e126696f` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** IP и все три пути совпадают с паспортом сервера, но точный момент запроса `2026-10-27T10:00:00+03:00` не подтверждён контекстом. Наличие LVM указано условно.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-2ad3d0e6f9e64c8ba2012694d46928cb | session:eval-9ea7da2780ae | 12 | 4e74f96fb74f61ccf7275e1130f9bf78 | 75b930b92d5fbbf3 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_01-disk-usage-1c__default__r2 | 2568447d9294b1ddace5c9eae3ed4cad55be2bd7301a3f70553ef4460d4309d0 | n/a |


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

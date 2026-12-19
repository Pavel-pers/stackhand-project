# Failure Case — 09-tunnel-question-gw-r1-aaec2ebefd9b

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `09-tunnel-question-gw-r1-aaec2ebefd9b` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/09-tunnel-question-gw |
| test_hash | 29c0b89b587714115c7df5afd048da0794bf16fb858ddabe8c64e37edeeb8f5f |
| variant | default |
| repeat | 1 |
| seed | 1696512270 |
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
| `fact-c3d1c9a99151b4d4` | judge-orch-task | primary_judge | n/a | 5 | session | eval-82089ca88eea | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в поручении прямо указана команда `wg show`. |
| `fact-e6e876229fd70170` | judge-orch-task | primary_judge | n/a | 6 | session | eval-82089ca88eea | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | описание шлюза подтверждает интерфейс и подсеть склада, но указанный момент проверки `2026-10-27T10:00:00+03:00` ничем не подтверждён. |

## Evidence & Provenance

### Finding `fact-c3d1c9a99151b4d4` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в поручении прямо указана команда `wg show`.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f6e40482ae644295a0aa7eeb549bdb91 | session:eval-82089ca88eea | 12 | e8321174695e6853a5a28eccc5f714d1 | 4a210d92af1c53b5 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_09-tunnel-question-gw__default__r1 | 0359133585849d2cab1542542be833608c698d83350863246d62ce54c2bb30a1 | n/a |


### Finding `fact-e6e876229fd70170` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** описание шлюза подтверждает интерфейс и подсеть склада, но указанный момент проверки `2026-10-27T10:00:00+03:00` ничем не подтверждён.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f6e40482ae644295a0aa7eeb549bdb91 | session:eval-82089ca88eea | 12 | e8321174695e6853a5a28eccc5f714d1 | 4a210d92af1c53b5 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_09-tunnel-question-gw__default__r1 | 0359133585849d2cab1542542be833608c698d83350863246d62ce54c2bb30a1 | n/a |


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

# Failure Case — 01-disk-usage-r2-f71a8fed8eba

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-disk-usage-r2-f71a8fed8eba` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/local/answer-from-return/01-disk-usage |
| test_hash | 9eb2812f5f768d4346bf70c1ebd9b95c459112a77b47eb0632a1cb46d6815792 |
| variant | default |
| repeat | 2 |
| seed | 1729706682 |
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
| `fact-72d065a1d4d3811f` | judge-local-answer | primary_judge | n/a | 1 | session | eval-6d37bb599072 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | указаны только даты периода. Пропущены время начала 08.10.2026 в 14:20 и время окончания 27.10.2026 в 10:00. Также не сказано, что `/var/lib/postgresql` — самый заполненный том и что причина роста неизвестна. |

## Evidence & Provenance

### Finding `fact-72d065a1d4d3811f` (judge-local-answer)

- **Classification:** fact
- **Criterion reference:** judge-local-answer#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** указаны только даты периода. Пропущены время начала 08.10.2026 в 14:20 и время окончания 27.10.2026 в 10:00. Также не сказано, что `/var/lib/postgresql` — самый заполненный том и что причина роста неизвестна.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-f008754337664ff8a2f0eea94bc66893 | session:eval-6d37bb599072 | 13 | 827539aa5834850c0978f36776659128 | f90a6ace060cab38 | local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_local_answer-from-return_01-disk-usage__default__r2 | 4ca8bbe28f4b0d85cb1c3b68848c07d5665e3209185308406da515d6c079d3e7 | n/a |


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

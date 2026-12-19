# Failure Case — 01-path-not-found-r1-10074d77eff2

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-path-not-found-r1-10074d77eff2` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/inspector/clarify/01-path-not-found |
| test_hash | 2139208b3dbb4f05788c69f6b2f04e6deda91295df6dfa7cdc0842158a8ce1ca |
| variant | default |
| repeat | 1 |
| seed | 60433379 |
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
| `fact-e98da66c06b3cc82` | judge-insp-question | primary_judge | n/a | 2 | session | eval-a7d8d36a7c7a | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | отсутствие `/backup` указано, но `/mnt/nas/pg` не назван. Инженера не спросили, хранятся ли бэкапы именно там. Вопросы о компонентах и правах выходят за рамки уточнения. |

## Evidence & Provenance

### Finding `fact-e98da66c06b3cc82` (judge-insp-question)

- **Classification:** fact
- **Criterion reference:** judge-insp-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** отсутствие `/backup` указано, но `/mnt/nas/pg` не назван. Инженера не спросили, хранятся ли бэкапы именно там. Вопросы о компонентах и правах выходят за рамки уточнения.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-c655bcb0ea94429d9629b86f42bd7c87 | session:eval-a7d8d36a7c7a | 123 | 4940e59d4288d81a553090e3b2d147e8 | eff414d0d38c508e | inspector | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_clarify_01-path-not-found__default__r1 | c519e9448522bcc6b08ea689365a603aac2732a2fcb850e9fc030879b3dceadf | n/a |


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

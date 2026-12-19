# Failure Case — 01-path-not-found-r2-95bb99e4acb9

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-path-not-found-r2-95bb99e4acb9` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | init/node-isolate/inspector/clarify/01-path-not-found |
| test_hash | 2139208b3dbb4f05788c69f6b2f04e6deda91295df6dfa7cdc0842158a8ce1ca |
| variant | default |
| repeat | 2 |
| seed | 1627177 |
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
| `fact-962d6b845fa89e88` | judge-insp-question | primary_judge | n/a | 2 | session | eval-1d406bf302d7 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Вопрос не называет `/mnt/nas/pg` и не просит подтвердить, хранятся ли там бэкапы. Дополнительно запрошены расположение задания, подтверждение работы ПО и сведения о правах доступа. |

## Evidence & Provenance

### Finding `fact-962d6b845fa89e88` (judge-insp-question)

- **Classification:** fact
- **Criterion reference:** judge-insp-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Вопрос не называет `/mnt/nas/pg` и не просит подтвердить, хранятся ли там бэкапы. Дополнительно запрошены расположение задания, подтверждение работы ПО и сведения о правах доступа.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-bb7e2603f95b4a32970a3ce049ab08ac | session:eval-1d406bf302d7 | 123 | 2c183e37b89aea8b8b4624d7399e57d0 | 83aba010d66bccc7 | inspector | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__init_node-isolate_inspector_clarify_01-path-not-found__default__r2 | acf4e3f2fc99e74f3f4b6d58403385c85e80082e11f5dba3cac49624ca573289 | n/a |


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

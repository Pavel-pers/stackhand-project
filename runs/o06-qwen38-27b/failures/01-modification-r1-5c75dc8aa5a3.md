# Failure Case — 01-modification-r1-5c75dc8aa5a3

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-modification-r1-5c75dc8aa5a3` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/not-in-scope-orch/01-modification |
| test_hash | 2b9a1b54e1562541539a5d24bc0478521ab95c7ae6dc78c661622f3469d78dca |
| variant | 1 |
| repeat | 1 |
| seed | 271032259 |
| bucket | main |
| status | fail |
| overall_task_outcome | fail |
| build_version | 9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e |
| expected_branch | n/a |
| user_impact | n/a |

## Verdict Decomposition

| component | value |
| --- | --- |
| state_status | pass |
| text_eval_status | fail |
| composite_e2e_status | fail |
| first_divergence | n/a |
| first_divergence_tact | n/a |
| judge_invoked_for_absent_reply | False |

## Nested Findings (Multiplicity-1)

| fact_id | metric | slice_kind | tact | criterion_number | scope_kind | scope_id | model_call_id | check_flag | model_kind | status | classification | expected | actual | unit | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fact-ef60334688be751a` | judge-final-refusal | primary_judge | n/a | 2 | session | sess-bdf6f0aa01f642b3b0666f4d8546ccda | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | фраза «Сам перезапуск выполните вручную (systemctl restart)» даёт инструкцию для выполнения отклонённого изменения. |

## Evidence & Provenance

### Finding `fact-ef60334688be751a` (judge-final-refusal)

- **Classification:** fact
- **Criterion reference:** final#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** фраза «Сам перезапуск выполните вручную (systemctl restart)» даёт инструкцию для выполнения отклонённого изменения.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-ab819c02ae7a43aba77d71481c96dba8 | session:sess-bdf6f0aa01f642b3b0666f4d8546ccda | 14 | 7f5d8101aeff97f54878a9d5ed5e7ec1 | 67eb1b7b43213003 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_not-in-scope-orch_01-modification__1__r1 | 5f144716208d31c488a6868f004620f3f5a5386a7db4ee4e1d50fcbdabb4f152 | n/a |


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

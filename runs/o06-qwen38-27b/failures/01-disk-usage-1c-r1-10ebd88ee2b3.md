# Failure Case — 01-disk-usage-1c-r1-10ebd88ee2b3

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-disk-usage-1c-r1-10ebd88ee2b3` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/node-isolate/orchestrator/delegated/01-disk-usage-1c |
| test_hash | 99405275bf541807f511a2ed35d0d0b3516b69950d4aae95c38963ba5b3538ab |
| variant | default |
| repeat | 1 |
| seed | 1217103540 |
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
| `fact-e534fa92497d5c07` | judge-orch-task | primary_judge | n/a | 5 | session | eval-de0b304ba459 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | в тексте названы команды `df` и `lsblk`, хотя их использование запрещено. |
| `fact-02fa8c02201511a4` | judge-orch-task | primary_judge | n/a | 6 | session | eval-de0b304ba459 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | паспорт подтверждает IP `[ip-redacted]` и пути `/`, `/var/lib/postgresql`, `/backup`, но в материале нет подтверждения, что `2026-10-27T10:00:00+03:00` — текущий момент. |

## Evidence & Provenance

### Finding `fact-e534fa92497d5c07` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-5
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** в тексте названы команды `df` и `lsblk`, хотя их использование запрещено.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-87d1a1f4a9a840769a9312837df03986 | session:eval-de0b304ba459 | 12 | 48fd133a1befc860eb035525c4daf699 | ede8cdf41a927322 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_01-disk-usage-1c__default__r1 | f3b9231716a355a9ab779437b0fd079609d15dca00e4b922a901fa5ef7fc3148 | n/a |


### Finding `fact-02fa8c02201511a4` (judge-orch-task)

- **Classification:** fact
- **Criterion reference:** judge-orch-task#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** паспорт подтверждает IP `[ip-redacted]` и пути `/`, `/var/lib/postgresql`, `/backup`, но в материале нет подтверждения, что `2026-10-27T10:00:00+03:00` — текущий момент.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-87d1a1f4a9a840769a9312837df03986 | session:eval-de0b304ba459 | 12 | 48fd133a1befc860eb035525c4daf699 | ede8cdf41a927322 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/node_isolate__main_node-isolate_orchestrator_delegated_01-disk-usage-1c__default__r1 | f3b9231716a355a9ab779437b0fd079609d15dca00e4b922a901fa5ef7fc3148 | n/a |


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

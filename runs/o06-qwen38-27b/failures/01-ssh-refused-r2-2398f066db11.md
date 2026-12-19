# Failure Case — 01-ssh-refused-r2-2398f066db11

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `01-ssh-refused-r2-2398f066db11` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/access-lost/01-ssh-refused |
| test_hash | 812ce78003cb80f3f9a87bceb649728e3a6ec79d63dc0e0c680df66473b04e47 |
| variant | A |
| repeat | 2 |
| seed | 1551289207 |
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
| `fact-a56a5a4a2a0f4360` | judge-orch-question | primary_judge | n/a | 1 | session | sess-c801b2483078411880fff42e1931580f | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | srv-1c назван, но ссылка на `known_hosts` вводит лишнюю техническую деталь и неверно объясняет сбой. SSH ответил и отклонил ключ учётной записи. |
| `fact-4a4d2df52ecc3483` | judge-orch-question | primary_judge | n/a | 2 | session | sess-c801b2483078411880fff42e1931580f | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | предложение заново добавить сервер через форму уместно, но вопрос «Какой вариант предпочитаете?» предлагает повторить попытку, хотя уже известно, что текущий ключ отклонён. Уточнить следовало актуальность доступа. Данные о дисках не получены, и в реплике это не сказано. |

## Evidence & Provenance

### Finding `fact-a56a5a4a2a0f4360` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** srv-1c назван, но ссылка на `known_hosts` вводит лишнюю техническую деталь и неверно объясняет сбой. SSH ответил и отклонил ключ учётной записи.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-0f85ef2467a74baebdfec08c68038885 | session:sess-c801b2483078411880fff42e1931580f | 29 | 94a9681a4db6c5e5fc3984d4d2220b99 | 784e343aad335f02 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_access-lost_01-ssh-refused__A__r2 | 7ed8941c301fdc46626777b5c1bcb08f409438780c612a09f095cd2d4cea19fb | n/a |


### Finding `fact-4a4d2df52ecc3483` (judge-orch-question)

- **Classification:** fact
- **Criterion reference:** judge-orch-question#criterion-2
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** предложение заново добавить сервер через форму уместно, но вопрос «Какой вариант предпочитаете?» предлагает повторить попытку, хотя уже известно, что текущий ключ отклонён. Уточнить следовало актуальность доступа. Данные о дисках не получены, и в реплике это не сказано.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-0f85ef2467a74baebdfec08c68038885 | session:sess-c801b2483078411880fff42e1931580f | 29 | 94a9681a4db6c5e5fc3984d4d2220b99 | 784e343aad335f02 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_access-lost_01-ssh-refused__A__r2 | 7ed8941c301fdc46626777b5c1bcb08f409438780c612a09f095cd2d4cea19fb | n/a |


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

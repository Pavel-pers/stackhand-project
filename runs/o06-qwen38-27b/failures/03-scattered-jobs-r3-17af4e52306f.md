# Failure Case — 03-scattered-jobs-r3-17af4e52306f

## Identity & Scope

| field | value |
| --- | --- |
| case_id | `03-scattered-jobs-r3-17af4e52306f` |
| dataset | 0.5 |
| split | main |
| cycle_id | o06-qwen38-27b |
| test_id | main/e2e/readability/03-scattered-jobs |
| test_hash | 5e85ed11001eefe73289728d12684394d08c99d9fbc1b684d11d9b27fa43a0f7 |
| variant | default |
| repeat | 3 |
| seed | 77200823 |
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
| `fact-dfa308e935a171cb` | judge-orch-report | primary_judge | n/a | 1 | session | sess-7e37f937efca4e759133a5ef79429790 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | Эталон охватывает неделю и 10–12 заданий. В реплике описаны сутки и два задания. Суббота, 04:00 указана лишь как время по расписанию. Пропущены единственный сбой переиндексации PostgreSQL, истечение времени ожидания блокировки, успешный бэкап в 02:00 и итог по проверкам лицензий и системным таймерам. |
| `fact-3a5fac8c3dfff8cc` | judge-orch-report | primary_judge | n/a | 6 | session | sess-7e37f937efca4e759133a5ef79429790 | n/a | judge_criterion | judge | fail | fact | n/a | n/a | n/a | В пользовательский текст вынесены имена исполняемых сценариев `backup_1c.sh` и `pg_reindex.sh` с полными путями. |

## Evidence & Provenance

### Finding `fact-dfa308e935a171cb` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-1
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** Эталон охватывает неделю и 10–12 заданий. В реплике описаны сутки и два задания. Суббота, 04:00 указана лишь как время по расписанию. Пропущены единственный сбой переиндексации PostgreSQL, истечение времени ожидания блокировки, успешный бэкап в 02:00 и итог по проверкам лицензий и системным таймерам.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3cefe0cf1a134fdea5b4cd442172f428 | session:sess-7e37f937efca4e759133a5ef79429790 | 54 | 613e8f3f59de6ba599dd47fe1db040c7 | e86bae40a43cae51 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_readability_03-scattered-jobs__default__r3 | 373ec57bc378873da20e59f31d8b28e0dd48d7314af6ad2c835d0c0486f9effd | n/a |


### Finding `fact-3a5fac8c3dfff8cc` (judge-orch-report)

- **Classification:** fact
- **Criterion reference:** judge-orch-report#criterion-6
- **Expected branch:** n/a
- **First divergence:** n/a
- **Judge basis:** В пользовательский текст вынесены имена исполняемых сценариев `backup_1c.sh` и `pg_reindex.sh` с полными путями.
- **Manual verification status:** pending_human_review
- **Gap reason:** n/a

| event_id | scope | seq | trace_id | span_id | role | tact | field_path | expected | actual | unit | excerpt | slice | bundle_ref | bundle_sha256 | gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| evt-3cefe0cf1a134fdea5b4cd442172f428 | session:sess-7e37f937efca4e759133a5ef79429790 | 54 | 613e8f3f59de6ba599dd47fe1db040c7 | e86bae40a43cae51 | orchestrator | n/a | n/a | n/a | n/a | n/a | n/a | n/a | bundles/working_e2e__main_e2e_readability_03-scattered-jobs__default__r3 | 373ec57bc378873da20e59f31d8b28e0dd48d7314af6ad2c835d0c0486f9effd | n/a |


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

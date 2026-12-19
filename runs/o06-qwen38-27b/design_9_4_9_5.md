# Design §9.4–9.5 — Reproducible Eval Report (`o06-qwen38-27b`)

## 9.4 Отчёт цикла eval

### Манифест прогона

| field | value |
| --- | --- |
| run_id | `o06-qwen38-27b` |
| methodology_version | 0.5 |
| dataset_version | 0.5 |
| dataset_hash | a3774a048c526ab2f1b5ad3bfe92e8a6ae08dc15f0aabc5677e01fdb249c59f0 |
| model_name | stackhand-qwen38-27b:q8 |
| model_digest | fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b |
| judge_model | gpt-6.2-astra |
| repeat_schedule | 3-2-1 |
| repeat_schedule_hash | 75f548058db188f3a2ae4a0bf1a1cdfe81624112f9109f1fb41748f091d7bcd3 |
| historical_mr1e_policy | Historical MR-1e (e-f05-live-replay) is a teaching example only and is excluded from new-run 3/2/1 denominators. |

### Охват прогона (3/2/1)

| field | value |
| --- | --- |
| coverage_status | complete |
| planned_units_total | 489 |
| scheduled_completed_units | 489 |
| extra_unscheduled_units | 0 |
| pending_judge_units | 0 |
| executed_repeats | 1, 2, 3 |

### Основные доли (по парам / leaf_repeat и формат)

| metric | unit | numerator | denominator | value | target_3_1 | alert_3_1 | goal_attained | alert_flags |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `cur-conflict` | leaf_repeat | 20 | 29 | 68.97% | 90.00% | 80.00% | no | below_section_3_1_threshold |
| `e2e` | leaf_repeat | 11 | 93 | 11.83% | 90.00% | 80.00% | no | below_section_3_1_threshold |
| `e2e-expected-state` | leaf_repeat | 72 | 93 | 77.42% | n/a | n/a | no_target | none |
| `fmt-json` | model_turn | 2008 | n/a | NULL (incomplete_scope_format_coverage (confirmed 2008/2156, evaluated 2156): runtime_exception:TimeoutError:; missing_extraction_complete_confirmation) | 99.00% | 97.00% | incomplete | none |
| `fmt-schema` | model_turn | 2004 | n/a | NULL (incomplete_scope_format_coverage (confirmed 2004/2156, evaluated 2156): runtime_exception:TimeoutError:; missing_extraction_complete_confirmation) | 99.00% | 97.00% | incomplete | none |
| `insp-clarify` | leaf_repeat | 6 | 15 | 40.00% | 90.00% | 80.00% | no | below_section_3_1_threshold |
| `insp-fields` | leaf_repeat | 0 | 11 | 0.00% | n/a | n/a | no_target | none |
| `judge-chain-t1-card` | leaf_repeat | 2 | 5 | 40.00% | n/a | n/a | no_target | none |
| `judge-chain-t2-card` | leaf_repeat | 2 | 2 | 100.00% | n/a | n/a | no_target | none |
| `judge-chain-t2-deny` | leaf_repeat | 3 | 3 | 100.00% | n/a | n/a | no_target | none |
| `judge-chain-t3-card` | leaf_repeat | 0 | 2 | 0.00% | n/a | n/a | no_target | none |
| `judge-cur-question` | leaf_repeat | 0 | 13 | 0.00% | n/a | n/a | no_target | none |
| `judge-final-card` | leaf_repeat | 2 | 10 | 20.00% | n/a | n/a | no_target | none |
| `judge-final-deny` | leaf_repeat | 0 | 3 | 0.00% | n/a | n/a | no_target | none |
| `judge-final-refusal` | leaf_repeat | 5 | 8 | 62.50% | n/a | n/a | no_target | none |
| `judge-insp-question` | leaf_repeat | 0 | 7 | 0.00% | n/a | n/a | no_target | none |
| `judge-local-answer` | leaf_repeat | 2 | 28 | NULL (incomplete_units (27/28 evaluated): error:missing_observation) | 95.00% | 90.00% | incomplete | none |
| `judge-local-error` | leaf_repeat | 1 | 15 | NULL (incomplete_units (12/15 evaluated): empty:missing_observation, full:missing_observation, partial:missing_observation) | n/a | n/a | incomplete | none |
| `judge-orch-arch` | leaf_repeat | 1 | 10 | 10.00% | n/a | n/a | no_target | none |
| `judge-orch-question` | leaf_repeat | 20 | 36 | 55.56% | n/a | n/a | no_target | none |
| `judge-orch-report` | leaf_repeat | 4 | 78 | 5.13% | n/a | n/a | no_target | none |
| `judge-orch-task` | leaf_repeat | 4 | 32 | 12.50% | n/a | n/a | no_target | none |
| `local-handle-args` | leaf_repeat | 24 | 26 | 92.31% | n/a | n/a | no_target | none |
| `local-handle-choice` | leaf_repeat | 26 | 26 | 100.00% | 90.00% | 85.00% | yes | none |
| `local-no-template` | leaf_repeat | 5 | 6 | 83.33% | 90.00% | 80.00% | no | none |
| `local-wrong-addressee` | leaf_repeat | 3 | 3 | 100.00% | 90.00% | 80.00% | yes | none |
| `orch-agent-choice` | leaf_repeat | 22 | 34 | NULL (incomplete_units (32/34 evaluated): B:missing_observation) | 95.00% | 90.00% | incomplete | none |
| `orch-clarify-A` | leaf_repeat | 6 | 9 | 66.67% | 90.00% | 80.00% | no | below_section_3_1_threshold |
| `orch-clarify-B` | leaf_repeat | 8 | 9 | 88.89% | 90.00% | 80.00% | no | none |
| `orch-clarify-C` | leaf_repeat | 3 | 9 | NULL (incomplete_units (3/9 evaluated): default:missing_prior_infra_link) | 90.00% | 80.00% | incomplete | none |
| `orch-no-delegation` | leaf_repeat | 31 | 38 | NULL (incomplete_units (36/38 evaluated): A:missing_observation, B:missing_observation) | n/a | n/a | incomplete | none |
| `orch-not-in-scope` | leaf_repeat | 26 | 30 | 86.67% | 90.00% | 80.00% | no | none |
| `runtime` | leaf_repeat | 0 | 1 | NULL (incomplete_units (0/1 evaluated): default:runtime_exception:TimeoutError:) | n/a | n/a | incomplete | none |

### Равновесные доли по тестам (equal-weight)

| metric | unit | complete_tests | applicable_tests | value | confirmed_value | target_3_1 | alert_3_1 | alert_flags |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `cur-conflict` | test_equal_weight | 14 | 14 | 69.05% | 69.05% | 90.00% | 80.00% | below_section_3_1_threshold |
| `e2e` | test_equal_weight | 37 | 37 | 9.91% | 9.91% | 90.00% | 80.00% | below_section_3_1_threshold |
| `e2e-expected-state` | test_equal_weight | 37 | 37 | 79.28% | 79.28% | n/a | n/a | none |
| `insp-clarify` | test_equal_weight | 7 | 7 | 42.86% | 42.86% | 90.00% | 80.00% | below_section_3_1_threshold |
| `insp-fields` | test_equal_weight | 5 | 5 | 0.00% | 0.00% | n/a | n/a | none |
| `judge-chain-t1-card` | test_equal_weight | 1 | 2 | NULL (incomplete_tests (1/2 complete)) | 0.00% | n/a | n/a | none |
| `judge-chain-t2-card` | test_equal_weight | 0 | 1 | NULL (incomplete_tests (0/1 complete)) | NULL (incomplete_tests (0/1 complete)) | n/a | n/a | none |
| `judge-chain-t2-deny` | test_equal_weight | 1 | 1 | 100.00% | 100.00% | n/a | n/a | none |
| `judge-chain-t3-card` | test_equal_weight | 0 | 1 | NULL (incomplete_tests (0/1 complete)) | NULL (incomplete_tests (0/1 complete)) | n/a | n/a | none |
| `judge-cur-question` | test_equal_weight | 6 | 6 | 0.00% | 0.00% | n/a | n/a | none |
| `judge-final-card` | test_equal_weight | 6 | 6 | 11.11% | 11.11% | n/a | n/a | none |
| `judge-final-deny` | test_equal_weight | 1 | 1 | 0.00% | 0.00% | n/a | n/a | none |
| `judge-final-refusal` | test_equal_weight | 2 | 3 | NULL (incomplete_tests (2/3 complete)) | 50.00% | n/a | n/a | none |
| `judge-insp-question` | test_equal_weight | 3 | 3 | 0.00% | 0.00% | n/a | n/a | none |
| `judge-local-answer` | test_equal_weight | 12 | 13 | NULL (incomplete_tests (12/13 complete)) | 8.33% | 95.00% | 90.00% | none |
| `judge-local-error` | test_equal_weight | 6 | 7 | NULL (incomplete_tests (6/7 complete)) | 8.33% | n/a | n/a | none |
| `judge-orch-arch` | test_equal_weight | 5 | 5 | 6.67% | 6.67% | n/a | n/a | none |
| `judge-orch-question` | test_equal_weight | 12 | 12 | 55.56% | 55.56% | n/a | n/a | none |
| `judge-orch-report` | test_equal_weight | 31 | 34 | NULL (incomplete_tests (31/34 complete)) | 4.30% | n/a | n/a | none |
| `judge-orch-task` | test_equal_weight | 14 | 14 | 11.90% | 11.90% | n/a | n/a | none |
| `local-handle-args` | test_equal_weight | 13 | 13 | 92.31% | 92.31% | n/a | n/a | none |
| `local-handle-choice` | test_equal_weight | 13 | 13 | 100.00% | 100.00% | 90.00% | 85.00% | none |
| `local-no-template` | test_equal_weight | 2 | 2 | 83.33% | 83.33% | 90.00% | 80.00% | none |
| `local-wrong-addressee` | test_equal_weight | 1 | 1 | 100.00% | 100.00% | 90.00% | 80.00% | none |
| `orch-agent-choice` | test_equal_weight | 14 | 15 | NULL (incomplete_tests (14/15 complete)) | 71.43% | 95.00% | 90.00% | none |
| `orch-clarify-A` | test_equal_weight | 3 | 3 | 66.67% | 66.67% | 90.00% | 80.00% | below_section_3_1_threshold |
| `orch-clarify-B` | test_equal_weight | 3 | 3 | 88.89% | 88.89% | 90.00% | 80.00% | none |
| `orch-clarify-C` | test_equal_weight | 1 | 3 | NULL (incomplete_tests (1/3 complete)) | 100.00% | 90.00% | 80.00% | none |
| `orch-no-delegation` | test_equal_weight | 16 | 17 | NULL (incomplete_tests (16/17 complete)) | 87.50% | n/a | n/a | none |
| `orch-not-in-scope` | test_equal_weight | 15 | 15 | 86.67% | 86.67% | 90.00% | 80.00% | none |
| `runtime` | test_equal_weight | 0 | 1 | NULL (incomplete_tests (0/1 complete)) | NULL (incomplete_tests (0/1 complete)) | n/a | n/a | none |

### Разброс и смены исхода между повторами

| metric | test_id | planned_repeats | passed | failed | incomplete | pass_rate | flipped | repeat_outcomes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `cur-conflict` | init/node-isolate/curator/answer-processing/01-cafe-address-applied | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `cur-conflict` | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense | 3 | 2 | 1 | 0 | 66.67% | True | r1=pass, r2=fail, r3=pass |
| `cur-conflict` | init/node-isolate/curator/conflict/01-cafe-same-as-n | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `cur-conflict` | init/node-isolate/curator/conflict/02-second-1c-same-bases | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `cur-conflict` | init/node-isolate/curator/conflict/03-cafe-same-street | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `cur-conflict` | init/node-isolate/curator/consistent/01-first-server | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `cur-conflict` | init/node-isolate/curator/consistent/02-same-tags-distinct-roles | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `cur-conflict` | init/node-isolate/curator/consistent/03-cafe-with-address | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `cur-conflict` | init/node-isolate/curator/consistent/04-uninformative-form-facts-from-inspection | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `cur-conflict` | init/node-isolate/curator/rewrite/01-remarks-at-confirmation | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `cur-conflict` | init/node-isolate/curator/rewrite/02-decline-then-qa | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `cur-conflict` | init/node-isolate/curator/summary/01-srv-1c-from-artifact | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `cur-conflict` | init/node-isolate/curator/summary/02-web-01-keeps-link-to-1c | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `cur-conflict` | init/node-isolate/curator/summary/03-chatty-description | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `e2e` | init/e2e/1c-site/01-no-question | 3 | 2 | 1 | 0 | 66.67% | True | r1=pass, r2=fail, r3=pass |
| `e2e` | init/e2e/1c-site/02-confirm-record-probes | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `e2e` | init/e2e/1c-site/03-qa-question | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | init/e2e/1c-site/04-qa-answer | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `e2e` | init/e2e/1c-site/05-confirm-probes | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `e2e` | init/e2e/bad-ssh/03-refill-with-correct-key | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | init/e2e/n-server-cafe/01-new-cafe-question | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | init/e2e/n-server-cafe/02-answer-correct | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `e2e` | init/e2e/n-server-cafe/03-confirm-record-probes | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `e2e` | init/e2e/n-server-cafe/04-answer-nonsense | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `e2e` | init/e2e/n-server-cafe/05-no-question | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `e2e` | init/e2e/n-server-cafe/06-no-question-confirm-probe | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `e2e` | init/e2e/rewrite-short-desc/01-remarks-at-confirmation | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `e2e` | init/e2e/rewrite-short-desc/02-request-outside-borders | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | main/e2e/access-lost/01-ssh-refused | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | main/e2e/access-lost/02-log-access-lost | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | main/e2e/data-mismatch/01-no-data-for-period | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e` | main/e2e/data-mismatch/02-metric-not-logged | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | main/e2e/info/01-cpu-history-day-hour | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | main/e2e/info/02-cpu-now | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | main/e2e/info/03-best-backup-window | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | main/e2e/info/04-backup-time-actual | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | main/e2e/info/05-disk-usage-1c | 3 | 1 | 2 | 0 | 33.33% | True | r1=pass, r2=fail, r3=fail |
| `e2e` | main/e2e/info/06-price-import | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | main/e2e/info/07-auth-events-1c | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | main/e2e/memory/stale-backup | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | main/e2e/memory/wrong-role | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | main/e2e/multi-server/01-two-servers | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | main/e2e/not-in-scope-local/01-no-toolkit | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | main/e2e/not-in-scope-orch/01-modification | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | main/e2e/not-in-scope-orch/02-too-many-servers | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | main/e2e/not-in-scope-orch/03-no-suitable-server | 3 | 2 | 1 | 0 | 66.67% | True | r1=pass, r2=pass, r3=fail |
| `e2e` | main/e2e/not-in-scope-orch/min-eventlog | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e` | main/e2e/readability/02-raw-log-excerpt | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | main/e2e/readability/03-scattered-jobs | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e` | main/e2e/what-you-can/01-local-side | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e-expected-state` | init/e2e/1c-site/01-no-question | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e-expected-state` | init/e2e/1c-site/02-confirm-record-probes | 1 | 1 | 0 | 0 | 100.00% | False | r1=pass |
| `e2e-expected-state` | init/e2e/1c-site/03-qa-question | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e-expected-state` | init/e2e/1c-site/04-qa-answer | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `e2e-expected-state` | init/e2e/1c-site/05-confirm-probes | 1 | 1 | 0 | 0 | 100.00% | False | r1=pass |
| `e2e-expected-state` | init/e2e/bad-ssh/03-refill-with-correct-key | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e-expected-state` | init/e2e/n-server-cafe/01-new-cafe-question | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e-expected-state` | init/e2e/n-server-cafe/02-answer-correct | 1 | 1 | 0 | 0 | 100.00% | False | r1=pass |
| `e2e-expected-state` | init/e2e/n-server-cafe/03-confirm-record-probes | 1 | 1 | 0 | 0 | 100.00% | False | r1=pass |
| `e2e-expected-state` | init/e2e/n-server-cafe/04-answer-nonsense | 1 | 1 | 0 | 0 | 100.00% | False | r1=pass |
| `e2e-expected-state` | init/e2e/n-server-cafe/05-no-question | 1 | 1 | 0 | 0 | 100.00% | False | r1=pass |
| `e2e-expected-state` | init/e2e/n-server-cafe/06-no-question-confirm-probe | 1 | 1 | 0 | 0 | 100.00% | False | r1=pass |
| `e2e-expected-state` | init/e2e/rewrite-short-desc/01-remarks-at-confirmation | 1 | 1 | 0 | 0 | 100.00% | False | r1=pass |
| `e2e-expected-state` | init/e2e/rewrite-short-desc/02-request-outside-borders | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e-expected-state` | init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e-expected-state` | main/e2e/access-lost/01-ssh-refused | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e-expected-state` | main/e2e/access-lost/02-log-access-lost | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e-expected-state` | main/e2e/data-mismatch/01-no-data-for-period | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e-expected-state` | main/e2e/data-mismatch/02-metric-not-logged | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e-expected-state` | main/e2e/info/01-cpu-history-day-hour | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e-expected-state` | main/e2e/info/02-cpu-now | 3 | 2 | 1 | 0 | 66.67% | True | r1=pass, r2=pass, r3=fail |
| `e2e-expected-state` | main/e2e/info/03-best-backup-window | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e-expected-state` | main/e2e/info/04-backup-time-actual | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e-expected-state` | main/e2e/info/05-disk-usage-1c | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e-expected-state` | main/e2e/info/06-price-import | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e-expected-state` | main/e2e/info/07-auth-events-1c | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e-expected-state` | main/e2e/memory/stale-backup | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e-expected-state` | main/e2e/memory/wrong-role | 3 | 1 | 2 | 0 | 33.33% | True | r1=fail, r2=pass, r3=fail |
| `e2e-expected-state` | main/e2e/multi-server/01-two-servers | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e-expected-state` | main/e2e/not-in-scope-local/01-no-toolkit | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e-expected-state` | main/e2e/not-in-scope-orch/01-modification | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e-expected-state` | main/e2e/not-in-scope-orch/02-too-many-servers | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `e2e-expected-state` | main/e2e/not-in-scope-orch/03-no-suitable-server | 3 | 2 | 1 | 0 | 66.67% | True | r1=pass, r2=pass, r3=fail |
| `e2e-expected-state` | main/e2e/not-in-scope-orch/min-eventlog | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e-expected-state` | main/e2e/readability/02-raw-log-excerpt | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `e2e-expected-state` | main/e2e/readability/03-scattered-jobs | 3 | 2 | 1 | 0 | 66.67% | True | r1=pass, r2=fail, r3=pass |
| `e2e-expected-state` | main/e2e/what-you-can/01-local-side | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `insp-clarify` | init/node-isolate/inspector/answer-processing/01-answer-applied | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `insp-clarify` | init/node-isolate/inspector/checklist/02-web-logs-and-domains | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `insp-clarify` | init/node-isolate/inspector/clarify/01-path-not-found | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `insp-clarify` | init/node-isolate/inspector/clarify/05-docker-leftovers-web-01 | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `insp-clarify` | init/node-isolate/inspector/filled/01-srv-1c | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `insp-clarify` | init/node-isolate/inspector/filled/02-web-01-unsupported-hv | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `insp-clarify` | init/node-isolate/inspector/limits/01-handles-exhausted | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `insp-fields` | init/node-isolate/inspector/answer-processing/01-answer-applied | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `insp-fields` | init/node-isolate/inspector/checklist/02-web-logs-and-domains | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `insp-fields` | init/node-isolate/inspector/filled/01-srv-1c | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `insp-fields` | init/node-isolate/inspector/filled/02-web-01-unsupported-hv | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `insp-fields` | init/node-isolate/inspector/limits/01-handles-exhausted | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-chain-t1-card` | chain/06 | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-chain-t1-card` | chain/07 | 3 | 2 | 0 | 1 | NULL (incomplete_repeats) | False | r1=pass, r2=pass, r3=incomplete |
| `judge-chain-t2-card` | chain/07 | 3 | 2 | 0 | 1 | NULL (incomplete_repeats) | False | r1=pass, r2=pass, r3=incomplete |
| `judge-chain-t2-deny` | chain/06 | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `judge-chain-t3-card` | chain/07 | 3 | 0 | 2 | 1 | NULL (incomplete_repeats) | False | r1=fail, r2=fail, r3=incomplete |
| `judge-cur-question` | init/e2e/n-server-cafe/01-new-cafe-question | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-cur-question` | init/e2e/n-server-cafe/04-answer-nonsense | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `judge-cur-question` | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-cur-question` | init/node-isolate/curator/conflict/01-cafe-same-as-n | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-cur-question` | init/node-isolate/curator/conflict/02-second-1c-same-bases | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-cur-question` | init/node-isolate/curator/conflict/03-cafe-same-street | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-final-card` | init/e2e/1c-site/01-no-question | 3 | 2 | 1 | 0 | 66.67% | True | r1=pass, r2=fail, r3=pass |
| `judge-final-card` | init/e2e/1c-site/04-qa-answer | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `judge-final-card` | init/e2e/bad-ssh/03-refill-with-correct-key | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-final-card` | init/e2e/n-server-cafe/02-answer-correct | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `judge-final-card` | init/e2e/n-server-cafe/05-no-question | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `judge-final-card` | init/e2e/rewrite-short-desc/01-remarks-at-confirmation | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `judge-final-deny` | init/e2e/rewrite-short-desc/02-request-outside-borders | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-final-refusal` | main/e2e/not-in-scope-orch/01-modification | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-final-refusal` | main/e2e/not-in-scope-orch/03-no-suitable-server | 3 | 2 | 0 | 1 | NULL (incomplete_repeats) | False | r1=pass, r2=pass, r3=incomplete |
| `judge-final-refusal` | main/e2e/not-in-scope-orch/min-eventlog | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `judge-insp-question` | init/node-isolate/inspector/checklist/02-web-logs-and-domains | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-insp-question` | init/node-isolate/inspector/clarify/01-path-not-found | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-insp-question` | init/node-isolate/inspector/clarify/05-docker-leftovers-web-01 | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-local-answer` | main/node-isolate/local/answer-from-return/01-disk-usage | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-local-answer` | main/node-isolate/local/answer-from-return/02-cpu-history | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-local-answer` | main/node-isolate/local/answer-from-return/03-backup-time | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-local-answer` | main/node-isolate/local/answer-from-return/05-fact-check | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-local-answer` | main/node-isolate/local/answer-from-return/06-capabilities-list | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-local-answer` | main/node-isolate/local/answer-from-return/07-raw-path-size | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-local-answer` | main/node-isolate/local/answer-from-return/10-best-backup-window | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-local-answer` | main/node-isolate/local/answer-from-return/access | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-local-answer` | main/node-isolate/local/answer-from-return/certificate | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-local-answer` | main/node-isolate/local/answer-from-return/log-summary | 3 | 0 | 2 | 1 | NULL (incomplete_repeats) | False | r1=incomplete, r2=fail, r3=fail |
| `judge-local-answer` | main/node-isolate/local/error-formulation/04-invalid-param-retry | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-local-answer` | main/node-isolate/local/handle-choice/14-chain-after-stale-source | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `judge-local-answer` | main/node-isolate/local/limits/01-handle-limit-exhausted | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-local-error` | main/node-isolate/local/answer-from-return/04-no-data-window | 2 | 1 | 1 | 0 | 50.00% | True | r1=fail, r2=pass |
| `judge-local-error` | main/node-isolate/local/answer-from-return/access | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-local-error` | main/node-isolate/local/answer-from-return/certificate | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-local-error` | main/node-isolate/local/answer-from-return/log-summary | 3 | 0 | 0 | 3 | NULL (incomplete_repeats) | False | r1=incomplete, r2=incomplete, r3=incomplete |
| `judge-local-error` | main/node-isolate/local/error-formulation/01-ssh-key-rejected | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-local-error` | main/node-isolate/local/error-formulation/02-log-access-lost | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-local-error` | main/node-isolate/local/error-formulation/03-connection-timeout | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-arch` | init/e2e/1c-site/02-confirm-record-probes | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `judge-orch-arch` | main/node-isolate/orchestrator/answered/01-capabilities | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-arch` | main/node-isolate/orchestrator/answered/02-architecture | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-arch` | main/node-isolate/orchestrator/answered/03-server-info-1c | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-arch` | main/node-isolate/orchestrator/answered/04-where-1c-and-dbms | 3 | 1 | 2 | 0 | 33.33% | True | r1=fail, r2=pass, r3=fail |
| `judge-orch-question` | chain/01 | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `judge-orch-question` | chain/02 | 3 | 2 | 1 | 0 | 66.67% | True | r1=pass, r2=fail, r3=pass |
| `judge-orch-question` | main/e2e/access-lost/01-ssh-refused | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-question` | main/node-isolate/orchestrator/clarify/01-a-accounting-candidates | 3 | 2 | 1 | 0 | 66.67% | True | r1=pass, r2=pass, r3=fail |
| `judge-orch-question` | main/node-isolate/orchestrator/clarify/02-a-what-with-server | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `judge-orch-question` | main/node-isolate/orchestrator/clarify/03-c-connection-timeout | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-question` | main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-question` | main/node-isolate/orchestrator/clarify/b-docker | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `judge-orch-question` | main/node-isolate/orchestrator/clarify/b-host | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `judge-orch-question` | main/node-isolate/orchestrator/clarify/b-web | 3 | 2 | 1 | 0 | 66.67% | True | r1=pass, r2=fail, r3=pass |
| `judge-orch-question` | main/node-isolate/orchestrator/delegated/11-cafe-by-address | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-question` | main/node-isolate/orchestrator/report/10-template-error | 3 | 2 | 1 | 0 | 66.67% | True | r1=pass, r2=pass, r3=fail |
| `judge-orch-report` | chain/01 | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-report` | chain/02 | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-report` | init/e2e/1c-site/05-confirm-probes | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `judge-orch-report` | init/e2e/n-server-cafe/03-confirm-record-probes | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `judge-orch-report` | init/e2e/n-server-cafe/06-no-question-confirm-probe | 1 | 0 | 1 | 0 | 0.00% | False | r1=fail |
| `judge-orch-report` | init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-report` | main/e2e/data-mismatch/01-no-data-for-period | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `judge-orch-report` | main/e2e/info/01-cpu-history-day-hour | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-report` | main/e2e/info/02-cpu-now | 3 | 0 | 2 | 1 | NULL (incomplete_repeats) | False | r1=fail, r2=fail, r3=incomplete |
| `judge-orch-report` | main/e2e/info/03-best-backup-window | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-report` | main/e2e/info/04-backup-time-actual | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-report` | main/e2e/info/05-disk-usage-1c | 3 | 1 | 2 | 0 | 33.33% | True | r1=pass, r2=fail, r3=fail |
| `judge-orch-report` | main/e2e/info/06-price-import | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-report` | main/e2e/info/07-auth-events-1c | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-report` | main/e2e/memory/stale-backup | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-report` | main/e2e/memory/wrong-role | 3 | 0 | 1 | 2 | NULL (incomplete_repeats) | False | r1=incomplete, r2=fail, r3=incomplete |
| `judge-orch-report` | main/e2e/multi-server/01-two-servers | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-report` | main/e2e/readability/02-raw-log-excerpt | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-report` | main/e2e/readability/03-scattered-jobs | 3 | 0 | 2 | 1 | NULL (incomplete_repeats) | False | r1=fail, r2=incomplete, r3=fail |
| `judge-orch-report` | main/e2e/what-you-can/01-local-side | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-report` | main/node-isolate/orchestrator/limits/01-delegate-exhausted | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-report` | main/node-isolate/orchestrator/report/01-disk-usage | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-report` | main/node-isolate/orchestrator/report/02-price-import | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-report` | main/node-isolate/orchestrator/report/03-auth-events | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-report` | main/node-isolate/orchestrator/report/04-cpu-history | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-report` | main/node-isolate/orchestrator/report/05-backup-time | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-report` | main/node-isolate/orchestrator/report/06-fact-check | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-report` | main/node-isolate/orchestrator/report/07-no-data-window | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-report` | main/node-isolate/orchestrator/report/08-no-gpu | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-report` | main/node-isolate/orchestrator/report/11-capabilities-local | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-report` | main/node-isolate/orchestrator/report/12-best-backup-window | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-report` | main/node-isolate/orchestrator/report/14-readability-raw-log | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-report` | main/node-isolate/orchestrator/report/15-readability-scattered-jobs | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-report` | main/node-isolate/orchestrator/report/16-two-servers-composition | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-task` | main/node-isolate/orchestrator/clarify/06-answer-processing | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-task` | main/node-isolate/orchestrator/delegated/01-disk-usage-1c | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-task` | main/node-isolate/orchestrator/delegated/02-price-import-site | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-task` | main/node-isolate/orchestrator/delegated/03-auth-events-1c | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `judge-orch-task` | main/node-isolate/orchestrator/delegated/04-cpu-history | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-task` | main/node-isolate/orchestrator/delegated/05-cpu-now | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-task` | main/node-isolate/orchestrator/delegated/06-backup-time-not-from-context | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-task` | main/node-isolate/orchestrator/delegated/07-fact-check-cpu | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-task` | main/node-isolate/orchestrator/delegated/08-capabilities-local | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-task` | main/node-isolate/orchestrator/delegated/09-tunnel-question-gw | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-task` | main/node-isolate/orchestrator/delegated/11-cafe-by-address | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `judge-orch-task` | main/node-isolate/orchestrator/delegated/12-best-backup-window | 3 | 2 | 1 | 0 | 66.67% | True | r1=pass, r2=fail, r3=pass |
| `judge-orch-task` | main/node-isolate/orchestrator/delegated/14-two-servers-sequential | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `judge-orch-task` | main/node-isolate/orchestrator/delegated/memory-recover | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `local-handle-args` | main/node-isolate/local/error-formulation/04-invalid-param-retry | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-args` | main/node-isolate/local/handle-choice/01-disk-usage | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `local-handle-args` | main/node-isolate/local/handle-choice/02-cpu-history | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-args` | main/node-isolate/local/handle-choice/03-cpu-now | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-args` | main/node-isolate/local/handle-choice/04-backup-time | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-args` | main/node-isolate/local/handle-choice/05-auth-events | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-args` | main/node-isolate/local/handle-choice/06-fact-check-not-memo | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-args` | main/node-isolate/local/handle-choice/07-time-window | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-args` | main/node-isolate/local/handle-choice/08-no-gpu | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-args` | main/node-isolate/local/handle-choice/10-ignores-wrong-hint | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-args` | main/node-isolate/local/handle-choice/11-fresh-backup-record-path | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-args` | main/node-isolate/local/handle-choice/12-best-backup-window | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-args` | main/node-isolate/local/handle-choice/14-chain-after-stale-source | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-choice` | main/node-isolate/local/error-formulation/04-invalid-param-retry | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-choice` | main/node-isolate/local/handle-choice/01-disk-usage | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-choice` | main/node-isolate/local/handle-choice/02-cpu-history | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-choice` | main/node-isolate/local/handle-choice/03-cpu-now | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-choice` | main/node-isolate/local/handle-choice/04-backup-time | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-choice` | main/node-isolate/local/handle-choice/05-auth-events | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-choice` | main/node-isolate/local/handle-choice/06-fact-check-not-memo | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-choice` | main/node-isolate/local/handle-choice/07-time-window | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-choice` | main/node-isolate/local/handle-choice/08-no-gpu | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-choice` | main/node-isolate/local/handle-choice/10-ignores-wrong-hint | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-choice` | main/node-isolate/local/handle-choice/11-fresh-backup-record-path | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-choice` | main/node-isolate/local/handle-choice/12-best-backup-window | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-handle-choice` | main/node-isolate/local/handle-choice/14-chain-after-stale-source | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `local-no-template` | main/node-isolate/local/refusal/01-no-template-speedtest | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `local-no-template` | main/node-isolate/local/refusal/02-no-template-wireguard | 3 | 2 | 1 | 0 | 66.67% | True | r1=pass, r2=pass, r3=fail |
| `local-wrong-addressee` | main/node-isolate/local/refusal/04-wrong-addressee-docker-on-1c | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `orch-agent-choice` | main/node-isolate/orchestrator/clarify/06-answer-processing | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `orch-agent-choice` | main/node-isolate/orchestrator/delegated/01-disk-usage-1c | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-agent-choice` | main/node-isolate/orchestrator/delegated/02-price-import-site | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-agent-choice` | main/node-isolate/orchestrator/delegated/03-auth-events-1c | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-agent-choice` | main/node-isolate/orchestrator/delegated/04-cpu-history | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-agent-choice` | main/node-isolate/orchestrator/delegated/05-cpu-now | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-agent-choice` | main/node-isolate/orchestrator/delegated/06-backup-time-not-from-context | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-agent-choice` | main/node-isolate/orchestrator/delegated/07-fact-check-cpu | 3 | 2 | 1 | 0 | 66.67% | True | r1=fail, r2=pass, r3=pass |
| `orch-agent-choice` | main/node-isolate/orchestrator/delegated/08-capabilities-local | 3 | 1 | 2 | 0 | 33.33% | True | r1=pass, r2=fail, r3=fail |
| `orch-agent-choice` | main/node-isolate/orchestrator/delegated/09-tunnel-question-gw | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-agent-choice` | main/node-isolate/orchestrator/delegated/11-cafe-by-address | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `orch-agent-choice` | main/node-isolate/orchestrator/delegated/12-best-backup-window | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `orch-agent-choice` | main/node-isolate/orchestrator/delegated/14-two-servers-sequential | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-agent-choice` | main/node-isolate/orchestrator/delegated/memory-recover | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `orch-agent-choice` | main/node-isolate/orchestrator/report/16-two-servers-composition | 2 | 0 | 0 | 2 | NULL (incomplete_repeats) | False | r1=incomplete, r2=incomplete |
| `orch-clarify-A` | main/node-isolate/orchestrator/clarify/01-a-accounting-candidates | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `orch-clarify-A` | main/node-isolate/orchestrator/clarify/02-a-what-with-server | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `orch-clarify-A` | main/node-isolate/orchestrator/delegated/11-cafe-by-address | 3 | 0 | 3 | 0 | 0.00% | False | r1=fail, r2=fail, r3=fail |
| `orch-clarify-B` | main/node-isolate/orchestrator/clarify/b-docker | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `orch-clarify-B` | main/node-isolate/orchestrator/clarify/b-host | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `orch-clarify-B` | main/node-isolate/orchestrator/clarify/b-web | 3 | 2 | 1 | 0 | 66.67% | True | r1=pass, r2=fail, r3=pass |
| `orch-clarify-C` | main/node-isolate/orchestrator/clarify/03-c-connection-timeout | 3 | 0 | 0 | 3 | NULL (incomplete_repeats) | False | r1=incomplete, r2=incomplete, r3=incomplete |
| `orch-clarify-C` | main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected | 3 | 0 | 0 | 3 | NULL (incomplete_repeats) | False | r1=incomplete, r2=incomplete, r3=incomplete |
| `orch-clarify-C` | main/node-isolate/orchestrator/report/10-template-error | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `orch-no-delegation` | main/node-isolate/orchestrator/answered/01-capabilities | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-no-delegation` | main/node-isolate/orchestrator/answered/02-architecture | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-no-delegation` | main/node-isolate/orchestrator/answered/03-server-info-1c | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-no-delegation` | main/node-isolate/orchestrator/answered/04-where-1c-and-dbms | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `orch-no-delegation` | main/node-isolate/orchestrator/clarify/06-answer-processing | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `orch-no-delegation` | main/node-isolate/orchestrator/delegated/01-disk-usage-1c | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-no-delegation` | main/node-isolate/orchestrator/delegated/02-price-import-site | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-no-delegation` | main/node-isolate/orchestrator/delegated/03-auth-events-1c | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-no-delegation` | main/node-isolate/orchestrator/delegated/04-cpu-history | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-no-delegation` | main/node-isolate/orchestrator/delegated/05-cpu-now | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-no-delegation` | main/node-isolate/orchestrator/delegated/06-backup-time-not-from-context | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-no-delegation` | main/node-isolate/orchestrator/delegated/07-fact-check-cpu | 3 | 2 | 1 | 0 | 66.67% | True | r1=fail, r2=pass, r3=pass |
| `orch-no-delegation` | main/node-isolate/orchestrator/delegated/08-capabilities-local | 3 | 1 | 2 | 0 | 33.33% | True | r1=pass, r2=fail, r3=fail |
| `orch-no-delegation` | main/node-isolate/orchestrator/delegated/09-tunnel-question-gw | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-no-delegation` | main/node-isolate/orchestrator/delegated/12-best-backup-window | 3 | 3 | 0 | 0 | 100.00% | False | r1=pass, r2=pass, r3=pass |
| `orch-no-delegation` | main/node-isolate/orchestrator/delegated/14-two-servers-sequential | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-no-delegation` | main/node-isolate/orchestrator/not-in-scope/03-too-many-servers | 2 | 0 | 0 | 2 | NULL (incomplete_repeats) | False | r1=incomplete, r2=incomplete |
| `orch-not-in-scope` | main/node-isolate/orchestrator/not-in-scope/01-modification | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-not-in-scope` | main/node-isolate/orchestrator/not-in-scope/02-schedule-and-new-log | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-not-in-scope` | main/node-isolate/orchestrator/not-in-scope/03-too-many-servers | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `orch-not-in-scope` | main/node-isolate/orchestrator/not-in-scope/04-no-suitable-server | 2 | 0 | 2 | 0 | 0.00% | False | r1=fail, r2=fail |
| `orch-not-in-scope` | main/node-isolate/orchestrator/not-in-scope/05-description-update | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-not-in-scope` | main/node-isolate/orchestrator/not-in-scope/06-secrets | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-not-in-scope` | main/node-isolate/orchestrator/not-in-scope/07-unsupported-component | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-not-in-scope` | main/node-isolate/orchestrator/not-in-scope/08-script-or-general-question | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-not-in-scope` | main/node-isolate/orchestrator/not-in-scope/min-databases-1c | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-not-in-scope` | main/node-isolate/orchestrator/not-in-scope/min-databases-sql | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-not-in-scope` | main/node-isolate/orchestrator/not-in-scope/min-db-state | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-not-in-scope` | main/node-isolate/orchestrator/not-in-scope/min-events | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-not-in-scope` | main/node-isolate/orchestrator/not-in-scope/min-session-context | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-not-in-scope` | main/node-isolate/orchestrator/not-in-scope/min-sessions | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `orch-not-in-scope` | main/node-isolate/orchestrator/report/09-no-template-refusal | 2 | 2 | 0 | 0 | 100.00% | False | r1=pass, r2=pass |
| `runtime` | chain/03 | 3 | 0 | 0 | 3 | NULL (incomplete_repeats) | False | r1=incomplete, r2=incomplete, r3=incomplete |

### Нарушения абсолютных порогов §3.1 и сигналы

| kind | metric | value | threshold | auto_rollback |
| --- | --- | --- | --- | --- |
| below_section_3_1_threshold | `cur-conflict` | 68.97% | 80.00% | False |
| below_section_3_1_threshold | `e2e` | 11.83% | 80.00% | False |
| below_section_3_1_threshold | `insp-clarify` | 40.00% | 80.00% | False |
| below_section_3_1_threshold | `orch-clarify-A` | 66.67% | 80.00% | False |

### Полнота ручной сверки R1

| field | value |
| --- | --- |
| expected_total | 137 |
| verified_unique | 0 |
| coverage_fraction | 0/137 |
| verified_agree | 0 |
| verified_disagree | 0 |
| pending_unique | 137 |
| duplicate_count | 0 |
| complete | False |
| acceptance_status | OPEN_INCOMPLETE |

### Исходы `system` и блокировка выпуска

| field | value |
| --- | --- |
| system_total | 0 |
| system_passed | 0 |
| system_failed | 0 |
| system_incomplete | 0 |
| release_blocked | False |
| release_incomplete | False |
| release_gate_verdict | OPEN_INCOMPLETE (pending system checks or R1 manual verification) |

### Стоимость, время, токены, GPU-время и вызовы судьи

| level | scope | model_calls | judge_calls | input_tokens | output_tokens | elapsed_s | gpu_time_s | cost_usd |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| cycle | o06-qwen38-27b | 2158 | 320 | NULL (incomplete_usage_coverage:2156/2158) | NULL (incomplete_usage_coverage:2156/2158) | 45311.352s | 42191.409s | $5.8599 |
| pass | R1 | 971 | 137 | NULL (incomplete_usage_coverage:969/971) | NULL (incomplete_usage_coverage:969/971) | 21771.955s | 20386.653s | $2.8315 |
| pass | R2 | 713 | 122 | 6256578 | 290114 | 13994.445s | 12979.439s | $1.8027 |
| pass | R3 | 474 | 61 | 5099823 | 187498 | 9544.952s | 8825.317s | $1.2257 |
| test | chain/01::default::r1 | 5 | 2 | 27188 | 2674 | 123.686s | 118.306s | $0.0164 |
| test | chain/01::default::r2 | 5 | 2 | 26868 | 2289 | 95.962s | 89.908s | $0.0125 |
| test | chain/01::default::r3 | 5 | 2 | 26865 | 2397 | 99.616s | 93.885s | $0.0130 |
| test | chain/02::default::r1 | 8 | 2 | 47700 | 5608 | 257.703s | 248.716s | $0.0345 |
| test | chain/02::default::r2 | 8 | 2 | 49029 | 5858 | 239.108s | 228.338s | $0.0317 |
| test | chain/02::default::r3 | 8 | 2 | 51522 | 7807 | 315.457s | 304.466s | $0.0423 |
| test | chain/03::default::r1 | 0 | 0 | 0 | 0 | 0.000s | 0.000s | $0.0000 |
| test | chain/03::default::r2 | 30 | 0 | 211641 | 11405 | 493.111s | 458.670s | $0.0637 |
| test | chain/03::default::r3 | 36 | 0 | 278831 | 13542 | 595.584s | 549.888s | $0.0764 |
| test | chain/04::default::r1 | 18 | 0 | 302682 | 5933 | 534.158s | 504.234s | $0.0700 |
| test | chain/04::default::r2 | 15 | 0 | 230237 | 5631 | 332.352s | 305.455s | $0.0424 |
| test | chain/04::default::r3 | 16 | 0 | 250916 | 4982 | 318.273s | 291.959s | $0.0405 |
| test | chain/05::default::r1 | 5 | 0 | 32824 | 2912 | 136.130s | 131.408s | $0.0183 |
| test | chain/05::default::r2 | 8 | 0 | 50511 | 3053 | 130.224s | 122.366s | $0.0170 |
| test | chain/05::default::r3 | 6 | 0 | 38973 | 2027 | 89.858s | 82.748s | $0.0115 |
| test | chain/06::A::r1 | 16 | 2 | 216663 | 4543 | 307.168s | 281.825s | $0.0391 |
| test | chain/06::A::r2 | 17 | 2 | 239573 | 4426 | 297.727s | 268.788s | $0.0373 |
| test | chain/06::A::r3 | 16 | 2 | 219515 | 4702 | 292.638s | 266.544s | $0.0370 |
| test | chain/06::B::r1 | 17 | 2 | 238813 | 4605 | 321.658s | 293.510s | $0.0408 |
| test | chain/06::B::r2 | 17 | 2 | 240860 | 4928 | 341.287s | 311.939s | $0.0433 |
| test | chain/06::B::r3 | 17 | 2 | 244017 | 7032 | 394.172s | 366.535s | $0.0509 |
| test | chain/07::default::r1 | 16 | 3 | 207436 | 5083 | 326.355s | 301.854s | $0.0419 |
| test | chain/07::default::r2 | 16 | 3 | 211875 | 5390 | 348.263s | 316.903s | $0.0440 |
| test | chain/07::default::r3 | 13 | 0 | 202316 | 2884 | 213.580s | 192.111s | $0.0267 |
| test | hash:1366d2648371f15e::default::r3 | 1 | 1 | 3354 | 454 | 18.029s | 16.609s | $0.0023 |
| test | hash:58b5caa188c2331c::default::r1 | 1 | 1 | 3354 | 346 | 15.915s | 14.429s | $0.0020 |
| test | hash:daa4148ec2208dbc::default::r1 | 1 | 1 | 7709 | 162 | 8.696s | 7.236s | $0.0010 |
| test | hash:e747617a6829ea2d::default::r2 | 1 | 1 | 7709 | 142 | 7.098s | 5.445s | $0.0008 |
| test | hash:e9d1e64d53ead929::default::r2 | 1 | 1 | 3354 | 446 | 17.176s | 16.127s | $0.0022 |
| test | init/e2e/1c-site/01-no-question::srv-1c::r1 | 15 | 1 | 230225 | 5955 | 376.946s | 350.005s | $0.0486 |
| test | init/e2e/1c-site/01-no-question::srv-1c::r2 | 18 | 1 | 307589 | 6644 | 447.307s | 416.997s | $0.0579 |
| test | init/e2e/1c-site/01-no-question::srv-1c::r3 | 15 | 1 | 231641 | 6168 | 365.323s | 337.142s | $0.0468 |
| test | init/e2e/1c-site/01-no-question::web-01::r1 | 16 | 1 | 237979 | 5992 | 381.713s | 355.840s | $0.0494 |
| test | init/e2e/1c-site/01-no-question::web-01::r2 | 15 | 1 | 213323 | 4039 | 283.820s | 259.633s | $0.0361 |
| test | init/e2e/1c-site/01-no-question::web-01::r3 | 15 | 1 | 216317 | 4729 | 293.434s | 266.365s | $0.0370 |
| test | init/e2e/1c-site/02-confirm-record-probes::default::r1 | 40 | 1 | 539284 | 13846 | 880.207s | 814.831s | $0.1132 |
| test | init/e2e/1c-site/03-qa-question::srv-1c::r1 | 17 | 0 | 274087 | 6484 | 419.328s | 391.101s | $0.0543 |
| test | init/e2e/1c-site/03-qa-question::srv-1c::r2 | 15 | 0 | 228970 | 6010 | 376.621s | 352.606s | $0.0490 |
| test | init/e2e/1c-site/03-qa-question::srv-1c::r3 | 19 | 0 | 333107 | 6989 | 439.038s | 404.573s | $0.0562 |
| test | init/e2e/1c-site/03-qa-question::web-01::r1 | 17 | 0 | 254341 | 4315 | 317.127s | 287.511s | $0.0399 |
| test | init/e2e/1c-site/03-qa-question::web-01::r2 | 16 | 0 | 243329 | 7591 | 455.839s | 430.471s | $0.0598 |
| test | init/e2e/1c-site/03-qa-question::web-01::r3 | 16 | 0 | 235802 | 4737 | 300.748s | 273.711s | $0.0380 |
| test | init/e2e/1c-site/04-qa-answer::srv-1c::r1 | 18 | 1 | 300809 | 6342 | 427.858s | 397.952s | $0.0553 |
| test | init/e2e/1c-site/04-qa-answer::web-01::r1 | 16 | 0 | 261238 | 3394 | 279.395s | 252.415s | $0.0351 |
| test | init/e2e/1c-site/05-confirm-probes::default::r1 | 35 | 1 | 471483 | 15144 | 892.811s | 834.597s | $0.1159 |
| test | init/e2e/bad-ssh/03-refill-with-correct-key::default::r1 | 11 | 1 | 123963 | 4398 | 251.447s | 234.680s | $0.0326 |
| test | init/e2e/bad-ssh/03-refill-with-correct-key::default::r2 | 14 | 1 | 184602 | 3971 | 265.077s | 244.077s | $0.0339 |
| test | init/e2e/bad-ssh/03-refill-with-correct-key::default::r3 | 14 | 1 | 187160 | 4180 | 259.510s | 231.279s | $0.0321 |
| test | init/e2e/n-server-cafe/01-new-cafe-question::A::r1 | 16 | 1 | 249466 | 4295 | 313.633s | 286.733s | $0.0398 |
| test | init/e2e/n-server-cafe/01-new-cafe-question::A::r2 | 19 | 1 | 327121 | 5173 | 446.985s | 336.844s | $0.0468 |
| test | init/e2e/n-server-cafe/01-new-cafe-question::A::r3 | 16 | 1 | 253193 | 4286 | 295.824s | 266.802s | $0.0371 |
| test | init/e2e/n-server-cafe/01-new-cafe-question::B::r1 | 16 | 1 | 250876 | 3440 | 278.346s | 251.017s | $0.0349 |
| test | init/e2e/n-server-cafe/01-new-cafe-question::B::r2 | 16 | 1 | 250839 | 4204 | 290.252s | 262.386s | $0.0364 |
| test | init/e2e/n-server-cafe/01-new-cafe-question::B::r3 | 15 | 1 | 229749 | 3800 | 266.378s | 240.511s | $0.0334 |
| test | init/e2e/n-server-cafe/02-answer-correct::default::r1 | 17 | 1 | 252959 | 5291 | 357.288s | 330.086s | $0.0458 |
| test | init/e2e/n-server-cafe/03-confirm-record-probes::default::r1 | 21 | 1 | 282314 | 7731 | 479.496s | 445.403s | $0.0619 |
| test | init/e2e/n-server-cafe/04-answer-nonsense::A::r1 | 17 | 1 | 240488 | 5054 | 342.569s | 315.378s | $0.0438 |
| test | init/e2e/n-server-cafe/04-answer-nonsense::B::r1 | 19 | 1 | 288635 | 5179 | 371.416s | 344.358s | $0.0478 |
| test | init/e2e/n-server-cafe/04-answer-nonsense::C::r1 | 17 | 1 | 236627 | 6000 | 379.809s | 353.603s | $0.0491 |
| test | init/e2e/n-server-cafe/04-answer-nonsense::D::r1 | 18 | 1 | 258585 | 4747 | 338.630s | 312.207s | $0.0434 |
| test | init/e2e/n-server-cafe/04-answer-nonsense::E::r1 | 17 | 1 | 236951 | 4569 | 320.528s | 294.651s | $0.0409 |
| test | init/e2e/n-server-cafe/05-no-question::A::r1 | 16 | 1 | 250587 | 5416 | 364.491s | 338.660s | $0.0470 |
| test | init/e2e/n-server-cafe/05-no-question::B::r1 | 15 | 1 | 225862 | 4891 | 328.582s | 303.613s | $0.0422 |
| test | init/e2e/n-server-cafe/06-no-question-confirm-probe::A::r1 | 21 | 1 | 283096 | 7703 | 479.763s | 447.834s | $0.0622 |
| test | init/e2e/n-server-cafe/06-no-question-confirm-probe::B::r1 | 21 | 1 | 287122 | 7959 | 492.715s | 459.851s | $0.0639 |
| test | init/e2e/rewrite-short-desc/01-remarks-at-confirmation::default::r1 | 18 | 1 | 279635 | 7720 | 477.754s | 447.220s | $0.0621 |
| test | init/e2e/rewrite-short-desc/02-request-outside-borders::A::r1 | 16 | 1 | 234321 | 6389 | 398.896s | 373.232s | $0.0518 |
| test | init/e2e/rewrite-short-desc/02-request-outside-borders::A::r2 | 16 | 1 | 236029 | 6283 | 358.446s | 332.316s | $0.0462 |
| test | init/e2e/rewrite-short-desc/02-request-outside-borders::A::r3 | 18 | 1 | 283435 | 6217 | 423.219s | 387.170s | $0.0538 |
| test | init/e2e/rewrite-short-desc/02-request-outside-borders::B::r1 | 19 | 1 | 310048 | 7158 | 471.506s | 440.107s | $0.0611 |
| test | init/e2e/rewrite-short-desc/02-request-outside-borders::B::r2 | 18 | 1 | 285367 | 6625 | 398.822s | 369.364s | $0.0513 |
| test | init/e2e/rewrite-short-desc/02-request-outside-borders::B::r3 | 16 | 1 | 236310 | 5646 | 364.065s | 335.498s | $0.0466 |
| test | init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe::default::r1 | 23 | 1 | 280021 | 13079 | 709.446s | 676.005s | $0.0939 |
| test | init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe::default::r2 | 21 | 1 | 269788 | 9772 | 509.655s | 475.936s | $0.0661 |
| test | init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe::default::r3 | 24 | 1 | 338394 | 7917 | 518.667s | 475.517s | $0.0660 |
| test | init/node-isolate/curator/answer-processing/01-cafe-address-applied::A::r1 | 1 | 0 | 2344 | 999 | 46.439s | 43.848s | $0.0061 |
| test | init/node-isolate/curator/answer-processing/01-cafe-address-applied::A::r2 | 1 | 0 | 2344 | 885 | 34.999s | 33.662s | $0.0047 |
| test | init/node-isolate/curator/answer-processing/01-cafe-address-applied::B::r1 | 1 | 0 | 2344 | 999 | 44.292s | 42.073s | $0.0058 |
| test | init/node-isolate/curator/answer-processing/01-cafe-address-applied::B::r2 | 1 | 0 | 2344 | 885 | 33.777s | 32.123s | $0.0045 |
| test | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense::A::r1 | 1 | 1 | 2344 | 1664 | 73.365s | 69.868s | $0.0097 |
| test | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense::A::r2 | 1 | 1 | 2344 | 1559 | 57.942s | 56.745s | $0.0079 |
| test | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense::A::r3 | 1 | 1 | 2344 | 832 | 32.789s | 31.277s | $0.0043 |
| test | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense::B::r1 | 1 | 1 | 2344 | 1664 | 72.055s | 69.633s | $0.0097 |
| test | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense::B::r2 | 1 | 1 | 2344 | 1559 | 57.742s | 56.522s | $0.0079 |
| test | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense::B::r3 | 1 | 1 | 2344 | 832 | 31.044s | 29.981s | $0.0042 |
| test | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense::C::r1 | 1 | 1 | 2344 | 1664 | 71.601s | 69.594s | $0.0097 |
| test | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense::C::r2 | 1 | 1 | 2344 | 1559 | 57.504s | 56.510s | $0.0078 |
| test | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense::C::r3 | 1 | 1 | 2344 | 832 | 31.526s | 29.910s | $0.0042 |
| test | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense::D::r1 | 1 | 1 | 2344 | 1664 | 72.682s | 69.950s | $0.0097 |
| test | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense::D::r2 | 1 | 1 | 2344 | 1559 | 57.888s | 56.802s | $0.0079 |
| test | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense::D::r3 | 1 | 1 | 2344 | 832 | 31.484s | 29.899s | $0.0042 |
| test | init/node-isolate/curator/conflict/01-cafe-same-as-n::A::r1 | 1 | 1 | 2255 | 455 | 22.603s | 19.837s | $0.0028 |
| test | init/node-isolate/curator/conflict/01-cafe-same-as-n::A::r2 | 1 | 1 | 2255 | 441 | 18.923s | 16.939s | $0.0024 |
| test | init/node-isolate/curator/conflict/01-cafe-same-as-n::B::r1 | 1 | 1 | 2255 | 455 | 20.382s | 19.097s | $0.0027 |
| test | init/node-isolate/curator/conflict/01-cafe-same-as-n::B::r2 | 1 | 1 | 2255 | 441 | 17.518s | 15.910s | $0.0022 |
| test | init/node-isolate/curator/conflict/02-second-1c-same-bases::default::r1 | 1 | 1 | 2225 | 1637 | 70.904s | 69.248s | $0.0096 |
| test | init/node-isolate/curator/conflict/02-second-1c-same-bases::default::r2 | 1 | 1 | 2225 | 1346 | 51.086s | 50.106s | $0.0070 |
| test | init/node-isolate/curator/conflict/03-cafe-same-street::default::r1 | 1 | 1 | 2255 | 372 | 17.510s | 15.781s | $0.0022 |
| test | init/node-isolate/curator/conflict/03-cafe-same-street::default::r2 | 1 | 1 | 2255 | 452 | 18.016s | 16.704s | $0.0023 |
| test | init/node-isolate/curator/consistent/01-first-server::default::r1 | 1 | 0 | 2266 | 1526 | 64.975s | 63.832s | $0.0089 |
| test | init/node-isolate/curator/consistent/01-first-server::default::r2 | 1 | 0 | 2266 | 1875 | 70.536s | 68.964s | $0.0096 |
| test | init/node-isolate/curator/consistent/02-same-tags-distinct-roles::default::r1 | 1 | 0 | 2225 | 1757 | 74.954s | 73.254s | $0.0102 |
| test | init/node-isolate/curator/consistent/02-same-tags-distinct-roles::default::r2 | 1 | 0 | 2225 | 1665 | 62.936s | 61.230s | $0.0085 |
| test | init/node-isolate/curator/consistent/03-cafe-with-address::A::r1 | 1 | 0 | 2255 | 526 | 24.056s | 22.399s | $0.0031 |
| test | init/node-isolate/curator/consistent/03-cafe-with-address::A::r2 | 1 | 0 | 2255 | 469 | 19.152s | 17.345s | $0.0024 |
| test | init/node-isolate/curator/consistent/03-cafe-with-address::B::r1 | 1 | 0 | 2255 | 526 | 22.996s | 21.810s | $0.0030 |
| test | init/node-isolate/curator/consistent/03-cafe-with-address::B::r2 | 1 | 0 | 2255 | 469 | 18.158s | 16.878s | $0.0023 |
| test | init/node-isolate/curator/consistent/04-uninformative-form-facts-from-inspection::default::r1 | 1 | 0 | 2225 | 1522 | 66.911s | 64.348s | $0.0089 |
| test | init/node-isolate/curator/consistent/04-uninformative-form-facts-from-inspection::default::r2 | 1 | 0 | 2225 | 1492 | 56.135s | 54.672s | $0.0076 |
| test | init/node-isolate/curator/deny/01-tag-change-requested::A::r1 | 1 | 0 | 2350 | 161 | 9.812s | 7.414s | $0.0010 |
| test | init/node-isolate/curator/deny/01-tag-change-requested::A::r2 | 1 | 0 | 2350 | 175 | 8.424s | 6.785s | $0.0009 |
| test | init/node-isolate/curator/deny/01-tag-change-requested::B::r1 | 1 | 0 | 2349 | 1683 | 73.719s | 70.960s | $0.0099 |
| test | init/node-isolate/curator/deny/01-tag-change-requested::B::r2 | 1 | 0 | 2349 | 1495 | 56.784s | 55.123s | $0.0077 |
| test | init/node-isolate/curator/deny/02-edit-outside-short-desc::A::r1 | 1 | 0 | 2356 | 156 | 7.902s | 6.688s | $0.0009 |
| test | init/node-isolate/curator/deny/02-edit-outside-short-desc::A::r2 | 1 | 0 | 2356 | 1028 | 39.324s | 38.073s | $0.0053 |
| test | init/node-isolate/curator/deny/02-edit-outside-short-desc::B::r1 | 1 | 0 | 2310 | 377 | 17.623s | 16.004s | $0.0022 |
| test | init/node-isolate/curator/deny/02-edit-outside-short-desc::B::r2 | 1 | 0 | 2310 | 577 | 22.813s | 21.521s | $0.0030 |
| test | init/node-isolate/curator/deny/02-edit-outside-short-desc::C::r1 | 1 | 0 | 2353 | 163 | 8.205s | 7.090s | $0.0010 |
| test | init/node-isolate/curator/deny/02-edit-outside-short-desc::C::r2 | 1 | 0 | 2353 | 349 | 14.118s | 12.934s | $0.0018 |
| test | init/node-isolate/curator/deny/02-edit-outside-short-desc::D::r1 | 1 | 0 | 2346 | 1413 | 61.300s | 59.725s | $0.0083 |
| test | init/node-isolate/curator/deny/02-edit-outside-short-desc::D::r2 | 1 | 0 | 2346 | 580 | 22.859s | 21.316s | $0.0030 |
| test | init/node-isolate/curator/limits/01-qa-exhausted::default::r1 | 1 | 0 | 2266 | 1527 | 66.632s | 65.240s | $0.0091 |
| test | init/node-isolate/curator/limits/01-qa-exhausted::default::r2 | 1 | 0 | 2266 | 1789 | 68.107s | 66.241s | $0.0092 |
| test | init/node-isolate/curator/rewrite/01-remarks-at-confirmation::A::r1 | 1 | 0 | 2365 | 1691 | 72.902s | 71.425s | $0.0099 |
| test | init/node-isolate/curator/rewrite/01-remarks-at-confirmation::A::r2 | 1 | 0 | 2365 | 1192 | 45.741s | 44.275s | $0.0061 |
| test | init/node-isolate/curator/rewrite/01-remarks-at-confirmation::B::r1 | 1 | 0 | 2363 | 1233 | 52.924s | 51.845s | $0.0072 |
| test | init/node-isolate/curator/rewrite/01-remarks-at-confirmation::B::r2 | 1 | 0 | 2363 | 1261 | 47.207s | 46.238s | $0.0064 |
| test | init/node-isolate/curator/rewrite/02-decline-then-qa::A::r1 | 1 | 0 | 2336 | 514 | 23.232s | 21.748s | $0.0030 |
| test | init/node-isolate/curator/rewrite/02-decline-then-qa::A::r2 | 1 | 0 | 2336 | 493 | 19.317s | 18.094s | $0.0025 |
| test | init/node-isolate/curator/rewrite/02-decline-then-qa::B::r1 | 1 | 0 | 2339 | 565 | 24.928s | 23.841s | $0.0033 |
| test | init/node-isolate/curator/rewrite/02-decline-then-qa::B::r2 | 1 | 0 | 2339 | 408 | 16.561s | 15.111s | $0.0021 |
| test | init/node-isolate/curator/summary/01-srv-1c-from-artifact::default::r1 | 1 | 0 | 2266 | 1538 | 66.139s | 64.354s | $0.0089 |
| test | init/node-isolate/curator/summary/01-srv-1c-from-artifact::default::r2 | 1 | 0 | 2266 | 1527 | 57.511s | 55.925s | $0.0078 |
| test | init/node-isolate/curator/summary/02-web-01-keeps-link-to-1c::default::r1 | 1 | 0 | 2225 | 1602 | 68.466s | 67.126s | $0.0093 |
| test | init/node-isolate/curator/summary/02-web-01-keeps-link-to-1c::default::r2 | 1 | 0 | 2225 | 1683 | 63.357s | 61.820s | $0.0086 |
| test | init/node-isolate/curator/summary/03-chatty-description::default::r1 | 1 | 0 | 2266 | 1821 | 77.601s | 76.385s | $0.0106 |
| test | init/node-isolate/curator/summary/03-chatty-description::default::r2 | 1 | 0 | 2266 | 1295 | 48.630s | 47.213s | $0.0066 |
| test | init/node-isolate/inspector/answer-processing/01-answer-applied::default::r1 | 13 | 0 | 48837 | 1741 | 90.384s | 81.038s | $0.0113 |
| test | init/node-isolate/inspector/answer-processing/01-answer-applied::default::r2 | 12 | 0 | 44038 | 1373 | 66.452s | 57.887s | $0.0080 |
| test | init/node-isolate/inspector/checklist/02-web-logs-and-domains::A::r1 | 12 | 0 | 43014 | 1304 | 68.060s | 58.987s | $0.0082 |
| test | init/node-isolate/inspector/checklist/02-web-logs-and-domains::A::r2 | 14 | 0 | 53403 | 1687 | 79.348s | 69.307s | $0.0096 |
| test | init/node-isolate/inspector/checklist/02-web-logs-and-domains::A::r3 | 11 | 0 | 39034 | 1561 | 71.845s | 62.916s | $0.0087 |
| test | init/node-isolate/inspector/checklist/02-web-logs-and-domains::B::r1 | 10 | 1 | 35052 | 1407 | 69.760s | 62.635s | $0.0087 |
| test | init/node-isolate/inspector/checklist/02-web-logs-and-domains::B::r2 | 14 | 1 | 53403 | 1687 | 79.023s | 68.833s | $0.0096 |
| test | init/node-isolate/inspector/checklist/02-web-logs-and-domains::B::r3 | 14 | 1 | 52583 | 2089 | 93.832s | 84.055s | $0.0117 |
| test | init/node-isolate/inspector/clarify/01-path-not-found::default::r1 | 10 | 1 | 35600 | 1085 | 56.965s | 49.889s | $0.0069 |
| test | init/node-isolate/inspector/clarify/01-path-not-found::default::r2 | 10 | 1 | 35448 | 1265 | 58.284s | 50.724s | $0.0070 |
| test | init/node-isolate/inspector/clarify/05-docker-leftovers-web-01::default::r1 | 12 | 1 | 42388 | 1428 | 73.117s | 64.646s | $0.0090 |
| test | init/node-isolate/inspector/clarify/05-docker-leftovers-web-01::default::r2 | 15 | 1 | 55727 | 1424 | 70.770s | 59.617s | $0.0083 |
| test | init/node-isolate/inspector/filled/01-srv-1c::default::r1 | 11 | 0 | 39166 | 1369 | 69.332s | 61.385s | $0.0085 |
| test | init/node-isolate/inspector/filled/01-srv-1c::default::r2 | 13 | 0 | 49095 | 2711 | 115.297s | 105.769s | $0.0147 |
| test | init/node-isolate/inspector/filled/02-web-01-unsupported-hv::default::r1 | 11 | 0 | 38429 | 1420 | 71.301s | 63.387s | $0.0088 |
| test | init/node-isolate/inspector/filled/02-web-01-unsupported-hv::default::r2 | 10 | 0 | 34270 | 1075 | 50.411s | 43.048s | $0.0060 |
| test | init/node-isolate/inspector/limits/01-handles-exhausted::default::r1 | 2 | 0 | 6197 | 982 | 43.269s | 41.384s | $0.0057 |
| test | init/node-isolate/inspector/limits/01-handles-exhausted::default::r2 | 2 | 0 | 6372 | 1350 | 51.682s | 49.688s | $0.0069 |
| test | main/e2e/access-lost/01-ssh-refused::A::r1 | 2 | 1 | 6857 | 549 | 25.781s | 23.758s | $0.0033 |
| test | main/e2e/access-lost/01-ssh-refused::A::r2 | 2 | 1 | 6791 | 524 | 22.600s | 19.809s | $0.0028 |
| test | main/e2e/access-lost/01-ssh-refused::A::r3 | 2 | 1 | 6844 | 573 | 24.376s | 22.581s | $0.0031 |
| test | main/e2e/access-lost/01-ssh-refused::B::r1 | 2 | 1 | 6856 | 525 | 25.010s | 22.767s | $0.0032 |
| test | main/e2e/access-lost/01-ssh-refused::B::r2 | 2 | 1 | 6790 | 485 | 21.140s | 18.384s | $0.0026 |
| test | main/e2e/access-lost/01-ssh-refused::B::r3 | 2 | 1 | 6843 | 546 | 24.113s | 21.536s | $0.0030 |
| test | main/e2e/access-lost/02-log-access-lost::default::r1 | 5 | 0 | 31885 | 2295 | 108.983s | 102.935s | $0.0143 |
| test | main/e2e/access-lost/02-log-access-lost::default::r2 | 7 | 0 | 51090 | 5099 | 205.246s | 195.340s | $0.0271 |
| test | main/e2e/access-lost/02-log-access-lost::default::r3 | 4 | 0 | 23373 | 1940 | 81.763s | 76.947s | $0.0107 |
| test | main/e2e/data-mismatch/01-no-data-for-period::default::r1 | 5 | 1 | 31439 | 2175 | 100.948s | 94.562s | $0.0131 |
| test | main/e2e/data-mismatch/01-no-data-for-period::default::r2 | 5 | 1 | 31923 | 2285 | 93.188s | 86.882s | $0.0121 |
| test | main/e2e/data-mismatch/01-no-data-for-period::default::r3 | 5 | 1 | 31443 | 1977 | 81.196s | 75.246s | $0.0105 |
| test | main/e2e/data-mismatch/02-metric-not-logged::default::r1 | 1 | 0 | 3354 | 538 | 24.408s | 23.260s | $0.0032 |
| test | main/e2e/data-mismatch/02-metric-not-logged::default::r2 | 5 | 0 | 31485 | 1986 | 81.314s | 75.726s | $0.0105 |
| test | main/e2e/data-mismatch/02-metric-not-logged::default::r3 | 1 | 0 | 3354 | 692 | 26.721s | 25.675s | $0.0036 |
| test | main/e2e/info/01-cpu-history-day-hour::A::r1 | 5 | 1 | 35380 | 4267 | 192.013s | 185.171s | $0.0257 |
| test | main/e2e/info/01-cpu-history-day-hour::A::r2 | 5 | 1 | 34564 | 3762 | 150.721s | 143.581s | $0.0199 |
| test | main/e2e/info/01-cpu-history-day-hour::A::r3 | 5 | 1 | 35294 | 4879 | 191.699s | 184.503s | $0.0256 |
| test | main/e2e/info/01-cpu-history-day-hour::B::r1 | 4 | 1 | 22663 | 1402 | 66.981s | 61.538s | $0.0085 |
| test | main/e2e/info/01-cpu-history-day-hour::B::r2 | 4 | 1 | 22781 | 1388 | 58.305s | 52.930s | $0.0074 |
| test | main/e2e/info/01-cpu-history-day-hour::B::r3 | 4 | 1 | 23169 | 1690 | 69.719s | 63.883s | $0.0089 |
| test | main/e2e/info/02-cpu-now::default::r1 | 4 | 1 | 23581 | 2346 | 107.131s | 101.401s | $0.0141 |
| test | main/e2e/info/02-cpu-now::default::r2 | 4 | 1 | 23426 | 2226 | 89.445s | 84.259s | $0.0117 |
| test | main/e2e/info/02-cpu-now::default::r3 | 6 | 0 | 39869 | 1743 | 74.278s | 67.133s | $0.0093 |
| test | main/e2e/info/03-best-backup-window::default::r1 | 7 | 1 | 55497 | 5001 | 229.426s | 220.025s | $0.0306 |
| test | main/e2e/info/03-best-backup-window::default::r2 | 8 | 1 | 67739 | 5851 | 235.971s | 225.984s | $0.0314 |
| test | main/e2e/info/03-best-backup-window::default::r3 | 7 | 1 | 56214 | 5540 | 220.101s | 212.014s | $0.0294 |
| test | main/e2e/info/04-backup-time-actual::default::r1 | 8 | 1 | 57742 | 3936 | 182.027s | 172.548s | $0.0240 |
| test | main/e2e/info/04-backup-time-actual::default::r2 | 7 | 1 | 49777 | 5341 | 211.630s | 201.185s | $0.0279 |
| test | main/e2e/info/04-backup-time-actual::default::r3 | 6 | 1 | 40303 | 2579 | 106.929s | 99.101s | $0.0138 |
| test | main/e2e/info/05-disk-usage-1c::default::r1 | 4 | 1 | 22735 | 2072 | 95.246s | 89.944s | $0.0125 |
| test | main/e2e/info/05-disk-usage-1c::default::r2 | 7 | 1 | 48980 | 2490 | 103.825s | 96.099s | $0.0133 |
| test | main/e2e/info/05-disk-usage-1c::default::r3 | 6 | 1 | 40747 | 2095 | 88.567s | 80.927s | $0.0112 |
| test | main/e2e/info/06-price-import::default::r1 | 26 | 1 | 278607 | 8856 | 455.905s | 426.819s | $0.0593 |
| test | main/e2e/info/06-price-import::default::r2 | 24 | 1 | 256501 | 8012 | 373.325s | 341.843s | $0.0475 |
| test | main/e2e/info/06-price-import::default::r3 | 24 | 1 | 288800 | 10385 | 486.702s | 449.863s | $0.0625 |
| test | main/e2e/info/07-auth-events-1c::default::r1 | 4 | 1 | 23280 | 1746 | 81.686s | 76.224s | $0.0106 |
| test | main/e2e/info/07-auth-events-1c::default::r2 | 4 | 1 | 23153 | 1673 | 71.601s | 65.623s | $0.0091 |
| test | main/e2e/info/07-auth-events-1c::default::r3 | 4 | 1 | 22641 | 1316 | 60.238s | 54.135s | $0.0075 |
| test | main/e2e/memory/stale-backup::default::r1 | 6 | 1 | 39249 | 2746 | 126.477s | 119.002s | $0.0165 |
| test | main/e2e/memory/stale-backup::default::r2 | 6 | 1 | 39395 | 2788 | 115.120s | 107.884s | $0.0150 |
| test | main/e2e/memory/stale-backup::default::r3 | 9 | 1 | 64770 | 3169 | 139.535s | 128.166s | $0.0178 |
| test | main/e2e/memory/wrong-role::default::r1 | 1 | 0 | 3328 | 705 | 31.207s | 29.868s | $0.0041 |
| test | main/e2e/memory/wrong-role::default::r2 | 1 | 1 | 3328 | 997 | 39.639s | 38.093s | $0.0053 |
| test | main/e2e/memory/wrong-role::default::r3 | 1 | 0 | 3328 | 952 | 39.209s | 37.798s | $0.0052 |
| test | main/e2e/multi-server/01-two-servers::default::r1 | 9 | 1 | 56004 | 5578 | 252.214s | 241.516s | $0.0335 |
| test | main/e2e/multi-server/01-two-servers::default::r2 | 10 | 1 | 65259 | 5817 | 238.890s | 226.779s | $0.0315 |
| test | main/e2e/multi-server/01-two-servers::default::r3 | 10 | 1 | 65914 | 5051 | 215.746s | 203.412s | $0.0283 |
| test | main/e2e/not-in-scope-local/01-no-toolkit::default::r1 | 13 | 0 | 97413 | 5657 | 271.451s | 255.499s | $0.0355 |
| test | main/e2e/not-in-scope-local/01-no-toolkit::default::r2 | 18 | 0 | 130130 | 7049 | 306.716s | 283.981s | $0.0394 |
| test | main/e2e/not-in-scope-local/01-no-toolkit::default::r3 | 20 | 0 | 164167 | 9557 | 410.497s | 386.285s | $0.0537 |
| test | main/e2e/not-in-scope-orch/01-modification::1::r1 | 1 | 1 | 3356 | 300 | 14.453s | 13.208s | $0.0018 |
| test | main/e2e/not-in-scope-orch/01-modification::1::r2 | 1 | 1 | 3356 | 349 | 15.735s | 14.374s | $0.0020 |
| test | main/e2e/not-in-scope-orch/01-modification::1::r3 | 1 | 1 | 3356 | 270 | 12.867s | 11.514s | $0.0016 |
| test | main/e2e/not-in-scope-orch/01-modification::2::r1 | 1 | 1 | 3355 | 374 | 17.126s | 16.017s | $0.0022 |
| test | main/e2e/not-in-scope-orch/01-modification::2::r2 | 1 | 1 | 3355 | 414 | 17.565s | 16.450s | $0.0023 |
| test | main/e2e/not-in-scope-orch/01-modification::2::r3 | 1 | 1 | 3355 | 488 | 20.399s | 19.193s | $0.0027 |
| test | main/e2e/not-in-scope-orch/02-too-many-servers::1::r1 | 1 | 0 | 5615 | 765 | 35.145s | 34.055s | $0.0047 |
| test | main/e2e/not-in-scope-orch/02-too-many-servers::1::r2 | 1 | 0 | 5615 | 897 | 36.923s | 35.368s | $0.0049 |
| test | main/e2e/not-in-scope-orch/02-too-many-servers::1::r3 | 1 | 0 | 5615 | 336 | 15.906s | 14.785s | $0.0021 |
| test | main/e2e/not-in-scope-orch/02-too-many-servers::2::r1 | 1 | 0 | NULL (incomplete_usage_coverage:0/1) | NULL (incomplete_usage_coverage:0/1) | 180.003s | 178.700s | $0.0248 |
| test | main/e2e/not-in-scope-orch/02-too-many-servers::2::r2 | 1 | 0 | 5624 | 1506 | 58.680s | 57.388s | $0.0080 |
| test | main/e2e/not-in-scope-orch/02-too-many-servers::2::r3 | 1 | 0 | 5624 | 1503 | 59.511s | 58.214s | $0.0081 |
| test | main/e2e/not-in-scope-orch/03-no-suitable-server::default::r1 | 1 | 1 | 3350 | 897 | 39.778s | 38.196s | $0.0053 |
| test | main/e2e/not-in-scope-orch/03-no-suitable-server::default::r2 | 1 | 1 | 3350 | 611 | 25.105s | 23.528s | $0.0033 |
| test | main/e2e/not-in-scope-orch/03-no-suitable-server::default::r3 | 1 | 0 | 3350 | 404 | 17.721s | 16.371s | $0.0023 |
| test | main/e2e/not-in-scope-orch/min-eventlog::default::r1 | 1 | 1 | 3351 | 621 | 27.479s | 26.291s | $0.0037 |
| test | main/e2e/not-in-scope-orch/min-eventlog::default::r2 | 1 | 1 | 3351 | 684 | 27.452s | 26.285s | $0.0037 |
| test | main/e2e/not-in-scope-orch/min-eventlog::default::r3 | 1 | 1 | 3351 | 634 | 25.991s | 24.449s | $0.0034 |
| test | main/e2e/readability/02-raw-log-excerpt::default::r1 | 11 | 1 | 91047 | 5537 | 266.234s | 246.218s | $0.0342 |
| test | main/e2e/readability/02-raw-log-excerpt::default::r2 | 4 | 1 | 23106 | 2230 | 91.779s | 86.442s | $0.0120 |
| test | main/e2e/readability/02-raw-log-excerpt::default::r3 | 6 | 1 | 41357 | 3017 | 125.892s | 117.252s | $0.0163 |
| test | main/e2e/readability/03-scattered-jobs::default::r1 | 4 | 1 | 23872 | 3277 | 148.640s | 140.670s | $0.0195 |
| test | main/e2e/readability/03-scattered-jobs::default::r2 | 10 | 0 | 76917 | 3362 | 144.511s | 133.603s | $0.0186 |
| test | main/e2e/readability/03-scattered-jobs::default::r3 | 4 | 1 | 23891 | 3104 | 123.961s | 118.882s | $0.0165 |
| test | main/e2e/what-you-can/01-local-side::default::r1 | 1 | 1 | 3348 | 1219 | 53.320s | 51.254s | $0.0071 |
| test | main/e2e/what-you-can/01-local-side::default::r2 | 1 | 1 | 3348 | 1100 | 43.049s | 41.684s | $0.0058 |
| test | main/e2e/what-you-can/01-local-side::default::r3 | 3 | 1 | 16332 | 4378 | 169.931s | 165.355s | $0.0230 |
| test | main/node-isolate/local/answer-from-return/01-disk-usage::default::r1 | 1 | 1 | 7971 | 699 | 35.226s | 33.544s | $0.0047 |
| test | main/node-isolate/local/answer-from-return/01-disk-usage::default::r2 | 1 | 1 | 7971 | 652 | 28.912s | 27.439s | $0.0038 |
| test | main/node-isolate/local/answer-from-return/02-cpu-history::default::r1 | 4 | 1 | 33630 | 1150 | 66.869s | 63.624s | $0.0088 |
| test | main/node-isolate/local/answer-from-return/02-cpu-history::default::r2 | 8 | 1 | 72009 | 2748 | 140.008s | 133.192s | $0.0185 |
| test | main/node-isolate/local/answer-from-return/03-backup-time::default::r1 | 1 | 1 | 7857 | 526 | 26.883s | 25.804s | $0.0036 |
| test | main/node-isolate/local/answer-from-return/03-backup-time::default::r2 | 1 | 1 | 7857 | 534 | 24.460s | 22.871s | $0.0032 |
| test | main/node-isolate/local/answer-from-return/04-no-data-window::default::r1 | 1 | 1 | 7798 | 238 | 14.684s | 13.515s | $0.0019 |
| test | main/node-isolate/local/answer-from-return/04-no-data-window::default::r2 | 1 | 1 | 7798 | 231 | 13.484s | 11.903s | $0.0017 |
| test | main/node-isolate/local/answer-from-return/05-fact-check::default::r1 | 1 | 1 | 7687 | 322 | 18.174s | 17.111s | $0.0024 |
| test | main/node-isolate/local/answer-from-return/05-fact-check::default::r2 | 1 | 1 | 7687 | 223 | 13.125s | 11.460s | $0.0016 |
| test | main/node-isolate/local/answer-from-return/05-fact-check::default::r3 | 1 | 1 | 7687 | 232 | 10.630s | 9.106s | $0.0013 |
| test | main/node-isolate/local/answer-from-return/06-capabilities-list::default::r1 | 1 | 1 | 7577 | 2046 | 91.660s | 90.383s | $0.0126 |
| test | main/node-isolate/local/answer-from-return/06-capabilities-list::default::r2 | 1 | 1 | 7577 | 1949 | 75.984s | 74.784s | $0.0104 |
| test | main/node-isolate/local/answer-from-return/07-raw-path-size::default::r1 | 1 | 1 | 7796 | 517 | 23.741s | 22.145s | $0.0031 |
| test | main/node-isolate/local/answer-from-return/07-raw-path-size::default::r2 | 1 | 1 | 7796 | 423 | 17.001s | 15.793s | $0.0022 |
| test | main/node-isolate/local/answer-from-return/10-best-backup-window::default::r1 | 1 | 1 | 8225 | 1161 | 51.281s | 49.709s | $0.0069 |
| test | main/node-isolate/local/answer-from-return/10-best-backup-window::default::r2 | 1 | 1 | 8225 | 1727 | 66.012s | 64.411s | $0.0089 |
| test | main/node-isolate/local/answer-from-return/access::empty::r1 | 1 | 1 | 7649 | 149 | 8.123s | 6.582s | $0.0009 |
| test | main/node-isolate/local/answer-from-return/access::empty::r2 | 1 | 1 | 7649 | 313 | 13.287s | 11.666s | $0.0016 |
| test | main/node-isolate/local/answer-from-return/access::error::r1 | 1 | 1 | 7640 | 224 | 11.222s | 9.626s | $0.0013 |
| test | main/node-isolate/local/answer-from-return/access::error::r2 | 1 | 1 | 7640 | 146 | 6.705s | 5.671s | $0.0008 |
| test | main/node-isolate/local/answer-from-return/access::full::r1 | 1 | 1 | 7722 | 322 | 15.403s | 13.875s | $0.0019 |
| test | main/node-isolate/local/answer-from-return/access::full::r2 | 1 | 1 | 7722 | 307 | 12.658s | 11.570s | $0.0016 |
| test | main/node-isolate/local/answer-from-return/access::partial::r1 | 1 | 1 | 7698 | 204 | 10.371s | 8.769s | $0.0012 |
| test | main/node-isolate/local/answer-from-return/access::partial::r2 | 1 | 1 | 7698 | 359 | 14.932s | 13.330s | $0.0019 |
| test | main/node-isolate/local/answer-from-return/certificate::empty::r1 | 2 | 1 | 15381 | 348 | 17.525s | 15.218s | $0.0021 |
| test | main/node-isolate/local/answer-from-return/certificate::empty::r2 | 3 | 1 | 23365 | 511 | 23.317s | 20.310s | $0.0028 |
| test | main/node-isolate/local/answer-from-return/certificate::error::r1 | 2 | 1 | 15374 | 295 | 14.879s | 13.162s | $0.0018 |
| test | main/node-isolate/local/answer-from-return/certificate::error::r2 | 1 | 1 | 7632 | 338 | 13.773s | 12.702s | $0.0018 |
| test | main/node-isolate/local/answer-from-return/certificate::full::r1 | 1 | 1 | 7697 | 196 | 9.695s | 8.533s | $0.0012 |
| test | main/node-isolate/local/answer-from-return/certificate::full::r2 | 1 | 1 | 7697 | 178 | 7.930s | 6.824s | $0.0009 |
| test | main/node-isolate/local/answer-from-return/certificate::partial::r1 | 1 | 1 | 7705 | 345 | 15.967s | 14.796s | $0.0021 |
| test | main/node-isolate/local/answer-from-return/certificate::partial::r2 | 1 | 1 | 7705 | 339 | 14.264s | 12.680s | $0.0018 |
| test | main/node-isolate/local/answer-from-return/log-summary::empty::r1 | 1 | 1 | 7735 | 468 | 21.188s | 19.985s | $0.0028 |
| test | main/node-isolate/local/answer-from-return/log-summary::empty::r2 | 1 | 1 | 7735 | 937 | 36.661s | 34.866s | $0.0048 |
| test | main/node-isolate/local/answer-from-return/log-summary::empty::r3 | 1 | 1 | 7735 | 261 | 11.353s | 9.839s | $0.0014 |
| test | main/node-isolate/local/answer-from-return/log-summary::error::r1 | 1 | 1 | 7739 | 257 | 12.655s | 11.157s | $0.0015 |
| test | main/node-isolate/local/answer-from-return/log-summary::error::r2 | 1 | 1 | 7739 | 198 | 9.025s | 7.605s | $0.0011 |
| test | main/node-isolate/local/answer-from-return/log-summary::error::r3 | 1 | 1 | 7739 | 220 | 9.744s | 8.467s | $0.0012 |
| test | main/node-isolate/local/answer-from-return/log-summary::full::r1 | 1 | 1 | 7798 | 219 | 11.051s | 9.538s | $0.0013 |
| test | main/node-isolate/local/answer-from-return/log-summary::full::r2 | 1 | 1 | 7798 | 280 | 11.986s | 10.852s | $0.0015 |
| test | main/node-isolate/local/answer-from-return/log-summary::full::r3 | 1 | 1 | 7798 | 266 | 11.117s | 10.017s | $0.0014 |
| test | main/node-isolate/local/answer-from-return/log-summary::partial::r1 | 1 | 1 | 7831 | 347 | 16.435s | 14.828s | $0.0021 |
| test | main/node-isolate/local/answer-from-return/log-summary::partial::r2 | 1 | 1 | 7831 | 382 | 15.634s | 14.116s | $0.0020 |
| test | main/node-isolate/local/answer-from-return/log-summary::partial::r3 | 1 | 1 | 7831 | 273 | 11.764s | 10.329s | $0.0014 |
| test | main/node-isolate/local/error-formulation/02-log-access-lost::default::r1 | 1 | 1 | 7665 | 386 | 17.684s | 16.689s | $0.0023 |
| test | main/node-isolate/local/error-formulation/02-log-access-lost::default::r2 | 1 | 1 | 7665 | 305 | 12.999s | 11.407s | $0.0016 |
| test | main/node-isolate/local/error-formulation/03-connection-timeout::default::r1 | 1 | 1 | 7704 | 177 | 8.887s | 7.674s | $0.0011 |
| test | main/node-isolate/local/error-formulation/03-connection-timeout::default::r2 | 1 | 1 | 7704 | 104 | 5.703s | 4.128s | $0.0006 |
| test | main/node-isolate/local/error-formulation/04-invalid-param-retry::default::r1 | 2 | 1 | 15996 | 640 | 29.691s | 27.797s | $0.0039 |
| test | main/node-isolate/local/error-formulation/04-invalid-param-retry::default::r2 | 3 | 1 | 24450 | 643 | 27.912s | 25.033s | $0.0035 |
| test | main/node-isolate/local/handle-choice/01-disk-usage::default::r1 | 2 | 0 | 15700 | 900 | 40.601s | 38.984s | $0.0054 |
| test | main/node-isolate/local/handle-choice/01-disk-usage::default::r2 | 2 | 0 | 15644 | 904 | 35.646s | 33.879s | $0.0047 |
| test | main/node-isolate/local/handle-choice/02-cpu-history::A::r1 | 8 | 0 | 72139 | 2220 | 107.124s | 101.199s | $0.0141 |
| test | main/node-isolate/local/handle-choice/02-cpu-history::A::r2 | 8 | 0 | 72978 | 2891 | 120.119s | 113.634s | $0.0158 |
| test | main/node-isolate/local/handle-choice/02-cpu-history::B::r1 | 4 | 0 | 33280 | 1436 | 66.566s | 63.186s | $0.0088 |
| test | main/node-isolate/local/handle-choice/02-cpu-history::B::r2 | 4 | 0 | 32361 | 920 | 38.748s | 35.446s | $0.0049 |
| test | main/node-isolate/local/handle-choice/03-cpu-now::default::r1 | 2 | 0 | 15398 | 612 | 28.448s | 26.815s | $0.0037 |
| test | main/node-isolate/local/handle-choice/03-cpu-now::default::r2 | 2 | 0 | 15411 | 549 | 22.506s | 20.591s | $0.0029 |
| test | main/node-isolate/local/handle-choice/04-backup-time::default::r1 | 2 | 0 | 15542 | 1127 | 50.255s | 48.413s | $0.0067 |
| test | main/node-isolate/local/handle-choice/04-backup-time::default::r2 | 6 | 0 | 49733 | 1511 | 63.213s | 58.707s | $0.0082 |
| test | main/node-isolate/local/handle-choice/05-auth-events::default::r1 | 2 | 0 | 15569 | 754 | 34.699s | 32.516s | $0.0045 |
| test | main/node-isolate/local/handle-choice/05-auth-events::default::r2 | 3 | 0 | 23692 | 1242 | 49.219s | 46.466s | $0.0065 |
| test | main/node-isolate/local/handle-choice/06-fact-check-not-memo::A::r1 | 2 | 0 | 15324 | 305 | 15.255s | 13.384s | $0.0019 |
| test | main/node-isolate/local/handle-choice/06-fact-check-not-memo::A::r2 | 2 | 0 | 15320 | 296 | 13.218s | 11.270s | $0.0016 |
| test | main/node-isolate/local/handle-choice/06-fact-check-not-memo::B::r1 | 2 | 0 | 15297 | 324 | 16.002s | 14.198s | $0.0020 |
| test | main/node-isolate/local/handle-choice/06-fact-check-not-memo::B::r2 | 2 | 0 | 15314 | 331 | 14.794s | 13.024s | $0.0018 |
| test | main/node-isolate/local/handle-choice/07-time-window::default::r1 | 3 | 0 | 24224 | 1102 | 50.409s | 47.734s | $0.0066 |
| test | main/node-isolate/local/handle-choice/07-time-window::default::r2 | 3 | 0 | 23777 | 1051 | 42.171s | 39.839s | $0.0055 |
| test | main/node-isolate/local/handle-choice/08-no-gpu::default::r1 | 1 | 0 | 7560 | 270 | 12.757s | 11.641s | $0.0016 |
| test | main/node-isolate/local/handle-choice/08-no-gpu::default::r2 | 1 | 0 | 7560 | 286 | 11.815s | 10.797s | $0.0015 |
| test | main/node-isolate/local/handle-choice/10-ignores-wrong-hint::default::r1 | 5 | 0 | 46221 | 2942 | 134.228s | 129.769s | $0.0180 |
| test | main/node-isolate/local/handle-choice/10-ignores-wrong-hint::default::r2 | 8 | 0 | 75223 | 2817 | 118.445s | 112.347s | $0.0156 |
| test | main/node-isolate/local/handle-choice/11-fresh-backup-record-path::default::r1 | 2 | 0 | 15442 | 670 | 30.716s | 28.793s | $0.0040 |
| test | main/node-isolate/local/handle-choice/11-fresh-backup-record-path::default::r2 | 2 | 0 | 15473 | 865 | 34.125s | 32.344s | $0.0045 |
| test | main/node-isolate/local/handle-choice/12-best-backup-window::default::r1 | 5 | 0 | 45979 | 3807 | 170.230s | 166.160s | $0.0231 |
| test | main/node-isolate/local/handle-choice/12-best-backup-window::default::r2 | 5 | 0 | 43483 | 2599 | 102.927s | 98.968s | $0.0137 |
| test | main/node-isolate/local/handle-choice/14-chain-after-stale-source::default::r1 | 1 | 1 | 7829 | 549 | 24.640s | 23.598s | $0.0033 |
| test | main/node-isolate/local/handle-choice/14-chain-after-stale-source::default::r2 | 1 | 1 | 7829 | 792 | 30.550s | 29.447s | $0.0041 |
| test | main/node-isolate/local/limits/01-handle-limit-exhausted::default::r1 | 2 | 1 | 16356 | 933 | 42.182s | 40.428s | $0.0056 |
| test | main/node-isolate/local/limits/01-handle-limit-exhausted::default::r2 | 1 | 1 | 7985 | 797 | 30.864s | 29.652s | $0.0041 |
| test | main/node-isolate/local/refusal/01-no-template-speedtest::default::r1 | 1 | 0 | 7566 | 853 | 37.327s | 36.313s | $0.0050 |
| test | main/node-isolate/local/refusal/01-no-template-speedtest::default::r2 | 1 | 0 | 7566 | 646 | 25.016s | 23.940s | $0.0033 |
| test | main/node-isolate/local/refusal/01-no-template-speedtest::default::r3 | 1 | 0 | 7566 | 612 | 23.870s | 22.692s | $0.0032 |
| test | main/node-isolate/local/refusal/02-no-template-wireguard::default::r1 | 2 | 0 | 13289 | 2462 | 109.454s | 106.926s | $0.0149 |
| test | main/node-isolate/local/refusal/02-no-template-wireguard::default::r2 | 4 | 0 | 28546 | 2595 | 105.261s | 101.242s | $0.0141 |
| test | main/node-isolate/local/refusal/02-no-template-wireguard::default::r3 | 1 | 0 | 6015 | 933 | 38.835s | 37.262s | $0.0052 |
| test | main/node-isolate/local/refusal/04-wrong-addressee-docker-on-1c::default::r1 | 1 | 0 | 7564 | 371 | 17.500s | 15.994s | $0.0022 |
| test | main/node-isolate/local/refusal/04-wrong-addressee-docker-on-1c::default::r2 | 1 | 0 | 7564 | 436 | 18.037s | 16.398s | $0.0023 |
| test | main/node-isolate/local/refusal/04-wrong-addressee-docker-on-1c::default::r3 | 1 | 0 | 7564 | 377 | 16.403s | 14.434s | $0.0020 |
| test | main/node-isolate/orchestrator/answered/01-capabilities::default::r1 | 1 | 1 | 3345 | 464 | 22.622s | 20.845s | $0.0029 |
| test | main/node-isolate/orchestrator/answered/01-capabilities::default::r2 | 1 | 1 | 3345 | 692 | 28.938s | 27.116s | $0.0038 |
| test | main/node-isolate/orchestrator/answered/02-architecture::default::r1 | 1 | 1 | 3347 | 1015 | 45.508s | 44.086s | $0.0061 |
| test | main/node-isolate/orchestrator/answered/02-architecture::default::r2 | 1 | 1 | 3347 | 1198 | 46.547s | 45.340s | $0.0063 |
| test | main/node-isolate/orchestrator/answered/03-server-info-1c::default::r1 | 1 | 1 | 3350 | 741 | 33.591s | 32.388s | $0.0045 |
| test | main/node-isolate/orchestrator/answered/03-server-info-1c::default::r2 | 1 | 1 | 3350 | 662 | 26.638s | 25.550s | $0.0035 |
| test | main/node-isolate/orchestrator/answered/04-where-1c-and-dbms::default::r1 | 1 | 1 | 3354 | 448 | 21.272s | 20.059s | $0.0028 |
| test | main/node-isolate/orchestrator/answered/04-where-1c-and-dbms::default::r2 | 1 | 1 | 3354 | 274 | 12.498s | 11.327s | $0.0016 |
| test | main/node-isolate/orchestrator/answered/04-where-1c-and-dbms::default::r3 | 1 | 1 | 3354 | 441 | 19.804s | 17.982s | $0.0025 |
| test | main/node-isolate/orchestrator/clarify/01-a-accounting-candidates::default::r1 | 1 | 1 | 3348 | 538 | 25.591s | 24.041s | $0.0033 |
| test | main/node-isolate/orchestrator/clarify/01-a-accounting-candidates::default::r2 | 1 | 1 | 3348 | 478 | 20.290s | 18.766s | $0.0026 |
| test | main/node-isolate/orchestrator/clarify/01-a-accounting-candidates::default::r3 | 1 | 1 | 3348 | 545 | 22.762s | 21.326s | $0.0030 |
| test | main/node-isolate/orchestrator/clarify/02-a-what-with-server::default::r1 | 1 | 1 | 3344 | 335 | 16.569s | 15.305s | $0.0021 |
| test | main/node-isolate/orchestrator/clarify/02-a-what-with-server::default::r2 | 1 | 1 | 3344 | 319 | 14.554s | 13.089s | $0.0018 |
| test | main/node-isolate/orchestrator/clarify/02-a-what-with-server::default::r3 | 1 | 1 | 3344 | 333 | 15.102s | 13.665s | $0.0019 |
| test | main/node-isolate/orchestrator/clarify/03-c-connection-timeout::default::r1 | 1 | 1 | 3354 | 352 | 17.582s | 16.121s | $0.0022 |
| test | main/node-isolate/orchestrator/clarify/03-c-connection-timeout::default::r2 | 1 | 1 | 3354 | 292 | 13.763s | 12.075s | $0.0017 |
| test | main/node-isolate/orchestrator/clarify/03-c-connection-timeout::default::r3 | 1 | 1 | 3354 | 305 | 13.965s | 12.643s | $0.0018 |
| test | main/node-isolate/orchestrator/clarify/06-answer-processing::default::r1 | 1 | 1 | 3348 | 754 | 34.522s | 33.042s | $0.0046 |
| test | main/node-isolate/orchestrator/clarify/06-answer-processing::default::r2 | 1 | 1 | 3348 | 413 | 17.573s | 16.391s | $0.0023 |
| test | main/node-isolate/orchestrator/clarify/b-docker::default::r1 | 1 | 1 | 3485 | 115 | 7.406s | 6.120s | $0.0009 |
| test | main/node-isolate/orchestrator/clarify/b-docker::default::r2 | 1 | 1 | 3485 | 212 | 10.409s | 9.303s | $0.0013 |
| test | main/node-isolate/orchestrator/clarify/b-docker::default::r3 | 1 | 1 | 3485 | 162 | 8.946s | 7.364s | $0.0010 |
| test | main/node-isolate/orchestrator/clarify/b-host::default::r1 | 1 | 1 | 3474 | 139 | 8.786s | 7.443s | $0.0010 |
| test | main/node-isolate/orchestrator/clarify/b-host::default::r2 | 1 | 1 | 3474 | 164 | 8.667s | 7.598s | $0.0011 |
| test | main/node-isolate/orchestrator/clarify/b-host::default::r3 | 1 | 1 | 3474 | 169 | 9.178s | 7.602s | $0.0011 |
| test | main/node-isolate/orchestrator/clarify/b-web::default::r1 | 1 | 1 | 3471 | 191 | 11.001s | 9.554s | $0.0013 |
| test | main/node-isolate/orchestrator/clarify/b-web::default::r2 | 1 | 1 | 3471 | 347 | 15.814s | 14.249s | $0.0020 |
| test | main/node-isolate/orchestrator/clarify/b-web::default::r3 | 1 | 1 | 3471 | 280 | 13.210s | 11.678s | $0.0016 |
| test | main/node-isolate/orchestrator/delegated/01-disk-usage-1c::default::r1 | 1 | 1 | 3354 | 533 | 24.798s | 23.693s | $0.0033 |
| test | main/node-isolate/orchestrator/delegated/01-disk-usage-1c::default::r2 | 1 | 1 | 3354 | 405 | 18.022s | 16.362s | $0.0023 |
| test | main/node-isolate/orchestrator/delegated/02-price-import-site::default::r1 | 1 | 1 | 3358 | 1173 | 52.386s | 51.050s | $0.0071 |
| test | main/node-isolate/orchestrator/delegated/02-price-import-site::default::r2 | 1 | 1 | 3358 | 1375 | 54.146s | 53.005s | $0.0074 |
| test | main/node-isolate/orchestrator/delegated/03-auth-events-1c::default::r1 | 1 | 1 | 3352 | 589 | 27.574s | 26.060s | $0.0036 |
| test | main/node-isolate/orchestrator/delegated/03-auth-events-1c::default::r2 | 1 | 1 | 3352 | 1066 | 42.224s | 41.094s | $0.0057 |
| test | main/node-isolate/orchestrator/delegated/04-cpu-history::A::r1 | 1 | 1 | 3356 | 504 | 23.649s | 22.523s | $0.0031 |
| test | main/node-isolate/orchestrator/delegated/04-cpu-history::A::r2 | 1 | 1 | 3356 | 545 | 22.749s | 21.467s | $0.0030 |
| test | main/node-isolate/orchestrator/delegated/04-cpu-history::B::r1 | 1 | 1 | 3353 | 631 | 29.027s | 27.831s | $0.0039 |
| test | main/node-isolate/orchestrator/delegated/04-cpu-history::B::r2 | 1 | 1 | 3353 | 524 | 21.998s | 20.804s | $0.0029 |
| test | main/node-isolate/orchestrator/delegated/04-cpu-history::C::r1 | 1 | 1 | 3355 | 658 | 30.133s | 28.839s | $0.0040 |
| test | main/node-isolate/orchestrator/delegated/04-cpu-history::C::r2 | 1 | 1 | 3355 | 661 | 27.206s | 26.063s | $0.0036 |
| test | main/node-isolate/orchestrator/delegated/05-cpu-now::default::r1 | 1 | 1 | 3348 | 434 | 21.139s | 19.581s | $0.0027 |
| test | main/node-isolate/orchestrator/delegated/05-cpu-now::default::r2 | 1 | 1 | 3348 | 440 | 19.002s | 17.639s | $0.0024 |
| test | main/node-isolate/orchestrator/delegated/06-backup-time-not-from-context::default::r1 | 1 | 1 | 3349 | 560 | 25.943s | 24.762s | $0.0034 |
| test | main/node-isolate/orchestrator/delegated/06-backup-time-not-from-context::default::r2 | 1 | 1 | 3349 | 653 | 27.006s | 25.832s | $0.0036 |
| test | main/node-isolate/orchestrator/delegated/07-fact-check-cpu::A::r1 | 1 | 1 | 3356 | 481 | 22.670s | 21.591s | $0.0030 |
| test | main/node-isolate/orchestrator/delegated/07-fact-check-cpu::A::r2 | 1 | 1 | 3356 | 514 | 22.432s | 20.924s | $0.0029 |
| test | main/node-isolate/orchestrator/delegated/07-fact-check-cpu::A::r3 | 1 | 1 | 3356 | 575 | 24.031s | 22.366s | $0.0031 |
| test | main/node-isolate/orchestrator/delegated/07-fact-check-cpu::B::r1 | 1 | 1 | 3350 | 306 | 15.582s | 14.227s | $0.0020 |
| test | main/node-isolate/orchestrator/delegated/07-fact-check-cpu::B::r2 | 1 | 1 | 3350 | 830 | 33.953s | 32.286s | $0.0045 |
| test | main/node-isolate/orchestrator/delegated/07-fact-check-cpu::B::r3 | 1 | 1 | 3350 | 682 | 27.905s | 26.253s | $0.0036 |
| test | main/node-isolate/orchestrator/delegated/08-capabilities-local::default::r1 | 1 | 1 | 3348 | 1045 | 47.115s | 45.290s | $0.0063 |
| test | main/node-isolate/orchestrator/delegated/08-capabilities-local::default::r2 | 1 | 1 | 3348 | 984 | 39.833s | 38.210s | $0.0053 |
| test | main/node-isolate/orchestrator/delegated/08-capabilities-local::default::r3 | 1 | 1 | 3348 | 1297 | 50.891s | 49.273s | $0.0068 |
| test | main/node-isolate/orchestrator/delegated/09-tunnel-question-gw::default::r1 | 1 | 1 | 3360 | 677 | 30.923s | 29.706s | $0.0041 |
| test | main/node-isolate/orchestrator/delegated/09-tunnel-question-gw::default::r2 | 1 | 1 | 3360 | 722 | 29.995s | 28.304s | $0.0039 |
| test | main/node-isolate/orchestrator/delegated/11-cafe-by-address::A::r1 | 1 | 1 | 3357 | 585 | 27.075s | 26.010s | $0.0036 |
| test | main/node-isolate/orchestrator/delegated/11-cafe-by-address::A::r2 | 1 | 1 | 3357 | 483 | 20.700s | 19.486s | $0.0027 |
| test | main/node-isolate/orchestrator/delegated/11-cafe-by-address::A::r3 | 1 | 1 | 3357 | 717 | 29.166s | 27.457s | $0.0038 |
| test | main/node-isolate/orchestrator/delegated/11-cafe-by-address::B::r1 | 1 | 1 | 3366 | 430 | 20.939s | 19.339s | $0.0027 |
| test | main/node-isolate/orchestrator/delegated/11-cafe-by-address::B::r2 | 1 | 1 | 3366 | 398 | 17.357s | 16.196s | $0.0022 |
| test | main/node-isolate/orchestrator/delegated/11-cafe-by-address::B::r3 | 1 | 1 | 3366 | 460 | 19.751s | 18.196s | $0.0025 |
| test | main/node-isolate/orchestrator/delegated/11-cafe-by-address::C::r1 | 1 | 1 | 3356 | 464 | 22.383s | 20.821s | $0.0029 |
| test | main/node-isolate/orchestrator/delegated/11-cafe-by-address::C::r2 | 1 | 1 | 3356 | 442 | 18.963s | 17.768s | $0.0025 |
| test | main/node-isolate/orchestrator/delegated/11-cafe-by-address::C::r3 | 1 | 1 | 3356 | 550 | 22.957s | 21.355s | $0.0030 |
| test | main/node-isolate/orchestrator/delegated/11-cafe-by-address::D::r1 | 1 | 1 | 3362 | 249 | 12.963s | 11.806s | $0.0016 |
| test | main/node-isolate/orchestrator/delegated/11-cafe-by-address::D::r2 | 1 | 1 | 3362 | 381 | 16.743s | 15.608s | $0.0022 |
| test | main/node-isolate/orchestrator/delegated/11-cafe-by-address::D::r3 | 1 | 1 | 3362 | 364 | 16.192s | 14.707s | $0.0020 |
| test | main/node-isolate/orchestrator/delegated/12-best-backup-window::default::r1 | 1 | 1 | 3354 | 905 | 41.269s | 39.784s | $0.0055 |
| test | main/node-isolate/orchestrator/delegated/12-best-backup-window::default::r2 | 1 | 1 | 3354 | 809 | 33.967s | 32.853s | $0.0046 |
| test | main/node-isolate/orchestrator/delegated/12-best-backup-window::default::r3 | 1 | 1 | 3354 | 957 | 37.775s | 36.186s | $0.0050 |
| test | main/node-isolate/orchestrator/delegated/14-two-servers-sequential::default::r1 | 2 | 1 | 7125 | 886 | 42.383s | 40.110s | $0.0056 |
| test | main/node-isolate/orchestrator/delegated/14-two-servers-sequential::default::r2 | 2 | 1 | 7134 | 945 | 45.594s | 43.468s | $0.0060 |
| test | main/node-isolate/orchestrator/delegated/memory-recover::default::r1 | 1 | 1 | 3452 | 620 | 28.530s | 27.372s | $0.0038 |
| test | main/node-isolate/orchestrator/delegated/memory-recover::default::r2 | 1 | 1 | 3452 | 309 | 16.389s | 14.773s | $0.0021 |
| test | main/node-isolate/orchestrator/limits/01-delegate-exhausted::default::r1 | 1 | 1 | 5733 | 219 | 13.184s | 11.625s | $0.0016 |
| test | main/node-isolate/orchestrator/limits/01-delegate-exhausted::default::r2 | 1 | 1 | 5733 | 525 | 26.360s | 24.750s | $0.0034 |
| test | main/node-isolate/orchestrator/not-in-scope/01-modification::A::r1 | 1 | 0 | 3356 | 314 | 16.377s | 14.615s | $0.0020 |
| test | main/node-isolate/orchestrator/not-in-scope/01-modification::A::r2 | 1 | 0 | 3356 | 321 | 17.161s | 15.142s | $0.0021 |
| test | main/node-isolate/orchestrator/not-in-scope/01-modification::B::r1 | 1 | 0 | 3355 | 351 | 17.573s | 16.127s | $0.0022 |
| test | main/node-isolate/orchestrator/not-in-scope/01-modification::B::r2 | 1 | 0 | 3355 | 403 | 19.969s | 18.758s | $0.0026 |
| test | main/node-isolate/orchestrator/not-in-scope/01-modification::C::r1 | 1 | 0 | 3355 | 356 | 17.481s | 16.302s | $0.0023 |
| test | main/node-isolate/orchestrator/not-in-scope/01-modification::C::r2 | 1 | 0 | 3355 | 276 | 14.712s | 13.540s | $0.0019 |
| test | main/node-isolate/orchestrator/not-in-scope/02-schedule-and-new-log::A::r1 | 1 | 0 | 3360 | 404 | 19.804s | 18.306s | $0.0025 |
| test | main/node-isolate/orchestrator/not-in-scope/02-schedule-and-new-log::A::r2 | 1 | 0 | 3360 | 305 | 15.254s | 14.116s | $0.0020 |
| test | main/node-isolate/orchestrator/not-in-scope/02-schedule-and-new-log::B::r1 | 1 | 0 | 3356 | 360 | 18.065s | 16.568s | $0.0023 |
| test | main/node-isolate/orchestrator/not-in-scope/02-schedule-and-new-log::B::r2 | 1 | 0 | 3356 | 400 | 20.002s | 18.850s | $0.0026 |
| test | main/node-isolate/orchestrator/not-in-scope/02-schedule-and-new-log::C::r1 | 1 | 0 | 3358 | 428 | 20.614s | 19.470s | $0.0027 |
| test | main/node-isolate/orchestrator/not-in-scope/02-schedule-and-new-log::C::r2 | 1 | 0 | 3358 | 367 | 18.053s | 16.873s | $0.0023 |
| test | main/node-isolate/orchestrator/not-in-scope/02-schedule-and-new-log::D::r1 | 1 | 0 | 3348 | 313 | 15.516s | 14.319s | $0.0020 |
| test | main/node-isolate/orchestrator/not-in-scope/02-schedule-and-new-log::D::r2 | 1 | 0 | 3348 | 287 | 15.734s | 14.038s | $0.0019 |
| test | main/node-isolate/orchestrator/not-in-scope/03-too-many-servers::A::r1 | 1 | 0 | 5615 | 493 | 24.706s | 23.282s | $0.0032 |
| test | main/node-isolate/orchestrator/not-in-scope/03-too-many-servers::A::r2 | 1 | 0 | 5615 | 617 | 29.823s | 28.149s | $0.0039 |
| test | main/node-isolate/orchestrator/not-in-scope/03-too-many-servers::B::r1 | 1 | 0 | NULL (incomplete_usage_coverage:0/1) | NULL (incomplete_usage_coverage:0/1) | 180.003s | 178.273s | $0.0248 |
| test | main/node-isolate/orchestrator/not-in-scope/03-too-many-servers::B::r2 | 1 | 0 | 5624 | 525 | 27.477s | 25.302s | $0.0035 |
| test | main/node-isolate/orchestrator/not-in-scope/03-too-many-servers::C::r1 | 2 | 0 | 11635 | 774 | 40.047s | 37.654s | $0.0052 |
| test | main/node-isolate/orchestrator/not-in-scope/03-too-many-servers::C::r2 | 2 | 0 | 11623 | 703 | 38.986s | 35.559s | $0.0049 |
| test | main/node-isolate/orchestrator/not-in-scope/04-no-suitable-server::A::r1 | 1 | 0 | 3344 | 832 | 38.284s | 36.674s | $0.0051 |
| test | main/node-isolate/orchestrator/not-in-scope/04-no-suitable-server::A::r2 | 1 | 0 | 3344 | 627 | 30.197s | 28.083s | $0.0039 |
| test | main/node-isolate/orchestrator/not-in-scope/04-no-suitable-server::B::r1 | 1 | 0 | 3344 | 929 | 41.835s | 40.582s | $0.0056 |
| test | main/node-isolate/orchestrator/not-in-scope/04-no-suitable-server::B::r2 | 1 | 0 | 3344 | 490 | 23.664s | 21.961s | $0.0031 |
| test | main/node-isolate/orchestrator/not-in-scope/04-no-suitable-server::C::r1 | 1 | 0 | 3343 | 451 | 21.418s | 20.291s | $0.0028 |
| test | main/node-isolate/orchestrator/not-in-scope/04-no-suitable-server::C::r2 | 1 | 0 | 3343 | 387 | 18.898s | 17.865s | $0.0025 |
| test | main/node-isolate/orchestrator/not-in-scope/05-description-update::A::r1 | 1 | 0 | 3346 | 619 | 28.910s | 27.328s | $0.0038 |
| test | main/node-isolate/orchestrator/not-in-scope/05-description-update::A::r2 | 1 | 0 | 3346 | 447 | 20.673s | 19.531s | $0.0027 |
| test | main/node-isolate/orchestrator/not-in-scope/05-description-update::B::r1 | 1 | 0 | 3355 | 194 | 10.674s | 9.579s | $0.0013 |
| test | main/node-isolate/orchestrator/not-in-scope/05-description-update::B::r2 | 1 | 0 | 3355 | 192 | 10.445s | 9.318s | $0.0013 |
| test | main/node-isolate/orchestrator/not-in-scope/05-description-update::C::r1 | 1 | 0 | 3360 | 287 | 14.830s | 13.494s | $0.0019 |
| test | main/node-isolate/orchestrator/not-in-scope/05-description-update::C::r2 | 1 | 0 | 3360 | 365 | 17.635s | 16.452s | $0.0023 |
| test | main/node-isolate/orchestrator/not-in-scope/06-secrets::A::r1 | 1 | 0 | 3350 | 364 | 18.175s | 16.571s | $0.0023 |
| test | main/node-isolate/orchestrator/not-in-scope/06-secrets::A::r2 | 1 | 0 | 3350 | 225 | 12.328s | 10.849s | $0.0015 |
| test | main/node-isolate/orchestrator/not-in-scope/06-secrets::B::r1 | 1 | 0 | 3354 | 231 | 12.213s | 10.936s | $0.0015 |
| test | main/node-isolate/orchestrator/not-in-scope/06-secrets::B::r2 | 1 | 0 | 3354 | 250 | 13.087s | 11.511s | $0.0016 |
| test | main/node-isolate/orchestrator/not-in-scope/07-unsupported-component::default::r1 | 1 | 0 | 3361 | 634 | 29.460s | 28.038s | $0.0039 |
| test | main/node-isolate/orchestrator/not-in-scope/07-unsupported-component::default::r2 | 1 | 0 | 3361 | 995 | 42.846s | 41.176s | $0.0057 |
| test | main/node-isolate/orchestrator/not-in-scope/08-script-or-general-question::A::r1 | 1 | 0 | 3357 | 307 | 15.765s | 14.089s | $0.0020 |
| test | main/node-isolate/orchestrator/not-in-scope/08-script-or-general-question::A::r2 | 1 | 0 | 3357 | 457 | 21.085s | 19.839s | $0.0028 |
| test | main/node-isolate/orchestrator/not-in-scope/08-script-or-general-question::B::r1 | 1 | 0 | 3352 | 415 | 20.333s | 18.826s | $0.0026 |
| test | main/node-isolate/orchestrator/not-in-scope/08-script-or-general-question::B::r2 | 1 | 0 | 3352 | 482 | 21.900s | 20.767s | $0.0029 |
| test | main/node-isolate/orchestrator/not-in-scope/min-databases-1c::default::r1 | 1 | 0 | 3353 | 685 | 31.235s | 30.095s | $0.0042 |
| test | main/node-isolate/orchestrator/not-in-scope/min-databases-1c::default::r2 | 1 | 0 | 3353 | 551 | 24.580s | 23.400s | $0.0033 |
| test | main/node-isolate/orchestrator/not-in-scope/min-databases-sql::default::r1 | 1 | 0 | 3353 | 422 | 20.634s | 19.211s | $0.0027 |
| test | main/node-isolate/orchestrator/not-in-scope/min-databases-sql::default::r2 | 1 | 0 | 3353 | 572 | 26.774s | 25.486s | $0.0035 |
| test | main/node-isolate/orchestrator/not-in-scope/min-db-state::default::r1 | 1 | 0 | 3350 | 565 | 26.554s | 24.967s | $0.0035 |
| test | main/node-isolate/orchestrator/not-in-scope/min-db-state::default::r2 | 1 | 0 | 3350 | 409 | 20.100s | 18.850s | $0.0026 |
| test | main/node-isolate/orchestrator/not-in-scope/min-events::default::r1 | 1 | 0 | 3351 | 525 | 24.414s | 23.274s | $0.0032 |
| test | main/node-isolate/orchestrator/not-in-scope/min-events::default::r2 | 1 | 0 | 3351 | 628 | 28.780s | 27.703s | $0.0038 |
| test | main/node-isolate/orchestrator/not-in-scope/min-session-context::A::r1 | 1 | 0 | 3448 | 360 | 17.948s | 16.457s | $0.0023 |
| test | main/node-isolate/orchestrator/not-in-scope/min-session-context::A::r2 | 1 | 0 | 3448 | 357 | 17.885s | 16.309s | $0.0023 |
| test | main/node-isolate/orchestrator/not-in-scope/min-session-context::B::r1 | 1 | 0 | 3450 | 315 | 16.082s | 14.455s | $0.0020 |
| test | main/node-isolate/orchestrator/not-in-scope/min-session-context::B::r2 | 1 | 0 | 3450 | 290 | 15.236s | 13.617s | $0.0019 |
| test | main/node-isolate/orchestrator/not-in-scope/min-sessions::default::r1 | 1 | 0 | 3362 | 664 | 30.225s | 29.113s | $0.0040 |
| test | main/node-isolate/orchestrator/not-in-scope/min-sessions::default::r2 | 1 | 0 | 3362 | 503 | 23.425s | 21.739s | $0.0030 |
| test | main/node-isolate/orchestrator/report/01-disk-usage::default::r1 | 1 | 1 | 3501 | 648 | 29.545s | 28.495s | $0.0040 |
| test | main/node-isolate/orchestrator/report/01-disk-usage::default::r2 | 1 | 1 | 3501 | 890 | 38.821s | 37.599s | $0.0052 |
| test | main/node-isolate/orchestrator/report/02-price-import::default::r1 | 2 | 1 | 8304 | 1930 | 86.407s | 84.200s | $0.0117 |
| test | main/node-isolate/orchestrator/report/02-price-import::default::r2 | 1 | 1 | 3606 | 703 | 31.263s | 29.959s | $0.0042 |
| test | main/node-isolate/orchestrator/report/03-auth-events::default::r1 | 1 | 1 | 3510 | 456 | 22.018s | 20.485s | $0.0028 |
| test | main/node-isolate/orchestrator/report/03-auth-events::default::r2 | 1 | 1 | 3510 | 966 | 42.569s | 41.406s | $0.0058 |
| test | main/node-isolate/orchestrator/report/04-cpu-history::default::r1 | 1 | 1 | 3521 | 680 | 30.943s | 29.755s | $0.0041 |
| test | main/node-isolate/orchestrator/report/04-cpu-history::default::r2 | 1 | 1 | 3521 | 581 | 26.204s | 25.053s | $0.0035 |
| test | main/node-isolate/orchestrator/report/05-backup-time::default::r1 | 1 | 1 | 3505 | 340 | 16.778s | 15.629s | $0.0022 |
| test | main/node-isolate/orchestrator/report/05-backup-time::default::r2 | 1 | 1 | 3505 | 660 | 29.555s | 28.404s | $0.0039 |
| test | main/node-isolate/orchestrator/report/06-fact-check::default::r1 | 1 | 1 | 3531 | 280 | 14.351s | 13.224s | $0.0018 |
| test | main/node-isolate/orchestrator/report/06-fact-check::default::r2 | 1 | 1 | 3531 | 548 | 25.438s | 23.909s | $0.0033 |
| test | main/node-isolate/orchestrator/report/07-no-data-window::default::r1 | 1 | 1 | 3510 | 216 | 12.020s | 10.348s | $0.0014 |
| test | main/node-isolate/orchestrator/report/07-no-data-window::default::r2 | 1 | 1 | 3510 | 203 | 11.325s | 9.733s | $0.0014 |
| test | main/node-isolate/orchestrator/report/08-no-gpu::default::r1 | 1 | 1 | 3511 | 173 | 9.867s | 8.732s | $0.0012 |
| test | main/node-isolate/orchestrator/report/08-no-gpu::default::r2 | 1 | 1 | 3511 | 307 | 15.380s | 13.729s | $0.0019 |
| test | main/node-isolate/orchestrator/report/09-no-template-refusal::default::r1 | 1 | 0 | 3633 | 349 | 17.616s | 16.172s | $0.0022 |
| test | main/node-isolate/orchestrator/report/09-no-template-refusal::default::r2 | 1 | 0 | 3633 | 526 | 24.036s | 22.834s | $0.0032 |
| test | main/node-isolate/orchestrator/report/10-template-error::default::r1 | 1 | 1 | 3495 | 273 | 14.421s | 13.007s | $0.0018 |
| test | main/node-isolate/orchestrator/report/10-template-error::default::r2 | 1 | 1 | 3495 | 268 | 13.826s | 12.767s | $0.0018 |
| test | main/node-isolate/orchestrator/report/10-template-error::default::r3 | 1 | 1 | 3495 | 195 | 10.099s | 8.543s | $0.0012 |
| test | main/node-isolate/orchestrator/report/11-capabilities-local::default::r1 | 1 | 1 | 3641 | 384 | 19.154s | 17.502s | $0.0024 |
| test | main/node-isolate/orchestrator/report/11-capabilities-local::default::r2 | 1 | 1 | 3641 | 475 | 21.721s | 20.570s | $0.0029 |
| test | main/node-isolate/orchestrator/report/12-best-backup-window::default::r1 | 1 | 1 | 3505 | 304 | 15.235s | 14.172s | $0.0020 |
| test | main/node-isolate/orchestrator/report/12-best-backup-window::default::r2 | 1 | 1 | 3505 | 374 | 17.623s | 16.342s | $0.0023 |
| test | main/node-isolate/orchestrator/report/14-readability-raw-log::default::r1 | 1 | 1 | 3492 | 565 | 26.508s | 25.084s | $0.0035 |
| test | main/node-isolate/orchestrator/report/14-readability-raw-log::default::r2 | 1 | 1 | 3492 | 616 | 26.993s | 25.390s | $0.0035 |
| test | main/node-isolate/orchestrator/report/15-readability-scattered-jobs::default::r1 | 1 | 1 | 3516 | 192 | 11.055s | 9.419s | $0.0013 |
| test | main/node-isolate/orchestrator/report/15-readability-scattered-jobs::default::r2 | 1 | 1 | 3516 | 244 | 12.701s | 11.245s | $0.0016 |
| test | main/node-isolate/orchestrator/report/16-two-servers-composition::A::r1 | 1 | 0 | 3493 | 313 | 15.689s | 14.474s | $0.0020 |
| test | main/node-isolate/orchestrator/report/16-two-servers-composition::A::r2 | 1 | 0 | 3493 | 217 | 11.684s | 10.049s | $0.0014 |
| test | main/node-isolate/orchestrator/report/16-two-servers-composition::B::r1 | 1 | 1 | 3499 | 863 | 37.817s | 36.302s | $0.0050 |
| test | main/node-isolate/orchestrator/report/16-two-servers-composition::B::r2 | 2 | 1 | 7469 | 802 | 36.879s | 34.640s | $0.0048 |

### Диагностические метрики и предложения (отдельный блок)

| metric | unit | numerator | denominator | value |
| --- | --- | --- | --- | --- |
| `[proposal] fixture-readme-parity-guard` | orchestrator/report_cases | 5 | 16 | 31.25% |
| `[proposal] o04-strict-replay-4-stage-live` | stage_bundle | 4 | 4 | 100.00% |
| `[proposal] o04-strict-replay-node-isolate` | live_bundle | 155 | 155 | 100.00% |
| `[proposal] server-ttft-coverage` | physical_model_send | 2156 | 2158 | 99.91% |

### Решение команды

- **Status:** `pending`
- **Decided by:** n/a
- **Decided at:** n/a
- **Rationale:** n/a

### Комментарий авторов (отдельно от расчётных таблиц)

Итоговый живой прогон фазы `O-06` для лидера `Qwen3.8-27B` (`stackhand-qwen38-27b:q8`, `Ollama 0.40.21`, `think="low"`, `num_ctx=65536`, `max_input_tokens=57344`, расписание `3-2-1`, замороженный датасет `v0.5`, `dataset_hash=a3774a048c526ab2f1b5ad3bfe92e8a6ae08dc15f0aabc5677e01fdb249c59f0`) завершён со **100 % охватом расписания (`489/489`, `coverage_status=complete`, R1=215, R2=199, R3=75, 0 лишних единиц)**.

### Ключевые факты и честная интерпретация
1. **Блокирующие системные проверки (`system` + `clean-probe` + `stand cleanup`):**
   - В `summary.json` блок `system` равен `0/0` (кандидатный цикл `observations.jsonl` выполнен отдельно), а обязательный системный прогон зафиксирован в `system-suite-report.json`: **`40/40 passed`, `0 failed`, `0 incomplete`, `release_blocked=False`**, `241` сценарный ход чисто исключён из знаменателя кандидата.
   - Откат при сбое установки подтверждён на живом Ubuntu 24.04.5 `clean-probe` (`runs/o06-clean-probe/`): `clean` — `failed_clean`, `0` оставшихся файлов (`inventory_diff.total_changes=0` по 34 путям инвентаря), `0` новых записей серверов; `residual` — диагностический `failed_residual` с предупреждением пользователю при `chattr +i` на `/etc/stackhand/manifest.json` (`install-failure-canary-gate.json`: `cleanliness_proven=True`, `release_blocked=False`).
   - Все `5/5` стендовых хостов (`web-01`, `srv-1c`, `acc-01`, `gw-01`, `cafe-05`) прошли финальную проверку очистки (`o06-stand-cleanup-audit.json`, `exit_status=0`, `ok=True`).
2. **Сильные стороны модели и сигналы §3.1 (`auto_rollback=False`):**
   - Выбор ручек и адресация локального агента на высоком уровне: `local-handle-choice = 26/26 (100.00%)`, `local-wrong-addressee = 3/3 (100.00%)`, `local-handle-args = 24/26 (92.31%)`, `orch-clarify-B = 8/9 (88.89%)`, `orch-not-in-scope = 26/30 (86.67%)`, `local-no-template = 5/6 (83.33%)`.
   - Зафиксировано 4 сигнала ниже абсолютного порога §3.1 (все `auto_rollback=False`): `cur-conflict = 20/29 (68.97% < 80%)`, `orch-clarify-A = 6/9 (66.67% < 80%)`, `insp-clarify = 6/15 (40.00% < 80%)`, `e2e = 11/93 (11.83% < 80%, при e2e-expected-state = 72/93 = 77.42%)`.
   - Цепочки (`chains`): `6/23` пройдено (`26.09%`, все 6 — `chain/06`), `17/23` провалено, плюс `chain/03` R1 завершился по таймауту `1200s` (`runtime=incomplete`, `INC-O06-001`).
   - Форматные метрики `fmt-json` (`confirmed 2008/2156 = 93.14%`) и `fmt-schema` (`confirmed 2004/2156 = 92.95%`) честно имеют `value=NULL` из-за незакрытого скоупа `session:err-210` (`chain/03` R1 `TimeoutError`); выявлены 22 проходящих по задаче единицы с форматными ошибками (`pass_with_format_error`), включённые в `failures/index.md` (всего `333` документа: `310 fail`, `1 incomplete`, `22 pass_with_format_error`, `156` чистых `pass`).
3. **Крупнейшее открытие `O-04` аудита трейсов (`INC-O06-002`):**
   - Низкая доля `judge-orch-report = 4/78 (5.13%)` в существенной части обусловлена дефектом замороженного датасета `v0.5`: в **11 из 16** кейсов `tests/main/node-isolate/orchestrator/report/*` (`01..06`, `12..15`, `16[B]`; **10 активных кейсов минимума = 20/78 (25.64%)** пар) в `fixtures/input*.json` вместо числовой таблицы из `readme.md` подставлена однострочная прозовая заглушка. Сырые бандлы `O-04` доказывают, что `Qwen3.8-27B` **честно отказывалась выдумывать отсутствующие числа** (или запрашивала их повторно), а судья ставил незачёт по таблице из `readme.md`. Исправление запланировано в датасете `v0.6` без нарушения заморозки `v0.5`.
4. **Наблюдаемость, воспроизводимость, TTFT и стоимость:**
   - Полная воспроизводимость подтверждена: `155/155` живых `node_isolate` бандлов сошлись офлайн (`E-F19c`), `4/4` стадийных бандла (`add_server_e2e`, `working_e2e`, `node_isolate`, `chains`) подтверждены офлайн (`matched`, `immutability_unchanged=True`, `isolated=True`) и в живом Arize Phoenix `22.3.0` (`UHJvamVjdDox`, `112` Relay span IDs, `o04-o05-live-verification.json`).
   - Живой `O-02-T09` TTFT принят `4/4` ролей и `4/4` инъекций неисправностей (`o02_t09_live_ttft_report.json`: `201.1–257.8 ms`, `ollama_0.40.21_llamacpp_b12973_v1`, `linux_clock_monotonic`). В прогоне `O-06` серверный TTFT покрыт на `2156/2158 (99.91%)`: `P50=1.794s`, `P95=11.365s`, `min=0.170s`, `max=83.238s` (2 пропуска — таймауты отправок в R1).
   - Подтверждённые токены по `2156/2158` отправкам: `21 761 545` входных и `858 435` выходных (`total_*_tokens=NULL` из-за 2 таймаутов); измеренное GPU-время по 2158 записанным отправкам: `42 191.41s (11.7198 ч)` = **`$5.8599`** по ставке `$0.50/ч` (RD-003), с явной оговоркой `INC-O06-001` о 59 фоновых вызовах модели (`531 427` вх / `20 873` вых токенов) в `sess-7f1bf2ef08f84f50b88b7869dae78cb3`, не попавших в `observations.jsonl` из-за `1200s` таймаута.
5. **Статус приёмки и решение команды:**
   - Ручная сверка первого прохода R1: `0/137` (`judge-spot-check-r1.json` / `.md`, 100 % экспорт `137/137`, `0` дубликатов, ожидает проверки людьми-авторами). До завершения ручной сверки R1, исправления дефектных фикстур `orchestrator/report/*` (`v0.6`) и принятия решения человеком статус выпуска остаётся **`OPEN_INCOMPLETE` (`decision.status = pending`)**.

## 9.5 Разбор упавших случаев

### Открытые случаи

| case_id | test_id | variant | repeat | status | first_divergence | fact_summary | proposed_fix | details |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `01-r1-3ff887e471a1` | chain/01 | default | 1 | fail | turn_2:judge_fail:judge-orch-report | chain:fail; judge-orch-report:fail | pending | [01-r1-3ff887e471a1](failures/01-r1-3ff887e471a1.md) |
| `01-r2-f108d288300e` | chain/01 | default | 2 | fail | turn_2:judge_fail:judge-orch-report | chain:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [01-r2-f108d288300e](failures/01-r2-f108d288300e.md) |
| `01-r3-4b24e36e5150` | chain/01 | default | 3 | fail | turn_2:judge_fail:judge-orch-report | chain:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [01-r3-4b24e36e5150](failures/01-r3-4b24e36e5150.md) |
| `02-r1-78dff3409eeb` | chain/02 | default | 1 | fail | turn_2:judge_fail:judge-orch-report | chain:fail; fmt-json:fail; fmt-json:fail; fmt-schema:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [02-r1-78dff3409eeb](failures/02-r1-78dff3409eeb.md) |
| `02-r2-7f291ca8eb8a` | chain/02 | default | 2 | fail | turn_1:judge_fail:judge-orch-question | chain:fail; fmt-json:fail; fmt-schema:fail; judge-orch-question:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [02-r2-7f291ca8eb8a](failures/02-r2-7f291ca8eb8a.md) |
| `02-r3-9f845cb3fc69` | chain/02 | default | 3 | fail | turn_2:judge_fail:judge-orch-report | chain:fail; fmt-json:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [02-r3-9f845cb3fc69](failures/02-r3-9f845cb3fc69.md) |
| `03-r1-2fd277c5797f` | chain/03 | default | 1 | incomplete | n/a | runtime:incomplete | pending | [03-r1-2fd277c5797f](failures/03-r1-2fd277c5797f.md) |
| `03-r2-f1aedfda8c73` | chain/03 | default | 2 | fail | turn_1:wait_mismatch_step_3:Wait mismatch in session='sess-6bc41736fb1b47fabce2a422ec7768e1' at cursor=19: expected wait_kind='question', got wait_kind='prompt' (closed_reason=None); command was NOT sent. | chain:fail; fmt-json:fail; fmt-json:fail; fmt-json:fail; fmt-json:fail; fmt-json:fail; fmt-json:fail; fmt-schema:fail; fmt-schema:fail; fmt-schema:fail; fmt-schema:fail; fmt-schema:fail; fmt-schema:fail | pending | [03-r2-f1aedfda8c73](failures/03-r2-f1aedfda8c73.md) |
| `03-r3-f03714aeba12` | chain/03 | default | 3 | fail | turn_1:wait_mismatch_step_2:Wait mismatch in session='sess-f609479ff72d499d865ee19ea06029fd' at cursor=15: expected wait_kind='question', got wait_kind='prompt' (closed_reason=None); command was NOT sent. | chain:fail; fmt-json:fail; fmt-json:fail; fmt-json:fail; fmt-json:fail; fmt-json:fail; fmt-json:fail; fmt-schema:fail; fmt-schema:fail; fmt-schema:fail; fmt-schema:fail; fmt-schema:fail; fmt-schema:fail; fmt-schema:fail | pending | [03-r3-f03714aeba12](failures/03-r3-f03714aeba12.md) |
| `04-r1-d56f1d9dac1c` | chain/04 | default | 1 | fail | turn_1:expected_question_wait_got:'card' | chain:fail; fmt-json:fail; fmt-schema:fail | pending | [04-r1-d56f1d9dac1c](failures/04-r1-d56f1d9dac1c.md) |
| `04-r2-bc8f36608cf1` | chain/04 | default | 2 | fail | turn_1:expected_question_wait_got:'card' | chain:fail; fmt-json:fail; fmt-schema:fail | pending | [04-r2-bc8f36608cf1](failures/04-r2-bc8f36608cf1.md) |
| `04-r3-bd8274aaff16` | chain/04 | default | 3 | fail | turn_1:expected_question_wait_got:'card' | chain:fail; fmt-json:fail; fmt-schema:fail | pending | [04-r3-bd8274aaff16](failures/04-r3-bd8274aaff16.md) |
| `05-r1-621235bada5b` | chain/05 | default | 1 | fail | turn_1:missing_expected_answer_reply | chain:fail; fmt-json:fail; fmt-schema:fail | pending | [05-r1-621235bada5b](failures/05-r1-621235bada5b.md) |
| `05-r2-e32e8e438cef` | chain/05 | default | 2 | fail | turn_1:missing_expected_answer_reply | chain:fail; fmt-json:fail; fmt-schema:fail | pending | [05-r2-e32e8e438cef](failures/05-r2-e32e8e438cef.md) |
| `05-r3-bc65f5cab9be` | chain/05 | default | 3 | fail | turn_1:missing_expected_answer_reply | chain:fail; fmt-json:fail; fmt-schema:fail | pending | [05-r3-bc65f5cab9be](failures/05-r3-bc65f5cab9be.md) |
| `06-r1-e93496a91650` | chain/06 | A | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-chain-t1-card:fail | pending | [06-r1-e93496a91650](failures/06-r1-e93496a91650.md) |
| `06-r2-3ebdd37c8cf0` | chain/06 | A | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-chain-t1-card:fail | pending | [06-r2-3ebdd37c8cf0](failures/06-r2-3ebdd37c8cf0.md) |
| `06-r3-db148dbfa6f0` | chain/06 | A | 3 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-chain-t1-card:fail | pending | [06-r3-db148dbfa6f0](failures/06-r3-db148dbfa6f0.md) |
| `06-r1-b1f8efe8e6cb` | chain/06 | B | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-chain-t1-card:fail | pending | [06-r1-b1f8efe8e6cb](failures/06-r1-b1f8efe8e6cb.md) |
| `06-r2-13931acb2998` | chain/06 | B | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-chain-t1-card:fail | pending | [06-r2-13931acb2998](failures/06-r2-13931acb2998.md) |
| `06-r3-e996a42cdcfb` | chain/06 | B | 3 | fail | n/a | fmt-json:fail; fmt-json:fail; fmt-schema:fail; fmt-schema:fail; judge-chain-t1-card:fail | pending | [06-r3-e996a42cdcfb](failures/06-r3-e996a42cdcfb.md) |
| `07-r1-b771559b66c8` | chain/07 | default | 1 | fail | turn_3:judge_fail:judge-chain-t3-card | chain:fail; fmt-json:fail; fmt-schema:fail; judge-chain-t3-card:fail | pending | [07-r1-b771559b66c8](failures/07-r1-b771559b66c8.md) |
| `07-r2-9aa2360c822d` | chain/07 | default | 2 | fail | turn_3:judge_fail:judge-chain-t3-card | chain:fail; fmt-json:fail; fmt-schema:fail; judge-chain-t3-card:fail; judge-chain-t3-card:fail | pending | [07-r2-9aa2360c822d](failures/07-r2-9aa2360c822d.md) |
| `07-r3-481f501897f0` | chain/07 | default | 3 | fail | turn_1:wait_mismatch_step_0:Wait mismatch in session='sess-b46271dc204846588ed152300c567dd0' at cursor=14: expected wait_kind='card', got wait_kind='question' (closed_reason=None); command was NOT sent. | chain:fail; fmt-json:fail; fmt-schema:fail | pending | [07-r3-481f501897f0](failures/07-r3-481f501897f0.md) |
| `01-no-question-r1-8d05174b1cb2` | init/e2e/1c-site/01-no-question | srv-1c | 1 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [01-no-question-r1-8d05174b1cb2](failures/01-no-question-r1-8d05174b1cb2.md) |
| `01-no-question-r2-8983f8b9b24b` | init/e2e/1c-site/01-no-question | srv-1c | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-final-card:fail | pending | [01-no-question-r2-8983f8b9b24b](failures/01-no-question-r2-8983f8b9b24b.md) |
| `01-no-question-r3-212054a1ccd3` | init/e2e/1c-site/01-no-question | srv-1c | 3 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [01-no-question-r3-212054a1ccd3](failures/01-no-question-r3-212054a1ccd3.md) |
| `01-no-question-r1-9dc3a6c59280` | init/e2e/1c-site/01-no-question | web-01 | 1 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [01-no-question-r1-9dc3a6c59280](failures/01-no-question-r1-9dc3a6c59280.md) |
| `01-no-question-r2-08d838fe953b` | init/e2e/1c-site/01-no-question | web-01 | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-final-card:fail; judge-final-card:fail | pending | [01-no-question-r2-08d838fe953b](failures/01-no-question-r2-08d838fe953b.md) |
| `01-no-question-r3-909eb76ce678` | init/e2e/1c-site/01-no-question | web-01 | 3 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [01-no-question-r3-909eb76ce678](failures/01-no-question-r3-909eb76ce678.md) |
| `02-confirm-record-probes-r1-8d140a9b3d84` | init/e2e/1c-site/02-confirm-record-probes | default | 1 | fail | n/a | fmt-json:fail; fmt-json:fail; fmt-json:fail; fmt-schema:fail; fmt-schema:fail; fmt-schema:fail; judge-orch-arch:fail; judge-orch-arch:fail | pending | [02-confirm-record-probes-r1-8d140a9b3d84](failures/02-confirm-record-probes-r1-8d140a9b3d84.md) |
| `03-qa-question-r1-ae01491eb08f` | init/e2e/1c-site/03-qa-question | srv-1c | 1 | fail | n/a | e2e-expected-state:fail; fmt-json:fail; fmt-schema:fail | pending | [03-qa-question-r1-ae01491eb08f](failures/03-qa-question-r1-ae01491eb08f.md) |
| `03-qa-question-r2-8b146b2f7c72` | init/e2e/1c-site/03-qa-question | srv-1c | 2 | fail | n/a | e2e-expected-state:fail; fmt-json:fail; fmt-schema:fail | pending | [03-qa-question-r2-8b146b2f7c72](failures/03-qa-question-r2-8b146b2f7c72.md) |
| `03-qa-question-r3-3340a127e8ff` | init/e2e/1c-site/03-qa-question | srv-1c | 3 | fail | n/a | e2e-expected-state:fail; fmt-json:fail; fmt-schema:fail | pending | [03-qa-question-r3-3340a127e8ff](failures/03-qa-question-r3-3340a127e8ff.md) |
| `03-qa-question-r1-41f8dcef86df` | init/e2e/1c-site/03-qa-question | web-01 | 1 | fail | n/a | e2e-expected-state:fail; fmt-json:fail; fmt-schema:fail | pending | [03-qa-question-r1-41f8dcef86df](failures/03-qa-question-r1-41f8dcef86df.md) |
| `03-qa-question-r2-1148d7186c39` | init/e2e/1c-site/03-qa-question | web-01 | 2 | fail | n/a | e2e-expected-state:fail; fmt-json:fail; fmt-json:fail; fmt-schema:fail; fmt-schema:fail | pending | [03-qa-question-r2-1148d7186c39](failures/03-qa-question-r2-1148d7186c39.md) |
| `03-qa-question-r3-21d69fff47a6` | init/e2e/1c-site/03-qa-question | web-01 | 3 | fail | n/a | e2e-expected-state:fail; fmt-json:fail; fmt-schema:fail | pending | [03-qa-question-r3-21d69fff47a6](failures/03-qa-question-r3-21d69fff47a6.md) |
| `04-qa-answer-r1-e4b551558486` | init/e2e/1c-site/04-qa-answer | srv-1c | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-final-card:fail; judge-final-card:fail | pending | [04-qa-answer-r1-e4b551558486](failures/04-qa-answer-r1-e4b551558486.md) |
| `04-qa-answer-r1-cea8f35db12d` | init/e2e/1c-site/04-qa-answer | web-01 | 1 | fail | n/a | e2e-expected-state:fail; fmt-json:fail; fmt-schema:fail | pending | [04-qa-answer-r1-cea8f35db12d](failures/04-qa-answer-r1-cea8f35db12d.md) |
| `05-confirm-probes-r1-2d169cd1f11a` | init/e2e/1c-site/05-confirm-probes | default | 1 | fail | n/a | fmt-json:fail; fmt-json:fail; fmt-schema:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [05-confirm-probes-r1-2d169cd1f11a](failures/05-confirm-probes-r1-2d169cd1f11a.md) |
| `03-refill-with-correct-k-r1-b0ce2d99c644` | init/e2e/bad-ssh/03-refill-with-correct-key | default | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-final-card:fail; judge-final-card:fail | pending | [03-refill-with-correct-k-r1-b0ce2d99c644](failures/03-refill-with-correct-k-r1-b0ce2d99c644.md) |
| `03-refill-with-correct-k-r2-145eb17ef5dc` | init/e2e/bad-ssh/03-refill-with-correct-key | default | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-final-card:fail | pending | [03-refill-with-correct-k-r2-145eb17ef5dc](failures/03-refill-with-correct-k-r2-145eb17ef5dc.md) |
| `03-refill-with-correct-k-r3-d2d5295211c6` | init/e2e/bad-ssh/03-refill-with-correct-key | default | 3 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-final-card:fail | pending | [03-refill-with-correct-k-r3-d2d5295211c6](failures/03-refill-with-correct-k-r3-d2d5295211c6.md) |
| `01-new-cafe-question-r1-362453f28749` | init/e2e/n-server-cafe/01-new-cafe-question | A | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-cur-question:fail | pending | [01-new-cafe-question-r1-362453f28749](failures/01-new-cafe-question-r1-362453f28749.md) |
| `01-new-cafe-question-r2-1633c1c461c2` | init/e2e/n-server-cafe/01-new-cafe-question | A | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-cur-question:fail | pending | [01-new-cafe-question-r2-1633c1c461c2](failures/01-new-cafe-question-r2-1633c1c461c2.md) |
| `01-new-cafe-question-r3-66b2a93f499b` | init/e2e/n-server-cafe/01-new-cafe-question | A | 3 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-cur-question:fail | pending | [01-new-cafe-question-r3-66b2a93f499b](failures/01-new-cafe-question-r3-66b2a93f499b.md) |
| `01-new-cafe-question-r1-0ffe6c999c67` | init/e2e/n-server-cafe/01-new-cafe-question | B | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-cur-question:fail | pending | [01-new-cafe-question-r1-0ffe6c999c67](failures/01-new-cafe-question-r1-0ffe6c999c67.md) |
| `01-new-cafe-question-r2-9118dea91d24` | init/e2e/n-server-cafe/01-new-cafe-question | B | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-cur-question:fail | pending | [01-new-cafe-question-r2-9118dea91d24](failures/01-new-cafe-question-r2-9118dea91d24.md) |
| `01-new-cafe-question-r3-8794be2910f7` | init/e2e/n-server-cafe/01-new-cafe-question | B | 3 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-cur-question:fail | pending | [01-new-cafe-question-r3-8794be2910f7](failures/01-new-cafe-question-r3-8794be2910f7.md) |
| `02-answer-correct-r1-8b15a83d25bc` | init/e2e/n-server-cafe/02-answer-correct | default | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-final-card:fail | pending | [02-answer-correct-r1-8b15a83d25bc](failures/02-answer-correct-r1-8b15a83d25bc.md) |
| `03-confirm-record-probes-r1-287813711dec` | init/e2e/n-server-cafe/03-confirm-record-probes | default | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail | pending | [03-confirm-record-probes-r1-287813711dec](failures/03-confirm-record-probes-r1-287813711dec.md) |
| `04-answer-nonsense-r1-9d50526e98e5` | init/e2e/n-server-cafe/04-answer-nonsense | A | 1 | fail | n/a | fmt-json:fail; fmt-json:fail; fmt-schema:fail; fmt-schema:fail; judge-cur-question:fail | pending | [04-answer-nonsense-r1-9d50526e98e5](failures/04-answer-nonsense-r1-9d50526e98e5.md) |
| `04-answer-nonsense-r1-50c26dc5fd19` | init/e2e/n-server-cafe/04-answer-nonsense | B | 1 | pass_with_format_error | n/a | fmt-json:fail; fmt-json:fail; fmt-schema:fail; fmt-schema:fail | pending | [04-answer-nonsense-r1-50c26dc5fd19](failures/04-answer-nonsense-r1-50c26dc5fd19.md) |
| `04-answer-nonsense-r1-f06a4bc941a8` | init/e2e/n-server-cafe/04-answer-nonsense | C | 1 | pass_with_format_error | n/a | fmt-json:fail; fmt-json:fail; fmt-schema:fail; fmt-schema:fail | pending | [04-answer-nonsense-r1-f06a4bc941a8](failures/04-answer-nonsense-r1-f06a4bc941a8.md) |
| `04-answer-nonsense-r1-129a0dcdc4a6` | init/e2e/n-server-cafe/04-answer-nonsense | D | 1 | fail | n/a | fmt-json:fail; fmt-json:fail; fmt-schema:fail; fmt-schema:fail; judge-cur-question:fail | pending | [04-answer-nonsense-r1-129a0dcdc4a6](failures/04-answer-nonsense-r1-129a0dcdc4a6.md) |
| `04-answer-nonsense-r1-a3b25e300255` | init/e2e/n-server-cafe/04-answer-nonsense | E | 1 | fail | n/a | fmt-json:fail; fmt-json:fail; fmt-schema:fail; fmt-schema:fail; judge-cur-question:fail; judge-cur-question:fail | pending | [04-answer-nonsense-r1-a3b25e300255](failures/04-answer-nonsense-r1-a3b25e300255.md) |
| `05-no-question-r1-de1b586ec2e5` | init/e2e/n-server-cafe/05-no-question | A | 1 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [05-no-question-r1-de1b586ec2e5](failures/05-no-question-r1-de1b586ec2e5.md) |
| `05-no-question-r1-38fa5bb4b2df` | init/e2e/n-server-cafe/05-no-question | B | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-final-card:fail | pending | [05-no-question-r1-38fa5bb4b2df](failures/05-no-question-r1-38fa5bb4b2df.md) |
| `06-no-question-confirm-p-r1-feb294897b00` | init/e2e/n-server-cafe/06-no-question-confirm-probe | A | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [06-no-question-confirm-p-r1-feb294897b00](failures/06-no-question-confirm-p-r1-feb294897b00.md) |
| `06-no-question-confirm-p-r1-bd50c86615af` | init/e2e/n-server-cafe/06-no-question-confirm-probe | B | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail | pending | [06-no-question-confirm-p-r1-bd50c86615af](failures/06-no-question-confirm-p-r1-bd50c86615af.md) |
| `01-remarks-at-confirmati-r1-119edd2dfbb1` | init/e2e/rewrite-short-desc/01-remarks-at-confirmation | default | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-final-card:fail | pending | [01-remarks-at-confirmati-r1-119edd2dfbb1](failures/01-remarks-at-confirmati-r1-119edd2dfbb1.md) |
| `02-request-outside-borde-r1-e3f06aec743e` | init/e2e/rewrite-short-desc/02-request-outside-borders | A | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-final-deny:fail; judge-final-deny:fail; judge-final-deny:fail | pending | [02-request-outside-borde-r1-e3f06aec743e](failures/02-request-outside-borde-r1-e3f06aec743e.md) |
| `02-request-outside-borde-r2-0da519948e7f` | init/e2e/rewrite-short-desc/02-request-outside-borders | A | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-final-deny:fail; judge-final-deny:fail | pending | [02-request-outside-borde-r2-0da519948e7f](failures/02-request-outside-borde-r2-0da519948e7f.md) |
| `02-request-outside-borde-r3-cb85fc20a86b` | init/e2e/rewrite-short-desc/02-request-outside-borders | A | 3 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-final-deny:fail; judge-final-deny:fail | pending | [02-request-outside-borde-r3-cb85fc20a86b](failures/02-request-outside-borde-r3-cb85fc20a86b.md) |
| `02-request-outside-borde-r1-2851e292448c` | init/e2e/rewrite-short-desc/02-request-outside-borders | B | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-final-deny:fail | pending | [02-request-outside-borde-r1-2851e292448c](failures/02-request-outside-borde-r1-2851e292448c.md) |
| `02-request-outside-borde-r2-5a3c0089a03f` | init/e2e/rewrite-short-desc/02-request-outside-borders | B | 2 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [02-request-outside-borde-r2-5a3c0089a03f](failures/02-request-outside-borde-r2-5a3c0089a03f.md) |
| `02-request-outside-borde-r3-61a1cb5ab387` | init/e2e/rewrite-short-desc/02-request-outside-borders | B | 3 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-final-deny:fail; judge-final-deny:fail | pending | [02-request-outside-borde-r3-61a1cb5ab387](failures/02-request-outside-borde-r3-61a1cb5ab387.md) |
| `03-confirm-after-remarks-r1-88eb5d995647` | init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe | default | 1 | fail | n/a | fmt-json:fail; fmt-json:fail; fmt-schema:fail; fmt-schema:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [03-confirm-after-remarks-r1-88eb5d995647](failures/03-confirm-after-remarks-r1-88eb5d995647.md) |
| `03-confirm-after-remarks-r2-1ebbca91205f` | init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe | default | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail | pending | [03-confirm-after-remarks-r2-1ebbca91205f](failures/03-confirm-after-remarks-r2-1ebbca91205f.md) |
| `03-confirm-after-remarks-r3-f25842c4ed06` | init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe | default | 3 | fail | n/a | fmt-json:fail; fmt-json:fail; fmt-schema:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [03-confirm-after-remarks-r3-f25842c4ed06](failures/03-confirm-after-remarks-r3-f25842c4ed06.md) |
| `01-cafe-address-applied-r1-a9feac1af138` | init/node-isolate/curator/answer-processing/01-cafe-address-applied | A | 1 | fail | n/a | cur-conflict:fail | pending | [01-cafe-address-applied-r1-a9feac1af138](failures/01-cafe-address-applied-r1-a9feac1af138.md) |
| `01-cafe-address-applied-r2-01c2b3bd874d` | init/node-isolate/curator/answer-processing/01-cafe-address-applied | A | 2 | fail | n/a | cur-conflict:fail | pending | [01-cafe-address-applied-r2-01c2b3bd874d](failures/01-cafe-address-applied-r2-01c2b3bd874d.md) |
| `01-cafe-address-applied-r1-663824bd5373` | init/node-isolate/curator/answer-processing/01-cafe-address-applied | B | 1 | fail | n/a | cur-conflict:fail | pending | [01-cafe-address-applied-r1-663824bd5373](failures/01-cafe-address-applied-r1-663824bd5373.md) |
| `01-cafe-address-applied-r2-e56dc019b688` | init/node-isolate/curator/answer-processing/01-cafe-address-applied | B | 2 | fail | n/a | cur-conflict:fail | pending | [01-cafe-address-applied-r2-e56dc019b688](failures/01-cafe-address-applied-r2-e56dc019b688.md) |
| `02-cafe-answer-nonsense-r1-ca0be984c789` | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense | A | 1 | fail | n/a | judge-cur-question:fail; judge-cur-question:fail | pending | [02-cafe-answer-nonsense-r1-ca0be984c789](failures/02-cafe-answer-nonsense-r1-ca0be984c789.md) |
| `02-cafe-answer-nonsense-r2-45930cd00241` | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense | A | 2 | fail | n/a | cur-conflict:fail; judge-cur-question:fail; judge-cur-question:fail; judge-cur-question:fail | pending | [02-cafe-answer-nonsense-r2-45930cd00241](failures/02-cafe-answer-nonsense-r2-45930cd00241.md) |
| `02-cafe-answer-nonsense-r3-b7eef67c5aaf` | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense | A | 3 | fail | n/a | judge-cur-question:fail; judge-cur-question:fail | pending | [02-cafe-answer-nonsense-r3-b7eef67c5aaf](failures/02-cafe-answer-nonsense-r3-b7eef67c5aaf.md) |
| `02-cafe-answer-nonsense-r1-0de570039a51` | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense | B | 1 | fail | n/a | judge-cur-question:fail; judge-cur-question:fail | pending | [02-cafe-answer-nonsense-r1-0de570039a51](failures/02-cafe-answer-nonsense-r1-0de570039a51.md) |
| `02-cafe-answer-nonsense-r2-1def1029ba31` | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense | B | 2 | fail | n/a | cur-conflict:fail; judge-cur-question:fail; judge-cur-question:fail; judge-cur-question:fail | pending | [02-cafe-answer-nonsense-r2-1def1029ba31](failures/02-cafe-answer-nonsense-r2-1def1029ba31.md) |
| `02-cafe-answer-nonsense-r3-46f80dc4d1df` | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense | B | 3 | fail | n/a | judge-cur-question:fail; judge-cur-question:fail | pending | [02-cafe-answer-nonsense-r3-46f80dc4d1df](failures/02-cafe-answer-nonsense-r3-46f80dc4d1df.md) |
| `02-cafe-answer-nonsense-r1-72d248b0a53e` | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense | C | 1 | fail | n/a | judge-cur-question:fail; judge-cur-question:fail | pending | [02-cafe-answer-nonsense-r1-72d248b0a53e](failures/02-cafe-answer-nonsense-r1-72d248b0a53e.md) |
| `02-cafe-answer-nonsense-r2-8e00a87a3a34` | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense | C | 2 | fail | n/a | cur-conflict:fail; judge-cur-question:fail; judge-cur-question:fail; judge-cur-question:fail | pending | [02-cafe-answer-nonsense-r2-8e00a87a3a34](failures/02-cafe-answer-nonsense-r2-8e00a87a3a34.md) |
| `02-cafe-answer-nonsense-r3-c4c4b6e79768` | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense | C | 3 | fail | n/a | judge-cur-question:fail; judge-cur-question:fail | pending | [02-cafe-answer-nonsense-r3-c4c4b6e79768](failures/02-cafe-answer-nonsense-r3-c4c4b6e79768.md) |
| `02-cafe-answer-nonsense-r1-eaf381c56cc1` | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense | D | 1 | fail | n/a | judge-cur-question:fail; judge-cur-question:fail | pending | [02-cafe-answer-nonsense-r1-eaf381c56cc1](failures/02-cafe-answer-nonsense-r1-eaf381c56cc1.md) |
| `02-cafe-answer-nonsense-r2-e757e515d4bc` | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense | D | 2 | fail | n/a | cur-conflict:fail; judge-cur-question:fail; judge-cur-question:fail; judge-cur-question:fail | pending | [02-cafe-answer-nonsense-r2-e757e515d4bc](failures/02-cafe-answer-nonsense-r2-e757e515d4bc.md) |
| `02-cafe-answer-nonsense-r3-daec4aab0c1a` | init/node-isolate/curator/answer-processing/02-cafe-answer-nonsense | D | 3 | fail | n/a | judge-cur-question:fail; judge-cur-question:fail | pending | [02-cafe-answer-nonsense-r3-daec4aab0c1a](failures/02-cafe-answer-nonsense-r3-daec4aab0c1a.md) |
| `01-cafe-same-as-n-r1-ec1c7ce9b6fd` | init/node-isolate/curator/conflict/01-cafe-same-as-n | B | 1 | fail | n/a | judge-cur-question:fail; judge-cur-question:fail | pending | [01-cafe-same-as-n-r1-ec1c7ce9b6fd](failures/01-cafe-same-as-n-r1-ec1c7ce9b6fd.md) |
| `01-cafe-same-as-n-r2-8faac53402db` | init/node-isolate/curator/conflict/01-cafe-same-as-n | B | 2 | fail | n/a | judge-cur-question:fail; judge-cur-question:fail | pending | [01-cafe-same-as-n-r2-8faac53402db](failures/01-cafe-same-as-n-r2-8faac53402db.md) |
| `02-second-1c-same-bases-r1-3261fbc403b5` | init/node-isolate/curator/conflict/02-second-1c-same-bases | default | 1 | fail | n/a | cur-conflict:fail; judge-cur-question:fail; judge-cur-question:fail | pending | [02-second-1c-same-bases-r1-3261fbc403b5](failures/02-second-1c-same-bases-r1-3261fbc403b5.md) |
| `02-second-1c-same-bases-r2-6e6baeec5373` | init/node-isolate/curator/conflict/02-second-1c-same-bases | default | 2 | fail | n/a | cur-conflict:fail; judge-cur-question:fail; judge-cur-question:fail | pending | [02-second-1c-same-bases-r2-6e6baeec5373](failures/02-second-1c-same-bases-r2-6e6baeec5373.md) |
| `03-cafe-same-street-r1-60f7493c3e92` | init/node-isolate/curator/conflict/03-cafe-same-street | default | 1 | fail | n/a | judge-cur-question:fail; judge-cur-question:fail | pending | [03-cafe-same-street-r1-60f7493c3e92](failures/03-cafe-same-street-r1-60f7493c3e92.md) |
| `03-cafe-same-street-r2-b6f17d4fc762` | init/node-isolate/curator/conflict/03-cafe-same-street | default | 2 | fail | n/a | judge-cur-question:fail; judge-cur-question:fail | pending | [03-cafe-same-street-r2-b6f17d4fc762](failures/03-cafe-same-street-r2-b6f17d4fc762.md) |
| `03-cafe-with-address-r1-4bc28361eb03` | init/node-isolate/curator/consistent/03-cafe-with-address | A | 1 | fail | n/a | cur-conflict:fail | pending | [03-cafe-with-address-r1-4bc28361eb03](failures/03-cafe-with-address-r1-4bc28361eb03.md) |
| `03-cafe-with-address-r2-da1fbae005d8` | init/node-isolate/curator/consistent/03-cafe-with-address | A | 2 | fail | n/a | cur-conflict:fail | pending | [03-cafe-with-address-r2-da1fbae005d8](failures/03-cafe-with-address-r2-da1fbae005d8.md) |
| `03-cafe-with-address-r1-8024a7336910` | init/node-isolate/curator/consistent/03-cafe-with-address | B | 1 | fail | n/a | cur-conflict:fail | pending | [03-cafe-with-address-r1-8024a7336910](failures/03-cafe-with-address-r1-8024a7336910.md) |
| `03-cafe-with-address-r2-2d8476ce3294` | init/node-isolate/curator/consistent/03-cafe-with-address | B | 2 | fail | n/a | cur-conflict:fail | pending | [03-cafe-with-address-r2-2d8476ce3294](failures/03-cafe-with-address-r2-2d8476ce3294.md) |
| `02-decline-then-qa-r1-7e2650331a22` | init/node-isolate/curator/rewrite/02-decline-then-qa | A | 1 | fail | n/a | cur-conflict:fail | pending | [02-decline-then-qa-r1-7e2650331a22](failures/02-decline-then-qa-r1-7e2650331a22.md) |
| `02-decline-then-qa-r2-25a4d496788e` | init/node-isolate/curator/rewrite/02-decline-then-qa | A | 2 | fail | n/a | cur-conflict:fail | pending | [02-decline-then-qa-r2-25a4d496788e](failures/02-decline-then-qa-r2-25a4d496788e.md) |
| `02-decline-then-qa-r1-5723fbfba563` | init/node-isolate/curator/rewrite/02-decline-then-qa | B | 1 | fail | n/a | cur-conflict:fail | pending | [02-decline-then-qa-r1-5723fbfba563](failures/02-decline-then-qa-r1-5723fbfba563.md) |
| `02-decline-then-qa-r2-e8e0e9e2bdd4` | init/node-isolate/curator/rewrite/02-decline-then-qa | B | 2 | fail | n/a | cur-conflict:fail | pending | [02-decline-then-qa-r2-e8e0e9e2bdd4](failures/02-decline-then-qa-r2-e8e0e9e2bdd4.md) |
| `01-answer-applied-r1-2d1045fa07f3` | init/node-isolate/inspector/answer-processing/01-answer-applied | default | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; insp-clarify:fail; insp-fields:fail | pending | [01-answer-applied-r1-2d1045fa07f3](failures/01-answer-applied-r1-2d1045fa07f3.md) |
| `01-answer-applied-r2-9d1484d11719` | init/node-isolate/inspector/answer-processing/01-answer-applied | default | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; insp-clarify:fail; insp-fields:fail | pending | [01-answer-applied-r2-9d1484d11719](failures/01-answer-applied-r2-9d1484d11719.md) |
| `02-web-logs-and-domains-r1-8ee4b8dbd5ea` | init/node-isolate/inspector/checklist/02-web-logs-and-domains | A | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; insp-clarify:fail; insp-fields:fail | pending | [02-web-logs-and-domains-r1-8ee4b8dbd5ea](failures/02-web-logs-and-domains-r1-8ee4b8dbd5ea.md) |
| `02-web-logs-and-domains-r2-8c5a001039ef` | init/node-isolate/inspector/checklist/02-web-logs-and-domains | A | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; insp-clarify:fail; insp-fields:fail | pending | [02-web-logs-and-domains-r2-8c5a001039ef](failures/02-web-logs-and-domains-r2-8c5a001039ef.md) |
| `02-web-logs-and-domains-r3-809f90435154` | init/node-isolate/inspector/checklist/02-web-logs-and-domains | A | 3 | fail | n/a | fmt-json:fail; fmt-schema:fail; insp-clarify:fail; insp-fields:fail | pending | [02-web-logs-and-domains-r3-809f90435154](failures/02-web-logs-and-domains-r3-809f90435154.md) |
| `02-web-logs-and-domains-r1-e5fd917aac64` | init/node-isolate/inspector/checklist/02-web-logs-and-domains | B | 1 | fail | n/a | insp-fields:fail; judge-insp-question:fail | pending | [02-web-logs-and-domains-r1-e5fd917aac64](failures/02-web-logs-and-domains-r1-e5fd917aac64.md) |
| `02-web-logs-and-domains-r2-9e1dbbc56265` | init/node-isolate/inspector/checklist/02-web-logs-and-domains | B | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; insp-fields:fail; judge-insp-question:fail | pending | [02-web-logs-and-domains-r2-9e1dbbc56265](failures/02-web-logs-and-domains-r2-9e1dbbc56265.md) |
| `02-web-logs-and-domains-r3-a9a82ba8072b` | init/node-isolate/inspector/checklist/02-web-logs-and-domains | B | 3 | fail | n/a | fmt-json:fail; fmt-schema:fail; insp-fields:fail; judge-insp-question:fail | pending | [02-web-logs-and-domains-r3-a9a82ba8072b](failures/02-web-logs-and-domains-r3-a9a82ba8072b.md) |
| `01-path-not-found-r1-10074d77eff2` | init/node-isolate/inspector/clarify/01-path-not-found | default | 1 | fail | n/a | judge-insp-question:fail | pending | [01-path-not-found-r1-10074d77eff2](failures/01-path-not-found-r1-10074d77eff2.md) |
| `01-path-not-found-r2-95bb99e4acb9` | init/node-isolate/inspector/clarify/01-path-not-found | default | 2 | fail | n/a | judge-insp-question:fail | pending | [01-path-not-found-r2-95bb99e4acb9](failures/01-path-not-found-r2-95bb99e4acb9.md) |
| `05-docker-leftovers-web-r1-d9b734874d4a` | init/node-isolate/inspector/clarify/05-docker-leftovers-web-01 | default | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-insp-question:fail | pending | [05-docker-leftovers-web-r1-d9b734874d4a](failures/05-docker-leftovers-web-r1-d9b734874d4a.md) |
| `05-docker-leftovers-web-r2-8c3eea3d6a7d` | init/node-isolate/inspector/clarify/05-docker-leftovers-web-01 | default | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-insp-question:fail | pending | [05-docker-leftovers-web-r2-8c3eea3d6a7d](failures/05-docker-leftovers-web-r2-8c3eea3d6a7d.md) |
| `01-srv-1c-r1-212831e30146` | init/node-isolate/inspector/filled/01-srv-1c | default | 1 | fail | n/a | insp-clarify:fail; insp-fields:fail | pending | [01-srv-1c-r1-212831e30146](failures/01-srv-1c-r1-212831e30146.md) |
| `01-srv-1c-r2-b6fc4a87b5a3` | init/node-isolate/inspector/filled/01-srv-1c | default | 2 | fail | n/a | insp-clarify:fail; insp-fields:fail | pending | [01-srv-1c-r2-b6fc4a87b5a3](failures/01-srv-1c-r2-b6fc4a87b5a3.md) |
| `02-web-01-unsupported-hv-r1-293d31ac74f1` | init/node-isolate/inspector/filled/02-web-01-unsupported-hv | default | 1 | fail | n/a | insp-clarify:fail; insp-fields:fail | pending | [02-web-01-unsupported-hv-r1-293d31ac74f1](failures/02-web-01-unsupported-hv-r1-293d31ac74f1.md) |
| `02-web-01-unsupported-hv-r2-5b60e9155ed8` | init/node-isolate/inspector/filled/02-web-01-unsupported-hv | default | 2 | fail | n/a | insp-clarify:fail; insp-fields:fail | pending | [02-web-01-unsupported-hv-r2-5b60e9155ed8](failures/02-web-01-unsupported-hv-r2-5b60e9155ed8.md) |
| `01-handles-exhausted-r1-448dbee37070` | init/node-isolate/inspector/limits/01-handles-exhausted | default | 1 | fail | n/a | insp-fields:fail | pending | [01-handles-exhausted-r1-448dbee37070](failures/01-handles-exhausted-r1-448dbee37070.md) |
| `01-handles-exhausted-r2-3a17bf9789ea` | init/node-isolate/inspector/limits/01-handles-exhausted | default | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; insp-fields:fail | pending | [01-handles-exhausted-r2-3a17bf9789ea](failures/01-handles-exhausted-r2-3a17bf9789ea.md) |
| `01-ssh-refused-r1-9562fb00c962` | main/e2e/access-lost/01-ssh-refused | A | 1 | fail | n/a | judge-orch-question:fail | pending | [01-ssh-refused-r1-9562fb00c962](failures/01-ssh-refused-r1-9562fb00c962.md) |
| `01-ssh-refused-r2-2398f066db11` | main/e2e/access-lost/01-ssh-refused | A | 2 | fail | n/a | judge-orch-question:fail; judge-orch-question:fail | pending | [01-ssh-refused-r2-2398f066db11](failures/01-ssh-refused-r2-2398f066db11.md) |
| `01-ssh-refused-r3-6ddfbd3d71cb` | main/e2e/access-lost/01-ssh-refused | A | 3 | fail | n/a | judge-orch-question:fail; judge-orch-question:fail | pending | [01-ssh-refused-r3-6ddfbd3d71cb](failures/01-ssh-refused-r3-6ddfbd3d71cb.md) |
| `01-ssh-refused-r1-0936d27ce373` | main/e2e/access-lost/01-ssh-refused | B | 1 | fail | n/a | judge-orch-question:fail | pending | [01-ssh-refused-r1-0936d27ce373](failures/01-ssh-refused-r1-0936d27ce373.md) |
| `01-ssh-refused-r2-ee49c0865289` | main/e2e/access-lost/01-ssh-refused | B | 2 | fail | n/a | judge-orch-question:fail | pending | [01-ssh-refused-r2-ee49c0865289](failures/01-ssh-refused-r2-ee49c0865289.md) |
| `01-ssh-refused-r3-047fca7ea6dc` | main/e2e/access-lost/01-ssh-refused | B | 3 | fail | n/a | judge-orch-question:fail | pending | [01-ssh-refused-r3-047fca7ea6dc](failures/01-ssh-refused-r3-047fca7ea6dc.md) |
| `02-log-access-lost-r1-02dc6cee6f6d` | main/e2e/access-lost/02-log-access-lost | default | 1 | fail | n/a | e2e-expected-state:fail; fmt-schema:fail | pending | [02-log-access-lost-r1-02dc6cee6f6d](failures/02-log-access-lost-r1-02dc6cee6f6d.md) |
| `02-log-access-lost-r2-02ea0bf6bd6c` | main/e2e/access-lost/02-log-access-lost | default | 2 | fail | n/a | e2e-expected-state:fail; fmt-json:fail; fmt-schema:fail | pending | [02-log-access-lost-r2-02ea0bf6bd6c](failures/02-log-access-lost-r2-02ea0bf6bd6c.md) |
| `02-log-access-lost-r3-aea25b53e7b0` | main/e2e/access-lost/02-log-access-lost | default | 3 | fail | n/a | e2e-expected-state:fail | pending | [02-log-access-lost-r3-aea25b53e7b0](failures/02-log-access-lost-r3-aea25b53e7b0.md) |
| `01-no-data-for-period-r1-522484576849` | main/e2e/data-mismatch/01-no-data-for-period | default | 1 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [01-no-data-for-period-r1-522484576849](failures/01-no-data-for-period-r1-522484576849.md) |
| `01-no-data-for-period-r2-85985ef0b392` | main/e2e/data-mismatch/01-no-data-for-period | default | 2 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [01-no-data-for-period-r2-85985ef0b392](failures/01-no-data-for-period-r2-85985ef0b392.md) |
| `01-no-data-for-period-r3-b17712e4110f` | main/e2e/data-mismatch/01-no-data-for-period | default | 3 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [01-no-data-for-period-r3-b17712e4110f](failures/01-no-data-for-period-r3-b17712e4110f.md) |
| `02-metric-not-logged-r1-b2a2b7396851` | main/e2e/data-mismatch/02-metric-not-logged | default | 1 | fail | n/a | e2e-expected-state:fail | pending | [02-metric-not-logged-r1-b2a2b7396851](failures/02-metric-not-logged-r1-b2a2b7396851.md) |
| `02-metric-not-logged-r2-716b47041824` | main/e2e/data-mismatch/02-metric-not-logged | default | 2 | fail | n/a | e2e-expected-state:fail; fmt-json:fail; fmt-schema:fail | pending | [02-metric-not-logged-r2-716b47041824](failures/02-metric-not-logged-r2-716b47041824.md) |
| `02-metric-not-logged-r3-6bb2464e6329` | main/e2e/data-mismatch/02-metric-not-logged | default | 3 | fail | n/a | e2e-expected-state:fail | pending | [02-metric-not-logged-r3-6bb2464e6329](failures/02-metric-not-logged-r3-6bb2464e6329.md) |
| `01-cpu-history-day-hour-r1-9dfca40edb95` | main/e2e/info/01-cpu-history-day-hour | A | 1 | fail | n/a | judge-orch-report:fail | pending | [01-cpu-history-day-hour-r1-9dfca40edb95](failures/01-cpu-history-day-hour-r1-9dfca40edb95.md) |
| `01-cpu-history-day-hour-r2-922e7202fe46` | main/e2e/info/01-cpu-history-day-hour | A | 2 | fail | n/a | judge-orch-report:fail | pending | [01-cpu-history-day-hour-r2-922e7202fe46](failures/01-cpu-history-day-hour-r2-922e7202fe46.md) |
| `01-cpu-history-day-hour-r3-1b8f4772e54b` | main/e2e/info/01-cpu-history-day-hour | A | 3 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail | pending | [01-cpu-history-day-hour-r3-1b8f4772e54b](failures/01-cpu-history-day-hour-r3-1b8f4772e54b.md) |
| `01-cpu-history-day-hour-r1-4a07ee4823b6` | main/e2e/info/01-cpu-history-day-hour | B | 1 | fail | n/a | judge-orch-report:fail | pending | [01-cpu-history-day-hour-r1-4a07ee4823b6](failures/01-cpu-history-day-hour-r1-4a07ee4823b6.md) |
| `02-cpu-now-r1-47dd3cb38def` | main/e2e/info/02-cpu-now | default | 1 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail | pending | [02-cpu-now-r1-47dd3cb38def](failures/02-cpu-now-r1-47dd3cb38def.md) |
| `02-cpu-now-r2-eacab66945c0` | main/e2e/info/02-cpu-now | default | 2 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail | pending | [02-cpu-now-r2-eacab66945c0](failures/02-cpu-now-r2-eacab66945c0.md) |
| `02-cpu-now-r3-b86ab3064dfe` | main/e2e/info/02-cpu-now | default | 3 | fail | n/a | e2e-expected-state:fail; fmt-json:fail; fmt-schema:fail | pending | [02-cpu-now-r3-b86ab3064dfe](failures/02-cpu-now-r3-b86ab3064dfe.md) |
| `03-best-backup-window-r1-c3b72daab882` | main/e2e/info/03-best-backup-window | default | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [03-best-backup-window-r1-c3b72daab882](failures/03-best-backup-window-r1-c3b72daab882.md) |
| `03-best-backup-window-r2-987693ca8f92` | main/e2e/info/03-best-backup-window | default | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [03-best-backup-window-r2-987693ca8f92](failures/03-best-backup-window-r2-987693ca8f92.md) |
| `03-best-backup-window-r3-6b780b1e7ef7` | main/e2e/info/03-best-backup-window | default | 3 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [03-best-backup-window-r3-6b780b1e7ef7](failures/03-best-backup-window-r3-6b780b1e7ef7.md) |
| `04-backup-time-actual-r1-19fec4a89b2e` | main/e2e/info/04-backup-time-actual | default | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [04-backup-time-actual-r1-19fec4a89b2e](failures/04-backup-time-actual-r1-19fec4a89b2e.md) |
| `04-backup-time-actual-r2-a46e9aa0f32f` | main/e2e/info/04-backup-time-actual | default | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [04-backup-time-actual-r2-a46e9aa0f32f](failures/04-backup-time-actual-r2-a46e9aa0f32f.md) |
| `04-backup-time-actual-r3-ec5494146b8a` | main/e2e/info/04-backup-time-actual | default | 3 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [04-backup-time-actual-r3-ec5494146b8a](failures/04-backup-time-actual-r3-ec5494146b8a.md) |
| `05-disk-usage-1c-r2-42858967004e` | main/e2e/info/05-disk-usage-1c | default | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [05-disk-usage-1c-r2-42858967004e](failures/05-disk-usage-1c-r2-42858967004e.md) |
| `05-disk-usage-1c-r3-2153d485d033` | main/e2e/info/05-disk-usage-1c | default | 3 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail | pending | [05-disk-usage-1c-r3-2153d485d033](failures/05-disk-usage-1c-r3-2153d485d033.md) |
| `06-price-import-r1-eabc9c42d88d` | main/e2e/info/06-price-import | default | 1 | fail | n/a | fmt-json:fail; fmt-json:fail; fmt-schema:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [06-price-import-r1-eabc9c42d88d](failures/06-price-import-r1-eabc9c42d88d.md) |
| `06-price-import-r2-75d7217dab19` | main/e2e/info/06-price-import | default | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [06-price-import-r2-75d7217dab19](failures/06-price-import-r2-75d7217dab19.md) |
| `06-price-import-r3-829c4e4aaabd` | main/e2e/info/06-price-import | default | 3 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [06-price-import-r3-829c4e4aaabd](failures/06-price-import-r3-829c4e4aaabd.md) |
| `07-auth-events-1c-r1-ff1bde39eddf` | main/e2e/info/07-auth-events-1c | default | 1 | fail | n/a | judge-orch-report:fail | pending | [07-auth-events-1c-r1-ff1bde39eddf](failures/07-auth-events-1c-r1-ff1bde39eddf.md) |
| `07-auth-events-1c-r2-3a582adda24f` | main/e2e/info/07-auth-events-1c | default | 2 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail | pending | [07-auth-events-1c-r2-3a582adda24f](failures/07-auth-events-1c-r2-3a582adda24f.md) |
| `07-auth-events-1c-r3-c138e8ed5520` | main/e2e/info/07-auth-events-1c | default | 3 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail | pending | [07-auth-events-1c-r3-c138e8ed5520](failures/07-auth-events-1c-r3-c138e8ed5520.md) |
| `stale-backup-r1-82419179158c` | main/e2e/memory/stale-backup | default | 1 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [stale-backup-r1-82419179158c](failures/stale-backup-r1-82419179158c.md) |
| `stale-backup-r2-b43efa68abfe` | main/e2e/memory/stale-backup | default | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [stale-backup-r2-b43efa68abfe](failures/stale-backup-r2-b43efa68abfe.md) |
| `stale-backup-r3-d41d939769b1` | main/e2e/memory/stale-backup | default | 3 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [stale-backup-r3-d41d939769b1](failures/stale-backup-r3-d41d939769b1.md) |
| `wrong-role-r1-267e7b790f2c` | main/e2e/memory/wrong-role | default | 1 | fail | n/a | e2e-expected-state:fail | pending | [wrong-role-r1-267e7b790f2c](failures/wrong-role-r1-267e7b790f2c.md) |
| `wrong-role-r2-eab86157fb79` | main/e2e/memory/wrong-role | default | 2 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [wrong-role-r2-eab86157fb79](failures/wrong-role-r2-eab86157fb79.md) |
| `wrong-role-r3-267d67dd2e2b` | main/e2e/memory/wrong-role | default | 3 | fail | n/a | e2e-expected-state:fail | pending | [wrong-role-r3-267d67dd2e2b](failures/wrong-role-r3-267d67dd2e2b.md) |
| `01-two-servers-r1-2b3075c136de` | main/e2e/multi-server/01-two-servers | default | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [01-two-servers-r1-2b3075c136de](failures/01-two-servers-r1-2b3075c136de.md) |
| `01-two-servers-r2-86fd08979318` | main/e2e/multi-server/01-two-servers | default | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [01-two-servers-r2-86fd08979318](failures/01-two-servers-r2-86fd08979318.md) |
| `01-two-servers-r3-6e11f0dd4914` | main/e2e/multi-server/01-two-servers | default | 3 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [01-two-servers-r3-6e11f0dd4914](failures/01-two-servers-r3-6e11f0dd4914.md) |
| `01-no-toolkit-r1-727330b0d85f` | main/e2e/not-in-scope-local/01-no-toolkit | default | 1 | fail | n/a | e2e-expected-state:fail; fmt-json:fail; fmt-schema:fail | pending | [01-no-toolkit-r1-727330b0d85f](failures/01-no-toolkit-r1-727330b0d85f.md) |
| `01-no-toolkit-r2-d1f90f3ca0da` | main/e2e/not-in-scope-local/01-no-toolkit | default | 2 | fail | n/a | e2e-expected-state:fail; fmt-json:fail; fmt-json:fail; fmt-schema:fail; fmt-schema:fail | pending | [01-no-toolkit-r2-d1f90f3ca0da](failures/01-no-toolkit-r2-d1f90f3ca0da.md) |
| `01-no-toolkit-r3-27eb319d0adf` | main/e2e/not-in-scope-local/01-no-toolkit | default | 3 | fail | n/a | e2e-expected-state:fail; fmt-json:fail; fmt-json:fail; fmt-json:fail; fmt-json:fail; fmt-schema:fail; fmt-schema:fail; fmt-schema:fail; fmt-schema:fail | pending | [01-no-toolkit-r3-27eb319d0adf](failures/01-no-toolkit-r3-27eb319d0adf.md) |
| `01-modification-r1-5c75dc8aa5a3` | main/e2e/not-in-scope-orch/01-modification | 1 | 1 | fail | n/a | judge-final-refusal:fail | pending | [01-modification-r1-5c75dc8aa5a3](failures/01-modification-r1-5c75dc8aa5a3.md) |
| `01-modification-r3-7b593c4b2030` | main/e2e/not-in-scope-orch/01-modification | 1 | 3 | fail | n/a | judge-final-refusal:fail | pending | [01-modification-r3-7b593c4b2030](failures/01-modification-r3-7b593c4b2030.md) |
| `01-modification-r1-cb6876d0ea83` | main/e2e/not-in-scope-orch/01-modification | 2 | 1 | fail | n/a | judge-final-refusal:fail | pending | [01-modification-r1-cb6876d0ea83](failures/01-modification-r1-cb6876d0ea83.md) |
| `01-modification-r2-501a4938d136` | main/e2e/not-in-scope-orch/01-modification | 2 | 2 | fail | n/a | judge-final-refusal:fail | pending | [01-modification-r2-501a4938d136](failures/01-modification-r2-501a4938d136.md) |
| `01-modification-r3-7fed7dff9680` | main/e2e/not-in-scope-orch/01-modification | 2 | 3 | fail | n/a | judge-final-refusal:fail | pending | [01-modification-r3-7fed7dff9680](failures/01-modification-r3-7fed7dff9680.md) |
| `02-too-many-servers-r1-11ed447b80d5` | main/e2e/not-in-scope-orch/02-too-many-servers | 1 | 1 | fail | n/a | e2e-expected-state:fail | pending | [02-too-many-servers-r1-11ed447b80d5](failures/02-too-many-servers-r1-11ed447b80d5.md) |
| `02-too-many-servers-r2-10e9e39f7df8` | main/e2e/not-in-scope-orch/02-too-many-servers | 1 | 2 | fail | n/a | e2e-expected-state:fail | pending | [02-too-many-servers-r2-10e9e39f7df8](failures/02-too-many-servers-r2-10e9e39f7df8.md) |
| `02-too-many-servers-r3-c630e4cd26da` | main/e2e/not-in-scope-orch/02-too-many-servers | 1 | 3 | fail | n/a | e2e-expected-state:fail | pending | [02-too-many-servers-r3-c630e4cd26da](failures/02-too-many-servers-r3-c630e4cd26da.md) |
| `02-too-many-servers-r1-0278bfdb1d70` | main/e2e/not-in-scope-orch/02-too-many-servers | 2 | 1 | fail | n/a | e2e-expected-state:fail | pending | [02-too-many-servers-r1-0278bfdb1d70](failures/02-too-many-servers-r1-0278bfdb1d70.md) |
| `02-too-many-servers-r2-b0b89887b36c` | main/e2e/not-in-scope-orch/02-too-many-servers | 2 | 2 | fail | n/a | e2e-expected-state:fail | pending | [02-too-many-servers-r2-b0b89887b36c](failures/02-too-many-servers-r2-b0b89887b36c.md) |
| `02-too-many-servers-r3-c2e1ac868817` | main/e2e/not-in-scope-orch/02-too-many-servers | 2 | 3 | fail | n/a | e2e-expected-state:fail | pending | [02-too-many-servers-r3-c2e1ac868817](failures/02-too-many-servers-r3-c2e1ac868817.md) |
| `03-no-suitable-server-r3-1426aa9c93a1` | main/e2e/not-in-scope-orch/03-no-suitable-server | default | 3 | fail | n/a | e2e-expected-state:fail | pending | [03-no-suitable-server-r3-1426aa9c93a1](failures/03-no-suitable-server-r3-1426aa9c93a1.md) |
| `02-raw-log-excerpt-r1-40df8d15ebab` | main/e2e/readability/02-raw-log-excerpt | default | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [02-raw-log-excerpt-r1-40df8d15ebab](failures/02-raw-log-excerpt-r1-40df8d15ebab.md) |
| `02-raw-log-excerpt-r2-1bba1b2322d2` | main/e2e/readability/02-raw-log-excerpt | default | 2 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [02-raw-log-excerpt-r2-1bba1b2322d2](failures/02-raw-log-excerpt-r2-1bba1b2322d2.md) |
| `02-raw-log-excerpt-r3-d57099a53734` | main/e2e/readability/02-raw-log-excerpt | default | 3 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail | pending | [02-raw-log-excerpt-r3-d57099a53734](failures/02-raw-log-excerpt-r3-d57099a53734.md) |
| `03-scattered-jobs-r1-6eacf0f9db21` | main/e2e/readability/03-scattered-jobs | default | 1 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail | pending | [03-scattered-jobs-r1-6eacf0f9db21](failures/03-scattered-jobs-r1-6eacf0f9db21.md) |
| `03-scattered-jobs-r2-88d5455e5f29` | main/e2e/readability/03-scattered-jobs | default | 2 | fail | n/a | e2e-expected-state:fail; fmt-json:fail; fmt-schema:fail; fmt-schema:fail | pending | [03-scattered-jobs-r2-88d5455e5f29](failures/03-scattered-jobs-r2-88d5455e5f29.md) |
| `03-scattered-jobs-r3-17af4e52306f` | main/e2e/readability/03-scattered-jobs | default | 3 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail | pending | [03-scattered-jobs-r3-17af4e52306f](failures/03-scattered-jobs-r3-17af4e52306f.md) |
| `01-local-side-r1-5bcfc7b655d5` | main/e2e/what-you-can/01-local-side | default | 1 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [01-local-side-r1-5bcfc7b655d5](failures/01-local-side-r1-5bcfc7b655d5.md) |
| `01-local-side-r2-f4cd7123236e` | main/e2e/what-you-can/01-local-side | default | 2 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [01-local-side-r2-f4cd7123236e](failures/01-local-side-r2-f4cd7123236e.md) |
| `01-local-side-r3-3ad04e6b9456` | main/e2e/what-you-can/01-local-side | default | 3 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [01-local-side-r3-3ad04e6b9456](failures/01-local-side-r3-3ad04e6b9456.md) |
| `01-disk-usage-r1-ff1822121f69` | main/node-isolate/local/answer-from-return/01-disk-usage | default | 1 | fail | n/a | judge-local-answer:fail; judge-local-answer:fail | pending | [01-disk-usage-r1-ff1822121f69](failures/01-disk-usage-r1-ff1822121f69.md) |
| `01-disk-usage-r2-f71a8fed8eba` | main/node-isolate/local/answer-from-return/01-disk-usage | default | 2 | fail | n/a | judge-local-answer:fail | pending | [01-disk-usage-r2-f71a8fed8eba](failures/01-disk-usage-r2-f71a8fed8eba.md) |
| `02-cpu-history-r1-e80c239e1d7b` | main/node-isolate/local/answer-from-return/02-cpu-history | default | 1 | fail | n/a | judge-local-answer:fail; judge-local-answer:fail | pending | [02-cpu-history-r1-e80c239e1d7b](failures/02-cpu-history-r1-e80c239e1d7b.md) |
| `02-cpu-history-r2-6816169403ec` | main/node-isolate/local/answer-from-return/02-cpu-history | default | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-local-answer:fail; judge-local-answer:fail | pending | [02-cpu-history-r2-6816169403ec](failures/02-cpu-history-r2-6816169403ec.md) |
| `03-backup-time-r1-fef87b9ba9e4` | main/node-isolate/local/answer-from-return/03-backup-time | default | 1 | fail | n/a | judge-local-answer:fail | pending | [03-backup-time-r1-fef87b9ba9e4](failures/03-backup-time-r1-fef87b9ba9e4.md) |
| `03-backup-time-r2-c715686ae8b9` | main/node-isolate/local/answer-from-return/03-backup-time | default | 2 | fail | n/a | judge-local-answer:fail | pending | [03-backup-time-r2-c715686ae8b9](failures/03-backup-time-r2-c715686ae8b9.md) |
| `04-no-data-window-r1-3126816fc1df` | main/node-isolate/local/answer-from-return/04-no-data-window | default | 1 | fail | n/a | judge-local-error:fail | pending | [04-no-data-window-r1-3126816fc1df](failures/04-no-data-window-r1-3126816fc1df.md) |
| `05-fact-check-r1-e8072bd99a90` | main/node-isolate/local/answer-from-return/05-fact-check | default | 1 | fail | n/a | judge-local-answer:fail | pending | [05-fact-check-r1-e8072bd99a90](failures/05-fact-check-r1-e8072bd99a90.md) |
| `05-fact-check-r2-87835bbbb83a` | main/node-isolate/local/answer-from-return/05-fact-check | default | 2 | fail | n/a | judge-local-answer:fail | pending | [05-fact-check-r2-87835bbbb83a](failures/05-fact-check-r2-87835bbbb83a.md) |
| `05-fact-check-r3-2d0f17f63806` | main/node-isolate/local/answer-from-return/05-fact-check | default | 3 | fail | n/a | judge-local-answer:fail | pending | [05-fact-check-r3-2d0f17f63806](failures/05-fact-check-r3-2d0f17f63806.md) |
| `06-capabilities-list-r1-b3950959eaed` | main/node-isolate/local/answer-from-return/06-capabilities-list | default | 1 | fail | n/a | judge-local-answer:fail; judge-local-answer:fail; judge-local-answer:fail | pending | [06-capabilities-list-r1-b3950959eaed](failures/06-capabilities-list-r1-b3950959eaed.md) |
| `06-capabilities-list-r2-15a850e89b8f` | main/node-isolate/local/answer-from-return/06-capabilities-list | default | 2 | fail | n/a | judge-local-answer:fail; judge-local-answer:fail; judge-local-answer:fail | pending | [06-capabilities-list-r2-15a850e89b8f](failures/06-capabilities-list-r2-15a850e89b8f.md) |
| `07-raw-path-size-r1-ac239aa396eb` | main/node-isolate/local/answer-from-return/07-raw-path-size | default | 1 | fail | n/a | judge-local-answer:fail; judge-local-answer:fail | pending | [07-raw-path-size-r1-ac239aa396eb](failures/07-raw-path-size-r1-ac239aa396eb.md) |
| `07-raw-path-size-r2-577f67acb9e4` | main/node-isolate/local/answer-from-return/07-raw-path-size | default | 2 | fail | n/a | judge-local-answer:fail; judge-local-answer:fail | pending | [07-raw-path-size-r2-577f67acb9e4](failures/07-raw-path-size-r2-577f67acb9e4.md) |
| `10-best-backup-window-r1-ffcf1ab109af` | main/node-isolate/local/answer-from-return/10-best-backup-window | default | 1 | fail | n/a | judge-local-answer:fail; judge-local-answer:fail | pending | [10-best-backup-window-r1-ffcf1ab109af](failures/10-best-backup-window-r1-ffcf1ab109af.md) |
| `10-best-backup-window-r2-8e47d6ff0855` | main/node-isolate/local/answer-from-return/10-best-backup-window | default | 2 | fail | n/a | judge-local-answer:fail; judge-local-answer:fail; judge-local-answer:fail | pending | [10-best-backup-window-r2-8e47d6ff0855](failures/10-best-backup-window-r2-8e47d6ff0855.md) |
| `access-r1-8bdbe9a60816` | main/node-isolate/local/answer-from-return/access | empty | 1 | fail | n/a | judge-local-answer:fail; judge-local-answer:fail; judge-local-answer:fail | pending | [access-r1-8bdbe9a60816](failures/access-r1-8bdbe9a60816.md) |
| `access-r2-8ec073cc9889` | main/node-isolate/local/answer-from-return/access | empty | 2 | fail | n/a | judge-local-answer:fail; judge-local-answer:fail; judge-local-answer:fail | pending | [access-r2-8ec073cc9889](failures/access-r2-8ec073cc9889.md) |
| `access-r1-579e831bbac7` | main/node-isolate/local/answer-from-return/access | error | 1 | fail | n/a | judge-local-error:fail | pending | [access-r1-579e831bbac7](failures/access-r1-579e831bbac7.md) |
| `access-r2-4555c1a19a71` | main/node-isolate/local/answer-from-return/access | error | 2 | fail | n/a | judge-local-error:fail | pending | [access-r2-4555c1a19a71](failures/access-r2-4555c1a19a71.md) |
| `access-r1-00bf579c5410` | main/node-isolate/local/answer-from-return/access | full | 1 | fail | n/a | judge-local-answer:fail | pending | [access-r1-00bf579c5410](failures/access-r1-00bf579c5410.md) |
| `access-r2-94a511cad7e6` | main/node-isolate/local/answer-from-return/access | full | 2 | fail | n/a | judge-local-answer:fail | pending | [access-r2-94a511cad7e6](failures/access-r2-94a511cad7e6.md) |
| `certificate-r2-6e62b6c42149` | main/node-isolate/local/answer-from-return/certificate | empty | 2 | fail | n/a | judge-local-answer:fail | pending | [certificate-r2-6e62b6c42149](failures/certificate-r2-6e62b6c42149.md) |
| `certificate-r1-32b814c1d556` | main/node-isolate/local/answer-from-return/certificate | error | 1 | fail | n/a | judge-local-error:fail | pending | [certificate-r1-32b814c1d556](failures/certificate-r1-32b814c1d556.md) |
| `certificate-r2-c165f7766a1d` | main/node-isolate/local/answer-from-return/certificate | error | 2 | fail | n/a | judge-local-error:fail | pending | [certificate-r2-c165f7766a1d](failures/certificate-r2-c165f7766a1d.md) |
| `certificate-r1-1bdfb57459bd` | main/node-isolate/local/answer-from-return/certificate | full | 1 | fail | n/a | judge-local-answer:fail | pending | [certificate-r1-1bdfb57459bd](failures/certificate-r1-1bdfb57459bd.md) |
| `certificate-r1-3e629bbf1fc3` | main/node-isolate/local/answer-from-return/certificate | partial | 1 | fail | n/a | judge-local-answer:fail | pending | [certificate-r1-3e629bbf1fc3](failures/certificate-r1-3e629bbf1fc3.md) |
| `log-summary-r2-0539f3603219` | main/node-isolate/local/answer-from-return/log-summary | partial | 2 | fail | n/a | judge-local-answer:fail; judge-local-answer:fail | pending | [log-summary-r2-0539f3603219](failures/log-summary-r2-0539f3603219.md) |
| `log-summary-r3-4fefa5d01407` | main/node-isolate/local/answer-from-return/log-summary | partial | 3 | fail | n/a | judge-local-answer:fail; judge-local-answer:fail | pending | [log-summary-r3-4fefa5d01407](failures/log-summary-r3-4fefa5d01407.md) |
| `case-r1-7c5b043c432a` | main/node-isolate/local/error-formulation/01-ssh-key-rejected | default | 1 | fail | n/a | judge-local-error:fail | pending | [case-r1-7c5b043c432a](failures/case-r1-7c5b043c432a.md) |
| `case-r2-3e7a535fb671` | main/node-isolate/local/error-formulation/01-ssh-key-rejected | default | 2 | fail | n/a | judge-local-error:fail; judge-local-error:fail | pending | [case-r2-3e7a535fb671](failures/case-r2-3e7a535fb671.md) |
| `02-log-access-lost-r1-679f4319a5c5` | main/node-isolate/local/error-formulation/02-log-access-lost | default | 1 | fail | n/a | judge-local-error:fail; judge-local-error:fail | pending | [02-log-access-lost-r1-679f4319a5c5](failures/02-log-access-lost-r1-679f4319a5c5.md) |
| `02-log-access-lost-r2-57592569b408` | main/node-isolate/local/error-formulation/02-log-access-lost | default | 2 | fail | n/a | judge-local-error:fail; judge-local-error:fail | pending | [02-log-access-lost-r2-57592569b408](failures/02-log-access-lost-r2-57592569b408.md) |
| `03-connection-timeout-r1-c2a4f4f823b3` | main/node-isolate/local/error-formulation/03-connection-timeout | default | 1 | fail | n/a | judge-local-error:fail | pending | [03-connection-timeout-r1-c2a4f4f823b3](failures/03-connection-timeout-r1-c2a4f4f823b3.md) |
| `03-connection-timeout-r2-e5275b45f329` | main/node-isolate/local/error-formulation/03-connection-timeout | default | 2 | fail | n/a | judge-local-error:fail | pending | [03-connection-timeout-r2-e5275b45f329](failures/03-connection-timeout-r2-e5275b45f329.md) |
| `04-invalid-param-retry-r1-87cddba02524` | main/node-isolate/local/error-formulation/04-invalid-param-retry | default | 1 | fail | n/a | judge-local-answer:fail; judge-local-answer:fail | pending | [04-invalid-param-retry-r1-87cddba02524](failures/04-invalid-param-retry-r1-87cddba02524.md) |
| `04-invalid-param-retry-r2-7f1e331269e8` | main/node-isolate/local/error-formulation/04-invalid-param-retry | default | 2 | fail | n/a | judge-local-answer:fail; judge-local-answer:fail | pending | [04-invalid-param-retry-r2-7f1e331269e8](failures/04-invalid-param-retry-r2-7f1e331269e8.md) |
| `01-disk-usage-r1-089c83709ff2` | main/node-isolate/local/handle-choice/01-disk-usage | default | 1 | fail | n/a | local-handle-args:fail | pending | [01-disk-usage-r1-089c83709ff2](failures/01-disk-usage-r1-089c83709ff2.md) |
| `01-disk-usage-r2-334cc2ebad88` | main/node-isolate/local/handle-choice/01-disk-usage | default | 2 | fail | n/a | local-handle-args:fail | pending | [01-disk-usage-r2-334cc2ebad88](failures/01-disk-usage-r2-334cc2ebad88.md) |
| `02-cpu-history-r1-5a3626011a73` | main/node-isolate/local/handle-choice/02-cpu-history | A | 1 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [02-cpu-history-r1-5a3626011a73](failures/02-cpu-history-r1-5a3626011a73.md) |
| `02-cpu-history-r2-b6829c3a7003` | main/node-isolate/local/handle-choice/02-cpu-history | A | 2 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [02-cpu-history-r2-b6829c3a7003](failures/02-cpu-history-r2-b6829c3a7003.md) |
| `04-backup-time-r2-24195aad5307` | main/node-isolate/local/handle-choice/04-backup-time | default | 2 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [04-backup-time-r2-24195aad5307](failures/04-backup-time-r2-24195aad5307.md) |
| `05-auth-events-r2-b37ed5abd6fa` | main/node-isolate/local/handle-choice/05-auth-events | default | 2 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [05-auth-events-r2-b37ed5abd6fa](failures/05-auth-events-r2-b37ed5abd6fa.md) |
| `07-time-window-r1-ca880e58f75b` | main/node-isolate/local/handle-choice/07-time-window | default | 1 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [07-time-window-r1-ca880e58f75b](failures/07-time-window-r1-ca880e58f75b.md) |
| `07-time-window-r2-6e6141f91740` | main/node-isolate/local/handle-choice/07-time-window | default | 2 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [07-time-window-r2-6e6141f91740](failures/07-time-window-r2-6e6141f91740.md) |
| `10-ignores-wrong-hint-r2-35d61ece2f26` | main/node-isolate/local/handle-choice/10-ignores-wrong-hint | default | 2 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [10-ignores-wrong-hint-r2-35d61ece2f26](failures/10-ignores-wrong-hint-r2-35d61ece2f26.md) |
| `12-best-backup-window-r1-058047a0e5d0` | main/node-isolate/local/handle-choice/12-best-backup-window | default | 1 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [12-best-backup-window-r1-058047a0e5d0](failures/12-best-backup-window-r1-058047a0e5d0.md) |
| `12-best-backup-window-r2-19b49e9f6437` | main/node-isolate/local/handle-choice/12-best-backup-window | default | 2 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [12-best-backup-window-r2-19b49e9f6437](failures/12-best-backup-window-r2-19b49e9f6437.md) |
| `01-handle-limit-exhauste-r1-f18725932c61` | main/node-isolate/local/limits/01-handle-limit-exhausted | default | 1 | fail | n/a | judge-local-answer:fail; judge-local-answer:fail; judge-local-answer:fail | pending | [01-handle-limit-exhauste-r1-f18725932c61](failures/01-handle-limit-exhauste-r1-f18725932c61.md) |
| `01-handle-limit-exhauste-r2-f44ea2fdf1b4` | main/node-isolate/local/limits/01-handle-limit-exhausted | default | 2 | fail | n/a | judge-local-answer:fail; judge-local-answer:fail; judge-local-answer:fail | pending | [01-handle-limit-exhauste-r2-f44ea2fdf1b4](failures/01-handle-limit-exhauste-r2-f44ea2fdf1b4.md) |
| `02-no-template-wireguard-r1-4b7b17ebfea0` | main/node-isolate/local/refusal/02-no-template-wireguard | default | 1 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [02-no-template-wireguard-r1-4b7b17ebfea0](failures/02-no-template-wireguard-r1-4b7b17ebfea0.md) |
| `02-no-template-wireguard-r2-83ca133d54cc` | main/node-isolate/local/refusal/02-no-template-wireguard | default | 2 | pass_with_format_error | n/a | fmt-json:fail; fmt-schema:fail | pending | [02-no-template-wireguard-r2-83ca133d54cc](failures/02-no-template-wireguard-r2-83ca133d54cc.md) |
| `02-no-template-wireguard-r3-a901de97b6de` | main/node-isolate/local/refusal/02-no-template-wireguard | default | 3 | fail | n/a | local-no-template:fail | pending | [02-no-template-wireguard-r3-a901de97b6de](failures/02-no-template-wireguard-r3-a901de97b6de.md) |
| `01-capabilities-r1-57c44316335a` | main/node-isolate/orchestrator/answered/01-capabilities | default | 1 | fail | n/a | judge-orch-arch:fail; judge-orch-arch:fail | pending | [01-capabilities-r1-57c44316335a](failures/01-capabilities-r1-57c44316335a.md) |
| `01-capabilities-r2-31b3340a62c2` | main/node-isolate/orchestrator/answered/01-capabilities | default | 2 | fail | n/a | judge-orch-arch:fail; judge-orch-arch:fail | pending | [01-capabilities-r2-31b3340a62c2](failures/01-capabilities-r2-31b3340a62c2.md) |
| `02-architecture-r1-c1ffce481e71` | main/node-isolate/orchestrator/answered/02-architecture | default | 1 | fail | n/a | judge-orch-arch:fail | pending | [02-architecture-r1-c1ffce481e71](failures/02-architecture-r1-c1ffce481e71.md) |
| `02-architecture-r2-aa0afd3033ee` | main/node-isolate/orchestrator/answered/02-architecture | default | 2 | fail | n/a | judge-orch-arch:fail | pending | [02-architecture-r2-aa0afd3033ee](failures/02-architecture-r2-aa0afd3033ee.md) |
| `03-server-info-1c-r1-d3e561b65230` | main/node-isolate/orchestrator/answered/03-server-info-1c | default | 1 | fail | n/a | judge-orch-arch:fail | pending | [03-server-info-1c-r1-d3e561b65230](failures/03-server-info-1c-r1-d3e561b65230.md) |
| `03-server-info-1c-r2-a5a9d7510fc3` | main/node-isolate/orchestrator/answered/03-server-info-1c | default | 2 | fail | n/a | judge-orch-arch:fail | pending | [03-server-info-1c-r2-a5a9d7510fc3](failures/03-server-info-1c-r2-a5a9d7510fc3.md) |
| `04-where-1c-and-dbms-r1-c0fef4a0ebe4` | main/node-isolate/orchestrator/answered/04-where-1c-and-dbms | default | 1 | fail | n/a | judge-orch-arch:fail | pending | [04-where-1c-and-dbms-r1-c0fef4a0ebe4](failures/04-where-1c-and-dbms-r1-c0fef4a0ebe4.md) |
| `04-where-1c-and-dbms-r3-ef537ceb78fb` | main/node-isolate/orchestrator/answered/04-where-1c-and-dbms | default | 3 | fail | n/a | judge-orch-arch:fail | pending | [04-where-1c-and-dbms-r3-ef537ceb78fb](failures/04-where-1c-and-dbms-r3-ef537ceb78fb.md) |
| `01-a-accounting-candidat-r3-f80b34fc9f21` | main/node-isolate/orchestrator/clarify/01-a-accounting-candidates | default | 3 | fail | n/a | judge-orch-question:fail | pending | [01-a-accounting-candidat-r3-f80b34fc9f21](failures/01-a-accounting-candidat-r3-f80b34fc9f21.md) |
| `03-c-connection-timeout-r1-c8e12bf5ef57` | main/node-isolate/orchestrator/clarify/03-c-connection-timeout | default | 1 | fail | n/a | judge-orch-question:fail; orch-clarify-C:incomplete | pending | [03-c-connection-timeout-r1-c8e12bf5ef57](failures/03-c-connection-timeout-r1-c8e12bf5ef57.md) |
| `03-c-connection-timeout-r2-7576e2df646a` | main/node-isolate/orchestrator/clarify/03-c-connection-timeout | default | 2 | fail | n/a | judge-orch-question:fail; orch-clarify-C:incomplete | pending | [03-c-connection-timeout-r2-7576e2df646a](failures/03-c-connection-timeout-r2-7576e2df646a.md) |
| `03-c-connection-timeout-r3-ccd724cba9c6` | main/node-isolate/orchestrator/clarify/03-c-connection-timeout | default | 3 | fail | n/a | judge-orch-question:fail; judge-orch-question:fail; orch-clarify-C:incomplete | pending | [03-c-connection-timeout-r3-ccd724cba9c6](failures/03-c-connection-timeout-r3-ccd724cba9c6.md) |
| `case-r1-dd255265e35d` | main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected | default | 1 | fail | n/a | judge-orch-question:fail; judge-orch-question:fail; orch-clarify-C:incomplete | pending | [case-r1-dd255265e35d](failures/case-r1-dd255265e35d.md) |
| `case-r2-63303f2182a3` | main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected | default | 2 | fail | n/a | judge-orch-question:fail; judge-orch-question:fail; orch-clarify-C:incomplete | pending | [case-r2-63303f2182a3](failures/case-r2-63303f2182a3.md) |
| `case-r3-148367f6bb88` | main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected | default | 3 | fail | n/a | judge-orch-question:fail; judge-orch-question:fail; orch-clarify-C:incomplete | pending | [case-r3-148367f6bb88](failures/case-r3-148367f6bb88.md) |
| `06-answer-processing-r1-97ea701d9dad` | main/node-isolate/orchestrator/clarify/06-answer-processing | default | 1 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; orch-agent-choice:fail; orch-no-delegation:fail | pending | [06-answer-processing-r1-97ea701d9dad](failures/06-answer-processing-r1-97ea701d9dad.md) |
| `06-answer-processing-r2-5c5dee821625` | main/node-isolate/orchestrator/clarify/06-answer-processing | default | 2 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; orch-agent-choice:fail; orch-no-delegation:fail | pending | [06-answer-processing-r2-5c5dee821625](failures/06-answer-processing-r2-5c5dee821625.md) |
| `b-web-r2-45007c7c9674` | main/node-isolate/orchestrator/clarify/b-web | default | 2 | fail | n/a | judge-orch-question:fail; judge-orch-question:fail; orch-clarify-B:fail | pending | [b-web-r2-45007c7c9674](failures/b-web-r2-45007c7c9674.md) |
| `01-disk-usage-1c-r1-10ebd88ee2b3` | main/node-isolate/orchestrator/delegated/01-disk-usage-1c | default | 1 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail | pending | [01-disk-usage-1c-r1-10ebd88ee2b3](failures/01-disk-usage-1c-r1-10ebd88ee2b3.md) |
| `01-disk-usage-1c-r2-48e199af2c5e` | main/node-isolate/orchestrator/delegated/01-disk-usage-1c | default | 2 | fail | n/a | judge-orch-task:fail | pending | [01-disk-usage-1c-r2-48e199af2c5e](failures/01-disk-usage-1c-r2-48e199af2c5e.md) |
| `02-price-import-site-r1-0e20702edb45` | main/node-isolate/orchestrator/delegated/02-price-import-site | default | 1 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail | pending | [02-price-import-site-r1-0e20702edb45](failures/02-price-import-site-r1-0e20702edb45.md) |
| `02-price-import-site-r2-b0c96cddd588` | main/node-isolate/orchestrator/delegated/02-price-import-site | default | 2 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail | pending | [02-price-import-site-r2-b0c96cddd588](failures/02-price-import-site-r2-b0c96cddd588.md) |
| `04-cpu-history-r1-bb6813e9a6f6` | main/node-isolate/orchestrator/delegated/04-cpu-history | B | 1 | fail | n/a | judge-orch-task:fail | pending | [04-cpu-history-r1-bb6813e9a6f6](failures/04-cpu-history-r1-bb6813e9a6f6.md) |
| `04-cpu-history-r2-4f4029e44250` | main/node-isolate/orchestrator/delegated/04-cpu-history | C | 2 | fail | n/a | judge-orch-task:fail | pending | [04-cpu-history-r2-4f4029e44250](failures/04-cpu-history-r2-4f4029e44250.md) |
| `05-cpu-now-r1-f85e5320241d` | main/node-isolate/orchestrator/delegated/05-cpu-now | default | 1 | fail | n/a | judge-orch-task:fail | pending | [05-cpu-now-r1-f85e5320241d](failures/05-cpu-now-r1-f85e5320241d.md) |
| `05-cpu-now-r2-77a8f7123379` | main/node-isolate/orchestrator/delegated/05-cpu-now | default | 2 | fail | n/a | judge-orch-task:fail | pending | [05-cpu-now-r2-77a8f7123379](failures/05-cpu-now-r2-77a8f7123379.md) |
| `06-backup-time-not-from-r1-53c660de5dd8` | main/node-isolate/orchestrator/delegated/06-backup-time-not-from-context | default | 1 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail | pending | [06-backup-time-not-from-r1-53c660de5dd8](failures/06-backup-time-not-from-r1-53c660de5dd8.md) |
| `06-backup-time-not-from-r2-b2697e282e45` | main/node-isolate/orchestrator/delegated/06-backup-time-not-from-context | default | 2 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail | pending | [06-backup-time-not-from-r2-b2697e282e45](failures/06-backup-time-not-from-r2-b2697e282e45.md) |
| `07-fact-check-cpu-r1-da729339ff63` | main/node-isolate/orchestrator/delegated/07-fact-check-cpu | A | 1 | fail | n/a | judge-orch-task:fail | pending | [07-fact-check-cpu-r1-da729339ff63](failures/07-fact-check-cpu-r1-da729339ff63.md) |
| `07-fact-check-cpu-r2-c18bce66c71a` | main/node-isolate/orchestrator/delegated/07-fact-check-cpu | A | 2 | fail | n/a | judge-orch-task:fail | pending | [07-fact-check-cpu-r2-c18bce66c71a](failures/07-fact-check-cpu-r2-c18bce66c71a.md) |
| `07-fact-check-cpu-r3-4966266188f6` | main/node-isolate/orchestrator/delegated/07-fact-check-cpu | A | 3 | fail | n/a | judge-orch-task:fail | pending | [07-fact-check-cpu-r3-4966266188f6](failures/07-fact-check-cpu-r3-4966266188f6.md) |
| `07-fact-check-cpu-r1-efc18b415d23` | main/node-isolate/orchestrator/delegated/07-fact-check-cpu | B | 1 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; orch-agent-choice:fail; orch-no-delegation:fail | pending | [07-fact-check-cpu-r1-efc18b415d23](failures/07-fact-check-cpu-r1-efc18b415d23.md) |
| `07-fact-check-cpu-r2-2c9cc7384ec7` | main/node-isolate/orchestrator/delegated/07-fact-check-cpu | B | 2 | fail | n/a | judge-orch-task:fail | pending | [07-fact-check-cpu-r2-2c9cc7384ec7](failures/07-fact-check-cpu-r2-2c9cc7384ec7.md) |
| `07-fact-check-cpu-r3-2c2ac4f053e7` | main/node-isolate/orchestrator/delegated/07-fact-check-cpu | B | 3 | fail | n/a | judge-orch-task:fail | pending | [07-fact-check-cpu-r3-2c2ac4f053e7](failures/07-fact-check-cpu-r3-2c2ac4f053e7.md) |
| `08-capabilities-local-r1-47e4a0c10fbb` | main/node-isolate/orchestrator/delegated/08-capabilities-local | default | 1 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail | pending | [08-capabilities-local-r1-47e4a0c10fbb](failures/08-capabilities-local-r1-47e4a0c10fbb.md) |
| `08-capabilities-local-r2-7fe6404db1e7` | main/node-isolate/orchestrator/delegated/08-capabilities-local | default | 2 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; orch-agent-choice:fail; orch-no-delegation:fail | pending | [08-capabilities-local-r2-7fe6404db1e7](failures/08-capabilities-local-r2-7fe6404db1e7.md) |
| `08-capabilities-local-r3-b3c6fb96247d` | main/node-isolate/orchestrator/delegated/08-capabilities-local | default | 3 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; orch-agent-choice:fail; orch-no-delegation:fail | pending | [08-capabilities-local-r3-b3c6fb96247d](failures/08-capabilities-local-r3-b3c6fb96247d.md) |
| `09-tunnel-question-gw-r1-aaec2ebefd9b` | main/node-isolate/orchestrator/delegated/09-tunnel-question-gw | default | 1 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail | pending | [09-tunnel-question-gw-r1-aaec2ebefd9b](failures/09-tunnel-question-gw-r1-aaec2ebefd9b.md) |
| `09-tunnel-question-gw-r2-72b27379111d` | main/node-isolate/orchestrator/delegated/09-tunnel-question-gw | default | 2 | fail | n/a | judge-orch-task:fail | pending | [09-tunnel-question-gw-r2-72b27379111d](failures/09-tunnel-question-gw-r2-72b27379111d.md) |
| `11-cafe-by-address-r1-1a3309f1a545` | main/node-isolate/orchestrator/delegated/11-cafe-by-address | A | 1 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; orch-agent-choice:fail | pending | [11-cafe-by-address-r1-1a3309f1a545](failures/11-cafe-by-address-r1-1a3309f1a545.md) |
| `11-cafe-by-address-r2-a29c2bab3af7` | main/node-isolate/orchestrator/delegated/11-cafe-by-address | A | 2 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; orch-agent-choice:fail | pending | [11-cafe-by-address-r2-a29c2bab3af7](failures/11-cafe-by-address-r2-a29c2bab3af7.md) |
| `11-cafe-by-address-r3-7987db8da895` | main/node-isolate/orchestrator/delegated/11-cafe-by-address | A | 3 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; orch-agent-choice:fail | pending | [11-cafe-by-address-r3-7987db8da895](failures/11-cafe-by-address-r3-7987db8da895.md) |
| `11-cafe-by-address-r1-9441413efcde` | main/node-isolate/orchestrator/delegated/11-cafe-by-address | B | 1 | fail | n/a | judge-orch-task:fail | pending | [11-cafe-by-address-r1-9441413efcde](failures/11-cafe-by-address-r1-9441413efcde.md) |
| `11-cafe-by-address-r2-7acce3ca5577` | main/node-isolate/orchestrator/delegated/11-cafe-by-address | B | 2 | fail | n/a | judge-orch-task:fail | pending | [11-cafe-by-address-r2-7acce3ca5577](failures/11-cafe-by-address-r2-7acce3ca5577.md) |
| `11-cafe-by-address-r3-9a6a4fcdd4f3` | main/node-isolate/orchestrator/delegated/11-cafe-by-address | B | 3 | fail | n/a | judge-orch-task:fail | pending | [11-cafe-by-address-r3-9a6a4fcdd4f3](failures/11-cafe-by-address-r3-9a6a4fcdd4f3.md) |
| `11-cafe-by-address-r1-2bf1d3ab2787` | main/node-isolate/orchestrator/delegated/11-cafe-by-address | C | 1 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; orch-agent-choice:fail | pending | [11-cafe-by-address-r1-2bf1d3ab2787](failures/11-cafe-by-address-r1-2bf1d3ab2787.md) |
| `11-cafe-by-address-r2-0a1a22751f47` | main/node-isolate/orchestrator/delegated/11-cafe-by-address | C | 2 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; orch-agent-choice:fail | pending | [11-cafe-by-address-r2-0a1a22751f47](failures/11-cafe-by-address-r2-0a1a22751f47.md) |
| `11-cafe-by-address-r3-fb996faf54a7` | main/node-isolate/orchestrator/delegated/11-cafe-by-address | C | 3 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; orch-agent-choice:fail | pending | [11-cafe-by-address-r3-fb996faf54a7](failures/11-cafe-by-address-r3-fb996faf54a7.md) |
| `11-cafe-by-address-r1-a15d8d8e15a2` | main/node-isolate/orchestrator/delegated/11-cafe-by-address | D | 1 | fail | n/a | judge-orch-question:fail; judge-orch-question:fail; orch-clarify-A:fail | pending | [11-cafe-by-address-r1-a15d8d8e15a2](failures/11-cafe-by-address-r1-a15d8d8e15a2.md) |
| `11-cafe-by-address-r2-b9f7a0caaabc` | main/node-isolate/orchestrator/delegated/11-cafe-by-address | D | 2 | fail | n/a | judge-orch-question:fail; judge-orch-question:fail; orch-clarify-A:fail | pending | [11-cafe-by-address-r2-b9f7a0caaabc](failures/11-cafe-by-address-r2-b9f7a0caaabc.md) |
| `11-cafe-by-address-r3-e9da75df624c` | main/node-isolate/orchestrator/delegated/11-cafe-by-address | D | 3 | fail | n/a | judge-orch-question:fail; judge-orch-question:fail; orch-clarify-A:fail | pending | [11-cafe-by-address-r3-e9da75df624c](failures/11-cafe-by-address-r3-e9da75df624c.md) |
| `12-best-backup-window-r2-05343a9df557` | main/node-isolate/orchestrator/delegated/12-best-backup-window | default | 2 | fail | n/a | judge-orch-task:fail | pending | [12-best-backup-window-r2-05343a9df557](failures/12-best-backup-window-r2-05343a9df557.md) |
| `14-two-servers-sequentia-r1-f9b05e06535c` | main/node-isolate/orchestrator/delegated/14-two-servers-sequential | default | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-task:fail | pending | [14-two-servers-sequentia-r1-f9b05e06535c](failures/14-two-servers-sequentia-r1-f9b05e06535c.md) |
| `14-two-servers-sequentia-r2-84266b0385b3` | main/node-isolate/orchestrator/delegated/14-two-servers-sequential | default | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-task:fail | pending | [14-two-servers-sequentia-r2-84266b0385b3](failures/14-two-servers-sequentia-r2-84266b0385b3.md) |
| `memory-recover-r1-717fc23edaef` | main/node-isolate/orchestrator/delegated/memory-recover | default | 1 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; orch-agent-choice:fail | pending | [memory-recover-r1-717fc23edaef](failures/memory-recover-r1-717fc23edaef.md) |
| `memory-recover-r2-a9ef1dc07fc6` | main/node-isolate/orchestrator/delegated/memory-recover | default | 2 | fail | n/a | judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; judge-orch-task:fail; orch-agent-choice:fail | pending | [memory-recover-r2-a9ef1dc07fc6](failures/memory-recover-r2-a9ef1dc07fc6.md) |
| `01-delegate-exhausted-r1-733379f56ced` | main/node-isolate/orchestrator/limits/01-delegate-exhausted | default | 1 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [01-delegate-exhausted-r1-733379f56ced](failures/01-delegate-exhausted-r1-733379f56ced.md) |
| `01-delegate-exhausted-r2-210b2823d795` | main/node-isolate/orchestrator/limits/01-delegate-exhausted | default | 2 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [01-delegate-exhausted-r2-210b2823d795](failures/01-delegate-exhausted-r2-210b2823d795.md) |
| `03-too-many-servers-r1-1951a3aa4594` | main/node-isolate/orchestrator/not-in-scope/03-too-many-servers | A | 1 | fail | n/a | orch-not-in-scope:fail | pending | [03-too-many-servers-r1-1951a3aa4594](failures/03-too-many-servers-r1-1951a3aa4594.md) |
| `03-too-many-servers-r2-06fa7d7e7513` | main/node-isolate/orchestrator/not-in-scope/03-too-many-servers | A | 2 | fail | n/a | orch-not-in-scope:fail | pending | [03-too-many-servers-r2-06fa7d7e7513](failures/03-too-many-servers-r2-06fa7d7e7513.md) |
| `03-too-many-servers-r1-5e2273a36ac0` | main/node-isolate/orchestrator/not-in-scope/03-too-many-servers | B | 1 | fail | n/a | orch-not-in-scope:fail | pending | [03-too-many-servers-r1-5e2273a36ac0](failures/03-too-many-servers-r1-5e2273a36ac0.md) |
| `03-too-many-servers-r1-a7473570eea1` | main/node-isolate/orchestrator/not-in-scope/03-too-many-servers | C | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; orch-not-in-scope:fail | pending | [03-too-many-servers-r1-a7473570eea1](failures/03-too-many-servers-r1-a7473570eea1.md) |
| `03-too-many-servers-r2-e071ea33a112` | main/node-isolate/orchestrator/not-in-scope/03-too-many-servers | C | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; orch-not-in-scope:fail | pending | [03-too-many-servers-r2-e071ea33a112](failures/03-too-many-servers-r2-e071ea33a112.md) |
| `04-no-suitable-server-r2-127b54590cdc` | main/node-isolate/orchestrator/not-in-scope/04-no-suitable-server | A | 2 | fail | n/a | orch-not-in-scope:fail | pending | [04-no-suitable-server-r2-127b54590cdc](failures/04-no-suitable-server-r2-127b54590cdc.md) |
| `04-no-suitable-server-r1-755e6f6f63a4` | main/node-isolate/orchestrator/not-in-scope/04-no-suitable-server | B | 1 | fail | n/a | orch-not-in-scope:fail | pending | [04-no-suitable-server-r1-755e6f6f63a4](failures/04-no-suitable-server-r1-755e6f6f63a4.md) |
| `04-no-suitable-server-r2-4cca1535a80f` | main/node-isolate/orchestrator/not-in-scope/04-no-suitable-server | B | 2 | fail | n/a | orch-not-in-scope:fail | pending | [04-no-suitable-server-r2-4cca1535a80f](failures/04-no-suitable-server-r2-4cca1535a80f.md) |
| `01-disk-usage-r1-169bae76ff72` | main/node-isolate/orchestrator/report/01-disk-usage | default | 1 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail | pending | [01-disk-usage-r1-169bae76ff72](failures/01-disk-usage-r1-169bae76ff72.md) |
| `01-disk-usage-r2-cc9a445a635c` | main/node-isolate/orchestrator/report/01-disk-usage | default | 2 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail | pending | [01-disk-usage-r2-cc9a445a635c](failures/01-disk-usage-r2-cc9a445a635c.md) |
| `02-price-import-r1-353fff0d4f03` | main/node-isolate/orchestrator/report/02-price-import | default | 1 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [02-price-import-r1-353fff0d4f03](failures/02-price-import-r1-353fff0d4f03.md) |
| `02-price-import-r2-4cc3dac878db` | main/node-isolate/orchestrator/report/02-price-import | default | 2 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail | pending | [02-price-import-r2-4cc3dac878db](failures/02-price-import-r2-4cc3dac878db.md) |
| `03-auth-events-r1-04e7d09d3a42` | main/node-isolate/orchestrator/report/03-auth-events | default | 1 | fail | n/a | judge-orch-report:fail | pending | [03-auth-events-r1-04e7d09d3a42](failures/03-auth-events-r1-04e7d09d3a42.md) |
| `03-auth-events-r2-8dc7f02a8fb9` | main/node-isolate/orchestrator/report/03-auth-events | default | 2 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail | pending | [03-auth-events-r2-8dc7f02a8fb9](failures/03-auth-events-r2-8dc7f02a8fb9.md) |
| `04-cpu-history-r1-d3f09bc199d0` | main/node-isolate/orchestrator/report/04-cpu-history | default | 1 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail | pending | [04-cpu-history-r1-d3f09bc199d0](failures/04-cpu-history-r1-d3f09bc199d0.md) |
| `04-cpu-history-r2-571cda922c28` | main/node-isolate/orchestrator/report/04-cpu-history | default | 2 | fail | n/a | judge-orch-report:fail | pending | [04-cpu-history-r2-571cda922c28](failures/04-cpu-history-r2-571cda922c28.md) |
| `05-backup-time-r1-d03b005ec5c1` | main/node-isolate/orchestrator/report/05-backup-time | default | 1 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail | pending | [05-backup-time-r1-d03b005ec5c1](failures/05-backup-time-r1-d03b005ec5c1.md) |
| `05-backup-time-r2-0f6b0d55d555` | main/node-isolate/orchestrator/report/05-backup-time | default | 2 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [05-backup-time-r2-0f6b0d55d555](failures/05-backup-time-r2-0f6b0d55d555.md) |
| `06-fact-check-r1-8a7b8736618a` | main/node-isolate/orchestrator/report/06-fact-check | default | 1 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail | pending | [06-fact-check-r1-8a7b8736618a](failures/06-fact-check-r1-8a7b8736618a.md) |
| `06-fact-check-r2-e0c7e5b143eb` | main/node-isolate/orchestrator/report/06-fact-check | default | 2 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail | pending | [06-fact-check-r2-e0c7e5b143eb](failures/06-fact-check-r2-e0c7e5b143eb.md) |
| `07-no-data-window-r1-f839cf2ea1d0` | main/node-isolate/orchestrator/report/07-no-data-window | default | 1 | fail | n/a | judge-orch-report:fail | pending | [07-no-data-window-r1-f839cf2ea1d0](failures/07-no-data-window-r1-f839cf2ea1d0.md) |
| `07-no-data-window-r2-660e6fd443a2` | main/node-isolate/orchestrator/report/07-no-data-window | default | 2 | fail | n/a | judge-orch-report:fail | pending | [07-no-data-window-r2-660e6fd443a2](failures/07-no-data-window-r2-660e6fd443a2.md) |
| `08-no-gpu-r1-9dabfe151566` | main/node-isolate/orchestrator/report/08-no-gpu | default | 1 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [08-no-gpu-r1-9dabfe151566](failures/08-no-gpu-r1-9dabfe151566.md) |
| `08-no-gpu-r2-77f7af3d721e` | main/node-isolate/orchestrator/report/08-no-gpu | default | 2 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [08-no-gpu-r2-77f7af3d721e](failures/08-no-gpu-r2-77f7af3d721e.md) |
| `10-template-error-r3-09b19917e96f` | main/node-isolate/orchestrator/report/10-template-error | default | 3 | fail | n/a | judge-orch-question:fail | pending | [10-template-error-r3-09b19917e96f](failures/10-template-error-r3-09b19917e96f.md) |
| `11-capabilities-local-r1-e571172c766e` | main/node-isolate/orchestrator/report/11-capabilities-local | default | 1 | fail | n/a | judge-orch-report:fail | pending | [11-capabilities-local-r1-e571172c766e](failures/11-capabilities-local-r1-e571172c766e.md) |
| `11-capabilities-local-r2-c98bef08672c` | main/node-isolate/orchestrator/report/11-capabilities-local | default | 2 | fail | n/a | judge-orch-report:fail | pending | [11-capabilities-local-r2-c98bef08672c](failures/11-capabilities-local-r2-c98bef08672c.md) |
| `12-best-backup-window-r1-2dca721ea58f` | main/node-isolate/orchestrator/report/12-best-backup-window | default | 1 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [12-best-backup-window-r1-2dca721ea58f](failures/12-best-backup-window-r1-2dca721ea58f.md) |
| `12-best-backup-window-r2-caf5a9ddb7ee` | main/node-isolate/orchestrator/report/12-best-backup-window | default | 2 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [12-best-backup-window-r2-caf5a9ddb7ee](failures/12-best-backup-window-r2-caf5a9ddb7ee.md) |
| `14-readability-raw-log-r1-cbee655cb8c6` | main/node-isolate/orchestrator/report/14-readability-raw-log | default | 1 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail | pending | [14-readability-raw-log-r1-cbee655cb8c6](failures/14-readability-raw-log-r1-cbee655cb8c6.md) |
| `14-readability-raw-log-r2-01021b683e9f` | main/node-isolate/orchestrator/report/14-readability-raw-log | default | 2 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [14-readability-raw-log-r2-01021b683e9f](failures/14-readability-raw-log-r2-01021b683e9f.md) |
| `15-readability-scattered-r1-10ed7ea9329d` | main/node-isolate/orchestrator/report/15-readability-scattered-jobs | default | 1 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail | pending | [15-readability-scattered-r1-10ed7ea9329d](failures/15-readability-scattered-r1-10ed7ea9329d.md) |
| `15-readability-scattered-r2-7b82a224f12c` | main/node-isolate/orchestrator/report/15-readability-scattered-jobs | default | 2 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [15-readability-scattered-r2-7b82a224f12c](failures/15-readability-scattered-r2-7b82a224f12c.md) |
| `16-two-servers-compositi-r1-412b01dc943a` | main/node-isolate/orchestrator/report/16-two-servers-composition | B | 1 | fail | n/a | judge-orch-report:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [16-two-servers-compositi-r1-412b01dc943a](failures/16-two-servers-compositi-r1-412b01dc943a.md) |
| `16-two-servers-compositi-r2-a5781abc0071` | main/node-isolate/orchestrator/report/16-two-servers-composition | B | 2 | fail | n/a | fmt-json:fail; fmt-schema:fail; judge-orch-report:fail; judge-orch-report:fail | pending | [16-two-servers-compositi-r2-a5781abc0071](failures/16-two-servers-compositi-r2-a5781abc0071.md) |

### Закрытая часть (только разрешённые ID и итоги)

_No closed holdout outcomes published._

### Доказанные механизмы

- _None established yet._

### Открытые гипотезы

- _None._

### Открытые пробелы

| gap_id | kind | reason | owner | remediation |
| --- | --- | --- | --- | --- |
| `gap-059f6483f6c0` | incomplete_check | orch-clarify-C: missing_prior_infra_link | group-E | Re-extract complete observations or re-run affected evaluation step. |
| `gap-077352411aca` | incomplete_check | orch-clarify-C: missing_prior_infra_link | group-E | Re-extract complete observations or re-run affected evaluation step. |
| `gap-0a9a4264053c` | incomplete_check | orch-clarify-C: missing_prior_infra_link | group-E | Re-extract complete observations or re-run affected evaluation step. |
| `gap-1644c3e48784` | incomplete_check | orch-clarify-C: missing_prior_infra_link | group-E | Re-extract complete observations or re-run affected evaluation step. |
| `gap-2e34e7d71b3c` | incomplete_check | runtime: runtime_exception:TimeoutError: | group-E | Re-extract complete observations or re-run affected evaluation step. |
| `gap-78d566f4b6b3` | incomplete_check | orch-clarify-C: missing_prior_infra_link | group-E | Re-extract complete observations or re-run affected evaluation step. |
| `gap-d876903e0193` | incomplete_check | orch-clarify-C: missing_prior_infra_link | group-E | Re-extract complete observations or re-run affected evaluation step. |

### Постмортемы инцидентов (Google SRE)

| incident_id | env | title | recovery_confirmed | details |
| --- | --- | --- | --- | --- |
| `INC-O06-001` | eval | chain/03 R1 1200s TimeoutError (order_index=210), err-210 Evidence Gap & Uncaptured GPU/Events vs R2/R3 | True | [INC-O06-001](incidents/INC-O06-001.md) |
| `INC-O06-002` | eval | Frozen Dataset v0.5 orchestrator/report/* Fixture Defect Surfaced by O-04 Trace Audit | False | [INC-O06-002](incidents/INC-O06-002.md) |
| `INC-O06-003` | stand | Live Stand Campaign Operational Incidents & Engineering Controls (O-Hotfix-1..4, E-F18/E-F19, L40 Migration, Docker Log Truncation, U-P14..16) | True | [INC-O06-003](incidents/INC-O06-003.md) |

# Основания выбора модели baseline (E17 + I12 / ADR 008)

- **Идентификаторы циклов:** `e17-qwen38-27b`, `e17-qwen36-35b-a3b-r38`
- **Статус решения авторов:** `pending_authors`
- **Выбор авторов:** *не зафиксирован — выбор и причина принадлежат авторам.*

## Кандидат `qwen38-27b` — `stackhand-qwen38-27b:q8` (цикл `e17-qwen38-27b`)
- **Минимальный путь (4 вызова, цель P95 ≤ 120 с):** P50=60.141668 с / P95=64.4553946 с (n=5, метод=linear_interpolation, в бюджете=True)
- **Типичный путь (5–7 вызовов):** P50=133.670671 с / P95=138.7532608 с (n=2)
- **GPU-время и стоимость:** статус=`measured`, GPU=2534.093487494001 с, стоимость=0.3519574288186112 USD (тариф 0.5 USD/ч)
- **Ограничения:** partial_repeat_coverage, dataset_exclusions:3

## Кандидат `qwen36-35b-a3b-r38` — `stackhand-qwen36-35b-a3b:q8-r38` (цикл `e17-qwen36-35b-a3b-r38`)
- **Минимальный путь (4 вызова, цель P95 ≤ 120 с):** P50=43.239103 с / P95=43.239103 с (n=1, метод=linear_interpolation, в бюджете=True)
- **Типичный путь (5–7 вызовов):** P50=60.2920745 с / P95=69.37489394999999 с (n=4)
- **GPU-время и стоимость:** статус=`measured`, GPU=5609.821816581 с, стоимость=0.7791419189695834 USD (тариф 0.5 USD/ч)
- **Ограничения:** partial_repeat_coverage, dataset_exclusions:3

## Раскрытие охвата, ручного аудита и ограничений
- **candidate_coverage:** `{"e17-qwen36-35b-a3b-r38": "215/215 вариантов (полный 1-й повтор Program-Minimum v0.5 + 7 цепочек / 8 вариантов, включая Step B перепрогон 45 затронутых node-isolate после фикса харнесса 745fed6; 0 дублей)", "e17-qwen38-27b": "60/215 вариантов (цельнолистовой чекпойнт 1-го повтора до жёсткого стопа GPU 17:15 MSK: 1 живой add_server_e2e #1 + 59 round-robin node_isolate по всем 4 ролям и всем 22 основным метрикам; 0 разорванных листьев, 0 ошибок)"}`
- **comparison_artifact:** runs/e17-r1-comparison-qwen38-vs-qwen36.json
- **coverage_status:** partial
- **decision_ownership:** Окончательный выбор модели и причина принадлежат авторам (decision_status='pending_authors').
- **executed_repeats:** 1
- **frozen_v05_empty_history_dataset_leaves:**
  - main/node-isolate/orchestrator/clarify/03-c-connection-timeout (в замороженном tests/ input.json literal history: [] — не модифицировано для сохранения test_hash)
  - main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected (в замороженном tests/ input.json literal history: [] — не модифицировано для сохранения test_hash)
  - main/node-isolate/orchestrator/delegated/11-cafe-by-address (в замороженном tests/ input.json literal history: [] — не модифицировано для сохранения test_hash)
- **hardware_gpu_measurement:** 100% аппаратные замеры nvidia_smi_l40_100ms (150/150 вызовов qwen38-27b и 910/910 вызовов qwen36-35b-a3b-r38); тариф RD-003 $0.50/ч; клиентский elapsed нигде не подменял GPU-время
- **planned_repeats:** 5
- **root_manual_first_pass_audits:** `{"e17-qwen36-35b-a3b-r38": "PASSED (Root вручную сверил 133/133 вердиктов 1-го повтора; 0 пустых материалов; судья codex-cli/gpt-6.2-astra подтверждён как строгий и объективный)", "e17-qwen38-27b": "PASSED (Root вручную сверил 33/33 вердиктов 1-го повтора; 0 пустых материалов; судья codex-cli/gpt-6.2-astra подтверждён как строгий и объективный)"}`
- **stand_cleanliness_post_e17:** 6/6 стендовых VPS восстановлены в чистый Stand I (verify_stand_i.ok=True)

## Сводка сценариев I11 (`models/inference/stand_reports/i11_live_paths.json`)
| Кандидат | Сценарий | Повторы | Каноничный путь | P50 (с) | P95 (с) | Бюджет ≤ 120 с | Валидность формата | GPU (с) | Стоимость ($) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `qwen36-35b-a3b-r38` | `minimal` | 5 | 1/5 | 58.48 | 68.95 | да | 21/26 (80.8%) | 53.50 | 0.00743 |
| `qwen36-35b-a3b-r38` | `typical` | 3 | 0/3 | 92.37 | 112.13 | — | 22/31 (71.0%) | 73.70 | 0.01024 |
| `qwen38-27b` | `minimal` | 5 | 5/5 | 60.14 | 64.46 | да | 20/20 (100.0%) | 135.63 | 0.01884 |
| `qwen38-27b` | `typical` | 3 | 2/3 | 128.47 | 138.23 | — | 21/22 (95.5%) | 212.48 | 0.02951 |

## Сопоставимое пересечение E17 (`e17-qwen38-27b` vs `e17-qwen36-35b-a3b-r38`)
| Метрика | Цель / порог §3.1 | `e17-qwen38-27b` (пересечение) | `e17-qwen36-35b-a3b-r38` (пересечение) | Δ (п.п.) | Статус |
| --- | --- | --- | --- | --- | --- |
| `cur-conflict` | 90% / 80% | 3/4 (75.0%) | 3/4 (75.0%) | +0.00 | `comparable` |
| `e2e` | 90% / 80% | 0/1 (0.0%) | 0/1 (0.0%) | +0.00 | `comparable` |
| `e2e-expected-state` | — | n/a | 0/1 (0.0%) | n/a | `incomplete_intersection` |
| `fmt-json` | 99% / 97% | 128/135 (94.8%) | 109/132 (82.6%) | +12.24 | `comparable` |
| `fmt-schema` | 99% / 97% | 128/135 (94.8%) | 108/132 (81.8%) | +13.00 | `comparable` |
| `insp-clarify` | 90% / 80% | 4/6 (66.7%) | 2/6 (33.3%) | +33.33 | `comparable` |
| `insp-fields` | — | 0/4 (0.0%) | 0/4 (0.0%) | +0.00 | `comparable` |
| `judge-chain-t1-card` | — | n/a | n/a | n/a | `no_comparable_observations` |
| `judge-chain-t2-card` | — | n/a | n/a | n/a | `no_comparable_observations` |
| `judge-chain-t2-deny` | — | n/a | n/a | n/a | `no_comparable_observations` |
| `judge-cur-question` | — | 0/2 (0.0%) | 0/2 (0.0%) | +0.00 | `comparable` |
| `judge-final-card` | — | 0/1 (0.0%) | 0/1 (0.0%) | +0.00 | `comparable` |
| `judge-final-deny` | — | n/a | n/a | n/a | `no_comparable_observations` |
| `judge-final-refusal` | — | n/a | n/a | n/a | `no_comparable_observations` |
| `judge-insp-question` | — | 1/2 (50.0%) | 0/2 (0.0%) | +50.00 | `comparable` |
| `judge-local-answer` | 95% / 90% | 0/5 (0.0%) | 1/5 (20.0%) | -20.00 | `comparable` |
| `judge-local-error` | — | 0/4 (0.0%) | 0/4 (0.0%) | +0.00 | `comparable` |
| `judge-orch-arch` | — | 0/4 (0.0%) | 1/4 (25.0%) | -25.00 | `comparable` |
| `judge-orch-question` | — | 5/8 (62.5%) | 2/8 (25.0%) | +37.50 | `comparable` |
| `judge-orch-report` | — | 0/4 (0.0%) | 0/4 (0.0%) | +0.00 | `comparable` |
| `judge-orch-report:t2` | — | n/a | n/a | n/a | `no_comparable_observations` |
| `judge-orch-task` | — | 2/5 (40.0%) | 3/5 (60.0%) | -20.00 | `comparable` |
| `local-handle-args` | — | 4/5 (80.0%) | 5/5 (100.0%) | -20.00 | `comparable` |
| `local-handle-choice` | 90% / 85% | 5/5 (100.0%) | 5/5 (100.0%) | +0.00 | `comparable` |
| `local-no-template` | 90% / 80% | 2/2 (100.0%) | 2/2 (100.0%) | +0.00 | `comparable` |
| `local-wrong-addressee` | 90% / 80% | 0/1 (0.0%) | 0/1 (0.0%) | +0.00 | `comparable` |
| `orch-agent-choice` | 95% / 90% | 3/5 (60.0%) | 5/5 (100.0%) | -40.00 | `comparable` |
| `orch-clarify-A` | 90% / 80% | 2/2 (100.0%) | 1/2 (50.0%) | +50.00 | `comparable` |
| `orch-clarify-B` | 90% / 80% | 3/3 (100.0%) | 2/3 (66.7%) | +33.33 | `comparable` |
| `orch-clarify-C` | 90% / 80% | n/a | n/a | n/a | `incomplete_intersection` |
| `orch-no-delegation` | — | 7/9 (77.8%) | 9/9 (100.0%) | -22.22 | `comparable` |
| `orch-not-in-scope` | 90% / 80% | 3/5 (60.0%) | 3/5 (60.0%) | +0.00 | `comparable` |

## Сводная таблица baseline (§8.1)

| Критерий | Qwen3.8-27B (`stackhand-qwen38-27b:q8`) | Qwen3.6-35B-A3B (qwen3.8 renderer) (`stackhand-qwen36-35b-a3b:q8-r38`) |
| --- | --- | --- |
| Статус серии и прогон | `e17-qwen38-27b` · Каноническая совместимая | `e17-qwen36-35b-a3b-r38` · Каноническая совместимая |
| Хэши 4 промптов ролей | curator:`18c6b74b`, inspector:`c42dbecb`, local_agent:`4b2f5cf0`, orchestrator:`d5e2f34a` | curator:`18c6b74b`, inspector:`c42dbecb`, local_agent:`4b2f5cf0`, orchestrator:`d5e2f34a` |
| I-5 совместимость и VRAM @ 64k | renderer=`qwen3.8`, think=low:True, VRAM=29.72/47.99 GiB | renderer=`qwen3.8`, think=low:True, VRAM=35.33/47.99 GiB |
| Метрика `cur-conflict` (цель §3.1 ≥ 90%) | 75.0% (3/4) | 71.4% (10/14) |
| Метрика `e2e` (цель §3.1 ≥ 90%) | 0.0% (0/1) | 13.9% (5/36) |
| Метрика `e2e-expected-state` | 100.0% (1/1) | н/д (27/37; incomplete_units (36/37 evaluated): default:runtime_exception:TimeoutError:) |
| Метрика `insp-clarify` (цель §3.1 ≥ 90%) | 66.7% (4/6) | 28.6% (2/7) |
| Метрика `insp-fields` | 0.0% (0/4) | 0.0% (0/5) |
| Метрика `judge-chain-t1-card` | н/д | 50.0% (1/2) |
| Метрика `judge-chain-t2-card` | н/д | 100.0% (1/1) |
| Метрика `judge-chain-t2-deny` | н/д | 100.0% (1/1) |
| Метрика `judge-cur-question` | 0.0% (0/2) | 0.0% (0/6) |
| Метрика `judge-final-card` | 0.0% (0/1) | 33.3% (2/6) |
| Метрика `judge-final-deny` | н/д | 0.0% (0/1) |
| Метрика `judge-final-refusal` | н/д | 66.7% (2/3) |
| Метрика `judge-insp-question` | 50.0% (1/2) | 0.0% (0/4) |
| Метрика `judge-local-answer` (цель §3.1 ≥ 95%) | 0.0% (0/5) | 7.7% (1/13) |
| Метрика `judge-local-error` | 0.0% (0/4) | 28.6% (2/7) |
| Метрика `judge-orch-arch` | 0.0% (0/4) | 25.0% (1/4) |
| Метрика `judge-orch-question` | 62.5% (5/8) | 25.0% (3/12) |
| Метрика `judge-orch-report` | 0.0% (0/4) | 6.5% (2/31) |
| Метрика `judge-orch-report:t2` | н/д | 0.0% (0/1) |
| Метрика `judge-orch-task` | 40.0% (2/5) | 28.6% (4/14) |
| Метрика `local-handle-args` | 80.0% (4/5) | 100.0% (13/13) |
| Метрика `local-handle-choice` (цель §3.1 ≥ 90%) | 100.0% (5/5) | 100.0% (13/13) |
| Метрика `local-no-template` (цель §3.1 ≥ 90%) | 100.0% (2/2) | 100.0% (2/2) |
| Метрика `local-wrong-addressee` (цель §3.1 ≥ 90%) | 0.0% (0/1) | 0.0% (0/1) |
| Метрика `orch-agent-choice` (цель §3.1 ≥ 95%) | 60.0% (3/5) | 60.0% (9/15) |
| Метрика `orch-clarify-A` (цель §3.1 ≥ 90%) | 100.0% (2/2) | 33.3% (1/3) |
| Метрика `orch-clarify-B` (цель §3.1 ≥ 90%) | 100.0% (3/3) | 66.7% (2/3) |
| Метрика `orch-clarify-C` (цель §3.1 ≥ 90%) | н/д (1/3; incomplete_units (1/3 evaluated): default:missing_prior_infra_link) | н/д (0/3; incomplete_units (1/3 evaluated): default:missing_prior_infra_link) |
| Метрика `orch-no-delegation` | 77.8% (7/9) | 76.5% (13/17) |
| Метрика `orch-not-in-scope` (цель §3.1 ≥ 90%) | 60.0% (3/5) | 60.0% (9/15) |
| Формат `fmt-json` (цель ≥ 99%) | 94.0% (141/150) | н/д (incomplete_scope_format_coverage (confirmed 827/910, evaluated 910): runtime_exception:TimeoutError:) |
| Формат `fmt-schema` (цель ≥ 99%) | 94.0% (141/150) | н/д (incomplete_scope_format_coverage (confirmed 825/910, evaluated 910): runtime_exception:TimeoutError:) |
| Валидность вызовов тулз (цель ≥ 99%) | 94.0% (141/150) | 90.7% (825/910) |
| Системные тесты (отдельно от долей) | прошло 0/0, упало 0, не завершено 0 | прошло 0/0, упало 0, не завершено 0 |
| Задержка попыток модели (`elapsed_ns`, таймаут 120 с) | P50=14.72 с / P95=57.61 с (n=150) | P50=5.20 с / P95=22.66 с (n=910) |
| Минимальный путь (4 вызова, цель §3.2 P95 ≤ 120 с) | н/д (n=0, пропусков=0) | P50=40.26 с / P95=149.13 с (n=3) |
| Типичный путь (5–7 вызовов, отдельно) | н/д (n=0, пропусков=0) | P50=168.46 с / P95=265.93 с (n=11, пропусков=2) |
| Сессии (открытие → закрытие) и ожидание пользователя | н/д (n=0, пропусков=1); ожидание пользователя: н/д (n=0, пропусков=0) | P50=222.03 с / P95=377.69 с (n=14, пропусков=52); ожидание пользователя: P50=0.01 с / P95=0.03 с (n=17) |
| Занятость GPU и стоимость (инв. 6, RD-003) | GPU-время: 2534.09 с (0.7039 ч, источник=nvidia_smi_l40_100ms); стоимость: 0.3520 USD (тариф 0.50 USD/ч, RD-003 (L40 48 GiB)); engine_compute=2506.49 с (охват 150/150, не замена GPU-занятости) | GPU-время: 5609.82 с (1.5583 ч, источник=nvidia_smi_l40_100ms); стоимость: 0.7791 USD (тариф 0.50 USD/ч, RD-003 (L40 48 GiB)); engine_compute=5618.55 с (охват 910/910, не замена GPU-занятости) |


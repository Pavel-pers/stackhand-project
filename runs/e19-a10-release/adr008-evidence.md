# Основания выбора модели baseline (E17 + I12 / ADR 008)

- **Идентификаторы циклов:** `e19-a10-qwen38-27b`, `e19-a10-qwen36-35b-a3b-r38`
- **Статус решения авторов:** `pending_authors`
- **Выбор авторов:** *не зафиксирован — выбор и причина принадлежат авторам.*

## Кандидат `qwen38-27b` — `stackhand-qwen38-27b:q8` (цикл `e19-a10-qwen38-27b`)
- **Минимальный путь (4 вызова, цель P95 ≤ 120 с):** P50=106.560012 с / P95=203.63684 с (n=13, метод=linear_interpolation, в бюджете=False)
- **Типичный путь (5–7 вызовов):** P50=169.339584 с / P95=289.29465369999997 с (n=12)
- **GPU-время и стоимость:** статус=`unknown`, GPU=None с, стоимость=None USD (тариф 0.5 USD/ч)
- **Ограничения:** gpu_time_unknown:missing_measured_gpu_time, partial_repeat_coverage, dataset_exclusions:3

## Кандидат `qwen36-35b-a3b-r38` — `stackhand-qwen36-35b-a3b:q8-r38` (цикл `e19-a10-qwen36-35b-a3b-r38`)
- **Минимальный путь (4 вызова, цель P95 ≤ 120 с):** P50=61.603677 с / P95=71.7735642 с (n=4, метод=linear_interpolation, в бюджете=True)
- **Типичный путь (5–7 вызовов):** P50=65.735237 с / P95=109.152458 с (n=9)
- **GPU-время и стоимость:** статус=`measured`, GPU=5173.8037264700015 с, стоимость=0.7185838508986113 USD (тариф 0.5 USD/ч)
- **Ограничения:** partial_repeat_coverage, dataset_exclusions:3

## Сопоставимое пересечение E17 (`e19-a10-qwen38-27b` vs `e19-a10-qwen36-35b-a3b-r38`)
| Метрика | Цель / порог §3.1 | `e19-a10-qwen38-27b` (пересечение) | `e19-a10-qwen36-35b-a3b-r38` (пересечение) | Δ (п.п.) | Статус |
| --- | --- | --- | --- | --- | --- |
| `cur-conflict` | 90% / 80% | 10/14 (71.4%) | 11/14 (78.6%) | -7.14 | `comparable` |
| `e2e` | 90% / 80% | 6/36 (16.7%) | 4/36 (11.1%) | +5.56 | `comparable` |
| `e2e-expected-state` | — | n/a | 25/37 (67.6%) | n/a | `incomplete_intersection` |
| `fmt-json` | 99% / 97% | 924/985 (93.8%) | 937/996 (94.1%) | -0.27 | `comparable` |
| `fmt-schema` | 99% / 97% | 924/985 (93.8%) | 930/996 (93.4%) | +0.43 | `comparable` |
| `insp-clarify` | 90% / 80% | 3/7 (42.9%) | 3/7 (42.9%) | +0.00 | `comparable` |
| `insp-fields` | — | 0/5 (0.0%) | 0/5 (0.0%) | +0.00 | `comparable` |
| `judge-chain-t1-card` | — | n/a | n/a | n/a | `no_comparable_observations` |
| `judge-chain-t2-card` | — | n/a | n/a | n/a | `no_comparable_observations` |
| `judge-chain-t2-deny` | — | n/a | n/a | n/a | `no_comparable_observations` |
| `judge-chain-t3-card` | — | n/a | n/a | n/a | `no_comparable_observations` |
| `judge-cur-question` | — | 0/6 (0.0%) | 0/6 (0.0%) | +0.00 | `comparable` |
| `judge-final-card` | — | 1/4 (25.0%) | 1/4 (25.0%) | +0.00 | `comparable` |
| `judge-final-deny` | — | 0/1 (0.0%) | 0/1 (0.0%) | +0.00 | `comparable` |
| `judge-final-refusal` | — | 1/2 (50.0%) | 2/2 (100.0%) | -50.00 | `comparable` |
| `judge-insp-question` | — | 0/3 (0.0%) | 0/3 (0.0%) | +0.00 | `comparable` |
| `judge-local-answer` | 95% / 90% | n/a | n/a | n/a | `incomplete_intersection` |
| `judge-local-error` | — | 0/7 (0.0%) | 1/7 (14.3%) | -14.29 | `comparable` |
| `judge-orch-arch` | — | 1/5 (20.0%) | 1/5 (20.0%) | +0.00 | `comparable` |
| `judge-orch-question` | — | 6/9 (66.7%) | 3/9 (33.3%) | +33.33 | `comparable` |
| `judge-orch-report` | — | 2/28 (7.1%) | 2/28 (7.1%) | +0.00 | `comparable` |
| `judge-orch-report:t2` | — | n/a | n/a | n/a | `no_comparable_observations` |
| `judge-orch-task` | — | 2/14 (14.3%) | 1/14 (7.1%) | +7.14 | `comparable` |
| `local-handle-args` | — | 12/13 (92.3%) | 12/13 (92.3%) | +0.00 | `comparable` |
| `local-handle-choice` | 90% / 85% | 13/13 (100.0%) | 13/13 (100.0%) | +0.00 | `comparable` |
| `local-no-template` | 90% / 80% | 2/2 (100.0%) | 1/2 (50.0%) | +50.00 | `comparable` |
| `local-wrong-addressee` | 90% / 80% | 1/1 (100.0%) | 1/1 (100.0%) | +0.00 | `comparable` |
| `orch-agent-choice` | 95% / 90% | n/a | n/a | n/a | `incomplete_intersection` |
| `orch-clarify-A` | 90% / 80% | 2/3 (66.7%) | 1/3 (33.3%) | +33.33 | `comparable` |
| `orch-clarify-B` | 90% / 80% | 3/3 (100.0%) | 3/3 (100.0%) | +0.00 | `comparable` |
| `orch-clarify-C` | 90% / 80% | n/a | n/a | n/a | `incomplete_intersection` |
| `orch-no-delegation` | — | n/a | n/a | n/a | `incomplete_intersection` |
| `orch-not-in-scope` | 90% / 80% | 13/15 (86.7%) | 10/15 (66.7%) | +20.00 | `comparable` |

## Сводная таблица baseline (§8.1)

| Критерий | Qwen3.8-27B (`stackhand-qwen38-27b:q8`) | Qwen3.6-35B-A3B (qwen3.8 renderer) (`stackhand-qwen36-35b-a3b:q8-r38`) |
| --- | --- | --- |
| Статус серии и прогон | `e19-a10-qwen38-27b` · Каноническая совместимая | `e19-a10-qwen36-35b-a3b-r38` · Каноническая совместимая |
| Хэши 4 промптов ролей | curator:`718e267d`, inspector:`4ee64686`, local_agent:`78be1f2c`, orchestrator:`e47c4ff0` | curator:`718e267d`, inspector:`4ee64686`, local_agent:`78be1f2c`, orchestrator:`e47c4ff0` |
| I-5 совместимость и VRAM @ 64k | нет отчёта I-5 | нет отчёта I-5 |
| Метрика `cur-conflict` (цель §3.1 ≥ 90%) | 67.9% (19/28) | 78.6% (11/14) |
| Метрика `e2e` (цель §3.1 ≥ 90%) | 17.2% (10/58) | 10.8% (4/37) |
| Метрика `e2e-expected-state` | н/д (46/59; incomplete_units (58/59 evaluated): default:runtime_exception:TimeoutError:) | 67.6% (25/37) |
| Метрика `insp-clarify` (цель §3.1 ≥ 90%) | 50.0% (7/14) | 42.9% (3/7) |
| Метрика `insp-fields` | 0.0% (0/10) | 0.0% (0/5) |
| Метрика `judge-chain-t1-card` | 50.0% (1/2) | 50.0% (1/2) |
| Метрика `judge-chain-t2-card` | 100.0% (1/1) | 0.0% (0/1) |
| Метрика `judge-chain-t2-deny` | 100.0% (1/1) | 0.0% (0/1) |
| Метрика `judge-chain-t3-card` | 100.0% (1/1) | н/д |
| Метрика `judge-cur-question` | 0.0% (0/10) | 0.0% (0/6) |
| Метрика `judge-final-card` | 16.7% (1/6) | 20.0% (1/5) |
| Метрика `judge-final-deny` | 0.0% (0/1) | 0.0% (0/1) |
| Метрика `judge-final-refusal` | 66.7% (4/6) | 66.7% (2/3) |
| Метрика `judge-insp-question` | 0.0% (0/6) | 0.0% (0/3) |
| Метрика `judge-local-answer` (цель §3.1 ≥ 95%) | 19.2% (5/26) | 15.4% (2/13) |
| Метрика `judge-local-error` | 7.1% (1/14) | 14.3% (1/7) |
| Метрика `judge-orch-arch` | 22.2% (2/9) | 20.0% (1/5) |
| Метрика `judge-orch-question` | 54.2% (13/24) | 30.0% (3/10) |
| Метрика `judge-orch-report` | 8.3% (5/60) | 6.1% (2/33) |
| Метрика `judge-orch-report:t2` | н/д | 0.0% (0/1) |
| Метрика `judge-orch-task` | 10.7% (3/28) | 7.1% (1/14) |
| Метрика `local-handle-args` | 92.3% (24/26) | 92.3% (12/13) |
| Метрика `local-handle-choice` (цель §3.1 ≥ 90%) | 100.0% (26/26) | 100.0% (13/13) |
| Метрика `local-no-template` (цель §3.1 ≥ 90%) | 100.0% (4/4) | 50.0% (1/2) |
| Метрика `local-wrong-addressee` (цель §3.1 ≥ 90%) | 100.0% (2/2) | 100.0% (1/1) |
| Метрика `orch-agent-choice` (цель §3.1 ≥ 95%) | 73.3% (22/30) | 86.7% (13/15) |
| Метрика `orch-clarify-A` (цель §3.1 ≥ 90%) | 66.7% (4/6) | 33.3% (1/3) |
| Метрика `orch-clarify-B` (цель §3.1 ≥ 90%) | 83.3% (5/6) | 100.0% (3/3) |
| Метрика `orch-clarify-C` (цель §3.1 ≥ 90%) | н/д (2/6; incomplete_units (2/6 evaluated): default:missing_prior_infra_link) | н/д (0/3; incomplete_units (1/3 evaluated): default:missing_prior_infra_link) |
| Метрика `orch-no-delegation` | 88.2% (30/34) | 94.1% (16/17) |
| Метрика `orch-not-in-scope` (цель §3.1 ≥ 90%) | 86.7% (26/30) | 66.7% (10/15) |
| Формат `fmt-json` (цель ≥ 99%) | н/д (incomplete_scope_format_coverage (confirmed 1382/1477, evaluated 1477): runtime_exception:TimeoutError:) | 94.1% (937/996) |
| Формат `fmt-schema` (цель ≥ 99%) | н/д (incomplete_scope_format_coverage (confirmed 1379/1477, evaluated 1477): runtime_exception:TimeoutError:) | 93.4% (930/996) |
| Валидность вызовов тулз (цель ≥ 99%) | н/д (incomplete_scope_format_coverage (confirmed 1379/1477, evaluated 1477): runtime_exception:TimeoutError:) | 93.4% (930/996) |
| Системные тесты (отдельно от долей) | прошло 0/0, упало 0, не завершено 0 | прошло 0/0, упало 0, не завершено 0 |
| Задержка попыток модели (`elapsed_ns`, таймаут 120 с) | P50=15.50 с / P95=69.51 с (n=1481) | P50=4.48 с / P95=17.78 с (n=996) |
| Минимальный путь (4 вызова, цель §3.2 P95 ≤ 120 с) | P50=106.56 с / P95=203.64 с (n=13) | P50=61.60 с / P95=71.77 с (n=4) |
| Типичный путь (5–7 вызовов, отдельно) | P50=169.34 с / P95=289.29 с (n=12) | P50=65.74 с / P95=109.15 с (n=9) |
| Сессии (открытие → закрытие) и ожидание пользователя | P50=449.34 с / P95=515.89 с (n=14, пропусков=83); ожидание пользователя: P50=0.01 с / P95=0.03 с (n=20) | P50=201.69 с / P95=216.45 с (n=11, пропусков=55); ожидание пользователя: P50=0.01 с / P95=0.02 с (n=17) |
| Занятость GPU и стоимость (инв. 6, RD-003) | GPU-время: н/д (известно 30095.83 с, охват 1479/1481; причина: missing_measured_gpu_time); engine_compute≈29398.48 с (охват 1477/1481) | GPU-время: 5173.80 с (1.4372 ч, источник=nvidia_smi_l40_100ms); стоимость: 0.7186 USD (тариф 0.50 USD/ч, RD-003 (L40 48 GiB)); engine_compute=5192.38 с (охват 996/996, не замена GPU-занятости) |


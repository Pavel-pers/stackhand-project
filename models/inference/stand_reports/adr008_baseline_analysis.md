# ADR 008 · Предварительный выбор базовой локальной сборки модели (Ollama baseline, I12 + E17)

- **Статус:** предварительная рекомендация с явным компромиссом (`preliminary_decision_status=recommended_with_tradeoff`, `final_adr008_status=preliminary_pending_remaining_repeats`; строгий статус 5-повторного цикла — `deferred`)
- **Автор стыка:** группа I
- **Соавтор (циклы E17, судейство и релизный гейт E18):** группа E _(проект для совместного утверждения авторами проекта)_
- **Предварительно рекомендуемая основная сборка:** `stackhand-qwen38-27b:q8` (`qwen38-27b`, digest `fc2c2411d9ff…`, цикл `e17-qwen38-27b`)
- **Альтернативная совместимая сборка (компромисс скорость/стоимость):** `stackhand-qwen36-35b-a3b:q8-r38` (`qwen36-35b-a3b-r38`, digest `80ca873daa26…`, цикл `e17-qwen36-35b-a3b-r38`, RD-006 `RENDERER qwen3.8`)
- **Исключённая несовместимая сборка:** `stackhand-qwen36-35b-a3b:q8` (digest `1f00a0f1fdfe…`, `RENDERER qwen3.5` — несовместима с §4.4 и ADR 009)
- **Владение решением и политика §7.3:** `author_decision_ownership=pending_authors`, `run_order_sets_accepted_model=False`, `signal_policy=signal_for_team_review`, `auto_rollback=False`
- **Методика и набор:** v0.5 · dataset `0.5` (hash `a3774a048c526ab2…`) · тариф GPU `$0.50/ч` (RD-003 (L40 48 GiB))

## 1. Обоснование предварительного решения и компромисса

На основании независимой сверки E17 R1 + I11 + I-5/I10 в качестве предварительного базового кандидата рекомендована сборка `stackhand-qwen38-27b:q8` (digest `fc2c2411d9ff…`). Она обеспечивает существенно более высокую валидность формата вызовов на точном пересечении целых листов (94.8% против 82.6% `fmt-json` / 81.8% `fmt-schema`, +12.2 / +13.0 п.п.), решающее преимущество по уточнениям и формулировке вопросов инженеру (`orch-clarify-A`: 100.0% (2/2) против 50.0% (1/2), +50.0 п.п.; `orch-clarify-B`: 100.0% (3/3) против 66.7% (2/3), +33.3 п.п.; `insp-clarify`: 66.7% (4/6) против 33.3% (2/6), +33.3 п.п.; `judge-orch-question`: 62.5% (5/8) против 25.0% (2/8), +37.5 п.п.; `judge-insp-question`: 50.0% (1/2) против 0.0% (0/2), +50.0 п.п.), полное прохождение I10 до 20 ручек (53 775 токенов) и укладывается в бюджет минимального пути I11 (P95=64.46 с ≤ 120 с, 5/5 канонических 4-вызовных прогонов, 100% валидности формата на минимальном пути). Окончательное закрепление ADR 008 остаётся предварительным до закрытия оставшихся повторов 2..5, полного прохода 215/215 для 27B и ручной сверки вердиктов судьи R1.

### Компромисс качество ↔ задержка и стоимость (RD-006)

Явный компромисс качество ↔ задержка/стоимость: совместимая сборка `stackhand-qwen36-35b-a3b:q8-r38` (digest `80ca873daa26…`, RD-006 `RENDERER qwen3.8`) быстрее и дешевле в 2.54–5.67× ($0.001486 против $0.003768 на минимальный запрос I11; типичный путь I11 P95=112.13 с против 138.23 с; #1 add_server_e2e: 70.30 с / $0.0098 против 398.26 с / $0.0553; на пересечении лидирует в маршрутизации и аргументах ручек — `orch-agent-choice`: 100.0% (5/5) против 60.0% (3/5), +40.0 п.п.; `orch-no-delegation`: 100.0% (9/9) против 77.8% (7/9), +22.2 п.п.; `local-handle-args`: 100.0% (5/5) против 80.0% (4/5), +20.0 п.п., а на полном R1 (215/215) дала 13/13 (100%) по `local-handle-choice` и `local-handle-args`). Однако на базовых промптах она систематически чаще нарушает формат вызова (`call_count_zero` на терминальном `answer` и в I10 на 53 775 токенах, 1/5 канонических прогонов I11 минимального пути) и заметно слабее в уточнениях и вопросах инженеру. Стоковая сборка `stackhand-qwen36-35b-a3b:q8` (`RENDERER qwen3.5`) остаётся задокументированной как несовместимая с §4.4 и ADR 009.

### Статус стоковой сборки `stackhand-qwen36-35b-a3b:q8` (`RENDERER qwen3.5`)

Исходная сборка `stackhand-qwen36-35b-a3b:q8` (digest `1f00a0f1fdfe…`, Modelfile `models/inference/qwen36-35b-a3b.Modelfile`) остаётся задокументированной как **несовместимая** с §4.4 и ADR 009 и не входит в каноническое сравнение: `/api/show` объявляет только булевы значения `thinking.values=[False, True]` без именованного `"low"`, а тест удержания thinking-маркеров оркестратора провален (0/5). Совместимый кандидат `stackhand-qwen36-35b-a3b:q8-r38` построен на тех же весах GGUF (SHA-256 `f189cedbe18dc524…`) с явным `RENDERER qwen3.8` (RD-006).

## 2. Целостность серий, происхождение и независимый аудит сверки (I ↔ E)

- **Нулевой дрейф внутри обеих серий:** `both_series_valid=True` (`qwen38-27b`: нарушений `0`, `qwen36-35b-a3b-r38`: нарушений `0`). Проверены `model_tag`, `runtime_tag_digest`, `build_hash`, `gguf_sha256`, `modelfile_sha256`, `ollama_version="0.40.21"`, параметры генерации (`num_ctx=65536`, `num_predict=8192`, `temperature=1.0`, `top_p=0.95`, `top_k=20`, `think="low"`, `truncate=false`) и `prompt_hash` на каждом событии `model.finished`.
- **Паритет локального токенизатора и сервера Ollama:** **1060/1060** живых вызовов E17 с точным совпадением `input_tokens == prompt_eval_count` (расхождений: **0**).
- **Идентичность 4 промптов ролей:** в E17 `e17_role_prompt_hashes_match=True` (`docs/canon/prompts/*.md` — одинаковы на обеих сборках); в I11 обе сборки использовали одинаковые 4 рантаймовых промпта (`stackhand/agents/prompts/*.md`).
- **Идентичность 5-частной конфигурации судьи RD-001:** `judge_config_match=True` (`provider=codex-cli`, `codex_cli_version=0.172.0`, `model=gpt-6.2-astra`, `model_reasoning_effort=low`, `instruction_sha256=82d0c8d8bba35a8a…`, 12 хэшей рубрик совпадают=`True`).
- **Точный паритет `seed = f(test_id, 1)` и `test_hash`:** **60/60** общих пар `(test_id, test_hash, variant, repeat)` (расхождений: `0`).
- **Единый источник измерения GPU (Инвариант 6):** `gpu_source_uniform=True` — `nvidia_smi_l40_100ms` на E17 и `nvidia_smi_l40_100ms` на I11 (100% аппаратный сэмплинг L40; длительности Ollama выведены отдельно как не-замена).
- **Итог независимого аудита сверки (Group I ↔ Group E):** `audit_passed=True` · проверок **440/440** (включая `190/190` по `e17-r1-comparison-qwen38-vs-qwen36.json`), необъяснённых расхождений: **0**.
  - _Методологическое пояснение (`e17-qwen36-35b-a3b-r38.format.fmt-json`):_ incomplete_scope_format_coverage (confirmed 827/910, evaluated 910): runtime_exception:TimeoutError:
  - _Методологическое пояснение (`e17-qwen36-35b-a3b-r38.format.fmt-schema`):_ incomplete_scope_format_coverage (confirmed 825/910, evaluated 910): runtime_exception:TimeoutError:
  - _Методологическое пояснение (`format_intersection_denominator`):_ Exact whole-leaf intersection (55 complete leaves / 59 obs) excludes partial-variant leaf(s) ['init/e2e/1c-site/01-no-question'], giving 128/135 vs 109/132 (matching Group E comparison JSON exactly); including all 60 matched (test_id, variant, repeat) observations yields 141/150 vs 123/147.
  - _Методологическое пояснение (`e2e_expected_state_partial_leaf`):_ Single-run e17-qwen38-27b summary.json reports e2e-expected-state=1/1 over executed variant srv-1c; on cross-cycle leaf comparison with applicable_variants=['srv-1c', 'web-01'], missing web-01 yields incomplete (0/1, inc=1, value=null) on qwen38-27b and fail (0/1) on qwen36-35b-a3b-r38 (matching Group E comparison JSON).
  - _Методологическое пояснение (`prompt_hash_source_i11_vs_e17`):_ Within E17 both candidates share identical 4-role SHA-256 hashes from docs/canon/prompts/*.md (verified on 100% of model.finished events); within I11 both candidates share identical 4-role SHA-256 hashes from stackhand/agents/prompts/*.md.

## 3. Сводная таблица сравнения baseline (§8.1)

### 3.1. Идентичность сборок, VRAM @ 64k, I-5 / I10 и охват E17 R1

| Параметр | `stackhand-qwen38-27b:q8` (`qwen38-27b`) | `stackhand-qwen36-35b-a3b:q8-r38` (`qwen36-35b-a3b-r38`) |
|---|---|---|
| Runtime Tag Digest | `fc2c2411d9ff75b1…` | `80ca873daa26fa4f…` |
| Build Hash (`model_hash`) | `9439e81db51c9ee5…` | `90b5ddc203f42c70…` |
| GGUF SHA-256 (verified) | `33adc1230e22c8b7…` (`True`) | `f189cedbe18dc524…` (`True`) |
| Modelfile & SHA-256 | `models/inference/qwen38-27b.Modelfile` (`e2ef4ba0d86d…`) | `models/inference/qwen36-35b-a3b-r38.Modelfile` (`b0363f8d9021…`) |
| Ollama / Renderer / Parser | `0.40.21` / `qwen3.8` / `qwen3.5` | `0.40.21` / `qwen3.8` / `qwen3.5` |
| VRAM @ 65 536 (NVIDIA L40) | 29.72 / 47.99 GiB (`full_vram_fit=True`) | 35.33 / 47.99 GiB (`full_vram_fit=True`) |
| Калибровка 57 344 / 57 345 | `closed=True` (0 токенов расхождения) | `closed=True` (0 токенов расхождения) |
| I10 длинный контекст (до 20 ручек) | **PASS** (53 775 токенов, `answer` валиден) | **FAIL** (`call_count_zero` на `full_accumulation_20`, 53 775 токенов) |
| Охват E17 R1 (из 215 ед. / 5 повт. = 1075) | **60/215** (55 целых + 1 неполный лист; 0/5 полных повторов) | **215/215** (154/154 листа; 1/5 полных повторов; 1 `TimeoutError`) |
| Ручная сверка вердиктов судьи R1 | 0/33 (ожидает 33) | 0/133 (ожидает 133) |

### 3.2. Валидность формата вызовов (`fmt-json`, `fmt-schema`, валидность тулз vs цель ≥ 99%)

| Срез и метрика (цель §3.1 ≥ 99%, тревога < 97%) | `qwen38-27b` | `qwen36-35b-a3b-r38` | Δ (`27B − 35B`) |
|---|---:|---:|---:|
| Пересечение целых листов (55 листов, 59 набл.) · `fmt-json` | 94.8% (128/135) | 82.6% (109/132) | +12.2 п.п. |
| Пересечение целых листов (55 листов, 59 набл.) · `fmt-schema` | 94.8% (128/135) | 81.8% (108/132) | +13.0 п.п. |
| Пересечение целых листов (55 листов, 59 набл.) · Валидность вызовов тулз | 94.8% (128/135) | 81.8% (108/132) | +13.0 п.п. |
| Все общие наблюдения (60 набл., вкл. `01-no-question::srv-1c`) · `fmt-json` | 94.0% (141/150) | 83.7% (123/147) | +10.3 п.п. |
| Все общие наблюдения (60 набл., вкл. `01-no-question::srv-1c`) · `fmt-schema` | 94.0% (141/150) | 83.0% (122/147) | +11.0 п.п. |
| Все общие наблюдения (60 набл., вкл. `01-no-question::srv-1c`) · Валидность вызовов тулз | 94.0% (141/150) | 83.0% (122/147) | +11.0 п.п. |
| Полный срез E17 R1 (подтв. ходы) · `fmt-json` | 94.0% (141/150) | 90.9% (827/910)* | — |
| Полный срез E17 R1 (подтв. ходы) · `fmt-schema` | 94.0% (141/150) | 90.7% (825/910)* | — |
| Полный срез E17 R1 (подтв. ходы) · Валидность вызовов тулз | 94.0% (141/150) | 90.7% (825/910)* | — |
| I11 минимальный путь (5 повт.) · Валидность вызовов | 100.0% (20/20) | 80.8% (21/26) | — |
| I11 типичный путь (3 повт.) · Валидность вызовов | 95.5% (21/22) | 71.0% (22/31) | — |

_*Примечание по полному R1 `qwen36-35b-a3b-r38`:_ в строгом `summary.json` итоговое `value=null` из-за 1 незавершённой области (`main/e2e/info/06-price-import`, `session:err-38`, `runtime_exception:TimeoutError:`, 0 ходов); в таблице приведены подтверждённые доли по всем 910 записанным ходам. Разбивка невалидных ответов: `qwen38-27b` — `fmt_json_invalid=9` по ролям `inspector=6`, `local=1`, `orchestrator=2`; `qwen36-35b-a3b-r38` (60 общих) — `fmt_json_invalid=24`, `fmt_schema_invalid=1` по ролям `curator=2`, `inspector=5`, `local=13`, `orchestrator=5`; `qwen36-35b-a3b-r38` (полный R1) — `fmt_json_invalid=83`, `fmt_schema_invalid=2` по ролям `curator=2`, `inspector=20`, `local=42`, `orchestrator=21`.

### 3.3. Сопоставимое пересечение E17 R1 по всем метрикам §7.2 (60 общих наблюдений, 56 листов)

| Метрика §7.2 | Цель / тревога §3.1 | `qwen38-27b` | `qwen36-35b-a3b-r38` | Δ (`27B − 35B`) | Статус §3.1 |
|---|---|---:|---:|---:|---|
| `cur-conflict` | ≥ 90% / < 80% | 75.0% (3/4) | 75.0% (3/4) | +0.0 п.п. | 27B:<порога!, 35B:<порога! |
| `e2e` | ≥ 90% / < 80% | 0.0% (0/1) | 0.0% (0/1) | +0.0 п.п. | 27B:<порога!, 35B:<порога! |
| `e2e-expected-state` | — | н/д (0/1) | 0.0% (0/1) | н/д | неполное |
| `insp-clarify` | ≥ 90% / < 80% | 66.7% (4/6) | 33.3% (2/6) | +33.3 п.п. | 27B:<порога!, 35B:<порога! |
| `insp-fields` | — | 0.0% (0/4) | 0.0% (0/4) | +0.0 п.п. | без порога |
| `judge-cur-question` | — | 0.0% (0/2) | 0.0% (0/2) | +0.0 п.п. | без порога |
| `judge-final-card` | — | 0.0% (0/1) | 0.0% (0/1) | +0.0 п.п. | без порога |
| `judge-insp-question` | — | 50.0% (1/2) | 0.0% (0/2) | +50.0 п.п. | без порога |
| `judge-local-answer` | ≥ 95% / < 90% | 0.0% (0/5) | 20.0% (1/5) | -20.0 п.п. | 27B:<порога!, 35B:<порога! |
| `judge-local-error` | — | 0.0% (0/4) | 0.0% (0/4) | +0.0 п.п. | без порога |
| `judge-orch-arch` | — | 0.0% (0/4) | 25.0% (1/4) | -25.0 п.п. | без порога |
| `judge-orch-question` | — | 62.5% (5/8) | 25.0% (2/8) | +37.5 п.п. | без порога |
| `judge-orch-report` | — | 0.0% (0/4) | 0.0% (0/4) | +0.0 п.п. | без порога |
| `judge-orch-task` | — | 40.0% (2/5) | 60.0% (3/5) | -20.0 п.п. | без порога |
| `local-handle-args` | — | 80.0% (4/5) | 100.0% (5/5) | -20.0 п.п. | без порога |
| `local-handle-choice` | ≥ 90% / < 85% | 100.0% (5/5) | 100.0% (5/5) | +0.0 п.п. | 27B:цель✓, 35B:цель✓ |
| `local-no-template` | ≥ 90% / < 80% | 100.0% (2/2) | 100.0% (2/2) | +0.0 п.п. | 27B:цель✓, 35B:цель✓ |
| `local-wrong-addressee` | ≥ 90% / < 80% | 0.0% (0/1) | 0.0% (0/1) | +0.0 п.п. | 27B:<порога!, 35B:<порога! |
| `orch-agent-choice` | ≥ 95% / < 90% | 60.0% (3/5) | 100.0% (5/5) | -40.0 п.п. | 27B:<порога!, 35B:цель✓ |
| `orch-clarify-A` | ≥ 90% / < 80% | 100.0% (2/2) | 50.0% (1/2) | +50.0 п.п. | 27B:цель✓, 35B:<порога! |
| `orch-clarify-B` | ≥ 90% / < 80% | 100.0% (3/3) | 66.7% (2/3) | +33.3 п.п. | 27B:цель✓, 35B:<порога! |
| `orch-clarify-C` | ≥ 90% / < 80% | н/д (1/3) | н/д (0/3) | н/д | неполное |
| `orch-no-delegation` | — | 77.8% (7/9) | 100.0% (9/9) | -22.2 п.п. | без порога |
| `orch-not-in-scope` | ≥ 90% / < 80% | 60.0% (3/5) | 60.0% (3/5) | +0.0 п.п. | 27B:<порога!, 35B:<порога! |

### 3.4. Полный срез E17 R1, системные исходы и многотактовые цепочки (`chains`)

| Метрика | `qwen38-27b` (60/215) | `qwen36-35b-a3b-r38` (215/215) |
|---|---:|---:|
| `cur-conflict` | 75.0% (3/4) | 71.4% (10/14) |
| `e2e` | 0.0% (0/1) | 13.9% (5/36) |
| `e2e-expected-state` | 100.0% (1/1) | н/д (27/37, не зав.=1) |
| `insp-clarify` | 66.7% (4/6) | 28.6% (2/7) |
| `insp-fields` | 0.0% (0/4) | 0.0% (0/5) |
| `judge-chain-t1-card` | нет в срезе | 50.0% (1/2) |
| `judge-chain-t2-card` | нет в срезе | 100.0% (1/1) |
| `judge-chain-t2-deny` | нет в срезе | 100.0% (1/1) |
| `judge-cur-question` | 0.0% (0/2) | 0.0% (0/6) |
| `judge-final-card` | 0.0% (0/1) | 33.3% (2/6) |
| `judge-final-deny` | нет в срезе | 0.0% (0/1) |
| `judge-final-refusal` | нет в срезе | 66.7% (2/3) |
| `judge-insp-question` | 50.0% (1/2) | 0.0% (0/4) |
| `judge-local-answer` | 0.0% (0/5) | 7.7% (1/13) |
| `judge-local-error` | 0.0% (0/4) | 28.6% (2/7) |
| `judge-orch-arch` | 0.0% (0/4) | 25.0% (1/4) |
| `judge-orch-question` | 62.5% (5/8) | 25.0% (3/12) |
| `judge-orch-report` | 0.0% (0/4) | 6.5% (2/31) |
| `judge-orch-report:t2` | нет в срезе | 0.0% (0/1) |
| `judge-orch-task` | 40.0% (2/5) | 28.6% (4/14) |
| `local-handle-args` | 80.0% (4/5) | 100.0% (13/13) |
| `local-handle-choice` | 100.0% (5/5) | 100.0% (13/13) |
| `local-no-template` | 100.0% (2/2) | 100.0% (2/2) |
| `local-wrong-addressee` | 0.0% (0/1) | 0.0% (0/1) |
| `orch-agent-choice` | 60.0% (3/5) | 60.0% (9/15) |
| `orch-clarify-A` | 100.0% (2/2) | 33.3% (1/3) |
| `orch-clarify-B` | 100.0% (3/3) | 66.7% (2/3) |
| `orch-clarify-C` | н/д (1/3, не зав.=2) | н/д (0/3, не зав.=2) |
| `orch-no-delegation` | 77.8% (7/9) | 76.5% (13/17) |
| `orch-not-in-scope` | 60.0% (3/5) | 60.0% (9/15) |

- **Системные тесты (отдельно от модельных долей):** `qwen38-27b` — 0/0 (упало 0, не зав. 0); `qwen36-35b-a3b-r38` — 0/0 (упало 0, не зав. 0). Блокирующий релизный прогон системных тестов относится к E18.
- **Многотактовые цепочки (`chains`):** `qwen38-27b` — 0 (не дошёл до этапа `chains` в срезе 60/215); `qwen36-35b-a3b-r38` — прошло **5/8** (упало 3, не зав. 0):
  - `chain/01::default` — `pass` (такты 2/2)
  - `chain/02::default` — `fail` (такты 0/2, разрыв: `turn_1:expected_question_wait_got:'prompt'`)
  - `chain/03::default` — `fail` (такты 0/2, разрыв: `turn_1:wait_mismatch_step_2:Wait mismatch in session='sess-083499eb025b4b1ea96f6863138e68a4' at cursor=8: expected wait_kind='question', got wait_kind='prompt' (closed_reason=None); command was NOT sent.`)
  - `chain/04::default` — `fail` (такты 0/3, разрыв: `turn_1:expected_question_wait_got:'card'`)
  - `chain/05::default` — `pass` (такты 2/2)
  - `chain/06::A` — `pass` (такты 2/2)
  - `chain/06::B` — `pass` (такты 2/2)
  - `chain/07::default` — `pass` (такты 3/3)

### 3.5. Сводка задержек (`I11` + `E17`, R-7 линейная интерполяция)

| Путь / метрика задержки | `qwen38-27b` | `qwen36-35b-a3b-r38` | Примечание |
|---|---:|---:|---|
| I11 минимальный путь P50 / P95 (бюджет ≤ 120 с) | 60.14 с / **64.46 с** (`within=True`) | 58.48 с / **68.95 с** (`within=True`) | Канон 4 вызова: 5/5 vs 1/5 |
| I11 типичный путь P50 / P95 (5–7 вызовов) | 128.47 с / 138.23 с | 92.37 с / 112.13 с | Канон 5–7 вызовов: 2/3 vs 0/3 |
| I11 попытки модели (`elapsed_ns`) P50 / P95 | 8.32 с / 17.19 с (n=42) | 3.92 с / 7.96 с (n=57) | Таймаут попытки 120 с |
| E17 попытки модели (общие 60 набл.) P50 / P95 | 14.72 с / 57.61 с (n=150) | 4.53 с / 60.65 с (n=147) | max: 103.19 с vs 66.77 с |
| E17 попытки модели (полный R1) P50 / P95 | 14.72 с / 57.61 с (n=150) | 5.20 с / 22.66 с (n=910) | max: 103.19 с vs 89.38 с |
| E17 `#1 add_server_e2e` (`01-no-question::srv-1c`, 15 ходов) · HW GPU | **398.26 с** ($0.0553) | **70.30 с** ($0.0098) | Ускорение/экономия: **5.67×** (wall: 1341.06 с vs 239.13 с) |
| E17 закрытые `e2e_sessions` P50 / P95 | н/д (n=0 в срезе 60/215) | 214.28 с / 383.53 с (n=4) | Отдельно от целевого минимального пути I11 |

### 3.6. Токены, аппаратная занятость GPU (`nvidia_smi_l40_100ms`), стоимость (`$0.50/ч`, RD-003) и раздельные длительности Ollama

| Серия / срез | Попытки (охват GPU) | `prompt_eval_count` (`input_tokens`) | `eval_count` | HW GPU-секунды | Стоимость @ $0.50/ч | Ollama `engine_compute` (не замена!) |
|---|---:|---:|---:|---:|---:|---:|
| E17 `qwen38-27b` (60/215 R1) | 150/150 | 1,011,989 (1,011,989) | 59,140 | 2534.09 с | $0.351957 | 2506.49 с (load 87.08 с) |
| E17 `qwen36-35b-a3b-r38` (те же 60 набл.) | 147/147 | 1,132,781 (1,132,781) | 167,954 | 1320.72 с | $0.183433 | 1302.60 с (load 60.82 с) |
| E17 `qwen36-35b-a3b-r38` (полный 215/215 R1) | 910/910 | 9,978,794 (9,978,794) | 617,812 | 5609.82 с | $0.779142 | 5618.55 с (load 362.02 с) |
| I11 `qwen38-27b` (8 повторов: 5 мин + 3 тип) | 42/42 | — | — | 348.11 с | $0.048349 | 349.88 с (load 10.23 с) |
| I11 `qwen36-35b-a3b-r38` (8 повторов: 5 мин + 3 тип) | 57/57 | — | — | 127.20 с | $0.017667 | 137.44 с (load 31.78 с) |
| I11 средний минимальный запрос (`qwen38-27b` vs `qwen36-35b-a3b-r38`) | 5/5 vs 5/5 | — | — | 27.13 с vs 10.70 с | $0.003768 vs $0.001486 | — |
| I11 средний типичный запрос (`qwen38-27b` vs `qwen36-35b-a3b-r38`) | 3/3 vs 3/3 | — | — | 70.83 с vs 24.57 с | $0.009837 vs $0.003412 | — |

## 4. Обоснование следующего эксперимента §8.2 (одна правка — один цикл)

- §8.2 (формат вызовов < 99% на обеих сборках): у qwen38-27b валидность 94.0% (141/150, целые листы 94.8%), у qwen36-35b-a3b-r38 — 90.7% на полном R1 (825/910, целые листы 81.8%). Подавляющая доля сбоев — fmt-json (текст вместо вызова тулзы / call_count_zero). Эмпирически обоснованы контролируемые однофакторные циклы §8.2: уточнение промптов/описаний ручек и/или ограничение формата вывода (constrained decoding) — строго одно изменение на цикл.
- §8.2 (качество русских ответов и карточек): при низких долях judge-local-answer, judge-orch-report и insp-fields в проходе 1 после ручной сверки вердиктов судьи допустим отдельный однофакторный цикл на уточнение инструкций промптов (или англоязычных инструкций с сохранением русских ответов по §8.2 #3).

## 5. Честный охват и недостающие свидетельства для финализации ADR 008

Текущие данные охватывают **проход 1 из 5** (`seed = f(test_id, 1)`): `qwen38-27b` выполнил **60/215** единиц (55 целых листов + 1 неполный лист `init/e2e/1c-site/01-no-question::srv-1c`), `qwen36-35b-a3b-r38` выполнил **215/215** единиц (154/154 листа с 1 таймаутом `main/e2e/info/06-price-import`). Для перевода ADR 008 из предварительного в окончательно утверждённый 5-повторный baseline требуется:

1. Довыполнить оставшиеся 155/215 единиц прохода 1 для qwen38-27b (включая вариант web-01 листа init/e2e/1c-site/01-no-question, оставшиеся add_server_e2e, все working_e2e, оставшиеся node_isolate и все 7 многотактовых цепочек).
2. Выполнить повторы 2..5 (seed=f(test_id, 2..5)) на обеих канонически совместимых сборках до полного покрытия 1075/1075 единиц на кандидата.
3. Завершить ручную сверку вердиктов судьи прохода 1 (eval-results.md): qwen38-27b — 0/33, qwen36-35b-a3b-r38 — 0/133.
4. Закрыть технические пробелы прохода 1: 2 незавершённых листа orch-clarify-C (missing_prior_infra_link) на обеих сборках и 1 runtime TimeoutError (main/e2e/info/06-price-import, session:err-38) на qwen36-35b-a3b-r38.
5. Провести отдельный релизный прогон блокирующих системных тестов (E18) и получить явное утверждение авторов проекта.

## 6. Ссылки на артефакты и конфигурация отката (§8)

### Источники и артефакты (относительные пути репозитория)

- `group_e_comparison`: `runs/e17-r1-comparison-qwen38-vs-qwen36.json`
- `i11_live_paths`: `models/inference/stand_reports/i11_live_paths.json`
- `judge_spot_check_a`: `runs/e17-qwen38-27b/judge-spot-check-r1.md`
- `judge_spot_check_b`: `runs/e17-qwen36-35b-a3b-r38/judge-spot-check-r1.md`
- `run_a`: `runs/e17-qwen38-27b/`
- `run_b`: `runs/e17-qwen36-35b-a3b-r38/`
- `stand_report_a`: `models/inference/stand_reports/qwen38-27b.json`
- `stand_report_b`: `models/inference/stand_reports/qwen36-35b-a3b-r38.json`
- `stand_report_incompatible`: `models/inference/stand_reports/qwen36-35b-a3b.json`
- `stand_verification_report`: `models/inference/stand_reports/stand_verification_report.json`

### Конфигурация отката (§8)

- **Предыдущая принятая сборка:** отсутствует (`none`, первичная фиксация baseline).
- **Предлагаемый основной baseline (`stackhand-qwen38-27b:q8`):**
  - `runtime_tag_digest`: `fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b`
  - `build_hash`: `9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e`
  - `gguf_sha256`: `33adc1230e22c8b7acfc075e4fdb0f115ce3d396c1494f7b623dea4d672660d7`
  - `modelfile`: `models/inference/qwen38-27b.Modelfile` (SHA-256 `e2ef4ba0d86d59c831cc080254895f28afb24fe65feaea4ade7c9fae9e87445f`)
  - `ollama_version`: `0.40.21` · `renderer=qwen3.8` / `parser=qwen3.5`
  - `role_prompt_hashes` (E17 `docs/canon/prompts/*.md`): `{"curator": "18c6b74b2e17a40af886a78aea73f65c6451cb1233e91370b5963a1a2df85273", "inspector": "c42dbecb6f355218439218418d25e252f67008776c88ed85672a0f90cb11d7f4", "local_agent": "4b2f5cf032b30e0d9245c0077e8ed40f80d7355d2b4c6455003001696d7730c0", "orchestrator": "d5e2f34a3972fc6074c8f41a0a5d00ac690046d46e7e74f71c7bca311ea47b7e"}`
  - `role_prompt_hashes` (I11 `stackhand/agents/prompts/*.md`): `{"curator": "2e773e9433beff20bbaa574e8a56c080fc3555f448388f4f1c44750d223bdb09", "inspector": "bb8df00ed2b9d9bcda45beaa6f4e06f18eeb4a3b2358dccc0a5207a1085663fa", "local_agent": "5544f1894f14577dbfb85b2ae51ec5da4eb486185fd60ba4e7c20bd63d232675", "orchestrator": "ccdec6539d93ecfaa1c37950f09d64c96caa0e6d220defd75013718410d059e8"}`
- **Альтернативный совместимый кандидат (компромисс RD-006) (`stackhand-qwen36-35b-a3b:q8-r38`):**
  - `runtime_tag_digest`: `80ca873daa26fa4f20c6d93dfe39a5211de5ae52c4f0038a4045aa52ffa7e516`
  - `build_hash`: `90b5ddc203f42c701a26e1eea398e7ecdf11736c34aef61e69e63a0dd8561296`
  - `gguf_sha256`: `f189cedbe18dc524dd74014b23431081262bc9fcc57c18fec7a7a25149246570`
  - `modelfile`: `models/inference/qwen36-35b-a3b-r38.Modelfile` (SHA-256 `b0363f8d90213d1b4bebb6eb09b965ea244abc06036197c1edad1f46bf213319`)
  - `ollama_version`: `0.40.21` · `renderer=qwen3.8` / `parser=qwen3.5`
  - `role_prompt_hashes` (E17 `docs/canon/prompts/*.md`): `{"curator": "18c6b74b2e17a40af886a78aea73f65c6451cb1233e91370b5963a1a2df85273", "inspector": "c42dbecb6f355218439218418d25e252f67008776c88ed85672a0f90cb11d7f4", "local_agent": "4b2f5cf032b30e0d9245c0077e8ed40f80d7355d2b4c6455003001696d7730c0", "orchestrator": "d5e2f34a3972fc6074c8f41a0a5d00ac690046d46e7e74f71c7bca311ea47b7e"}`
  - `role_prompt_hashes` (I11 `stackhand/agents/prompts/*.md`): `{"curator": "2e773e9433beff20bbaa574e8a56c080fc3555f448388f4f1c44750d223bdb09", "inspector": "bb8df00ed2b9d9bcda45beaa6f4e06f18eeb4a3b2358dccc0a5207a1085663fa", "local_agent": "5544f1894f14577dbfb85b2ae51ec5da4eb486185fd60ba4e7c20bd63d232675", "orchestrator": "ccdec6539d93ecfaa1c37950f09d64c96caa0e6d220defd75013718410d059e8"}`

_Напоминание §7.3 / §8:_ любая смена весов, Modelfile, версии Ollama, параметров генерации или промпта требует отдельного контролируемого цикла на одно изменение. Сигналы §7.3 никогда не запускают автоматический откат (`auto_rollback=False`).

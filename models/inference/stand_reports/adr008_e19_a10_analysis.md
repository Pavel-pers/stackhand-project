# ADR 008 · Выбор базовой локальной сборки модели (Ollama baseline, I12 + E19-A10, схема 3/2/1 — 490 набл.)

- **Статус:** предварительная рекомендация с явным компромиссом (`preliminary_decision_status=recommended_with_tradeoff`, `final_adr008_status=closed_3_2_1_pending_author_signoff`; строгий статус 5-повторного цикла — `deferred`)
- **Автор стыка:** группа I
- **Соавтор (циклы E17, судейство и релизный гейт E18):** группа E _(проект для совместного утверждения авторами проекта)_
- **Предварительно рекомендуемая основная сборка:** `stackhand-qwen38-27b:q8` (`qwen38-27b`, digest `fc2c2411d9ff…`, цикл `e19-a10-qwen38-27b`)
- **Альтернативная совместимая сборка (компромисс скорость/стоимость):** `stackhand-qwen36-35b-a3b:q8-r38` (`qwen36-35b-a3b-r38`, digest `80ca873daa26…`, цикл `e19-a10-qwen36-35b-a3b-r38`, RD-006 `RENDERER qwen3.8`)
- **Исключённая несовместимая сборка:** `stackhand-qwen36-35b-a3b:q8` (digest `1f00a0f1fdfe…`, `RENDERER qwen3.5` — несовместима с §4.4 и ADR 009)
- **Владение решением и политика §7.3:** `author_decision_ownership=pending_authors`, `run_order_sets_accepted_model=False`, `signal_policy=signal_for_team_review`, `auto_rollback=False`
- **Методика и набор:** v0.5 · dataset `0.5` (hash `a3774a048c526ab2…`) · тариф GPU `$0.50/ч` (RD-003 (L40 48 GiB))

## 1. Обоснование предварительного решения и компромисса

На основании независимой сверки полного парного цикла E19-A10 R1 (215/215 на обоих кандидатах) + закрытого 3/2/1 цикла лидера `qwen38-27b` (490 наблюдений: R1 215 + R2 200 [199 план. + 1 доп.] + R3 75; `qwen36-35b-a3b-r38` — 215/215 R1 по решению пользователя не запускать R2/R3) + I11 + I-5/I10 в качестве рекомендуемой базовой сборки (с явным компромиссом скорость/стоимость) предлагается `stackhand-qwen38-27b:q8` (digest `fc2c2411d9ff…`). На полном парном R1 (215/215) она решающе выигрывает по качеству во всех четырёх группах метрик: RB 86/111 (77.5%) против 84/111 (75.7%), Judge 23/105 (21.9%) против 14/105 (13.3%, +8.6 п.п.), E2E 6/36 (16.7%) против 4/36 (11.1%) (+5.56 п.п.), и многотактовые цепочки 3/8 (37.5%) против 0/8 (0.0%), сохраняя лидерство по уточнениям и вопросам (`orch-not-in-scope`: 86.7% (13/15) против 66.7% (10/15), +20.0 п.п.; `orch-clarify-A`: 66.7% (2/3) против 33.3% (1/3), +33.3 п.п.; `judge-orch-question`: 70.0% (7/10) против 30.0% (3/10), +40.0 п.п.; `judge-local-answer`: 23.1% (3/13) против 15.4% (2/13), +7.7 п.п.) и полное прохождение I10 на 53 775 токенах. Цикл лидера полностью закрыт по утверждённой пользователем схеме **3/2/1** (489/489 плановых, 490 append-only, `pending_judge_units=0`): R2 — 200 ед. (199 плановых + 1 внеплановое append-only init/e2e/1c-site/02-confirm-record-probes[default]) [RB 85/111 (76.6%), Judge 22/102 (21.6%), E2E 7/29 (24.1%), цепочки 4/8]; R3 — 75/75 ед. [RB 14/23 (60.9%), Judge 13/50 (26.0%), E2E 3/28 (10.7%), цепочки 0/8]; суммарно цепочки 7/24 против 0/8 на `qwen36-35b-a3b-r38`. По валидности формата на A-10 промптах обе сборки близки (R1: 93.8% против 93.4% `fmt-schema`, весь R1+R2+R3 на 27B: 93.1%, оба < 99% цели §3.1). План 3/2/1 завершён полностью (`pending_judge_units=0`, стенды возвращены в чистый Stand I); окончательный выбор модели остаётся за авторами проекта (`author_decision_ownership=pending_authors`).

### Компромисс качество ↔ задержка и стоимость (RD-006)

Явный компромисс качество ↔ скорость/стоимость (RD-006): совместимая сборка `stackhand-qwen36-35b-a3b:q8-r38` (digest `80ca873daa26…`, `RENDERER qwen3.8`) примерно в **3.89×** быстрее и дешевле на полном проходе R1 (215/215) по измеренному аппаратному GPU-времени (`nvidia_smi_l40_100ms`): 5173.80 с (1.4372 ч, $0.718584, 996/996 полный охват) против 20150.82 с (5.5975 ч, $2.798725 известно по 986/988 попыткам — нижняя оценка; итог `None` по Инв. 6). На `#1 add_server_e2e` экономия составляет **5.16×** (62.81 с / $0.0087 против 323.89 с / $0.0450); на A-10 она лидирует в маршрутизации и конфликтах (`orch-agent-choice`: 86.7% (13/15) против 73.3% (11/15), +13.3 п.п.; `orch-no-delegation`: 94.1% (16/17) против 88.2% (15/17), +5.9 п.п.; `cur-conflict`: 78.6% (11/14) против 71.4% (10/14), +7.1 п.п.) и укладывается в минимальный путь `E19-A10` (P95=71.77 с ≤ 120 с против 202.40 с на 27B), однако на полном R1 уступает 27B по Judge (14/105 против 23/105), E2E (4/36 (11.1%) против 6/36 (16.7%)) и многотактовым цепочкам (0/8 против 3/8). Стоковая сборка `stackhand-qwen36-35b-a3b:q8` (`RENDERER qwen3.5`) остаётся исключённой как несовместимая с §4.4 и ADR 009.

### Статус стоковой сборки `stackhand-qwen36-35b-a3b:q8` (`RENDERER qwen3.5`)

Исходная сборка `stackhand-qwen36-35b-a3b:q8` (digest `1f00a0f1fdfe…`, Modelfile `models/inference/qwen36-35b-a3b.Modelfile`) остаётся задокументированной как **несовместимая** с §4.4 и ADR 009 и не входит в каноническое сравнение: `/api/show` объявляет только булевы значения `thinking.values=[False, True]` без именованного `"low"`, а тест удержания thinking-маркеров оркестратора провален (0/5). Совместимый кандидат `stackhand-qwen36-35b-a3b:q8-r38` построен на тех же весах GGUF (SHA-256 `f189cedbe18dc524…`) с явным `RENDERER qwen3.8` (RD-006).

## 2. Целостность серий, происхождение и независимый аудит сверки (I ↔ E)

- **Нулевой дрейф внутри обеих серий:** `both_series_valid=True` (`qwen38-27b`: нарушений `0`, `qwen36-35b-a3b-r38`: нарушений `0`). Проверены `model_tag`, `runtime_tag_digest`, `build_hash`, `gguf_sha256`, `modelfile_sha256`, `ollama_version="0.40.21"`, параметры генерации (`num_ctx=65536`, `num_predict=8192`, `temperature=1.0`, `top_p=0.95`, `top_k=20`, `think="low"`, `truncate=false`) и `prompt_hash` на каждом событии `model.finished`.
- **Паритет локального токенизатора и сервера Ollama:** **3216/3216** успешных (`ok`) живых вызовов E19-A10 (из **3220** физических отправок; 4 non-ok попыток без `prompt_eval_count`) с точным совпадением `input_tokens == prompt_eval_count` (расхождений: **0**).
- **Идентичность 4 промптов ролей:** в E19-A10 `e17_role_prompt_hashes_match=True` (`docs/canon/prompts/*.md` — одинаковы на обеих сборках); в I11 обе сборки использовали одинаковые 4 рантаймовых промпта (`stackhand/agents/prompts/*.md`).
- **Идентичность 5-частной конфигурации судьи RD-001:** `judge_config_match=True` (`provider=codex-cli`, `codex_cli_version=0.172.0`, `model=gpt-6.2-astra`, `model_reasoning_effort=low`, `instruction_sha256=82d0c8d8bba35a8a…`, 12 хэшей рубрик совпадают=`True`).
- **Точный паритет `seed = f(test_id, 1)` и `test_hash`:** **215/215** общих пар `(test_id, test_hash, variant, repeat)` (расхождений: `0`).
- **Единый источник измерения GPU (Инвариант 6):** `gpu_source_uniform=True` — `nvidia_smi_l40_100ms` на E19-A10 и `nvidia_smi_l40_100ms` на I11 (аппаратный сэмплинг L40; при неполном охвате итог `total_gpu_seconds=None`/`total_cost_usd=None`, длительности Ollama выведены отдельно как не-замена).
- **Итог независимого аудита сверки (Group I ↔ Group E):** `audit_passed=True` · проверок **739/739** (включая `401/401` по `adr008-evidence.json`, `56/56` по `kt4-budgets.json`), необъяснённых расхождений: **0**.
  - _Методологическое пояснение (`e19-a10-qwen38-27b.format.fmt-json`):_ incomplete_scope_format_coverage (confirmed 2070/2220, evaluated 2220): runtime_exception:TimeoutError:
  - _Методологическое пояснение (`e19-a10-qwen38-27b.format.fmt-schema`):_ incomplete_scope_format_coverage (confirmed 2066/2220, evaluated 2220): runtime_exception:TimeoutError:
  - _Методологическое пояснение (`adr008_evidence.leaf_vs_metric_applicable_variants`):_ Independent Group I audit verified zero arithmetic discrepancies in Group E's adr008-evidence.json, and identified a comparison-rule subtlety in Group E's results.py:_unit_outcome_and_meta: iterating over leaf-level applicable_variants instead of metric-applicable variants marks 1 fully-passed multi-variant leaf per metric as incomplete when another variant tests a different metric (16-two-servers-composition var B, 03-too-many-servers vars A/B, log-summary var error). True complete R1 paired fractions (matching both runs' summary.json): judge-local-answer: Group I complete paired R1=3/13 (23.1%) vs 2/13 (15.4%) vs adr008-evidence=2/13 vs 1/13 (incomplete=1); orch-agent-choice: Group I complete paired R1=11/15 (73.3%) vs 13/15 (86.7%) vs adr008-evidence=10/15 vs 12/15 (incomplete=1); orch-no-delegation: Group I complete paired R1=15/17 (88.2%) vs 16/17 (94.1%) vs adr008-evidence=14/17 vs 15/17 (incomplete=1).
  - _Методологическое пояснение (`adr008_evidence.chain_turn_metadata_and_variant_rubric`):_ On e19-a10-qwen38-27b chain observations record integer turn=[1,2,3] while e19-a10-qwen36-35b-a3b-r38 recorded turn=None (same test_hash, seed & rubric_hash), causing Group E's compare_cycles to exclude chain/02, chain/06 & chain/07 via chain_turn_order_mismatch, and on init/e2e/n-server-cafe/05-no-question A emitted judge-final-card on variants A+B while B emitted it on B only (triggering first-item rubric mismatch in Group E): judge-chain-t1-card: Group I paired R1=1/2 vs 1/2 vs adr008-evidence status=no_comparable_observations (n=0); judge-chain-t2-card: Group I paired R1=1/1 vs 0/1 vs adr008-evidence status=no_comparable_observations (n=0); judge-chain-t2-deny: Group I paired R1=1/1 vs 0/1 vs adr008-evidence status=no_comparable_observations (n=0); judge-final-card: Group I paired R1=1/5 vs 1/5 vs adr008-evidence status=comparable (n=4); judge-orch-question: Group I paired R1=7/10 vs 3/10 vs adr008-evidence status=comparable (n=9); judge-orch-report: Group I paired R1=2/29 vs 2/29 vs adr008-evidence status=comparable (n=28).
  - _Методологическое пояснение (`prompt_hash_source_i11_vs_e17`):_ Within E19-A10 both candidates share identical 4-role SHA-256 hashes from docs/canon/prompts/*.md (verified on 100% of model.finished events); within I11 both candidates share identical 4-role SHA-256 hashes from stackhand/agents/prompts/*.md.

## 3. Сводная таблица сравнения baseline (§8.1)

### 3.1. Идентичность сборок, VRAM @ 64k, I-5 / I10 и охват E19-A10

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
| Охват E19-A10 (схема 3/2/1: план **489/489**; `pending_judge_units=0`) | **490 append-only** (**489/489** план 3/2/1: R1 **215** + R2 **200** [199 план. + 1 внепл. `init/e2e/1c-site/02-confirm-record-probes[default]`] + R3 **75**) | **215/215** R1 (только R1 по явному решению пользователя не запускать R2/R3; 0 таймаутов) |
| Ручная сверка вердиктов судьи R1 | 0/135 (ожидает 135) | 0/129 (ожидает 129) |

### 3.2. Валидность формата вызовов (`fmt-json`, `fmt-schema`, валидность тулз vs цель ≥ 99%)

| Срез и метрика (цель §3.1 ≥ 99%, тревога < 97%) | `qwen38-27b` | `qwen36-35b-a3b-r38` | Δ (`27B − 35B`) |
|---|---:|---:|---:|
| Полный парный R1 (154 листов, 215 набл.) · `fmt-json` | 93.8% (924/985)* | 94.1% (937/996) | -0.3 п.п. |
| Полный парный R1 (154 листов, 215 набл.) · `fmt-schema` | 93.8% (924/985)* | 93.4% (930/996) | +0.4 п.п. |
| Полный парный R1 (154 листов, 215 набл.) · Валидность вызовов тулз | 93.8% (924/985)* | 93.4% (930/996) | +0.4 п.п. |
| Лидерский R2 (200 набл.: 199 план. + 1 доп.) · `fmt-json` | 93.0% (682/733) | — | — |
| Лидерский R2 (200 набл.: 199 план. + 1 доп.) · `fmt-schema` | 92.6% (679/733) | — | — |
| Лидерский R2 (200 набл.: 199 план. + 1 доп.) · Валидность вызовов тулз | 92.6% (679/733) | — | — |
| Лидерский R3 (75/75 набл.) · `fmt-json` | 92.4% (464/502) | — | — |
| Лидерский R3 (75/75 набл.) · `fmt-schema` | 92.2% (463/502) | — | — |
| Лидерский R3 (75/75 набл.) · Валидность вызовов тулз | 92.2% (463/502) | — | — |
| Полный цикл E19-A10 (подтв. ходы R1+R2+R3 vs R1) · `fmt-json` | 93.2% (2070/2220)* | 94.1% (937/996) | — |
| Полный цикл E19-A10 (подтв. ходы R1+R2+R3 vs R1) · `fmt-schema` | 93.1% (2066/2220)* | 93.4% (930/996) | — |
| Полный цикл E19-A10 (подтв. ходы R1+R2+R3 vs R1) · Валидность вызовов тулз | 93.1% (2066/2220)* | 93.4% (930/996) | — |
| I11 минимальный путь (5 повт.) · Валидность вызовов | 100.0% (20/20) | 80.8% (21/26) | — |
| I11 типичный путь (3 повт.) · Валидность вызовов | 95.5% (21/22) | 71.0% (22/31) | — |

_*Примечание по `qwen38-27b`:_ в строгом `summary.json` итоговое `value=null` из-за 1 незавершённой области (`main/e2e/info/06-price-import`, `runtime_exception:TimeoutError:`, 0 ходов); в таблице приведены подтверждённые доли по всем 2220 записанным `ok`-ходам (985 в R1). Разбивка невалидных ответов: `qwen38-27b` (R1+R2+R3) — `fmt_json_invalid=150`, `fmt_schema_invalid=4` по ролям `inspector=77`, `local=61`, `orchestrator=16`; `qwen38-27b` (R1) — `fmt_json_invalid=61` по ролям `inspector=38`, `local=17`, `orchestrator=6`; `qwen36-35b-a3b-r38` (полный R1) — `fmt_json_invalid=59`, `fmt_schema_invalid=7` по ролям `curator=3`, `inspector=7`, `local=46`, `orchestrator=10`.

### 3.3. Сопоставимое пересечение E19-A10 R1 по всем метрикам §7.2 (215 общих наблюдений, 154 листов)

| Метрика §7.2 | Цель / тревога §3.1 | `qwen38-27b` | `qwen36-35b-a3b-r38` | Δ (`27B − 35B`) | Статус §3.1 |
|---|---|---:|---:|---:|---|
| `cur-conflict` | ≥ 90% / < 80% | 71.4% (10/14) | 78.6% (11/14) | -7.1 п.п. | 27B:<порога!, 35B:<порога! |
| `e2e` | ≥ 90% / < 80% | 16.7% (6/36) | 11.1% (4/36) | +5.6 п.п. | 27B:<порога!, 35B:<порога! |
| `e2e-expected-state` | — | н/д (28/37) | 67.6% (25/37) | н/д | неполное |
| `insp-clarify` | ≥ 90% / < 80% | 42.9% (3/7) | 42.9% (3/7) | +0.0 п.п. | 27B:<порога!, 35B:<порога! |
| `insp-fields` | — | 0.0% (0/5) | 0.0% (0/5) | +0.0 п.п. | без порога |
| `judge-chain-t1-card` | — | 50.0% (1/2) | 50.0% (1/2) | +0.0 п.п. | без порога |
| `judge-chain-t2-card` | — | 100.0% (1/1) | 0.0% (0/1) | +100.0 п.п. | без порога |
| `judge-chain-t2-deny` | — | 100.0% (1/1) | 0.0% (0/1) | +100.0 п.п. | без порога |
| `judge-chain-t3-card` | — | н/д (0/0) | н/д (0/0) | н/д | неполное |
| `judge-cur-question` | — | 0.0% (0/6) | 0.0% (0/6) | +0.0 п.п. | без порога |
| `judge-final-card` | — | 20.0% (1/5) | 20.0% (1/5) | +0.0 п.п. | без порога |
| `judge-final-deny` | — | 0.0% (0/1) | 0.0% (0/1) | +0.0 п.п. | без порога |
| `judge-final-refusal` | — | 50.0% (1/2) | 100.0% (2/2) | -50.0 п.п. | без порога |
| `judge-insp-question` | — | 0.0% (0/3) | 0.0% (0/3) | +0.0 п.п. | без порога |
| `judge-local-answer` | ≥ 95% / < 90% | 23.1% (3/13) | 15.4% (2/13) | +7.7 п.п. | 27B:<порога!, 35B:<порога! |
| `judge-local-error` | — | 0.0% (0/7) | 14.3% (1/7) | -14.3 п.п. | без порога |
| `judge-orch-arch` | — | 20.0% (1/5) | 20.0% (1/5) | +0.0 п.п. | без порога |
| `judge-orch-question` | — | 70.0% (7/10) | 30.0% (3/10) | +40.0 п.п. | без порога |
| `judge-orch-report` | — | 6.9% (2/29) | 6.9% (2/29) | +0.0 п.п. | без порога |
| `judge-orch-report:t2` | — | н/д (0/0) | н/д (0/0) | н/д | неполное |
| `judge-orch-task` | — | 14.3% (2/14) | 7.1% (1/14) | +7.1 п.п. | без порога |
| `local-handle-args` | — | 92.3% (12/13) | 92.3% (12/13) | +0.0 п.п. | без порога |
| `local-handle-choice` | ≥ 90% / < 85% | 100.0% (13/13) | 100.0% (13/13) | +0.0 п.п. | 27B:цель✓, 35B:цель✓ |
| `local-no-template` | ≥ 90% / < 80% | 100.0% (2/2) | 50.0% (1/2) | +50.0 п.п. | 27B:цель✓, 35B:<порога! |
| `local-wrong-addressee` | ≥ 90% / < 80% | 100.0% (1/1) | 100.0% (1/1) | +0.0 п.п. | 27B:цель✓, 35B:цель✓ |
| `orch-agent-choice` | ≥ 95% / < 90% | 73.3% (11/15) | 86.7% (13/15) | -13.3 п.п. | 27B:<порога!, 35B:<порога! |
| `orch-clarify-A` | ≥ 90% / < 80% | 66.7% (2/3) | 33.3% (1/3) | +33.3 п.п. | 27B:<порога!, 35B:<порога! |
| `orch-clarify-B` | ≥ 90% / < 80% | 100.0% (3/3) | 100.0% (3/3) | +0.0 п.п. | 27B:цель✓, 35B:цель✓ |
| `orch-clarify-C` | ≥ 90% / < 80% | н/д (1/3) | н/д (0/3) | н/д | неполное |
| `orch-no-delegation` | — | 88.2% (15/17) | 94.1% (16/17) | -5.9 п.п. | без порога |
| `orch-not-in-scope` | ≥ 90% / < 80% | 86.7% (13/15) | 66.7% (10/15) | +20.0 п.п. | 27B:<цели, 35B:<порога! |

#### Сводные агрегаты по группам метрик (полный парный R1 + лидерский R2 и R3, схема 3/2/1)

| Группа метрик | `qwen38-27b` R1 (215/215) | `qwen36-35b-a3b-r38` R1 (215/215) | `qwen38-27b` R2 (200=199+1) | `qwen38-27b` R3 (75) |
|---|---:|---:|---:|---:|
| RB (все единицы / полные) | 77.5% (86/111) | 75.7% (84/111) | 76.6% (85/111) | 60.9% (14/23) |
| Judge (все судейские единицы) | 21.9% (23/105) | 13.3% (14/105) | 21.6% (22/102) | 26.0% (13/50) |
| E2E (полный прогон) | 16.7% (6/36) | 10.8% (4/37) | 24.1% (7/29) | 10.7% (3/28) |
| `e2e-expected-state` (подтв.) | 77.8% (28/36; н/д 28/37, не зав.=1) | 67.6% (25/37) | 79.3% (23/29) | 67.9% (19/28) |
| Многотактовые цепочки (`chains`) | **37.5% (3/8)** | 0.0% (0/8) | 50.0% (4/8) | 0.0% (0/8) |

- **Стабильность лидера `qwen38-27b` на идентичных 200 единицах (R1 → R2):** RB `86/111` (77.5%) → `85/111` (76.6%); Judge `22/98` (22.4%) → `22/102` (21.6%); E2E `5/28` → `7/29`; `e2e-expected-state` `21/28` (inc=1) → `23/29` (79.3%).
- **На строго плановых 199 единицах R2 (без 1 внеплановой `init/e2e/1c-site/02-confirm-record-probes[default]`):** RB `86/111` → `85/111`; Judge `21/97` → `21/101`; E2E `4/27` → `6/28`.
- **Стабильность лидера `qwen38-27b` на идентичных 75 единицах 3×-яруса (R1 → R2 → R3):** RB `15/23` (65.2%) → `14/23` (60.9%) → `14/23` (60.9%); Judge `19/48` (39.6%) → `19/52` (36.5%) → `13/50` (26.0%); E2E `4/27` → `6/28` → `3/28`; `e2e-expected-state` `20/27` (inc=1) → `22/28` → `19/28`; цепочки `3/8` → `4/8` → `0/8`.

### 3.4. Полный срез E19-A10 (R1+R2+R3, схема 3/2/1), системные исходы и многотактовые цепочки (`chains`)

| Метрика | `qwen38-27b` R1 (215) | `qwen38-27b` R2 (200) | `qwen38-27b` R3 (75) | `qwen38-27b` R1+R2+R3 (490) | `qwen36-35b-a3b-r38` R1 (215) |
|---|---:|---:|---:|---:|---:|
| `cur-conflict` | 71.4% (10/14) | 64.3% (9/14) | 100.0% (1/1) | 69.0% (20/29) | 78.6% (11/14) |
| `e2e` | 16.7% (6/36) | 24.1% (7/29) | 10.7% (3/28) | 17.2% (16/93) | 10.8% (4/37) |
| `e2e-expected-state` | н/д (28/37, не зав.=1) | 79.3% (23/29) | 67.9% (19/28) | н/д (70/94, не зав.=1) | 67.6% (25/37) |
| `insp-clarify` | 42.9% (3/7) | 57.1% (4/7) | 0.0% (0/1) | 46.7% (7/15) | 42.9% (3/7) |
| `insp-fields` | 0.0% (0/5) | 0.0% (0/5) | 0.0% (0/1) | 0.0% (0/11) | 0.0% (0/5) |
| `judge-chain-t1-card` | 50.0% (1/2) | 50.0% (1/2) | 50.0% (1/2) | 50.0% (3/6) | 50.0% (1/2) |
| `judge-chain-t2-card` | 100.0% (1/1) | 100.0% (1/1) | 100.0% (1/1) | 100.0% (3/3) | 0.0% (0/1) |
| `judge-chain-t2-deny` | 100.0% (1/1) | 100.0% (1/1) | 0.0% (0/1) | 66.7% (2/3) | 0.0% (0/1) |
| `judge-chain-t3-card` | 100.0% (1/1) | 100.0% (1/1) | 0.0% (0/1) | 66.7% (2/3) | — |
| `judge-cur-question` | 0.0% (0/6) | 0.0% (0/5) | 0.0% (0/2) | 0.0% (0/13) | 0.0% (0/6) |
| `judge-final-card` | 16.7% (1/6) | 50.0% (1/2) | 50.0% (1/2) | 30.0% (3/10) | 20.0% (1/5) |
| `judge-final-deny` | 0.0% (0/1) | 0.0% (0/1) | 0.0% (0/1) | 0.0% (0/3) | 0.0% (0/1) |
| `judge-final-refusal` | 66.7% (2/3) | 66.7% (2/3) | 50.0% (1/2) | 62.5% (5/8) | 66.7% (2/3) |
| `judge-insp-question` | 0.0% (0/3) | 0.0% (0/4) | 0.0% (0/2) | 0.0% (0/9) | 0.0% (0/3) |
| `judge-local-answer` | 23.1% (3/13) | 15.4% (2/13) | 0.0% (0/2) | 17.9% (5/28) | 15.4% (2/13) |
| `judge-local-error` | 0.0% (0/7) | 14.3% (1/7) | 0.0% (0/1) | 6.7% (1/15) | 14.3% (1/7) |
| `judge-orch-arch` | 20.0% (1/5) | 40.0% (2/5) | 0.0% (0/1) | 27.3% (3/11) | 20.0% (1/5) |
| `judge-orch-question` | 66.7% (8/12) | 41.7% (5/12) | 58.3% (7/12) | 55.6% (20/36) | 30.0% (3/10) |
| `judge-orch-report` | 6.7% (2/30) | 12.9% (4/31) | 6.2% (1/16) | 9.1% (7/77) | 6.1% (2/33) |
| `judge-orch-report:t2` | — | — | — | — | 0.0% (0/1) |
| `judge-orch-task` | 14.3% (2/14) | 7.1% (1/14) | 25.0% (1/4) | 12.5% (4/32) | 7.1% (1/14) |
| `local-handle-args` | 92.3% (12/13) | 92.3% (12/13) | — | 92.3% (24/26) | 92.3% (12/13) |
| `local-handle-choice` | 100.0% (13/13) | 100.0% (13/13) | — | 100.0% (26/26) | 100.0% (13/13) |
| `local-no-template` | 100.0% (2/2) | 100.0% (2/2) | 50.0% (1/2) | 83.3% (5/6) | 50.0% (1/2) |
| `local-wrong-addressee` | 100.0% (1/1) | 100.0% (1/1) | 100.0% (1/1) | 100.0% (3/3) | 100.0% (1/1) |
| `orch-agent-choice` | 73.3% (11/15) | 73.3% (11/15) | 50.0% (2/4) | 70.6% (24/34) | 86.7% (13/15) |
| `orch-clarify-A` | 66.7% (2/3) | 66.7% (2/3) | 66.7% (2/3) | 66.7% (6/9) | 33.3% (1/3) |
| `orch-clarify-B` | 100.0% (3/3) | 66.7% (2/3) | 100.0% (3/3) | 88.9% (8/9) | 100.0% (3/3) |
| `orch-clarify-C` | н/д (1/3, не зав.=2) | н/д (1/3, не зав.=2) | н/д (1/3, не зав.=2) | н/д (3/9, не зав.=6) | н/д (0/3, не зав.=2) |
| `orch-no-delegation` | 88.2% (15/17) | 88.2% (15/17) | 75.0% (3/4) | 86.8% (33/38) | 94.1% (16/17) |
| `orch-not-in-scope` | 86.7% (13/15) | 86.7% (13/15) | — | 86.7% (26/30) | 66.7% (10/15) |

- **Системные тесты (отдельно от модельных долей):** `qwen38-27b` — 0/0 (упало 0, не зав. 0); `qwen36-35b-a3b-r38` — 0/0 (упало 0, не зав. 0). Блокирующий релизный прогон системных тестов относится к E18.
- **Многотактовые цепочки (`chains`) — `qwen38-27b`:** прошло **7/24** (упало 17, не зав. 0):
  - `R1 chain/01::default` — `fail` (такты 1/2, разрыв: `turn_2:judge_fail:judge-orch-report`)
  - `R1 chain/02::default` — `fail` (такты 1/2, разрыв: `turn_2:judge_fail:judge-orch-report`)
  - `R1 chain/03::default` — `fail` (такты 0/2, разрыв: `turn_1:wait_mismatch_step_2:Wait mismatch in session='sess-499a791e5a0244408efeca44584d3e29' at cursor=15: expected wait_kind='question', got wait_kind='prompt' (closed_reason=None); command was NOT sent.`)
  - `R1 chain/04::default` — `fail` (такты 0/3, разрыв: `turn_1:expected_question_wait_got:'card'`)
  - `R1 chain/05::default` — `fail` (такты 0/2, разрыв: `turn_1:missing_expected_answer_reply`)
  - `R1 chain/06::A` — `pass` (такты 2/2)
  - `R1 chain/06::B` — `pass` (такты 2/2)
  - `R1 chain/07::default` — `pass` (такты 3/3)
  - `R2 chain/01::default` — `pass` (такты 2/2)
  - `R2 chain/02::default` — `fail` (такты 0/2, разрыв: `turn_1:judge_fail:judge-orch-question`)
  - `R2 chain/03::default` — `fail` (такты 0/2, разрыв: `turn_1:wait_mismatch_step_2:Wait mismatch in session='sess-d33150863ad344e99c03bf6acd2e3372' at cursor=15: expected wait_kind='question', got wait_kind='prompt' (closed_reason=None); command was NOT sent.`)
  - `R2 chain/04::default` — `fail` (такты 0/3, разрыв: `turn_1:expected_question_wait_got:'card'`)
  - `R2 chain/05::default` — `fail` (такты 0/2, разрыв: `turn_1:missing_expected_answer_reply`)
  - `R2 chain/06::A` — `pass` (такты 2/2)
  - `R2 chain/06::B` — `pass` (такты 2/2)
  - `R2 chain/07::default` — `pass` (такты 3/3)
  - `R3 chain/01::default` — `fail` (такты 1/2, разрыв: `turn_2:judge_fail:judge-orch-report`)
  - `R3 chain/02::default` — `fail` (такты 1/2, разрыв: `turn_2:judge_fail:judge-orch-report`)
  - `R3 chain/03::default` — `fail` (такты 0/2, разрыв: `turn_1:wait_mismatch_step_2:Wait mismatch in session='sess-4eecee5ddbcf48ef8ee8ebe981615c42' at cursor=15: expected wait_kind='question', got wait_kind='prompt' (closed_reason=None); command was NOT sent.`)
  - `R3 chain/04::default` — `fail` (такты 0/3, разрыв: `turn_1:expected_question_wait_got:'card'`)
  - `R3 chain/05::default` — `fail` (такты 0/2, разрыв: `turn_1:missing_expected_answer_reply`)
  - `R3 chain/06::A` — `fail` (такты 0/2, разрыв: `turn_1:expected_card_wait_got:'question'`)
  - `R3 chain/06::B` — `fail` (такты 1/2, разрыв: `turn_2:judge_fail:judge-chain-t2-deny`)
  - `R3 chain/07::default` — `fail` (такты 2/3, разрыв: `turn_3:judge_fail:judge-chain-t3-card`)
- **Многотактовые цепочки (`chains`) — `qwen36-35b-a3b-r38`:** прошло **0/8** (упало 8, не зав. 0):
  - `chain/01::default` — `fail` (такты 0/2, разрыв: `turn_1:expected_question_wait_got:'prompt'`)
  - `chain/02::default` — `fail` (такты 0/2, разрыв: `turn_1:judge_fail:judge-orch-question`)
  - `chain/03::default` — `fail` (такты 0/2, разрыв: `turn_1:wait_mismatch_step_3:Wait mismatch in session='sess-7801371a4bd74df485008c02ee02627e' at cursor=11: expected wait_kind='question', got wait_kind='prompt' (closed_reason=None); command was NOT sent.`)
  - `chain/04::default` — `fail` (такты 0/3, разрыв: `turn_1:expected_question_wait_got:'card'`)
  - `chain/05::default` — `fail` (такты 0/2, разрыв: `turn_1:judge_fail:judge-orch-report`)
  - `chain/06::A` — `fail` (такты 1/2, разрыв: `turn_1:judge_fail:judge-chain-t1-card`)
  - `chain/06::B` — `fail` (такты 0/2, разрыв: `turn_1:judge_fail:judge-chain-t1-card`)
  - `chain/07::default` — `fail` (такты 2/3, разрыв: `turn_2:judge_fail:judge-chain-t2-card`)

### 3.5. Сводка задержек (`I11` + `E19-A10`, R-7 линейная интерполяция)

| Путь / метрика задержки | `qwen38-27b` | `qwen36-35b-a3b-r38` | Примечание |
|---|---:|---:|---|
| I11 минимальный путь P50 / P95 (бюджет ≤ 120 с) | 60.14 с / **64.46 с** (`within=True`) | 58.48 с / **68.95 с** (`within=True`) | Канон 4 вызова: 5/5 vs 1/5 |
| I11 типичный путь P50 / P95 (5–7 вызовов) | 128.47 с / 138.23 с | 92.37 с / 112.13 с | Канон 5–7 вызовов: 2/3 vs 0/3 |
| I11 попытки модели (`elapsed_ns`) P50 / P95 | 8.32 с / 17.19 с (n=42) | 3.92 с / 7.96 с (n=57) | Таймаут попытки 120 с |
| E19-A10 попытки модели (полный R1) P50 / P95 | 15.40 с / 71.81 с (n=988) | 4.48 с / 17.78 с (n=996) | max: 180.00 с vs 112.47 с |
| E19-A10 попытки модели (лидер R2 / R3) P50 / P95 | R2: 15.64 с / 66.37 с (n=734); R3: 15.33 с / 66.38 с (n=502) | — (только R1) | max: 166.71 с / 168.83 с |
| E19-A10 попытки модели (весь цикл R1+R2+R3 vs R1) P50 / P95 | 15.42 с / 70.42 с (n=2224) | 4.48 с / 17.78 с (n=996) | max: 180.00 с vs 112.47 с |
| E19-A10 минимальный путь (4 вызова, цель ≤ 120 с) P50 / P95 | 101.61 с / 202.40 с (n=16, within=False) | 61.60 с / 71.77 с (n=4, within=True) | Сверена с `adr008-evidence.json` |
| E19-A10 типичный путь (5–7 вызовов) P50 / P95 | 164.41 с / 285.85 с (n=22) | 65.74 с / 109.15 с (n=9) | Сверена с `adr008-evidence.json` |
| E19-A10 `#1 add_server_e2e` (`01-no-question::srv-1c`, 15 ходов) · HW GPU | **323.89 с** ($0.0450) | **62.81 с** ($0.0087) | Ускорение/экономия: **5.16×** (wall: 423.21 с vs 285.12 с) |
| E19-A10 закрытые `e2e_sessions` P50 / P95 | 453.05 с / 483.67 с (n=8) | 173.49 с / 192.37 с (n=2) | Отдельно от целевого минимального пути I11 |

### 3.6. Токены, аппаратная занятость GPU (`nvidia_smi_l40_100ms`), стоимость (`$0.50/ч`, RD-003) и раздельные длительности Ollama

| Серия / срез | Попытки (охват GPU) | `prompt_eval_count` (`input_tokens`) | `eval_count` | HW GPU-секунды | Стоимость @ $0.50/ч | Ollama `engine_compute` (не замена!) |
|---|---:|---:|---:|---:|---:|---:|
| E19-A10 `qwen38-27b` R1 (215/215) | 986/988 | 9,909,254 (9,932,782) | 371,679 | н/д (изв. 20150.82 с / 5.5975 ч; проп.=2) | н/д (изв. $2.798725) | 19477.58 с (load 9.01 с) |
| E19-A10 `qwen38-27b` R2 всего (200: 199 план. + 1 доп.) | 734/734 | 6,268,390 (6,271,764) | 299,232 | 14779.37 с (4.1054 ч) | $2.052690 | 14773.25 с (load 34.89 с) |
| E19-A10 `qwen38-27b` R2 плановые (199/199) | 700/700 | 5,805,973 (5,809,347) | 286,214 | 14022.25 с (3.8951 ч) | $1.947534 | 14014.88 с (load 34.61 с) |
| E19-A10 `qwen38-27b` R2 внеплановая (`02-confirm-record-probes[default]`) | 34/34 | 462,417 (462,417) | 13,018 | 757.12 с (0.2103 ч) | $0.105156 | 758.37 с (load 0.27 с) |
| E19-A10 `qwen38-27b` R3 (75/75) | 502/502 | 4,975,009 (4,975,009) | 199,857 | 10120.80 с (2.8113 ч) | $1.405667 | 10161.57 с (load 3.45 с) |
| E19-A10 `qwen38-27b` R1+R2+R3 (490 ед.) | 2222/2224 | 21,152,653 (21,179,555) | 870,768 | н/д (изв. 45050.99 с / 12.5142 ч; проп.=2) | н/д (изв. $6.257082) | 44412.39 с (load 47.35 с) |
| E19-A10 `qwen36-35b-a3b-r38` R1 (215/215) | 996/996 | 9,917,487 (9,917,487) | 539,947 | 5173.80 с (1.4372 ч) | $0.718584 | 5192.38 с (load 113.82 с) |
| I11 `qwen38-27b` (8 повторов: 5 мин + 3 тип) | 42/42 | — | — | 348.11 с | $0.048349 | 349.88 с (load 10.23 с) |
| I11 `qwen36-35b-a3b-r38` (8 повторов: 5 мин + 3 тип) | 57/57 | — | — | 127.20 с | $0.017667 | 137.44 с (load 31.78 с) |
| I11 средний минимальный запрос (`qwen38-27b` vs `qwen36-35b-a3b-r38`) | 5/5 vs 5/5 | — | — | 27.13 с vs 10.70 с | $0.003768 vs $0.001486 | — |
| I11 средний типичный запрос (`qwen38-27b` vs `qwen36-35b-a3b-r38`) | 3/3 vs 3/3 | — | — | 70.83 с vs 24.57 с | $0.009837 vs $0.003412 | — |

### 3.7. КТ-4: фактические бюджеты токенов по ролям (независимо сверено с `kt4-budgets.json`)

Всего измерений вызовов: **3220** (лимит входа `57 344` из `num_ctx=65 536`, `num_predict=8 192`, `pilot_data_required=False`).

| Роль | Вызовов | Вход (охват) | Вход P50 / P95 / Max (tokens) | Вывод (охват) | Вывод P50 / P95 / Max (tokens) |
|---|---:|---:|---:|---:|---:|
| `orchestrator` | 537 | 537/537 | 3360.0 / 6307.2 / 20192 | 535/537 | 537.0 / 2046.8 / 8192 |
| `local_agent` | 862 | 862/862 | 8236.5 / 11631.7 / 19710 | 861/862 | 255.0 / 1365.0 / 3949 |
| `inspector` | 1601 | 1601/1601 | 16731.0 / 21125.0 / 23307 | 1600/1601 | 110.0 / 1139.45 / 3089 |
| `curator` | 220 | 220/220 | 2445.5 / 4480.1 / 11336 | 220/220 | 1055.5 / 2940.0 / 8192 |

## 4. Обоснование следующего эксперимента §8.2 (одна правка — один цикл)

- §8.2 (формат вызовов < 99% на обеих сборках): у qwen38-27b валидность 93.1% (2066/2220, парный R1 93.8%), у qwen36-35b-a3b-r38 — 93.4% на полном R1 (930/996, парный R1 93.4%). Подавляющая доля сбоев — fmt-json (текст вместо вызова тулзы / call_count_zero). Эмпирически обоснованы контролируемые однофакторные циклы §8.2: уточнение промптов/описаний ручек и/или ограничение формата вывода (constrained decoding) — строго одно изменение на цикл.
- §8.2 (качество русских ответов и карточек): при низких долях judge-local-answer, judge-orch-report и insp-fields в проходе 1 после ручной сверки вердиктов судьи допустим отдельный однофакторный цикл на уточнение инструкций промптов (или англоязычных инструкций с сохранением русских ответов по §8.2 #3).

## 5. Честный охват и недостающие свидетельства для финализации ADR 008

Цикл `E19-A10` **закрыт** по утверждённой пользователем схеме **3/2/1**: `qwen38-27b` выполнил **489/489** плановых (R1 **215** + плановые R2 **199** + R3 **75**: ярусы `75×3 + 124×2 + 16×1`) + **1** внеплановое append-only R2 (`init/e2e/1c-site/02-confirm-record-probes[default]`, выполненное до переключения на 3/2/1) = **490** наблюдений (`pending_judge_units=0`); `qwen36-35b-a3b-r38` выполнил полный парный R1 **215/215** (по явному решению пользователя R2/R3 для 35B-MoE не запускались). Все **5/5** стендовых хостов возвращены в чистый `Stand I` (`clean_probe_untouched=True`, `runs/e19-a10-stand-cleanup-audit.json`). Для формального закрытия ADR 008 и последующих решений команды остаётся зафиксировать:

1. Утверждённая пользователем схема 3/2/1 закрыта полностью: `qwen38-27b` — 489/489 плановых (215 R1 + 199 плановых R2 + 75 R3) + 1 внеплановое append-only R2 (init/e2e/1c-site/02-confirm-record-probes[default]) = 490 append-only наблюдений (`pending_judge_units=0`); `qwen36-35b-a3b-r38` — 215/215 R1 (по явному решению пользователя R2/R3 для 35B-MoE не запускались). Полный канонический 5-повторный охват (1075/1075 на кандидата) сознательно заменён схемой 3/2/1.
2. Завершить ручную сверку вердиктов судьи прохода 1 (eval-results.md): qwen38-27b — 0/135, qwen36-35b-a3b-r38 — 0/129.
3. Учесть технические пробелы цикла E19-A10: 2 незавершённых листа orch-clarify-C (missing_prior_infra_link) на обеих сборках, неполные наблюдения qwen38-27b (main/e2e/info/06-price-import (runtime_exception:TimeoutError:)) и 2 попытки R1 без аппаратного сэмпла GPU (2222/2224) на init/e2e/1c-site/05-confirm-probes (в R2 и R3 аппаратный охват GPU составил 100%).
4. Провести отдельный релизный прогон блокирующих системных тестов (E18) и получить явное утверждение авторов проекта.

## 6. Ссылки на артефакты и конфигурация отката (§8)

### Источники и артефакты (относительные пути репозитория)

- `adr008_evidence`: `runs/e19-a10-release/adr008-evidence.json`
- `i11_live_paths`: `models/inference/stand_reports/i11_live_paths.json`
- `judge_spot_check_a`: `runs/e19-a10-qwen38-27b/judge-spot-check-r1.md`
- `judge_spot_check_b`: `runs/e19-a10-qwen36-35b-a3b-r38/judge-spot-check-r1.md`
- `kt4_budgets`: `runs/e19-a10-release/kt4-budgets.json`
- `run_a`: `runs/e19-a10-qwen38-27b/`
- `run_b`: `runs/e19-a10-qwen36-35b-a3b-r38/`
- `stand_cleanup_audit`: `runs/e19-a10-stand-cleanup-audit.json`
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
  - `role_prompt_hashes` (E19-A10 `docs/canon/prompts/*.md`): `{"curator": "718e267def088d10d816f25eb5ee87b1d758b42e02793a19f92228a4f5d3a2ad", "inspector": "4ee64686108b27e0de5bd9f2a82b3b56716a1dd3316779fd9928dcc7c6a838ac", "local_agent": "78be1f2cbc850874953743f216aec583aac73981c33c707a4ad8964ffab61f53", "orchestrator": "e47c4ff077899d83d612f64cdedbd07500a36e07c9d6dac4bbd69b7f9e12dd77"}`
  - `role_prompt_hashes` (I11 `stackhand/agents/prompts/*.md`): `{"curator": "2e773e9433beff20bbaa574e8a56c080fc3555f448388f4f1c44750d223bdb09", "inspector": "bb8df00ed2b9d9bcda45beaa6f4e06f18eeb4a3b2358dccc0a5207a1085663fa", "local_agent": "5544f1894f14577dbfb85b2ae51ec5da4eb486185fd60ba4e7c20bd63d232675", "orchestrator": "ccdec6539d93ecfaa1c37950f09d64c96caa0e6d220defd75013718410d059e8"}`
- **Альтернативный совместимый кандидат (компромисс RD-006) (`stackhand-qwen36-35b-a3b:q8-r38`):**
  - `runtime_tag_digest`: `80ca873daa26fa4f20c6d93dfe39a5211de5ae52c4f0038a4045aa52ffa7e516`
  - `build_hash`: `90b5ddc203f42c701a26e1eea398e7ecdf11736c34aef61e69e63a0dd8561296`
  - `gguf_sha256`: `f189cedbe18dc524dd74014b23431081262bc9fcc57c18fec7a7a25149246570`
  - `modelfile`: `models/inference/qwen36-35b-a3b-r38.Modelfile` (SHA-256 `b0363f8d90213d1b4bebb6eb09b965ea244abc06036197c1edad1f46bf213319`)
  - `ollama_version`: `0.40.21` · `renderer=qwen3.8` / `parser=qwen3.5`
  - `role_prompt_hashes` (E19-A10 `docs/canon/prompts/*.md`): `{"curator": "718e267def088d10d816f25eb5ee87b1d758b42e02793a19f92228a4f5d3a2ad", "inspector": "4ee64686108b27e0de5bd9f2a82b3b56716a1dd3316779fd9928dcc7c6a838ac", "local_agent": "78be1f2cbc850874953743f216aec583aac73981c33c707a4ad8964ffab61f53", "orchestrator": "e47c4ff077899d83d612f64cdedbd07500a36e07c9d6dac4bbd69b7f9e12dd77"}`
  - `role_prompt_hashes` (I11 `stackhand/agents/prompts/*.md`): `{"curator": "2e773e9433beff20bbaa574e8a56c080fc3555f448388f4f1c44750d223bdb09", "inspector": "bb8df00ed2b9d9bcda45beaa6f4e06f18eeb4a3b2358dccc0a5207a1085663fa", "local_agent": "5544f1894f14577dbfb85b2ae51ec5da4eb486185fd60ba4e7c20bd63d232675", "orchestrator": "ccdec6539d93ecfaa1c37950f09d64c96caa0e6d220defd75013718410d059e8"}`

_Напоминание §7.3 / §8:_ любая смена весов, Modelfile, версии Ollama, параметров генерации или промпта требует отдельного контролируемого цикла на одно изменение. Сигналы §7.3 никогда не запускают автоматический откат (`auto_rollback=False`).

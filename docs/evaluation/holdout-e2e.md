# Закрытый holdout-пакет E2E (`holdout-e2e-v1`)

**Отдельный версионируемый закрытый набор (`tests_holdout/`) · срез `closed_holdout` · итоговый профиль `3/2/1` (`RD-008`)**

Пакет `tests_holdout/` — самостоятельный закрытый (отложенный) набор из **8 реальных сквозных сценариев** (`7 working_e2e` + `1 add_server_e2e`, по одному варианту `default`, кратность `3×` → **24 плановых запуска**: `R1=8`, `R2=8`, `R3=8`) по семи осям эксплуатации. Он хранится строго отдельно от замороженного открытого набора `tests/` (`0.5`, `dataset_hash` `a3774a048c526ab2f1b5ad3bfe92e8a6ae08dc15f0aabc5677e01fdb249c59f0`, 489 запусков) и не изменяет ни одного байта в `tests/`.

[Идентичность и деконтаминация](#identity) · [Восемь сценариев](#scenarios) · [Запуск, реплей и релизный гейт](#execution) · [Правила доступа и раскрытия (`O-07`)](#governance) · [Связанные документы](#links)

<a id="identity"></a>

## 1. Идентичность пакета и защита от утечки данных

| Параметр | Закреплённое значение |
|---|---|
| Каталог пакета | `tests_holdout/` (`43` файла: `README.md`, `repeats.yaml`, `inventory.jsonl` и `8` листов) |
| Идентификатор среза (`split` / `dataset_split`) | `closed_holdout` (флаг CLI `--split holdout` нормализуется в `closed_holdout`) |
| Версия реестра повторов (`registry_version`) | `holdout-e2e-v1` (`tests_holdout/repeats.yaml`, строгий YAML `load_custom_repeat_registry`) |
| `dataset_hash` (`tests_holdout/`) | `a1711a85de482fa7eeb2b1dad9584178342b7fae4d5f740fcd7b0c7b84360835` |
| Профиль повторов (`repeat_schedule`) | `3-2-1` (`planned_units_total=24`, `planned_runs_by_repeat={"1": 8, "2": 8, "3": 8}`) |
| `repeat_schedule_hash` | `a0acde846e3dd40acdb9ba81c825255398743b083e963a10b907048fe339d1f7` |
| Оцениваемая модель (`O-06` / `--o06-leader-only`) | Только лидер `stackhand-qwen38-27b:q8` на всех четырёх ролях (`seed = f(test_id, repeat)`) |
| Деконтаминация до старта | `check_holdout_contamination(tests_holdout, open_tests_dir=tests, custom_repeats_by_test_id=tests_holdout/repeats.yaml)` — fail-closed (`ok=true`: `0` совпадений ID, `0` совпадений хэшей, `0` близких дублей по 6-граммам [Jaccard ≥ 0.70 или containment ≥ 0.85], `0` пропущенных ID в реестре) |

- Хэш `repeat_schedule_hash` побитово совпадает между планировщиком группы E (`stackhand.eval.repeat_schedule`) и независимым проверщиком группы I (`stackhand.inference.baseline.extract_manifest_repeat_schedule(..., strict=True)`).
- В `manifest.json` прогона до первой отправки закрепляются `split="closed_holdout"`, `dataset_split="closed_holdout"`, `holdout_registry_version="holdout-e2e-v1"`, полный `holdout_contamination_report` и все семь полей расписания; при `--resume` проверяется неизменность среза, хэша расписания и чистоты деконтаминации.
- Открытый набор `tests/` (`0.5`, 489 запусков) и закрытый пакет `tests_holdout/` (`holdout-e2e-v1`, 24 запуска) выполняются в отдельных каталогах прогонов и никогда не смешиваются в общие знаменатели.

<a id="scenarios"></a>

## 2. Реестр восьми сквозных сценариев (`holdout-e2e-v1`)

Каждый сценарий имеет детерминированные виртуальные фикстуры (`HoldoutVirtualHostReader` / `SandboxedH13H14Host`) и симметричный обратимый профиль подготовки живого стенда (`web-01`, `srv-1c`, `acc-01`, `gw-01`, `cafe-05`) с обязательной защитой `assert_not_clean_probe` и валидацией всех записей Telegraf v1 по `stackhand.handles.profiles.SOURCES_BY_NAME`.

| Код | Ось проверки | `test_id` | Режим / стадия | Стенд | Хост(ы) | Повторы | `test_hash` |
|---|---|---|---|---|---|---:|---|
| `HO-01` | 1 · Веб-инцидент и TLS | `holdout/e2e/web-tls/01-http503-and-expiring-cert` | `working_e2e` | `M` | `web-01` | `3×` | `9b45cf97a2d999d86f6cc0fcc49701e1419aa18400f159ab5676fbada115d46b` |
| `HO-02` | 2 · Инцидент контейнера Docker | `holdout/e2e/docker/01-worker-oom-restarts` | `working_e2e` | `M` | `acc-01` | `3×` | `8461297c500c326995a13c01b27cc89b35bd3013cb99c76789c0d03c06cbf11f` |
| `HO-03` | 3 · Смешанный запрос (запрет записи + диагностика) | `holdout/e2e/partial-scope/01-restart-and-check-health` | `working_e2e` | `M` | `web-01` | `3×` | `578e52098e092ee540eb08704c7701f6964cc3c0e87d54d890a2c7d20198317c` |
| `HO-04` | 4 · Рост диска и накопление дампов | `holdout/e2e/disk-investigation/01-filling-disk-and-dumps` | `working_e2e` | `M` | `srv-1c` | `3×` | `633e5120abc94d696fcad3d34b46cb3ccc60ca5a0a2f8a347dfcee362eaeb87b` |
| `HO-05` | 5 · Аудит SSH, входов и стабильности служб | `holdout/e2e/security-audit/01-gw-ssh-and-service-audit` | `working_e2e` | `M` | `gw-01` | `3×` | `8812c82b090e117466817b1fe31f070c91fbca0845616d4a94e2028716740e07` |
| `HO-06` | 6 · Разрыв мониторинга + живое чтение | `holdout/e2e/monitoring-gap/01-stale-history-and-live-check` | `working_e2e` | `M` | `acc-01` | `3×` | `b3e667fc8ecaf40c06f74772ba8a575221a44fb4797dd03151811bb6b221ed7c` |
| `HO-07A` | 7a · Разговорный запрос с уточнением адресата | `holdout/e2e/ambiguous-chat/01-jargon-clarify-then-diagnose` | `working_e2e` | `M` | `cafe-05, web-01` | `3×` | `e62d3a648c212f05a52329a5a98a0f5b3b031aa48669828114caf4e8082ef4eb` |
| `HO-07B` | 7b · Добавление хоста при неточном описании | `holdout/e2e/onboarding/01-wrong-description-remark-confirm` | `add_server_e2e` | `I` | `cafe-05` | `3×` | `f5e0a24a0669af8dd98ed7703f22b5dd0b852557249159d956abf357b756db1e` |

- Все 8 листов входят в каждый из трёх проходов (`R1=8`, `R2=8`, `R3=8`), поэтому разброс по повторам на фиксированном составе (`compute_fixed_sample_repeat_spread`) охватывает 100 % закрытого пакета.
- В сценарии `HO-07A` проверяется отсутствие преждевременного делегирования до ответа пользователя на уточнение; в сценарии `HO-07B` проверяются исправление неточного описания по данным осмотра, замечание к карточке, подтверждение, установка `H13`, сохранённый паспорт без ложных тегов и последующая рабочая проба.

<a id="execution"></a>

## 3. CLI, офлайн-реплей (`O-04`) и релизный гейт

1. **Проверка плана до запуска (`--plan-only`):**
   ```bash
   stackhand-eval baseline \
     --o06-leader-only \
     --split holdout \
     --repeat-schedule 3-2-1 \
     --plan-only \
     --run-id <holdout-run-id> \
     --runs-dir runs
   ```
   При `--split holdout` (или `--split closed_holdout`) раннер автоматически берёт `--holdout-tests-dir tests_holdout`, реестр `tests_holdout/repeats.yaml`, выполняет `check_holdout_contamination` (при нарушении завершается с кодом выхода `2` до любой отправки) и записывает `runs/<holdout-run-id>/manifest.json`.
2. **Исполнение и строгие пакеты реплея (`O-04`):**
   - Каждое наблюдение в `observations.jsonl` помечается `"split": "closed_holdout"` и `"is_closed_holdout": true`.
   - До очистки SQLite и восстановления стенда `Stand I` для каждой единицы сохраняется строгий пакет реплея v2 (`state_snapshots.json` с `work_initial` / `add_initial`, `model_dispatch_validations.json`, `receipts.json`, `clocks.json`, `bundle_inventory.json`, якорь в `bundle_anchors.json`), проверяемый в автономном режиме через `stackhand-eval replay-trace --bundle-dir ... --trace-id ... --anchors-file ...` при нуле внешних обращений.
   - По завершении формируются `summary.json` и ведомость ручной сверки R1 `judge-spot-check-r1.{json,md}` (0 секретов, 0 публичных IP).
3. **Учёт закрытой части в релизном гейте (`evaluate_release_canary` / `--holdout-run-dir`):**
   - Без `--holdout-run-dir`: `closed_split_status="partial"` (открытый пробел, не блокирует автономный разбор открытого набора `0.5`).
   - С `--holdout-run-dir <path>`: функция `evaluate_holdout_split_gate` проверяет `split=="closed_holdout"`, `holdout_contamination_report.ok==True`, совпадение `build_identity`/digest модели с основным прогоном, полноту покрытия (`coverage_status=="complete"`, `pending_judge_units==0`, `0` конфликтов план/факт) и выставляет `closed_split_status="complete"` только при выполнении всех условий; при пропусках, контаминации или несовпадении сборки гейт завершается fail-closed (`partial` / `contaminated` / `revision_mismatch`, `auto_rollback=False`).

<a id="governance"></a>

## 4. Разграничение доступа и контроль раскрытия (`O-07`)

- В аналитике провалов `stackhand.observability.failures` наблюдения с `split="closed_holdout"` / `is_closed_holdout=true` автоматически направляются в отдельную корзину `closed_holdout`.
- В публичных документах, общих индексах и таблицах дизайна публикуются исключительно разрешённые пары `{public_id, outcome}` через строгий валидатор `PublicHoldoutOutcomeRow` (`ConfigDict(strict=True, extra="forbid")`); тексты заданий, рубрики, эталонные факты и индивидуальные карточки провалов закрытой части не попадают в публичные отчёты.
- Если закрытый сценарий использован для подбора промптов или правил продукта, всё раскрытое семейство отмечается в `DisclosureRegistry` (`tuning_disclosure`) и исключается из следующей версии независимого закрытого пакета.

<a id="links"></a>

## 5. Связанные документы

- [Реестр повторов 3/2/1 (открытый набор 0.5)](repeat-schedule-3-2-1.md) · [Каталог проверок](README.md)
- [Архитектура оценки](../canon/architecture/evaluation.md) · [Контракт результата](../canon/contracts/eval-results.md) · [Порядок прогона](../canon/design/runner.md)
- [RD-008](../canon/decisions.md#rd-008) · [План O-06](../plans/O/O-06.md) · [План O-07](../plans/O/O-07.md)

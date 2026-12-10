# S-P1. Контракт песочницы, матрица 36 ручек, пресеты стендов и каркас API

## Цель

Создать независимый пакет `stackhand/sandbox/` (задачи `S01`–`S03`): строгую декларативную схему состояния стенда и каждого сервера по тегам (`live_state` и `history_state`, 6 режимов логгера, статус авторизации в Stackhand и паспорт U01), полную матрицу покрытия всех 36 ручек каталога `H`, дефолтные пресеты 4 стендов (`M`, `I`, `K`, `K-20`) с защитой `clean-probe` и отдельный FastAPI-сервис (`127.0.0.1:8090`, CLI `python -m stackhand.sandbox`) с асинхронными задачами и экспортом OpenAPI/TS.

## Контекст

Опираться на [описание группы S](README.md), [контракт ручек H](../../canon/contracts/handles.md) (`stackhand/handles/catalog.py`, `profiles.py`), [контракт записи сервера U01](../../canon/contracts/server-record.md) (`stackhand/app/servers.py`), топологию `infra/topology.json` и стендовые модули `stackhand/eval/{stand_provision,sandbox}.py`. Сайт песочницы работает отдельным процессом и не модифицирует продуктовый код групп `A`, `H`, `I`, `U`, `E`.

## Инварианты

- **100% покрытие каталога H:** матрица `/api/handles-matrix` включает ровно **36** ручек `HANDLES_BY_NAME` (`14 Type A`, `10 Type B`, `12 insp.*`), для каждой явно указаны тег, раздел UI (`live` / `history` / `readonly`), управляемые поля и пометка `mutable` vs `read_only_host_fact` (`host.now_inventory(hardware|os)` и `insp.hardware` честно отмечены как неизменяемые факты ВМ).
- **Жёсткая защита `clean-probe` и `bastion-svc`:** ни один пресет (`M`, `I`, `K`, `K-20`) не содержит `clean-probe` (ни по имени, ни по адресам из `FORBIDDEN_STAND_IPS` / `infra/topology.json`) и не включает `bastion-svc` как мутируемый целевой VPS; любая попытка передать `clean-probe` или `bastion-svc` как мутируемый хост в `/api/validate` или `/api/apply` отклоняется `422`/`403` через `assert_not_clean_probe` и список разрешённых целевых VPS (`web-01`, `srv-1c`, `acc-01`, `gw-01`, `cafe-05`).
- **Строгая валидация паспорта U01:** для серверов с `authorized_in_stackhand=True` действуют канонические ограничения U01 (`stackhand/app/servers.py`): имя `<5` слов, `short_desc <50` слов, каждое краткое описание тега (`tags_short_desc`) `1..30` слов, `full_desc` и каждое значение `tags_full_desc` непустые (без лимита 30 слов), обязательный тег `host`, совпадение ключей `tags_short_desc` и `tags_full_desc` с `tags`, уникальные канонические IP в пределах стенда.
- **Ноль секретов в API и логах:** ни один ответ `/api/*` и лог песочницы никогда не содержит приватных SSH-ключей (`BEGIN OPENSSH PRIVATE KEY`, содержимое `evalbot_ed25519` / `eval_seed_ed25519`); `/api/status` возвращает только булевы признаки наличия файлов ключей.
- **Явное разделение типов узлов и сетевых режимов:** каждый сервер в пресете имеет `host_kind` (`"live_vps"` | `"virtual_target"` | `"db_only"`), `capabilities` (напр. `supports_web`, `supports_docker`, `supports_live_ssh`) и переключение `connection_mode` (`"public"` | `"stand_wg"`); цели `bad-ssh` (`10.0.1.20`/`10.0.1.21`) помечены как `stand_wg`-only.
- **Состояние Applied vs Draft:** `GET /api/state` хранит и отдаёт последнее применённое состояние (`applied_stand`, `applied_at`, `applied_state`, `active_job`), чтобы перезагрузка браузера (`F5`) не теряла факт того, что сейчас развёрнуто на стенде.

## Зависимости

- Существующий `main`: `stackhand/handles/{catalog,profiles}.py`, `stackhand/eval/{stand_provision,sandbox}.py`, `stackhand/app/servers.py`, `stackhand/inference/profiles.py`, `infra/topology.json`.
- Внешние VPS и Ollama в юнит-тестах `S-P1` не требуются (проверка `/api/status` и dry-run runner тестируются на локальных/подменных адаптерах).

## Работы

1. Создать `stackhand/sandbox/models.py`: Pydantic-схемы `StandId` (`M|I|K|K-20`), `ConnectionMode` (`public|stand_wg`), `HostKind`, `LoggerMode` (`frozen_synthetic|live_telegraf|stale|empty|permission_denied|absent`), `ServerPassportConfig`, `HostLiveState`, `WebLiveState`, `DockerLiveState`, `SshAccessLiveState`, `UnsupportedLiveState`, `LiveStateConfig`, `HostHistoryState`, `WebHistoryState`, `DockerHistoryState`, `HistoryStateConfig`, `ServerCapabilities`, `ServerSandboxConfig`, `SandboxDesiredState`, `ApplyJobState`, `SandboxStatusResponse`, `AppliedStateSnapshot`.
2. Создать `stackhand/sandbox/matrix.py`: программно сверяемую с `HANDLES_BY_NAME` матрицу покрытия всех 36 ручек (`build_handles_matrix()`), с автоматической проверкой, что ни одна ручка каталога не потеряна.
3. Создать `stackhand/sandbox/presets.py`: генератор стартовых дефолтов для 4 стендов (`M`, `I`, `K`, `K-20`) поверх `infra/topology.json` и `default_stand_records`, включая стартовую таблицу `authorized`/`logger_mode`, per-host контейнеры (`acc-01`: `acc-api/acc-worker/acc-ocr/redis/postgres`; `cafe-05`: `menu/orders/kds`), `web-01` с логами `/var/log/nginx/example-trade.{access,error}.log`, `K-20` с параметром числа кафе (`4/15/16/20`) и безопасную шпаргалку `onboarding_hint` (`ip`, `user="eval-seed"`, `key_path="infra/keys/eval_seed_ed25519"`, `pbcopy_cmd`, `sample_description`).
4. Создать `stackhand/sandbox/api.py`, `jobs.py`, `status.py`, `__main__.py`:
   - Отдельный FastAPI (`create_sandbox_app`) с раздачей статики `frontend-sandbox/dist` (если собрана), без смешивания с `stackhand.app`.
   - Маршруты: `GET /api/stands`, `GET /api/stands/{stand_id}/defaults?connection_mode=public&cafe_count=20`, `GET /api/handles-matrix`, `GET /api/status` (асинхронная read-only проверка `GET /internal/sandbox/status` + `GET /servers` на Stackhand `:8000`, `GET /api/tags` + `GET /api/ps` на Ollama `:11434`, наличие ключей), `GET /api/state`, `POST /api/validate`, `POST /api/apply` (принимает инъектируемый `ApplyBackend`, по умолчанию в `S-P1` dry-run; блокирует одновременный второй apply `409`), `GET /api/jobs/{job_id}` и `GET /api/jobs/{job_id}/events` (SSE пошагового прогресса).
   - CLI `python -m stackhand.sandbox` (`--host 127.0.0.1`, `--port 8090`, `--stackhand-url http://127.0.0.1:8000`, `--stackhand-db ...`, `--ollama-url http://127.0.0.1:11434`, `--topology ...`, `--static-dir ...`, `--dry-run`).
5. Создать экспорт OpenAPI-схемы (`stackhand/sandbox/openapi_export.py`) и сгенерировать начальный TypeScript-контракт `frontend-sandbox/src/api/types.ts` (или `openapi.json` для `S-P3`).

## Проверки

| ID | Условия и действие | Ожидаемый результат |
|---|---|---|
| `S-P1-T01` | Построить матрицу `build_handles_matrix()` и сверить с `HANDLES_BY_NAME`. | Ровно 36 записей (`14 A`, `10 B`, `12 insp.*`); `host.now_inventory(hardware|os)` и `insp.hardware` помечены `read_only_host_fact`. |
| `S-P1-T02` | Провалидировать через `POST /api/validate` паспорт с именем из 5 слов, отсутствующим тегом `host`, расхождением `tags_short_desc` и дублирующимся IP. | Каждый случай отклонён `422` с точным путём поля и человекочитаемым русским сообщением; валидный паспорт проходит `200`. |
| `S-P1-T03` | Проверить схему всех 6 режимов `LoggerMode` (`frozen_synthetic`, `live_telegraf`, `stale`, `empty`, `permission_denied`, `absent`) и относительных смещений времени. | Все 6 режимов сериализуются и валидируются; недопустимые значения (`remaining_days < -365`, `ram_pct > 65`, отрицательные размеры) отклоняются `422`. |
| `S-P1-T04` | Запросить `GET /api/stands/{M,I,K,K-20}/defaults` в режимах `public` и `stand_wg`, включая `cafe_count=4/15/16/20` для `K-20`. | Стартовые `authorized`, `logger_mode`, `host_kind`, `capabilities`, per-host контейнеры и IP строго соответствуют таблице §1 `README.md`; `bad-ssh` активен только в `stand_wg`. |
| `S-P1-T05` | Попытаться передать `clean-probe` (по имени или любому адресу из `FORBIDDEN_STAND_IPS`) или `bastion-svc` как мутируемый хост в `POST /api/validate` и `POST /api/apply`. | Немедленный отказ (`403`/`422`), `clean-probe` отсутствует во всех списках `/api/stands/*`. |
| `S-P1-T06` | Проверить `GET /api/status` при 4 состояниях Stackhand (`eval` готов, `protected_install=true`, `client` 404 + `/servers` 200, `offline`) и статусе Ollama (`/api/tags` + `/api/ps`). | Возвращаются точные статусы без падений; ни один приватный ключ не попадает в ответ и логи. |
| `S-P1-T07` | Запустить dry-run `POST /api/apply`, проверить блокировку параллельного `apply` (`409`), дочитать SSE `/api/jobs/{id}/events` и запросить `GET /api/state`. | Задача проходит пошагово до `completed`, `GET /api/state` отражает применённый стенд и `applied_at`. |
| `S-P1-T08` | Проверить CLI `python -m stackhand.sandbox --help` и экспорт OpenAPI-схемы. | CLI аргументы и валидный JSON OpenAPI генерируются без ошибок. |

## Ожидаемое состояние

Работающий пакет `stackhand/sandbox/` с полным контрактом, матрицей 36 ручек, пресетами 4 стендов и dry-run API. Проходят `.venv/bin/pytest -q pytests/sandbox`, `.venv/bin/ruff check stackhand/sandbox pytests/sandbox` и `.venv/bin/mypy stackhand/sandbox`. Передать в `S-P2` и `S-P3` зафиксированный OpenAPI/TS контракт и отчёт фазы.

## Кто использует результат

`S-P2` подключает реальный `LiveApplyBackend` к интерфейсу задач `S-P1`; `S-P3` строит React-интерфейс строго по OpenAPI/TS контракту `S-P1`.

## Ориентир

Разработчик может поднять `:8090` в `--dry-run`, запросить дефолты любого из 4 стендов, увидеть точную привязку контролов ко всем 36 ручкам H и безопасно прогнать валидацию и прогресс задачи без касания VPS.

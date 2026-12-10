# S-P2. Пакетные SSH-мутаторы VPS, генератор 17 источников Type A и синхронизатор Stackhand

## Цель

Реализовать боевой движок применения `LiveApplyBackend` (`S04`–`S06`): пакетные обратимые SSH/SFTP-мутаторы по тегам на **5 живых целевых VPS** (`web-01`, `srv-1c`, `acc-01`, `gw-01`, `cafe-05`), генератор всех **17** Type-A источников синтетической истории относительно момента применения (`apply_started_at`), безопасный синхронизатор состояния Stackhand через `U-P10` (`POST /internal/sandbox/reset`, с offline-only SQLite fallback) и операцию возврата стенда `POST /api/restore-stand-i`.

## Контекст

Опираться на [S-P1.md](S-P1.md), [README.md](README.md), `stackhand/eval/{stand_provision,history_gen,sandbox}.py`, `stackhand/handles/{profiles,observations,oneshot,history,inspection}.py` и предусловия `H-P10`, `A-11`, `U-P10`. Завершение `S-P2` открывает живой Root-чекпоинт **`CP-S1`**.

## Инварианты

- **Шаг 0 до SSH-мутаций (защита живых установок и гонок):** перед любым подключением к VPS движок опрашивает `GET /internal/sandbox/status` на `:8000` (если доступен). При `protected_install=True` — немедленный отказ `409` (0 SSH-вызовов). При наличии обычной активной сессии — остановка штатным `POST /sessions/{active_session_id}/input` (`kind="stop"`) до начала мутаций; если этот вызов вернёт `409` с `code == "protected_phase"` — немедленный аборт `409` (0 SSH), а при `code == "session_closed"` (сессия уже закрылась) — безопасное продолжение.
- **Один пакетный обратимый скрипт на VPS параллельно:** все мутации одного хоста выполняются единым удалённым Python-скриптом через `eval-seed` (`sudo -n -u root -- python3 -`), параллельно по 5 живым целевым VPS стенда; вначале скрипт очищает предыдущие sandbox-артефакты (старый воркер нагрузки, старые cron `/etc/cron.d/stackhand-sandbox-*`, старый `10-stackhand-sandbox.conf`, снятые права `chmod 000`).
- **Жёсткие предохранители инфраструктуры:** `assert_not_clean_probe` и явный отказ для `bastion-svc` перед каждым SSH-соединением; `wg-stand` и маршрутизация `bastion-svc` не изменяются; `/etc/ssh/sshd_config.d/10-stackhand-sandbox.conf` (`0644`) всегда проходит **`sshd -t`** до перезагрузки демона и **никогда** не блокирует `root`, `eval-seed` и `evalbot` (все трое всегда сохраняются в `AllowUsers`).
- **Точность live-мутаторов под код `oneshot.py` / `inspection.py`:**
  - `host.now_resources`: systemd-юнит `stackhand-sandbox-load.service` с `prctl(PR_SET_NAME)` (≤ 15 байт) и жёстким лимитом RAM `≤ 65% MemAvailable`.
  - `host.log_excerpt`: прямая запись ISO-8601 UTC строк в текстовые лог-файлы (`/var/log/syslog`, `/var/log/import_price.log`, `/var/log/backup_1c.log`, `/var/log/sandbox-app.log`) + опциональный `chmod 000` для `evalbot`.
  - `web.cert_expiry`: выпуск реального X.509-сертификата через `cryptography` с `not_after = now + timedelta(days=remaining_days, hours=12)` и `nginx -s reload`.
  - `web.access_excerpt` / `web.now_probe`: реальные `/var/log/nginx/example-trade.{access,error}.log` (и `/var/log/apache2/1c-access.log` на `srv-1c`), настраиваемый HTTP-статус (`200/502/503/504`) и задержка в Nginx-блоке `example-trade.ru` (или стоп `nginx`).
  - `docker.*`: per-host контейнеры (`acc-01` vs `cafe-05`) в статусах `running`/`exited`/`restarting`/`paused` (запись логов в stdout/stderr до выхода/паузы; `sleep 8 && exit 1` для `restarting`); на `web-01` опция «артефакты Docker» создаёт `/var/lib/docker` **без** `/var/run/docker.sock`.
- **Точность всех 17 Type-A источников:** каждый сгенерированный файл проходит `validate_observation_line` **и** `observations.parse_observation_stream` (непустой `fields.position` на `coverage/open` и `coverage/advance`), опускает `tags.installation_id`, привязан к `apply_started_at` (14 сут. почасовой `volumes` с постоянной ёмкостью и `growth_gib_per_day`, 7 сут. `cpu`/`mem`/`diskio`/`jobs`/`job_runs`, ретеншн `7`/`31` архивов). Поддержаны все **6** режимов логгера (включая `absent` — чистое удаление `/etc/stackhand` и `/var/log/stackhand` + остановка `telegraf`).
- **Синхронизация Stackhand без порчи WAL и `--env client`:**
  - Если Stackhand `:8000` доступен в `eval` → атомарный вызов `POST /internal/sandbox/reset` с реальным PEM `evalbot_ed25519` (загруженным только в память, никогда не логируется).
  - Если Stackhand `:8000` отвечает на `GET /servers` (`200`), а `/internal/sandbox/reset` даёт `404` (`--env client`) → явный отказ с диагностикой (запрещён тихий fallback!).
  - Прямой транзакционный сброс 6 таблиц SQLite допускается **только** если `:8000` недоступен (offline).

## Зависимости

- `S-P1` (`stackhand/sandbox/{models,presets,api,jobs}.py`), `H-P10` (`web.now_probe`/`web.access_excerpt` auto-discovery, `clear_runtime_state()`), `A-11` (`SessionBudgetRegistry.clear()`), `U-P10` (`GET /internal/sandbox/status`, `POST /internal/sandbox/reset`).
- `stackhand/eval/{stand_provision,history_gen}.py`, `stackhand/handles/{profiles,observations}.py`, `stackhand/app/{db,servers}.py`, `cryptography` (уже в `.venv`).

## Работы

1. Создать `stackhand/sandbox/history_builder.py`: генератор всех 17 Type-A источников (`cpu`, `mem`, `diskio`, `gpu`, `process`, `volumes`, `dirs`, `jobs`, `job_runs`, `backup_files`, `services`, `auth`, `log_errors`, `web_errors`, `web_probe`, `container_resources`, `container_events`) + канонический `/etc/stackhand/manifest.json` относительно `apply_started_at` (UTC + `Europe/Moscow` для `02:00` бэкапов и `:15` cron) для всех 6 режимов `LoggerMode`, с опцией синхронизации пути бэкапов с паспортом.
2. Создать `stackhand/sandbox/cert_builder.py`: генератор реального self-signed X.509-сертификата + приватного ключа в PEM через `cryptography.x509` с точным `remaining_days` (+ буфер `+12 ч`), CN и SAN-доменами.
3. Создать `stackhand/sandbox/remote_mutator.py`: сборщик и SSH-раннер пакетного обратимого Python-скрипта для живого VPS (выполняется через `asyncssh` от `eval-seed`, `sudo -n -u root -- python3 -`, с `assert_not_clean_probe`, поддержкой всех live-контролов по тегам, загрузкой сгенерированных JSONL + `manifest.json` + TLS-сертификатов, очисткой предыдущих sandbox-артефактов и отдельной операцией `restore_stand_i` с полным purge `telegraf`).
4. Создать `stackhand/sandbox/stackhand_sync.py`: клиент синхронизации Stackhand (Step-0 проверка `GET /internal/sandbox/status` + quiesce активной сессии через `POST /sessions/{id}/input`, Step-2 `POST /internal/sandbox/reset` с реальным PEM `evalbot_ed25519`, явная ошибка при живом `--env client`, offline-only транзакционный SQLite fallback по 6 таблицам, обновление `known_hosts` при необходимости).
5. Создать `stackhand/sandbox/engine.py` (`LiveApplyBackend`) и подключить его в `stackhand/sandbox/api.py` и `__main__.py`: пошаговая публикация прогресса в `ApplyJobState`/SSE (Шаг 0 → параллельно VPS 1..N → синхронизация Stackhand → фиксация `applied_state`), сохранение частичных ошибок без падения процесса; добавить маршрут `POST /api/restore-stand-i` (соблюдающий тот же Step-0 `protected_install` `409`, блокировку параллельной задачи `409`, SSE-прогресс и обновление `GET /api/state` на `applied_stand="I"`) и перегенерировать OpenAPI/TS контракт (`openapi_export.py` / `frontend-sandbox/src/api/types.ts`).

## Проверки

| ID | Условия и действие | Ожидаемый результат |
|---|---|---|
| `S-P2-T01` | Проверить генерацию X.509-сертификата (`remaining_days = -5, 5, 364`) через `cert_builder.py` и формулу `math.floor(...) // 86400` из `oneshot.py`. | Точные `-5`, `5`, `364` дня без off-by-one; домены CN/SAN совпадают. |
| `S-P2-T02` | Проверить сборку `10-stackhand-sandbox.conf` с попыткой запретить `root`, `eval-seed` или `evalbot`. | Конфигуратор принудительно сохраняет `root`, `eval-seed` и `evalbot` в `AllowUsers`, требует `sshd -t` перед reload и выставляет `0644`. |
| `S-P2-T03` | Проверить сборку воркера `host.now_resources`, `host.log_excerpt`, `web-01` логов (`example-trade.{access,error}.log`), per-host контейнеров и `web-01` Docker-маркера. | Воркер ставит `PR_SET_NAME` (≤15B) и RAM ≤ 65% `MemAvailable`; `web-01` не создаёт `/var/run/docker.sock`; контейнеры разделены по `acc-01`/`cafe-05`. |
| `S-P2-T04` | Попытаться запустить `remote_mutator` против `clean-probe` (или его IP) либо против `bastion-svc`. | Немедленный отказ (`ForbiddenStandHostError` / `ValueError`) до открытия SSH. |
| `S-P2-T05` | Проверить обратимость и `POST /api/restore-stand-i`: повторное применение с очисткой прежних артефактов, плюс полный вызов `POST /api/restore-stand-i` (Step-0 `409`, single-job `409`, SSE, purge `telegraf`, `applied_stand="I"`). | Предыдущие sandbox-артефакты очищаются до записи новых; `restore-stand-i` соблюдает все блокировки и переводит `GET /api/state` в `applied_stand="I"`. |
| `S-P2-T06` | Сгенерировать все 17 Type-A источников через `history_builder.py` и прогнать через `validate_observation_line` и `observations.parse_observation_stream`. | 17/17 источников валидны, `0` ошибок разбора, `fields.position` непустой, `tags.installation_id` отсутствует, лимиты ротации `7`/`31` соблюдены. |
| `S-P2-T07` | Прогнать реальные функции `stackhand/handles/history.py` поверх сгенерированного локально `/var/log/stackhand` (14 ручек, вкл. `host.volumes_usage` с `forecast_days`, `host.load_profile` 7д, `web.errors`, `docker.container_events`) и проверить синхронизацию пути бэкапов (`/backup/pg` → `/mnt/nas/pg`) с `tags_full_desc["host"]` (`extract_backup_dirs_from_passport`). | Все 14 Type-A ручек возвращают ровно заданные значения, `forecast_days` вычисляется корректно, путь бэкапов синхронизируется с паспортом (или намеренно расходится при флаге конфликта). |
| `S-P2-T08` | Проверить все 6 режимов `LoggerMode`: `frozen_synthetic`, `live_telegraf`, `stale` (предупреждение «логгер перестал писать»), `empty` (подтверждённый 0), `permission_denied`, `absent` (0 файлов в `/var/log/stackhand`). | Каждый режим даёт ожидаемый контрактный исход в `history.py` / скрипте хоста. |
| `S-P2-T09` | Протестировать Step-0 против `TestClient` `stackhand.app`: `protected_install=True` → `409`; обычная активная сессия → `POST /sessions/{id}/input` `stop` до SSH; гонка `409` `protected_phase` (аборт) vs `session_closed` (продолжение). | При `protected_install=True` и `protected_phase` 0 SSH-вызовов; обычная сессия останавливается до мутаций, `session_closed` безопасно пропускается. |
| `S-P2-T10` | Протестировать синхронизацию против живого `TestClient` `stackhand.app` в `--env eval` и `--env client`, плюс offline SQLite fallback. | В `eval` старые серверы/сессии забыты и видны только `authorized=True` с реальным PEM (0 утечек ключа в ответах/логах); в `client` — явная ошибка без fallback; в offline — чистый сброс 6 таблиц SQLite. |
| `S-P2-T11` | Прогнать живую проверку хотя бы на одном стендовом хосте (или передать готовый smoke-скрипт в `CP-S1`), проверив, что `wg-stand` не затронут. | `S-P2` полностью готов к живой приёмке всех 36 ручек на `CP-S1`. |

## Ожидаемое состояние

Работающий `LiveApplyBackend` с пакетными SSH-мутаторами, генератором всех 17 Type-A источников и безопасным синхронизатором Stackhand. Проходят `pytest pytests/sandbox`, `ruff`, `mypy`. После вливания в `main` Root-агент проводит живой чекпоинт **`CP-S1`** по реальным VPS и реальным ручкам `H`.

## Кто использует результат

`CP-S1` проверяет каждую ручку вживую на стенде; `S-P3` подключает веб-интерфейс к боевым `/api/apply`, `/api/jobs/{id}/events` и `/api/state`; `S-P4` подключает кнопку возврата стенда к `/api/restore-stand-i`.

## Ориентир

Один вызов `POST /api/apply` за несколько секунд приводит реальные VPS и работающий Stackhand ровно к заданному состоянию, и реальные ручки группы H считывают ровно те значения, которые задал человек.

# План и описание группы S · Песочница Stackhand (Sandbox Control Plane)

[Все группы](../README.md) · [Задачи](../decomposition.md) · [Канон](../../canon/README.md) · [Правила работы](../../AGENTS.md)

**Автор и владелец контура песочницы — группа S.** Четыре последовательные фазы (`S-P1`–`S-P4`) реализуют **отдельный веб-сайт и сервис управления тестовыми стендами** для удобного ручного тестирования и живой демонстрации возможностей Stackhand. Группа `S` работает по общим правилам [AGENTS.md](../../AGENTS.md) (связка `Senior S` + пофазовый `coder-S`, отдельные worktree `coder-S`/`senior-S`, ветки `group-S-code`/`group-S-docs`, журналы `journals/S/*`).

**Файлы фаз** · [S-P1.md](S-P1.md) · [S-P2.md](S-P2.md) · [S-P3.md](S-P3.md) · [S-P4.md](S-P4.md)

---

## 1. Назначение и пользовательское видение выхода

Цель группы `S` — дать инженеру, тестировщику или демонстратору **единый наглядный пульт управления стендом** (отдельный сайт на порту `127.0.0.1:8090`, визуально и процессно отделённый от UI Stackhand `127.0.0.1:8000`), с помощью которого можно за несколько секунд:

1. Выбрать один из 4 канонических стендов (`M`, `I`, `K`, `K-20`) и сразу увидеть его серверы со значениями по умолчанию (`clean-probe` в этих стендах не участвует, в панели не отображается и жёстко защищён от любых изменений).
   - **Двухуровневая раскладка:** сверху — крупные плитки **«Живые VPS стенда»** (чтобы `cafe-05` в стенде `K` никогда не терялся); снизу — **«Записи только в БД Stackhand»** (компактные строки / сворачиваемый список при `> 6` записях в `K-20` с поиском и быстрым переключателем границы **`4 / 15 / 16 / 20` кафе** для проверки порога `> 15` серверов в 1 клик).
   - **Явное различие применённого состояния и черновика (переживает `F5`):** бэкенд хранит и отдаёт `GET /api/state` (`applied_stand`, `applied_at`, `applied_state`, `active_job`); панель действий показывает *«Сейчас на стенде: M (HH:MM MSK) · В черновике: изменены N хостов»*, отделяет «Отменить правки» (возврат к применённому) от «Сбросить к дефолтам стенда» и предупреждает, если открыт черновик другого стенда.
2. Кликнуть на любую плитку и настроить сервер на понятном инженеру языке:
   - **Присутствие в Stackhand:** переключатель «Уже добавлен со старта».
     - При **ON**: редактируемый паспорт (имя, краткое/полное описание, теги; добавление/удаление тега автоматически синхронизирует `tags_short_desc`/`tags_full_desc` с валидными U01-дефолтами, тег `host` защищён от удаления).
     - При **OFF** (сервер неизвестен инструменту): на живом VPS предлагается в 1 клик перевести режим логгера в `absent` («Без тулкита — чистый хост для Add Server») и отображается безопасная карточка-шпаргалка для ручного добавления в Stackhand: `IP`, `user: eval-seed` (с пояснением, почему `eval-seed` нужен для полной установки `H13` через `sudo`, в отличие от read-only `evalbot`), путь `infra/keys/eval_seed_ed25519` и кнопки копирования `IP`, `user`, команды `pbcopy < infra/keys/eval_seed_ed25519` и примера описания — без вывода секрета в API или DOM.
   - **Текущее состояние (live / one-shot / инспекторские артефакты)** — сгруппировано по тегам (`host`, `web`, `docker`, `unsupported:*`, `SSH и права`). Секции тегов из паспорта развёрнуты с бейджем `В паспорте`; дополнительные/конфликтные секции (напр. `unsupported:*`, маркер `/var/lib/docker` на `web-01`) доступны с бейджем `Для осмотра / расхождение с паспортом`; физически недоступные на этом VPS контролы (напр. Docker на `gw-01`, физический GPU на `acc-01`, read-only факты `hardware`/`os`) помечены как недоступные/справочные с пояснением в 1 строку.
   - **Исторические синтетические данные (Type A)** — сгруппировано по тегам (`host`, `web`, `docker`) + единый выбор из **6 режимов логгера**:
     1. `frozen_synthetic` — синтетическая история с остановленным Telegraf (детерминированные окна без зашумления);
     2. `live_telegraf` — живой Telegraf поверх базового `manifest.json`;
     3. `stale` — «логгер перестал писать» (Telegraf остановлен, маркеры `advance` заморожены на `now - stale_hours`);
     4. `empty` — подтверждённое пустое окно (нет данных за запрошенный период);
     5. `permission_denied` — отказ прав чтения `chmod 000` для `evalbot` на выбранных `.jsonl`;
     6. `absent` — «Без тулкита» (чистый хост без `/etc/stackhand` и `/var/log/stackhand`, готов к ручному Add Server).
   - **Привязка времени к моменту применения (`now = apply_started_at`):** вся синтетическая история генерируется относительно момента нажатия «Применить состояние» (UTC для окон `[now - 24h, now]` / `[now - 7d, now]` / `[now - 14d, now]`, `Europe/Moscow` для ночных бэкапов `02:00` и cron `:15`), а в редакторе показываются человеческие смещения («Пик CPU за 2 ч до применения»).
   - **1-клик пресеты инцидентов** (строго по возможностям конкретного сервера в модалке + общие демо-сценарии стенда на главной панели; пресеты меняют черновик и требуют нажатия «Применить состояние»).
3. Нажать **«Применить состояние»** и получить:
   - пошаговый прогресс приведения реальных VPS и синхронизации Stackhand (~3–5 с пакетно на весь стенд);
   - синхронный сброс работающего Stackhand (забываются прошлые серверы, намерения, активные чаты и все 4 in-memory кэша; записываются только серверы со статусом «добавлен со старта», остальные становятся неизвестны);
   - итоговый баннер («Применено в HH:MM MSK · 4/4 VPS · авторизовано 3, неизвестен 1 · актуально для вопросов "за последний час / сутки / неделю"») со ссылкой на `http://127.0.0.1:8000` и напоминанием обновить уже открытую вкладку Stackhand (`F5`).

### Стартовые дефолты 4 стендов

| Стенд | Живые VPS (по умолчанию) | Виртуальные / DB-only записи | Дефолт `authorized` | Дефолт `logger_mode` |
|---|---|---|---|---|
| **`M`** | `web-01`, `srv-1c`, `acc-01`, `gw-01` (4) | — | `True` (все 4) | `frozen_synthetic` |
| **`I`** | `web-01`, `srv-1c`, `acc-01`, `gw-01` (4) | `bad-ssh` (`10.0.1.20`, `10.0.1.21` — *только `stand_wg`*) | `False` (все 4) | `absent` |
| **`K`** | `cafe-05` (1) | `office-01`, `cafe-01..04` (5 DB-only) | `cafe-05: False`; 5 DB-only: `True` | `cafe-05: absent` |
| **`K-20`** | — *(0 SSH-мутаций, мгновенное применение)* | `office-01`, `cafe-01..20` (21 DB-only, быстрый переключатель `4/15/16/20`) | `True` (все 21) | — |

---

## 2. Граница владения группы S

### Что принадлежит группе `S`
- Бэкенд и движок применения: `stackhand/sandbox/` (CLI `python -m stackhand.sandbox`, порт по умолчанию `127.0.0.1:8090`).
- Отдельный веб-интерфейс: `frontend-sandbox/` (React 19 + TypeScript + Vite 6 + Vitest, сборка в `frontend-sandbox/dist`).
- Тесты песочницы: `pytests/sandbox/` и `frontend-sandbox/src/__tests__/`.
- Документация и журналы: `stackhand/sandbox/SANDBOX.md`, `docs/plans/S/*`, `journals/S/{progress,decisions,plan-notes}.md`.

### Что НЕ принадлежит группе `S` (строгие запреты)
- Группа `S` **не редактирует** продуктовый код групп `A`, `H`, `I`, `U`, `E`, замороженный датасет `tests/`, артефакты `runs/e17-*`, `runs/e18-*`, `runs/exp-*` и эталонную ВМ `clean-probe`.
- Группа `S` **не добавляет моки или обходные пути** в графы, промпты или ручки Stackhand: тестируемый Stackhand всегда работает на 100% боевом коде через реальный SSH/SFTP, реальные конфиги/файлы на VPS и штатную SQLite.
- Корневые регистрации репозитория (`pyproject.toml` `[project.scripts]` `stackhand-sandbox = "stackhand.sandbox.__main__:main"`, `.gitignore` для `frontend-sandbox/{node_modules,dist,.vite}/`, обновление `docs/plans/README.md`) выполняет **Root-агент**.
- Любая доработка в соседнем пакете оформляется через профильного сеньора (см. §3).

---

## 3. Зависимости от других групп и протокол взаимодействия

Группа `S` тесно связана с **группами `E` и `I`**, а по контрактам ручек, БД и сброса in-memory состояния — также с **группами `H`, `U` и `A`**. `Senior S` обязан обращаться к профильным сеньорам при любом вопросе на стыке и **никогда** не обращаться к приватным `_`-атрибутам чужих модулей.

| Смежная группа | Что именно использует группа `S` | Кто владеет и что требуется на стыке |
|---|---|---|
| **Группа `E`** *(тесная связь — стенды, топология, форматы засевов)* | `infra/topology.json`; `stackhand/eval/stand_provision.py` (`load_stand_topology`, `STAND_HOST_NAMES`, `STAND_M_CORE_HOSTS`, `assert_not_clean_probe`, `BAD_SSH_*`, пути ключей `evalbot_ed25519` / `eval_seed_ed25519` / `stand_known_hosts`); `stackhand/eval/sandbox.py` (`default_stand_records`, правила `M`/`I`/`K`/`K-20`); `stackhand/eval/history_gen.py` (`validate_observation_line`, `make_coverage_record`, `make_auth_event_record`). | `Senior E`. Совместимость JSONL-форматов всех 17 источников с `validate_observation_line`, координация чистоты общих 6 VPS и нетронутости `clean-probe` и `runs/`. |
| **Группа `I`** *(тесная связь — статус инференса и живой прогон на L40)* | Read-only проверка статуса локального Ollama (`127.0.0.1:11434/api/tags`, `/api/ps`) и профили `stackhand/inference/profiles.py` для шапки и `GET /api/status`. *(Переключение модели из UI в текущей партии не добавляется.)* | `Senior I`. Согласование индикации статуса Ollama и координация использования L40 на `CP-S3`. |
| **Группа `H`** *(каталог 36 ручек, форматы наблюдений, сброс кэша установщика)* | `stackhand/handles/catalog.py` (`HANDLES_BY_NAME`), `profiles.py` (`ALL_17_SOURCES`), `observations.py` (`parse_observation_stream`), `oneshot.py`/`history.py`/`inspection.py`, `lifecycle.py`. | `Senior H`. **Предусловие `H-P10`** (параллельно с `S-P1`): (1) read-only автообнаружение `web.now_probe` (`http://127.0.0.1:<http_port>`) и `web.access_excerpt` (`kind == "access"`) при пустом контексте; (2) раскрытие `${APACHE_LOG_DIR}` в `inspection.py:1030-1037`; (3) публичный метод `SystemToolkitInstaller.clear_runtime_state()` для сброса кэшей установщика без обращения к приватным полям. |
| **Группа `A`** *(публичный сброс реестра бюджетов и паспорта A02)* | Контракт паспорта `U01 → A02` и публичный сброс `SessionBudgetRegistry`. | `Senior A`. **Микро-предусловие `A-11`** (параллельно с `S-P1`): публичный метод `SessionBudgetRegistry.clear()` в `stackhand/agents/runtime.py` для вызова из `U-P10` без доступа к приватному `_budgets`. |
| **Группа `U`** *(БД Stackhand, сброс работающего процесса в `eval`)* | `stackhand/app/db.py`, `stackhand/app/servers.py` (`ServerRepository`, валидация U01). | `Senior U`. **Предусловие `U-P10`** (параллельно с `S-P1`, использует `H-P10` и `A-11`): два служебных маршрута, регистрируемые **строго при `env == "eval"`** с `include_in_schema=False` (`404` в `--env client`, `0` изменений публичного OpenAPI): (1) `GET /internal/sandbox/status` → `{env, active_session_id, protected_install, server_count}`; (2) `POST /internal/sandbox/reset` (принимает `ssh_key: SecretStr`, применяет `_sanitize_request_validation_errors` + `scrub_secret_text` + `hide_parameters=True`, отклоняет `409` при `protected_install=True`, отменяет активные задачи/SSE, вызывает публичный сброс `SessionManager`, `LangGraphSessionRunner`, `SystemToolkitInstaller.clear_runtime_state()` и `SessionBudgetRegistry.clear()`, очищает все **6 таблиц SQLite** в `immediate_transaction` через `services.engine` — `feedback_records`, `model_dispatch_validations`, `journal_events`, `servers`, `install_intents`, `allocated_server_ids` — и засевает авторизованные серверы через `ServerRepository`). |

---

## 4. Согласованность с каноном и ключевые инварианты группы S

1. **Изоляция среды клиента (§3 / U12):**
   - Сайт песочницы — отдельное приложение (`:8090`). Служебные маршруты `U-P10` физически не регистрируются в `--env client` (`404`) и скрыты из публичного OpenAPI (`include_in_schema=False`).
   - **Очистка `allocated_server_ids` строго ограничена `--env eval`:** это внутрипроцессный эквивалент свежей стендовой копии SQLite из `E10` (`sandbox.py`); в `--env client` инвариант U01 «удалённый `server_id` не переиспользуется» остаётся абсолютным.
   - **Строгий запрет тихого SQLite-fallback при живом Stackhand:** прямой сброс/запись в SQLite разрешены **ТОЛЬКО когда `stackhand.app` (`:8000`) выключен** (connection refused). Если `:8000` отвечает на `GET /servers` (`200`), а `POST /internal/sandbox/reset` возвращает `404`, песочница обязана выдать явную ошибку (`"Stackhand запущен в --env client или без U-P10; перезапустите с --env eval"`).
2. **Порядок шагов Apply (без гонок с живым Stackhand и защищённой установкой):**
   - **Шаг 0 (до SSH-мутаций):** опросить `GET /internal/sandbox/status` (если `:8000` доступен) → при `protected_install=True` немедленно вернуть `409`; при наличии обычной активной сессии — остановить её штатным `POST /sessions/{active_session_id}/input` (`{command_id, input: {kind: "stop"}}`) до изменения VPS.
   - **Шаг 1 (параллельно по живым VPS):** выполнить пакетный обратимый SSH-скрипт через `eval-seed` (`sudo -n -u root -- python3 -`, ~3–5 с).
   - **Шаг 2 (атомарная синхронизация Stackhand):** вызвать `POST /internal/sandbox/reset` (или прямой транзакционный SQLite-сброс, если `:8000` offline) и обновить `known_hosts` при необходимости.
3. **Защита секретов (U01 / AR-38):**
   - Приватные SSH-ключи (`evalbot_ed25519`, `eval_seed_ed25519`, админ-ключ) никогда не уходят в браузер, ответы `/api/*` и логи песочницы.
   - Между процессом песочницы (`:8090`) и `POST /internal/sandbox/reset` (`:8000`, строго localhost `env == "eval"`) ключ передаётся как `SecretStr` из серверной памяти, никогда не логируется и не возвращается в ответе.
4. **Защита `clean-probe` и `bastion-svc`, сети и анти-блокировка SSH:**
   - `assert_not_clean_probe` и запрет SSH-мутаций на `bastion-svc` действуют на всех слоях API и SSH-раннера; `wg-stand` и маршрутизация `bastion-svc` не изменяются.
   - При генерации `/etc/ssh/sshd_config.d/10-stackhand-sandbox.conf` (`0644`, лексически до `50-cloud-init.conf`) обязательна проверка **`sshd -t`** до перезагрузки демона и жёсткий инвариант: файл **никогда** не блокирует `root`, `eval-seed` и `evalbot` (всегда сохраняет всех троих в `AllowUsers`; аномалии доступа тестируются через `PasswordAuthentication`, одноразовых локальных пользователей `sandbox-ops`/`former-admin` и `authorized_keys`).
5. **Точность мутаторов под реальные 36 ручек H:**
   - Все 17 Type-A источников проходят `validate_observation_line` + `parse_observation_stream` (непустой `fields.position` у `coverage/open`/`advance`), опускают `tags.installation_id`, генерируются относительно `apply_started_at` (14 сут. почасовой рост `volumes` с постоянной ёмкостью для `forecast_days`, 7 сут. `cpu`/`mem`/`diskio`/`jobs`/`job_runs`, соблюдение лимитов ротации `7`/`31`).
   - `host.now_resources`: `prctl(PR_SET_NAME)` (≤ 15 байт) + лимит RAM `≤ 65% MemAvailable`; `host.log_excerpt`: прямые ISO-8601 текстовые файлы; `web.cert_expiry`: буфер `+12 ч`; `web-01` логи: `/var/log/nginx/example-trade.{access,error}.log`; `web-01` маркер Docker: `/var/lib/docker` **без** `/var/run/docker.sock` по умолчанию; контейнеры per-host (`acc-01` vs `cafe-05`).
   - В шапке песочницы `GET /api/status` отображает состояние Stackhand (`eval готов` / `идёт установка` / `client — сброс недоступен` / `offline — SQLite fallback`), статус Ollama (`/api/tags` + `/api/ps`) и наличие локальных ключей (`ok`/`missing`, только булевы флаги).

---

## 5. Порядок реализации и Root-чекпоинты

| Фаза | Основные задачи | Результат для следующего шага | Внешние входы |
|---|---|---|---|
| **Предусловия `H-P10`, `A-11`, `U-P10`** *(параллельно с `S-P1`)* | `H-P10` (`web.now_probe`/`web.access_excerpt` auto-discovery, `${APACHE_LOG_DIR}`, `SystemToolkitInstaller.clear_runtime_state()`); `A-11` (`SessionBudgetRegistry.clear()`); `U-P10` (`GET /internal/sandbox/status` + `POST /internal/sandbox/reset` строго `env == "eval"`, `include_in_schema=False`). | Чистый сброс работающего Stackhand без нарушения границ владения и живое чтение всех web-ручек. | Существующий `main`. |
| **[S-P1. Контракт, матрица 36 ручек, пресеты стендов и каркас API](S-P1.md)** | `S01`–`S03`: схема `SandboxDesiredState` (6 режимов логгера, `connection_mode`, applied-vs-draft state), матрица 36 ручек, дефолты `M`/`I`/`K`/`K-20`, FastAPI (`:8090`), CLI `stackhand-sandbox`, `/api/status` & `/api/state`, защита `clean-probe`, OpenAPI/TS. | Контракт API, TS-типы для `S-P3` и dry-run бэкенд для `S-P2`. | `H` (`catalog`, `profiles`), `E` (`stand_provision`, `sandbox`, `topology`), `U` (U01), `I` (Ollama статус). |
| **[S-P2. Пакетные SSH-мутаторы VPS, генератор 17 источников Type A и синхронизатор Stackhand](S-P2.md)** | `S04`–`S06`: Step-0 quiesce, пакетный обратимый мутатор по тегам (`sshd -t`, `PR_SET_NAME`, RAM cap, `+12h` TLS, 6 режимов логгера вкл. `absent`), генератор всех 17 Type-A источников относительно `apply_started_at`, синхронизатор Stackhand (`POST /internal/sandbox/reset` + offline-only SQLite fallback + реальный PEM в памяти), `POST /api/restore-stand-i`. | Реальное применение любого стенда и конфигурации на 5 живых целевых VPS и Stackhand. | `S-P1`, `H-P10`, `A-11`, `U-P10`, `E` (`stand_provision`, `history_gen`), `H` (`profiles`, `observations`). |
| **Root-чекпоинт `CP-S1`** | Живая проверка всех мутаторов `S-P2` реальными ручками `H` (`HandleExecutor`) на 5 живых VPS + проверка синхронизации Stackhand (`eval` reset, отказ на `client`, offline fallback) и нетронутости `clean-probe`. | Подтверждено 1-в-1 совпадение выставленных состояний и выходов ручек. | `S-P2` + `H-P10` + `A-11` + `U-P10`. |
| **[S-P3. Отдельный веб-интерфейс песочницы (`frontend-sandbox/`)](S-P3.md)** | `S07`–`S09`: SPA React 19/TS/Vite (`:8090`, бренд «Stackhand Sandbox»), шапка статуса, переключатель стендов, двухуровневая сетка (живые VPS + компактные DB-only с `4/15/16/20` в `K-20`), модалка настройки (авторизация + автосинхронизация тегов U01 / шпаргалка `eval-seed` с `pbcopy`, вкладки Live и История по тегам с привязкой к ручкам и относительным смещениям времени), Applied vs Draft бар, прогресс применения и баннер с напоминанием `F5` в Stackhand. | Собранный отдельный сайт песочницы (`frontend-sandbox/dist`) и Vitest-набор. | `S-P1` (OpenAPI/TS), `S-P2` (живой `/api/apply` и `/api/state`). |
| **Root-чекпоинт `CP-S2`** | Визуальный и UX-осмотр сайта песочницы в Chromium (`1440×900` и `1024×768`) глазами пользователя; фиксация конкретных замечаний и целей на доработку. | Конкретный список UX/структурных правок для `S-P4`. | `S-P3`. |
| **[S-P4. UX-доводка по `CP-S2`, 1-клик пресеты инцидентов, откат в `Stand I` и документация](S-P4.md)** | `S10`–`S12`: закрытие всех замечаний `CP-S2`, capability-scoped 1-клик пресеты аномалий + стендовые демо-пресеты, быстрый возврат в чистый `Stand I` (с полным purge Telegraf), `SANDBOX.md`, финальная полировка и тесты. | Готовая к ручному QA и показам песочница. | `S-P1..S-P3` + отчёт `CP-S2`. |
| **Root-чекпоинт `CP-S3`** | Полный живой E2E-цикл в двух вкладках браузера (`Песочница :8090` + `Stackhand :8000` на L40 `qwen38-27b`: изменение `web-01` + неавторизованный `gw-01` → Применить → проверка живых ответов Stackhand и ручное добавление `gw-01` через `eval-seed`), возврат в `Stand I`, полный регрессионный прогон и push `main`. | Продуктово принятая песочница на `main`. | `S-P4`. |

---

## 6. Карта приёмочных проверок группы S

| Задача | Фаза | Проверки | Предмет приёмки |
|---|---|---|---|
| `S01` | `S-P1` | `S-P1-T01..T03` | Схема `SandboxDesiredState` (6 режимов логгера), валидация паспорта U01, матрица всех 36 ручек H |
| `S02` | `S-P1` | `S-P1-T04..T05` | Дефолты `M`/`I`/`K`/`K-20`, режимы `public`/`stand_wg`, запрет `clean-probe` |
| `S03` | `S-P1` | `S-P1-T06..T08` | Отдельный FastAPI `:8090`, CLI, `/api/status` (Stackhand + Ollama + ключи) & `/api/state` (applied vs draft), задачи, OpenAPI/TS |
| `S04` | `S-P2` | `S-P2-T01..T05` | Обратимые live-мутаторы по тегам (`PR_SET_NAME`, RAM cap, `+12h` TLS, `10-stackhand-sandbox.conf` + `sshd -t` + анти-lockout, per-host Docker, `web-01` без `docker.sock`) |
| `S05` | `S-P2` | `S-P2-T06..T08` | Все 17 Type-A источников относительно `apply_started_at` (`validate_observation_line` + `parse_observation_stream`), 14d рост томов, все 6 режимов логгера (`absent`, `stale`, `empty`, `permission_denied`), синхронизация пути бэкапов |
| `S06` | `S-P2` | `S-P2-T09..T11` | Step-0 quiesce/`protected_install` `409`, `POST /internal/sandbox/reset`, запрет fallback на живом `--env client`, offline SQLite fallback, реальный PEM без утечек |
| `S07` | `S-P3` | `S-P3-T01..T03` | Бренд «Stackhand Sandbox», шапка статуса, переключатель стендов, двухуровневая сетка + `K-20` (`4/15/16/20`), Applied vs Draft (переживает `F5`), «Отменить правки» / «Сбросить к дефолтам» |
| `S08` | `S-P3` | `S-P3-T04..T06` | Модалка: авторизация + автосинхронизация тегов U01 / шпаргалка `eval-seed` с `pbcopy` и 1-клик `absent`, вкладки Live и История по тегам с бейджами и относительными смещениями |
| `S09` | `S-P3` | `S-P3-T02, T07..T08` | Прогресс применения по хостам, частичные ошибки без потери черновика, баннер с напоминанием `F5` в Stackhand, сборка и тесты SPA |
| `S10` | `S-P4` | `S-P4-T01..T02` | Закрытие всех UX/структурных замечаний `CP-S2` |
| `S11` | `S-P4` | `S-P4-T03..T05` | Capability-scoped 1-клик пресеты (меняют черновик), демо-пресеты стенда, чистый возврат в `Stand I` (с purge Telegraf), живая синхронизация без перезапуска Stackhand |
| `S12` | `S-P4` | `S-P4-T06..T07` | `SANDBOX.md`, сквозной smoke, 0 утечек секретов, регрессия всего репозитория |

---

## 7. Правила приёмки фаз (по `AGENTS.md`)

После каждой фазы `Senior S` передаёт Root-агенту: хэши коммитов (`group-S-code` и `group-S-docs`), декомпозицию кодера и карту «инвариант → тест», точные команды и результаты всех проверок (`pytest`, `ruff`, `mypy`, `vitest`, `tsc`, `vite build`), список реальных компонентов vs моков и подтверждение отключения кодера фазы. `Root` выполняет приёмку, вливает в `main` и проводит чекпоинты `CP-S1`, `CP-S2`, `CP-S3`.

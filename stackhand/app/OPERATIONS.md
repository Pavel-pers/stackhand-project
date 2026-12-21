# Stackhand — Инструкция по эксплуатации, поддержке и план пилота (v0.4)

Документ составлен по [design_doc.md](../../docs/design_doc.md) (§1.1, §3.2–3.5, §7.3, §9, §10.3, приложение А.2) и [operations.md](../../docs/canon/design/operations.md) для эксплуатации клиентской установки, стенда разработки/eval и проведения пилотного внедрения.

---

## 1. Запуск и доступ (клиентская установка vs стенд)

### 1.1 Клиентская установка (`--env client`)

На сервере компании запускается **один процесс** `uvicorn`/FastAPI на `127.0.0.1`, который одновременно раздаёт собранный веб-клиент React (`frontend/dist`), REST API и поток SSE:

```bash
python -m stackhand.app \
  --env client \
  --host 127.0.0.1 \
  --port 8000 \
  --db /var/lib/stackhand/stackhand.db \
  --static-dir frontend/dist \
  --log-file /var/log/stackhand/app.jsonl \
  --known-hosts /etc/stackhand/known_hosts \
  --ollama-url http://127.0.0.1:11434 \
  --model stackhand-qwen38-27b:q8
```

Проверка конфигурации без запуска сокета (выводит сводку без секретов):

```bash
python -m stackhand.app --env client --check-config
```

**Доступ инженера** выполняется только через проброс порта по SSH (отдельной учётной записи приложения нет; права доступа задаются правом проброса SSH):

```bash
ssh -L 8000:127.0.0.1:8000 <user>@<tool-host>
```

После проброса интерфейс доступен в браузере по адресу `http://127.0.0.1:8000/`.
Также можно запускать сервер через установленную консольную точку входа `stackhand-server` (эквивалентна `python -m stackhand.app` с теми же флагами).
Встроенная read-only панель метрик и трассировки оператора доступна по маршруту `http://127.0.0.1:8000/operator` (API `/api/operator/*`, скрыт из публичной OpenAPI-схемы; в `--env client` работает строго локально без сетевых обращений к Phoenix).

### 1.2 Стенд разработки и eval (`--env eval`)

На стенде запускается тот же бэкенд с `--env eval` и SSH-туннелями к удалённому GPU-инстансу Ollama (`127.0.0.1:11434`) и контейнеру Arize Phoenix (`127.0.0.1:6006`):

```bash
python -m stackhand.app \
  --env eval \
  --host 127.0.0.1 \
  --port 8000 \
  --db /var/lib/stackhand/stackhand-stand.db \
  --static-dir frontend/dist \
  --log-file /var/log/stackhand/stand.jsonl \
  --known-hosts /etc/stackhand/known_hosts \
  --ollama-url http://127.0.0.1:11434 \
  --phoenix-endpoint http://127.0.0.1:6006/v1/traces
```

Быстрая проверка отправки трасс в Phoenix:

```bash
python -m stackhand.app.telemetry --phoenix-smoke --endpoint http://127.0.0.1:6006/v1/traces
```

Дополнительные параметры CLI (`python -m stackhand.app` / `stackhand-server`):

- `--phoenix-base-url` — явный HTTP/HTTPS URL Arize Phoenix для ссылок из `/operator` (только `--env eval`; запрещён в `--env client`; по умолчанию выводится из `--phoenix-endpoint`).
- `--no-tracing` — отключить экспорт OpenTelemetry в `--env eval` (в `--env client` трассировка выключена всегда).
- `--no-static` — не монтировать собранную статику React SPA (`frontend/dist`).
- `--gpu-rate` — тариф аренды GPU в USD/час для расчётов стоимости `U13` / `/operator` (по умолчанию `0.50`).
- `--manifest-version` — активная версия манифеста тулкита (по умолчанию `1`).
- `--seed` — детерминированный seed генерации для запросов Ollama (по умолчанию `42`).
- `--ssh-port` — порт SSH по умолчанию для обслуживаемых хостов (по умолчанию `22`).
- `--recursion-limit` — лимит рекурсии графа LangGraph на один запуск сессии (по умолчанию `1000`).

### 1.3 Границы данных и изоляция секретов (§10.3)

| Параметр | У клиента (`env=client`) | На стенде (`env=eval`) |
| --- | --- | --- |
| Инференс и БД | Локальный Ollama и SQLite внутри контура компании | Удалённый GPU Ollama через SSH-туннель, стендовая SQLite |
| Логи Telegraf | Остаются на обслуживаемых Linux-хостах (`/var/log/stackhand/*.jsonl`) | Остаются на тестовых ВМ стенда |
| Наблюдаемость | SQLite-журнал + файловый JSON-лог (`--log-file`) + история чатов. **Трассировка, Phoenix и внешний экспорт строго выключены (`0` экспортёров)** | Тот же журнал + OpenTelemetry → Arize Phoenix (`trace_id`/`span_id`) |
| Внешний судья (LLM-judge) | **Запрещён** (`external_judge_allowed=false`) | Разрешён **только** для стендовых данных; фикстуры помечены `is_fixture=true` |
| Приватные SSH-ключи | Используются **только** SSH-транспортом; исключены из HTTP-ответов, промптов модели, SQLite-журнала, безопасных JSON/Uvicorn-логов, OTel-спанов и обращений в поддержку | Те же гарантии; дополнительно исключены из `observations`-экспорта |

### 1.4 Правила хранения, доступа и рисков диагностических каналов (`O-01`)

- **Бессрочный локальный SQLite-журнал (`--db`):** таблицы `journal_events`, `request_records`, `request_waits`, `model_dispatch_validations` и `feedback_records` хранятся бессрочно и по контракту содержат **полные входы и выходы** шагов (реплики, аргументы и результаты инструментов, выводы и thinking модели, описания серверов). Доступ к файлу SQLite должен быть ограничен правами ОС исключительно для уполномоченных операторов контура, поскольку журнал содержит чувствительные пользовательские и инфраструктурные данные компании.
- **Исключение приватного SSH-ключа (`conn-ssh-key`):** содержимое приватного SSH-ключа **никогда** не попадает ни в один диагностический или аналитический канал — включая SQLite-журнал (`journal_events`), промпты и сообщения модели, `observations`-экспорт, файловый JSON-лог, логи Uvicorn, спаны OpenTelemetry, HTTP-ответы и обращения в поддержку.
- **Исходные логи обслуживаемых хостов:** локальные файлы логгеров на целевых Linux-хостах (`/var/log/stackhand/*.jsonl`, системные журналы) рассматриваются отдельно от безопасного журнала приложения — в исходных записях хоста могут оставаться IP-адреса и имена учётных записей, поэтому доступ к ним регулируется политикой самого хоста.
- **Публичный архив чатов (`GET /sessions/{sid}`):** сохраняет только показанные инженеру реплики (`message`), вопросы (`question`), карточки подтверждения (`card`) и известный исход закрытия (`closed`). Технические идентификаторы корреляции (`trace_id`, `request_id`, `span_id`, внутренние аргументы/результаты инструментов и промпты) в публичный архив и поток SSE не попадают.
- **Безопасные JSON-логи, Uvicorn и спаны OpenTelemetry:** до сериализации применяется строгая минимизация данных (`SafeJsonLoggingFilter` + `SafeLogRecord` / `SafeSpanAttributes` со строгой схемой `extra="forbid"`). В JSON-логи, HTTP-логи Uvicorn и спаны Phoenix выводятся только проверенные технические ID, фиксированные коды событий/шагов/ошибок и безопасные агрегаты (без IP, имён хостов/пользователей, текстов реплик, описаний, комментариев, промптов, thinking, сырых `wire_str`/`raw_ollama_tool_calls_json`, текстов исключений, `error_detail` и `fixture_ref`).
- **Правило стендовых наблюдений для E:** экспорт наблюдений (`export_observations_bundle` / `save_observations_bundle`) и внешний разбор разрешены **исключительно** для стендовых прогонов (`env=eval`). Выгрузка данных клиентского контура (`env=client`) программно запрещена (`ClientDataExportForbiddenError`).
- **Восстановление запроса по `trace_id` (`lookup_trace`):**
  - В `env=client` каждому запросу присваивается локальный непрозрачный `trace_id` (`local-<32hex>`, `trace_mode="local_client"`, `span_id=null`); `lookup_trace(...)` сводит события SQLite и JSON-лога полностью локально без спанов и сетевых вызовов.
  - В `env=eval` с трассировкой `lookup_trace(..., phoenix_base_url=...)` дополнительно сверяет тройки `(trace_id, span_id, parent_span_id)` с Arize Phoenix и явно сообщает о любых пропусках или недоступности Phoenix, не скрывая доступные данные SQLite и JSON-логов. Старые записи `schema_version=1` без привязки к запросу помечаются `legacy_uncorrelated` и не склеиваются эвристиками.

---

## 2. Журналы, SLI и эксплуатационные бюджеты (`U13`)

### 2.1 Где хранятся данные

- **SQLite (`--db`)**:
  - `servers`, `install_intents` и `allocated_server_ids` — текущие записи серверов, журнал намерений установки и реестр выданных/выведенных из оборота `server_id` (исключает повторное использование идентификаторов после удаления сервера).
  - `journal_events` — бессрочный append-only технический и публичный журнал (`schema_version=2`, с обратной совместимостью для записей `schema_version=1`): сессии, реплики, границы запросов (`request.started`/`request.finished`), ходы ролей (`turn.started`/`turn.finished`), чтения/записи состояния (`state.read`/`state.write`), попытки SSH (`ssh.attempt`), вызовы модели/тулз, запуски локального агента, шаги добавления `add.step`, `server.deleted`, `system.error`.
  - `request_records` и `request_waits` — учёт корней запросов (`request_id`, `trace_id`, `trace_mode`, `preflight_operation_id`), однопроцессных монотонных длительностей (`duration_ns`, неперекрывающихся `wait_ns`, `minimal_e2e_ns`) и явных причин отсутствия замеров (`duration_reason`, `wait_reason`).
  - `model_dispatch_validations` — связка `model_call_id` с результатом валидации формата `format_valid`, `fmt_json`, `fmt_schema`, `executed`.
  - `feedback_records` — оценки инженера 👍/👎 (`up`/`down`) и необязательный комментарий, привязанные к `message_id` и исходному `request_id` без продления его длительности.
  - `ev` — логическое представление SQLite над `journal_events` для расчёта SLI (исключает фикстуры `is_fixture=1` и технические стендовые прогоны `sli_excluded=1`, объединяет `model.finished` с `model_dispatch_validations`, нормализует неизвестные статусы в `NULL`).
- **Файловый JSON-лог приложения (`--log-file`) и логи Uvicorn**: однострочный UTF-8 JSON-lines, проходящий до форматирования через фильтр Python 3.12 (`SafeJsonLoggingFilter` + `SafeLogRecord` + `SecretScrubbingJsonFormatter`); принимает безопасные события запуска, зафиксированные шаги журнала (с `seq`) и резервные записи `system.error.fallback` / `server.deleted.fallback` / `journal.write.fallback` без вымышленного `seq` при недоступности SQLite.

### 2.2 Целевые показатели SLI, SLO и бюджеты (§3.2, §3.3, §3.5, §9.6)

| Показатель | Правило расчёта | Цель (SLO) | Бюджет ошибок |
| --- | --- | --- | --- |
| **Валидность нативного формата (`valid_pct`)** | Полученные модельные ответы (`status='ok'`) на ходах с `expected_tool=1`; текст вместо вызова входит в знаменатель, сетевые сбои без ответа и `model.preflight(sent=0)` — нет | **`>= 99 %`** | **`1 %`** |
| **Прогон до конца без падения (`completed_pct`)** | Все закрытые сессии периода; падением считается **только** `internal_error`. `stopped`, `new_chat`, `answer_limit`, `question_limit`, `tool_limit`, `model_limit` и штатные исходы при `infra` падением не считаются. Незакрытые открытия считаются отдельно | **`>= 97 %`** | **`3 %`** |
| **Отрицательная обратная связь (`dislikes`)** | Число оценок 👎 (`rating='down'`) за неделю | **`<= 3` в неделю** | **`3` в неделю** |
| **Задержка минимального рабочего пути** | 1 запуск локального агента, 1 чтение ручки, 4 вызова модели, без ожидания уточнения; от отправки запроса до готового ответа. P50/P95 сессий, физических попыток, логических вызовов и минимального пути разделены | **`P95 <= 120 с`** | — |
| **GPU-время и стоимость** | Учитываются только измеренные `gpu_ns`. При отсутствии замеров GPU показатель равен **`NULL`** (клиентская задержка и время ожидания человека не подменяют замер GPU). Базовый тариф аренды стенда (RD-003): **`$0.50/ч`** | Расчёт по факту | — |
| **Память (для КТ-4, §9.6)** | В журнале сохраняется `input_tokens` по ролям (`orchestrator`, `local`, `inspector`, `curator`) на каждый вызов | Контроль окна `64k` (резерв `8k`) | — |

### 2.3 SQL-запрос для трёх SLI за период UTC `[from_utc, to_utc)`

Границы `:from_utc` (включительно) и `:to_utc` (исключительно) задаются в фиксированном формате UTC `YYYY-MM-DDTHH:MM:SS.ffffffZ`, `:env` — `'client'` или `'eval'`, `:close_reasons` — JSON-массив допустимых причин закрытия:

```sql
WITH sample AS (
  SELECT kind, payload FROM ev
  WHERE env = :env AND ts >= :from_utc AND ts < :to_utc
), models AS (
  SELECT json_extract(payload, '$.status') AS status,
         json_extract(payload, '$.expected_tool') AS expected,
         json_extract(payload, '$.format_valid') AS valid
  FROM sample WHERE kind = 'model.finished'
), closures AS (
  SELECT json_extract(payload, '$.reason') AS reason
  FROM sample WHERE kind = 'session.closed'
), feedback AS (
  SELECT json_extract(payload, '$.rating') AS rating
  FROM sample WHERE kind = 'feedback'
)
SELECT
  CASE WHEN NOT EXISTS (
    SELECT 1 FROM models WHERE status IS NULL OR
      (status = 'ok' AND (expected IS NULL OR expected NOT IN (0, 1) OR
       (expected = 1 AND (valid IS NULL OR valid NOT IN (0, 1)))))
  ) THEN (SELECT 100.0 * avg(valid) FROM models
          WHERE status = 'ok' AND expected = 1) END AS valid_pct,
  CASE WHEN NOT EXISTS (
    SELECT 1 FROM closures WHERE reason IS NULL OR reason NOT IN
      (SELECT value FROM json_each(:close_reasons))
  ) THEN (SELECT 100.0 * avg(reason <> 'internal_error') FROM closures)
  END AS completed_pct,
  CASE WHEN NOT EXISTS (
    SELECT 1 FROM feedback WHERE rating IS NULL OR rating NOT IN ('up', 'down')
  ) THEN (SELECT count(*) FROM feedback WHERE rating = 'down') END AS dislikes;
```

Расчёт полного отчёта SLI, задержек и ресурсов через встроенный модуль `U13`:

```bash
python -c '
from stackhand.app import (
    create_sqlite_engine, compute_sli_report,
    compute_latency_stats, compute_resource_stats,
)
eng = create_sqlite_engine("sqlite:////var/lib/stackhand/stackhand.db")
sli = compute_sli_report(eng, env="client", from_utc="2026-12-01T00:00:00Z", to_utc="2026-12-08T00:00:00Z")
lat = compute_latency_stats(eng, env="client", from_utc="2026-12-01T00:00:00Z", to_utc="2026-12-08T00:00:00Z")
res = compute_resource_stats(eng, env="client", from_utc="2026-12-01T00:00:00Z", to_utc="2026-12-08T00:00:00Z")
print(sli)
print(lat.minimal_work_path)
print(res.total_gpu_hours, res.total_cost_usd)
'
```

---

## 3. Разбор сбоя и обращение к авторам (`U-P7-T17`)

### 3.1 Что инженер передаёт авторам проекта

Для обращения за поддержкой нужны ровно **три факта**:

1. **Сервер** (`server_name` и/или IP-адрес).
2. **Время сбоя** (дата и время, желательно с часовым поясом).
3. **Видимое сообщение на экране** (текст ошибки, предупреждения или финальной системной реплики).

> **Запрещено:** никогда не прикладывайте приватный SSH-ключ (`conn-ssh-key`) к обращению или переписке!

### 3.2 Поиск шага сбоя в SQLite-журнале

**Шаг 1. Найти `session_id` (или `operation_id`) по времени и видимому сообщению / серверу:**

```sql
SELECT
  e.scope_kind,
  e.scope_id,
  e.seq,
  e.ts,
  e.kind,
  e.server_id,
  e.role,
  e.turn_id,
  e.model_call_id,
  e.call_id,
  e.trace_id,
  e.span_id,
  e.payload
FROM journal_events AS e
WHERE e.ts >= :from_utc
  AND e.ts < :to_utc
  AND (
    e.payload LIKE '%' || :visible_message || '%'
    OR e.payload LIKE '%' || :server_hint || '%'
    OR e.server_id = :server_hint
  )
ORDER BY e.ts ASC, e.seq ASC;
```

**Шаг 2. Восстановить всю хронологию шагов сбоя внутри найденной сессии (`system.error`, `tool.finished`, `add.step`, `model.finished`):**

```sql
SELECT
  seq,
  ts,
  kind,
  role,
  turn_id,
  run_id,
  model_call_id,
  call_id,
  trace_id,
  span_id,
  json_extract(payload, '$.step') AS step,
  json_extract(payload, '$.outcome') AS outcome,
  json_extract(payload, '$.detail') AS detail,
  json_extract(payload, '$.error.code') AS error_code,
  json_extract(payload, '$.error.subcode') AS error_subcode,
  json_extract(payload, '$.status') AS model_status
FROM journal_events
WHERE scope_kind = 'session'
  AND scope_id = :session_id
  AND kind IN ('message', 'add.step', 'model.finished', 'tool.started', 'tool.finished', 'tool.rejected', 'system.error', 'session.closed')
ORDER BY seq ASC;
```

Если SQLite была временно недоступна в момент сбоя, подробности шага и причины записаны в файловый JSON-лог (`--log-file`, события `system.error.fallback` и `server.deleted.fallback`).

### 3.3 Разбор стендового прогона: Phoenix и офлайн-воспроизведение (`U14`)

На стенде (`env=eval`) у каждого состоявшегося вызова модели и тулзы в `journal_events` заполнены `trace_id` и `span_id`:

1. По `trace_id` / `span_id` откройте точный спан в Arize Phoenix (`http://127.0.0.1:6006`).
2. **До очистки стенда** сохраните пакет наблюдений (`export_observations_bundle` + `save_observations_bundle`), привязанный к `ManifestIdentity` (манифест, тест, вариант, повтор, такт, хэши сборки).
3. **После очистки стенда** воспроизведите шаг без SSH через `ReplayedHandleExecutor` (из `extract_replay_from_bundle`) и найдите первое расхождение или последнюю подтверждённую точку функцией `diagnose_turn_divergence`. Подменённые вызовы имеют флаг `is_fixture=true` и исключаются из оценки модели.

### 3.4 Восстановление после временного отказа БД / движка и после падения процесса

- **Временный отказ SQLite или Ollama:** запросы завершаются штатной ошибкой (HTTP `500` на чтении серверов или `internal_error` в чате); после возврата доступности БД или Ollama повторный запрос работает штатно **без перезапуска бэкенда**.
- **Аварийное завершение процесса бэкенда:** прерванная сессия остаётся в архиве в режиме только для чтения (`closed=null`), прежний граф в памяти автоматически не возобновляется. Если процесс упал во время защищённой фазы установки тулкита, сверка выполняется через `InstallCommitCoordinator.reconcile_interrupted_intent(...)` (чтение состояния БД и хоста без автоматического перезапуска установки).

---

## 4. Обновление и откат модели, промптов и тулкита (`U-P7-T17`)

### 4.1 Смена модели, Modelfile и промптов (§7.3, Приложение А.2)

- **Одна правка — один цикл eval:** любое изменение модели, `Modelfile`, версии Ollama или промптов ролей (`stackhand/agents/prompts/*.md`) проходит цикл eval (5 прогонов на тест при `temperature > 0`).
- **Правило регрессии:** падение любой доли более чем на **5 п. п.** относительно предыдущего принятого цикла либо ниже целевого уровня §3.1 — сигнал деградации; падение системного теста блокирует релиз. Автоматических откатов нет — решение о переключении или откате принимает команда и фиксирует его в сводке цикла в git.
- **Прослеживаемость:** каждый вызов модели в журнале хранит `model`, `model_hash` и `prompt_hash`, что однозначно определяет конфигурацию, выдавшую ответ.
- **Откат модели и промптов:**
  1. Вернуть прежний зафиксированный `Modelfile` (с контрольной суммой GGUF и версией Ollama) и пересобрать тег в Ollama (`ollama create ... -f <prev.Modelfile>`).
  2. Откатить файлы промптов ролей к предыдущей принятой ревизии в git.
  3. Перезапустить `python -m stackhand.app` с прежним `--model`.

### 4.2 Обновление тулкита и записей серверов

- Новые ручки и версии тулкитов (`manifest_version`) выходят релизом после цикла eval.
- **Уже добавленные серверы сохраняют установленную версию манифеста (`manifest_version`) и конфиги логгеров**; автоматического обновления агентов на хостах и редактирования записей о серверах нет.
- **Порядок обновления тулкита или паспорта сервера:**
  1. Открыть раздел **«Серверы»** и удалить сервер (кнопка удаления с подтверждением; выполняется кодом без модели, таймаут удаления **60 с** по RD-005).
  2. Убедиться, что очистка хоста прошла чисто (`cleanup_outcome="cleaned"`). Если хост был недоступен, восстановить доступ (при повторном добавлении собственные конфиги тулкита по тем же путям будут перезаписаны).
  3. Добавить сервер заново через форму **«Добавить сервер»** (таймаут установки **120 с**, таймаут отката **60 с** по RD-005; ограничение `30 с` обычных ручек чтения на установку и удаление тулкита не распространяется).

---

## 5. План пилота и критерии успеха (§1.1, `U-P7-T18`)

### 5.1 Сопоставимые периоды и исходные уровни

Для объективной оценки бизнес-эффекта фиксируются два сопоставимых периода одинаковой длительности и состава обслуживаемых серверов (рекомендуемая длительность каждого периода — 2–4 недели):

1. **Базовый период (до внедрения):** сбор исходных показателей по журналам входов и журналу инцидентов без использования Stackhand.
2. **Пилотный период (после внедрения):** работа инженера через Stackhand на том же контуре серверов и по тем же источникам учёта.

### 5.2 Таблица целей и источников пилота

| Критерий пилота (§1.1) | Источник данных | Целевой ориентир |
| --- | --- | --- |
| **Прямые обращения по SSH/RDP ради проверок** | Журналы входов на обслуживаемых хостах (`host.auth_events`, `/var/log/auth.log` / `journald`, журнал Security на Windows) | **`<= 60 %`** от исходного уровня базового периода |
| **Простои и падения сервисов по тривиальным причинам** (переполнение диска, истёкший сертификат, незамеченный отказ бэкапа) | Журнал инцидентов и простоев компании | **`<= 50 %`** от исходного уровня базового периода |
| **Самостоятельность нового инженера в мониторинге** | Практический зачёт: новый сотрудник без бэкграунда по контуру и без помощи предшественника через чат Stackhand проверяет бэкапы, службы, диски, ошибки журналов и входы | Выполнены все базовые проверки мониторинга самостоятельно |
| **Выявленные «тихие» проблемы** | Реестр находок пилота по ответам чата и истории сессий | Зафиксировано **абсолютное число** найденных за пилот «тихих» проблем: устаревший бэкап, диск `> 80 %` с ростом к переполнению, сертификат со сроком `< 14` дней |

### 5.3 Правило нулевой базы (нулевой знаменатель)

Если в базовом периоде (до внедрения) исходный показатель равен **`0`** (например, `0` простоев по тривиальным причинам или `0` прямых входов проверки):

- **Деление на ноль и вычисление процентов не выполняются.**
- В итоговом отчёте пилота явно приводятся **абсолютные значения** за базовый и пилотный периоды (например: `0 → 0` инцидентов, с указанием длительности периода и состава хостов).

Достижение критериев пилота устанавливается по материалам пилота отдельно от технической приёмки сборки `U15`.

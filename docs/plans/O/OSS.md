# Готовые модули для группы O

[План и порядок работ](README.md) · [Прежние 49 решений по коду и практикам](REUSE.md) · [Проверки и ревью](REVIEW.md)

**Рассмотрены 42 варианта применения по семи фазам. Взять — 15, проверить на прототипе — 7, отложить — 20.** Единица учёта — конкретное применение модуля. Комплект считается один раз, общий пакет в двух фазах рассматривается в двух задачах. Итоги не отражают количество новых зависимостей. Названия и ссылки на лицензии относятся к указанному пакету или редакции.

## Как выбрать вариант

| Решение | Что делать разработчику |
|---|---|
| Взять | Использовать готовый механизм в указанной границе и проверить его тем же приёмочным тестом. Для новой прямой зависимости отдельно закрепить версию в нужном контуре. |
| Проверить | Начать с изолированного прототипа на синтетических входах. Если он не выполняет условие карточки, сохранить текущий путь. |
| Отложить | Оставить вне базовой поставки. В карточке указано, какая часть была бы полезна и что мешает её использовать. |

**Сложность подключения.** Низкая означает локальный вызов или замену одного адаптера. Средняя предполагает изменения на нескольких границах, настройку сборки либо отдельную сверку данных. Высокая предполагает новый сервис, доработку движка или перенос исполнения между рантаймами. Оценена сложность подключения к Stackhand, без пересчёта в дни и строки кода.

**Что определило выбор.** В [дизайне §4.1](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/docs/design_doc.md#L347-L353) указаны один бэкенд, встроенный интерфейс, SQLite и OpenTelemetry. Там же исключена установка Langfuse, LangSmith, Prometheus, Grafana, Loki и Sentry. По [контракту эксплуатации](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/docs/canon/design/operations.md#L5-L11) у клиента отключены спаны и внешний экспорт. На стенде разрешён Phoenix. Отдельный интерфейс оператора из O-05 потребует согласования доступа. Пользовательский чат не получает журнал. Хранение данных у себя само по себе не решает вопрос доступа.

**Версии.** База сравнения — [Python 3.12 и зависимости](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/pyproject.toml#L6-L50), [uv.lock](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/uv.lock) и [React 19 с Vite](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/frontend/package.json). Закреплённая в другом пакете транзитивная зависимость требует явного объявления при прямом импорте. Лицензию и условия сборки сверять для фактически выбранной версии. Упоминание внешнего API не означает, что пакет установлен. Отдельно приведены [результаты локальных опытов](REVIEW.md#oss-probes).

## Что разработчику можно взять готовым

| Область | Готовые части | Что остаётся за Stackhand |
|---|---|---|
| [O-01](O-01.md#oss-01) | OpenTelemetry выдаёт ID и создаёт связи. Pydantic и logging формируют безопасные записи. | Начало и конец задачи, повторы команд, привязка к журналу. |
| [O-02](O-02.md#oss-02) | LangGraph предоставляет события и снимки для тестов. OpenInference формирует атрибуты. | Чтения состояния, отправки вне графа, серверные метки первого токена. |
| [O-03](O-03.md#oss-03) | OpenInference готовит TOOL, jsonpointer разрешает пути, Hypothesis генерирует комбинации сбоев. | Идентичность исполнения, окно чтения и допустимость компенсации. |
| [O-04](O-04.md#oss-04) | unittest.mock, pytest-httpx и pytest-socket контролируют обращения при тестировании. | Запуск настоящего графа, порядок ответов, защита пакета и доказательство изоляции. |
| [O-05](O-05.md#oss-05) | ECharts рисует графики. SQLite держит единый снимок. | Формулы SLI, охват и переход к наблюдениям с учётом доступа. |
| [O-06](O-06.md#oss-06) | pytest-httpx проверяет параметры отправки. SQLite выявляет расхождения в наборах ключей. | Прогон только 27B по 3/2/1, заморозка выборки, проверка порогов и ручная сверка. |
| [O-07](O-07.md#oss-07) | Jinja2 строит документы, Pydantic ограничивает поля, markdown-it-py разбирает готовый Markdown. | Подтверждение утверждений, учёт раскрытия и выводы о причинах. |

**Изменения зависимостей при реализации.** Из рекомендованных к подключению пакетов в проекте уже есть OpenTelemetry, LangGraph, Pydantic, pytest-httpx и Jinja2. В Python 3.12 входят logging и unittest.mock. Для jsonpointer достаточно оформить прямую зависимость на уже закреплённую версию. Из [транзитивного LangSmith](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/uv.lock#L636-L638) в 01.6 рассматривается только локальное отключение автоматической трассировки. При прямом импорте `tracing_context` объявить эту зависимость явно. Сервис и отправка данных не подключаются. Новые пакеты распределить по месту использования.

| Контур | Новое прямое подключение | Условие |
|---|---|---|
| Стенд O-02 и O-03 | openinference-instrumentation | Один общий адаптер. Без автоматического перехвата и второго провайдера. |
| Операторская панель | echarts | Локальная сборка, без загрузки кода по сети. |
| Проверки | hypothesis, pytest-socket, markdown-it-py | Только dev. Нет зависимости от них при обычном запуске. |

Для вариантов со статусом «Проверить» создавать раздельные пробные конфигурации. Не добавлять все варианты одновременно. Ни один из изученных пакетов не закрывает целую фазу со всеми её проверками.

## [O-01. Один запрос, один трейс и безопасные логи](O-01.md#oss-01)

<a id="lib-01a"></a>

### [01a](O-01.md#oss-01) · OpenTelemetry Python SDK

**Взять.** Один явный контекст выдерживает и паузу графа, и запуск E без HTTP. Новый транспорт для спанов не нужен.

В `TelemetryRecorder` открыть корень через `Tracer.start_span(..., context=Context())`. Передать в граф и журнал `set_span_in_context(root, Context())`. Дочерние спаны открывать с явным родителем, завершать через `end()`. SDK выдаёт ID, связывает спаны и кодирует OTLP. U сможет передавать родителя явно без глобальной переменной. Поиск активного инструмента для определения корня больше не нужен.

**Интеграция** · средняя. В проекте закреплены `opentelemetry-api`, `opentelemetry-sdk` и `opentelemetry-exporter-otlp-proto-http` 1.46.1. Для `eval` использовать отдельный `TracerProvider` и туннель к Phoenix. Для `client` выдавать локальный ID без спанов и экспортёров. В Stackhand остаются проверка повтора до открытия спана, сохранение корня до исхода, ключ инструмента с `run_id` и монотонные замеры. Ограничить адрес назначения, атрибуты ресурса и заголовки, включая заданные окружением.

**Проверка** · T01, T03, T04, T06, T09. Под чужим активным спаном выполнить два запроса одного чата с повтором команды и два прямых повтора варианта. Получить четыре независимых корня. В `client` проверить отсутствие попыток экспорта даже с заданными переменными OTLP.

*В проекте* · [Создание спана](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/telemetry.py#L437-L460) · [Ключ и родитель инструмента](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/journal.py#L1549-L1595)  
*Apache-2.0* · [Контекст и родитель](https://opentelemetry-python.readthedocs.io/en/latest/api/trace.html#opentelemetry.trace.Tracer.start_span) · [Ресурс](https://opentelemetry-python.readthedocs.io/en/latest/sdk/resources.html) · [Экспорт по HTTP](https://opentelemetry-python.readthedocs.io/en/latest/_modules/opentelemetry/exporter/otlp/proto/http/trace_exporter.html) · [Версия и лицензия](https://pypi.org/project/opentelemetry-sdk/1.46.1/)

<a id="lib-01b"></a>

### [01b](O-01.md#oss-01) · Pydantic и фильтр logging

**Взять.** Фильтр Python 3.12 умеет заменить запись для одного обработчика. Формировать её из разрешённых полей до форматирования, без вызова `getMessage()` на исходной записи. У соседних обработчиков проверить ту же границу.

В фильтре обработчика Python 3.12 передать отобранные поля в `BaseModel.model_validate()` с `ConfigDict(strict=True, extra='forbid')`. Вернуть новый `LogRecord` с `model_dump_json()`, пустыми аргументами и без исключения. При ошибке выдать фиксированный код. Из форматтера уходят повторный разбор JSON, перебор `extra`, вывод произвольных сообщений и исключений. Для спанов применить ту же проверенную модель через `model_dump()` с отдельным списком полей.

**Интеграция** · средняя. В проекте уже есть `pydantic` 2.14.4 и стандартный `logging`. Основную строку писать после фиксации нового события в обоих режимах. В резервной строке при откате опускать `seq`. Задать допустимые коды и проверять происхождение ID. Отдельно направить логи Uvicorn, запуска и сбоя SQLite через защищённые обработчики. Сохранить очистку секретов.

**Проверка** · T03, T07, T08. В опыте с Pydantic 2.13.4 фильтр выдал одну разрешённую запись и четыре кода отказа без маркеров. Повторить на закреплённой версии с реальным Uvicorn и отказом SQLite, включая stderr и резервный путь.

*В проекте* · [Форматтер](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/config.py#L236-L284) · [Резервная запись](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/journal.py#L2845-L2866)  
*Pydantic — MIT* · [Строгая схема](https://docs.pydantic.dev/latest/api/config/) · [Проверка и JSON](https://docs.pydantic.dev/latest/api/base_model/) · [Замена записи](https://docs.python.org/3.12/library/logging.html#filter-objects) · [Лицензия Pydantic](https://github.com/pydantic/pydantic/blob/main/LICENSE)

<a id="lib-01c"></a>

### [01c](O-01.md#oss-01) · arize-phoenix-client

**Проверить.** Есть шанс убрать ручную пагинацию. Использовать один способ чтения. У обычного ответа `/spans` родитель записан в `parent_id`, у OTLP из 01.7 — в `parent_span_id`. До сравнения привести оба представления к одинаковой тройке ID.

В проверках U и I открыть через `with` клиент `httpx.Client(base_url=tunnel, trust_env=False, follow_redirects=False, headers=allowed, timeout=timeout_s)`. Передать его как `phoenix.client.Client(http_client=http)`. Вызвать `spans.get_spans(project_identifier=project, trace_ids=[tid], limit=N+1, timeout=timeout_s)` до закрытия клиента. Здесь N — число ожидаемых уникальных спанов SQLite, дополнительная запись выявляет избыток. Явно задать таймаут каждой страницы в целых секундах. У метода своё значение по умолчанию. Уходят поиск подстроки среди 20 спанов и ручной обход страниц всего проекта. Клиент запрашивает только нужный трейс и сам передаёт курсор. Без явного лимита он вернёт максимум 100 спанов.

**Интеграция** · средняя. Добавить пакет 5.1.0 только для `eval`, проверить разрешение зависимостей с HTTPX 0.28.1. Нужен уже используемый сервер Phoenix версии от 13.9.0 для `trace_ids`. Указать базовый адрес туннеля без `/v1/traces`, отключить `PHOENIX_DISCOVER_CONFIG` и исключить посторонние заголовки окружения. Клиент также подтягивает OpenInference и метапакет OTLP. Проверить итоговый набор зависимостей и отсутствие второго экспортёра. Оставить ограниченное ожидание индексации и сверку `context.trace_id`, `context.span_id`, `parent_id` с журналом. Если сервер не поддерживает фильтр или возвращает неполные связи, сохранить проверку через HTTPX и доступный API с родителем.

**Проверка** · T04, T08. На стенде получить 101 спан одного трейса на фоне чужих. Подменить родителя на второй странице в тестовом ответе, затем добавить лишний спан. Обе ошибки должны выявляться, недоступный сервер должен давать неполную проверку. Лимит N+1 доказывает избыток. Для списка всех лишних связей снять ограничение числом ожидаемых спанов и дочитать до конца курсора через HTTPX. С тестовым прокси и маркером в переменных окружения проверить ноль обращений через прокси и отсутствие маркера в отправленных заголовках для обоих способов чтения. В синтетическом тесте предусмотреть ответ на `GET /arize_phoenix_version` при первой проверке фильтра.

*В проекте* · [Поиск U](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/telemetry.py#L573-L616) · [Пагинация I](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/inference/i11_runner.py#L486-L569)  
*Клиент — Apache-2.0, сервер — Elastic License 2.0* · [Фильтр и родитель](https://arize-phoenix.readthedocs.io/projects/client/) · [Курсор и лимит](https://github.com/Arize-ai/phoenix/blob/6ecb8ce5314d3056a746665c8917f17c59b1d42d/packages/phoenix-client/src/phoenix/client/resources/spans/__init__.py#L449-L623) · [Установка и окружение](https://pypi.org/project/arize-phoenix-client/) · [Лицензии клиента и сервера](https://github.com/Arize-ai/phoenix/blob/main/docs/phoenix.mdx) · [Зависимости и версия](https://github.com/Arize-ai/phoenix/blob/6ecb8ce5314d3056a746665c8917f17c59b1d42d/packages/phoenix-client/pyproject.toml#L24-L34) · [Конструктор клиента](https://github.com/Arize-ai/phoenix/blob/6ecb8ce5314d3056a746665c8917f17c59b1d42d/packages/phoenix-client/src/phoenix/client/client.py#L23-L55) · [Прокси HTTPX](https://www.python-httpx.org/environment_variables/) · [Ответы сервера 13.9.0](https://github.com/Arize-ai/phoenix/blob/arize-phoenix-v13.9.0/src/phoenix/server/api/routers/v1/spans.py#L710-L856) · [Проверка версии](https://github.com/Arize-ai/phoenix/blob/6ecb8ce5314d3056a746665c8917f17c59b1d42d/packages/phoenix-client/src/phoenix/client/utils/server_requirements.py#L75-L87)

<a id="lib-01d"></a>

### [01d](O-01.md#oss-01) · opentelemetry-instrumentation-fastapi и ASGI

**Отложить.** Автоматический корень на запрос ASGI меняет единицу наблюдения. Исключение событий отправки и получения не закрывает запись адресов и исключений.

В `create_app` можно подключить `FastAPIInstrumentor.instrument_app(app, tracer_provider=provider, exclude_spans=['send', 'receive'])`. Библиотека сама измеряет HTTP-запросы и записывает маршрут со статусом. Исключения `send` и `receive` убирают внутренние спаны ASGI.

**Интеграция** · высокая. Новые пакеты `opentelemetry-instrumentation-fastapi` и `opentelemetry-instrumentation-asgi` 0.67b1 поддерживают Python 3.12. Проверять только в изолированном `eval` с версиями FastAPI и Starlette из проекта. Корень задачи, дедупликация команд и прогоны без REST остаются в журнале. ASGI собирает адрес клиента, а обработчик FastAPI может записать исключение и его текст в статус. Маскирование заголовков этих каналов не закрывает.

**Проверка** · T01, T07, T09. На синтетике сравнить принятые команды с HTTP-спанами при `reply`, переподключении SSE и прямом запуске E. Проверить маркер в тексте исключения. Несовпадение корней или утечка исключают применение для O-01.

*В проекте* · [Фоновые задачи](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/sessions.py#L649-L686) · [Прямой запуск E](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/runner.py#L1486-L1517)  
*Apache-2.0* · [Подключение и исключения](https://opentelemetry-python-contrib.readthedocs.io/en/latest/_modules/opentelemetry/instrumentation/fastapi.html) · [Атрибуты ASGI](https://opentelemetry-python-contrib.readthedocs.io/en/latest/_modules/opentelemetry/instrumentation/asgi.html) · [Пакет FastAPI](https://pypi.org/project/opentelemetry-instrumentation-fastapi/0.67b1/) · [Пакет ASGI](https://pypi.org/project/opentelemetry-instrumentation-asgi/0.67b1/)

<a id="lib-01e"></a>

### [01e](O-01.md#oss-01) · structlog

**Отложить.** На пути U достаточно 01b. Сторонние логгеры потребуют защиты ещё до ProcessorFormatter. Второй путь форматирования не экономит эту работу.

В `configure_json_file_logger` использовать `structlog.stdlib.ProcessorFormatter` с `foreign_pre_chain` для стандартного `logging` и `structlog.processors.JSONRenderer` для JSON. Готовая цепочка объединяет записи приложения и сторонних логгеров, добавляет общие поля и форматирует JSON.

**Интеграция** · средняя. Новая локальная зависимость `structlog` 26.1.0 для Python 3.12. В обоих режимах потребуется перенастройка Uvicorn и резервного логгера. Перенос ID только через `contextvars` ненадёжен на границе синхронного и асинхронного кода FastAPI. Для сторонних записей форматтер обрабатывает сообщение до `foreign_pre_chain`. Понадобятся предварительная замена записи и строгая схема. Внутри форматтера нельзя безопасно отбрасывать события через `DropEvent`.

**Проверка** · T07, T08. Передать через обычный логгер запись с опасным `msg`, `exc_info` и вложенным полем. Если для исключения их обработки нужен тот же фильтр Python 3.12, оставить один путь через Pydantic.

*В проекте* · [Файловый обработчик](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/config.py#L297-L319) · [Запуск Uvicorn](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/__main__.py#L302-L320)  
*MIT или Apache-2.0* · [Связь с logging](https://www.structlog.org/en/stable/standard-library.html) · [Порядок обработки](https://www.structlog.org/en/stable/_modules/structlog/stdlib.html) · [Границы контекста](https://www.structlog.org/en/stable/contextvars.html) · [Версия и лицензия](https://pypi.org/project/structlog/)

<a id="lib-01f"></a>

### [01f](O-01.md#oss-01) · Jaeger

**Отложить.** Jaeger закрыл бы просмотр в новой установке, но проверка Stackhand требует именно проиндексированного дерева Phoenix. Для второго приёмника нет отдельной задачи.

Jaeger 2.23 принимает OTLP по HTTP на порту 4318 по пути `/v1/traces` и возвращает трейс по `GET /api/v3/traces/{trace_id}` через порт 16686. Один процесс даёт приёмник, поиск по ID и просмотр дерева. Для отдельного стенда можно обойтись без собственного веб-интерфейса трейсов.

**Интеграция** · высокая. Дополнительный контейнер Jaeger 2.23.0 только на изолированном стенде. Существующий экспортёр совместим по OTLP. В клиентской среде запуск и экспорт исключены. Нужны связь с SQLite, проверка полноты, безопасные данные до экспорта и отдельное хранение JSON. В стандартной конфигурации трейсы хранятся в памяти и теряются при перезапуске.

**Проверка** · T04, T08. На синтетической трассе проверить поиск до и после перезапуска со стандартным хранилищем. При потере дерева и сохранении необходимости отдельно проверять Phoenix второй сервис не добавлять.

*В проекте* · [Границы сред](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/OPERATIONS.md#L63-L71) · [Стендовый экспортёр](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/telemetry.py#L222-L254)  
*Apache-2.0* · [Запуск и хранение](https://www.jaegertracing.io/docs/2.23/getting-started/) · [Приём OTLP](https://www.jaegertracing.io/docs/2.23/architecture/apis/) · [Поиск по ID](https://github.com/jaegertracing/jaeger-idl/blob/main/proto/api_v3/query_service.proto) · [Лицензия](https://github.com/jaegertracing/jaeger/blob/main/LICENSE)

## [O-02. Ходы ролей, состояние графа и попытки модели](O-02.md#oss-02)

<a id="lib-02a"></a>

### [02a](O-02.md#oss-02) · LangGraph · события задач и снимки

**Взять.** Для приёмки годится отдельный поток событий на том же исполнении. Для каждого запуска выбрать один способ выполнения графа. У явного вызова подграфа проверить фактическую передачу контекста, связь по `parent_call_id` и `run_id` остаётся обязательной.

В проверках графа использовать `graph.astream(..., stream_mode=["tasks", "checkpoints"], subgraphs=True, version="v2")`. Сопоставить начало и результат узла по `ns` и `data.id`, записи из `result` сверить с последующим снимком. Для контрольной трассы не нужны обёртки всех узлов и второй накопитель состояний. После штатного `ainvoke` историю того же потока можно прочитать через `aget_state_history(config)`.

**Интеграция** · низкая. В проекте закреплены `langgraph==1.3.1` и `langgraph-checkpoint==4.3.2` на Python 3.12. Оба графа используют `InMemorySaver`. Для потоковой проверки выполнить граф один раз, без повторного запуска через `ainvoke`. Выбирать из снимков разрешённые поля до записи. Причина перехода, фактические чтения и ход до сборки входа остаются в A и прямых вызовах E. Снимки исчезают при сбросе памяти.

**Проверка** · T01, T02, T03, T12. После двух делегаций сверить разные пространства подграфа. Для карточки развернуть историю от старых снимков к новым и сравнить `values` и `next`. При отказе в правах нет списания квоты, после третьего замечания нет четвёртого показа. Возобновление ожидания не добавляет ход.

*В проекте* · [Запуск и продолжение](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/graph_adapter.py#L377-L409) · [Фиксация карточки](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/agents/add_graph.py#L2178-L2221)  
*MIT* · [Поток v2](https://docs.langchain.com/oss/python/langgraph/streaming) · [Поля задач](https://github.com/langchain-ai/langgraph/blob/1.3.1/libs/langgraph/langgraph/types.py#L156-L191) · [История снимков](https://docs.langchain.com/oss/python/langgraph/checkpointers) · [Версия и лицензия](https://pypi.org/project/langgraph/1.3.1/)

<a id="lib-02b"></a>

### [02b](O-02.md#oss-02) · openinference-instrumentation · атрибуты модели

**Взять.** Использовать общий адаптер U для O-02 и O-03 в сборке eval. В client модуль не импортировать ради логирования. Вычисления и проверка источников остаются в I. До добавления пакета проверить совместимость с OTel из lock-файла.

При завершении единственного спана попытки передать в `openinference.instrumentation.get_llm_token_count_attributes` словарь с известными `prompt`, `completion` и отдельно вычисленным `total`. Для имён модели есть `get_llm_attributes`. Пакет строит стандартные ключи `llm.token_count.*`, исключает отсутствующие поля и сохраняет ноль. Тот же пакет формирует атрибуты инструмента в O-03.

**Интеграция** · низкая. Для стенда добавить `openinference-instrumentation==0.1.86`, `openinference-semantic-conventions>=0.1.48` и `wrapt>=1.14,<3` к имеющемуся OpenTelemetry 1.46.1. Поддерживается Python 3.12. Функциям не нужен сервис, глобальный перехват или содержимое сообщений. Из `extract_engine_metrics` брать `prompt_eval_count` и `eval_count`. Сумму добавлять лишь при обоих значениях. Локальный `input_tokens`, хэши, длительности и расходы учитывать отдельно. Применять список разрешённых полей O-01.

**Проверка** · T08, T11. Подать пары счётчиков (0, 7), (12, NULL) и (NULL, NULL). Ожидать соответственно три ключа с суммой 7, только входной счётчик и пустой результат. У родителя расход не повторяется, в клиентском режиме спанов нет.

*В проекте* · [Счётчики движка](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/inference/types.py#L202-L220) · [Закрытие спана](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/journal.py#L1597-L1615)  
*Apache-2.0* · [Ключи токенов](https://github.com/Arize-ai/openinference/blob/736ffdeb2a393d3945a0556e634b80065ddf89a1/python/openinference-instrumentation/src/openinference/instrumentation/_attributes.py#L808-L827) · [Атрибуты модели](https://github.com/Arize-ai/openinference/blob/736ffdeb2a393d3945a0556e634b80065ddf89a1/python/openinference-instrumentation/src/openinference/instrumentation/_attributes.py#L601-L631) · [Зависимости](https://github.com/Arize-ai/openinference/blob/736ffdeb2a393d3945a0556e634b80065ddf89a1/python/openinference-instrumentation/pyproject.toml#L10-L33) · [Версия и лицензия](https://pypi.org/project/openinference-instrumentation/0.1.86/)

<a id="lib-02c"></a>

### [02c](O-02.md#oss-02) · openinference-instrumentation-langchain

**Отложить.** Перехват менеджера обратных вызовов действует на процесс, требует дополнительной очистки и оставляет обе ручные точки регистрации. Не устанавливать поверх U.

`LangChainInstrumentor().instrument(tracer_provider=..., config=...)` подключает обработчик к `BaseCallbackManager`. Методы `get_span` и `get_ancestors` находят активные спаны по идентификатору запуска LangChain. Автоматически строит дерево вызовов LangChain и узлов LangGraph, переносит результаты и ошибки в спаны.

**Интеграция** · высокая. Версия 0.1.94 допускает Python 3.12 и установленный `langchain-core==1.9.2`. Требует OpenInference, `opentelemetry-instrumentation` и `wrapt`. Подмена конструктора действует на процесс, включая созданные позже клиентские обработчики. Для эксперимента нужен отдельный процесс без сетевого экспорта. Вызов модели через `_request_raw` и прямой `run_turn` не создают соответствующих событий LangChain. Нужны собственные связи с ходом, допуском, повтором и SQLite. Входы, выходы, ошибки и метаданные требуют фильтрации до экспорта.

**Проверка** · T01, T03, T06, T13. Сравнить прерывание и возобновление графа с прямым запуском E на одной фикстуре. Сверить дерево с журналом, проверить закрытые маркеры в атрибутах и ошибках. Пропуск прямого хода или лишний ход ожидания исключает замену.

*В проекте* · [Граница хода](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/agents/runtime.py#L499-L548) · [Прямой запуск E](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/runner.py#L1594-L1642)  
*Apache-2.0* · [Перехват и поиск спанов](https://github.com/Arize-ai/openinference/blob/ce8459323752b7707434142fc814bdf3e13f166f/python/instrumentation/openinference-instrumentation-langchain/src/openinference/instrumentation/langchain/__init__.py#L42-L134) · [Содержимое спана](https://github.com/Arize-ai/openinference/blob/ce8459323752b7707434142fc814bdf3e13f166f/python/instrumentation/openinference-instrumentation-langchain/src/openinference/instrumentation/langchain/_tracer.py#L319-L355) · [Зависимости](https://github.com/Arize-ai/openinference/blob/ce8459323752b7707434142fc814bdf3e13f166f/python/instrumentation/openinference-instrumentation-langchain/pyproject.toml#L10-L39) · [Версия и лицензия](https://pypi.org/project/openinference-instrumentation-langchain/0.1.94/)

<a id="lib-02d"></a>

### [02d](O-02.md#oss-02) · opentelemetry-instrumentation-ollama

**Отложить.** Теряется именно та граница, которую должна измерить O-02. Менять путь отправки ради автотрассировки нельзя без новой сверки типов и тела POST. Сохранить потоковый режим выключенным. Кроме того, в версии 0.63.1 `set_model_response_attributes` подставляет ноль за отсутствующий счётчик и записывает сумму. Это нарушает O-02-T08.

В линии 0.63 OpenLLMetry `OllamaInstrumentor().instrument()` перехватывает `Client._request` и `AsyncClient._request` для стандартных вызовов SDK. На обычном пути `chat` пакет создаёт спан и собирает токены и длительность. Время до первого фрагмента предусмотрено для потокового ответа.

**Интеграция** · высокая. Python 3.12 и `ollama==0.6.5` входят в диапазон пакета. Понадобятся `opentelemetry-instrumentation` и `opentelemetry-semantic-conventions-ai`. На перехваченном пути содержимое по умолчанию попадает в атрибуты. В проекте уже есть HTTPX 0.28.1. В Stackhand `OllamaAttempt` вызывает `_request_raw` напрямую. Оставить спан U. На успехе передать код и разрешённые метки из объекта ответа до `on_finished`. Для проверки заголовков до чтения тела подходит асинхронный обработчик `response` HTTPX.

**Проверка** · T04, T06, T07, T08, T09. На `httpx.MockTransport` воспроизвести сетевой сбой и успешный повтор через `OllamaAttempt`. Ожидаются два одинаковых тела, два разных ID попытки, два спана U и ни одного автоматического `ollama.chat`. У отказа до POST отправок нет. При одном отсутствующем счётчике не выводить общий расход.

*В проекте* · [Настройка HTTPX](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/inference/codec.py#L59-L85) · [Фактический POST](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/inference/client.py#L173-L234)  
*Apache-2.0* · [Точки перехвата](https://github.com/traceloop/openllmetry/blob/b2e5d417fdde0b33f326e3261aaa817e0f20fe76/packages/opentelemetry-instrumentation-ollama/opentelemetry/instrumentation/ollama/__init__.py#L469-L568) · [Клиент Ollama](https://github.com/ollama/ollama-python/blob/v0.6.5/ollama/_client.py#L754-L823) · [Обработчики HTTPX](https://www.python-httpx.org/advanced/event-hooks/) · [Установка, данные и лицензия](https://pypi.org/project/opentelemetry-instrumentation-ollama/0.63.1/) · [Пропущенные счётчики](https://github.com/traceloop/openllmetry/blob/b2e5d417fdde0b33f326e3261aaa817e0f20fe76/packages/opentelemetry-instrumentation-ollama/opentelemetry/instrumentation/ollama/span_utils.py#L88-L111)

<a id="lib-02e"></a>

### [02e](O-02.md#oss-02) · llama.cpp и golang.org/x/sys/unix · метки TTFT

**Проверить.** Рассматривать только как изменение стендовой сборки Ollama. Штатный API не выдаёт TTFT при `stream=false`. Вызов первого токена в коде не подтверждает, что используемая модель проходит по этой ветке.

В стендовом `ChatHandler` Ollama снять время при входе через `unix.ClockGettime(unix.CLOCK_MONOTONIC, &ts)` и `ts.Nano()`. В `llama-server` вызвать `clock_gettime(CLOCK_MONOTONIC, ...)` в готовой ветке `slot.stats.n_gen == 1` после `common_sampler_accept`. Движок уже выделяет первый принятый токен до преобразования в текст. Не нужны распознавание thinking и инструментов по фрагментам, прокси или переключение внешнего `stream=false`.

**Интеграция** · высокая. Ревизия Ollama `e0e73013` из канона уже закрепляет `llama.cpp b12973` и использует `x/sys v0.50.0`. Проверить фактический путь обычной генерации и общее пространство времени Linux. При другом движке, неподтверждённых часах или неоднозначной связи оставить NULL с причиной. После согласования с Root и I в стендовой сборке провести ID через внутренний запрос Go к C++. Для подтверждённого маршрута расширить внутренние `timings` и `llamaServerTimings` полями ID и метки первого токена. В Go проверить связь и до `c.JSON` добавить обе метки с версией в служебные заголовки внешнего ответа `/api/chat`. Внутренний поток движка совместим с внешним `stream=false`. Время получения фрагмента для TTFT непригодно. Для другой ветки генерации сначала подтвердить путь данных отдельно.

**Проверка** · T09. На четырёх ролях сравнить с контролем при том же seed тело POST, типы, thinking и число попыток. Сверить обе метки с записями движка. Удалить одну, подменить ID и сменить источник часов по отдельности. Во всех трёх случаях ожидать пробел.

*В проекте* · [Версия и протокол](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/docs/canon/design/ollama-baseline.md#L10-L14) · [Приём ответа](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/inference/client.py#L179-L234)  
*MIT и BSD-3-Clause* · [Версия в Ollama](https://github.com/ollama/ollama/blob/e0e730131950d51c7a75b4381237212d9d1652e1/LLAMA_CPP_VERSION) · [Первый токен](https://github.com/ggml-org/llama.cpp/blob/b12973/tools/server/server-context.cpp#L4852-L4877) · [Часы Go и лицензия](https://pkg.go.dev/golang.org/x/sys@v0.50.0/unix#ClockGettime) · [Лицензия llama.cpp](https://github.com/ggml-org/llama.cpp/blob/b12973/LICENSE) · [Вход ChatHandler](https://github.com/ollama/ollama/blob/e0e730131950d51c7a75b4381237212d9d1652e1/server/routes.go#L3073-L3084) · [Зависимость x/sys](https://github.com/ollama/ollama/blob/e0e730131950d51c7a75b4381237212d9d1652e1/go.mod#L18) · [Лицензия Ollama](https://github.com/ollama/ollama/blob/e0e730131950d51c7a75b4381237212d9d1652e1/LICENSE) · [Структуры ответа Go](https://github.com/ollama/ollama/blob/e0e730131950d51c7a75b4381237212d9d1652e1/llm/llama_server.go#L1653-L1694) · [Внешний ответ](https://github.com/ollama/ollama/blob/e0e730131950d51c7a75b4381237212d9d1652e1/server/routes.go#L3020-L3067) · [Внутренние timings](https://github.com/ggml-org/llama.cpp/blob/b12973/tools/server/server-task.cpp#L332-L354)

<a id="lib-02f"></a>

### [02f](O-02.md#oss-02) · nvidia-ml-py · контроль нагрузки на GPU

**Проверить.** Ограничить эксперимент стендом, где нужно проверить конкурирующую нагрузку. Нулевое число посторонних процессов в отдельных замерах не доказывает полную изоляцию. Проверить соответствие фактического устройства и указанного источника измерений.

В отдельной проверке на GPU-хосте использовать `pynvml.nvmlInit()`, `nvmlDeviceGetHandleByUUID`, `nvmlDeviceGetUtilizationRates` и `nvmlDeviceGetComputeRunningProcesses`. Сверять список вычислительных процессов с ожидаемым процессом модели. Готовый доступ к устройству и вычислительным процессам избавляет от второго вызова CLI и разбора ещё одного CSV для выявления посторонней нагрузки.

**Интеграция** · средняя. Пакет `nvidia-ml-py==13.620.70` распространяется как универсальный пакет Python 3. Проверить работу на Python 3.12 непосредственно на GPU-хосте с установленными драйвером и библиотекой NVML. Для клиента зависимость не нужна. Сохранить штатный источник `nvidia_smi_l40_100ms`. Опрос видит лишь текущие процессы. Окно загрузки устройства зависит от GPU и составляет от 1/6 до 1 с. Опрос через 100 мс не даёт такой же точности. Интервалы, покрытие и цену по RD-003 по-прежнему считает I.

**Проверка** · T08, T11. Сопоставить простой, одиночную генерацию и одновременную постороннюю нагрузку на выделенном GPU. При обнаружении чужого процесса отметить затронутый интервал как сомнительный без передачи PID в спан. При неполном покрытии интервала полная цена неизвестна. Сохранить проверку только при обнаружении помех.

*В проекте* · [Существующий опрос](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/inference/gpu_sampler.py#L481-L544) · [Потеря причины пробела](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/inference/turn.py#L923-L936)  
*BSD-3-Clause для Python-обёртки, драйвер и NVML учитываются отдельно* · [Установка и лицензия](https://pypi.org/project/nvidia-ml-py/13.620.70/) · [Требования NVML](https://developer.nvidia.com/management-library-nvml) · [Устройства и процессы](https://docs.nvidia.com/deploy/nvml-api/620/api/group__nvmlDeviceQueries.html) · [Период измерения](https://docs.nvidia.com/deploy/nvml-api/620/api/structnvmlUtilization__t.html)

## [O-03. Исполнение инструментов, источники фактов и изменения на сервере](O-03.md#oss-03)

<a id="lib-03a"></a>

### [03a](O-03.md#oss-03) · openinference-instrumentation

**Взять.** Переиспользовать зависимость 02b один раз в стендовой сборке. Декоратор отдельной ручки H не охватывает поручение и терминальные действия роли. Применять функции непосредственно к очищенным данным U.

В U передать очищенные словари в `openinference.instrumentation.get_input_attributes` и `get_output_attributes` с `mime_type="application/json"`. Добавить результат при открытии и завершении существующего спана TOOL. Библиотека сериализует обе проекции и формирует четыре поля значения и MIME по соглашениям OpenInference. Один адаптер с O-02.

**Интеграция** · низкая. Общая с O-02 зависимость `openinference-instrumentation==0.1.86` для eval на Python 3.12. Нужны `openinference-semantic-conventions>=0.1.48`, `wrapt>=1.14,<3` и закреплённые OTel API и SDK. Функции работают локально без сервиса. В A и H собственные диспетчеры. U по-прежнему связывает спан с ходом и запуском, исключает повторы и фильтрует данные до сериализации. Убрать из экспорта `fixture_ref`, свободный текст ошибок и исключений.

**Проверка** · T02, T05, T10, T12, T13. Прогнать каталог 14/10/12 и два запуска с одинаковым `call_id`. Для каждого возврата на стенде ожидать один TOOL с собственным окном и исходом, без контрольных строк. В клиенте спанов нет.

*В проекте* · [Открытие и закрытие TOOL](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/journal.py#L1549-L1635) · [Итог подмены и сообщение модели](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/agents/executor.py#L1443-L1500)  
*Apache-2.0* · [Формирование атрибутов](https://github.com/Arize-ai/openinference/blob/736ffdeb2a393d3945a0556e634b80065ddf89a1/python/openinference-instrumentation/src/openinference/instrumentation/_attributes.py#L459-L515) · [Публичный API](https://github.com/Arize-ai/openinference/blob/736ffdeb2a393d3945a0556e634b80065ddf89a1/python/openinference-instrumentation/src/openinference/instrumentation/__init__.py#L123-L142) · [Зависимости](https://github.com/Arize-ai/openinference/blob/736ffdeb2a393d3945a0556e634b80065ddf89a1/python/openinference-instrumentation/pyproject.toml#L6-L34) · [Версия и лицензия](https://pypi.org/project/openinference-instrumentation/0.1.86/)

<a id="lib-03b"></a>

### [03b](O-03.md#oss-03) · tenacity

**Отложить.** Журнал должен охватывать успешный вызов и окончательный отказ. Для этого всё равно нужно наблюдать `asyncssh.connect`. Изменение политики повторов увеличит объём проверок H.

В `HostReader._connect` заменить цикл на `AsyncRetrying` со `stop_after_attempt(2)`, `wait_fixed`, явным списком повторяемых ошибок и `reraise=True`. Брать номер из `RetryCallState.attempt_number`. Убирает ручную нумерацию попыток и три одинаковые ветви ожидания перед вторым подключением.

**Интеграция** · средняя. В `uv.lock` уже есть транзитивная `tenacity==9.2.1` для Python 3.12. Прямой импорт потребовал бы объявления зависимости в H для обеих сред. Новых служб нет. Обработчик `after` обходится при успехе и исключении, для которого повтор запрещён. Для точной длительности без паузы и всех исходов всё равно нужна обёртка вокруг каждого `await asyncssh.connect`.

**Проверка** · T02, T04, T10. Сопоставить число вызовов `connect` и срабатываний `after` при немедленном успехе, отказе проверки хоста и двух отказах аутентификации. Для журнала нужны соответственно 1, 1 и 2 попытки. Ошибка разбора ключа даёт 0, таймаут чтения не вызывает повтор.

*В проекте* · [Цикл подключения H](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/handles/ssh.py#L626-L705) · [Проверка до запуска агента](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/agents/work_graph.py#L1286-L1307)  
*Apache-2.0* · [Повторы и обработчики](https://tenacity.readthedocs.io/en/latest/) · [Когда вызывается after](https://github.com/jd/tenacity/blob/4410996dd9a96864a2733ce0778bcaa112b72811/tenacity/__init__.py#L453-L469) · [События OTel](https://opentelemetry-python.readthedocs.io/en/stable/api/trace.html#opentelemetry.trace.Span.add_event) · [Версия и лицензия](https://pypi.org/project/tenacity/9.2.1/)

<a id="lib-03c"></a>

### [03c](O-03.md#oss-03) · portion

**Отложить.** В H уже есть `CoverageEvaluation` с исходными свидетельствами. Копировать только границы и пропуски до фильтра по HTTP-коду. Не строить вторую модель охвата.

Представить участки наблюдения через `portion.closedopen(start, end)`, пересекать их методом `intersection`, искать непокрытые части через `difference`. Заменяет ручные операции пересечения списков и вычисления дополнения окна в H.

**Интеграция** · средняя. Новые локальные зависимости H для обеих сред на Python 3.12 — `portion==2.6.4` и `sortedcontainers~=2.4`. Остаются разбор `open`, `advance` и `gap`, разделение потоков по источнику и входу, проверка версии, учёт точечных разрывов. Объединение смежных полуинтервалов скроет границу перезапуска читателя.

**Проверка** · T03. Сравнить два примыкающих участка с точечным разрывом и одно непрерывное чтение той же длительности. При пустом результате фильтра лишь второе доказывает ноль за всё окно. Простое объединение даст одинаковые границы.

*В проекте* · [Интервалы и разрывы H](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/handles/observations.py#L425-L566) · [Охват перед отбором HTTP-кодов](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/handles/history.py#L3202-L3245)  
*LGPL-3.0-or-later* · [Операции и смежность](https://github.com/AlexandreDecan/portion/blob/2.6.4/README.md#L246-L305) · [Зависимости и лицензия](https://github.com/AlexandreDecan/portion/blob/2.6.4/pyproject.toml#L6-L24) · [Установка и примеры](https://pypi.org/project/portion/2.6.4/)

<a id="lib-03d"></a>

### [03d](O-03.md#oss-03) · jsonpointer

**Взять.** Одна реализация нужна для адресации доказательств в трёх фазах. Отличать значение, возвращённое инструментом, от подтверждённой передачи модели. Ссылки сверять с версией данных после усечения.

Построить разрешённый путь через `path = JsonPointer.from_parts(parts).path`. После сверки `extract_replay_tool_record` и `event_id` вызвать `jsonpointer.resolve_pointer(payload, path, MISSING)` на окончательном событии после усечения. Не нужен свой разбор RFC 6901, экранирование тильды и косой черты, обход вложенных объектов и массивов.

**Интеграция** · низкая. В `uv.lock` транзитивно есть `jsonpointer==3.12`. Объявить прямую зависимость для локальной проверки защищённого журнала на Python 3.12. Работа без SSH и экспорта данных. Отдельно обработать `JsonPointerException`, `EndOfList` и маркер отсутствия, отличный от `null`. Сверить имя, запуск, окно, строгие типы через имеющийся `_strict_json_equal` и исходную строку с `ToolMessage` следующего входа роли.

**Проверка** · T12. Для фикстуры U `host.volumes_usage` путь `/result/data/0/used_pct` должен дать 45 и 81 в разных окнах. Отвергнуть чужой запуск, индекс удалённой строки, `-` в массиве и подмену числа строкой. У `HandleError` проверить `/error/code`.

*В проекте* · [Выбор точного чтения](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/journal.py#L2921-L2998) · [Два окна и показания диска](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/pytests/app/test_journal.py#L649-L738) · [Строгое сравнение](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/journal.py#L296-L309)  
*BSD-3-Clause* · [Разрешение пути и ошибки](https://python-json-pointer.readthedocs.io/en/latest/mod-jsonpointer.html) · [RFC 6901](https://www.rfc-editor.org/rfc/rfc6901.html) · [Версия и лицензия](https://pypi.org/project/jsonpointer/3.12/)

<a id="lib-03e"></a>

### [03e](O-03.md#oss-03) · hypothesis

**Взять.** В `save_server` переменная `intent` присваивается до проверки `server_id`. После `IntentMismatchError` условие при `absent` и `can_compensate` проверяет наличие намерения. Проверить чужой ID отдельно. Это риск по чтению кода. Ошибочный откат на стенде не зафиксирован.

В тестах A и U через `@given` и `strategies.lists` генерировать свидетельства входов, повторы подтверждения и последовательности отказов. Обязательные случаи T08 закрепить через `@example`. Генерирует комбинации пропусков, дубликатов и сбоев и сокращает найденную последовательность до простого воспроизводимого примера.

**Интеграция** · средняя. Добавить `hypothesis==6.177.1` только в dev для Python 3.12 с `sortedcontainers>=2.1,<3`. Использовать синтетические данные без SSH, с `settings(database=None)` для отключения базы примеров. На каждый пример нужны чистая файловая SQLite, независимое соединение, двойник установщика и счётчики вызовов. Правила допуска к записи и компенсации проверяет тест, включая завершение исходной транзакции.

**Проверка** · T06, T07, T08. При чужом `server_id`, `absent` и `can_compensate=true` ожидать ноль компенсаций. При своём намерении и доказанном отсутствии после завершённого отката БД ожидать одну. Дубликат записи первого входа не должен дать `ready` без второго.

*В проекте* · [Получение намерения и сверка](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/agents/add_graph.py#L3348-L3428) · [Условие компенсации](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/agents/add_graph.py#L3479-L3507) · [Сверка БД](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/servers.py#L1396-L1431) · [Изоляция хранилища](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/servers.py#L1335-L1354)  
*MPL-2.0* · [Генерация и обязательные случаи](https://hypothesis.readthedocs.io/en/latest/reference/api.html) · [Стратегии и сокращение](https://hypothesis.readthedocs.io/en/latest/reference/strategies.html#hypothesis.strategies.lists) · [Сохранение примеров](https://hypothesis.readthedocs.io/en/latest/tutorial/replaying-failures.html) · [Зависимости и лицензия](https://github.com/HypothesisWorks/hypothesis/blob/v6.177.1/hypothesis/pyproject.toml#L14-L45)

<a id="lib-03f"></a>

### [03f](O-03.md#oss-03) · pytest-testinfra

**Проверить.** Модуль может убрать команды и разбор вывода в независимых проверках стенда. Не допускать добавочных чтений внутри операции, повторного подключения в реплее или передачи путей в отчёт.

Для отдельной приёмки на разрешённой ВМ снять опись до и после операции через `testinfra.get_host`, `host.file` с `exists`, `mode`, `sha256sum` и `host.service` с `is_running` и `is_enabled`. Готовые проверки файлов и служб заменяют написание команд и разбор вывода на ВМ. У двойника A07 уже есть `capture_inventory()`.

**Интеграция** · средняя. Изолированная приёмка eval с `pytest-testinfra==10.2.2`, Python 3.12, `pytest>=6` и системным SSH с проверкой ключа хоста. Проверить совместимость с закреплённым pytest 9.2.0. Пути и вывод команд оставить локально. Список затронутых ресурсов, их принадлежность операции, свежесть записей и сверка с SQLite остаются за H и U. Снимок недоступного хоста не доказывает очистку.

**Проверка** · T07, T08, T09. После сбоя записи конфигурации сравнить опись с исходной и проверить сохранность заранее созданного контрольного файла. Отдельно оставить собственный ресурс и убедиться, что проверка отвергнет `failed_clean`. Включать только при совпадении с независимой описью и без утечки путей в отчёт.

*В проекте* · [Опись двойника до и после отката](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/pytests/agents/test_acceptance_lifecycle_recovery_exports_a07.py#L872-L965) · [Откат и остатки H](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/handles/lifecycle.py#L1385-L1435)  
*Apache-2.0* · [Файлы и службы](https://testinfra.readthedocs.io/en/latest/modules.html) · [Подключение по SSH](https://testinfra.readthedocs.io/en/latest/backends.html) · [Зависимости](https://github.com/pytest-dev/pytest-testinfra/blob/120da73cc217b238d09cbbcb33bffd86945eb7c6/pyproject.toml#L8-L35) · [Установка и лицензия](https://pypi.org/project/pytest-testinfra/10.2.2/)

## [O-04. Офлайн-реплей запроса на записанных ответах](O-04.md#oss-04)

<a id="lib-04a"></a>

### [04a](O-04.md#oss-04) · unittest.mock

**Взять.** Подменять объект в месте использования. После завершения фоновых задач сверить `call_count` и `await_count`. Нарушение видно, даже если проверяемый код перехватил исключение.

В тестах передать `Mock(side_effect=отсчёты)` как `utc_now`. Через `patch` подменить реальные входы модели, судьи, SSH, установщика и экспортёра на `Mock` или `AsyncMock` с исключением. Готовы конечная последовательность показаний часов, счётчики вызовов и восстановление функций после теста. Попытка учитывается и при перехваченном исключении.

**Интеграция** · низкая. Входит в Python 3.12. Тест E уже подменяет `asyncssh.connect`. Расширить подмены до сборки графа, перехватить `CodexJudgeClient.invoke` до запуска процесса. Для ID сверять назначение до выдачи значения. Сопоставление запросов и ответы оставить `TurnRunner` и `ScriptedAttemptClient`. В отчёт передавать только числа, моки хранят аргументы.

**Проверка** · T01, T05, T08, T11. На синтетике Python 3.12.16 пятый запрос четырёх отсчётов дал `StopIteration`. После перехваченной ошибки и вызова без ожидания получили `call_count=2`, `await_count=1`. В T08 у каждого входа требовать нули, в отдельных контрольных вызовах по единице.

*В проекте* · [Часы и фабрики ID](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/agents/work_graph.py#L587-L597) · [Вызов судьи](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/judge.py#L1354-L1392)  
*PSF-2.0* · [Учёт вызовов](https://docs.python.org/3.12/library/unittest.mock.html#calling) · [Ожидания](https://docs.python.org/3.12/library/unittest.mock.html#unittest.mock.AsyncMock.await_count) · [Место подмены](https://docs.python.org/3.12/library/unittest.mock.html#where-to-patch) · [Лицензия](https://docs.python.org/3.12/license.html)

<a id="lib-04b"></a>

### [04b](O-04.md#oss-04) · pytest-httpx

**Взять.** В журнал теста попадёт и запрос, который клиент превратил в обработанный таймаут. Применять в строгом реплее с нулём обращений. В 06b та же фикстура в другом тесте получает запланированные POST.

В тестах строгого повтора включить `httpx_mock` без зарегистрированных ответов. До завершения фикстуры проверить `len(httpx_mock.get_requests()) == 0`. Убирает ручной перехват стандартных синхронного и асинхронного транспортов HTTPX. Фикстура хранит попытки и проверяет неожиданные запросы при завершении.

**Интеграция** · низкая. В `dev` уже закреплены `pytest-httpx` 0.36.2, `pytest` 9.2.0 и `httpx` 0.28.1. Сохранять строгие настройки фикстуры. Только тесты E. `MockTransport`, `ASGITransport`, SSH и `requests` требуют своего контроля. Служебную ошибку с URL не выносить из защищённого контура.

**Проверка** · T03, T07, T08, T10. В отдельном тесте вызвать `httpx_mock.add_exception(httpx.ReadTimeout('test'))`, отправить синтетический POST через `AsyncHTTPTransport` и перехватить таймаут. Должна остаться одна запись. При повторе сохранённого таймаута в графе должно быть ноль записей.

*В проекте* · [Отправка и таймаут](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/inference/client.py#L181-L208) · [Сценарный счётчик](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/inference/scripted.py#L504-L507)  
*MIT* · [Установка и лицензия](https://pypi.org/project/pytest-httpx/0.36.2/) · [Транспорты](https://github.com/Colin-b/pytest_httpx/blob/0.36.2/pytest_httpx/__init__.py#L33-L69) · [Сохранение запроса](https://github.com/Colin-b/pytest_httpx/blob/0.36.2/pytest_httpx/_httpx_mock.py#L169-L198) · [Зависимости](https://github.com/Colin-b/pytest_httpx/blob/0.36.2/pyproject.toml#L26-L42)

<a id="lib-04c"></a>

### [04c](O-04.md#oss-04) · pytest-socket

**Взять.** Включить в зависимости тестов, не в приложение. Это дополнительная проверка. Системный запрет сети и явный запрет вызова судьи сохранить. Реальную проверку порта Uvicorn запускать отдельно.

Добавить `pytest-socket` 0.8.1 в `dev`. Запускать тесты повтора с `--disable-socket` без разрешённых хостов. Плагин подменяет `socket.socket`, `socket.getaddrinfo` и `socket.gethostbyname`, затем восстанавливает их. Вызовы через ранее сохранённые ссылки или `gethostbyname_ex` могут пройти мимо этой защиты.

**Интеграция** · низкая. Python от 3.10 и `pytest` от 7 совместимы с закреплёнными версиями. При необходимости `asyncio` проверить `--allow-unix-socket` в среде без доступных служебных сокетов. Исключение можно перехватить. Плагин не считает попытки и не изолирует процесс судьи. Сохранить запрет сети на уровне среды и счётчики на входах.

**Проверка** · T04, T05, T08. Проверить `socket.socket(AF_INET)` и `getaddrinfo` на синтетике. Оба должны вызвать `SocketBlockedError`. При поглощении ошибки тест всё равно должен отклонить ненулевой счётчик входа. Проверить запуск и остановку цикла `asyncio`.

*В проекте* · [Сеанс экспортёра](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/telemetry.py#L660-L674) · [Запуск процесса судьи](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/judge.py#L1379-L1392)  
*MIT* · [Параметры и лицензия](https://pypi.org/project/pytest-socket/0.8.1/) · [Границы запрета](https://github.com/miketheman/pytest-socket/blob/0.8.1/src/pytest_socket/__init__.py#L114-L151) · [Зависимости](https://github.com/miketheman/pytest-socket/blob/0.8.1/pyproject.toml#L1-L26)

<a id="lib-04d"></a>

### [04d](O-04.md#oss-04) · bagit

**Проверить.** Оставить только при сокращении собственного обхода и проверки файлов. Потребуется отдельный процесс упаковки и совместимость с загрузчиком U. Оригиналы передавать в `make_bag` нельзя.

Для нового экспорта E вызвать `bagit.make_bag(path, checksums=['sha256'])` на отдельной копии. До разбора и после повтора запускать `bagit.Bag(path).validate()` без ускоренного режима. Строит файловую опись и проверяет контрольные суммы, пропавшие и лишние файлы данных. Возвращает сведения о нарушениях через `BagValidationError`.

**Интеграция** · средняя. `bagit` 1.9.0, Python 3.12 есть в матрице тестов. `make_bag` меняет текущий каталог процесса и переносит файлы в `data/`. Упаковывать отдельно от работающего приложения, после проверки `env=eval` и удаления секретов. Обязательны независимый хэш описи, точный набор путей, запрет дублей, проверка ключей JSON и связей `seq`. В версии формата 0.97 повтор той же строки описи вызывает только предупреждение.

**Проверка** · T06, T08. Удалить `completeness.json`, добавить лишний файл, заменить байт, повторить строку описи и отдельно пересчитать её после замены `parent_call_id`. Во всех случаях требовать отказа до графа. Для последних двух нужны дополнительные проверки.

*В проекте* · [Загрузка пакета](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/replay.py#L647-L681) · [Частичный отпечаток](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/replay.py#L895-L914)  
*Общественное достояние (Public Domain)* · [API и правовой статус](https://pypi.org/project/bagit/1.9.0/) · [Перенос и формат](https://github.com/LibraryOfCongress/bagit-python/blob/v1.9.0/bagit.py#L211-L245) · [Обработка дублей](https://github.com/LibraryOfCongress/bagit-python/blob/v1.9.0/bagit.py#L695-L723) · [Python 3.12](https://github.com/LibraryOfCongress/bagit-python/blob/v1.9.0/.github/workflows/test.yml#L17-L28)

<a id="lib-04e"></a>

### [04e](O-04.md#oss-04) · langgraph-replay

**Отложить.** Проверка воспроизводимости требует пройти исходные узлы. Переименование узла не вернёт отсутствующие пути ожидания, делегации и установки.

`ReplayCheckpointer`, `ReplayCallbackHandler` и `ReplayRunner(db, graph).replay(thread_id, mode='deterministic')` из `langgraph_replay`. Для поддерживаемого графа сохраняет контрольные точки в SQLite, подменяет ответы модели и инструментов, сравнивает шаги.

**Интеграция** · высокая. Поддерживает Python 3.12. Нужны LangGraph, `langgraph-checkpoint`, `langchain-core`, FastAPI, Uvicorn и Click. Отдельная локальная БД дублирует защищённую запись E. Версия 0.1.1 требует узел `model` и собирает отдельный граф с необязательным `tools`. Штатные ожидания, делегации, квоты и переходы установки Stackhand в этот граф не входят.

**Проверка** · T01, T05, T07, T09. На синтетической записи передать граф с `orchestrator_turn` и `execute_delegate`. По коду ожидается отказ из-за отсутствия `model`. Пересмотр возможен при исполнении обоих штатных графов с остановкой на изменённом переходе.

*В проекте* · [Узлы рабочего графа](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/agents/work_graph.py#L1594-L1602) · [Узлы добавления](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/agents/add_graph.py#L3645-L3658)  
*MIT* · [API и лицензия](https://pypi.org/project/langgraph-replay/0.1.1/) · [Зависимости](https://github.com/Devendra116/agent-replay-engine/blob/f8c4a836732c17d31f7e82e7d889343e594f1b8c/packages/sdk/pyproject.toml#L5-L48) · [Обязательный узел](https://github.com/Devendra116/agent-replay-engine/blob/f8c4a836732c17d31f7e82e7d889343e594f1b8c/packages/sdk/langgraph_replay/replay.py#L509-L552) · [Сборка графа](https://github.com/Devendra116/agent-replay-engine/blob/f8c4a836732c17d31f7e82e7d889343e594f1b8c/packages/sdk/langgraph_replay/replay.py#L360-L394)

<a id="lib-04f"></a>

### [04f](O-04.md#oss-04) · pytest-agentreplay

**Отложить.** Поведение проверено именно по коду `ToolWrapper` этой версии. Для одинаковой ручки с разным окном это риск ложного совпадения. Дооснастить строгий поиск E проще, чем поддерживать ещё один формат записи.

`@agentreplay.tool` из `pytest-agentreplay` 0.2.2 и `with agentreplay.session()` через фикстуру pytest с `--agentreplay=replay` для обычных функций Python. Хранит результаты действий, выдаёт их по порядку, сообщает об исчерпании записи и умеет выявлять оставшиеся события.

**Интеграция** · высокая. Python от 3.12, дополнение `[pytest]` требует `pytest` от 8. Адаптеры OpenAI, Anthropic и Pydantic AI не охватывают штатный `AttemptClient` Ollama. Появляется вторая запись аргументов в JSONL. В `ToolWrapper` курсор сдвигается после проверки вида события, до проверки имени. Обёртка готовит аргументы, но перед выдачей результата не сопоставляет их с записанными. Придётся добавить проверку окна, родителя, запуска и вызова.

**Проверка** · T02, T04, T07, T09. Для двух вызовов одного имени подставить чужое окно и затем неверное имя. Оба случая должны остановить выдачу без сдвига позиции. По коду декоратора в первом случае возможен чужой ответ, во втором событие уже потреблено.

*В проекте* · [Выбор по запуску и вызову](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/replay.py#L802-L869) · [Проверка допуска](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/agents/local_agent.py#L420-L441)  
*Apache-2.0* · [API и лицензия](https://pypi.org/project/pytest-agentreplay/0.2.2/) · [Обёртка инструмента](https://github.com/aafre/agentreplay/blob/5c8825cc9f2f463a5d5e7124ad59d1ecab46777a/src/agentreplay/adapters/tools.py#L69-L107) · [Сдвиг позиции](https://github.com/aafre/agentreplay/blob/5c8825cc9f2f463a5d5e7124ad59d1ecab46777a/src/agentreplay/_cursor.py#L28-L69) · [Фикстура сессии](https://github.com/aafre/agentreplay/blob/5c8825cc9f2f463a5d5e7124ad59d1ecab46777a/src/agentreplay/pytest_plugin.py#L68-L79)

## [O-05. Статистика запроса, SLI и дашборд](O-05.md#oss-05)

<a id="lib-05a"></a>

### [05a](O-05.md#oss-05) · Apache ECharts

**Взять.** Один пакет закрывает графики в локальной сборке. Сохранить числовую таблицу и переход с клавиатуры. В обработчике выбирать группу по ключу в `params.data`. Индекс после обновления не идентифицирует исходную задачу.

В `echarts` 6.1 через `echarts/core` зарегистрировать `BarChart`, `LineChart`, `GridComponent`, `TooltipComponent` и `SVGRenderer`. В `setOption` передать готовые точки. В `chart.on('click', …)` брать из `params.data` ключ группы в показанном срезе. Отпадает собственная отрисовка шкал, подписей, столбцов и линий SVG, подсказок и выбора точки мышью.

**Интеграция** · низкая. Собрать пакет локально через Vite без CDN и обёртки для React. В React 19 создать график через `ref`, при смене размера вызвать `resize()`, при удалении компонента — `dispose()`. Не помещать ID задач в подписи рядов. Сервер считает R-7, формирует состав каждой группы и возвращает разрешённые строки одним типизированным GET с `no-store`. Из строки открыть шаг O-01 локально. Только в `eval` сервер сверяет пару `trace_id` и `span_id` для перехода в Phoenix.

**Проверка** · T07, T10. При 1, 2 и 9 ходах выбрать точку P95 = 8,3. Должна открыться задача с девятью ходами. Добавить запись до клика и убедиться, что она появится лишь после обновления. В клиенте проверить отсутствие внешних запросов.

*В проекте* · [Сборка интерфейса](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/frontend/package.json#L6-L28) · [Перцентили U](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/metrics.py#L313-L362) · [Доступ оператора](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/docs/canon/design/operations.md#L7-L11)  
*Apache-2.0* · [Импорт и SVG](https://echarts.apache.org/handbook/en/basics/import/) · [Выбор точки](https://echarts.apache.org/handbook/en/concepts/event/) · [Жизненный цикл](https://echarts.apache.org/handbook/en/concepts/chart-size/) · [Пакет и лицензия](https://github.com/apache/echarts/blob/master/package.json)

<a id="lib-05b"></a>

### [05b](O-05.md#oss-05) · AG Grid Community

**Проверить.** Короткому списку достаточно таблицы React. Для решения нужны замеры на полной серии и сравнение размера панели, времени открытия и навигации. Не подключать Enterprise.

В `ag-grid-react` 37 подключить `AgGridProvider` с `AllCommunityModule` из `ag-grid-community`. Передать в `AgGridReact` строки выбранной группы через `rowData`. В `onRowClicked` открыть запись по её ключу в текущем срезе. Готовы таблица, сортировка, фильтры, разбиение на страницы, клавиатурная навигация и виртуализация строк с буфером вокруг видимой области.

**Интеграция** · средняя. React 19 совместим. Для версии 37 нужен TypeScript от 5.9.3, в файле блокировки проекта ровно 5.9.3. Отдельно загружать только нужные модули Community. Если для прототипа взять весь `AllCommunityModule`, задать `suppressCsvExport: true` и `defaultColDef: { editable: false }`. Не подключать Enterprise. На вход передавать только разрешённые строки. Определить колонки, причины пропусков и доступную с клавиатуры ссылку на шаг. Фильтры таблицы сужают список для просмотра и не меняют знаменатель SLI.

**Проверка** · T02, T07, T10. Сравнить с обычной таблицей на полной серии и измерить прирост размера сборки и задержку открытия. После сортировки и фильтрации двух задач одного чата с равной длительностью должны открываться разные верные шаги. Подключать при выигрыше на длинных списках. Убедиться, что экспорт CSV и редактирование отключены.

*В проекте* · [Версия TypeScript](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/frontend/package-lock.json#L2969-L2971) · [Области и ключи](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/docs/canon/contracts/journal.md#L5-L9) · [React](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/frontend/package-lock.json#L2612-L2624) · [Vite](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/frontend/package-lock.json#L3022-L3024)  
*MIT для Community* · [Подключение](https://www.ag-grid.com/react-data-grid/getting-started/) · [Совместимость](https://www.ag-grid.com/react-data-grid/compatibility/) · [События](https://www.ag-grid.com/react-data-grid/grid-events/) · [Функции и лицензии](https://www.ag-grid.com/react-data-grid/community-vs-enterprise/) · [Экспорт CSV](https://www.ag-grid.com/react-data-grid/csv-export/) · [Виртуализация](https://www.ag-grid.com/react-data-grid/dom-virtualisation/) · [Состав Community](https://github.com/ag-grid/ag-grid/blob/latest/packages/ag-grid-community/src/allCommunityModule.ts#L51-L76)

<a id="lib-05c"></a>

### [05c](O-05.md#oss-05) · Perspective

**Отложить.** У O-05 фиксированные показатели и один серверный срез. Собственный редактор панелей не требуется. Возвращаться к этому варианту только при запросе на свободную группировку, как к замене 05a и 05b.

В `@perspective-dev/react` 5.x передать результат `worker.table()` в `PerspectiveViewer`. Задать панели через `config.panels`. Из `onClick` получить строку и настройки выбранной группы. Один компонент может заменить и графики, и таблицу, и раскладку нескольких панелей с интерактивными фильтрами и группировками.

**Интеграция** · средняя. Взять одной версии пакеты `@perspective-dev/client`, `server`, `viewer`, `react`, `viewer-charts` и `viewer-datagrid` из того же пространства имён. Оба файла WASM положить в локальную сборку Vite через `?url`. Нужны цель `esnext`, Web Worker и WebGL для графиков. Отдельный сервер не нужен. Ограничить поля и состав данных на сервере, зафиксировать конфигурацию отчёта. Для агрегированной точки связать группу с исходными строками. Пересчёт P95 по готовым перцентилям исказит результат.

**Проверка** · T04, T07, T10. Собрать изолированную панель на React 19 и Vite 6 без сети, измерить открытие и память рядом с 05a. Для 100 и 300 мс при трёх отправках сохранить P95 = 290 мс, охват 2/3 и переход к исходным строкам. При расхождении или необходимости отдавать журнал целиком отказаться.

*В проекте* · [Сборка интерфейса](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/frontend/package.json#L6-L28) · [Единицы измерения](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/docs/canon/contracts/eval-results.md#L160-L161)  
*Apache-2.0* · [Компонент React](https://perspective-dev.github.io/react/index.html) · [Событие выбора](https://perspective-dev.github.io/viewer/types/dist_esm_extensions.d.ts.PerspectiveClickEventDetail.html) · [Сборка Vite](https://perspective-dev.github.io/guide/how_to/javascript/importing.html) · [Архитектура и лицензия](https://github.com/perspective-dev/perspective)

<a id="lib-05d"></a>

### [05d](O-05.md#oss-05) · Datasette и datasette-dashboards

**Отложить.** Для доступа к живой базе и согласованной версии данных пришлось бы проектировать дополнительную проекцию. Отдельная поставка и экспериментальный плагин не дают выигрыша относительно 05a.

В `datasette` 0.65 с `datasette-dashboards` 0.8.0 описать в `metadata.yml` фильтры, SQL по панелям и блоки `metric`, `vega-lite`, `table`. Открыть `/-/dashboards`. Конфигурация заменяет разработку формы фильтров, расположения панелей, числовых карточек, графиков и таблиц.

**Интеграция** · высокая. Оба пакета поддерживают Python 3.12. Плагин устанавливается в окружение Datasette и помечен авторами выпуска 0.8.0 как экспериментальный. Для проверки использовать отдельное окружение, `default_allow_sql off` и `allow_download off`. Подготовить отдельный безопасный срез SQLite, обновлять его согласованно для всех панелей и реализовать переход к шагу. Отключить произвольный SQL и скачивание базы. Даже после этого в срез можно включать только разрешённые поля.

**Проверка** · T01, T10. На синтетическом снимке с отключённой сетью проверить контрольную неделю, пустую неделю с двумя NULL и нулём отзывов, переход к записи и запрет доступа к исходной БД. Разные версии среза на карточке и в таблице исключают замену.

*В проекте* · [Чтение отчёта U](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/metrics.py#L398-L446) · [Хранение и доступ](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/docs/canon/design/operations.md#L7-L15)  
*Apache-2.0 у обоих пакетов* · [Datasette и лицензия](https://pypi.org/project/datasette/0.65.3/) · [Плагин, API и лицензия](https://pypi.org/project/datasette-dashboards/0.8.0/) · [Настройки доступа](https://docs.datasette.io/en/stable/settings.html) · [Права на таблицы и SQL](https://docs.datasette.io/en/stable/authentication.html)

<a id="lib-05e"></a>

### [05e](O-05.md#oss-05) · Grafana OSS и frser-sqlite-datasource

**Отложить.** Связка закрыла бы визуализацию и выбор периода. Она оставляет подготовку безопасной копии и единые границы среза. Даже доступ только для чтения не ограничивает выборку безопасными полями.

Серверный плагин `frser-sqlite-datasource` 4.1.3 исполняет SQL по файлу SQLite. В ссылку панели через `__data.fields["row_key"]` можно передать ключ из той же строки. Готовы редактор панелей, выбор периода, графики, таблицы и ссылки от точки к деталям.

**Интеграция** · высокая. Нужен процесс Grafana с доступом к файлу. Для обезличенного снимка оставить `query_only`, `mode=ro` и нулевой лимит `ATTACH`. Схема поставки Stackhand прямо исключает установку Grafana. Понадобятся отдельная проекция разрешённых данных, общий снимок для разных запросов и разрешение ключа в шаг O-01. Режим чтения сам по себе не скрывает содержимое соседних таблиц.

**Проверка** · T09, T10. При пересмотре архитектуры проверить на синтетической базе обновление между чтением графика и детализации. Все строки ссылки должны относиться к одному срезу, новая запись видна лишь после обновления панели.

*В проекте* · [Выбор средств наблюдаемости](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/docs/design_doc.md#L351-L353) · [Поставка](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/docs/design_doc.md#L471-L472)  
*AGPL-3.0 у Grafana OSS, Apache-2.0 у плагина* · [SQLite и режим чтения](https://grafana.com/grafana/plugins/frser-sqlite-datasource/) · [Ссылки из строк](https://grafana.com/docs/grafana/latest/visualizations/panels-visualizations/configure-data-links/) · [Лицензия плагина](https://github.com/fr-ser/grafana-sqlite-datasource) · [Лицензия Grafana](https://grafana.com/licensing/)

<a id="lib-05f"></a>

### [05f](O-05.md#oss-05) · Langfuse с локальным развёртыванием

**Отложить.** Конфигурация запрещена дизайном. Даже в отдельном развёртывании аналитика по наблюдениям не сохранит измерения при выпадении спана. Источником остаётся SQLite.

В собственном развёртывании Langfuse от v4 доступен `GET /api/public/v2/metrics` по `observations`. В v3 нужен Metrics API v1. Группировка v2 по `traceId` ограничена выборками верхних позиций. Готовы панели задержек, токенов, стоимости, частот ошибок и фильтры по наблюдениям модели.

**Интеграция** · высокая. Для локальной установки нужны и серверные компоненты. В примере Docker Compose используются ClickHouse, PostgreSQL, Redis и MinIO. Сохраняются SQL по журналу, сверка полноты отправок, расчёт по измеренным GPU-секундам и связь с Phoenix. Потерянный при экспорте спан изменит выборку по наблюдениям.

**Проверка** · T08, T10. На синтетике исключить из экспорта одну из двух измеренных отправок, оставив обе в журнале. При 12 и 24 GPU-с по 0,50 USD/ч панель должна сохранить 36 с и 0,005 USD. Потерю связи со спаном показать отдельно.

*В проекте* · [Выбор средств наблюдаемости](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/docs/design_doc.md#L351-L353) · [Границы сред](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/config.py#L116-L149)  
*MIT для открытого ядра, каталоги EE исключены* · [Версии и ограничения API](https://langfuse.com/docs/metrics/features/metrics-api) · [Панели](https://langfuse.com/docs/metrics/features/custom-dashboards) · [Развёртывание и ресурсы](https://langfuse.com/self-hosting/deployment/docker-compose) · [Границы лицензии](https://github.com/langfuse/langfuse/blob/main/LICENSE)

## [O-06. Полный eval лидера, отложенная часть и разброс результатов](O-06.md#oss-06)

<a id="lib-06a"></a>

### [06a](O-06.md#oss-06) · RapidFuzz

**Проверить.** Библиотека снимает вычисление сходства. До включения проверить на открытых контрольных парах русские перефразировки, короткие такты и ложные совпадения. Отсутствие находок не доказывает независимость.

После `load_test_package` и `resolve_chain` сравнить каждый закрытый фрагмент с материалами подбора внутри закрытого контура. Применить `rapidfuzz.process.extract_iter` с явным `scorer=fuzz.ratio` и `score_cutoff`. До построения `choices` проверять уникальность ключа «набор, вид и ID теста или цепочки, вариант, номер такта, путь поля». Значение — последовательность нормализованных слов. Готовы оценка сходства с учётом порядка слов, отбор всех совпадений от заданного порога и возврат ключей без полной матрицы пар.

**Интеграция** · низкая. Для `rapidfuzz==4.0.0` есть колесо CPython 3.12 под Linux. Для `extract_iter` NumPy не нужен. Только у хранителя закрытого набора, без сети. Тексты и список пар остаются в закрытом контуре. E и Root разделяют семейства, проверяют ID и хэши, выделяют запросы и эталоны, фиксируют нормализацию и порог на открытых примерах. Перефразирование может остаться незамеченным. Подозрительные пары требуют ручной проверки.

**Проверка** · T02. Подмешать точную копию, такт с одной заменой слова и иной сценарий с тем же вступлением. Копия блокирует приёмку набора, изменённый такт попадает в список проверки, общее вступление не даёт автоматического отказа. Два разных задания с вариантом `default` и совпадающим путём поля должны остаться в словаре оба. Конфликт полного ключа выявить до записи.

*В проекте* · [Входы и эталоны варианта](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/package.py#L277-L299) · [Разрешение тактов](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/package.py#L1457-L1482)  
*MIT* · [Поиск по ключам](https://rapidfuzz.github.io/RapidFuzz/reference/process.html#rapidfuzz.process.extract_iter) · [Мера сходства](https://rapidfuzz.github.io/RapidFuzz/reference/fuzz.html#rapidfuzz.fuzz.ratio) · [Сборки 4.0.0](https://pypi.org/project/RapidFuzz/4.0.0/) · [Лицензия](https://github.com/rapidfuzz/RapidFuzz/blob/main/LICENSE)

<a id="lib-06b"></a>

### [06b](O-06.md#oss-06) · pytest-httpx

**Взять.** Готовая зависимость разработки проверит JSON и попытки отправки. Для побайтного контроля нужен отдельный тест `request.content`. Не смешивать в этом тесте штатный транспорт с MockTransport.

В тесте штатного транспорта I вызвать `httpx_mock.add_response(method='POST', url=url, match_json=expected, json=reply)`. Сверить число и содержимое отправок через `httpx_mock.get_requests()`. Фикстура перехватывает асинхронную отправку, сверяет тело, выдаёт ответ и фиксирует неожиданные запросы. Отдельный сервер Ollama и самописный регистратор в этом тесте не нужны.

**Интеграция** · низкая. Уже в зависимостях разработки. В `uv.lock` закреплены `pytest-httpx 0.36.2`, `pytest 9.2.0` и `httpx 0.28.1`. Подать синтетический ввод через штатный `AsyncHTTPTransport` без дополнительной подмены транспорта. Эталон всего JSON собрать независимо от сериализатора I. `match_json` использует обычное равенство Python. Дополнительно разобрать `request.content` без повторяющихся ключей и сверить типы рекурсивно по образцу `_strict_json_equal`. Семь полей и хэш проверяет E до отправки. Реальные параметры проверяются по журналу.

**Проверка** · T01, T08. Проверить в теле `model=stackhand-qwen38-27b:q8`, `options.seed` по тесту и повтору, положительную `options.temperature` и `stream=false`. На всех четырёх ролях проверить соответствие профилю 27B и плану задания. При нулевой температуре, подмене карты или неверном профиле список POST к `/api/chat` пуст. В отдельной проверке отклонить `stream=0` и `seed=11.0` при ожидаемых `false` и целом 11.

*В проекте* · [Транспорт I](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/inference/codec.py#L63-L85) · [Отправка подготовленного тела](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/inference/client.py#L181-L189) · [Строгие типы](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/journal.py#L296-L309)  
*MIT* · [Подмена и учёт запросов](https://colin-b.github.io/pytest_httpx/) · [Пакет](https://pypi.org/project/pytest-httpx/0.36.2/) · [Зависимости](https://github.com/Colin-b/pytest_httpx/blob/develop/pyproject.toml) · [Лицензия](https://github.com/Colin-b/pytest_httpx/blob/develop/LICENSE.txt) · [Сравнение JSON](https://github.com/Colin-b/pytest_httpx/blob/0.36.2/pytest_httpx/_request_matcher.py#L181-L190)

<a id="lib-06c"></a>

### [06c](O-06.md#oss-06) · petl

**Отложить.** В изолированном опыте SQLite справился и с дублем, и с подменой seed при совпавшем числе строк. Реестр E всё равно проверяет причины исключений. Для отдельного импорта выгрузок достаточно стандартного sqlite3.

В каждом наборе, срезе и цикле до сборки словаря отобрать `petl.duplicates` по `(test_id, variant, repeat)`. Строки `petl.unique` с тем же ключом сопоставить через `petl.outerjoin` с планом текущего прогона по пяти полям, добавив к тройке `test_hash` и `seed`. Явно пометить наличие записи в плане и факте. Модуль возвращает все конфликтующие строки и строит полное внешнее соединение с односторонними пропусками прямо из таблиц Python.

**Интеграция** · низкая. Резерв для автономного чтения выгрузок без загрузки в БД. `petl 1.8.2` поддерживает Python 3.12, базовые операции обходятся стандартной библиотекой. Ограничить поля ключами и признаками, для сортировки указать защищённый `tempdir`. До соединения проверить типы и непустые ключи, отложить все строки конфликтного ключа. E сверяет состав вариантов и тактов, указывает причины исключений и отдельно учитывает ожидание судьи.

**Проверка** · T03, T06, T09. На копии заменить одну плановую запись лишней и повторить другую с иным seed. Оба дубликата и обе стороны расхождения должны сохраниться, охват остаётся частичным. Выбрать только если сверка выгрузок упростится по сравнению с SQLite.

*В проекте* · [Индекс покрытия и перезапись записи](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/results.py#L3266-L3292) · [Построение плана](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/baseline_cycle.py#L1608-L1730)  
*MIT* · [Дубли](https://petl.readthedocs.io/stable/transform.html#petl.transform.dedup.duplicates) · [Внешнее соединение](https://petl.readthedocs.io/stable/transform.html#petl.transform.joins.outerjoin) · [Зависимости](https://petl.readthedocs.io/stable/install.html) · [Версия и лицензия](https://pypi.org/project/petl/1.8.2/)

<a id="lib-06d"></a>

### [06d](O-06.md#oss-06) · Inspect AI

**Отложить.** Перенос не снимает контроль ВМ, R1 и версий судьи. Дополнительно расходятся ограничения fsspec. В E сохранить исходные ответы и сверять вердикты по 06.5.

Пакет `inspect-ai` предлагает `inspect_ai.eval_set(..., log_dir=...)` для серий заданий и `inspect score --scorer` для повторной оценки сохранённого журнала Inspect. При переходе на формат Inspect готовы учёт выполненных заданий, повтор прерванных запусков и отдельная копия журнала с новыми оценками.

**Интеграция** · высокая. Python 3.12 подходит. В проверенной ветке `main` Inspect требует `fsspec<=2026.6.0`, в проекте закреплён `2026.9.0`. Для пробы потребуется отдельное окружение со своими зависимостями, включая NumPy и boto3, и локальным каталогом журналов. Нужны адаптеры заданий и журнала E, управление восстановлением ВМ и порядком 3/2/1, привязка вердиктов к тактам текущего прогона и ручная сверка R1. Автоповторы и очистку неудачных журналов нужно контролировать.

**Проверка** · T06, T10. В копиях подменить хэш рубрики, убрать критерий, затем удалить ручную отметку R1. По ключам восстановить, какой ответ остался без полной оценки. Отдельно сохранить доказанный провал состояния.

*В проекте* · [Фиксация вердикта E](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/baseline_cycle.py#L2574-L2603) · [Версия fsspec](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/uv.lock#L297-L299)  
*MIT* · [Серии и повторы](https://inspect.aisi.org.uk/eval-sets.html) · [Переоценка](https://inspect.aisi.org.uk/scoring-workflow.html) · [Зависимости](https://github.com/UKGovernmentBEIS/inspect_ai/blob/main/pyproject.toml) · [Лицензия](https://raw.githubusercontent.com/UKGovernmentBEIS/inspect_ai/main/LICENSE)

<a id="lib-06e"></a>

### [06e](O-06.md#oss-06) · promptfoo

**Отложить.** Второй раннер дублирует готовый планировщик. Совпадения числа запусков недостаточно для подтверждения полноты расписания.

В CLI `promptfoo eval --no-cache` передать каждый вариант отдельным тестом с `options.repeat` из карты E. Локальная кратность имеет приоритет над общей. Готовы разные кратности внутри одной серии и развёртывание тестов по поставщикам модели.

**Интеграция** · высокая. CLI из пакета npm потребует отдельного процесса Node.js. Для проверки использовать только изолированную синтетику с отключённой телеметрией и без внешней сети. E по-прежнему задаёт порядок этапов в R1–R3, вычисляет seed по тесту и повтору, проверяет манифест при возобновлении, управляет стендом и рассчитывает равновесные доли по тестам.

**Проверка** · T01, T02, T08. На одном сочетании промпта и подмены модели проверить три теста с двумя вариантами и кратностями 3/2/1. Требуются 6, 4 и 2 запуска по проходам с теми же ключами и порядком, что у E. Одной суммы 12 недостаточно.

*В проекте* · [Порядок этапов](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/baseline_cycle.py#L1622-L1633) · [Кратность и seed](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/baseline_cycle.py#L1814-L1838)  
*MIT* · [Кратность и кеш](https://www.promptfoo.dev/docs/configuration/test-cases/) · [Установка и Node.js](https://www.promptfoo.dev/docs/installation/) · [Телеметрия](https://www.promptfoo.dev/docs/configuration/telemetry/) · [Лицензия](https://github.com/promptfoo/promptfoo/blob/main/LICENSE)

<a id="lib-06f"></a>

### [06f](O-06.md#oss-06) · MLflow GenAI

**Отложить.** MLflow позволяет получить оценки по отдельным строкам. E уже хранит результаты для каждого задания. Импорт добавляет преобразование данных, при этом правила агрегации и контроля пропусков остаются в Stackhand.

Для оценки сохранённых ответов в `mlflow.genai.evaluate(data=rows, scorers=[...])` можно передать строки с `inputs`, `outputs` и `expectations` без `predict_fn`. Выбрать локальные детерминированные проверки. Готовый механизм собирает результаты по строкам и метрики.

**Интеграция** · высокая. Для изолированной пробы нужны локальное хранилище, синтетические записи одного прогона и преобразователь формата E. Передавать идентификаторы повтора и варианта. Отдельно сверять полный план, объединять обязательные варианты, выделять незавершённые исходы и считать равновесные доли по тестам. Закрытые материалы не переносить.

**Проверка** · T05, T06, T07. В одной синтетической серии получить 3/3 и 0/1. Проверить 50 % по тестам и 75 % по парам. Удалить один обязательный результат. Полная доля неизвестна, в отчёте остаётся причина пропуска. Проверить порог и отсутствие обращений к модели.

*В проекте* · [Результаты по повторам](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/results.py#L3418-L3460) · [Вес каждого теста](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/results.py#L3461-L3516)  
*Apache-2.0* · [Оценка сохранённых ответов](https://mlflow.org/docs/latest/api_reference/python_api/mlflow.genai.html#mlflow.genai.evaluate) · [Локальная установка](https://mlflow.org/docs/latest/self-hosting/) · [Зависимости](https://raw.githubusercontent.com/mlflow/mlflow/master/pyproject.toml) · [Лицензия](https://github.com/mlflow/mlflow/blob/master/LICENSE.txt)

## [O-07. Разбор каждого провала и расследование инцидентов](O-07.md#oss-07)

<a id="lib-07a"></a>

### [07a](O-07.md#oss-07) · Jinja2

**Взять.** Достаточно уже подключённого шаблонизатора. До генерации сверить значения с E, после неё проверить ссылки и количество оснований. Явный null требует причины.

В `jinja2.Environment(undefined=StrictUndefined, loader=...)` загрузить доверенные шаблоны через `get_template`. Вызывать `Template.render` для каждого случая, индекса, §9.4–9.5 и отдельной хронологии инцидента. Общие макросы таблиц, ссылок и блоков доказательств заменяют отдельную сборку строк Markdown для каждого вида отчёта.

**Интеграция** · низкая. `jinja2==3.1.6` уже в зависимостях, MarkupSafe есть в lock. Локальная генерация на Python 3.12. У открытой сборки нет доступа к закрытым каталогам. Клиентский разбор остаётся на месте. Подготовить отсортированные строки из проверенных данных E. Экранировать Markdown по месту вставки, проверять цели ссылок и требовать причину для явного `null`. Авторские выводы хранить отдельно.

**Проверка** · T01, T05, T07, T09. Перемешать входные строки и пересобрать дважды. При одинаковых исходных данных байты совпадают, нарушение абсолютного порога и провал `system` видны вместе. Удаление выводимого поля или причины при `null` останавливает сборку.

*В проекте* · [Состав сводки E](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/results.py#L3880-L3909) · [Ручная сборка таблицы](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/admission.py#L653-L678)  
*BSD-3-Clause* · [Шаблоны](https://jinja.palletsprojects.com/en/stable/api/) · [Отсутствующие поля](https://jinja.palletsprojects.com/en/stable/api/#jinja2.StrictUndefined) · [Установка](https://jinja.palletsprojects.com/en/stable/intro/) · [Лицензия](https://jinja.palletsprojects.com/en/stable/license/)

<a id="lib-07b"></a>

### [07b](O-07.md#oss-07) · Pydantic · открытая строка закрытого случая

**Взять.** Проверка одной строки на тип и отсутствие дополнительных полей не обнаружит подмену ID или допустимого итога. Пропускать только разрешённое сочетание. Скрытие входа в тексте ошибки не делает безопасным вывод `.errors()`.

В отдельной `pydantic.BaseModel` задать `ConfigDict(strict=True, extra='forbid')`. Передать разрешённые пары ID и итога в `model_validate(..., context=...)`. В `@model_validator(mode='after')` проверить пару по `info.context`, без реестра отклонить. Выдать `model_dump(include={'public_id','outcome'})`. Библиотека проверяет обязательность полей, типы, перечень допустимых итогов и посторонние поля. Готова сериализация с явным списком полей для передачи генератору.

**Интеграция** · низкая. `pydantic==2.14.4` уже в lock. Проверять новый словарь внутри закрытого процесса. В открытый журнал не передавать ввод и подробности `ValidationError`, включая `.errors()`. Хранитель утверждает реестр, разделяет права, учитывает раскрытые семейства и исключает их из следующего независимого среза. Доступ к реестру и проверка членства остаются в закрытой части.

**Проверка** · T08. Подать разрешённую пару, затем лишнее поле, маркер внутри ID, чужой итог и пустой контекст. В открытые файлы проходит только первая строка. Проверить ссылки, подписи и лог отказа.

*В проекте* · [Поля закрытой ведомости](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/baseline_cycle.py#L1923-L1936) · [Действующий фильтр секретов](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/baseline_cycle.py#L322-L343)  
*MIT* · [Конфигурация](https://pydantic.dev/docs/validation/latest/api/pydantic/config/) · [Валидаторы и контекст](https://pydantic.dev/docs/validation/latest/concepts/validators/) · [Выбор полей](https://pydantic.dev/docs/validation/latest/concepts/serialization/) · [Лицензия](https://github.com/pydantic/pydantic/blob/main/LICENSE)

<a id="lib-07c"></a>

### [07c](O-07.md#oss-07) · markdown-it-py

**Взять.** В тестах нужна независимая проверка конечного документа. Модуль заменяет регулярные выражения для структуры таблиц. Он не является фильтром закрытых данных.

После записи вызвать `MarkdownIt("commonmark").enable("table").parse(text)`. В плоском потоке выделить строки от `tr_open` до `tr_close` и ячейки внутри. У `inline` обойти `children`. Из `link_open` читать `attrGet("href")`, у `image` — `attrGet("src")`. Готов разбор Markdown в ячейки, подписи и ссылки с учётом экранирования. Уходит собственный парсер таблиц и ссылок на регулярных выражениях.

**Интеграция** · средняя. Новая зависимость только для проверок на Python 3.12. Для `markdown-it-py` 4.4 нужен `mdurl`. Локально разбирать файлы каждого уровня доступа отдельно, без переходов по URL и без рендеринга HTML. Сверить через `Counter` полные ключи документов и вложенных оснований в обе стороны с `raw_records` после устранения повторов доставки. Проверить пути, исходный текст, HTML и неиспользованные определения ссылок отдельно.

**Проверка** · T01, T08, T09. В одном из двух документов заменить критерий дублем другого, в индексе изменить только цель ссылки, в корректной ячейке оставить экранированный разделитель. Проверка выявляет обе подмены без ложного срабатывания на ячейке.

*В проекте* · [Исходные записи и свёртки](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/results.py#L1083-L1099) · [Потеря различий при равном статусе](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/results.py#L2147-L2158)  
*MIT* · [Разбор таблиц](https://pypi.org/project/markdown-it-py/) · [Токены](https://markdown-it-py.readthedocs.io/en/latest/api/markdown_it.token.html) · [Зависимости](https://github.com/executablebooks/markdown-it-py/blob/master/pyproject.toml) · [Лицензия](https://github.com/executablebooks/markdown-it-py/blob/master/LICENSE) · [Строки и ячейки](https://github.com/executablebooks/markdown-it-py/blob/master/markdown_it/rules_block/table.py#L212-L235)

<a id="lib-07d"></a>

### [07d](O-07.md#oss-07) · Inspect Scout

**Отложить.** В MR-1e оба значения находятся в одном сообщении. Поиск не заменяет проверку поля и интервала по 07.2. Для пропущенных действий по-прежнему требуется доказательство полноты выгрузки.

Преобразовать наблюдения в `inspect_scout.Transcript`. Через `@scanner` и `grep_scanner` искать признаки ошибок в сообщениях и событиях, затем читать результаты `scan` через `scan_results_df`. Готовы пакетный поиск по стенограммам, ссылки на найденные сообщения и события, просмотр результатов и проверка сканера по ручной разметке.

**Интеграция** · высокая. `inspect-scout` 0.7 подходит для Python 3.12. Добавляет Inspect AI, Inspect SWE, DuckDB, pandas и PyArrow. Для опыта достаточно локального поиска на стенде без модели. Файлы Parquet с результатами требуют защиты. Нужны преобразование событий U, привязка к исходным ID и повтору, сверка поля и позиции цитаты, полноты диапазона и правил E. Оценку R1 и Markdown по каждому незачёту придётся собирать отдельно.

**Проверка** · T02, T03, T08. На копии MR-1e заменить интервал [93,107) на [282,296), затем удалить событие делегации с разрывом последовательности. Сканер должен отличить чужой том и вернуть неполноту. Если это делает только адаптер E, отдельный движок не нужен.

*В проекте* · [Поиск подстрок в передаче](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/replay.py#L1378-L1398) · [Условия доказательства полноты](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/results.py#L802-L820)  
*MIT* · [Поиск и ссылки](https://meridianlabs-ai.github.io/inspect_scout/grep_scanner.html) · [Импорт](https://meridianlabs-ai.github.io/inspect_scout/db_importing.html) · [Сканирование и результаты](https://meridianlabs-ai.github.io/inspect_scout/) · [Зависимости и лицензия](https://github.com/meridianlabs-ai/inspect_scout/blob/main/pyproject.toml)

<a id="lib-07e"></a>

### [07e](O-07.md#oss-07) · PostmortemForge

**Отложить.** Даже при точных отметках времени нужны корреляция по задаче и проверка восстановления SQLite. Изменение метрики и откат сами по себе этого не доказывают. Хронологию формировать в 07a.

Локальные команды `postmortemforge timeline` и `postmortemforge draft` принимают выгрузки журнала, метрики и развёртываний вместе с настройкой часов. Выравнивает время источников, строит хронологию, выделяет всплески ошибок и выдаёт черновик Markdown со ссылками на строки исходных файлов.

**Интеграция** · средняя. В `pyproject.toml` указана версия 0.6.0. Установка из исходников, Python от 3.11, без сторонних зависимостей исполнения. Пути и выдержки сохранять в исходном контуре. Нужны преобразование SQLite и резервного JSON, привязка по задаче и области, оценка неизвестного масштаба по O-05, проверка контрольного запроса. У отказа SQLite может не быть развёртывания или отката.

**Проверка** · T07. Сохранить одну строку `system.error.fallback`, разрыв журнала и спад метрики до отката. До успешной записи нового запроса восстановление остаётся неподтверждённым. Отсутствующий ID ошибки не восстанавливается по времени.

*В проекте* · [Резервная запись без ID](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/journal.py#L2845-L2875) · [Окно и незакрытые сессии](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/app/metrics.py#L398-L423)  
*MIT* · [Команды и пример корреляции](https://github.com/smartsmiledev/PostmortemForge) · [Версия и среда](https://github.com/smartsmiledev/PostmortemForge/blob/main/pyproject.toml) · [Лицензия](https://github.com/smartsmiledev/PostmortemForge/blob/main/LICENSE)

<a id="lib-07f"></a>

### [07f](O-07.md#oss-07) · Allure Report 3

**Отложить.** При совпадающей идентичности ранние попытки могут оказаться внутри последнего результата. Добавление `repeat` в параметры решает группировку, но не заменяет письменный разбор.

Выгрузить результаты E в формат Allure и запустить `allure generate <каталог>` с плагином Awesome. Передать вариант и номер повтора как параметры, участвующие в идентификации теста. Готовы HTML-отчёт с навигацией по тестам, группировка дефектов по категориям и просмотр предыдущих попыток.

**Интеграция** · средняя. Отдельный пакет npm `allure` 3 на Node.js. Для локального опыта использовать заранее установленную версию и явный каталог безопасных результатов. Без указанного пути и настройки возможен автоматический сбор из нескольких каталогов `allure-results`. Потребуются преобразование результатов E, отдельный учёт тактов и критериев, сверка R1, генерация Markdown и расчёты 3/2/1. Содержимое вложений необходимо ограничивать до выгрузки.

**Проверка** · T01, T09. Загрузить два незачёта и один зачёт одного варианта в одном запуске с одинаковыми параметрами, затем добавить `repeat`. После разделения нужны три исхода, два документа и отдельные основания. HTML без этих документов не закрывает фазу.

*В проекте* · [Ключ и единицы метрик](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/docs/canon/contracts/eval-results.md#L87-L89) · [Ручная проверка R1](https://github.com/Pavel-pers/stackhand-project/blob/1fef2958c5edef33e4422d2667ca755491ddd9cc/stackhand/eval/baseline_cycle.py#L2055-L2082)  
*Apache-2.0* · [Установка и Awesome](https://github.com/allure-framework/allure3) · [Каталоги результатов](https://allurereport.org/docs/v3/generate-report/) · [Группировка повторов](https://allurereport.org/docs/history-and-retries/) · [Лицензия](https://github.com/allure-framework/allure3/blob/main/LICENSE.txt)

# Stackhand

Stackhand помогает инженеру подключить Linux-сервер по SSH, задать вопрос о его состоянии на русском языке и проверить ответ по данным телеметрии и журналов.

## Архитектура репозитория

- `stackhand/agents/` — мультиагентные графы LangGraph (рабочий диалог и подключение сервера), промпты и валидация вызовов
- `stackhand/handles/` — 36 типизированных read-only ручек, SSH-транспорт (`asyncssh`), тулкит-коллекторы Telegraf и жизненный цикл хоста
- `stackhand/inference/` — клиент локального инференса Ollama, детерминированный GGUF-токенизатор, контроль контекстного окна и верификация стенда
- `stackhand/app/` — FastAPI-бэкенд, SQLite/SQLAlchemy журнал и реестр серверов, SSE-поток, операторский API (`/operator`)
- `stackhand/observability/` — безопасные логи, OpenTelemetry/OpenInference/Phoenix трейсинг, строгий офлайн-реплей (`O-04`) и разбор отказов (`O-07`)
- `stackhand/eval/` — оценочный харнесс (`stackhand-eval`), судья, матрица повторов `3/2/1` и отложенный holdout
- `stackhand/sandbox/` — сервис управления тестовыми стендами (`stackhand-sandbox`)
- `frontend/` — React/TypeScript/Vite SPA (клиентский чат и операторский дашборд `/operator`)
- `frontend-sandbox/` — React/TypeScript/Vite веб-панель управления песочницей (`:8090`)
- `models/inference/` — зафиксированные `Modelfile`, `SHA256SUMS` и отчёты стенда
- `tests/`, `tests_holdout/`, `runs/` — замороженные наборы проверок и опубликованные артефакты прогонов
- `pytests/` — модульные, контрактные и интеграционные автотесты

## Быстрый старт

### Python-окружение

```bash
uv sync --extra dev
```

### Основные команды

```bash
# Веб-сервер Stackhand (http://127.0.0.1:8000, дашборд оператора — /operator)
uv run stackhand-server --help

# Песочница управления стендами (http://127.0.0.1:8090)
uv run stackhand-sandbox --help

# Оценочный харнесс
uv run stackhand-eval --help
```

### Сборка фронтендов

```bash
cd frontend && npm ci && npm run build && npm test
cd frontend-sandbox && npm ci && npm run build && npm test
```

### Проверки кода и тесты

```bash
uv run ruff check stackhand pytests
uv run mypy stackhand pytests
uv run pytest -m "not live"
```

## Документация

- [Оглавление документации](docs/README.md) и [дизайн продукта](docs/design_doc.md)
- [Карта канона и владельцы контрактов](docs/canon/README.md)
- [Планы реализации групп](docs/plans/README.md)
- [Каталог проверок](docs/evaluation/README.md), [тесты](tests/README.md) и [макеты интерфейса](docs/mockups/README.md)
- [Эксплуатация сервера](stackhand/app/OPERATIONS.md) и [песочница](stackhand/sandbox/SANDBOX.md)

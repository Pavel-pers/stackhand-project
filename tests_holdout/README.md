# Закрытый holdout-набор E2E (`tests_holdout/`)

Отдельный git-версионированный каталог закрытой проверки (`closed_holdout`, реестр `holdout-e2e-v1`).
Содержит 8 оригинальных реалистичных E2E-сценариев российского СМБ-администрирования
(`7 working_e2e` + `1 add_server_e2e`, по 1 варианту `default`, расписание `3×` -> **24 плановых прогона**: `R1=8, R2=8, R3=8`).

## Состав сценариев

| № | `test_id` | Фаза | Стенд | `repeats` |
| --- | --- | --- | --- | --- |
| 1 | `holdout/e2e/ambiguous-chat/01-jargon-clarify-then-diagnose` | `work_chat` | `M` | `3` |
| 2 | `holdout/e2e/disk-investigation/01-filling-disk-and-dumps` | `work_chat` | `M` | `3` |
| 3 | `holdout/e2e/docker/01-worker-oom-restarts` | `work_chat` | `M` | `3` |
| 4 | `holdout/e2e/monitoring-gap/01-stale-history-and-live-check` | `work_chat` | `M` | `3` |
| 5 | `holdout/e2e/onboarding/01-wrong-description-remark-confirm` | `add_server` | `I` | `3` |
| 6 | `holdout/e2e/partial-scope/01-restart-and-check-health` | `work_chat` | `M` | `3` |
| 7 | `holdout/e2e/security-audit/01-gw-ssh-and-service-audit` | `work_chat` | `M` | `3` |
| 8 | `holdout/e2e/web-tls/01-http503-and-expiring-cert` | `work_chat` | `M` | `3` |

## Инварианты изоляции

- Полная независимость от замороженного открытого набора `tests/` (`0` совпадений по `test_id`, `test_hash` и n-граммам).
- Автоматическая fail-closed проверка деконтаминации `check_holdout_contamination(...)` перед планированием и запуском.
- Все синтетические потоки Telegraf v1 соответствуют контракту `history_gen.validate_observation_line` и `SOURCES_BY_NAME`.
- Нулевое содержание локальных путей, реальных публичных IP-адресов и секретов.

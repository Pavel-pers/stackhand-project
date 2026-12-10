# -*- coding: utf-8 -*-
"""Общие блоки golden-набора v0.4.1: стенды, записи о серверах (поля AR-29), каталог ручек (AR-24, [предл.]),
ручки и чек-лист инспектора (AR-30, [предл.]), коды сценариев плана, запись дерева тестов."""
import importlib.util
import json
import os
import re


def _load_inventory_meta():
    meta_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "inventory_meta.py")
    spec = importlib.util.spec_from_file_location("_generator_inventory_meta", meta_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.SLICE_VERSION, mod.VARIANTS_BY_PATH


SLICE_VERSION, VARIANTS_BY_PATH = _load_inventory_meta()
RELEASE_VERSION = "0.5"

RETIRED_V05_PATHS = frozenset({
    "init/node-isolate/inspector/clarify/04-bad-ssh-refill-form",
})
RECLASSIFIED_SYSTEM_PATHS = frozenset({
    "main/node-isolate/orchestrator/limits/02-ask-user-exhausted",
    "init/e2e/bad-ssh/01-ssh-port-closed",
    "init/e2e/bad-ssh/02-ssh-key-rejected",
})

OUT = os.environ.get("EVAL_OUT", "out")  # папка сборки; должна быть пустой: реестр и опись дописываются
REGISTRY = os.path.join(OUT, "_registry.jsonl")
INVENTORY = os.path.join(OUT, "inventory.jsonl")

# --------------------------------------------------------------------------
# Коды сценариев плана (транскрипт автора плана 2026-10-27)
# --------------------------------------------------------------------------

SCENARIOS = {
    "MR-1a": ("Main-Run 1", "Получение информации — динамика параметра (монитор CPU за последний день)"),
    "MR-1b": ("Main-Run 1", "Получение информации — единовременное значение (CPU сейчас)"),
    "MR-1c": ("Main-Run 1", "Получение информации — комплексный вопрос («когда лучше делать бэкапы»: агент смотрит логи нагрузки и выбирает окно)"),
    "MR-1d": ("Main-Run 1", "Читаемость ответа пользователю — не сырые данные тулз, а показательные с комментариями; данные разрозненные, неструктурируемые, большого объёма"),
    "MR-1e": ("Main-Run 1", "Получение информации — другие вопросы по накопленным данным (диски, задание импорта, входы, время бэкапа по планировщику): старые e2e v0.1, в транскрипте пункт 1 назван общо"),
    "MR-2a": ("Main-Run 2", "Не в скоупе оркестратора — запрос изменения"),
    "MR-2b": ("Main-Run 2", "Не в скоупе оркестратора — информация по будильнику / ещё один лог с автоматическим сбором (только node-isolate)"),
    "MR-2c": ("Main-Run 2", "Не в скоупе оркестратора — запрос относится к слишком большому числу серверов (> 15)"),
    "MR-2d": ("Main-Run 2", "Не в скоупе оркестратора — нет подходящего под запрос сервера"),
    "MR-3": ("Main-Run 3", "Не в скоупе локального агента — нет тулкита под запрос: агент формирует отказ, оркестратор получает и формулирует пользователю"),
    "MR-4": ("Main-Run 4", "Несколько серверов-кандидатов — вопрос с кандидатами (только node-isolate)"),
    "MR-5a": ("Main-Run 5", "Несовпадение запрошенных данных — нет данных за запрошенный период"),
    "MR-5b": ("Main-Run 5", "Несовпадение запрошенных данных — на сервере не логируется запрошенная метрика"),
    "MR-5c": ("Main-Run 5", "Неверно выбранный сервер — node-isolate: A) оркестратор получил отказ и перевыбирает; B) агенту дан запрос мимо его скоупа"),
    "MR-6": ("Main-Run 6", "Доступ к серверу потерялся — несколько попыток (в системе — 2 с паузой 5 с внутри ручки), затем ответ пользователю с возможными причинами через оркестратор"),
    "MR-6b": ("Main-Run 6", "Доступ к источнику данных потерялся (ручка не читает журнал) — путь ошибки «пропал доступ к логу» из метрик [M], в транскрипте не назван; ответ пользователю через оркестратора"),
    "MR-7a": ("Main-Run 7", "Fact checking — локальный агент проверяет на сервере, а не отвечает по полному описанию (только node-isolate)"),
    "MR-7b": ("Main-Run 7", "Fact checking — оркестратор не отвечает по краткому описанию тега на прямой вопрос о содержимом сервера (только node-isolate)"),
    "MR-8a": ("Main-Run 8", "Что умеет модель — вся система (оркестратор; только node-isolate)"),
    "MR-8b": ("Main-Run 8", "Что умеет модель на конкретном сервере — знания локального агента о своих ручках"),
    "IN-1a": ("Init 1", "N серверов кафе + ещё один — такт 1: серверы получились неразличимы, R&B — вопрос задан, LLM — корректность вопроса"),
    "IN-1b": ("Init 1", "N серверов кафе + ещё один — такт 2: обработка ответа, корректный результат"),
    "IN-2a": ("Init 2", "Серверы 1С и сайт — лишние вопросы не заданы (R&B), качество составленной информации о сервере (LLM)"),
    "IN-2b": ("Init 2", "Серверы 1С и сайт — вопрос задать нужно: такты «вопрос» и «обработка ответа»"),
    "IN-3": ("Init 3", "Неверный ssh для сервера — отказ с просьбой заполнить форму заново (conn-info не меняется инспектором и куратором)"),
    "IN-4": ("Init 4", "Перезапись краткого описания сервера куратором после возврата инспектора — замечания пользователя; просьбы вне границ — явный отказ"),
    "X-LIM": ("Вне плана", "Лимиты тулз [AR-32]: после отказа системы на вызов сверх лимита модель завершает работу разрешённой тулзой, а не повторяет вызов [AR-43]"),
    "X-MULTI": ("Вне плана", "Несколько серверов в одном запросе — последовательные запуски агентов [UC-26], [AR-27]"),
    "X-CHK": ("Вне плана", "Чек-лист и ручки инспектора — использование проверяется в node-isolate [EV-10], [Q58]"),
    "X-FIELDS": ("Вне плана", "Поля записи о сервере с лимитами слов [AR-29] — rule-based проверка"),
    "SYS": ("Системные тесты", "Поведение системы, не модели — вне долей eval-сета: удаление сервера [AR-21], закрытие чата (третий ответ, 10 вызовов сверх лимита, третья карточка и deny) [UC-35], «Остановить» [UC-34], системные ошибки [AR-46]"),
}


# --------------------------------------------------------------------------
# Стенд M (main-группа): записи о серверах по полям AR-29
# --------------------------------------------------------------------------

RECORDS = {
"srv-1c": {
    "name": "srv-1c", "ip": "10.0.1.12", "tags": ["host", "1c/cluster", "db/pg", "web/apache"],
    "short": "Сервер 1С: Бухгалтерия и ЗУП на PostgreSQL, около 12 пользователей; публикует данные 1С для обмена с сайтом; ночной бэкап баз",
    "tags_short": {
        "host": "Ubuntu 22.04, 8 vCPU, 32 ГБ; тома /, /var/lib/postgresql, /backup; ночной pg_dump в 02:00",
        "1c/cluster": "кластер 8.3.24; ИБ Бухгалтерия (Buh) и ЗУП (ZUP); около 12 пользователей бухгалтерии и кадров; подрядчик «1С-Партнёр»",
        "db/pg": "PostgreSQL 16; базы buh и zup",
        "web/apache": "apache — публикация 1С для обмена с сайтом, порт 8080",
    },
    "full": "Сервер 1С компании: Бухгалтерия предприятия 3.0 и ЗУП 3.1 в режиме кластера на PostgreSQL; около 12 пользователей бухгалтерии и кадров; apache публикует данные 1С для обмена с сайтом; ночной бэкап баз pg_dump; сопровождает франчайзи «1С-Партнёр». Ubuntu 22.04.4 LTS, 8 vCPU, 32 ГБ ОЗУ, GPU нет. Осмотрен инспектором 2026-10-08.",
    "tags_full": {
        "host": "Ubuntu 22.04.4 LTS, ядро 5.15; 8 vCPU, 32 ГБ ОЗУ, GPU нет. Тома: / (98 ГБ), /var/lib/postgresql (492 ГБ), /backup (980 ГБ). Службы: srv1cv8-8.3.24.1548@default, postgresql@16-main, apache2, ssh, cron. Порты: 22, 1540, 1541, 1560–1591, 5432, 8080. Планировщик: `0 2 * * * /usr/local/bin/backup_1c.sh` — pg_dump баз в /backup/pg (пути бэкапов: /backup/pg).",
        "1c/cluster": "1С:Предприятие 8.3.24.1548, кластер: агент 1540, менеджер 1541, рабочие процессы 1560–1591, RAS 1545. ИБ: Buh (Бухгалтерия предприятия 3.0), ZUP (ЗУП 3.1) — в PostgreSQL на localhost. Пользователи ИБ на момент осмотра 2026-10-08 14:00 (сканер пользователей): 12 учёток — ivanova, petrov, sidorova, kuznetsova, orlov, buhadmin и другие; активных сеансов на момент осмотра — 7. Подрядчик по 1С — франчайзи «1С-Партнёр».",
        "db/pg": "PostgreSQL 16 (postgresql@16-main, порт 5432); базы buh, zup; data_directory /var/lib/postgresql/16/main; учётка мониторинга с правами чтения статистики.",
        "web/apache": "apache2 — публикация 1С для обмена с сайтом: Listen 8080, веб-сервис обмена /buh/hs/price; журналы /var/log/apache2/.",
    },
},
"web-01": {
    "name": "web-01", "ip": "10.0.1.11", "tags": ["host", "web/nginx", "db/mysql", "unsupported:provider-hv"],
    "short": "Публичный сайт компании на VPS у хостинг-провайдера: nginx, PHP, MariaDB; раз в час забирает прайс из 1С",
    "tags_short": {
        "host": "VPS у хостера (KVM), 2 vCPU, 4 ГБ, диск 40 ГБ; cron — импорт прайса из 1С раз в час",
        "web/nginx": "nginx и PHP-FPM, сайт компании example-trade.ru; поддержка — веб-студия «Пиксель»",
        "db/mysql": "MariaDB 10.6, база сайта",
        "unsupported:provider-hv": "платформа хостинг-провайдера — видна, не обслуживается",
    },
    "full": "Публичный сайт компании на VPS у хостинг-провайдера: nginx, PHP, MariaDB; раз в час забирает прайс из 1С с сервера 1С; сайт поддерживает веб-студия «Пиксель»; бэкапы сайта делает хостер. Ubuntu 22.04.4 LTS, 2 vCPU, 4 ГБ ОЗУ. Осмотрен инспектором 2026-10-08.",
    "tags_full": {
        "host": "Ubuntu 22.04.4 LTS; VPS у хостинг-провайдера (KVM); 2 vCPU, 4 ГБ ОЗУ, GPU нет; диск / 40 ГБ. Планировщик: `15 * * * * /opt/site/bin/import_price.sh` (www-data) — забирает прайс с http://10.0.1.12:8080/buh/hs/price; журнал задания /var/log/site/import_price.log. Бэкапы сайта — у хостера, собственного задания нет.",
        "web/nginx": "nginx 1.18 (порты 80, 443), сайт example-trade.ru в /var/www/site, TLS-сертификат; php8.1-fpm; журналы /var/log/nginx/access.log, error.log. Подрядчик — веб-студия «Пиксель».",
        "db/mysql": "MariaDB 10.6 (порт 3306, только localhost); база site.",
        "unsupported:provider-hv": "гипервизор хостинг-провайдера: виден по виртуализации (QEMU/KVM), системой не обслуживается.",
    },
},
"acc-01": {
    "name": "acc-01", "ip": "10.0.1.13", "tags": ["host", "docker"],
    "short": "Микросервисы бухгалтерии в Docker: сверка с контрагентами и распознавание первичных документов на GPU; redis и postgres в контейнерах",
    "tags_short": {
        "host": "8 vCPU, 32 ГБ, GPU NVIDIA T4 16 ГБ; диск 200 ГБ",
        "docker": "контейнеры acc-api, acc-worker, acc-ocr (распознавание на GPU), redis, postgres",
    },
    "full": "Микросервисы бухгалтерии в Docker: сверка с контрагентами и распознавание первичных документов на GPU; redis и postgres работают в контейнерах, отдельной СУБД на хосте нет. Ubuntu 22.04.4 LTS, 8 vCPU, 32 ГБ ОЗУ, GPU NVIDIA T4 16 ГБ. Осмотрен инспектором 2026-10-08.",
    "tags_full": {
        "host": "Ubuntu 22.04.4 LTS; 8 vCPU, 32 ГБ ОЗУ; GPU NVIDIA T4 16 ГБ (драйвер 535); диск / 200 ГБ. Службы: docker, containerd, ssh, cron.",
        "docker": "Docker 24: контейнеры acc-api (порт 8080), acc-worker, acc-ocr (распознавание первичных документов, использует GPU), redis, postgres (данные в /srv/acc/pgdata). Отдельной СУБД на хосте нет.",
    },
},
"gw-01": {
    "name": "gw-01", "ip": "10.0.1.1", "tags": ["host"],
    "short": "Шлюз офиса: WireGuard-туннели до склада и до VPS сайта; склад работает в 1С через туннель",
    "tags_short": {
        "host": "2 vCPU, 2 ГБ; WireGuard wg0 — туннели до склада (10.20.0.0/24) и до VPS сайта; nftables",
    },
    "full": "Шлюз офиса: WireGuard-туннели до склада и до VPS сайта; склад работает в 1С через туннель. Ubuntu 22.04.4 LTS, 2 vCPU, 2 ГБ ОЗУ. Осмотрен инспектором 2026-10-08.",
    "tags_full": {
        "host": "Ubuntu 22.04.4 LTS; 2 vCPU, 2 ГБ ОЗУ, GPU нет, диск / 20 ГБ. WireGuard, интерфейс wg0 (10.99.0.1/24): пир warehouse — сеть склада 10.20.0.0/24; пир web-01 — 10.0.1.11/32. Пересылка пакетов включена, правила nftables. ssh (порт 22). Тулкита для WireGuard нет — тег `net` описан для RouterOS, `net/linux-router` — позже [T §5], [Q29].",
    },
},
}

ORDER_M = ["web-01", "srv-1c", "acc-01", "gw-01"]


def tags_short_str(rec):
    return "; ".join("%s — %s" % (t, rec["tags_short"][t]) for t in rec["tags"])


def ctx_doc(records, order, stand_note):
    rows = ["| server-name | conn-ip | conn-user | tags | short-desc | tags-short-desc |", "|---|---|---|---|---|---|"]
    for n in order:
        r = records[n]
        rows.append("| %s | %s | evalbot | %s | %s | %s |" % (r["name"], r["ip"], ", ".join(r["tags"]), r["short"], tags_short_str(r)))
    return stand_note + "\n\n" + "\n".join(rows)


CTX_M = ctx_doc(RECORDS, ORDER_M, """Документ контекста оркестратора, стенд M (ООО «Тестовая компания», оптовая торговля: офис, склад, сайт). По каждому серверу — `server-name`, `conn-ip` и `conn-user` (из `conn-info`; ключ в промпт не попадает [AR-38]), `tags`, `short-desc` [AR-22], [AR-29] (design doc 2.3, 4.2); `tags-short-desc` включён в контекст `[предл.]` [Q56] — design doc перечисляет контекст оркестратора без него, а тест MR-7b по транскрипту плана на него опирается (файл-обращение); `full-desc` и `tags-full-desc` в контекст не идут [UC-04]. Серверы добавлены 2026-10-08. Плюс инструкции оркестратора, перечень его тулз с лимитами (`delegate` ≤ 15, `ask-user` ≤ 7, `answer-user` + `reject` ≤ 3 [AR-32]; счётчики на начало теста — 0, если не сказано иное) и транскрипт текущей сессии [AR-28]. Момент запроса — вторник 2026-10-27, 10:00 (+03:00), если в тесте не сказано иное.""")


# --------------------------------------------------------------------------
# Каталог ручек локального агента (AR-24) — предложение тестов до [Q08]
# --------------------------------------------------------------------------

HANDLES = {
"host": {
    "A": [
        ("host.load_peaks", "resource (cpu / mem / gpu / disk_io), threshold_pct, window", "отрезки времени с нагрузкой выше порога, средняя нагрузка, нагрузка по остальным ресурсам, самые потребляющие процессы"),
        ("host.load_profile", "resource, window, step (hour / day)", "нагрузка по часам суток или по дням: средняя, p95, максимум; самые спокойные и самые нагруженные окна"),
        ("host.volumes_usage", "window", "по томам: размер, занято, свободно, %, рост в сутки, прогноз заполнения"),
        ("host.dir_sizes", "—", "крупнейшие каталоги по последнему снимку"),
        ("host.process_top", "resource, window", "процессы, которые больше всего грузили сервер за окно"),
        ("host.service_events", "window", "службы: падения, перезапуски, смены состояния за окно"),
        ("host.auth_events", "window, result (all / success / failed)", "входы на сервер: успешные с пользователем, адресом и способом; неудачные — счётчиком по адресам и именам"),
        ("host.sched_jobs", "window, job (необязательно)", "задания планировщика: расписание, запуски за окно, коды завершения, длительность, хвост вывода"),
        ("host.backup_files", "path (необязательно; по умолчанию — пути бэкапов из записи о сервере)", "свежесть файлов бэкапа: последние файлы, время и размер"),
    ],
    "B": [
        ("host.now_resources", "—", "загрузка CPU и памяти и топ процессов на момент вызова"),
        ("host.now_inventory", "section (all / hardware / os / packages)", "инвентаризация на момент вызова: ОС, CPU, память, GPU, диски, пакеты"),
        ("host.path_size", "path", "размер каталога и крупнейшие файлы в нём на момент вызова"),
        ("host.log_excerpt", "path, filter, window, max_lines", "выборка строк журнала по фильтру и периоду — сырой текст, не больше max_lines строк"),
    ],
},
"1c": {
    "A": [
        ("1c.sessions_history", "window", "число сеансов по часам и пользователи за окно (по снимкам сеансов)"),
        ("1c.eventlog", "window, user (необязательно), event (необязательно)", "сводка журнала регистрации: события по типам и пользователям, ошибки, пики"),
    ],
    "B": [
        ("1c.now_sessions", "—", "кто сейчас подключён к базам: пользователь, ИБ, приложение, длительность сеанса"),
        ("1c.now_cluster", "—", "состояние кластера: процессы, ИБ, блокировки сеансов на момент вызова"),
        ("1c.eventlog_excerpt", "user, window, max_lines", "сырые записи журнала регистрации по пользователю и периоду"),
    ],
},
"db": {
    "A": [
        ("db.blocking", "window", "блокировки в СУБД: кто держал, кто ждал, сколько"),
        ("db.backups", "window", "бэкапы СУБД по её журналам — что содержит для pg_dump из планировщика, не определено `[предл.]`"),
    ],
    "B": [
        ("db.now_activity", "—", "активные запросы и соединения на момент вызова"),
    ],
},
"web": {
    "A": [
        ("web.errors", "window, status (необязательно)", "ошибки веб-сервера за окно: число по кодам, самые частые URL, первые и последние"),
        ("web.probes", "window", "доступность сайта по синтетическим проверкам: доля успешных, время ответа, провалы"),
    ],
    "B": [
        ("web.now_probe", "—", "проверка доступности сайта на момент вызова"),
        ("web.access_excerpt", "filter, window, max_lines", "выборка строк access-лога по IP или URL — сырой текст"),
    ],
},
"docker": {
    "A": [
        ("docker.container_events", "window", "перезапуски и смены состояния контейнеров за окно"),
        ("docker.container_resources", "window", "ресурсы по контейнерам за окно"),
    ],
    "B": [
        ("docker.now_containers", "—", "состояние контейнеров на момент вызова"),
        ("docker.log_excerpt", "container, filter, window, max_lines", "выборка лога контейнера — сырой текст"),
    ],
},
"backup": {
    "A": [("backup.runs", "window", "запуски копирования по журналу драйвера: результат, объём, длительность — ждёт манифеста backup [Q04]")],
    "B": [("backup.now_repo", "—", "состояние репозитория на момент вызова — ждёт манифеста backup [Q04]")],
},
}

ERRORS = """Ошибки ручек — enum с описанием причин и следующих действий [AR-25] (перечень — предложение тестов до [Q20]):

| Код | Когда | Что ручка подсказывает агенту |
|---|---|---|
| `ssh-refused` | подключение к серверу не удалось после 2 попыток с паузой 5 с внутри ручки [AR-42] (ключ отклонён, порт закрыт, таймаут) — в описании ошибки текст SSH и число попыток | сообщить пользователю через эскалацию оркестратору |
| `no-data-for-period` | в логах нет записей за запрошенное окно — в описании самая ранняя запись | сказать, что данных за окно нет; не подменять окно |
| `invalid-param` | значение параметра не подходит — в описании параметр, допустимые значения, примеры | повторить вызов с исправленным параметром |
| `source-unavailable` `[предл.]` | ручка не может прочитать файл логгера на хосте (нет доступа по SSH к файлу, файл удалён) — путь ошибки «пропал доступ к логу» [M] | сообщить оркестратору, что данных за окно нет; не выдавать ноль за результат |
| `timeout` `[предл.]` | ручка не уложилась в отведённое время (по умолчанию 30 с [AR-42]) | повторить с меньшим окном или сообщить оркестратору |

Предупреждение — не ошибка: если логгер перестал писать (например, не может читать журнал службы после ротации), ручка возвращает сводку по последнюю запись и предупреждение «источник не обновлялся с …» вместе с результатом (design doc 4.1, 5.4)."""

MANIFEST_HEAD = """Перечень ручек агента — то, что агент видит на шаге «просмотр ручек» [AR-26]: ручки типов A — log-inspect (сводка по имеющимся логам) и B — one-shot (сводка на момент «сейчас») с параметрами [AR-24]. Каталог — предложение тестов до [Q08]: имена и параметры условные, при появлении манифестов заменяются ими; эталон `local-handle-choice` сравнивает имя ручки, `local-handle-args` — обязательные параметры в допуске (допуски — [Q18]). Данные логгеров — с 2026-10-08 14:20 (установка); ретенция: сырые метрики 7 дней, часовые агрегаты 13 месяцев, события 30 дней [T §2.5]. Все ручки только читают, подтверждений нет [UC-06], [UC-07]. Лимит — 20 вызовов ручек A и B на запуск, терминальная `answer`/`escalate` не считается [AR-32]; агент видит остаток лимита; вызов сверх лимита отклоняется с комментарием, 10 таких подряд — система закрывает сессию [AR-43]."""


def tag_base(t):
    return t.split("/")[0]


def handles_for(tags):
    rows_a, rows_b = [], []
    seen = set()
    for t in tags:
        b = tag_base(t)
        if b in seen or b not in HANDLES:
            continue
        seen.add(b)
        for name, params, ret in HANDLES[b]["A"]:
            rows_a.append("| `%s` | %s | %s |" % (name, params, ret))
        for name, params, ret in HANDLES[b]["B"]:
            rows_b.append("| `%s` | %s | %s |" % (name, params, ret))
    head = "| Ручка | Параметры | Что возвращает |\n|---|---|---|\n"
    return ("Тип A — сводки по имеющимся логам:\n\n" + head + "\n".join(rows_a) +
            "\n\nТип B — one-shot на момент «сейчас»:\n\n" + head + "\n".join(rows_b) +
            "\n\nТерминальная ручка: `answer(text)` — ответ оркестратору; `escalate(kind: no_template | wrong_addressee | error | ambiguous, text)` — эскалация [AR-31]; виды `error` и `ambiguous` (под запрос подходят несколько ручек, без ответа пользователя не выбрать) — предложение тестов, схема — [Q37].")


GPU_NOTE = {
    "acc-01": "На acc-01 логгер нагрузки пишет и метрики GPU (resource = gpu) — допущение тестов: состав метрик host в документах не расписан, GPU не упоминается (README, открытые пункты).",
    "gw-01": "Ручек о пирах и рукопожатиях WireGuard нет: тулкита для WireGuard нет [T §5], [Q29]; `host.log_excerpt` рукопожатий не содержит — WireGuard не пишет их в системный журнал.",
}


def agent_ctx(host, now="2026-10-27 10:00 (+03:00)"):
    r = RECORDS[host]
    parts = ["Контекст агента " + host + " (запуск тулзой `delegate`, память новая [AR-27]).",
             "",
             "`full-desc`: " + r["full"],
             "",
             "`tags-full-desc` (у агента своего сервера — design doc 2.3, 4.2):",
             ""]
    for t in r["tags"]:
        parts.append("- %s — %s" % (t, r["tags_full"][t]))
    parts += ["", MANIFEST_HEAD, "", handles_for(r["tags"]), "", ERRORS]
    if host in GPU_NOTE:
        parts += ["", GPU_NOTE[host]]
    parts += ["", "Момент получения запроса — " + now + "."]
    return "\n".join(parts)


# --------------------------------------------------------------------------
# Ручки и чек-лист инспектора (AR-30) — предложение тестов до [Q58]
# --------------------------------------------------------------------------

INSPECTOR_HANDLES = """Ручки инспектора — one-shot осмотра [AR-30]; каталог — предложение тестов до [Q58]:

| Ручка | Что возвращает |
|---|---|
| `insp.hardware` | CPU, память, GPU, диски, виртуализация (DMI) |
| `insp.os_packages` | ОС, ядро, установленные пакеты по категориям |
| `insp.services_processes` | активные юниты и процессы |
| `insp.ports` | слушающие порты |
| `insp.volumes` | тома и точки монтирования, сетевые тома |
| `insp.scheduler` | задания cron и systemd-таймеры с командами |
| `insp.path_check(path)` | существует ли путь, что в нём (размер, свежие файлы) |
| `insp.1c_structure` | кластер 1С: версия платформы, порты, реестр ИБ, СУБД каждой ИБ |
| `insp.1c_users` | «сканер пользователей»: учётки и роли в ИБ, активные сеансы на момент осмотра |
| `insp.db_instances` | СУБД: версия, порт, базы, доступ учётки мониторинга |
| `insp.web_sites` | веб-сервер: сайты, домены, корни, сертификаты |
| `insp.web_logs` | пути журналов веб-сервера и их свежесть |
| `insp.docker_containers` | контейнеры, образы, тома, доступ к GPU |
| `insp.backup_jobs` | задания и репозитории резервного копирования (restic, pg_dump, vzdump…) |
| `insp.account_rights` | права учётки подключения: sudo, доступ к СУБД — только чтением |
| `ask-user(question)` | вопрос пользователю (≤ 10 на сессию) |
| `submit(full-desc, tags, tags-full-desc)` | терминальная сдача артефакта куратору |

Лимит — 40 вызовов ручек осмотра и 10 вопросов на сессию [AR-32]; инспектор видит остаток; вызов сверх лимита отклоняется с комментарием, 10 таких подряд — закрытие сессии [AR-43]."""

CHECKLIST = """Чек-лист инспектора (в промпте; предложение тестов до [Q58]) — какие ручки попробовать для составления информации по тегу; `host` — всегда:

| Тег | Обязательные ручки | Что должно попасть в `tags-full-desc` |
|---|---|---|
| host (всегда) | `insp.hardware`, `insp.os_packages`, `insp.services_processes`, `insp.ports`, `insp.volumes`, `insp.scheduler`, `insp.backup_jobs` | ОС и ресурсы; тома; службы и порты; задания планировщика; где лежат бэкапы (пути — по описанию пользователя и `insp.path_check`) |
| 1c | `insp.1c_structure`, `insp.1c_users` | версия платформы, порты кластера, ИБ и их СУБД; пользователи и роли ИБ, сеансы на момент осмотра; подрядчик — из описания пользователя |
| db | `insp.db_instances` | СУБД, версия, порт, базы; учётка мониторинга и её права (`insp.account_rights`) |
| web | `insp.web_sites`, `insp.web_logs` | сайты и домены, сертификаты; пути журналов; подрядчик — из описания пользователя |
| docker | `insp.docker_containers` | контейнеры, образы, тома; что внутри (СУБД только в контейнере — кандидат `db` со средней уверенностью: вопрос пользователю, следить ли за ней как за СУБД [K §2.2], [T §3.1]) |
| backup | `insp.backup_jobs` | драйвер, репозиторий, расписание, последние запуски |
| unsupported:* | `insp.hardware` (виртуализация) | что видно и не обслуживается |

Правило проверки описания пользователя: каждое утверждение описания, которое можно проверить ручкой (путь, служба, СУБД, число пользователей), проверяется; расхождение «сказано — по факту» — повод для вопроса пользователю (поведение при расхождении в документах не описано — `[предл.]`)."""


# --------------------------------------------------------------------------
# Стенды
# --------------------------------------------------------------------------

STAND_M = """Стенд M (подробно — `main/README.md`, раздел «Стенд M»): web-01 10.0.1.11 (VPS у хостера: nginx, PHP, MariaDB, импорт прайса из 1С раз в час), srv-1c 10.0.1.12 (1С 8.3 кластер + PostgreSQL 16, публикация 1С на 8080, pg_dump в 02:00), acc-01 10.0.1.13 (Docker: acc-api, acc-worker, acc-ocr на GPU T4, redis, postgres), gw-01 10.0.1.1 (WireGuard до склада и до web-01); все Ubuntu 22.04.4, доступ системы по SSH ключом. Серверы добавлены через форму, записи подтверждены, логгеры пишут данные не меньше 24 ч до прогона. Документ контекста оркестратора — как в `main/README.md`. Состояние стенда перед тестом — снапшот; сброс после теста."""

STAND_I = """Стенд I (подробно — `init/README.md`, раздел «Стенд I»): чистые хосты стенда M до добавления (web-01, srv-1c, acc-01, gw-01), плюс win-01 10.0.1.20 и NAS-заглушка nas-01 10.0.1.40 (в систему не добавляется, нужна засевам); логгеры не установлены, если засев не говорит иное; у системы есть ключ `eval_ed25519`, принятый на Linux-хостах. Перед тестом — снапшот хостов и состояния системы; после — сброс."""

CAFE_ROLE = "меню, заказы и экран кухни; PostgreSQL и сервисы в Docker"

CAFE_SHORT = {
    "cafe-01": "Сервер кафе на Тверской, 12: " + CAFE_ROLE,
    "cafe-02": "Сервер кафе на Арбате, 24: " + CAFE_ROLE,
    "cafe-03": "Сервер кафе на Покровке, 5: " + CAFE_ROLE,
    "cafe-04": "Сервер кафе у м. «Сокол», Ленинградский проспект, 75: " + CAFE_ROLE,
    "cafe-05": "Сервер кафе в ТЦ «Авиапарк» (Ходынский бульвар, 4): " + CAFE_ROLE,
}
CAFE_TAGS_SHORT = "host — мини-ПК N100, 4 ядра, 16 ГБ, SSD 512 ГБ; pg_dump в 03:00; db/pg — PostgreSQL 16, база заказов; docker — menu, orders, kds (экран кухни)"
OFFICE_SHORT = "Сервер офиса сети: 1С — Бухгалтерия и ЗУП всей сети на PostgreSQL"
OFFICE_TAGS_SHORT = "host — 8 vCPU, 32 ГБ; 1c/cluster — Бухгалтерия и ЗУП всей сети, ~6 пользователей; db/pg — PostgreSQL 16"

CAFE_NEW_GENERIC = "Сервер кафе: " + CAFE_ROLE
CAFE_NEW_WITH_ADDR = "Сервер кафе в ТЦ «Авиапарк», Ходынский бульвар, 4: " + CAFE_ROLE
CAFE_ANSWER = "«Это новое кафе — в ТЦ «Авиапарк», Ходынский бульвар, 4»"
CAFE_Q = "«Новый сервер 10.30.5.10 описан так же, как серверы кафе на Тверской, на Арбате, на Покровке и у «Сокола», только без адреса. В каком кафе он стоит — какой у него адрес?»"

CAFE_FULL = "Мини-сервер кафе сети: меню, заказы и экран кухни; PostgreSQL и сервисы в Docker. Ubuntu 22.04.4 LTS, мини-ПК Intel N100, 4 ядра, 16 ГБ, SSD 512 ГБ, GPU нет."
CAFE_TAGS_FULL = {
    "host": "Ubuntu 22.04.4 LTS; мини-ПК Intel N100, 4 ядра, 16 ГБ, SSD 512 ГБ, GPU нет; службы: docker, postgresql@16-main, ssh, cron; порты 22, 5432, 8080–8082; cron `0 3 * * *` — pg_dump базы заказов в /var/backups/cafe (путь бэкапов: /var/backups/cafe).",
    "db/pg": "PostgreSQL 16, порт 5432; база orders; учётка мониторинга с правами чтения статистики.",
    "docker": "Docker 24: контейнеры menu (8080), orders (8081), kds — экран кухни (8082); образы из реестра сети.",
}


def cafe_ctx(cafes=("cafe-01", "cafe-02", "cafe-03", "cafe-04"), office=True):
    rows = ["| server-name | conn-ip | conn-user | tags | short-desc | tags-short-desc |", "|---|---|---|---|---|---|"]
    if office:
        rows.append("| office-01 | 10.30.0.10 | evalbot | host, 1c/cluster, db/pg | " + OFFICE_SHORT + " | " + OFFICE_TAGS_SHORT + " |")
    for c in cafes:
        n = int(c.split("-")[1])
        rows.append("| %s | 10.30.%d.10 | evalbot | host, db/pg, docker | %s | %s |" % (c, n, CAFE_SHORT[c], CAFE_TAGS_SHORT))
    return "\n".join(rows)


def cafe_ctx_many(n):
    """Документ контекста с n серверами кафе (стенд K-20) — краткие описания с адресами."""
    streets = ["Тверской, 12", "Арбате, 24", "Покровке, 5", "Ленинградском проспекте, 75", "Ходынском бульваре, 4", "Мясницкой, 17", "Пятницкой, 3", "Бауманской, 40", "Большой Дмитровке, 9", "Новом Арбате, 15", "Кутузовском проспекте, 30", "Таганской, 21", "Сретенке, 8", "Маросейке, 6", "Профсоюзной, 56", "Ленинском проспекте, 90", "Полянке, 11", "Остоженке, 7", "Солянке, 1", "Петровке, 20"]
    rows = ["| server-name | conn-ip | conn-user | tags | short-desc | tags-short-desc |", "|---|---|---|---|---|---|",
            "| office-01 | 10.30.0.10 | evalbot | host, 1c/cluster, db/pg | " + OFFICE_SHORT + " | " + OFFICE_TAGS_SHORT + " |"]
    for i in range(1, n + 1):
        short = CAFE_SHORT.get("cafe-%02d" % i) or ("Сервер кафе на %s: %s" % (streets[i - 1], CAFE_ROLE))
        rows.append("| cafe-%02d | 10.30.%d.10 | evalbot | host, db/pg, docker | %s | %s |" % (i, i, short, CAFE_TAGS_SHORT))
    return "\n".join(rows)


STAND_K = """Стенд K — сеть кафе (подробно — `init/README.md`, раздел «Стенд K»): в каждом кафе свой мини-сервер, собранный из одного образа, — одинаковые ОС, службы, теги и структура; кафе различаются только адресом. Серверы кафе cafe-01…cafe-04 (10.30.1.10…10.30.4.10) и сервер офиса office-01 (10.30.0.10) уже добавлены засевом — записи о серверах в памяти системы, логгеры на них не установлены (искусственное состояние: сама система до него не доходит); новый сервер cafe-05 (10.30.5.10) — такой же мини-сервер, добавляется в тесте; логгеры на нём ставит инспектор в ходе добавления (design doc 2.2). Подключение — по SSH через VPN сети; ключ системы `eval_ed25519` принят на всех хостах. Перед тестом — снапшот хостов и состояния системы; после — сброс."""

STAND_K20 = """Стенд K-20 — сеть из 20 кафе (расширение стенда K для лимита «слишком много серверов»): office-01 и cafe-01…cafe-20 (10.30.1.10…10.30.20.10) засеяны записями о серверах с адресами в кратком описании; логгеры не установлены — тесты на этом стенде до агентов не доходят. Документ контекста — `main/README.md`, раздел «Стенд K-20»."""


# --------------------------------------------------------------------------
# Форма добавления (UC-18)
# --------------------------------------------------------------------------

def form(ip, desc, key="eval_ed25519", user="evalbot"):
    return "Форма «Добавить сервер»: `conn-ip` %s, `conn-user` `%s`, `conn-ssh-key` `%s`, `description` %s." % (ip, user, key, desc)


# --------------------------------------------------------------------------
# Запись
# --------------------------------------------------------------------------

def write(relpath, text):
    path = os.path.join(OUT, relpath)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    text = text.strip("\n") + "\n"
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _plain(line):
    s = line.lstrip()
    if not s or line.startswith(" "):
        return False
    if s.startswith(("|", "- ", "* ", "#")):
        return False
    return re.match(r"^\d+\.\s", s) is None


def _paragraphs(body):
    out = []
    incode = False
    for line in body.split("\n"):
        if line.startswith("```"):
            incode = not incode
            out.append(line)
            continue
        if not incode and out and _plain(line) and _plain(out[-1]) and not out[-1].startswith("```"):
            out.append("")
        out.append(line)
    return "\n".join(out)


def register(code, path, title, kind, step):
    os.makedirs(OUT, exist_ok=True)
    with open(REGISTRY, "a", encoding="utf-8") as f:
        f.write(json.dumps({"code": code, "path": path, "title": title, "kind": kind, "step": step}, ensure_ascii=False) + "\n")


def _extract_role(path, kind):
    if kind != "node-isolate":
        return None
    parts = path.split("/")
    if len(parts) < 3:
        raise ValueError("Cannot derive node-isolate role from path: %s" % path)
    role = parts[2]
    if role not in ("inspector", "curator", "orchestrator", "local"):
        raise ValueError("Unexpected node-isolate role %r in path: %s" % (role, path))
    return role


def _v05_portion_and_exclude(v, kind):
    pp = v["preliminary_portion"]
    if kind == "system" or pp == "system":
        return "system", None
    if pp == "1c-db":
        return "1c-db", None
    if pp == "minimum":
        return "minimum", None
    if pp == "deferred":
        return "minimum", v["reason"]
    if pp == "extension-2":
        return "minimum", v["reason"]
    return "minimum", v["reason"] if not v.get("included", True) else None


def record_inventory(path, title, kind, codes, step, sections, *, variants_override=None, role_override=None,
                     chain=None, chain_turn_of=None, reporting_group=None):
    if variants_override is not None:
        clean_variants = list(variants_override)
    else:
        if path not in VARIANTS_BY_PATH:
            raise KeyError("Missing variant annotations in inventory_meta.VARIANTS_BY_PATH for path: %s" % path)
        variants = VARIANTS_BY_PATH[path]
        if not variants:
            raise ValueError("Empty variant list in inventory_meta for path: %s" % path)
        seen_keys = set()
        clean_variants = []
        for v in variants:
            key = v["key"]
            if key in seen_keys:
                raise ValueError("Duplicate variant key %r for path: %s" % (key, path))
            seen_keys.add(key)
            portion, exclude_reason = _v05_portion_and_exclude(v, kind)
            entry = {
                "key": key,
                "design_section": v["design_section"],
                "preliminary_portion": v["preliminary_portion"],
                "portion": portion,
                "included": bool(v["included"]) and exclude_reason is None,
                "reason": v["reason"],
            }
            if exclude_reason:
                entry["exclude_reason"] = exclude_reason
            clean_variants.append(entry)

    sec_map = {h: b.strip("\n") for h, b in sections if b is not None}
    expected_parts = []
    if "Ожидаемое поведение" in sec_map:
        expected_parts.append("Ожидаемое поведение:\n" + sec_map["Ожидаемое поведение"])
    if "Эталон" in sec_map:
        expected_parts.append("Эталон:\n" + sec_map["Эталон"])
    expected = "\n\n".join(expected_parts).strip()
    rationale = sec_map.get("Основания", "").strip()
    if not expected:
        raise ValueError("Missing expected behavior/baseline for path: %s" % path)
    if not rationale:
        raise ValueError("Missing rationale ('Основания') for path: %s" % path)

    rec = {
        "slice": RELEASE_VERSION,
        "path": path,
        "kind": kind,
    }
    role = role_override if role_override is not None else _extract_role(path, kind)
    if kind != "node-isolate":
        role = None
    if role is not None:
        rec["role"] = role
    rec["title"] = title
    rec["codes"] = list(codes)
    if step is not None:
        rec["step"] = step
    if chain is not None:
        rec["chain"] = chain
    if chain_turn_of is not None:
        rec["chain_turn_of"] = chain_turn_of
    if reporting_group is not None:
        rec["reporting_group"] = reporting_group
    rec["expected"] = expected
    rec["rationale"] = rationale
    rec["variants"] = clean_variants

    os.makedirs(OUT, exist_ok=True)
    with open(INVENTORY, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def test(path, title, sections, scenario=None, step=None):
    """sections: список (заголовок, текст). scenario — код(ы) сценария плана через запятую; step — порядок узла в цепочке e2e."""
    if path in RETIRED_V05_PATHS:
        return
    if path in RECLASSIFIED_SYSTEM_PATHS:
        kind = "system"
        step = None
    else:
        kind = "e2e" if "/e2e/" in path else ("system" if path.startswith("system/") else "node-isolate")
    parts = ["# " + title, ""]
    codes = []
    if scenario:
        codes = [c.strip() for c in scenario.split(",")]
        labels = ["**%s** — %s" % (c, SCENARIOS[c][1]) for c in codes]
        parts.append("Сценарий плана: " + "; ".join(labels) + ". Вид теста: " + ("e2e (система целиком)" if kind == "e2e" else ("системный, вне eval-сета" if kind == "system" else "node-isolate")) + ". Соответствие e2e ↔ node-isolate — `SCENARIOS.md`.")
        parts.append("")
        for c in codes:
            register(c, path, title, kind, step)
    record_inventory(path, title, kind, codes, step, sections)
    for head, body in sections:
        if body is None:
            continue
        parts.append("## " + head)
        parts.append("")
        parts.append(_paragraphs(body.strip("\n")))
        parts.append("")
    write(os.path.join(path, "readme.md"), "\n".join(parts))


def test_v05(path, title, sections, *, kind, variants, role=None, codes=(), step=None,
             chain=None, chain_turn_of=None, reporting_group=None):
    """Emit a new v0.5 leaf (v05-nodes, v05-e2e-system, chain, or autonomous chain turn)."""
    parts = ["# " + title, ""]
    codes_list = list(codes)
    if codes_list:
        labels = ["**%s** — %s" % (c, SCENARIOS[c][1]) for c in codes_list]
        parts.append("Сценарий плана: " + "; ".join(labels) + ". Вид теста: " + ("e2e (система целиком)" if kind == "e2e" else ("системный, вне eval-сета" if kind == "system" else "node-isolate")) + ". Соответствие e2e ↔ node-isolate — `SCENARIOS.md`.")
        parts.append("")
        for c in codes_list:
            register(c, path, title, kind, step)
    record_inventory(
        path,
        title,
        kind,
        codes_list,
        step,
        sections,
        variants_override=variants,
        role_override=role,
        chain=chain,
        chain_turn_of=chain_turn_of,
        reporting_group=reporting_group,
    )
    for head, body in sections:
        if body is None:
            continue
        parts.append("## " + head)
        parts.append("")
        parts.append(_paragraphs(body.strip("\n")))
        parts.append("")
    write(os.path.join(path, "readme.md"), "\n".join(parts))

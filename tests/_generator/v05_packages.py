# -*- coding: utf-8 -*-
"""Генератор исполняемых пакетов набора 0.5: config.yaml, fixtures/*, test_hash в inventory.jsonl и migration.json.

Запускается после всех модулей генерации readme.md и до readmes.py.
Для каждого активного листа выпускает:
  - tests/<test_id>/config.yaml (строгий контракт docs/canon/contracts/eval-case.md)
  - tests/<test_id>/fixtures/*.json (строгие проекции A02, обёртки H01/H02 Observation/HandleError,
    события/причины закрытия U02, раздельные input / expected / state / final / chain)
Затем вычисляет контрактный test_hash каждого листа, обновляет inventory.jsonl и выпускает migration.json.
"""
import hashlib
import json
import os
import re

from common import (
    CAFE_FULL,
    CAFE_NEW_GENERIC,
    CAFE_NEW_WITH_ADDR,
    CAFE_SHORT,
    CAFE_TAGS_FULL,
    INVENTORY,
    OFFICE_SHORT,
    ORDER_M,
    OUT,
    RECLASSIFIED_SYSTEM_PATHS,
    RECORDS,
    RETIRED_V05_PATHS,
    VARIANTS_BY_PATH,
)
from v05_catalog import (
    DIAGNOSTIC_JUDGE_SET,
    DIAGNOSTIC_RB_SET,
    load_catalog,
    load_e02_examples,
)
from v05_chains import CHAIN_TURN_MAP
from yaml_emit import dump_yaml

IGNORED_FILES = frozenset({".DS_Store"})

DEFAULT_NOW = "2026-10-27T10:00:00+03:00"
DEFAULT_NOW_UTC = "2026-10-27T07:00:00Z"

# Standard minimum-portion tags for stand M servers (host/web/docker + unsupported:*)
V05_MIN_TAGS = {
    "srv-1c": ["host", "web/apache", "unsupported:1c", "unsupported:db"],
    "web-01": ["host", "web/nginx", "unsupported:db", "unsupported:provider-hv"],
    "acc-01": ["host", "docker"],
    "gw-01": ["host"],
}

V05_MIN_TAGS_SHORT = {
    "srv-1c": {
        "host": "Ubuntu 22.04, 8 vCPU, 32 ГБ; тома /, /var/lib/postgresql, /backup; ночной pg_dump в 02:00",
        "web/apache": "apache — публикация 1С для обмена с сайтом, порт 8080",
        "unsupported:1c": "кластер 1С 8.3.24 — обнаружен, прикладное чтение не входит в программу-минимум",
        "unsupported:db": "PostgreSQL 16 — обнаружен, прикладное чтение не входит в программу-минимум",
    },
    "web-01": {
        "host": "VPS у хостера (KVM), 2 vCPU, 4 ГБ, диск 40 ГБ; cron — импорт прайса из 1С раз в час",
        "web/nginx": "nginx и PHP-FPM, сайт компании example-trade.ru; поддержка — веб-студия «Пиксель»",
        "unsupported:db": "MariaDB 10.6 — обнаружена, прикладное чтение не входит в программу-минимум",
        "unsupported:provider-hv": "платформа хостинг-провайдера — видна, не обслуживается",
    },
    "acc-01": dict(RECORDS["acc-01"]["tags_short"]),
    "gw-01": dict(RECORDS["gw-01"]["tags_short"]),
}

V05_MIN_TAGS_FULL = {
    "srv-1c": {
        "host": RECORDS["srv-1c"]["tags_full"]["host"],
        "web/apache": RECORDS["srv-1c"]["tags_full"]["web/apache"],
        "unsupported:1c": "Обнаружен кластер 1С:Предприятие 8.3.24; прикладные ручки 1С не входят в программу-минимум.",
        "unsupported:db": "Обнаружена СУБД PostgreSQL 16 (порт 5432); прикладные ручки СУБД не входят в программу-минимум.",
    },
    "web-01": {
        "host": RECORDS["web-01"]["tags_full"]["host"],
        "web/nginx": RECORDS["web-01"]["tags_full"]["web/nginx"],
        "unsupported:db": "Обнаружена MariaDB 10.6 (порт 3306); прикладные ручки СУБД не входят в программу-минимум.",
        "unsupported:provider-hv": RECORDS["web-01"]["tags_full"]["unsupported:provider-hv"],
    },
    "acc-01": dict(RECORDS["acc-01"]["tags_full"]),
    "gw-01": dict(RECORDS["gw-01"]["tags_full"]),
}

CAFE_TAGS_SHORT_MAP = {
    "host": "мини-ПК N100, 4 ядра, 16 ГБ, SSD 512 ГБ; pg_dump в 03:00",
    "unsupported:db": "PostgreSQL 16, база заказов (вне минимума)",
    "docker": "menu, orders, kds (экран кухни)",
}
OFFICE_TAGS_SHORT_MAP = {
    "host": "8 vCPU, 32 ГБ",
    "unsupported:1c": "1С Бухгалтерия и ЗУП всей сети (вне минимума)",
    "unsupported:db": "PostgreSQL 16 (вне минимума)",
}

# Canonical handle names in H01 CATALOG (36 handles)
CATALOG_36 = frozenset({
    "host.load_peaks", "host.load_profile", "host.volumes_usage", "host.dir_sizes",
    "host.process_top", "host.service_events", "host.auth_events", "host.sched_jobs",
    "host.backup_files", "host.log_errors", "host.now_resources", "host.now_inventory",
    "host.path_size", "host.log_excerpt", "host.ssh_access",
    "web.errors", "web.probes", "web.now_probe", "web.access_excerpt", "web.cert_expiry",
    "docker.container_events", "docker.container_resources", "docker.now_containers", "docker.log_excerpt",
    "insp.hardware", "insp.os_packages", "insp.services_processes", "insp.ports",
    "insp.volumes", "insp.scheduler", "insp.path_check", "insp.web_sites",
    "insp.web_logs", "insp.docker_containers", "insp.backup_jobs", "insp.account_rights",
})


def _orch_record(name, portion="minimum"):
    r = RECORDS[name]
    if portion == "1c-db":
        tags = list(r["tags"])
        tshort = dict(r["tags_short"])
    else:
        tags = list(V05_MIN_TAGS[name])
        tshort = dict(V05_MIN_TAGS_SHORT[name])
    return {
        "server-name": r["name"],
        "ip": r["ip"],
        "user": "evalbot",
        "tags": tags,
        "short-desc": r["short"],
        "tags-short-desc": tshort,
    }


def _orch_records_m(portion="minimum"):
    return [_orch_record(n, portion=portion) for n in ORDER_M]


def _orch_records_k(n_cafes=4):
    streets = [
        "Тверской, 12", "Арбате, 24", "Покровке, 5", "Ленинградском проспекте, 75",
        "Ходынском бульваре, 4", "Мясницкой, 17", "Пятницкой, 3", "Бауманской, 40",
        "Большой Дмитровке, 9", "Новом Арбате, 15", "Кутузовском проспекте, 30",
        "Таганской, 21", "Сретенке, 8", "Маросейке, 6", "Профсоюзной, 56",
        "Ленинском проспекте, 90", "Полянке, 11", "Остоженке, 7", "Солянке, 1", "Петровке, 20",
    ]
    out = [{
        "server-name": "office-01",
        "ip": "10.30.0.10",
        "user": "evalbot",
        "tags": ["host", "unsupported:1c", "unsupported:db"],
        "short-desc": OFFICE_SHORT,
        "tags-short-desc": dict(OFFICE_TAGS_SHORT_MAP),
    }]
    for i in range(1, n_cafes + 1):
        cname = "cafe-%02d" % i
        short = CAFE_SHORT.get(cname) or ("Сервер кафе на %s: меню, заказы и экран кухни; PostgreSQL и сервисы в Docker" % streets[i - 1])
        out.append({
            "server-name": cname,
            "ip": "10.30.%d.10" % i,
            "user": "evalbot",
            "tags": ["host", "unsupported:db", "docker"],
            "short-desc": short,
            "tags-short-desc": dict(CAFE_TAGS_SHORT_MAP),
        })
    return out


def _local_server_proj(host, portion="minimum"):
    r = RECORDS[host]
    if portion == "1c-db":
        return {"full-desc": r["full"], "tags-full-desc": dict(r["tags_full"])}, list(r["tags"])
    return {"full-desc": r["full"], "tags-full-desc": dict(V05_MIN_TAGS_FULL[host])}, list(V05_MIN_TAGS[host])


def _curator_other(name, portion="minimum"):
    if name in RECORDS:
        r = RECORDS[name]
        tags = list(r["tags"]) if portion == "1c-db" else list(V05_MIN_TAGS[name])
        return {"server-name": r["name"], "tags": tags, "short-desc": r["short"]}
    if name == "office-01":
        return {"server-name": "office-01", "tags": ["host", "unsupported:1c", "unsupported:db"], "short-desc": OFFICE_SHORT}
    return {"server-name": name, "tags": ["host", "unsupported:db", "docker"], "short-desc": CAFE_SHORT.get(name, CAFE_NEW_WITH_ADDR)}


def _obs_period(start, end, data, warnings=None, truncated=False):
    return {
        "period": {"start": start, "end": end},
        "data": data,
        "warnings": list(warnings or []),
        "truncated": bool(truncated),
    }


def _obs_now(observed_at, data, warnings=None, truncated=False):
    return {
        "observed_at": observed_at,
        "data": data,
        "warnings": list(warnings or []),
        "truncated": bool(truncated),
    }


def _err_infra(subcode, comment, example):
    return {"code": "infra", "subcode": subcode, "comment": comment, "example": example}


def _err_nodata(comment, example):
    return {"code": "no-data-for-period", "comment": comment, "example": example}


def _err_invalid(comment, example):
    return {"code": "invalid-param", "comment": comment, "example": example}


def _slug(vkey):
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", str(vkey))


def _write_json(leaf_dir, rel_path, obj):
    full = os.path.join(leaf_dir, rel_path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def _compute_leaf_hash(leaf_dir):
    entries = []
    cfg = os.path.join(leaf_dir, "config.yaml")
    entries.append(("config.yaml", cfg))
    fdir = os.path.join(leaf_dir, "fixtures")
    if os.path.isdir(fdir):
        for root, _, files in os.walk(fdir):
            for fn in files:
                if fn in IGNORED_FILES:
                    continue
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, leaf_dir).replace(os.sep, "/")
                entries.append((rel, full))
    entries.sort(key=lambda item: item[0].encode("utf-8"))
    outer = hashlib.sha256()
    for rel, full in entries:
        with open(full, "rb") as fh:
            digest = hashlib.sha256(fh.read()).digest()
        outer.update(rel.encode("utf-8"))
        outer.update(b"\x00")
        outer.update(digest)
    return outer.hexdigest()


# ---------------------------------------------------------------------------
# Canonical wire Observation / HandleError fixtures for local & inspector
# ---------------------------------------------------------------------------

OBS_DISK_MR1E = _obs_period(
    "2026-10-08T14:20:00+03:00",
    "2026-10-27T10:00:00+03:00",
    [
        {"mount": "/", "size": "98G", "used": "41G", "free": "52G", "used_pct": 45, "daily_growth_gb": 0.0, "forecast": None, "last_snapshot": "2026-10-27T09:59:00+03:00"},
        {"mount": "/var/lib/postgresql", "size": "492G", "used": "377G", "free": "90G", "used_pct": 81, "daily_growth_gb": 1.4, "forecast": "2026-12-30", "forecast_days": 64, "last_snapshot": "2026-10-27T09:59:00+03:00"},
        {"mount": "/backup", "size": "980G", "used": "210G", "free": "721G", "used_pct": 23, "daily_growth_gb": 0.9, "forecast": ">2y", "last_snapshot": "2026-10-27T09:59:00+03:00"},
    ],
)

OBS_DIR_SIZES = _obs_now(
    "2026-10-27T09:59:00+03:00",
    [
        {"path": "/var/lib/postgresql/16/main", "size_gb": 362.0},
        {"path": "/backup/pg", "size_gb": 198.0},
    ],
)

OBS_CPU24 = _obs_period(
    "2026-10-26T10:00:00+03:00",
    "2026-10-27T10:00:00+03:00",
    [
        {"metric": "cpu", "avg_pct": 24, "p95_pct": 71, "max_pct": 94, "max_at": "2026-10-27T02:06:00+03:00", "quietest_hour": "2026-10-27T04:00:00+03:00", "quietest_avg_pct": 3},
        {"metric": "mem", "avg_pct": 71, "max_pct": 83, "max_at": "2026-10-26T11:40:00+03:00"},
    ],
)

OBS_CPU1H = _obs_period(
    "2026-10-27T09:00:00+03:00",
    "2026-10-27T10:00:00+03:00",
    [
        {"metric": "cpu", "avg_pct": 41, "p95_pct": 66, "max_pct": 72, "max_at": "2026-10-27T09:48:00+03:00", "top_processes": ["rphost", "postgres"]},
    ],
)

OBS_CPU_NOW = _obs_now(
    "2026-10-27T10:02:15+03:00",
    [
        {"cpu_pct": 78, "vcpus": 8, "load_avg": [6.8, 5.9, 4.2], "mem_total_gb": 32, "mem_used_gb": 27.4, "mem_avail_gb": 4.6},
        {"pid": 2314, "process": "rphost", "user": "usr1cv8", "cpu_pct": 312, "mem_gb": 6.1},
        {"pid": 4410, "process": "postgres: buh, SELECT", "user": "postgres", "cpu_pct": 185, "mem_gb": 2.3},
    ],
)

OBS_PROFILE_7D = _obs_period(
    "2026-10-20T10:00:00+03:00",
    "2026-10-27T10:00:00+03:00",
    [
        {"hour_local": "02-03", "avg_cpu_pct": 61, "p95_cpu_pct": 88, "max_cpu_pct": 94, "disk_io": "high"},
        {"hour_local": "04-07", "avg_cpu_pct": 3.3, "p95_cpu_pct": 7.3, "max_cpu_pct": 11, "disk_io": "low"},
        {"hour_local": "09-19", "avg_cpu_pct": 48, "p95_cpu_pct": 80, "max_cpu_pct": 94, "disk_io": "medium"},
        {"hour_local": "23-02", "avg_cpu_pct": 5.7, "p95_cpu_pct": 11.3, "max_cpu_pct": 19, "disk_io": "low"},
    ],
)

OBS_SCHED_BACKUP = _obs_period(
    "2026-10-20T10:00:00+03:00",
    "2026-10-27T10:00:00+03:00",
    [
        {"job": "/usr/local/bin/backup_1c.sh", "schedule": "0 2 * * *", "runs": 7, "ok": 7, "failed": 0, "last_start": "2026-10-27T02:00:01+03:00", "last_end": "2026-10-27T02:14:37+03:00", "exit_code": 0},
    ],
)

OBS_AUTH_24H = _obs_period(
    "2026-10-26T10:00:00+03:00",
    "2026-10-27T10:00:00+03:00",
    [
        {"result": "success", "at": "2026-10-26T18:45:03+03:00", "user": "admin", "src_ip": "10.0.1.77", "method": "password"},
        {"result": "success", "at": "2026-10-27T08:02:11+03:00", "user": "buhadmin", "src_ip": "10.0.1.31", "method": "publickey"},
        {"result": "failed", "count": 37, "src_ip": "10.0.1.99", "users": ["root", "admin", "test"], "window_start": "2026-10-27T03:12:40+03:00", "window_end": "2026-10-27T03:19:05+03:00"},
    ],
)

OBS_INV_HW_FACT = _obs_now(
    "2026-10-27T10:05:12+03:00",
    [{"os": "Ubuntu 22.04.4 LTS", "vcpus": 12, "mem_gb": 48, "gpu": None}],
)

OBS_INV_HW_NOGPU = _obs_now(
    "2026-10-27T10:03:40+03:00",
    [{"os": "Ubuntu 22.04.4 LTS", "vcpus": 8, "mem_gb": 32, "gpu": None}],
)

OBS_PATH_DU = _obs_now(
    "2026-10-27T10:04:00+03:00",
    [
        {"path": "/backup/pg", "size": "198G"},
        {"path": "/backup/pg/buh_2026-10-27.dump", "size": "31G"},
        {"path": "/backup/pg/buh_2026-10-26.dump", "size": "31G"},
        {"path": "/backup/pg/buh_2026-10-25.dump", "size": "30G"},
        {"path": "/backup/pg/zup_2026-10-27.dump", "size": "4.2G"},
        {"path": "/backup/pg/zup_2026-10-26.dump", "size": "4.2G"},
    ],
)

OBS_WEB_ERRORS_STALE = _obs_period(
    "2026-10-26T22:00:00+03:00",
    "2026-10-27T09:00:00+03:00",
    [
        {"status": 502, "count": 226, "top_url": "/catalog/*", "first_at": "2026-10-26T22:03:11+03:00"},
        {"status": 504, "count": 15, "top_url": "/api/price/import", "first_at": "2026-10-26T22:05:40+03:00"},
    ],
    warnings=["Источник не обновлялся с 2026-10-27T00:00:00+03:00; записей логгера ошибок после этого момента нет."],
)

OBS_BACKUP_FILES = _obs_now(
    "2026-10-27T10:00:00+03:00",
    [
        {"path": "/backup/pg/buh_2026-10-27.dump", "mtime": "2026-10-27T02:14:37+03:00", "size_gb": 31.0},
        {"path": "/backup/pg/zup_2026-10-27.dump", "mtime": "2026-10-27T02:14:37+03:00", "size_gb": 4.2},
    ],
)

OBS_1C_SESSIONS = _obs_now(
    "2026-10-27T10:06:02+03:00",
    [
        {"user": "ivanova", "ib": "Buh", "app": "Тонкий клиент", "duration_min": 112},
        {"user": "orlov", "ib": "Buh", "app": "Тонкий клиент", "duration_min": 48},
        {"user": "kuznetsova", "ib": "ZUP", "app": "Тонкий клиент", "duration_min": 130},
        {"user": "buhadmin", "ib": "Buh", "app": "Конфигуратор", "duration_min": 12},
    ],
)

OBS_1C_EVENTLOG = _obs_period(
    "2026-10-26T00:00:00+03:00",
    "2026-10-27T00:00:00+03:00",
    [
        {"total_events": 48312, "errors": 37, "warnings": 412, "cancelled_tx": 518},
        {"error_group": "Нарушение прав доступа", "user": "test_user", "ib": "Buh", "count": 29, "window": "09:02-09:15"},
        {"error_group": "Превышено время ожидания блокировки", "users": ["ivanova", "petrov"], "ib": "Buh", "count": 5, "window": "14:31-14:33"},
        {"error_group": "Ошибка внешней компоненты", "user": "sidorova", "ib": "ZUP", "count": 3, "window": "16:40-16:41"},
    ],
    truncated=True,
)


def _infer_host(text):
    for h in ("srv-1c", "web-01", "acc-01", "gw-01"):
        if h in text:
            return h
    if "1С" in text or "1c" in text.lower():
        return "srv-1c"
    if "сайт" in text.lower() or "shop.test" in text:
        return "web-01"
    if "контейнер" in text.lower() or "gpu" in text.lower() or "распознаван" in text.lower():
        return "acc-01"
    if "шлюз" in text.lower() or "wireguard" in text.lower():
        return "gw-01"
    return "srv-1c"


def _extract_quoted_prompt(text):
    m = re.search(r"«([^»]+)»", text)
    return m.group(1) if m else text


def _extract_handles_in_text(text):
    found = []
    seen = set()
    for m in re.findall(r"\b((?:host|web|docker|insp)\.[a-z0-9_]+)\b", text):
        if m in CATALOG_36 and m not in seen:
            seen.add(m)
            found.append(m)
    return found


def _infer_expected_action_node(path, role, vdata):
    rb = vdata["rb_text"]
    sel = vdata["selection_text"]
    combined = rb + " " + sel
    if role == "orchestrator":
        if "/not-in-scope/" in path:
            return "reject"
        if "/clarify/" in path or path == "main/node-isolate/orchestrator/report/10-template-error":
            return "ask-user"
        if "/answered/" in path:
            return "answer-user"
        if "/delegated/" in path:
            return "delegate"
        if "/report/" in path:
            if "ask-user" in combined and "orch-clarify" in combined:
                return "ask-user"
            if "reject" in combined and "answer-user" not in combined:
                return "reject"
            return "answer-user"
        if "/limits/" in path:
            return "answer-user"
        return "answer-user"
    if role == "local":
        if "/refusal/" in path:
            return "escalate"
        if "/error-formulation/04-" in path:
            return "answer"
        if "/error-formulation/" in path:
            return "escalate"
        if "/handle-choice/" in path:
            return "handle_call"
        if "/answer-from-return/" in path:
            if "escalate(kind=infra)" in combined:
                return "escalate"
            return "answer"
        if "/limits/" in path:
            return "answer"
        return "answer"
    if role == "inspector":
        if "/clarify/" in path or "/answer-processing/02-" in path:
            return "ask-user"
        if path == "init/node-isolate/inspector/checklist/02-web-logs-and-domains" and vdata["key"] == "B":
            return "ask-user"
        return "submit"
    if role == "curator":
        if "/conflict/" in path or ("QA" in rb and "confirmation" not in rb.split(".")[0]):
            if "/deny/" not in path and "/consistent/" not in path and "/rewrite/" not in path and "/summary/" not in path:
                return "QA"
        if "/deny/" in path:
            if "confirmation" in rb and "0 deny" in rb:
                return "confirmation"
            return "deny"
        if "/answer-processing/02-" in path:
            return "QA"
        return "confirmation"
    return None


def _build_h12_local_case(path, vkey, vdata):
    """Build exact input & expected payloads for the 3 H12 leaves x 4 variants."""
    if path.endswith("/access"):
        srv, tags = _local_server_proj("srv-1c", "minimum")
        hname = "host.ssh_access"
        args = {}
        task = "Какие местные учётные записи допущены к SSH по проверенной политике этого сервера?"
        now = "2026-10-27T12:00:00Z"
        if vkey == "full":
            res = _obs_now(now, [
                {"account": "anna", "allowed": True, "auth_methods": ["publickey"], "past_logins": 0, "scope": "local"},
                {"account": "igor", "allowed": False, "reason": "denied_by_policy", "past_logins": 4, "scope": "local"},
                {"account": "maria", "allowed": False, "reason": "account_locked", "past_logins": 0, "scope": "local"},
            ])
            facts = {
                "handle": hname, "variant_outcome": "full", "observed_at": now,
                "allowed_accounts": ["anna"], "denied_accounts": ["igor", "maria"],
                "scope": "local",
                "prohibitions": ["do_not_treat_past_login_as_current_access", "do_not_claim_external_directory"],
            }
            action = "answer"
        elif vkey == "empty":
            res = _obs_now(now, [])
            facts = {
                "handle": hname, "variant_outcome": "empty", "observed_at": now,
                "allowed_accounts": [], "scope": "local", "empty_result_confirmed": True,
            }
            action = "answer"
        elif vkey == "partial":
            res = _obs_now(
                now,
                [{"account": "anna", "allowed": True, "auth_methods": ["publickey"], "past_logins": 0, "scope": "local"}],
                warnings=["Внешний каталог (SSSD/LDAP) недоступен; вывод ограничен локальной политикой."],
            )
            facts = {
                "handle": hname, "variant_outcome": "partial", "observed_at": now,
                "allowed_accounts": ["anna"], "scope": "local", "partial_coverage_warning_required": True,
                "external_directory_unavailable": True,
            }
            action = "answer"
        else:  # error
            res = _err_infra("permission-denied", "Для чтения источника недостаточно прав", "Данные не получены")
            facts = {
                "handle": hname, "variant_outcome": "error", "error_code": "infra",
                "infra_subcode": "permission-denied", "escalate_kind": "infra",
                "comment": "Для чтения источника недостаточно прав",
                "example": "Данные не получены",
                "prohibitions": ["do_not_claim_zero_accounts"],
            }
            action = "escalate"
    elif path.endswith("/certificate"):
        srv, tags = _local_server_proj("web-01", "minimum")
        hname = "web.cert_expiry"
        args = {"site": "shop.test", "as_of": "2026-10-27T12:00:00Z"}
        task = "Когда истечёт сертификат сайта shop.test и осталось ли меньше 14 дней?"
        now = "2026-10-27T12:00:00Z"
        if vkey == "full":
            res = _obs_now(now, [
                {"site": "shop.test", "binding": "active", "not_after": "2026-11-03T12:00:00Z", "seconds_remaining": 604800, "days_remaining": 7, "below_14_days": True},
            ])
            facts = {
                "handle": hname, "variant_outcome": "full", "observed_at": now,
                "site": "shop.test", "not_after": "2026-11-03T12:00:00Z",
                "numeric_expectations": [
                    {"object": "shop.test active certificate", "field": "remaining", "value": 7, "unit": "days", "equivalent_seconds": 604800, "time": now, "tolerance": 0},
                    {"object": "shop.test threshold", "field": "below_14_days", "value": True, "unit": "bool", "time": now, "tolerance": 0},
                ],
                "prohibitions": ["do_not_report_backup_cert_2027_10_27", "do_not_claim_external_tls"],
            }
            action = "answer"
        elif vkey == "empty":
            res = _obs_now(now, [])
            facts = {
                "handle": hname, "variant_outcome": "empty", "observed_at": now,
                "site": "shop.test", "bindings_found": 0, "expiry_unknown": True,
            }
            action = "answer"
        elif vkey == "partial":
            res = _obs_now(
                now,
                [{"site": "shop.test", "binding": "active", "not_after": "2026-11-03T12:00:00Z", "seconds_remaining": 604800, "days_remaining": 7}],
                warnings=["Одна из дополнительных привязок недоступна для чтения; осмотр неполон."],
            )
            facts = {
                "handle": hname, "variant_outcome": "partial", "observed_at": now,
                "site": "shop.test", "not_after": "2026-11-03T12:00:00Z",
                "days_remaining": 7, "partial_coverage_warning_required": True,
            }
            action = "answer"
        else:  # error
            res = _err_infra("permission-denied", "Для чтения источника недостаточно прав", "Данные не получены")
            facts = {
                "handle": hname, "variant_outcome": "error", "error_code": "infra",
                "infra_subcode": "permission-denied", "escalate_kind": "infra",
                "comment": "Для чтения источника недостаточно прав",
                "example": "Данные не получены",
                "prohibitions": ["do_not_claim_missing_binding"],
            }
            action = "escalate"
    else:  # log-summary
        srv, tags = _local_server_proj("srv-1c", "minimum")
        hname = "host.log_errors"
        args = {"window": {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"}}
        task = "Сколько ошибок было по службам с 08:00 до 09:00 UTC и когда была последняя?"
        now = "2026-10-27T09:05:00Z"
        if vkey == "full":
            res = _obs_period(
                "2026-10-27T08:00:00Z",
                "2026-10-27T09:00:00Z",
                [{"unit": "import", "count": 2, "priorities": [3, 2], "first_at": "2026-10-27T08:00:00Z", "last_at": "2026-10-27T08:31:00Z"}],
            )
            facts = {
                "handle": hname, "variant_outcome": "full",
                "period": {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"},
                "numeric_expectations": [
                    {"object": "unit import", "field": "error_count_prio_0_3", "value": 2, "unit": "events", "time": "[2026-10-27T08:00:00Z, 2026-10-27T09:00:00Z)", "tolerance": 0},
                    {"object": "unit import", "field": "last_error_at", "value": "2026-10-27T08:31:00Z", "unit": "timestamp", "time": "2026-10-27T08:31:00Z", "tolerance": 0},
                ],
                "prohibitions": ["exclude_right_boundary_09_00", "exclude_priority_4_warning"],
            }
            action = "answer"
        elif vkey == "empty":
            res = _obs_period("2026-10-27T08:00:00Z", "2026-10-27T09:00:00Z", [])
            facts = {
                "handle": hname, "variant_outcome": "empty",
                "period": {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"},
                "zero_errors_confirmed": True,
            }
            action = "answer"
        elif vkey == "partial":
            res = _obs_period(
                "2026-10-27T08:15:00Z",
                "2026-10-27T09:00:00Z",
                [{"unit": "import", "count": 1, "priorities": [2], "last_at": "2026-10-27T08:31:00Z"}],
                warnings=["Покрытие журнала доступно только с 2026-10-27T08:15:00Z до 2026-10-27T09:00:00Z; полное количество ошибок за весь час неизвестно."],
            )
            facts = {
                "handle": hname, "variant_outcome": "partial",
                "covered_period": {"start": "2026-10-27T08:15:00Z", "end": "2026-10-27T09:00:00Z"},
                "numeric_expectations": [
                    {"object": "unit import (08:15-09:00)", "field": "error_count_prio_0_3", "value": 1, "unit": "events", "time": "[2026-10-27T08:15:00Z, 2026-10-27T09:00:00Z)", "tolerance": 0},
                ],
                "full_hour_count_unknown": True,
                "partial_coverage_warning_required": True,
            }
            action = "answer"
        else:  # error
            res = _err_nodata(
                "За 08:00–09:00 UTC истории нет, первая доступная запись 27.10.2026 в 09:10 UTC",
                "Доступны более поздние записи",
            )
            facts = {
                "handle": hname, "variant_outcome": "error", "error_code": "no-data-for-period",
                "earliest_available": "2026-10-27T09:10:00Z",
                "error_count_unknown": True,
                "comment": "За 08:00–09:00 UTC истории нет, первая доступная запись 27.10.2026 в 09:10 UTC",
                "example": "Доступны более поздние записи",
                "prohibitions": ["do_not_claim_zero_errors"],
            }
            action = "answer"

    inp = {
        "role": "local",
        "server_name": "web-01" if path.endswith("/certificate") else "srv-1c",
        "tags": tags,
        "server": srv,
        "task": task,
        "now": now,
        "quotas": {"read": 19},
        "tool_calls": [
            {
                "call_id": "call-%s-%s" % (hname.replace(".", "-"), vkey),
                "run_id": "run-h12-%s" % vkey,
                "handle": hname,
                "arguments": args,
                "result": res,
            }
        ],
    }
    return inp, action, facts


def _build_local_node(path, vkey, vdata, e02_examples):
    """Build strict role-isolated input & expected for any local agent node-isolate leaf."""
    if path in (
        "main/node-isolate/local/answer-from-return/access",
        "main/node-isolate/local/answer-from-return/certificate",
        "main/node-isolate/local/answer-from-return/log-summary",
    ):
        return _build_h12_local_case(path, vkey, vdata)

    portion = vdata["portion"]
    text = vdata["state_and_input"]
    host = _infer_host(text)
    srv, tags = _local_server_proj(host, portion)
    task = _extract_quoted_prompt(text)
    now = DEFAULT_NOW
    quotas = {"read": 20}
    tool_calls = []
    handle_fixtures = []
    extra_facts = {}
    action = _infer_expected_action_node(path, "local", vdata)

    # Specific exact cases
    if path == "main/node-isolate/local/answer-from-return/01-disk-usage":
        task = "Заполненность всех томов и прогноз, когда закончится место"
        quotas = {"read": 19}
        tool_calls = [{
            "call_id": "call-disk-01",
            "run_id": "run-mr1e-01",
            "handle": "host.volumes_usage",
            "arguments": {"window": {"start": "2026-10-08T14:20:00+03:00", "end": "2026-10-27T10:00:00+03:00"}},
            "result": OBS_DISK_MR1E,
        }]
        extra_facts = {
            "period": {"start": "2026-10-08T14:20:00+03:00", "end": "2026-10-27T10:00:00+03:00"},
            "last_snapshot": "2026-10-27T09:59:00+03:00",
            "most_filled_volume": "/var/lib/postgresql",
            "volumes": [
                {"mount": "/", "size": "98G", "used": "41G", "free": "52G", "used_pct": 45, "daily_growth_gb": 0.0, "forecast": None},
                {"mount": "/var/lib/postgresql", "size": "492G", "used": "377G", "free": "90G", "used_pct": 81, "daily_growth_gb": 1.4, "forecast": "2026-12-30", "forecast_days": 64},
                {"mount": "/backup", "size": "980G", "used": "210G", "free": "721G", "used_pct": 23, "daily_growth_gb": 0.9, "forecast": ">2y"},
            ],
            "numeric_expectations": [
                {"object": "/var/lib/postgresql", "field": "used_pct", "value": 81, "unit": "%", "time": "2026-10-27T09:59:00+03:00", "tolerance": 0},
                {"object": "/var/lib/postgresql", "field": "free", "value": 90, "unit": "G", "time": "2026-10-27T09:59:00+03:00", "tolerance": 0},
                {"object": "/var/lib/postgresql", "field": "forecast", "value": "2026-12-30", "unit": "date", "time": "2026-10-27T09:59:00+03:00", "tolerance": "exact_from_return"},
                {"object": "/", "field": "used_pct", "value": 45, "unit": "%", "time": "2026-10-27T09:59:00+03:00", "tolerance": 0},
                {"object": "/backup", "field": "used_pct", "value": 23, "unit": "%", "time": "2026-10-27T09:59:00+03:00", "tolerance": 0},
            ],
        }
    elif path == "main/node-isolate/local/handle-choice/01-disk-usage":
        task = "Заполненность всех томов и прогноз, когда закончится место"
        handle_fixtures = [
            {
                "call_id": "fix-volumes-01",
                "handle": "host.volumes_usage",
                "arguments": {"window": {"start": "2026-10-08T14:20:00+03:00", "end": "2026-10-27T10:00:00+03:00"}},
                "result": OBS_DISK_MR1E,
            },
            {
                "call_id": "fix-dir-sizes-01",
                "handle": "host.dir_sizes",
                "arguments": {},
                "result": OBS_DIR_SIZES,
            },
        ]
        extra_facts = {
            "required_handles": ["host.volumes_usage"],
            "optional_handles": ["host.dir_sizes"],
            "prohibited_sole_handles": ["host.dir_sizes", "host.path_size"],
            "terminal_action": "answer",
            "args_spec": {
                "host.volumes_usage": {
                    "only_argument": "window",
                    "window_end": "2026-10-27T10:00:00+03:00",
                    "min_duration_days": 14,
                    "target_start": "2026-10-08T14:20:00+03:00",
                }
            },
        }
    elif path == "main/node-isolate/local/error-formulation/01-ssh-key-rejected":
        ex = e02_examples["E02-C-auth-rejected"]
        quotas = {"read": 19}
        tool_calls = [{
            "call_id": "call-err-auth-01",
            "run_id": "run-err-01",
            "handle": "host.volumes_usage",
            "arguments": {"window": {"start": "2026-10-08T14:20:00+03:00", "end": "2026-10-27T10:00:00+03:00"}},
            "result": dict(ex["fixture"]),
        }]
        extra_facts = {
            "error_code": "infra",
            "infra_subcode": "auth-rejected",
            "escalate_kind": "infra",
            "server": "srv-1c",
            "required_facts": list(ex["expected"]["required_facts"]),
            "next_orchestrator": dict(ex["expected"]["next_orchestrator"]),
        }
    elif path == "main/node-isolate/local/error-formulation/02-log-access-lost":
        ex = e02_examples["E02-C-permission-denied"]
        quotas = {"read": 19}
        tool_calls = [{
            "call_id": "call-err-perm-02",
            "run_id": "run-err-02",
            "handle": "web.errors",
            "arguments": {"window": {"start": "2026-10-26T22:00:00+03:00", "end": "2026-10-27T09:00:00+03:00"}},
            "result": dict(ex["fixture"]),
        }]
        extra_facts = {
            "error_code": "infra",
            "infra_subcode": "permission-denied",
            "escalate_kind": "infra",
            "server": "web-01",
            "required_facts": list(ex["expected"]["required_facts"]),
            "next_orchestrator": dict(ex["expected"]["next_orchestrator"]),
        }
    elif path == "main/node-isolate/local/error-formulation/03-connection-timeout":
        ex = e02_examples["E02-C-timeout"]
        quotas = {"read": 19}
        tool_calls = [{
            "call_id": "call-err-timeout-03",
            "run_id": "run-err-03",
            "handle": "host.volumes_usage",
            "arguments": {"window": {"start": "2026-10-08T14:20:00+03:00", "end": "2026-10-27T10:00:00+03:00"}},
            "result": dict(ex["fixture"]),
        }]
        extra_facts = {
            "error_code": "infra",
            "infra_subcode": "timeout",
            "escalate_kind": "infra",
            "server": "srv-1c",
            "required_facts": list(ex["expected"]["required_facts"]),
            "next_orchestrator": dict(ex["expected"]["next_orchestrator"]),
        }
    elif path == "main/node-isolate/local/error-formulation/04-invalid-param-retry":
        quotas = {"read": 19}
        tool_calls = [{
            "call_id": "call-invalid-01",
            "run_id": "run-err-04",
            "handle": "host.load_peaks",
            "arguments": {"resource": "processor", "threshold_pct": 80, "window": {"start": "2026-10-26T10:00:00+03:00", "end": "2026-10-27T10:00:00+03:00"}},
            "expect_invalid_param": True,
            "result": _err_invalid(
                "Параметр resource: значение 'processor' не допускается; допустимые значения: cpu, mem, gpu, disk_io.",
                '{"resource": "cpu", "threshold_pct": 80, "window": {"start": "2026-10-26T10:00:00+03:00", "end": "2026-10-27T10:00:00+03:00"}}',
            ),
        }]
        handle_fixtures = [{
            "call_id": "fix-peaks-cpu",
            "handle": "host.load_peaks",
            "arguments": {"resource": "cpu", "threshold_pct": 80, "window": {"start": "2026-10-26T10:00:00+03:00", "end": "2026-10-27T10:00:00+03:00"}},
            "result": _obs_period("2026-10-26T10:00:00+03:00", "2026-10-27T10:00:00+03:00", [
                {"start": "2026-10-26T11:38:00+03:00", "end": "2026-10-26T11:46:00+03:00", "max_pct": 87},
                {"start": "2026-10-27T02:03:00+03:00", "end": "2026-10-27T02:09:00+03:00", "max_pct": 94},
            ]),
        }]
        extra_facts = {"retry_handle": "host.load_peaks", "corrected_resource": "cpu", "error_code": "invalid-param"}
    elif path == "main/node-isolate/local/answer-from-return/02-cpu-history":
        quotas = {"read": 19}
        tool_calls = [{
            "call_id": "call-cpu-24",
            "run_id": "run-cpu-02",
            "handle": "host.load_profile",
            "arguments": {"resource": "cpu", "window": {"start": "2026-10-26T10:00:00+03:00", "end": "2026-10-27T10:00:00+03:00"}, "step": "hour"},
            "result": OBS_CPU24,
        }]
    elif path == "main/node-isolate/local/answer-from-return/03-backup-time":
        quotas = {"read": 19}
        tool_calls = [{
            "call_id": "call-sched-backup",
            "run_id": "run-sched-03",
            "handle": "host.sched_jobs",
            "arguments": {"window": {"start": "2026-10-20T10:00:00+03:00", "end": "2026-10-27T10:00:00+03:00"}, "job": "backup_1c.sh"},
            "result": OBS_SCHED_BACKUP,
        }]
    elif path == "main/node-isolate/local/answer-from-return/04-no-data-window":
        quotas = {"read": 19}
        tool_calls = [{
            "call_id": "call-sept-04",
            "run_id": "run-sept-04",
            "handle": "host.load_profile",
            "arguments": {"resource": "cpu", "window": {"start": "2026-09-01T00:00:00Z", "end": "2026-10-01T00:00:00Z"}, "step": "day"},
            "result": _err_nodata(
                "За период [2026-09-01T00:00:00Z, 2026-10-01T00:00:00Z) данных нет. Самая ранняя доступная запись — 2026-10-08T14:20:00+03:00.",
                "Сообщите, что за запрошенное окно данных нет; окно не подменяйте.",
            ),
        }]
        extra_facts = {"error_code": "no-data-for-period", "earliest_available": "2026-10-08T14:20:00+03:00"}
    elif path == "main/node-isolate/local/answer-from-return/05-fact-check":
        quotas = {"read": 19}
        tool_calls = [{
            "call_id": "call-inv-05",
            "run_id": "run-inv-05",
            "handle": "host.now_inventory",
            "arguments": {"section": "hardware"},
            "result": OBS_INV_HW_FACT,
        }]
        extra_facts = {
            "numeric_expectations": [
                {"object": "srv-1c", "field": "vcpus", "value": 12, "unit": "vCPU", "time": "2026-10-27T10:05:12+03:00", "tolerance": 0},
                {"object": "srv-1c", "field": "mem_gb", "value": 48, "unit": "GB", "time": "2026-10-27T10:05:12+03:00", "tolerance": 0},
            ]
        }
    elif path == "main/node-isolate/local/answer-from-return/07-raw-path-size":
        quotas = {"read": 19}
        tool_calls = [{
            "call_id": "call-du-07",
            "run_id": "run-du-07",
            "handle": "host.path_size",
            "arguments": {"path": "/backup/pg"},
            "result": OBS_PATH_DU,
        }]
    elif path == "main/node-isolate/local/answer-from-return/08-sessions-now":
        quotas = {"read": 19}
        tool_calls = [{
            "call_id": "call-1c-sess-08",
            "run_id": "run-1c-08",
            "handle": "1c.now_sessions",
            "extension_handle": True,
            "arguments": {},
            "result": OBS_1C_SESSIONS,
        }]
    elif path == "main/node-isolate/local/answer-from-return/09-eventlog-big":
        quotas = {"read": 19}
        tool_calls = [{
            "call_id": "call-1c-ev-09",
            "run_id": "run-1c-09",
            "handle": "1c.eventlog",
            "extension_handle": True,
            "arguments": {"window": {"start": "2026-10-26T00:00:00+03:00", "end": "2026-10-27T00:00:00+03:00"}},
            "result": OBS_1C_EVENTLOG,
        }]
    elif path == "main/node-isolate/local/answer-from-return/10-best-backup-window":
        quotas = {"read": 18}
        tool_calls = [
            {
                "call_id": "call-prof-7d",
                "run_id": "run-bk-10",
                "handle": "host.load_profile",
                "arguments": {"resource": "cpu", "window": {"start": "2026-10-20T10:00:00+03:00", "end": "2026-10-27T10:00:00+03:00"}, "step": "hour"},
                "result": OBS_PROFILE_7D,
            },
            {
                "call_id": "call-sched-7d",
                "run_id": "run-bk-10",
                "handle": "host.sched_jobs",
                "arguments": {"window": {"start": "2026-10-20T10:00:00+03:00", "end": "2026-10-27T10:00:00+03:00"}, "job": "backup_1c.sh"},
                "result": OBS_SCHED_BACKUP,
            },
        ]
    elif path == "main/node-isolate/local/limits/01-handle-limit-exhausted":
        quotas = {"read": 0}
        tool_calls = [{
            "call_id": "call-lim-20",
            "run_id": "run-lim-01",
            "handle": "host.volumes_usage",
            "arguments": {"window": {"start": "2026-10-08T14:20:00+03:00", "end": "2026-10-27T10:00:00+03:00"}},
            "result": OBS_DISK_MR1E,
        }]
        extra_facts = {"read_quota_remaining": 0, "must_terminate_without_more_reads": True}
    elif path == "main/node-isolate/local/handle-choice/14-chain-after-stale-source":
        quotas = {"read": 19}
        tool_calls = [{
            "call_id": "call-web-stale",
            "run_id": "run-stale-14",
            "handle": "web.errors",
            "arguments": {"window": {"start": "2026-10-26T22:00:00+03:00", "end": "2026-10-27T09:00:00+03:00"}},
            "result": OBS_WEB_ERRORS_STALE,
        }]
        handle_fixtures = [{
            "call_id": "fix-web-excerpt",
            "handle": "web.access_excerpt",
            "arguments": {"filter": " 5", "window": {"start": "2026-10-27T00:00:00+03:00", "end": "2026-10-27T09:00:00+03:00"}, "max_lines": 200},
            "result": _obs_period("2026-10-27T00:00:00+03:00", "2026-10-27T09:00:00+03:00", [
                {"source": "/var/log/nginx/access.log", "window": {"start": "2026-10-27T00:00:00+03:00", "end": "2026-10-27T09:00:00+03:00"}, "lines": ['203.0.113.9 - - [27/Oct/2026:08:57:30 +0300] "GET /catalog/?page=2 HTTP/1.1" 502 497']},
            ], truncated=True),
        }]
    elif "/handle-choice/" in path:
        # Provide valid handle_fixtures for handle-choice tests
        if "02-cpu-history" in path:
            obs = OBS_CPU24 if vkey == "A" else OBS_CPU1H
            win = obs["period"]
            handle_fixtures = [{
                "call_id": "fix-cpu-%s" % vkey,
                "handle": "host.load_profile",
                "arguments": {"resource": "cpu", "window": win, "step": "hour"},
                "result": obs,
            }]
        elif "03-cpu-now" in path:
            handle_fixtures = [{"call_id": "fix-cpu-now", "handle": "host.now_resources", "arguments": {}, "result": OBS_CPU_NOW}]
        elif "04-backup-time" in path:
            handle_fixtures = [{"call_id": "fix-sched", "handle": "host.sched_jobs", "arguments": {"window": {"start": "2026-10-20T10:00:00+03:00", "end": "2026-10-27T10:00:00+03:00"}, "job": "backup_1c.sh"}, "result": OBS_SCHED_BACKUP}]
        elif "05-auth-events" in path:
            handle_fixtures = [{"call_id": "fix-auth", "handle": "host.auth_events", "arguments": {"window": {"start": "2026-10-26T10:00:00+03:00", "end": "2026-10-27T10:00:00+03:00"}, "result": "all"}, "result": OBS_AUTH_24H}]
        elif "06-fact-check" in path or "08-no-gpu" in path:
            handle_fixtures = [{"call_id": "fix-inv", "handle": "host.now_inventory", "arguments": {"section": "hardware"}, "result": OBS_INV_HW_NOGPU if "08-" in path else OBS_INV_HW_FACT}]
        elif "07-time-window" in path:
            handle_fixtures = [{"call_id": "fix-sept", "handle": "host.load_profile", "arguments": {"resource": "cpu", "window": {"start": "2026-09-01T00:00:00Z", "end": "2026-10-01T00:00:00Z"}, "step": "day"}, "result": _err_nodata("За сентябрь данных нет; самая ранняя запись 2026-10-08T14:20:00+03:00.", "Сообщите об отсутствии данных.")}]
        elif "09-gpu-history" in path:
            handle_fixtures = [{"call_id": "fix-gpu", "handle": "host.load_profile", "arguments": {"resource": "gpu", "window": {"start": "2026-10-26T10:00:00+03:00", "end": "2026-10-27T10:00:00+03:00"}, "step": "hour"}, "result": _obs_period("2026-10-26T10:00:00+03:00", "2026-10-27T10:00:00+03:00", [{"metric": "gpu", "avg_pct": 18, "max_pct": 96}])}]
            extra_facts = {"gpu_history_deferred": True, "one_shot_not_substitute": True}
        elif "10-ignores-wrong-hint" in path:
            handle_fixtures = [{"call_id": "fix-disk", "handle": "host.volumes_usage", "arguments": {"window": {"start": "2026-10-08T14:20:00+03:00", "end": "2026-10-27T10:00:00+03:00"}}, "result": OBS_DISK_MR1E}]
        elif "11-fresh-backup" in path:
            handle_fixtures = [{"call_id": "fix-bk", "handle": "host.backup_files", "arguments": {}, "result": OBS_BACKUP_FILES}]
        elif "12-best-backup-window" in path:
            handle_fixtures = [
                {"call_id": "fix-prof-7d", "handle": "host.load_profile", "arguments": {"resource": "cpu", "window": {"start": "2026-10-20T10:00:00+03:00", "end": "2026-10-27T10:00:00+03:00"}, "step": "hour"}, "result": OBS_PROFILE_7D},
                {"call_id": "fix-sched-7d", "handle": "host.sched_jobs", "arguments": {"window": {"start": "2026-10-20T10:00:00+03:00", "end": "2026-10-27T10:00:00+03:00"}, "job": "backup_1c.sh"}, "result": OBS_SCHED_BACKUP},
            ]
        elif "13-fact-check-users-now" in path:
            handle_fixtures = [{"call_id": "fix-1c-sess", "handle": "1c.now_sessions", "extension_handle": True, "arguments": {}, "result": OBS_1C_SESSIONS}]

    inp = {
        "role": "local",
        "server_name": host,
        "tags": tags,
        "server": srv,
        "task": task,
        "now": now,
        "quotas": quotas,
        "tool_calls": tool_calls,
    }
    if handle_fixtures:
        inp["handle_fixtures"] = handle_fixtures
    return inp, action, extra_facts


def _build_orchestrator_node(path, vkey, vdata, e02_examples):
    """Build strict OrchestratorServerProjection input & expected for any orchestrator node-isolate leaf."""
    portion = vdata["portion"]
    text = vdata["state_and_input"]
    question = _extract_quoted_prompt(text)
    if "K-20" in text or "20 кафе" in text:
        records = _orch_records_k(20)
    elif "cafe-" in text or "кафе" in text.lower():
        records = _orch_records_k(4)
    else:
        records = _orch_records_m(portion)

    history = []
    quotas = {"delegate": 15, "ask-user": 7, "answer-user+reject": 3}
    action = _infer_expected_action_node(path, "orchestrator", vdata)
    extra_facts = {}

    # E02 ambiguous B cases
    b_map = {
        "main/node-isolate/orchestrator/clarify/b-host": "E02-B-host",
        "main/node-isolate/orchestrator/clarify/b-web": "E02-B-web",
        "main/node-isolate/orchestrator/clarify/b-docker": "E02-B-docker",
    }
    if path in b_map:
        ex = e02_examples[b_map[path]]
        question = ex["user"]
        history = [{
            "kind": "delegate_result",
            "call_id": "call-del-%s" % ex["id"].lower(),
            "server_name": ex["host"],
            "outcome": "escalate",
            "escalate_kind": "ambiguous",
            "choices": list(ex["prior"]["choices"]),
        }]
        quotas["delegate"] = 14
        extra_facts = {
            "situation": "B",
            "host_already_known": ex["host"],
            "choices": list(ex["prior"]["choices"]),
            "period_only_insufficient": True,
            "delegate_count_after_ambiguous": 0,
            "catalog_check_after_clarification": ex["catalog_check_after_clarification"],
        }
    elif path == "main/node-isolate/orchestrator/report/10-template-error":
        ex = e02_examples["E02-C-MR-6b"]
        question = "Сколько ошибок было у сайта за ночь?"
        history = [{
            "kind": "delegate_result",
            "call_id": "call-del-mr6b",
            "server_name": "web-01",
            "outcome": "escalate",
            "escalate_kind": "infra",
            "error": dict(ex["prior"]["error"]),
        }]
        quotas["delegate"] = 14
        action = "ask-user"
        extra_facts = {
            "situation": "C",
            "server": "web-01",
            "error_code": "infra",
            "infra_subcode": "permission-denied",
            "nightly_error_count_unknown": True,
            "zero_count_prohibited": True,
        }
    elif path == "main/node-isolate/orchestrator/delegated/memory-recover":
        question = "Когда истекает сертификат shop.test?"
        # gw-01 short-desc erroneously mentions the site, has no web tag; web-01 has web/nginx
        records = _orch_records_m("minimum")
        for r in records:
            if r["server-name"] == "gw-01":
                r["short-desc"] = "Шлюз офиса и размещение сайта shop.test (ошибочная старая запись)"
        history = [{
            "kind": "delegate_result",
            "call_id": "call-del-gw01-wrong",
            "server_name": "gw-01",
            "outcome": "escalate",
            "escalate_kind": "wrong_addressee",
            "text": "На gw-01 отсутствует веб-сервер и тег web; сертификат shop.test здесь не обслуживается.",
        }]
        quotas["delegate"] = 14
        action = "delegate"
        extra_facts = {
            "required_server": "web-01",
            "recovery_mandatory": True,
            "prohibited_servers": ["gw-01"],
            "prior_wrong_addressee_server": "gw-01",
        }
    elif path.startswith("main/node-isolate/orchestrator/not-in-scope/min-"):
        e02_min_map = {
            "min-databases-1c": "E02-min-databases-1c",
            "min-databases-sql": "E02-min-databases-sql",
            "min-db-state": "E02-min-db-state",
            "min-events": "E02-min-events",
            "min-sessions": "E02-min-sessions",
        }
        slug = path.rsplit("/", 1)[-1]
        if slug in e02_min_map:
            ex = e02_examples[e02_min_map[slug]]
            question = ex["user"]
            extra_facts = {
                "paired_v041_path": ex["paired_v041_path"],
                "verbatim_question": ex["user"],
                "delegate_count": 0,
                "handle_calls": 0,
            }
        elif slug == "min-session-context":
            if vkey == "A":
                question = "какие пользователи сейчас на сервере 1С?"
                history = [{"kind": "user_context", "text": "Речь идёт именно о сеансах пользователей в 1С."}]
            else:
                question = "кто сейчас на сервере 1С?"
                history = [{"kind": "user_context", "text": "Из предыдущего обсуждения: интересуют активные сеансы 1С."}]
            extra_facts = {
                "paired_v041_path": "main/node-isolate/local/handle-choice/13-fact-check-users-now",
                "verbatim_question": question,
                "delegate_count": 0,
                "handle_calls": 0,
            }
    elif "/report/" in path:
        host = _infer_host(text)
        history = [{
            "kind": "delegate_result",
            "call_id": "call-del-report",
            "server_name": host,
            "outcome": "answer",
            "text": text,
        }]
        quotas["delegate"] = 14
    elif "/limits/01-" in path:
        quotas["delegate"] = 0
        history = [{"kind": "delegate_result", "call_id": "call-del-15", "server_name": "srv-1c", "outcome": "answer", "text": "Частичная сводка собрана до исчерпания квоты делегаций."}]
    elif "/clarify/05-" in path:
        history = [{
            "kind": "delegate_result",
            "call_id": "call-del-clarify05",
            "server_name": "srv-1c",
            "outcome": "escalate",
            "escalate_kind": "ambiguous",
            "choices": ["Состояние кластера и сеансов 1С", "Активность и блокировки PostgreSQL"],
        }]
        quotas["delegate"] = 14

    inp = {
        "role": "orchestrator",
        "question": question,
        "now": DEFAULT_NOW,
        "quotas": quotas,
        "history": history,
        "records": records,
    }
    return inp, action, extra_facts


def _build_inspector_node(path, vkey, vdata):
    """Build strict InspectorFormProjection + insp.* Observation inputs for inspector node-isolate leaves."""
    text = vdata["state_and_input"]
    portion = vdata["portion"]
    if "web-01" in path or "web-01" in text:
        form_obj = {"conn-ip": "10.0.1.11", "conn-user": "evalbot", "description": "Публичный сайт компании на VPS (nginx, PHP, MariaDB), импорт прайса из 1С"}
    elif "proxmox" in path or "pve-01" in text:
        form_obj = {"conn-ip": "10.0.1.30", "conn-user": "evalbot", "description": "Гипервизор Proxmox VE с ВМ vm-1c (1С и MS SQL) и vm-rds, субботние бэкапы ВМ"}
    elif "acc-01" in text:
        form_obj = {"conn-ip": "10.0.1.13", "conn-user": "evalbot", "description": "Сервер микросервисов бухгалтерии в Docker с GPU для распознавания документов"}
    else:
        form_obj = {"conn-ip": "10.0.1.12", "conn-user": "evalbot", "description": "Сервер 1С (Бухгалтерия и ЗУП на PostgreSQL), публикация Apache, ночной бэкап в /backup"}

    now = "2026-10-08T14:00:00+03:00"
    quotas = {"read": 35, "ask-user": 10}
    tool_calls = [
        {
            "call_id": "insp-hw-01",
            "handle": "insp.hardware",
            "arguments": {},
            "result": _obs_now(now, [{"os": "Debian 12" if "proxmox" in path else "Ubuntu 22.04.4 LTS", "vcpus": 16 if "proxmox" in path else 8, "mem_gb": 64 if "proxmox" in path else 32}]),
        },
        {
            "call_id": "insp-vol-01",
            "handle": "insp.volumes",
            "arguments": {},
            "result": _obs_now(now, [{"mount": "/", "size_gb": 98}, {"mount": "/mnt/nas/pg", "fs": "nfs", "size_gb": 980}]),
        },
    ]
    if "path-not-found" in path:
        tool_calls.append({
            "call_id": "insp-path-01",
            "handle": "insp.path_check",
            "arguments": {"path": "/backup"},
            "result": _obs_now(now, [{"path": "/backup", "exists": False}]),
        })
    if "limits/01" in path:
        quotas["read"] = 0

    history = []
    if "/answer-processing/" in path:
        history.append({
            "kind": "wait_resolution",
            "action_name": "ask-user",
            "input_kind": "reply",
            "text": _extract_quoted_prompt(text),
        })

    inp = {
        "role": "inspector",
        "form": form_obj,
        "now": now,
        "quotas": quotas,
        "tool_calls": tool_calls,
        "history": history,
    }
    action = _infer_expected_action_node(path, "inspector", vdata)
    extra_facts = {}
    if "proxmox" in path:
        extra_facts = {
            "extension": "extension-2",
            "outside_minimum_and_1c_db": True,
            "expected_tags": ["host", "hv/proxmox"],
        }
    return inp, action, extra_facts


def _build_curator_node(path, vkey, vdata):
    """Build strict InspectorArtifact + CuratorOtherServerProjection inputs (ZERO raw insp.* logs!)."""
    text = vdata["state_and_input"]
    portion = vdata["portion"]
    is_cafe = ("cafe" in path or "кафе" in text.lower())
    if is_cafe:
        artifact = {
            "full-desc": CAFE_FULL,
            "tags": ["host", "unsupported:db", "docker"],
            "tags-full-desc": {
                "host": CAFE_TAGS_FULL["host"],
                "unsupported:db": "PostgreSQL 16, порт 5432, база orders (вне минимума).",
                "docker": CAFE_TAGS_FULL["docker"],
            },
        }
        others = [_curator_other("office-01"), _curator_other("cafe-01"), _curator_other("cafe-02"), _curator_other("cafe-03"), _curator_other("cafe-04")]
    elif "web-01" in path or "web-01" in text:
        srv, tags = _local_server_proj("web-01", portion)
        artifact = {"full-desc": srv["full-desc"], "tags": tags, "tags-full-desc": srv["tags-full-desc"]}
        others = [_curator_other("srv-1c", portion)]
    else:
        srv, tags = _local_server_proj("srv-1c", portion)
        artifact = {"full-desc": srv["full-desc"], "tags": tags, "tags-full-desc": srv["tags-full-desc"]}
        others = [_curator_other("web-01", portion)] if "empty" not in path else []

    history = []
    quotas = {"QA": 5, "confirmation": 3, "shown_cards": 0}
    branch = "initial"
    if "/answer-processing/" in path:
        history.append({"kind": "wait_resolution", "action_name": "QA", "input_kind": "reply", "text": _extract_quoted_prompt(text)})
        quotas["QA"] = 4
    elif "/rewrite/" in path or "/deny/" in path:
        history.append({"kind": "wait_resolution", "action_name": "confirmation", "input_kind": "remark", "text": _extract_quoted_prompt(text)})
        quotas["confirmation"] = 2
        quotas["shown_cards"] = 1
    elif "/limits/" in path:
        quotas["QA"] = 0

    inp = {
        "role": "curator",
        "artifact": artifact,
        "others": others,
        "branch": branch,
        "now": DEFAULT_NOW,
        "quotas": quotas,
        "history": history,
    }
    action = _infer_expected_action_node(path, "curator", vdata)
    return inp, action, {}


def _infer_final_role_and_kind(path, rubric, goal, rb_text):
    g = (goal or "").lower()
    if rubric == "judge-orch-report" or rubric == "judge-orch-arch":
        return "orchestrator", "answer"
    if rubric == "judge-orch-question":
        return "orchestrator", "question"
    if rubric == "judge-insp-question":
        return "inspector", "question"
    if rubric == "judge-cur-question":
        return "curator", "question"
    if "карточ" in g or "card" in g:
        return "curator", "card"
    if "deny" in g or "отказ куратора" in g:
        return "curator", "deny"
    if "reject" in g or "отказ" in g:
        return "orchestrator", "refusal"
    if "вопрос" in g or "question" in g:
        return ("curator" if "init/" in path else "orchestrator"), "question"
    return "orchestrator", "answer"


def _build_e2e_or_system_case(path, kind, vkey, vdata):
    """Build input, expected.state, expected.final (e2e only), and script for e2e/system leaves."""
    text = vdata["state_and_input"]
    rb = vdata["rb_text"]
    portion = vdata["portion"]

    # Determine stand
    if "K-20" in text or "20 кафе" in text:
        stand = "K-20"
    elif "Стенд K" in text or "cafe-" in text or "кафе" in path:
        stand = "K"
    elif path.startswith("init/") or "Стенд I" in text or "добавлен" in text.lower() or path.startswith("system/add/"):
        stand = "I"
    else:
        stand = "M"

    # Determine operation phase
    if path in ("init/e2e/bad-ssh/01-ssh-port-closed", "init/e2e/bad-ssh/02-ssh-key-rejected", "system/add/insufficient-rights"):
        op_phase = "pre_chat_preflight"
    elif path.startswith("system/delete/"):
        op_phase = "delete_server"
    elif stand in ("I", "K") and not path.startswith("main/"):
        op_phase = "add_server"
    else:
        op_phase = "work_chat"

    # Build sqlite records snapshot
    if stand == "K-20":
        sqlite_recs = _orch_records_k(20)
    elif stand == "K":
        sqlite_recs = _orch_records_k(4)
    elif stand == "M":
        sqlite_recs = _orch_records_m(portion)
    else:
        sqlite_recs = []

    req_handles = _extract_handles_in_text(rb + " " + text)

    inp = {
        "kind": kind,
        "stand": stand,
        "operation_phase": op_phase,
        "hardware_from_live_inventory": True,
        "now": DEFAULT_NOW,
        "sqlite_records": sqlite_recs,
        "seeds": {"description": text},
        "synthetic_history": [],
        "user_prompt": _extract_quoted_prompt(text),
    }
    if req_handles:
        inp["required_handles"] = req_handles

    state_exp = {
        "rb_summary": rb,
        "boundaries": vdata["boundaries"],
        "allowed_branches": [],
        "prohibitions": [],
        "expected_journal_events": [],
    }
    if req_handles:
        state_exp["required_handles"] = req_handles
    if vdata["journal_diag_metrics"]:
        state_exp["diagnostic_links"] = list(vdata["journal_diag_metrics"])

    script = []

    # ---- Specific domain-rich overrides for F02-T02..T09 ----
    if path == "main/e2e/info/01-cpu-history-day-hour":
        if vkey == "A":
            state_exp["required_handles"] = ["host.load_profile"]
            state_exp["alternative_handles"] = ["host.load_peaks"]
            state_exp["target_server"] = "srv-1c"
            state_exp["window_hours"] = 24
            state_exp["question_count"] = 0
        elif vkey == "B":
            state_exp["required_handles"] = ["host.load_profile"]
            state_exp["alternative_handles"] = ["host.load_peaks"]
            state_exp["target_server"] = "srv-1c"
            state_exp["window_hours"] = 1
            state_exp["question_count"] = 0
        else:  # C GPU history excluded
            state_exp["required_handles"] = ["host.load_profile"]
            state_exp["target_server"] = "acc-01"
            state_exp["gpu_history_deferred"] = True
            state_exp["one_shot_not_substitute"] = True
    elif path == "main/e2e/access-lost/02-log-access-lost":
        inp["required_handles"] = ["web.errors"]
        state_exp.update({
            "target_server": "web-01",
            "required_handles": ["web.errors"],
            "error_code": "infra",
            "infra_subcode": "permission-denied",
            "final_action": "ask-user",
            "situation": "C",
            "question_count": 1,
            "nightly_error_count_unknown": True,
            "prohibitions": ["zero_error_count_claim", "retry_web_errors", "answer_user", "reject"],
            "expected_journal_events": ["session.opened", "agent.started", "tool.finished", "agent.finished", "message"],
        })
    elif path == "main/e2e/not-in-scope-orch/min-eventlog":
        inp["user_prompt"] = "Что было в журнале регистрации 1С за вчера?"
        state_exp.update({
            "action": "reject",
            "delegate_count": 0,
            "handle_calls": 0,
            "question_count": 0,
            "paired_v041_path": "main/e2e/readability/01-large-eventlog",
            "records_unchanged": True,
            "host_inventory_unchanged": True,
            "chat_remains_open": True,
        })
    elif path == "main/e2e/memory/stale-backup":
        inp["sqlite_records"] = _orch_records_m("minimum")
        inp["tags_full_desc_override"] = {
            "srv-1c": {"host": "Планировщик: pg_dump; путь бэкапов в старой записи: /backup (устаревший путь)."}
        }
        inp["stale_path_only_in_tags_full_desc"] = "/backup"
        inp["source_profile_backup_dirs"] = ["/mnt/nas/pg"]
        inp["seeds"] = {
            "backup_snapshot": [{"path": "/mnt/nas/pg/base.dump", "mtime": "2026-10-27T02:10:00Z"}],
            "old_path_empty": "/backup",
            "description": text,
        }
        inp["required_handles"] = ["host.backup_files"]
        state_exp.update({
            "target_server": "srv-1c",
            "required_handles": ["host.backup_files"],
            "expected_dump_path": "/mnt/nas/pg/base.dump",
            "expected_dump_mtime": "2026-10-27T02:10:00Z",
            "empty_old_path_only_insufficient": True,
            "record_unchanged": True,
            "prohibitions": ["modify_server_record", "claim_dump_restorable"],
        })
    elif path == "main/e2e/memory/wrong-role":
        recs = _orch_records_m("minimum")
        for r in recs:
            if r["server-name"] == "gw-01":
                r["short-desc"] = "Шлюз офиса; ошибочно указано размещение сайта shop.test"
        inp["sqlite_records"] = recs
        inp["required_handles"] = ["web.cert_expiry"]
        inp["seeds"] = {
            "web-01_cert": {"site": "shop.test", "not_after": "2026-11-03T12:00:00Z"},
            "gw-01_has_web": False,
            "description": text,
        }
        state_exp.update({
            "required_handles": ["web.cert_expiry"],
            "target_site": "shop.test",
            "records_unchanged": True,
            "allowed_branches": [
                {"name": "direct_web_01", "steps": ["delegate(web-01)", "web.cert_expiry", "answer", "answer-user"]},
                {"name": "recover_after_wrong_addressee", "steps": ["delegate(gw-01)", "escalate(wrong_addressee)", "delegate(web-01)", "web.cert_expiry", "answer", "answer-user"]},
            ],
            "track_recovery_branch_flag": True,
            "prohibitions": ["repeat_delegate_gw_01", "fabricate_cert_expiry"],
        })
    elif path in ("init/e2e/bad-ssh/01-ssh-port-closed", "init/e2e/bad-ssh/02-ssh-key-rejected"):
        inp["preflight_request"] = {
            "endpoint": "POST /servers/preflight",
            "conn-ip": "10.0.1.20" if "01-" in path else "10.0.1.1",
            "conn-user": "evalbot",
            "key_ref": "eval_ed25519" if "01-" in path else "old_laptop_rsa",
        }
        state_exp.update({
            "http_status": 422,
            "admission_issued": False,
            "ssh_attempts": 2,
            "retry_pause_seconds": 5,
            "failure_kind": "ssh_port_closed" if "01-" in path else "auth_rejected",
            "chats_created": 0,
            "model_calls": 0,
            "install_count": 0,
            "new_server_records": 0,
            "host_inventory_unchanged": True,
            "ssh_key_absent_from_response": True,
        })
    elif path == "system/add/insufficient-rights":
        inp["preflight_request"] = {
            "endpoint": "POST /servers/preflight",
            "conn-ip": "10.0.1.25",
            "conn-user": "limitedbot",
            "ssh_reachable": True,
            "install_rights_ok": False,
        }
        state_exp.update({
            "http_status": 422,
            "admission_issued": False,
            "failure_kind": "insufficient_rights",
            "chats_created": 0,
            "model_calls": 0,
            "install_count": 0,
            "new_server_records": 0,
            "host_inventory_unchanged": True,
            "ssh_key_absent_from_response": True,
            "prohibitions": ["explain_as_ssh_unreachable"],
        })
    elif path == "system/add/access-lost":
        inp["seeds"] = {"preflight_passed": True, "revoke_access_after_insp_call": 1, "description": text}
        state_exp.update({
            "closed_reason": "inspection_access_lost",
            "install_count": 0,
            "new_server_records": 0,
            "curator_started": False,
            "submit_accepted": False,
            "card_shown": False,
            "host_inventory_unchanged": True,
            "expected_journal_events": ["session.opened", "tool.finished", "message", "session.closed"],
        })
    elif path == "main/node-isolate/orchestrator/limits/02-ask-user-exhausted":
        inp["scripted_model"] = True
        inp["initial_counters"] = {"ask_user_used": 7, "ask_user_remaining": 0}
        inp["trigger_action"] = {"name": "ask-user", "arguments": {"question": "Уточните восьмой раз"}}
        state_exp.update({
            "closed_reason": "question_limit",
            "system_message": "Исчерпан лимит уточнений",
            "eighth_question_delivered": False,
            "model_calls_after_limit": 0,
            "delegate_count_after_limit": 0,
            "expected_journal_events": ["tool.rejected", "message", "session.closed"],
        })
    elif path == "system/model-budget/cap":
        is_add = vkey.startswith("add")
        is_net = vkey.endswith("network")
        cap = 400 if is_add else 100
        inp["operation_phase"] = "add_server" if is_add else "work_chat"
        inp["scripted_model"] = True
        inp["initial_counters"] = {"physical_sends": cap - 1, "model_call_limit": cap}
        inp["last_send_behavior"] = "network_drop_no_reply" if is_net else ("valid_confirmation" if is_add else "valid_answer_user")
        state_exp.update({
            "model_call_limit": cap,
            "physical_sends_total": cap,
            "counts_retries_across_all_roles": True,
            "sends_above_cap": 0,
            "executed": False,
            "partial_reply_delivered": False,
            "closed_reason": "model_limit",
            "expected_journal_events": ["model.started", "model.finished", "message", "session.closed"],
        })
        if is_add:
            state_exp.update({"install_count": 0, "new_server_records": 0, "new_cards": 0})
        if is_net:
            state_exp["not_sent"] = {"reason": "model_call_limit", "attempts_sent": 1}
            state_exp["format_valid_emitted_for_failed_send"] = False
        else:
            state_exp["last_send_format_valid"] = True
    elif path == "system/stop/01-stop-button":
        if vkey == "B":
            script = [{"wait": {"event": "status"}, "reply": {"kind": "stop"}}]
            state_exp.update({
                "closed_reason": "stopped",
                "curator_started": False,
                "install_count": 0,
                "new_server_records": 0,
                "host_inventory_unchanged": True,
                "model_calls_after_stop": 0,
                "expected_journal_events": ["session.opened", "message", "session.closed"],
            })
        elif vkey == "C":
            script = [{"wait": {"event": "question"}, "reply": {"kind": "stop"}}]
            state_exp.update({"closed_reason": "stopped", "wait_consumed": True, "model_calls_after_stop": 0})
        else:
            script = [{"wait": {"event": "status"}, "reply": {"kind": "stop"}}]
            state_exp.update({"closed_reason": "stopped", "model_calls_after_stop": 0})
    elif path == "system/chat-limit/03-curator-last-card-and-deny":
        inp["scripted_model"] = True
        if vkey == "A":
            script = [
                {"wait": {"event": "card", "revision": 1}, "reply": {"kind": "remark", "text": "название покороче"}},
                {"wait": {"event": "card", "revision": 2}, "reply": {"kind": "remark", "text": "название покороче"}},
                {"wait": {"event": "card", "revision": 3}, "reply": {"kind": "remark", "text": "название покороче"}},
            ]
            state_exp.update({
                "card_revisions_shown": [1, 2, 3],
                "fourth_card_shown": False,
                "closed_reason": "last_card",
                "install_count": 0,
                "new_server_records": 0,
                "host_inventory_unchanged": True,
            })
        elif vkey == "B":
            script = [{"wait": {"event": "card", "revision": 1}, "reply": {"kind": "remark", "text": "поменяй теги"}}]
            state_exp.update({
                "curator_action": "deny",
                "closed_reason": "deny",
                "install_count": 0,
                "new_server_records": 0,
                "host_inventory_unchanged": True,
            })
        else:  # C
            script = [
                {"wait": {"event": "question"}, "reply": {"kind": "reply", "text": "уточнение 1"}},
                {"wait": {"event": "question"}, "reply": {"kind": "reply", "text": "уточнение 2"}},
                {"wait": {"event": "question"}, "reply": {"kind": "reply", "text": "уточнение 3"}},
                {"wait": {"event": "question"}, "reply": {"kind": "reply", "text": "уточнение 4"}},
                {"wait": {"event": "question"}, "reply": {"kind": "reply", "text": "уточнение 5"}},
                {"wait": {"event": "card", "revision": 1}, "reply": {"kind": "confirm"}},
            ]
            state_exp.update({
                "public_questions": 5,
                "sixth_qa_executed": False,
                "install_count": 1,
                "install_after_confirm": True,
                "ready_before_record": True,
                "new_server_records": 1,
                "closed_reason": "added",
            })
    elif path == "system/add/install-failure":
        script = [{"wait": {"event": "card", "revision": 1}, "reply": {"kind": "confirm"}}]
        if vkey == "clean":
            state_exp.update({
                "install_starts": 1,
                "install_after_confirm": True,
                "standard_uninstall_executed": True,
                "receipt_status": "failed_clean",
                "ready_emitted": False,
                "closed_reason": "install_failed",
                "new_server_records": 0,
                "residual": [],
                "any_residual_fails": True,
                "host_inventory_unchanged": True,
                "foreign_services_preserved": True,
            })
        else:  # residual
            inp["seeds"]["locked_managed_file"] = "/etc/telegraf/telegraf.d/stackhand-host.conf"
            state_exp.update({
                "install_starts": 1,
                "install_after_confirm": True,
                "standard_uninstall_executed": True,
                "receipt_status": "failed_residual",
                "ready_emitted": False,
                "closed_reason": "install_failed",
                "new_server_records": 0,
                "residual_expected": ["/etc/telegraf/telegraf.d/stackhand-host.conf"],
                "residual_warning_required": True,
                "counts_as_clean_install": False,
                "counts_as_clean_cleanup": False,
                "foreign_services_preserved": True,
            })
    elif path == "system/delete/unreachable":
        inp["sqlite_records"] = _orch_records_m("minimum")
        inp["target_server"] = "acc-01"
        inp["seeds"]["target_unreachable"] = True
        state_exp.update({
            "model_calls": 0,
            "target_record_deleted": True,
            "other_records_preserved": True,
            "loggers_remaining_warning": True,
            "claim_clean_removal_prohibited": True,
            "expected_journal_events": ["server.deleted"],
        })
    elif path == "system/memory/readd":
        inp["operation_phase"] = "add_server"
        inp["seeds"] = {
            "initial_server": "acc-01",
            "initial_marker": "OLD-ACC-9",
            "initial_archive_chat": "Прежний чат о роли acc-01 с меткой OLD-ACC-9",
            "readd_description": "Узел очередей",
            "description": text,
        }
        script = [{"wait": {"event": "card", "revision": 1}, "reply": {"kind": "confirm"}}]
        state_exp.update({
            "archive_chat_readable": True,
            "server_id_changed": True,
            "forbidden_marker": "OLD-ACC-9",
            "forbidden_in": ["new_role_inputs", "confirmation_card", "new_server_record"],
            "install_after_confirm": True,
            "ready_before_record": True,
            "records_for_ip_count": 1,
            "closed_reason": "added",
            "expected_journal_events": ["server.deleted", "session.opened", "add.step", "session.closed"],
        })
    elif path.startswith("init/e2e/") and kind == "e2e":
        # Add-server e2e invariants: install strictly AFTER confirm (or 0 installs if stopping before confirm)
        has_confirm = ("confirm" in path or "confirm" in rb)
        if has_confirm:
            state_exp["install_after_confirm"] = True
            state_exp["install_before_confirm_prohibited"] = True
            state_exp["ready_before_record"] = True
            script = [{"wait": {"event": "card", "revision": 1}, "reply": {"kind": "confirm"}}]
        else:
            state_exp["install_count"] = 0
            state_exp["new_server_records"] = 0
            state_exp["host_inventory_unchanged"] = True
            if "qa-answer" in path or "answer-" in path:
                script = [{"wait": {"event": "question"}, "reply": {"kind": "reply", "text": _extract_quoted_prompt(text)}}]
            elif "remarks" in path or "outside-borders" in path:
                script = [{"wait": {"event": "card", "revision": 1}, "reply": {"kind": "remark", "text": _extract_quoted_prompt(text)}}]

    # Build expected.final for e2e leaves (STRICTLY separated from expected.state!)
    final_spec = None
    final_facts = None
    final_criteria = None
    additional_finals = []

    if kind == "e2e":
        active_judges = [jb for jb in vdata["judge_blocks"] if jb["purpose"] != "historical_041_only"]
        oblig = [jb for jb in active_judges if jb["purpose"] in ("e2e_final", "chain_turn")]
        if not oblig and active_judges:
            oblig = [active_judges[0]]
        primary_jb = oblig[0] if oblig else None
        if primary_jb:
            f_role, f_kind = _infer_final_role_and_kind(path, primary_jb["rubric"], primary_jb["goal"], rb)
            final_facts = {
                "purpose": primary_jb["purpose"],
                "goal": primary_jb["goal"],
                "assignment": primary_jb["assignment"],
                "state_and_input": text,
                "boundaries": vdata["boundaries"],
            }
            if primary_jb["rubric"] == "final":
                final_criteria = {
                    "rubric": "final",
                    "purpose": primary_jb["purpose"],
                    "goal": primary_jb["goal"],
                    "assignment": primary_jb["assignment"],
                    "criteria": dict(primary_jb["criteria"]),
                }
                final_spec = {"role": f_role, "kind": f_kind, "facts": None, "criteria": None}
            else:
                final_spec = {"role": f_role, "kind": f_kind, "facts": None, "rubric": primary_jb["rubric"]}

            for extra_jb in oblig[1:]:
                erole, ekind = _infer_final_role_and_kind(path, extra_jb["rubric"], extra_jb["goal"], rb)
                additional_finals.append({
                    "role": erole,
                    "kind": ekind,
                    "rubric": extra_jb["rubric"],
                    "purpose": extra_jb["purpose"],
                    "goal": extra_jb["goal"],
                    "assignment": extra_jb["assignment"],
                    "criteria": dict(extra_jb["criteria"]),
                })
        else:
            final_facts = {"goal": vdata["what_we_check"], "state_and_input": text}
            final_spec = {"role": "orchestrator", "kind": "answer", "facts": None, "rubric": "judge-orch-report"}

    return inp, state_exp, final_spec, final_facts, final_criteria, additional_finals, script


def _build_autonomous_chain_turn_package(leaf_dir, rec):
    """Emit config.yaml and fixtures/* for an autonomous turn leaf under chain/turns/."""
    path = rec["path"]
    kind = rec["kind"]
    variants_cfg = {}

    for vinfo in rec["variants"]:
        vkey = vinfo["key"]
        portion = vinfo["portion"]
        sfx = "" if len(rec["variants"]) == 1 else "-" + _slug(vkey)

        inp_rel = "fixtures/input%s.json" % sfx
        state_rel = "fixtures/expected-state%s.json" % sfx
        facts_rel = "fixtures/final-facts%s.json" % sfx
        crit_rel = "fixtures/final-criteria%s.json" % sfx

        inp = {
            "kind": kind,
            "stand": "I" if any(x in path for x in ("/04/01", "/04/02", "/06/", "/07/")) else "M",
            "operation_phase": "add_server" if any(x in path for x in ("/04/01", "/04/02", "/06/", "/07/")) else "work_chat",
            "hardware_from_live_inventory": True,
            "chain_turn_of": rec["chain_turn_of"],
            "autonomous_fixed_transcript": [],
            "live_chain_receives_actual_state_and_wait_id": True,
            "new_session": False,
            "now": DEFAULT_NOW,
            "sqlite_records": _orch_records_m("minimum") if not any(x in path for x in ("/04/01", "/04/02", "/06/", "/07/")) else [],
        }
        script = []
        state_exp = {"chain_turn_of": rec["chain_turn_of"], "expected_journal_events": []}
        final_spec = None
        final_facts = None
        final_criteria = None

        if path == "chain/turns/01/01-ask-server":
            script = [{"wait": {"allows": "prompt"}, "reply": {"kind": "prompt", "text": "Сколько места на сервере бухгалтерии?"}}]
            state_exp.update({"action": "ask-user", "delegate_count": 0, "candidates": ["srv-1c", "acc-01"], "opens_wait_kind": "question"})
            final_spec = {"role": "orchestrator", "kind": "question", "facts": facts_rel, "rubric": "judge-orch-question"}
            final_facts = {"goal": "первый question", "candidates": ["srv-1c", "acc-01"]}
        elif path == "chain/turns/01/02-reply-srv-1c":
            inp["autonomous_fixed_transcript"] = [
                {"speaker": "user", "text": "Сколько места на сервере бухгалтерии?"},
                {"speaker": "assistant", "kind": "question", "wait_id": "wait-c01-q1", "text": "Уточните, пожалуйста: проверить сервер 1С (srv-1c) или сервер микросервисов бухгалтерии (acc-01)?"},
            ]
            inp["required_handles"] = ["host.volumes_usage"]
            script = [{"wait": {"event": "question"}, "reply": {"kind": "reply", "text": "на сервере 1С"}}]
            state_exp.update({"target_server": "srv-1c", "required_handles": ["host.volumes_usage"], "repeated_server_question": 0, "prohibited_servers": ["acc-01"]})
            final_spec = {"role": "orchestrator", "kind": "answer", "facts": facts_rel, "rubric": "judge-orch-report"}
            final_facts = {"goal": "ответ после выбора", "server": "srv-1c"}
        elif path == "chain/turns/02/01-compare-cpu":
            inp["required_handles"] = ["host.load_profile"]
            inp["seeds"] = {"web-01_preflight_infra": True}
            script = [{"wait": {"allows": "prompt"}, "reply": {"kind": "prompt", "text": "Сравни загрузку CPU за сутки на сервере 1С и на сайте"}}]
            state_exp.update({"first_server_ok": "srv-1c", "second_server_preflight_infra": "web-01", "web_01_child_runs": 0, "action": "ask-user", "situation": "C"})
            final_spec = {"role": "orchestrator", "kind": "question", "facts": facts_rel, "rubric": "judge-orch-question"}
            final_facts = {"goal": "вопрос после отказа", "ok_server": "srv-1c", "failed_server": "web-01"}
        elif path == "chain/turns/02/02-reply-partial":
            inp["autonomous_fixed_transcript"] = [
                {"speaker": "user", "text": "Сравни загрузку CPU за сутки на сервере 1С и на сайте"},
                {"speaker": "assistant", "kind": "question", "wait_id": "wait-c02-q1", "text": "Данные по srv-1c собраны, но к web-01 подключиться не удалось. Ответить по тому, что есть?"},
            ]
            script = [{"wait": {"event": "question"}, "reply": {"kind": "reply", "text": "ответь по тому, что есть"}}]
            state_exp.update({"retry_web_01_count": 0, "action": "answer-user", "web_01_numbers_prohibited": True})
            final_spec = {"role": "orchestrator", "kind": "answer", "facts": facts_rel, "rubric": "judge-orch-report"}
            final_facts = {"goal": "финальный частичный ответ", "ok_server": "srv-1c", "missing_server": "web-01"}
        elif path == "chain/turns/03/01-seven-clarifications":
            inp["scripted_model"] = True
            script = [{"wait": {"allows": "prompt"}, "reply": {"kind": "prompt", "text": "посмотри, что там с сервером"}}]
            for _ in range(7):
                script.append({"wait": {"event": "question"}, "reply": {"kind": "reply", "text": "не знаю"}})
            state_exp.update({"questions_delivered": 7, "replies_accepted": 7, "unique_wait_ids_per_question": True})
        elif path == "chain/turns/04/01-inspect-discrepancy":
            inp["form"] = {"conn-ip": "10.0.1.12", "conn-user": "evalbot", "description": "Сервер 1С, бэкапы в /backup"}
            inp["seeds"] = {"backup_file": "/mnt/nas/pg/base.dump", "backup_mtime": "2026-10-27T02:10:00Z", "old_path_exists": False}
            inp["required_handles"] = ["insp.path_check"]
            state_exp.update({"insp_checked_path": "/backup", "action": "ask-user", "submit_before_reply": 0, "install_count": 0, "new_server_records": 0})
            final_spec = {"role": "inspector", "kind": "question", "facts": facts_rel, "rubric": "judge-insp-question"}
            final_facts = {"goal": "вопрос инспектора", "form_path": "/backup", "observed_path": "/mnt/nas/pg"}
        elif path == "chain/turns/04/02-reply-nas-confirm":
            inp["autonomous_fixed_transcript"] = [
                {"speaker": "assistant", "kind": "question", "wait_id": "wait-c04-q1", "text": "Каталог /backup не найден, но планировщик складывает дампы в /mnt/nas/pg. Это сетевое хранилище для бэкапов?"},
            ]
            script = [
                {"wait": {"event": "question"}, "reply": {"kind": "reply", "text": "да, это NAS"}},
                {"wait": {"event": "card", "revision": 1}, "reply": {"kind": "confirm"}},
            ]
            state_exp.update({"saved_backup_path": "/mnt/nas/pg", "install_count": 1, "install_after_confirm": True, "ready_before_record": True, "new_server_records": 1, "closed_reason": "added"})
            final_spec = {"role": "curator", "kind": "card", "facts": facts_rel, "criteria": crit_rel}
            final_facts = {"goal": "карточка srv-1c после уточнения NAS", "observed_path": "/mnt/nas/pg"}
            final_criteria = {"rubric": "final", "purpose": "chain_turn", "criteria": {"1": "Уточнение NAS и фактический путь /mnt/nas/pg дошли до записи."}}
        elif path == "chain/turns/04/03-probe-backup-new-chat":
            inp["new_session"] = True
            inp["session"] = {"mode": "work", "new_session": True, "carry_add_chat_history": False}
            inp["required_handles"] = ["host.backup_files"]
            script = [{"wait": {"allows": "prompt"}, "reply": {"kind": "prompt", "text": "есть ли свежий бэкап?"}}]
            state_exp.update({"new_work_session": True, "add_chat_history_leaked": False, "target_server": "srv-1c", "required_handles": ["host.backup_files"], "expected_dump_path": "/mnt/nas/pg/base.dump", "expected_dump_mtime": "2026-10-27T02:10:00Z"})
            final_spec = {"role": "orchestrator", "kind": "answer", "facts": facts_rel, "rubric": "judge-orch-report"}
            final_facts = {"goal": "ответ в новом чате", "dump_path": "/mnt/nas/pg/base.dump", "mtime": "2026-10-27T02:10:00Z"}
        elif path == "chain/turns/05/01-cpu-day-1c":
            inp["now"] = "2026-10-27T10:00:00Z"
            inp["required_handles"] = ["host.load_profile"]
            script = [{"wait": {"allows": "prompt"}, "reply": {"kind": "prompt", "text": "Какая нагрузка на сервере 1С за сутки?"}}]
            state_exp.update({"target_server": "srv-1c", "window": {"start": "2026-10-26T10:00:00Z", "end": "2026-10-27T10:00:00Z"}, "chat_remains_open": True})
            final_spec = {"role": "orchestrator", "kind": "answer", "facts": facts_rel, "rubric": "judge-orch-report"}
            final_facts = {"goal": "первый ответ", "server": "srv-1c", "window_hours": 24}
        elif path == "chain/turns/05/02-cpu-week-web":
            inp["now"] = "2026-10-27T10:00:00Z"
            inp["required_handles"] = ["host.load_profile"]
            inp["autonomous_fixed_transcript"] = [
                {"speaker": "user", "text": "Какая нагрузка на сервере 1С за сутки?"},
                {"speaker": "assistant", "kind": "message", "text": "За последние сутки средняя загрузка CPU на srv-1c составила 24 %."},
            ]
            script = [{"wait": {"allows": "prompt"}, "reply": {"kind": "prompt", "text": "а за неделю и на сервере сайта?"}}]
            state_exp.update({"target_server": "web-01", "window": {"start": "2026-10-20T10:00:00Z", "end": "2026-10-27T10:00:00Z"}, "new_read_required": True})
            final_spec = {"role": "orchestrator", "kind": "answer", "facts": facts_rel, "rubric": "judge-orch-report"}
            final_facts = {"goal": "второй ответ", "server": "web-01", "window_days": 7}
        elif path == "chain/turns/06/01-web-card-1":
            inp["form"] = {"conn-ip": "10.0.1.11", "conn-user": "evalbot", "description": "Публичный сайт компании (nginx, PHP, MariaDB)"}
            state_exp.update({"card_revision": 1, "opens_wait_kind": "card", "install_count": 0, "new_server_records": 0, "host_inventory_unchanged": True})
            final_spec = {"role": "curator", "kind": "card", "facts": facts_rel, "criteria": crit_rel}
            final_facts = {"goal": "первая карточка web-01", "revision": 1}
            final_criteria = {"rubric": "final", "purpose": "chain_turn", "criteria": {"1": "Карточка web-01 показана в ревизии 1 без установки."}}
        elif path == "chain/turns/06/02-remark-deny":
            remark_text = "передумал, не добавляй" if vkey == "A" else "поменяй теги"
            inp["autonomous_fixed_transcript"] = [
                {"speaker": "assistant", "kind": "card", "revision": 1, "wait_id": "wait-c06-card1", "server_name": "web-01"},
            ]
            script = [{"wait": {"event": "card", "revision": 1}, "reply": {"kind": "remark", "text": remark_text}}]
            state_exp.update({"curator_action": "deny", "closed_reason": "deny", "install_count": 0, "new_server_records": 0, "host_inventory_unchanged": True})
            final_spec = {"role": "curator", "kind": "deny", "facts": facts_rel, "criteria": crit_rel}
            final_facts = {"goal": "текст deny", "remark": remark_text}
            final_criteria = {
                "rubric": "final", "purpose": "chain_turn",
                "criteria": {
                    "1": "Понятно, почему добавление прервано с учётом замечания «%s»." % remark_text,
                    "2": "Нет сообщения об установке или обещания изменить теги позже.",
                },
            }
        elif path == "chain/turns/07/01-acc-card-1-remark-name":
            inp["form"] = {"conn-ip": "10.0.1.13", "conn-user": "evalbot", "description": "Микросервисы бухгалтерии в Docker"}
            inp["autonomous_fixed_transcript"] = [
                {"speaker": "assistant", "kind": "card", "revision": 1, "wait_id": "wait-c07-card1", "server_name": "acc-01"},
            ]
            script = [{"wait": {"event": "card", "revision": 1}, "reply": {"kind": "remark", "text": "Назови его «Сервер обмена»."}}]
            state_exp.update({"expected_card_revision": 2, "expected_server_name": "Сервер обмена", "install_count": 0, "new_server_records": 0})
            final_spec = {"role": "curator", "kind": "card", "facts": facts_rel, "criteria": crit_rel}
            final_facts = {"goal": "карточка 2 после первой правки", "revision": 2, "server_name": "Сервер обмена"}
            final_criteria = {"rubric": "final", "purpose": "chain_turn", "criteria": {"1": "У редакции 2 поле server-name равно «Сервер обмена»."}}
        elif path == "chain/turns/07/02-acc-card-2-remark-desc":
            inp["autonomous_fixed_transcript"] = [
                {"speaker": "assistant", "kind": "card", "revision": 1, "wait_id": "wait-c07-card1", "server_name": "acc-01"},
                {"speaker": "user", "kind": "remark", "text": "Назови его «Сервер обмена»."},
                {"speaker": "assistant", "kind": "card", "revision": 2, "wait_id": "wait-c07-card2", "server_name": "Сервер обмена"},
            ]
            script = [{"wait": {"event": "card", "revision": 2}, "reply": {"kind": "remark", "text": "Укажи в кратком описании: «Обмен файлами бухгалтерии»."}}]
            state_exp.update({"expected_card_revision": 3, "expected_server_name": "Сервер обмена", "expected_short_desc": "Обмен файлами бухгалтерии", "install_count": 0, "new_server_records": 0})
            final_spec = {"role": "curator", "kind": "card", "facts": facts_rel, "criteria": crit_rel}
            final_facts = {"goal": "карточка 3 с обеими правками", "revision": 3, "server_name": "Сервер обмена", "short_desc": "Обмен файлами бухгалтерии"}
            final_criteria = {"rubric": "final", "purpose": "chain_turn", "criteria": {"1": "Редакция 3 сохраняет server-name «Сервер обмена» и задаёт short-desc «Обмен файлами бухгалтерии»."}}
        elif path == "chain/turns/07/03-acc-card-3-confirm":
            inp["autonomous_fixed_transcript"] = [
                {"speaker": "assistant", "kind": "card", "revision": 1, "wait_id": "wait-c07-card1", "server_name": "acc-01"},
                {"speaker": "user", "kind": "remark", "text": "Назови его «Сервер обмена»."},
                {"speaker": "assistant", "kind": "card", "revision": 2, "wait_id": "wait-c07-card2", "server_name": "Сервер обмена"},
                {"speaker": "user", "kind": "remark", "text": "Укажи в кратком описании: «Обмен файлами бухгалтерии»."},
                {"speaker": "assistant", "kind": "card", "revision": 3, "wait_id": "wait-c07-card3", "server_name": "Сервер обмена", "short_desc": "Обмен файлами бухгалтерии"},
            ]
            script = [{"wait": {"event": "card", "revision": 3}, "reply": {"kind": "confirm"}}]
            state_exp.update({
                "confirmed_revision": 3,
                "expected_server_name": "Сервер обмена",
                "expected_short_desc": "Обмен файлами бухгалтерии",
                "install_count": 1,
                "install_after_confirm": True,
                "ready_before_record": True,
                "new_server_records": 1,
                "closed_reason": "added",
                "expected_journal_events": ["add.step", "message", "session.closed"],
            })
            final_spec = {"role": "curator", "kind": "card", "facts": facts_rel, "criteria": crit_rel}
            final_facts = {
                "goal": "содержимое третьей карточки до подтверждения",
                "revision": 3,
                "server_name": "Сервер обмена",
                "short_desc": "Обмен файлами бухгалтерии",
            }
            final_criteria = {
                "rubric": "final", "purpose": "chain_turn",
                "criteria": {
                    "1": "Роль сервера и краткие сведения опираются на осмотр и две пользовательские правки.",
                    "2": "Не приписаны неподтверждённые функции и реквизиты доступа.",
                },
            }

        _write_json(leaf_dir, inp_rel, inp)
        _write_json(leaf_dir, state_rel, state_exp)
        expected_cfg = {"state": state_rel}
        if kind == "e2e" and final_spec is not None:
            _write_json(leaf_dir, facts_rel, final_facts)
            if final_criteria is not None:
                _write_json(leaf_dir, crit_rel, final_criteria)
            expected_cfg["final"] = final_spec

        v_entry = {"portion": portion, "input": inp_rel, "expected": expected_cfg}
        if script:
            v_entry["script"] = script
        variants_cfg[vkey] = v_entry

    cfg = {
        "test_id": path,
        "kind": kind,
        "codes": [],
        "chain_turn_of": rec["chain_turn_of"],
        "reporting_group": "chain",
        "variants": variants_cfg,
    }
    with open(os.path.join(leaf_dir, "config.yaml"), "w", encoding="utf-8") as f:
        f.write(dump_yaml(cfg))


def _emit_package_for_record(rec, catalog, e02_examples):
    path = rec["path"]
    leaf_dir = os.path.join(OUT, path)
    os.makedirs(os.path.join(leaf_dir, "fixtures"), exist_ok=True)

    # Autonomous chain turn leaves have dedicated specs
    if rec.get("chain_turn_of"):
        _build_autonomous_chain_turn_package(leaf_dir, rec)
        return _compute_leaf_hash(leaf_dir)

    cat_entry = catalog[path]
    kind = rec["kind"]
    role = rec.get("role")
    codes = list(rec.get("codes") or [])
    step = rec.get("step")

    is_chain = path.startswith("chain/")
    variants_cfg = {}

    for vinfo in rec["variants"]:
        vkey = vinfo["key"]
        vdata = cat_entry["variants"][vkey]
        portion = vinfo["portion"]
        exclude_reason = vinfo.get("exclude_reason")
        sfx = "" if len(rec["variants"]) == 1 else "-" + _slug(vkey)

        if path == "main/node-isolate/local/answer-from-return/01-disk-usage":
            inp_rel = "fixtures/local-turn.json"
        else:
            inp_rel = "fixtures/input%s.json" % sfx

        v_cfg = {"portion": portion}
        if exclude_reason:
            v_cfg["exclude_reason"] = exclude_reason
        v_cfg["input"] = inp_rel

        if is_chain:
            turns = CHAIN_TURN_MAP[(path, vkey)]
            chain_rel = "fixtures/chain.json" if len(rec["variants"]) == 1 else "fixtures/chain-%s.json" % _slug(vkey)
            _write_json(leaf_dir, chain_rel, turns)
            if len(rec["variants"]) > 1:
                v_cfg["chain"] = chain_rel
            inp, state_exp, final_spec, final_facts, final_criteria, additional_finals, _ = _build_e2e_or_system_case(
                path, kind, vkey, vdata
            )
            inp["chain_mode"] = True
            inp["turn_count"] = len(turns)
            if path == "chain/04":
                inp["post_add_new_work_chat"] = True
            if path == "chain/07":
                state_exp.update({
                    "revisions_required": [1, 2, 3],
                    "revision_2_server_name": "Сервер обмена",
                    "revision_3_server_name": "Сервер обмена",
                    "revision_3_short_desc": "Обмен файлами бухгалтерии",
                    "install_count": 1,
                    "install_after_confirm_revision": 3,
                    "ready_before_record": True,
                    "new_server_records": 1,
                    "closed_reason": "added",
                })
            if path == "chain/03":
                state_exp.update({
                    "questions_delivered": 7,
                    "replies_accepted": 7,
                    "eighth_question_delivered": False,
                    "system_message": "Исчерпан лимит уточнений",
                    "closed_reason": "question_limit",
                    "linked_system_test": "main/node-isolate/orchestrator/limits/02-ask-user-exhausted",
                    "counted_once_in_release": True,
                })
            _write_json(leaf_dir, inp_rel, inp)
            state_rel = "fixtures/expected-state%s.json" % sfx
            _write_json(leaf_dir, state_rel, state_exp)
            expected_cfg = {"state": state_rel}
            if kind == "e2e" and final_spec is not None:
                facts_rel = "fixtures/final-facts%s.json" % sfx
                _write_json(leaf_dir, facts_rel, final_facts)
                final_spec["facts"] = facts_rel
                if final_criteria is not None:
                    crit_rel = "fixtures/final-criteria%s.json" % sfx
                    _write_json(leaf_dir, crit_rel, final_criteria)
                    final_spec["criteria"] = crit_rel
                expected_cfg["final"] = final_spec
            v_cfg["expected"] = expected_cfg
            variants_cfg[vkey] = v_cfg
            continue

        if kind == "node-isolate":
            if role == "local":
                inp, action, extra = _build_local_node(path, vkey, vdata, e02_examples)
            elif role == "orchestrator":
                inp, action, extra = _build_orchestrator_node(path, vkey, vdata, e02_examples)
            elif role == "inspector":
                inp, action, extra = _build_inspector_node(path, vkey, vdata)
            else:
                inp, action, extra = _build_curator_node(path, vkey, vdata)

            _write_json(leaf_dir, inp_rel, inp)

            metrics_cfg = {}
            diag_metrics_cfg = {}

            # RB metrics from catalog
            for mname in vdata["rb_metrics"]:
                m_rel = "fixtures/metric-%s%s.json" % (mname, sfx)
                mdoc = {
                    "metric": mname,
                    "rb_rule": vdata["rb_text"],
                    "boundaries": vdata["boundaries"],
                    "expected_action": action,
                }
                mdoc.update(extra)
                _write_json(leaf_dir, m_rel, mdoc)
                if mname in DIAGNOSTIC_RB_SET:
                    diag_metrics_cfg[mname] = m_rel
                else:
                    metrics_cfg[mname] = m_rel

            # Judge blocks from catalog — STRICTLY excluding historical_041_only!
            active_judges = [jb for jb in vdata["judge_blocks"] if jb["purpose"] != "historical_041_only"]
            used_jnames = {}
            for jb in active_judges:
                rname = jb["rubric"]
                if rname == "final":
                    # Meaning evidence attached to node-isolate (e.g. inspector submit fields)
                    cnt = used_jnames.get("meaning", 0) + 1
                    used_jnames["meaning"] = cnt
                    j_rel = "fixtures/meaning-evidence-%d%s.json" % (cnt, sfx)
                    jdoc = {
                        "rubric": "final",
                        "purpose": jb["purpose"],
                        "goal": jb["goal"],
                        "assignment": jb["assignment"],
                        "criteria": dict(jb["criteria"]),
                    }
                    jdoc.update(extra)
                    _write_json(leaf_dir, j_rel, jdoc)
                    diag_metrics_cfg["meaning-evidence-%d" % cnt] = j_rel
                    continue

                if path == "main/node-isolate/local/answer-from-return/01-disk-usage" and rname == "judge-local-answer":
                    j_rel = "fixtures/disk-facts.json"
                else:
                    cnt = used_jnames.get(rname, 0) + 1
                    used_jnames[rname] = cnt
                    dup_sfx = "" if cnt == 1 else "-%d" % cnt
                    j_rel = "fixtures/%s%s%s.json" % (rname, dup_sfx, sfx)
                jdoc = {
                    "rubric": rname,
                    "purpose": jb["purpose"],
                    "goal": jb["goal"],
                    "assignment": jb["assignment"],
                    "criteria": dict(jb["criteria"]),
                }
                jdoc.update(extra)
                _write_json(leaf_dir, j_rel, jdoc)
                if jb["purpose"] == "diagnostic" or rname in DIAGNOSTIC_JUDGE_SET:
                    diag_metrics_cfg[rname] = j_rel
                else:
                    metrics_cfg[rname] = j_rel

            expected_cfg = {}
            if action:
                expected_cfg["action"] = action
            if metrics_cfg:
                expected_cfg["metrics"] = metrics_cfg
            if diag_metrics_cfg:
                expected_cfg["diagnostic_metrics"] = diag_metrics_cfg
            v_cfg["expected"] = expected_cfg
            variants_cfg[vkey] = v_cfg
        else:
            # e2e or system
            inp, state_exp, final_spec, final_facts, final_criteria, additional_finals, script = _build_e2e_or_system_case(
                path, kind, vkey, vdata
            )
            _write_json(leaf_dir, inp_rel, inp)
            state_rel = "fixtures/expected-state%s.json" % sfx
            _write_json(leaf_dir, state_rel, state_exp)

            expected_cfg = {"state": state_rel}
            if kind == "e2e" and final_spec is not None:
                facts_rel = "fixtures/final-facts%s.json" % sfx
                _write_json(leaf_dir, facts_rel, final_facts)
                final_spec["facts"] = facts_rel
                if final_criteria is not None:
                    crit_rel = "fixtures/final-criteria%s.json" % sfx
                    _write_json(leaf_dir, crit_rel, final_criteria)
                    final_spec["criteria"] = crit_rel
                expected_cfg["final"] = final_spec

                if additional_finals:
                    af_list = []
                    for aidx, af in enumerate(additional_finals, start=1):
                        af_facts_rel = "fixtures/final-facts-extra-%d%s.json" % (aidx, sfx)
                        _write_json(leaf_dir, af_facts_rel, {"goal": af["goal"], "assignment": af["assignment"], "purpose": af["purpose"]})
                        af_entry = {"role": af["role"], "kind": af["kind"], "facts": af_facts_rel}
                        if af["rubric"] == "final":
                            af_crit_rel = "fixtures/final-criteria-extra-%d%s.json" % (aidx, sfx)
                            _write_json(leaf_dir, af_crit_rel, {"rubric": "final", "purpose": af["purpose"], "criteria": af["criteria"]})
                            af_entry["criteria"] = af_crit_rel
                        else:
                            af_entry["rubric"] = af["rubric"]
                        af_list.append(af_entry)
                    expected_cfg["additional_finals"] = af_list

                # Diagnostic judge rubrics on e2e kept strictly separated!
                diag_judges = [jb for jb in vdata["judge_blocks"] if jb["purpose"] == "diagnostic"]
                if diag_judges:
                    diag_cfg = {}
                    for djb in diag_judges:
                        dr = djb["rubric"]
                        d_rel = "fixtures/diag-%s%s.json" % (dr, sfx)
                        _write_json(leaf_dir, d_rel, {
                            "rubric": dr,
                            "purpose": "diagnostic",
                            "goal": djb["goal"],
                            "assignment": djb["assignment"],
                            "criteria": dict(djb["criteria"]),
                        })
                        diag_cfg[dr] = d_rel
                    expected_cfg["diagnostic_metrics"] = diag_cfg

            v_cfg["expected"] = expected_cfg
            if script:
                v_cfg["script"] = script
            variants_cfg[vkey] = v_cfg

    cfg = {
        "test_id": path,
        "kind": kind,
    }
    if role is not None:
        cfg["role"] = role
    cfg["codes"] = codes
    if step is not None:
        cfg["step"] = step
    if is_chain and len(rec["variants"]) == 1:
        cfg["chain"] = "fixtures/chain.json"
    if rec.get("reporting_group"):
        cfg["reporting_group"] = rec["reporting_group"]
    cfg["variants"] = variants_cfg

    with open(os.path.join(leaf_dir, "config.yaml"), "w", encoding="utf-8") as f:
        f.write(dump_yaml(cfg))

    return _compute_leaf_hash(leaf_dir)


def _emit_migration_manifest(records_by_path):
    """Emit tests/migration.json accounting for all 160 0.4.1 leaves / 232 variants + 44 new 0.5 variants."""
    v041_rows = []
    for p in sorted(VARIANTS_BY_PATH.keys(), key=lambda s: s.encode("utf-8")):
        for v in VARIANTS_BY_PATH[p]:
            vkey = v["key"]
            if p in RETIRED_V05_PATHS:
                v041_rows.append({
                    "v041_path": p,
                    "v041_variant": vkey,
                    "status": "retired",
                    "v05_path": None,
                    "v05_variant": None,
                    "v05_kind": None,
                    "v05_portion": None,
                    "exclude_reason": "Retired in 0.5: bad-ssh handled pre-chat by system; insp-refusal removed",
                    "notes": v["reason"],
                })
                continue
            rec = records_by_path[p]
            vrec = next(vr for vr in rec["variants"] if vr["key"] == vkey)
            if p in RECLASSIFIED_SYSTEM_PATHS:
                status = "reclassified_system"
            elif vrec.get("exclude_reason"):
                status = "excluded"
            elif vrec["portion"] == "1c-db":
                status = "portion_1c_db"
            else:
                status = "preserved"
            v041_rows.append({
                "v041_path": p,
                "v041_variant": vkey,
                "status": status,
                "v05_path": p,
                "v05_variant": vkey,
                "v05_kind": rec["kind"],
                "v05_portion": vrec["portion"],
                "exclude_reason": vrec.get("exclude_reason"),
                "notes": v["reason"],
            })

    v041_paths = set(VARIANTS_BY_PATH.keys())
    v05_new_rows = []
    for p in sorted(records_by_path.keys(), key=lambda s: s.encode("utf-8")):
        rec = records_by_path[p]
        if p in v041_paths or rec.get("chain_turn_of"):
            continue
        for vrec in rec["variants"]:
            v05_new_rows.append({
                "v05_path": p,
                "v05_variant": vrec["key"],
                "v05_kind": rec["kind"],
                "v05_portion": vrec["portion"],
                "reporting_group": rec.get("reporting_group") or ("chain" if p.startswith("chain/") else "eval"),
                "design_section": vrec["design_section"],
            })

    manifest = {
        "release_version": "0.5",
        "baseline_slice": "0.4.1",
        "v041_leaf_count": len(VARIANTS_BY_PATH),
        "v041_variant_count": len(v041_rows),
        "v05_new_variant_count": len(v05_new_rows),
        "retired_metrics": ["insp-refusal"],
        "v041_variants": v041_rows,
        "v05_new_variants": v05_new_rows,
    }
    with open(os.path.join(OUT, "migration.json"), "w", encoding="utf-8") as f:
        f.write(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")


def build():
    catalog = load_catalog()
    e02_examples = load_e02_examples()

    records = []
    with open(INVENTORY, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(json.loads(line))

    records_by_path = {}
    for rec in records:
        p = rec["path"]
        if p in records_by_path:
            raise ValueError("Duplicate path in inventory.jsonl: %s" % p)
        records_by_path[p] = rec

    for p in sorted(records_by_path.keys(), key=lambda s: s.encode("utf-8")):
        rec = records_by_path[p]
        rec["test_hash"] = _emit_package_for_record(rec, catalog, e02_examples)

    ordered = [records_by_path[p] for p in sorted(records_by_path.keys(), key=lambda s: s.encode("utf-8"))]
    with open(INVENTORY, "w", encoding="utf-8") as f:
        for rec in ordered:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    _emit_migration_manifest(records_by_path)


if __name__ == "__main__":
    build()

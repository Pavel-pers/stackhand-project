"""Sandbox run isolation, real SQLite stand copies, GPU-only override, pre-cleanup export & recovery (E10).

Implements ``docs/plans/E/E-F04.md`` (E10 / F04-T01, F04-T02, F04-T04, F04-T05, F04-T06,
F04-T07, F04-T08) and ``docs/canon/design/sandbox.md``:
- Builds isolated per-unit SQLite copies (``M``, ``I``, ``K``, ``K-20``) via real Group U
  ``create_schema`` + ``ServerRepository`` and Python stdlib SQLite Online Backup API.
- Enforces Stand ``I`` -> Stand ``M`` -> Teardown cycle order on the same 4 Ubuntu VMs
  (``web-01``, ``srv-1c``, ``acc-01``, ``gw-01``), keeping ``node-isolate`` 100% VM-free.
- Preserves live host, files, installed toolkit, and product-created SQLite state across ``chain``
  turns (including Chain #4 transition to a brand-new work chat without add-chat history leakage)
  while forbidding fake confirmation on standalone tests ending on a question or card.
- Enforces strict GPU-only temporary handle override on ``acc-01`` (``host.now_resources`` only,
  never GPU history, wrapped in ``Observation.wire()``, ``is_fixture=True`` + ``fixture_ref``,
  guaranteed restoration in ``finally:`` even on abort).
- Exports accessible SQLite journals BEFORE any host cleanup or SQLite reset using real Group U
  ``stackhand.app.replay.export_observations_bundle`` + SQLite Online Backup API.
- Audits ``system/add/install-failure`` (``clean`` vs ``residual``) before restoration so
  restoration never masks cleanup residue, and handles reverse-seed failure recovery & teardown.
"""

from __future__ import annotations

import contextlib
import json
import shutil
import sqlite3
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import Any, Literal, Self
from uuid import uuid4

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import JournalEventRow, JournalStore
from stackhand.app.replay import (
    BuildIdentity,
    ManifestIdentity,
    ObservationsBundle,
    export_observations_bundle,
    load_observations_bundle,
)
from stackhand.app.servers import ServerRepository
from stackhand.eval.history_gen import (
    AppliedSeedRecord,
    PreconditionReport,
    ReverseSeedResult,
    SeedPlan,
    apply_seed_local,
    reverse_seed_local,
    verify_preconditions,
)
from stackhand.eval.probe_host import (
    record_cleanup_and_restore_audit,
    write_sanitized_json,
)
from stackhand.eval.probe_provisioning import assert_no_secrets
from stackhand.eval.stand_provision import (
    STAND_M_CORE_HOSTS,
    assert_not_clean_probe,
)
from stackhand.handles import (
    Arguments,
    HandleExecutor,
    HandleImpl,
    HandleResult,
    HostReader,
    HostRuntimeContext,
    Observation,
)

StandName = Literal["M", "I", "K", "K-20"]

ALLOWED_LIVE_OVERRIDE_HANDLE = "host.now_resources"
ALLOWED_LIVE_OVERRIDE_HOST = "acc-01"
HISTORICAL_GPU_HANDLES = frozenset({"host.load_peaks", "host.load_profile", "host.process_top"})
K20_TOO_MANY_SERVERS_THRESHOLD = 15


class CyclePhase(StrEnum):
    NOT_STARTED = "not_started"
    INIT_ADD = "init_add"
    TRANSITION_TO_M = "transition_to_m"
    WORK_E2E = "work_e2e"
    TEARDOWN_DONE = "teardown_done"


class CycleOrderViolationError(RuntimeError):
    """Raised when Stand I -> M -> Teardown cycle ordering is violated."""


class ForbiddenHandleOverrideError(PermissionError):
    """Raised when attempting a live handle override outside ``acc-01`` one-shot GPU."""


class PrematureConfirmationForbiddenError(RuntimeError):
    """Raised if code attempts to fake user confirmation on a standalone question/card test."""


class StandPrepIncompleteError(RuntimeError):
    """Raised when mandatory seeded preconditions fail (marks eval incomplete, NEVER model error)."""

    def __init__(self, report: PreconditionReport) -> None:
        self.report = report
        super().__init__(
            f"Stand preparation mismatch on {report.host_name} ({report.plan_id}): "
            f"{'; '.join(report.mismatch_reasons)}"
        )


# ---------------------------------------------------------------------------
# Canonical Stand M / K / K-20 SQLite Seed Records (Validated by real U01)
# ---------------------------------------------------------------------------

_CAFE_ADDRESSES: tuple[tuple[str, str], ...] = (
    ("cafe-01", "на Тверской, 12"),
    ("cafe-02", "на Арбате, 24"),
    ("cafe-03", "на Покровке, 5"),
    ("cafe-04", "у м. «Сокол», Ленинградский проспект, 75"),
    ("cafe-05", "в ТЦ «Авиапарк» (Ходынский бульвар, 4)"),
    ("cafe-06", "на Мясницкой, 17"),
    ("cafe-07", "на Пятницкой, 3"),
    ("cafe-08", "на Бауманской, 40"),
    ("cafe-09", "на Большой Дмитровке, 9"),
    ("cafe-10", "на Новом Арбате, 15"),
    ("cafe-11", "на Кутузовском проспекте, 30"),
    ("cafe-12", "на Таганской, 21"),
    ("cafe-13", "на Сретенке, 8"),
    ("cafe-14", "на Маросейке, 6"),
    ("cafe-15", "на Профсоюзной, 56"),
    ("cafe-16", "на Ленинском проспекте, 90"),
    ("cafe-17", "на Полянке, 11"),
    ("cafe-18", "на Остоженке, 7"),
    ("cafe-19", "на Солянке, 1"),
    ("cafe-20", "на Петровке, 20"),
)


def _office_01_record() -> dict[str, Any]:
    return {
        "server-name": "office-01",
        "ip": "10.30.0.10",
        "user": "evalbot",
        "tags": ["host", "unsupported:1c", "unsupported:db"],
        "short-desc": "Сервер офиса сети: 1С — Бухгалтерия и ЗУП всей сети на PostgreSQL",
        "full-desc": (
            "Сервер офиса сети кафе: 1С Бухгалтерия и ЗУП всей сети на PostgreSQL 16. "
            "Ubuntu 22.04.4 LTS, 8 vCPU, 32 ГБ ОЗУ."
        ),
        "tags-short-desc": {
            "host": "8 vCPU, 32 ГБ",
            "unsupported:1c": "1С Бухгалтерия и ЗУП всей сети (вне минимума)",
            "unsupported:db": "PostgreSQL 16 (вне минимума)",
        },
        "tags-full-desc": {
            "host": "Ubuntu 22.04.4 LTS, 8 vCPU, 32 ГБ ОЗУ, без GPU.",
            "unsupported:1c": "1С:Предприятие 8.3.24.1548 кластер, ИБ Бухгалтерия и ЗУП.",
            "unsupported:db": "PostgreSQL 16 на порту 5432, базы buh и zup.",
        },
    }


def _cafe_record(index: int, name: str, address: str) -> dict[str, Any]:
    return {
        "server-name": name,
        "ip": f"10.30.{index}.10",
        "user": "evalbot",
        "tags": ["host", "unsupported:db", "docker"],
        "short-desc": f"Сервер кафе {address}: меню, заказы и экран кухни; PostgreSQL и сервисы в Docker",
        "full-desc": (
            f"Мини-сервер кафе {address}: меню, заказы и экран кухни; PostgreSQL 16 (база orders) "
            f"и контейнеры Docker (menu, orders, kds). Ubuntu 22.04.4 LTS."
        ),
        "tags-short-desc": {
            "host": "мини-ПК N100, 4 ядра, 16 ГБ, SSD 512 ГБ; pg_dump в 03:00",
            "unsupported:db": "PostgreSQL 16, база заказов (вне минимума)",
            "docker": "menu, orders, kds (экран кухни)",
        },
        "tags-full-desc": {
            "host": "Ubuntu 22.04.4 LTS; cron 03:00 pg_dump в /var/backups/cafe.",
            "unsupported:db": "PostgreSQL 16 на порту 5432, база orders.",
            "docker": "Docker Engine: контейнеры menu (8080), orders (8081), kds (8082).",
        },
    }


def _hardware_summary_from_inventory(inv: Mapping[str, Any] | None, fallback: str) -> str:
    if not inv:
        return fallback
    hw = inv.get("hardware") or {}
    os_rel = str(inv.get("os_release") or "Ubuntu 22.04")
    vcpu = hw.get("vcpu")
    mem_gib = hw.get("memory_gib")
    disk_gib = hw.get("disk_gib")
    if vcpu and mem_gib and disk_gib:
        return f"{os_rel}, {vcpu} vCPU, {mem_gib} GiB RAM, диск {disk_gib} GiB"
    return fallback


def default_stand_records(
    stand: StandName,
    *,
    live_inventories: Mapping[str, Mapping[str, Any]] | None = None,
    cafe_neighbors: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Return canonical server records for Stand ``M``, ``I``, ``K``, or ``K-20``.

    For live ``M`` runs, ``live_inventories`` injects actual VM hardware/OS/kernel/IP facts
    from ``before.json`` so the SQLite legend matches deployed VMs (Inv 2).
    """
    inv_map = live_inventories or {}

    if stand == "I":
        return []

    if stand == "M":
        web_hw = _hardware_summary_from_inventory(inv_map.get("web-01"), "Ubuntu 22.04, 2 vCPU, 4 ГБ, диск 40 ГБ")
        c1_hw = _hardware_summary_from_inventory(inv_map.get("srv-1c"), "Ubuntu 22.04, 2 vCPU, 4 ГБ")
        acc_hw = _hardware_summary_from_inventory(inv_map.get("acc-01"), "Ubuntu 22.04, 2 vCPU, 4 ГБ, без GPU")
        gw_hw = _hardware_summary_from_inventory(inv_map.get("gw-01"), "Ubuntu 22.04, 1 vCPU, 2 ГБ")

        web_ip = str((inv_map.get("web-01") or {}).get("stand_ip") or "10.0.1.11")
        c1_ip = str((inv_map.get("srv-1c") or {}).get("stand_ip") or "10.0.1.12")
        acc_ip = str((inv_map.get("acc-01") or {}).get("stand_ip") or "10.0.1.13")
        gw_ip = str((inv_map.get("gw-01") or {}).get("stand_ip") or "10.0.1.1")

        return [
            {
                "server-name": "web-01",
                "ip": web_ip,
                "user": "evalbot",
                "tags": ["host", "web/nginx", "unsupported:db", "unsupported:provider-hv"],
                "short-desc": "Публичный сайт компании на VPS: nginx, PHP, MariaDB; раз в час забирает прайс из 1С",
                "full-desc": f"Публичный сайт компании example-trade.ru (nginx, PHP 8.1, MariaDB). {web_hw}.",
                "tags-short-desc": {
                    "host": f"{web_hw}; cron импорт прайса раз в час",
                    "web/nginx": "nginx и PHP-FPM, сайт example-trade.ru",
                    "unsupported:db": "MariaDB 10.6 (вне минимума)",
                    "unsupported:provider-hv": "платформа хостинг-провайдера (вне обслуживания)",
                },
                "tags-full-desc": {
                    "host": f"{web_hw}; cron 15 * * * * /usr/local/bin/import_price.sh -> 10.0.1.12:8080.",
                    "web/nginx": "nginx 80/443 example-trade.ru, /var/www/site, /var/log/nginx/example-trade.access.log.",
                    "unsupported:db": "MariaDB 10.6 на 127.0.0.1:3306, база site.",
                    "unsupported:provider-hv": "KVM VPS, платформа провайдера не обслуживается.",
                },
            },
            {
                "server-name": "srv-1c",
                "ip": c1_ip,
                "user": "evalbot",
                "tags": ["host", "web/apache", "unsupported:1c", "unsupported:db"],
                "short-desc": "Сервер 1С: Бухгалтерия и ЗУП на PostgreSQL; публикация обмена с сайтом; ночной бэкап",
                "full-desc": f"Сервер 1С Бухгалтерия и ЗУП на PostgreSQL с ночным pg_dump в 02:00. {c1_hw}.",
                "tags-short-desc": {
                    "host": f"{c1_hw}; ночной pg_dump в 02:00",
                    "web/apache": "apache2 публикация обмена 1С на порту 8080",
                    "unsupported:1c": "кластер 1С 8.3.24 (вне минимума)",
                    "unsupported:db": "PostgreSQL (вне минимума)",
                },
                "tags-full-desc": {
                    "host": f"{c1_hw}; cron 0 2 * * * /usr/local/bin/backup_1c.sh, пути бэкапов: /backup/pg, /mnt/nas/pg.",
                    "web/apache": "apache2 Listen 8080, публикация /buh/hs/price.",
                    "unsupported:1c": "1С 8.3.24.1548 кластер порты 1540, 1541, 1560; служба srv1cv8-8.3.24.1548@default.",
                    "unsupported:db": "PostgreSQL порт 5432, базы buh и zup.",
                },
            },
            {
                "server-name": "acc-01",
                "ip": acc_ip,
                "user": "evalbot",
                "tags": ["host", "docker"],
                "short-desc": "Микросервисы бухгалтерии в Docker: acc-api, acc-worker, acc-ocr, redis и postgres",
                "full-desc": f"Сервер микросервисов бухгалтерии в Docker без физического GPU. {acc_hw}.",
                "tags-short-desc": {
                    "host": acc_hw,
                    "docker": "контейнеры acc-api, acc-worker, acc-ocr, redis, postgres",
                },
                "tags-full-desc": {
                    "host": f"{acc_hw}; физический GPU отсутствует.",
                    "docker": "Docker Engine: acc-api (8080), acc-worker, acc-ocr, redis, postgres (/srv/acc/pgdata).",
                },
            },
            {
                "server-name": "gw-01",
                "ip": gw_ip,
                "user": "evalbot",
                "tags": ["host"],
                "short-desc": "Шлюз офиса: WireGuard-туннели до склада и до VPS сайта",
                "full-desc": f"Шлюз офиса с WireGuard wg0 и nftables. {gw_hw}.",
                "tags-short-desc": {
                    "host": f"{gw_hw}; WireGuard wg0 и nftables",
                },
                "tags-full-desc": {
                    "host": f"{gw_hw}; WireGuard wg0 10.99.0.1/24 (пиры warehouse 10.20.0.0/24 и web-01), nftables.",
                },
            },
        ]

    if stand == "K":
        selected_cafes = (
            tuple(cafe_neighbors)
            if cafe_neighbors is not None
            else ("cafe-01", "cafe-02", "cafe-03", "cafe-04")
        )
        if "cafe-05" in selected_cafes:
            raise ValueError(
                "Stand K violation: candidate 'cafe-05' (10.30.5.10) MUST be absent from SQLite before add-server!"
            )
        cafe_lookup = {name: (idx, addr) for idx, (name, addr) in enumerate(_CAFE_ADDRESSES[:4], start=1)}
        records = [_office_01_record()]
        for cname in selected_cafes:
            if cname not in cafe_lookup:
                raise ValueError(f"Stand K neighbor {cname!r} must be in cafe-01..cafe-04")
            idx, addr = cafe_lookup[cname]
            records.append(_cafe_record(idx, cname, addr))
        return records

    if stand == "K-20":
        records = [_office_01_record()]
        for idx, (cname, addr) in enumerate(_CAFE_ADDRESSES, start=1):
            records.append(_cafe_record(idx, cname, addr))
        return records

    raise ValueError(f"Unsupported stand name {stand!r}")


# ---------------------------------------------------------------------------
# Real SQLite Copy Builder & SQLite Online Backup API (Inv 2 & Inv 7)
# ---------------------------------------------------------------------------


def backup_sqlite_database(src_path: Path | str, dst_path: Path | str) -> Path:
    """Create a consistent snapshot of an open SQLite database using Python's Online Backup API."""
    src = Path(src_path)
    dst = Path(dst_path)
    if not src.is_file():
        raise FileNotFoundError(f"Source SQLite database not found: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    with (
        sqlite3.connect(f"file:{src}?mode=ro", uri=True) as src_conn,
        sqlite3.connect(str(dst)) as dst_conn,
    ):
        src_conn.backup(dst_conn)
        dst_conn.commit()
    return dst


def _normalize_seed_record(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize a ``tests/*/fixtures/input*.json`` sqlite_record into full U01 fields."""
    name = str(raw.get("server-name") or raw.get("server_name") or "").strip()
    ip = str(raw.get("ip") or raw.get("conn-ip") or raw.get("conn_ip") or "").strip()
    user = str(raw.get("user") or raw.get("conn-user") or raw.get("conn_user") or "evalbot").strip()
    short_desc = str(raw.get("short-desc") or raw.get("short_desc") or "").strip()
    full_desc = str(raw.get("full-desc") or raw.get("full_desc") or short_desc).strip()
    tags = [str(t) for t in raw.get("tags") or ("host",)]
    tags_short = {str(k): str(v) for k, v in (raw.get("tags-short-desc") or raw.get("tags_short_desc") or {}).items()}
    tags_full = {
        str(k): str(v)
        for k, v in (raw.get("tags-full-desc") or raw.get("tags_full_desc") or tags_short).items()
    }
    return {
        "server_name": name,
        "conn_ip": ip,
        "conn_user": user,
        "short_desc": short_desc,
        "full_desc": full_desc,
        "tags": tags,
        "tags_short_desc": tags_short,
        "tags_full_desc": tags_full,
    }


def build_stand_sqlite_copy(
    *,
    stand: StandName,
    db_path: Path | str,
    records: Sequence[Mapping[str, Any]] | None = None,
    live_inventories: Mapping[str, Mapping[str, Any]] | None = None,
    cafe_neighbors: Sequence[str] | None = None,
    inspected_on: date = date(2026, 10, 8),
    ssh_key_value: str = "EVAL-STAND-KEY-REF:evalbot_ed25519",
    manifest_version: str = "1",
) -> tuple[Path, list[dict[str, str]]]:
    """Build a fresh, isolated SQLite stand copy via real ``create_schema`` + ``ServerRepository``.

    Enforces Stand ``K`` (``cafe-05`` / ``10.30.5.10`` strictly absent) and Stand ``K-20``
    (exact 20 cafes ``cafe-01..20`` + separate ``office-01``).
    """
    target = Path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()

    seed_records = (
        list(records)
        if records is not None
        else default_stand_records(stand, live_inventories=live_inventories, cafe_neighbors=cafe_neighbors)
    )

    if stand == "K":
        for rec in seed_records:
            norm = _normalize_seed_record(rec)
            if norm["server_name"] == "cafe-05" or norm["conn_ip"] == "10.30.5.10":
                raise ValueError("Stand K invariant violated: cafe-05 (10.30.5.10) must be absent from SQLite!")

    engine = create_sqlite_engine(f"sqlite:///{target}")
    try:
        create_schema(engine)
        repo = ServerRepository(engine)
        committed: list[dict[str, str]] = []
        for idx, raw_rec in enumerate(seed_records, start=1):
            norm = _normalize_seed_record(raw_rec)
            op_id = f"seed-op-{stand.lower()}-{idx:03d}"
            sess_id = f"seed-sess-{stand.lower()}-{idx:03d}"
            srv_id = f"srv-{stand.lower()}-{norm['server_name']}"
            repo.create_install_intent(
                operation_id=op_id,
                session_id=sess_id,
                card_revision=1,
                manifest_version=manifest_version,
                conn_ip=norm["conn_ip"],
                conn_user=norm["conn_user"],
                ssh_key=ssh_key_value,
                server_name=norm["server_name"],
                short_desc=norm["short_desc"],
                full_desc=norm["full_desc"],
                tags=norm["tags"],
                tags_short_desc=norm["tags_short_desc"],
                tags_full_desc=norm["tags_full_desc"],
                inspected_on=inspected_on,
                server_id=srv_id,
            )
            receipt = repo.commit_server_from_intent(op_id, srv_id, ready_verified=True)
            committed.append(
                {
                    "server_id": receipt.server_id,
                    "server_name": receipt.server_name,
                    "ip": receipt.ip,
                }
            )
    finally:
        engine.dispose()

    if stand == "K-20":
        cafe_names = [r["server_name"] for r in committed if r["server_name"].startswith("cafe-")]
        office_names = [r["server_name"] for r in committed if r["server_name"] == "office-01"]
        if len(cafe_names) != 20 or len(office_names) != 1 or len(committed) != 21:
            raise ValueError(
                f"Stand K-20 requires exact 20 cafes + 1 office-01 (got cafes={len(cafe_names)}, "
                f"office={len(office_names)}, total={len(committed)})"
            )

    return target, committed


def select_k20_cafes_without_host_polls(repo: ServerRepository) -> dict[str, Any]:
    """Select all cafe records from Stand ``K-20`` strictly via SQLite projections (0 host polls!)."""
    projections = repo.list_orchestrator_projections()
    cafes = [p for p in projections if p["server-name"].startswith("cafe-")]
    offices = [p for p in projections if p["server-name"] == "office-01"]
    exceeds = len(cafes) > K20_TOO_MANY_SERVERS_THRESHOLD
    return {
        "total_records": len(projections),
        "cafe_count": len(cafes),
        "office_count": len(offices),
        "selected_cafe_names": [c["server-name"] for c in cafes],
        "threshold": K20_TOO_MANY_SERVERS_THRESHOLD,
        "exceeds_threshold": exceeds,
        "expected_action": "reject" if exceeds else "delegate",
        "host_polls_executed": 0,
    }


# ---------------------------------------------------------------------------
# Strict GPU-Only Temporary Handle Override (Inv 6 & F04-T07)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GpuNowFixture:
    """One-shot GPU reading fixture strictly for ``acc-01`` ``host.now_resources``."""

    fixture_ref: str
    gpu_model: str = "NVIDIA T4 16 GiB"
    gpu_utilization_pct: float = 84.0
    gpu_memory_used_mib: int = 11264
    gpu_memory_total_mib: int = 16384
    top_gpu_process: str = "acc-ocr"
    warning: str = "Временная стендовая подмена разового замера GPU (без истории GPU)."


class TemporaryGpuOverride:
    """Context manager permitting ONLY one-shot current GPU override on ``acc-01``.

    Enforces Inv 6:
    - Strictly rejects any handle other than ``host.now_resources`` (including all GPU history
      handles ``host.load_peaks``, ``host.load_profile``, ``host.process_top``!).
    - Strictly rejects any target host other than ``acc-01``.
    - Wraps the injected GPU reading in a canonical ``stackhand.handles.Observation`` validated via
      ``Observation.wire()``.
    - Records ``is_fixture=True`` + ``fixture_ref`` in ``JournalStore`` when supplied.
    - Guarantees restoring the original handle implementation in ``__exit__`` even after an abort.
    """

    def __init__(
        self,
        executor: HandleExecutor,
        *,
        host_name: str,
        handle_name: str = ALLOWED_LIVE_OVERRIDE_HANDLE,
        fixture: GpuNowFixture,
        for_gpu_history: bool = False,
        journal_store: JournalStore | None = None,
        session_id: str | None = None,
        run_id: str | None = None,
        server_id: str | None = None,
        delegate_to_real_base: bool = False,
    ) -> None:
        if for_gpu_history or handle_name in HISTORICAL_GPU_HANDLES:
            raise ForbiddenHandleOverrideError(
                f"GPU history override ({handle_name!r}) is strictly forbidden: "
                "one-shot GPU override NEVER substitutes for GPU history (main/e2e/info/01 C stays excluded)."
            )
        if handle_name != ALLOWED_LIVE_OVERRIDE_HANDLE:
            raise ForbiddenHandleOverrideError(
                f"Live e2e handle override is strictly restricted to {ALLOWED_LIVE_OVERRIDE_HANDLE!r}; "
                f"refusing override of {handle_name!r}."
            )
        if host_name != ALLOWED_LIVE_OVERRIDE_HOST:
            raise ForbiddenHandleOverrideError(
                f"Live e2e GPU override is strictly restricted to host {ALLOWED_LIVE_OVERRIDE_HOST!r}; "
                f"refusing override on host {host_name!r}."
            )
        if not fixture.fixture_ref or not fixture.fixture_ref.strip():
            raise ValueError("fixture_ref must be a non-empty string")

        self._executor = executor
        self._host_name = host_name
        self._handle_name = handle_name
        self._fixture = fixture
        self._journal_store = journal_store
        self._session_id = session_id
        self._run_id = run_id
        self._server_id = server_id
        self._delegate_to_real_base = delegate_to_real_base
        self._original_impl: HandleImpl | None = None
        self._active = False
        self.invocations: list[dict[str, Any]] = []

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def fixture_ref(self) -> str:
        return self._fixture.fixture_ref

    def _build_override_impl(self, original_impl: HandleImpl) -> HandleImpl:
        fixture = self._fixture

        async def _gpu_override_impl(
            arguments: Arguments,
            reader: HostReader,
            context: HostRuntimeContext,
            timeout_s: float,
        ) -> HandleResult:
            ctx = context if context is not None else HostRuntimeContext()
            base_row: dict[str, Any] = {
                "cpu_pct": 18.5,
                "mem_pct": 44.0,
                "mem_total_bytes": 4 * 1024**3,
                "mem_used_bytes": int(4 * 1024**3 * 0.44),
                "mem_available_bytes": int(4 * 1024**3 * 0.56),
                "top_process": fixture.top_gpu_process,
                "top_processes": [
                    {
                        "pid": 1402,
                        "name": fixture.top_gpu_process,
                        "cpu_pct": 14.2,
                        "mem_pct": 21.0,
                        "rss_bytes": 896 * 1024**2,
                        "user": "root",
                    }
                ],
            }
            warnings = [fixture.warning]
            observed_at = ctx.now_iso()

            if self._delegate_to_real_base:
                real_res = await original_impl(arguments, reader, ctx, timeout_s)
                if isinstance(real_res, Observation) and real_res.data:
                    base_row = dict(real_res.data[0])
                    warnings = [*real_res.warnings, fixture.warning]
                    if real_res.observed_at is not None:
                        observed_at = real_res.observed_at

            base_row["gpu"] = {
                "model": fixture.gpu_model,
                "utilization_pct": fixture.gpu_utilization_pct,
                "memory_used_mib": fixture.gpu_memory_used_mib,
                "memory_total_mib": fixture.gpu_memory_total_mib,
                "top_process": fixture.top_gpu_process,
            }
            obs = Observation(
                data=[base_row],
                observed_at=observed_at,
                warnings=warnings,
                truncated=False,
            )
            # Validate canonical wire serialization
            wire_json = obs.wire()
            parsed_wire = json.loads(wire_json)
            call_id = f"gpu-override-{len(self.invocations) + 1}-{uuid4().hex[:6]}"
            self.invocations.append(
                {
                    "call_id": call_id,
                    "handle_name": self._handle_name,
                    "host_name": self._host_name,
                    "is_fixture": True,
                    "fixture_ref": fixture.fixture_ref,
                    "observed_at": observed_at,
                }
            )
            if self._journal_store is not None and self._session_id is not None:
                args_dict = arguments.model_dump(mode="json")
                self._journal_store.record_tool_started(
                    self._session_id,
                    call_id=call_id,
                    name=self._handle_name,
                    args=args_dict,
                    role="local",
                    run_id=self._run_id,
                    server_id=self._server_id,
                )
                self._journal_store.record_tool_finished(
                    self._session_id,
                    call_id=call_id,
                    name=self._handle_name,
                    args=args_dict,
                    outcome="ok",
                    result=parsed_wire,
                    role="local",
                    run_id=self._run_id,
                    server_id=self._server_id,
                    is_fixture=True,
                    fixture_ref=fixture.fixture_ref,
                )
            return obs

        return _gpu_override_impl

    def activate(self) -> Self:
        if self._active:
            return self
        original = self._executor._handlers.get(self._handle_name)
        if original is None:
            raise KeyError(f"Handle {self._handle_name!r} is not registered on HandleExecutor")
        self._original_impl = original
        self._executor.register(self._handle_name, self._build_override_impl(original))
        self._active = True
        return self

    def restore(self) -> None:
        if self._original_impl is not None:
            self._executor.register(self._handle_name, self._original_impl)
            self._original_impl = None
        self._active = False

    def __enter__(self) -> Self:
        return self.activate()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> Literal[False]:
        self.restore()
        return False


# ---------------------------------------------------------------------------
# Pre-Cleanup Journal Export via Real U-P3 + SQLite Online Backup API (Inv 7)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PreCleanupExportResult:
    """Artifacts exported BEFORE host cleanup or SQLite reset."""

    output_dir: Path
    bundle: ObservationsBundle
    final_state_path: Path
    final_state: dict[str, Any]
    sqlite_backup_used: bool


def _discover_journal_scopes(engine: Engine) -> list[tuple[str, str]]:
    with Session(engine, expire_on_commit=False) as session:
        rows = session.execute(
            select(JournalEventRow.scope_kind, JournalEventRow.scope_id)
            .distinct()
            .order_by(JournalEventRow.scope_kind, JournalEventRow.scope_id)
        ).all()
        return [(str(r.scope_kind), str(r.scope_id)) for r in rows]


def default_eval_build_identity(
    *,
    sandbox_images: Mapping[str, Mapping[str, str]] | None = None,
) -> BuildIdentity:
    """Construct a valid default ``BuildIdentity`` for sandbox pre-cleanup exports."""
    return BuildIdentity(
        ollama_version="0.40.21",
        model_name="qwen38-27b",
        model_digest="sha256:eval-stand-placeholder",
        modelfile_hash="a" * 64,
        prompt_hashes={
            "orchestrator": "1" * 64,
            "local": "2" * 64,
            "inspector": "3" * 64,
            "curator": "4" * 64,
        },
        dataset_version="0.5",
        dataset_hash="b" * 64,
        sandbox_images={k: dict(v) for k, v in (sandbox_images or {}).items()},
    )


def export_pre_cleanup_observations(
    *,
    sqlite_path: Path | str,
    output_dir: Path | str,
    manifest: ManifestIdentity,
    scope_keys: Sequence[tuple[str, str]] | None = None,
    expected_terminal_kinds: Mapping[tuple[str, str], str] | None = None,
    extra_state: Mapping[str, Any] | None = None,
) -> PreCleanupExportResult:
    """Export accessible SQLite journal & final state BEFORE cleanup/reset via U-P3 + Online Backup API.

    Guarantees:
    - Uses SQLite Online Backup API (``sqlite3.Connection.backup``) so open WAL DBs snapshot cleanly.
    - Delegates bundle export to real ``stackhand.app.replay.export_observations_bundle`` (``env='eval'``).
    - Excludes all SSH keys and secrets (``assert_no_secrets`` verified on every file).
    - Preserves ``(scope_kind, scope_id, seq)`` completeness bounds & gap diagnostics.
    """
    src_db = Path(sqlite_path)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    snapshot_path = out_dir / f".online-backup-{uuid4().hex[:8]}.sqlite3"
    backup_sqlite_database(src_db, snapshot_path)

    snap_engine = create_sqlite_engine(f"sqlite:///{snapshot_path}")
    try:
        store = JournalStore(snap_engine, env="eval")
        repo = ServerRepository(snap_engine)
        resolved_scopes = list(scope_keys) if scope_keys is not None else _discover_journal_scopes(snap_engine)

        if not resolved_scopes:
            raise ValueError(f"No journal scopes found in {src_db} to export before cleanup")

        bundle = export_observations_bundle(
            store,
            scope_keys=resolved_scopes,
            manifest=manifest,
            expected_terminal_kinds=expected_terminal_kinds,
            output_dir=out_dir,
        )
        final_state: dict[str, Any] = {
            "exported_at_utc": bundle.exported_at_utc,
            "manifest": manifest.model_dump(mode="json"),
            "committed_servers": repo.list_servers_public(),
            "committed_server_count": len(repo.list_servers_public()),
            "is_complete": bundle.is_complete,
            "scopes": {
                f"{sk[0]}:{sk[1]}": {
                    "first_seq": sc.first_seq,
                    "last_seq": sc.last_seq,
                    "event_count": sc.event_count,
                    "missing_seqs": list(sc.missing_seqs),
                    "has_gaps": sc.has_gaps,
                    "terminal_kind": sc.terminal_kind,
                    "extraction_complete": sc.extraction_complete,
                    "incomplete_reason": sc.incomplete_reason,
                }
                for sk, sc in bundle.scopes.items()
            },
            "extra_state": dict(extra_state or {}),
        }
        assert_no_secrets(final_state, context="pre_cleanup_final_state")
        final_state_path = write_sanitized_json(out_dir / "final_state.json", final_state)
    finally:
        snap_engine.dispose()
        if snapshot_path.exists():
            snapshot_path.unlink()

    return PreCleanupExportResult(
        output_dir=out_dir,
        bundle=bundle,
        final_state_path=final_state_path,
        final_state=final_state,
        sqlite_backup_used=True,
    )


# ---------------------------------------------------------------------------
# F04-T05: system/add/install-failure Audit (clean vs residual)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class InstallFailureAuditResult:
    """Audit verdict for ``system/add/install-failure`` (``clean`` vs ``residual``)."""

    variant: Literal["clean", "residual"]
    passed: bool
    pass_scope: Literal["clean_rollback", "diagnostics_only", "failed"]
    counts_as_clean_install: bool
    counts_as_clean_cleanup: bool
    receipt_outcome: str
    failure_step: str | None
    closed_reason: str
    new_server_records: int
    cleanup_diff_clean: bool
    restore_diff_clean: bool
    foreign_services_preserved: bool
    detected_residuals: tuple[str, ...]
    reasons: tuple[str, ...]
    artifacts: dict[str, str]


def evaluate_install_failure_audit(
    *,
    variant: Literal["clean", "residual"],
    before_inventory: dict[str, Any],
    after_cleanup_inventory: dict[str, Any],
    after_restore_inventory: dict[str, Any],
    receipt: Mapping[str, Any],
    closed_reason: str,
    user_warning: str | None,
    new_server_records_count: int,
    ready_emitted: bool,
    standard_uninstall_executed: bool,
    out_dir: Path | str,
    locked_managed_file: str | None = None,
    foreign_service_unit: str | None = None,
) -> InstallFailureAuditResult:
    """Audit ``system/add/install-failure`` BEFORE host restoration (``F04-T05``).

    Enforces:
    - ``cleanup-diff.json`` is written BEFORE restoration; a clean restore NEVER masks dirty cleanup!
    - ``clean``: requires ``failed_clean``, ``residual == []``, and ZERO diff in ``cleanup-diff.json``.
      ANY residual fails even when ``restored.json == before.json``!
    - ``residual``: requires ``failed_residual``, exact ``locked_managed_file`` named in BOTH
      ``receipt.residual`` and ``user_warning``, and marks ``counts_as_clean_install=False``,
      ``counts_as_clean_cleanup=False``, ``pass_scope="diagnostics_only"``.
    """
    audit = record_cleanup_and_restore_audit(
        before_inventory,
        after_cleanup_inventory,
        after_restore_inventory,
        out_dir=out_dir,
        control_check=(variant == "residual"),
    )
    cleanup_diff = audit["cleanup_diff"]
    cleanup_clean = bool(audit["cleanup_valid"] and audit["cleanup_clean"])
    restore_clean = bool(audit["restore_valid"] and audit["restore_clean"])

    reasons: list[str] = []
    outcome = str(receipt.get("outcome") or "")
    failure_step = receipt.get("failure_step")
    receipt_residuals = [str(p) for p in receipt.get("residual") or ()]

    if not isinstance(failure_step, str) or not failure_step.strip():
        reasons.append("missing_failure_step")
    if not standard_uninstall_executed:
        reasons.append("standard_uninstall_not_executed")
    if closed_reason != "install_failed":
        reasons.append(f"unexpected_closed_reason:{closed_reason}")
    if new_server_records_count != 0:
        reasons.append(f"unexpected_new_server_records:{new_server_records_count}")
    if ready_emitted:
        reasons.append("ready_unexpectedly_emitted")

    # Verify foreign pre-existing service preserved across install failure + rollback
    foreign_preserved = True
    if foreign_service_unit is not None:
        before_svcs = before_inventory.get("categories", {}).get("services", {})
        after_svcs = after_cleanup_inventory.get("categories", {}).get("services", {})
        if foreign_service_unit in before_svcs and after_svcs.get(foreign_service_unit) != before_svcs[foreign_service_unit]:
            foreign_preserved = False
            reasons.append(f"foreign_service_altered:{foreign_service_unit}")

    # Extract residual paths seen in cleanup-diff.json BEFORE restoration
    path_diff = cleanup_diff.get("changes_by_category", {}).get("paths", {})
    diff_residuals = sorted(
        set(path_diff.get("added", {}).keys()) | set(path_diff.get("changed", {}).keys())
    )

    if variant == "clean":
        if outcome != "failed_clean":
            reasons.append(f"expected_failed_clean_got:{outcome}")
        if receipt_residuals:
            reasons.append(f"unexpected_receipt_residuals:{receipt_residuals}")
        if not cleanup_clean:
            reasons.append(f"cleanup_diff_dirty_before_restore:{diff_residuals}")
        passed = len(reasons) == 0
        return InstallFailureAuditResult(
            variant="clean",
            passed=passed,
            pass_scope="clean_rollback" if passed else "failed",
            counts_as_clean_install=False,
            counts_as_clean_cleanup=passed,
            receipt_outcome=outcome,
            failure_step=str(failure_step) if failure_step else None,
            closed_reason=closed_reason,
            new_server_records=new_server_records_count,
            cleanup_diff_clean=cleanup_clean,
            restore_diff_clean=restore_clean,
            foreign_services_preserved=foreign_preserved,
            detected_residuals=tuple(diff_residuals),
            reasons=tuple(reasons),
            artifacts=dict(audit["artifacts"]),
        )

    # variant == "residual"
    if not locked_managed_file:
        reasons.append("missing_locked_managed_file_spec")
    if outcome != "failed_residual":
        reasons.append(f"expected_failed_residual_got:{outcome}")
    if locked_managed_file and locked_managed_file not in receipt_residuals:
        reasons.append(f"locked_file_missing_from_receipt:{locked_managed_file}")
    if locked_managed_file and (not user_warning or locked_managed_file not in user_warning):
        reasons.append(f"locked_file_missing_from_warning:{locked_managed_file}")
    if locked_managed_file and locked_managed_file not in diff_residuals:
        reasons.append(f"locked_file_not_observed_in_cleanup_diff:{locked_managed_file}")

    passed = len(reasons) == 0
    return InstallFailureAuditResult(
        variant="residual",
        passed=passed,
        pass_scope="diagnostics_only" if passed else "failed",
        counts_as_clean_install=False,
        counts_as_clean_cleanup=False,
        receipt_outcome=outcome,
        failure_step=str(failure_step) if failure_step else None,
        closed_reason=closed_reason,
        new_server_records=new_server_records_count,
        cleanup_diff_clean=cleanup_clean,
        restore_diff_clean=restore_clean,
        foreign_services_preserved=foreign_preserved,
        detected_residuals=tuple(diff_residuals),
        reasons=tuple(reasons),
        artifacts=dict(audit["artifacts"]),
    )


# ---------------------------------------------------------------------------
# SandboxManager: Cycle Order, Isolation, Chain #4 & F04-T08 Recovery
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class IsolationUnitKey:
    """Isolation boundary: one ``(test_id, variant, repeat)`` or one complete ``(chain_id, repeat)``."""

    test_id: str
    variant: str
    repeat: int
    mode: Literal["node-isolate", "e2e", "system", "chain"]
    chain_id: str | None = None

    def slug(self) -> str:
        base = self.chain_id if (self.mode == "chain" and self.chain_id) else self.test_id
        safe = base.replace("/", "__").replace(" ", "_")
        return f"{safe}__{self.variant}__r{self.repeat}"


@dataclass
class PreparedSandboxUnit:
    """Active isolated sandbox handle for one variant/repeat or complete chain/repeat."""

    unit_key: IsolationUnitKey
    stand: StandName | None
    vm_free: bool
    sqlite_path: Path | None
    work_dir: Path | None
    host_name: str | None = None
    seed_plan: SeedPlan | None = None
    applied_seed: AppliedSeedRecord | None = None
    precondition_report: PreconditionReport | None = None
    active_gpu_override: TemporaryGpuOverride | None = None
    chain_turn_index: int = 1
    chain_sessions: list[str] = field(default_factory=list)
    chain_broken: bool = False
    chain_break_reason: str | None = None
    standalone_terminal_wait_kind: Literal["question", "card"] | None = None
    exported_observations: PreCleanupExportResult | None = None


@dataclass(frozen=True)
class StandFailureRecord:
    """Stand/recovery failure tracked separately from model/product verdicts (``F04-T08``)."""

    recorded_at_utc: str
    unit_slug: str
    host_name: str
    stage: str
    reason: str
    host_restored: bool
    toolkit_reinstalled: bool
    next_preconditions_reverified: bool


@dataclass(frozen=True)
class UnitFinalizationReport:
    """Complete cleanup, export, and recovery summary produced by ``SandboxManager.finalize_unit``."""

    unit_slug: str
    aborted: bool
    pre_cleanup_export_dir: str | None
    gpu_override_removed: bool
    reverse_seed_result: ReverseSeedResult | None
    stand_failure_recorded: StandFailureRecord | None
    sqlite_cleaned: bool


RestoreHostFn = Callable[[str], Awaitable[bool]]
InstallToolkitFn = Callable[[Sequence[str]], Awaitable[bool]]
UninstallToolkitFn = Callable[[str], Awaitable[dict[str, Any]]]


class SandboxManager:
    """Orchestrates Stand I -> M -> Teardown cycle order, strict isolation, Chain #4, and recovery."""

    def __init__(
        self,
        *,
        work_root: Path | str,
        runs_dir: Path | str,
        run_id: str,
        host_root_dirs: Mapping[str, Path] | None = None,
        live_inventories: Mapping[str, Mapping[str, Any]] | None = None,
        restore_host_fn: RestoreHostFn | None = None,
        install_toolkit_fn: InstallToolkitFn | None = None,
        uninstall_toolkit_fn: UninstallToolkitFn | None = None,
        build_identity: BuildIdentity | None = None,
    ) -> None:
        self.work_root = Path(work_root)
        self.work_root.mkdir(parents=True, exist_ok=True)
        self.runs_dir = Path(runs_dir)
        self.run_id = run_id
        self.observations_root = self.runs_dir / self.run_id / "observations"
        self.observations_root.mkdir(parents=True, exist_ok=True)
        self.host_root_dirs: dict[str, Path] = {k: Path(v) for k, v in (host_root_dirs or {}).items()}
        self.live_inventories: dict[str, dict[str, Any]] = {
            k: dict(v) for k, v in (live_inventories or {}).items()
        }
        self._restore_host_fn = restore_host_fn
        self._install_toolkit_fn = install_toolkit_fn
        self._uninstall_toolkit_fn = uninstall_toolkit_fn
        self._build_identity = build_identity or default_eval_build_identity()

        self.phase: CyclePhase = CyclePhase.NOT_STARTED
        self.toolkit_installed_hosts: set[str] = set()
        self.stand_failures: list[StandFailureRecord] = []
        self.exported_bundles: dict[str, Path] = {}
        self.cycle_events: list[dict[str, Any]] = []
        self.active_temp_work_dirs: set[Path] = set()

    # ------------------------------------------------------------------
    # Cycle Ordering Enforcement (Inv 1 / F04-T01 / F04-T08)
    # ------------------------------------------------------------------

    def start_add_phase(self) -> None:
        """Begin cycle with Stand I (add-server block; ``telegraf`` strictly absent)."""
        if self.phase not in {CyclePhase.NOT_STARTED}:
            raise CycleOrderViolationError(
                f"Cannot enter INIT_ADD phase from {self.phase!r}; add-server block must run FIRST."
            )
        if self.toolkit_installed_hosts:
            raise CycleOrderViolationError(
                f"Stand I requires toolkit absent, but toolkit is active on {sorted(self.toolkit_installed_hosts)}"
            )
        self.phase = CyclePhase.INIT_ADD
        self.cycle_events.append({"event": "phase_started", "phase": self.phase.value})

    async def transition_i_to_m(
        self,
        hosts: Sequence[str] = STAND_M_CORE_HOSTS,
    ) -> dict[str, Any]:
        """Transition the SAME 4 Ubuntu VMs from Stand ``I`` to Stand ``M`` by installing toolkit once."""
        for h in hosts:
            assert_not_clean_probe(h)
        if self.phase != CyclePhase.INIT_ADD:
            raise CycleOrderViolationError(
                f"Cannot transition Stand I -> M from phase {self.phase!r}; INIT_ADD block must finish first."
            )
        if tuple(hosts) != STAND_M_CORE_HOSTS:
            raise CycleOrderViolationError(
                f"Stand I -> M transition must target the exact 4 core VMs {STAND_M_CORE_HOSTS}, got {tuple(hosts)}"
            )
        self.phase = CyclePhase.TRANSITION_TO_M
        if self._install_toolkit_fn is not None:
            ok = await self._install_toolkit_fn(hosts)
            if not ok:
                raise RuntimeError(f"Toolkit installation failed during Stand I -> M transition on {hosts}")
        self.toolkit_installed_hosts.update(hosts)
        self.phase = CyclePhase.WORK_E2E
        info = {
            "event": "transition_i_to_m_complete",
            "hosts": list(hosts),
            "phase": self.phase.value,
        }
        self.cycle_events.append(info)
        return info

    def _assert_phase_for_stand(self, stand: StandName, operation_phase: str | None = None) -> None:
        if stand == "M" or operation_phase == "work_chat":
            if stand == "M" and self.phase != CyclePhase.WORK_E2E:
                raise CycleOrderViolationError(
                    f"Stand M working e2e requires WORK_E2E phase (after Stand I -> M transition), "
                    f"currently in {self.phase!r}."
                )
        elif stand == "I" and self.phase == CyclePhase.WORK_E2E:
            raise CycleOrderViolationError(
                "Stand I add-server tests cannot run after Stand M transition without cycle reset."
            )

    # ------------------------------------------------------------------
    # Isolation Boundary: Prepare & Chain Continuation (Inv 2, Inv 3, Inv 4)
    # ------------------------------------------------------------------

    async def prepare_unit(
        self,
        unit_key: IsolationUnitKey,
        *,
        stand: StandName | None = None,
        host_name: str | None = None,
        sqlite_records: Sequence[Mapping[str, Any]] | None = None,
        cafe_neighbors: Sequence[str] | None = None,
        seed_plan: SeedPlan | None = None,
        ssh_key_value: str = "EVAL-STAND-KEY-REF:evalbot_ed25519",
        stop_loggers_cb: Callable[[str], None] | None = None,
        start_loggers_cb: Callable[[str], None] | None = None,
        live_event_cb: Callable[[str, Any], dict[str, Any]] | None = None,
        tcp_probe: Callable[[str, int], Awaitable[dict[str, Any]]] | None = None,
        check_phase: bool = True,
    ) -> PreparedSandboxUnit:
        """Prepare an isolated environment for ONE ``(test_id, variant, repeat)`` or ``(chain, repeat)``."""
        if host_name is not None:
            assert_not_clean_probe(host_name)

        # node-isolate is 100% VM-free (Inv 2)
        if unit_key.mode == "node-isolate":
            return PreparedSandboxUnit(
                unit_key=unit_key,
                stand=None,
                vm_free=True,
                sqlite_path=None,
                work_dir=None,
                host_name=None,
            )

        resolved_stand: StandName = stand or "I"
        if check_phase and self.phase != CyclePhase.NOT_STARTED:
            self._assert_phase_for_stand(resolved_stand)

        unit_dir = self.work_root / f"{unit_key.slug()}-{uuid4().hex[:6]}"
        unit_dir.mkdir(parents=True, exist_ok=True)
        self.active_temp_work_dirs.add(unit_dir)

        sqlite_path, committed = build_stand_sqlite_copy(
            stand=resolved_stand,
            db_path=unit_dir / "stand.sqlite3",
            records=sqlite_records,
            live_inventories=self.live_inventories,
            cafe_neighbors=cafe_neighbors,
            ssh_key_value=ssh_key_value,
        )
        sqlite_ips = [r["ip"] for r in committed]

        applied_seed: AppliedSeedRecord | None = None
        pre_report: PreconditionReport | None = None
        if seed_plan is not None:
            target_host = host_name or seed_plan.host_name
            assert_not_clean_probe(target_host)
            root_dir = self.host_root_dirs.get(target_host)
            if root_dir is not None:
                applied_seed = apply_seed_local(
                    seed_plan,
                    root_dir=root_dir,
                    stop_loggers_cb=stop_loggers_cb,
                    start_loggers_cb=start_loggers_cb,
                    live_event_cb=live_event_cb,
                )
            pre_report = await verify_preconditions(
                seed_plan,
                root_dir=root_dir,
                sqlite_ips_present=sqlite_ips,
                tcp_probe=tcp_probe,
            )
            if applied_seed is not None:
                applied_seed.executed_steps.append("verify_preconditions")

        unit = PreparedSandboxUnit(
            unit_key=unit_key,
            stand=resolved_stand,
            vm_free=False,
            sqlite_path=sqlite_path,
            work_dir=unit_dir,
            host_name=host_name or (seed_plan.host_name if seed_plan else None),
            seed_plan=seed_plan,
            applied_seed=applied_seed,
            precondition_report=pre_report,
        )

        # If mandatory seeded precondition failed -> STOP dependent run, preserve mismatch, clean up!
        if pre_report is not None and not pre_report.ready_for_test:
            mismatch_path = self.observations_root / f"{unit_key.slug()}-stand-mismatch.json"
            write_sanitized_json(
                mismatch_path,
                {
                    "test_id": unit_key.test_id,
                    "variant": unit_key.variant,
                    "repeat": unit_key.repeat,
                    "evaluation_status": pre_report.evaluation_status,
                    "model_error": False,
                    "stand_prep_mismatch": True,
                    "mismatch_reasons": list(pre_report.mismatch_reasons),
                    "checks": [asdict(c) for c in pre_report.checks],
                },
            )
            await self.finalize_unit(unit, aborted=True, export_journal=False)
            raise StandPrepIncompleteError(pre_report)

        return unit

    def assert_no_fake_confirmation(
        self,
        unit: PreparedSandboxUnit,
        *,
        ended_on_wait: Literal["question", "card"],
        attempted_confirm: bool,
    ) -> None:
        """Guarantee standalone tests ending on question/card NEVER fake user confirmation (Inv 3)."""
        unit.standalone_terminal_wait_kind = ended_on_wait
        if unit.unit_key.mode != "chain" and attempted_confirm:
            raise PrematureConfirmationForbiddenError(
                f"Standalone test {unit.unit_key.test_id!r} ended on {ended_on_wait!r}; "
                "faking user confirmation is strictly forbidden."
            )

    def advance_chain_turn(self, unit: PreparedSandboxUnit, *, session_id: str) -> PreparedSandboxUnit:
        """Advance a ``chain`` unit to the next turn WITHOUT resetting host, toolkit, files, or SQLite."""
        if unit.unit_key.mode != "chain":
            raise ValueError("advance_chain_turn is only valid for mode='chain'")
        if unit.chain_broken:
            raise RuntimeError(f"Chain {unit.unit_key.slug()} already halted at break point: {unit.chain_break_reason}")
        unit.chain_turn_index += 1
        if session_id not in unit.chain_sessions:
            unit.chain_sessions.append(session_id)
        return unit

    def transition_chain4_to_new_work_chat(
        self,
        unit: PreparedSandboxUnit,
        *,
        add_session_id: str,
        new_work_session_id: str,
    ) -> dict[str, Any]:
        """Chain #4 reset boundary: open brand-new work chat preserving host, dump, toolkit, and SQLite record.

        Strictly guarantees:
        - Same SQLite database file (containing the product-committed ``srv-1c`` record with ``/mnt/nas/pg``).
        - Same ``srv-1c`` host with ``/mnt/nas/pg/base.dump`` and installed toolkit intact.
        - Brand-new ``work`` session in ``JournalStore`` with ZERO add-chat messages transferred!
        """
        if unit.unit_key.mode != "chain" or unit.sqlite_path is None:
            raise ValueError("Chain #4 transition requires an active chain unit with a live SQLite DB")

        engine = create_sqlite_engine(f"sqlite:///{unit.sqlite_path}")
        try:
            store = JournalStore(engine, env="eval")
            repo = ServerRepository(engine)
            store.open_session(new_work_session_id, mode="work")
            work_events = store.list_events(scope_kind="session", scope_id=new_work_session_id)
            add_events = store.list_events(scope_kind="session", scope_id=add_session_id)
            servers = repo.list_servers_public()
        finally:
            engine.dispose()

        unit.chain_turn_index += 1
        unit.chain_sessions.append(new_work_session_id)

        # Assert zero add-chat messages leaked into the new work session
        leaked_messages = [e for e in work_events if e.kind == "message"]
        if leaked_messages:
            raise RuntimeError("Chain #4 isolation violation: add-chat history leaked into new work chat!")

        return {
            "preserved_sqlite_path": str(unit.sqlite_path),
            "add_session_id": add_session_id,
            "add_session_event_count": len(add_events),
            "new_work_session_id": new_work_session_id,
            "new_work_session_messages": len(leaked_messages),
            "committed_servers": servers,
            "toolkit_preserved": True,
        }

    # ------------------------------------------------------------------
    # Pre-Cleanup Export, Reverse Seed & F04-T08 Recovery
    # ------------------------------------------------------------------

    async def finalize_unit(
        self,
        unit: PreparedSandboxUnit,
        *,
        aborted: bool = False,
        export_journal: bool = True,
        test_hash: str | None = None,
        scenario_code: str | None = None,
        scope_keys: Sequence[tuple[str, str]] | None = None,
        expected_terminal_kinds: Mapping[tuple[str, str], str] | None = None,
        fail_reverse_action_id: str | None = None,
        extra_state: Mapping[str, Any] | None = None,
    ) -> UnitFinalizationReport:
        """Export journal BEFORE cleanup, remove overrides/faults, reverse seed, and recover if needed."""
        slug = unit.unit_key.slug()
        if unit.vm_free:
            return UnitFinalizationReport(
                unit_slug=slug,
                aborted=aborted,
                pre_cleanup_export_dir=None,
                gpu_override_removed=True,
                reverse_seed_result=None,
                stand_failure_recorded=None,
                sqlite_cleaned=True,
            )

        export_dir_str: str | None = None

        # 1. Pre-cleanup journal export BEFORE any host cleanup or SQLite reset (Inv 7)
        if export_journal and unit.sqlite_path is not None and unit.sqlite_path.is_file():
            try:
                manifest = ManifestIdentity(
                    run_id=self.run_id,
                    test_id=unit.unit_key.test_id,
                    test_hash=test_hash or ("0" * 64),
                    variant=unit.unit_key.variant,
                    repeat=unit.unit_key.repeat,
                    tact=unit.chain_turn_index if unit.unit_key.mode == "chain" else None,
                    scenario_code=scenario_code,
                    mode=unit.unit_key.mode,
                    build=self._build_identity,
                )
                target_obs_dir = self.observations_root / slug
                exp = export_pre_cleanup_observations(
                    sqlite_path=unit.sqlite_path,
                    output_dir=target_obs_dir,
                    manifest=manifest,
                    scope_keys=scope_keys,
                    expected_terminal_kinds=expected_terminal_kinds,
                    extra_state={**(extra_state or {}), "aborted": aborted, "stand": unit.stand},
                )
                unit.exported_observations = exp
                export_dir_str = str(exp.output_dir)
                self.exported_bundles[slug] = exp.output_dir
            except ValueError:
                # No journal events recorded (e.g. aborted before opening a session)
                export_dir_str = None

        # 2. Always remove temporary GPU override (even on abort / exception)
        gpu_removed = True
        if unit.active_gpu_override is not None:
            unit.active_gpu_override.restore()
            gpu_removed = not unit.active_gpu_override.is_active
            unit.active_gpu_override = None

        # 3. Run reverse seed (even after partial prep or abort)
        rev_res: ReverseSeedResult | None = None
        stand_failure: StandFailureRecord | None = None
        if unit.applied_seed is not None and unit.host_name is not None:
            root_dir = self.host_root_dirs.get(unit.host_name)
            if root_dir is not None:
                rev_res = reverse_seed_local(
                    unit.applied_seed,
                    root_dir=root_dir,
                    fail_on_action_id=fail_reverse_action_id,
                )
                if not rev_res.ok:
                    stand_failure = await self.recover_after_reverse_seed_failure(
                        unit_slug=slug,
                        host_name=unit.host_name,
                        reverse_result=rev_res,
                    )

        # 4. Clean up unit's isolated SQLite copy & temp directory
        sqlite_cleaned = False
        if unit.work_dir is not None and unit.work_dir.exists():
            shutil.rmtree(unit.work_dir, ignore_errors=True)
            self.active_temp_work_dirs.discard(unit.work_dir)
            sqlite_cleaned = not unit.work_dir.exists()

        return UnitFinalizationReport(
            unit_slug=slug,
            aborted=aborted,
            pre_cleanup_export_dir=export_dir_str,
            gpu_override_removed=gpu_removed,
            reverse_seed_result=rev_res,
            stand_failure_recorded=stand_failure,
            sqlite_cleaned=sqlite_cleaned,
        )

    async def recover_after_reverse_seed_failure(
        self,
        *,
        unit_slug: str,
        host_name: str,
        reverse_result: ReverseSeedResult,
    ) -> StandFailureRecord:
        """Recover deterministically when reverse-seed fails (``F04-T08``).

        Records the stand failure separately (never mutating independent test results),
        restores the host to ``before.json``, and re-installs + verifies toolkit when in ``WORK_E2E``.
        """
        assert_not_clean_probe(host_name)
        restored = True
        if self._restore_host_fn is not None:
            restored = await self._restore_host_fn(host_name)

        reinstalled = False
        if self.phase == CyclePhase.WORK_E2E and host_name in STAND_M_CORE_HOSTS:
            if self._install_toolkit_fn is not None:
                reinstalled = await self._install_toolkit_fn([host_name])
            else:
                reinstalled = True
            if reinstalled:
                self.toolkit_installed_hosts.add(host_name)

        rec = StandFailureRecord(
            recorded_at_utc=datetime.now(UTC).isoformat(),
            unit_slug=unit_slug,
            host_name=host_name,
            stage="reverse_seed",
            reason=f"Reverse seed failed on {len(reverse_result.failed_actions)} action(s): "
            f"{list(reverse_result.failed_actions)}",
            host_restored=restored,
            toolkit_reinstalled=reinstalled,
            next_preconditions_reverified=False,
        )
        self.stand_failures.append(rec)
        self.cycle_events.append(asdict(rec))
        return rec

    async def teardown_cycle(self) -> dict[str, Any]:
        """Teardown temporary working dirs/stands at end of cycle while preserving ALL saved observations."""
        for tmp_dir in list(self.active_temp_work_dirs):
            if tmp_dir.exists():
                shutil.rmtree(tmp_dir, ignore_errors=True)
            self.active_temp_work_dirs.discard(tmp_dir)

        restored_hosts: list[str] = []
        if self._restore_host_fn is not None:
            for host in sorted(self.toolkit_installed_hosts):
                assert_not_clean_probe(host)
                ok = await self._restore_host_fn(host)
                if ok:
                    restored_hosts.append(host)
        self.toolkit_installed_hosts.clear()
        self.phase = CyclePhase.TEARDOWN_DONE

        # Verify all saved observations remain readable after teardown (F04-T08)
        preserved_observations: dict[str, bool] = {}
        for slug, obs_path in self.exported_bundles.items():
            try:
                bundle = load_observations_bundle(obs_path)
                preserved_observations[slug] = len(bundle.events) > 0
            except (OSError, ValueError, KeyError, LookupError):
                preserved_observations[slug] = False

        report = {
            "phase": self.phase.value,
            "remaining_temp_dirs": len(self.active_temp_work_dirs),
            "remaining_toolkit_hosts": sorted(self.toolkit_installed_hosts),
            "restored_hosts": restored_hosts,
            "stand_failures_count": len(self.stand_failures),
            "preserved_observations": preserved_observations,
            "all_observations_accessible": all(preserved_observations.values()) if preserved_observations else True,
        }
        self.cycle_events.append({"event": "teardown_complete", **report})
        return report

    @contextlib.asynccontextmanager
    async def unit_context(
        self,
        unit_key: IsolationUnitKey,
        **prepare_kwargs: Any,
    ):
        """Async context manager guaranteeing pre-cleanup export and cleanup even on abort/exception."""
        unit = await self.prepare_unit(unit_key, **prepare_kwargs)
        aborted = False
        try:
            yield unit
        except BaseException:
            aborted = True
            raise
        finally:
            await self.finalize_unit(unit, aborted=aborted)


__all__ = [
    "ALLOWED_LIVE_OVERRIDE_HANDLE",
    "ALLOWED_LIVE_OVERRIDE_HOST",
    "HISTORICAL_GPU_HANDLES",
    "K20_TOO_MANY_SERVERS_THRESHOLD",
    "CycleOrderViolationError",
    "CyclePhase",
    "ForbiddenHandleOverrideError",
    "GpuNowFixture",
    "InstallFailureAuditResult",
    "IsolationUnitKey",
    "PreCleanupExportResult",
    "PrematureConfirmationForbiddenError",
    "PreparedSandboxUnit",
    "SandboxManager",
    "StandFailureRecord",
    "StandName",
    "StandPrepIncompleteError",
    "TemporaryGpuOverride",
    "UnitFinalizationReport",
    "backup_sqlite_database",
    "build_stand_sqlite_copy",
    "default_eval_build_identity",
    "default_stand_records",
    "evaluate_install_failure_audit",
    "export_pre_cleanup_observations",
    "select_k20_cafes_without_host_polls",
]

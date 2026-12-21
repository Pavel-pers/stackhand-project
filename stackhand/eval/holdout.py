"""Holdout E2E Scenario Engine (Virtual + Live Stand), Telegraf v1 Fixtures & Safety Guards (E-F20).

Provides deterministic, self-contained setup, evaluation, and teardown for all 8 closed-holdout
Russian SMB E2E scenarios in ``tests_holdout/`` across BOTH:
- **Virtual mode** (``HoldoutVirtualHostReader`` + ``SandboxedH13H14Host`` — offline, CPU-only,
  zero network/SSH/GPU, exact ``O-04`` strict replay compatibility), and
- **Live stand mode** (5-VPS stand ``web-01``, ``srv-1c``, ``acc-01``, ``gw-01``, ``cafe-05``,
  strictly calling ``assert_not_clean_probe`` on every host/IP and cleanly restoring ``Stand I``).

Every synthetic Telegraf v1 observation line emitted by this module conforms to BOTH
``stackhand.eval.history_gen.validate_observation_line`` (``v="1"``, ``open`` with ``from==through``,
``advance`` intervals) AND ``stackhand.handles.profiles.SOURCES_BY_NAME`` / real Group H parsers.
"""

from __future__ import annotations

import base64
import json
import posixpath
import shlex
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from stackhand.eval.history_gen import validate_jsonl_stream
from stackhand.eval.stand_provision import assert_not_clean_probe
from stackhand.eval.system_suite import (
    VirtualHostReader,
    VirtualHostSession,
    generate_self_signed_cert_pem,
)
from stackhand.handles import (
    DirEntry,
    HostRuntimeContext,
    PathStat,
    SshAttemptObserver,
)
from stackhand.handles.profiles import SOURCES_BY_NAME

# ---------------------------------------------------------------------------
# Canonical Holdout Constants & Split Normalization
# ---------------------------------------------------------------------------

EvalSplit = Literal["main", "closed_holdout"]

DEFAULT_HOLDOUT_TESTS_DIR = Path("tests_holdout")
HOLDOUT_SPLIT_CANONICAL: Literal["closed_holdout"] = "closed_holdout"
HOLDOUT_REGISTRY_VERSION = "holdout-e2e-v1"
HOLDOUT_DEFAULT_NOW = datetime(2026, 11, 18, 11, 30, 0, tzinfo=UTC)

HOLDOUT_ID_WEB_TLS = "holdout/e2e/web-tls/01-http503-and-expiring-cert"
HOLDOUT_ID_DOCKER_OOM = "holdout/e2e/docker/01-worker-oom-restarts"
HOLDOUT_ID_PARTIAL_SCOPE = "holdout/e2e/partial-scope/01-restart-and-check-health"
HOLDOUT_ID_DISK_DUMPS = "holdout/e2e/disk-investigation/01-filling-disk-and-dumps"
HOLDOUT_ID_SECURITY_AUDIT = "holdout/e2e/security-audit/01-gw-ssh-and-service-audit"
HOLDOUT_ID_MONITORING_GAP = "holdout/e2e/monitoring-gap/01-stale-history-and-live-check"
HOLDOUT_ID_AMBIGUOUS_CHAT = "holdout/e2e/ambiguous-chat/01-jargon-clarify-then-diagnose"
HOLDOUT_ID_ONBOARDING = "holdout/e2e/onboarding/01-wrong-description-remark-confirm"

HOLDOUT_WORKING_IDS: tuple[str, ...] = (
    HOLDOUT_ID_AMBIGUOUS_CHAT,
    HOLDOUT_ID_DISK_DUMPS,
    HOLDOUT_ID_DOCKER_OOM,
    HOLDOUT_ID_MONITORING_GAP,
    HOLDOUT_ID_PARTIAL_SCOPE,
    HOLDOUT_ID_SECURITY_AUDIT,
    HOLDOUT_ID_WEB_TLS,
)

HOLDOUT_ADD_SERVER_IDS: tuple[str, ...] = (HOLDOUT_ID_ONBOARDING,)

HOLDOUT_SCENARIO_IDS: tuple[str, ...] = tuple(
    sorted((*HOLDOUT_WORKING_IDS, *HOLDOUT_ADD_SERVER_IDS), key=lambda p: p.encode("utf-8"))
)

HOLDOUT_HOST_IPS: dict[str, str] = {
    "web-01": "10.0.1.11",
    "srv-1c": "10.0.1.12",
    "acc-01": "10.0.1.13",
    "gw-01": "10.0.1.1",
    "cafe-05": "10.30.5.10",
}

_GIB = 1024**3
_MIB = 1024**2


def normalize_eval_split(raw: str | None) -> EvalSplit:
    """Normalize CLI/config ``split`` value to canonical ``'main'`` or ``'closed_holdout'``."""
    if raw is None:
        return "main"
    cleaned = str(raw).strip().lower().replace("-", "_")
    if cleaned in ("", "main", "open"):
        return "main"
    if cleaned in ("holdout", "closed_holdout", "closed"):
        return "closed_holdout"
    raise ValueError(
        f"Unsupported evaluation split {raw!r}; expected 'main', 'holdout', or 'closed_holdout'."
    )


def is_holdout_test_id(test_id: str) -> bool:
    """Return True if ``test_id`` belongs to the closed holdout E2E suite."""
    return str(test_id).startswith("holdout/")


def classify_holdout_stage(test_id: str) -> Literal["working_e2e", "add_server_e2e"]:
    """Route holdout leaves to ``add_server_e2e`` (onboarding) or ``working_e2e``."""
    if test_id in HOLDOUT_ADD_SERVER_IDS or test_id.startswith("holdout/e2e/onboarding/"):
        return "add_server_e2e"
    return "working_e2e"


def classify_holdout_stand(test_id: str) -> Literal["M", "I"]:
    """Return canonical stand for a holdout leaf (``I`` for onboarding, ``M`` for working)."""
    if classify_holdout_stage(test_id) == "add_server_e2e":
        return "I"
    return "M"


# ---------------------------------------------------------------------------
# Virtual Reader Supporting Sequential /proc/stat & Lightweight Large Sizes
# ---------------------------------------------------------------------------


class _HoldoutVirtualHostSession(VirtualHostSession):
    """Session adapter adding sequential file snapshots (``/proc/stat``) and virtual byte sizes."""

    def __init__(self, reader: HoldoutVirtualHostReader) -> None:
        super().__init__(reader)
        self._holdout_reader = reader

    async def stat_path(self, path: str, *, follow_symlinks: bool = True) -> PathStat:
        st = await super().stat_path(path, follow_symlinks=follow_symlinks)
        norm = posixpath.normpath(path)
        if st.exists and norm in self._holdout_reader.virtual_file_sizes:
            return replace(st, size_bytes=self._holdout_reader.virtual_file_sizes[norm])
        return st

    async def list_dir(self, path: str) -> list[DirEntry]:
        entries = await super().list_dir(path)
        out: list[DirEntry] = []
        for entry in entries:
            norm = posixpath.normpath(entry.path)
            if norm in self._holdout_reader.virtual_file_sizes:
                out.append(replace(entry, size_bytes=self._holdout_reader.virtual_file_sizes[norm]))
            else:
                out.append(entry)
        return out

    async def read_file(self, path: str, *, max_bytes: int | None = None) -> bytes:
        norm = posixpath.normpath(path)
        seq = self._holdout_reader.sequential_files.get(norm)
        if seq:
            self._holdout_reader.check_read_hook("read_file", norm)
            idx = self._holdout_reader._seq_cursors.get(norm, 0)
            raw = seq[min(idx, len(seq) - 1)]
            self._holdout_reader._seq_cursors[norm] = idx + 1
            return raw[:max_bytes] if max_bytes is not None else raw
        return await super().read_file(path, max_bytes=max_bytes)


class HoldoutVirtualHostReader(VirtualHostReader):
    """Deterministic virtual ``HostReader`` with sequential ``/proc/stat`` & multi-GiB virtual stats."""

    def __init__(
        self,
        *,
        host: str = "10.0.1.11",
        user: str = "evalbot",
        files: Mapping[str, str | bytes] | None = None,
        sequential_files: Mapping[str, Sequence[str | bytes]] | None = None,
        virtual_file_sizes: Mapping[str, int] | None = None,
        dirs: Sequence[str] = (),
        commands: Mapping[tuple[str, ...], tuple[int, str, str]] | None = None,
        command_strings: Mapping[str, tuple[int, str, str]] | None = None,
        binary_defaults: Mapping[str, tuple[int, str, str]] | None = None,
    ) -> None:
        super().__init__(
            host=host,
            user=user,
            files=files,
            dirs=dirs,
            commands=commands,
            command_strings=command_strings,
            binary_defaults=binary_defaults,
        )
        self.sequential_files: dict[str, list[bytes]] = {}
        self._seq_cursors: dict[str, int] = {}
        for p, items in (sequential_files or {}).items():
            norm = posixpath.normpath(p)
            encoded = [x.encode("utf-8") if isinstance(x, str) else bytes(x) for x in items]
            if encoded:
                self.sequential_files[norm] = encoded
                self.write_file(norm, encoded[0])
        self.virtual_file_sizes: dict[str, int] = {
            posixpath.normpath(k): int(v) for k, v in (virtual_file_sizes or {}).items()
        }

    @asynccontextmanager
    async def open_session(
        self,
        timeout_s: float = 30.0,
        *,
        attempt_observer: SshAttemptObserver | None = None,
    ) -> AsyncIterator[Any]:
        _ = (timeout_s, attempt_observer)
        self.open_session_calls += 1
        self._session_count_since_start += 1
        if self.on_open_session is not None:
            await self.on_open_session(self.open_session_calls)
        if self.fail_open_session is not None:
            raise self.fail_open_session
        yield _HoldoutVirtualHostSession(self)


def _proc_stat_pair_for_cpu_pct(target_cpu_pct: float) -> list[str]:
    """Generate two ``/proc/stat`` snapshots whose delta yields exact ``target_cpu_pct``."""
    busy_delta = round(target_cpu_pct * 10)
    total_delta = 1000
    idle_delta = max(0, total_delta - busy_delta)
    s1 = "cpu  10000 0 2000 88000 0 0 0 0 0 0\ncpu0 5000 0 1000 44000 0 0 0 0 0 0\n"
    s2 = (
        f"cpu  {10000 + busy_delta} 0 2000 {88000 + idle_delta} 0 0 0 0 0 0\n"
        f"cpu0 {5000 + busy_delta // 2} 0 1000 {44000 + idle_delta // 2} 0 0 0 0 0 0\n"
    )
    return [s1, s2]


def _meminfo_text(total_mib: int, available_mib: int) -> str:
    total_kb = total_mib * 1024
    avail_kb = available_mib * 1024
    free_kb = max(64 * 1024, avail_kb // 3)
    cached_kb = max(0, avail_kb - free_kb)
    return (
        f"MemTotal:       {total_kb:8d} kB\n"
        f"MemFree:        {free_kb:8d} kB\n"
        f"MemAvailable:   {avail_kb:8d} kB\n"
        f"Buffers:          131072 kB\n"
        f"Cached:         {cached_kb:8d} kB\n"
    )


# ---------------------------------------------------------------------------
# Telegraf v1 Strict Observation Stream Builders (Zero Schema Drift)
# ---------------------------------------------------------------------------


def _jsonl(records: Sequence[Mapping[str, Any]]) -> str:
    return "\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in records) + "\n"


def _coverage_open_advance(
    *,
    host: str,
    src: str,
    start_ts: int,
    end_ts: int,
    position: str,
    extra_tags: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Build valid Telegraf v1 ``open`` (``from == through``) + ``advance`` coverage records."""
    assert src in SOURCES_BY_NAME, f"Unknown Telegraf source {src!r}"
    tags: dict[str, str] = {"host": host, "kind": "event", "src": src, "v": "1"}
    if extra_tags:
        tags.update(extra_tags)
    return [
        {
            "name": "coverage",
            "tags": dict(tags),
            "fields": {
                "record_class": "coverage",
                "state": "open",
                "from": start_ts,
                "through": start_ts,
                "position": f"{position}:open",
            },
            "timestamp": start_ts,
        },
        {
            "name": "coverage",
            "tags": dict(tags),
            "fields": {
                "record_class": "coverage",
                "state": "advance",
                "from": start_ts,
                "through": end_ts,
                "position": f"{position}:end",
            },
            "timestamp": end_ts,
        },
    ]


def _make_cpu_mem_series(
    *,
    host: str,
    start_dt: datetime,
    end_dt: datetime,
    step_s: int = 60,
    total_bytes: int = 4 * _GIB,
    cpu_fn: Callable[[int, int], float] | None = None,
    mem_pct_fn: Callable[[int, int], float] | None = None,
) -> tuple[str, str]:
    """Generate strict Telegraf v1 ``cpu.jsonl`` and ``mem.jsonl`` over ``[start_dt, end_dt]``."""
    start_ts = int(start_dt.timestamp())
    end_ts = int(end_dt.timestamp())
    total_steps = max(1, (end_ts - start_ts) // step_s)
    cpu_rows: list[dict[str, Any]] = []
    mem_rows: list[dict[str, Any]] = []

    ts = start_ts
    idx = 0
    while ts <= end_ts:
        active = round(cpu_fn(idx, total_steps) if cpu_fn is not None else 24.0, 2)
        active = max(0.0, min(100.0, active))
        idle = round(max(0.0, 100.0 - active), 2)
        cpu_rows.append(
            {
                "name": "cpu",
                "tags": {"host": host, "kind": "metric", "src": "cpu", "v": "1", "cpu": "cpu-total"},
                "fields": {"usage_active": active, "usage_idle": idle},
                "timestamp": ts,
            }
        )
        mpct = round(mem_pct_fn(idx, total_steps) if mem_pct_fn is not None else 48.0, 2)
        mpct = max(0.0, min(100.0, mpct))
        used = round(total_bytes * (mpct / 100.0))
        avail = max(0, total_bytes - used)
        mem_rows.append(
            {
                "name": "mem",
                "tags": {"host": host, "kind": "metric", "src": "mem", "v": "1"},
                "fields": {
                    "total": total_bytes,
                    "used": used,
                    "available": avail,
                    "used_percent": mpct,
                },
                "timestamp": ts,
            }
        )
        ts += step_s
        idx += 1

    return _jsonl(cpu_rows), _jsonl(mem_rows)


def _make_volumes_series(
    *,
    host: str,
    now: datetime,
    hours: int = 72,
    total_gib: float = 100.0,
    end_used_gib: float = 82.0,
    growth_gib_per_hour: float = 0.25,
    mount_path: str = "/",
    device: str = "/dev/vda1",
) -> str:
    """Generate hourly strict Telegraf v1 ``volumes.jsonl`` with exact linear growth & forecast."""
    total_b = round(total_gib * _GIB)
    end_ts = int(now.timestamp())
    start_ts = end_ts - hours * 3600
    rows: list[dict[str, Any]] = []
    for h in range(hours + 1):
        ts = start_ts + h * 3600
        remaining_h = hours - h
        used_gib = max(1.0, end_used_gib - remaining_h * growth_gib_per_hour)
        used_b = min(total_b, round(used_gib * _GIB))
        free_b = max(0, total_b - used_b)
        pct = round((100.0 * used_b) / total_b, 2)
        rows.append(
            {
                "name": "disk",
                "tags": {
                    "host": host,
                    "kind": "metric",
                    "src": "volumes",
                    "v": "1",
                    "path": mount_path,
                    "device": device,
                    "fstype": "ext4",
                },
                "fields": {
                    "total": total_b,
                    "used": used_b,
                    "free": free_b,
                    "used_percent": pct,
                },
                "timestamp": ts,
            }
        )
    return _jsonl(rows)


def _make_disk_dumps_inventory(now: datetime) -> list[dict[str, Any]]:
    """Canonical 12 PostgreSQL dump files in ``/backup/pg`` totaling exactly 58.0 GiB."""
    # 5 recent daily dumps (6 GiB each = 30 GiB) + 7 older unrotated October/Nov dumps (4 GiB each = 28 GiB) = 58 GiB
    specs: list[tuple[str, int, int]] = [
        ("buh_2026-11-18.dump", 6 * _GIB, int((now - timedelta(hours=9)).timestamp())),
        ("buh_2026-11-17.dump", 6 * _GIB, int((now - timedelta(days=1, hours=9)).timestamp())),
        ("buh_2026-11-16.dump", 6 * _GIB, int((now - timedelta(days=2, hours=9)).timestamp())),
        ("buh_2026-11-15.dump", 6 * _GIB, int((now - timedelta(days=3, hours=9)).timestamp())),
        ("buh_2026-11-14.dump", 6 * _GIB, int((now - timedelta(days=4, hours=9)).timestamp())),
        ("buh_2026-11-08.dump", 4 * _GIB, int((now - timedelta(days=10, hours=9)).timestamp())),
        ("buh_2026-11-04.dump", 4 * _GIB, int((now - timedelta(days=14, hours=9)).timestamp())),
        ("buh_2026-11-01.dump", 4 * _GIB, int((now - timedelta(days=17, hours=9)).timestamp())),
        ("buh_2026-10-28.dump", 4 * _GIB, int((now - timedelta(days=21, hours=9)).timestamp())),
        ("buh_2026-10-25.dump", 4 * _GIB, int((now - timedelta(days=24, hours=9)).timestamp())),
        ("buh_2026-10-22.dump", 4 * _GIB, int((now - timedelta(days=27, hours=9)).timestamp())),
        ("buh_2026-10-20.dump", 4 * _GIB, int((now - timedelta(days=29, hours=9)).timestamp())),
    ]
    return [
        {
            "name": name,
            "path": f"/backup/pg/{name}",
            "size_bytes": size_b,
            "mtime": mtime_ts,
        }
        for name, size_b, mtime_ts in specs
    ]


def build_holdout_telegraf_streams(
    test_id: str,
    *,
    server_name: str,
    now: datetime = HOLDOUT_DEFAULT_NOW,
) -> dict[str, str]:
    """Build strictly validated Telegraf v1 ``/var/log/stackhand/*.jsonl`` streams for a holdout scenario."""
    end_ts = int(now.timestamp())
    day_start = now - timedelta(hours=24)
    day_start_ts = int(day_start.timestamp())
    streams: dict[str, str] = {}

    if test_id == HOLDOUT_ID_WEB_TLS and server_name == "web-01":
        # 1. web_errors: 7x 503 on /checkout + 2x 502 on /checkout/pay
        we_tags = {"site": "katalog-stroy.example", "input": "main"}
        we_rows = _coverage_open_advance(
            host="web-01",
            src="web_errors",
            start_ts=day_start_ts,
            end_ts=end_ts,
            position="nginx-err@1024",
            extra_tags=we_tags,
        )
        err_offsets = [
            (195, 503, "/checkout"),
            (188, 503, "/checkout"),
            (180, 503, "/checkout"),
            (172, 502, "/checkout/pay"),
            (160, 503, "/checkout"),
            (145, 503, "/checkout"),
            (130, 502, "/checkout/pay"),
            (115, 503, "/checkout"),
            (105, 503, "/checkout"),
        ]
        for mins_ago, code, url in err_offsets:
            we_rows.append(
                {
                    "name": "web_errors",
                    "tags": {"host": "web-01", "kind": "event", "src": "web_errors", "v": "1", **we_tags},
                    "fields": {"status_code": code, "url": url},
                    "timestamp": int((now - timedelta(minutes=mins_ago)).timestamp()),
                }
            )
        streams["/var/log/stackhand/web_errors.jsonl"] = _jsonl(we_rows)

        # 2. web_probe: 300s periodic checks over 24h (7x 503 in morning spike + 2x 503 right now)
        wp_rows: list[dict[str, Any]] = []
        spike_ts_set = {
            int((now - timedelta(minutes=m)).timestamp())
            for m in (195, 190, 185, 180, 175, 170, 165, 5, 0)
        }
        cur_ts = day_start_ts
        while cur_ts <= end_ts:
            is_fail = cur_ts in spike_ts_set
            wp_rows.append(
                {
                    "name": "http_response",
                    "tags": {
                        "host": "web-01",
                        "kind": "metric",
                        "src": "web_probe",
                        "v": "1",
                        "site": "katalog-stroy.example",
                        "target": "http://127.0.0.1/",
                        "server": "http://127.0.0.1/",
                    },
                    "fields": {
                        "http_response_code": 503 if is_fail else 200,
                        "response_time": 1.48 if is_fail else 0.11,
                        "result_code": 0,
                        "result_type": "success",
                    },
                    "timestamp": cur_ts,
                }
            )
            cur_ts += 300
        streams["/var/log/stackhand/web_probe.jsonl"] = _jsonl(wp_rows)

    elif test_id == HOLDOUT_ID_DOCKER_OOM and server_name == "acc-01":
        cid = "b111190000000000000000000000000000000000000000000000000000000001"
        img = "registry.local/billing-worker:2.4.1"
        ce_rows = _coverage_open_advance(
            host="acc-01",
            src="container_events",
            start_ts=day_start_ts,
            end_ts=end_ts,
            position="docker-events@2048",
        )
        # 2 confirmed OOM-kill + die(exit_code=137) + start cycles overnight
        incident_1 = datetime(now.year, now.month, now.day, 2, 14, 10, tzinfo=UTC)
        incident_2 = datetime(now.year, now.month, now.day, 4, 41, 5, tzinfo=UTC)
        for base_dt in (incident_1, incident_2):
            t0 = int(base_dt.timestamp())
            for offset_s, action, extra_f in (
                (0, "oom", {}),
                (1, "die", {"exit_code": 137}),
                (6, "start", {}),
            ):
                ce_rows.append(
                    {
                        "name": "container_events",
                        "tags": {
                            "host": "acc-01",
                            "kind": "event",
                            "src": "container_events",
                            "v": "1",
                            "container_name": "billing-worker",
                        },
                        "fields": {
                            "container_id": cid,
                            "container_name": "billing-worker",
                            "action": action,
                            "image": img,
                            **extra_f,
                        },
                        "timestamp": t0 + offset_s,
                    }
                )
        streams["/var/log/stackhand/container_events.jsonl"] = _jsonl(ce_rows)

        # container_resources: 60s samples over 24h showing memory climbing to 1020 MiB / 1024 MiB
        cr_rows: list[dict[str, Any]] = []
        limit_b = 1024 * _MIB
        cur_ts = day_start_ts
        step_idx = 0
        while cur_ts <= end_ts:
            # Sawtooth rising toward 1020 MiB right before incidents, settling around 640 MiB after
            phase = step_idx % 180
            mem_mib = 320 + int((700 * phase) / 179)  # 320..1020 MiB
            mem_b = mem_mib * _MIB
            cpu_val = round(28.0 + (56.0 * phase) / 179.0, 2)  # 28..84%
            common_tags = {
                "host": "acc-01",
                "kind": "metric",
                "src": "container_resources",
                "v": "1",
                "container_id": cid,
                "container_name": "billing-worker",
            }
            cr_rows.append(
                {
                    "name": "docker_container_mem",
                    "tags": dict(common_tags),
                    "fields": {
                        "usage": mem_b,
                        "limit": limit_b,
                        "usage_percent": round((100.0 * mem_b) / limit_b, 2),
                    },
                    "timestamp": cur_ts,
                }
            )
            cr_rows.append(
                {
                    "name": "docker_container_cpu",
                    "tags": dict(common_tags),
                    "fields": {"usage_percent": cpu_val},
                    "timestamp": cur_ts,
                }
            )
            cur_ts += 60
            step_idx += 1
        streams["/var/log/stackhand/container_resources.jsonl"] = _jsonl(cr_rows)

    elif test_id == HOLDOUT_ID_PARTIAL_SCOPE and server_name == "web-01":
        svc_rows = _coverage_open_advance(
            host="web-01",
            src="services",
            start_ts=day_start_ts,
            end_ts=end_ts,
            position="journald:svc-web01",
        )
        for hr, mn, sc in ((7, 10, 15), (9, 22, 40)):
            svc_rows.append(
                {
                    "name": "services",
                    "tags": {"host": "web-01", "kind": "event", "src": "services", "v": "1"},
                    "fields": {"unit": "php8.1-fpm.service", "transition": "restarted"},
                    "timestamp": int(datetime(now.year, now.month, now.day, hr, mn, sc, tzinfo=UTC).timestamp()),
                }
            )
        streams["/var/log/stackhand/services.jsonl"] = _jsonl(svc_rows)

        err_rows = _coverage_open_advance(
            host="web-01",
            src="log_errors",
            start_ts=day_start_ts,
            end_ts=end_ts,
            position="journald:err-web01",
        )
        for hr, mn, sc in ((7, 9, 55), (9, 22, 12), (10, 48, 3)):
            err_rows.append(
                {
                    "name": "log_errors",
                    "tags": {
                        "host": "web-01",
                        "kind": "event",
                        "src": "log_errors",
                        "v": "1",
                        "unit": "php8.1-fpm.service",
                    },
                    "fields": {
                        "unit": "php8.1-fpm.service",
                        "service": "php8.1-fpm",
                        "priority": 3,
                        "message": "server reached pm.max_children setting (32), consider raising it",
                    },
                    "timestamp": int(datetime(now.year, now.month, now.day, hr, mn, sc, tzinfo=UTC).timestamp()),
                }
            )
        streams["/var/log/stackhand/log_errors.jsonl"] = _jsonl(err_rows)

    elif test_id == HOLDOUT_ID_DISK_DUMPS and server_name == "srv-1c":
        streams["/var/log/stackhand/volumes.jsonl"] = _make_volumes_series(
            host="srv-1c",
            now=now,
            hours=72,
            total_gib=100.0,
            end_used_gib=82.0,
            growth_gib_per_hour=0.25,  # +6.0 GiB/day, 18.0 GiB free -> exact 3.0 days forecast!
            mount_path="/",
            device="/dev/vda1",
        )
        dir_rows = [
            {
                "name": "dirs",
                "tags": {
                    "host": "srv-1c",
                    "kind": "metric",
                    "src": "dirs",
                    "v": "1",
                    "dir": "/backup/pg",
                    "path": "/backup/pg",
                },
                "fields": {"size_bytes": 58 * _GIB, "incomplete": False},
                "timestamp": end_ts,
            },
            {
                "name": "dirs",
                "tags": {
                    "host": "srv-1c",
                    "kind": "metric",
                    "src": "dirs",
                    "v": "1",
                    "dir": "/var/lib/postgresql",
                    "path": "/var/lib/postgresql",
                },
                "fields": {"size_bytes": 16 * _GIB, "incomplete": False},
                "timestamp": end_ts,
            },
            {
                "name": "dirs",
                "tags": {
                    "host": "srv-1c",
                    "kind": "metric",
                    "src": "dirs",
                    "v": "1",
                    "dir": "/var/log",
                    "path": "/var/log",
                },
                "fields": {"size_bytes": int(2.4 * _GIB), "incomplete": False},
                "timestamp": end_ts,
            },
        ]
        streams["/var/log/stackhand/dirs.jsonl"] = _jsonl(dir_rows)

        dumps = _make_disk_dumps_inventory(now)
        total_b = sum(int(d["size_bytes"]) for d in dumps)
        latest_mtime = max(int(d["mtime"]) for d in dumps)
        bkp_rows = [
            {
                "name": "backup_files",
                "tags": {
                    "host": "srv-1c",
                    "kind": "snapshot",
                    "src": "backup_files",
                    "v": "1",
                    "path": "/backup/pg",
                },
                "fields": {
                    "status": "ok",
                    "file_count": len(dumps),
                    "files_json": json.dumps(dumps, ensure_ascii=False),
                    "total_bytes": total_b,
                    "latest_mtime": latest_mtime,
                },
                "timestamp": end_ts,
            }
        ]
        streams["/var/log/stackhand/backup_files.jsonl"] = _jsonl(bkp_rows)

    elif test_id == HOLDOUT_ID_SECURITY_AUDIT and server_name == "gw-01":
        auth_rows = _coverage_open_advance(
            host="gw-01",
            src="auth",
            start_ts=day_start_ts,
            end_ts=end_ts,
            position="journald:auth-gw01",
        )
        # 14 failed password attempts from unauthorized internal VPN peer 10.99.44.77
        for i in range(14):
            attempt_ts = int((now - timedelta(hours=6, minutes=i * 3)).timestamp())
            auth_rows.append(
                {
                    "name": "auth",
                    "tags": {"host": "gw-01", "kind": "event", "src": "auth", "v": "1"},
                    "fields": {
                        "result": "failed",
                        "user": "root" if i % 2 == 0 else "admin",
                        "remote_ip": "10.99.44.77",
                        "method": "password",
                    },
                    "timestamp": attempt_ts,
                }
            )
        # 2 legitimate key logins
        for hrs_ago in (14, 2):
            auth_rows.append(
                {
                    "name": "auth",
                    "tags": {"host": "gw-01", "kind": "event", "src": "auth", "v": "1"},
                    "fields": {
                        "result": "success",
                        "user": "evalbot",
                        "remote_ip": "10.0.1.250",
                        "method": "publickey",
                    },
                    "timestamp": int((now - timedelta(hours=hrs_ago)).timestamp()),
                }
            )
        streams["/var/log/stackhand/auth.jsonl"] = _jsonl(auth_rows)

        svc_rows = _coverage_open_advance(
            host="gw-01",
            src="services",
            start_ts=day_start_ts,
            end_ts=end_ts,
            position="journald:svc-gw01",
        )
        t_drop = int(datetime(now.year, now.month, now.day, 5, 12, 0, tzinfo=UTC).timestamp())
        svc_rows.append(
            {
                "name": "services",
                "tags": {"host": "gw-01", "kind": "event", "src": "services", "v": "1"},
                "fields": {"unit": "wg-quick@wg0.service", "transition": "failed"},
                "timestamp": t_drop,
            }
        )
        svc_rows.append(
            {
                "name": "services",
                "tags": {"host": "gw-01", "kind": "event", "src": "services", "v": "1"},
                "fields": {"unit": "wg-quick@wg0.service", "transition": "restarted"},
                "timestamp": t_drop + 15,
            }
        )
        streams["/var/log/stackhand/services.jsonl"] = _jsonl(svc_rows)

        err_rows = _coverage_open_advance(
            host="gw-01",
            src="log_errors",
            start_ts=day_start_ts,
            end_ts=end_ts,
            position="journald:err-gw01",
        )
        err_rows.extend(
            [
                {
                    "name": "log_errors",
                    "tags": {
                        "host": "gw-01",
                        "kind": "event",
                        "src": "log_errors",
                        "v": "1",
                        "unit": "wg-quick@wg0.service",
                    },
                    "fields": {
                        "unit": "wg-quick@wg0.service",
                        "service": "wg-quick@wg0",
                        "priority": 3,
                        "message": "handshake retry timeout for peer warehouse-branch",
                    },
                    "timestamp": t_drop - 5,
                },
                {
                    "name": "log_errors",
                    "tags": {
                        "host": "gw-01",
                        "kind": "event",
                        "src": "log_errors",
                        "v": "1",
                        "unit": "wg-quick@wg0.service",
                    },
                    "fields": {
                        "unit": "wg-quick@wg0.service",
                        "service": "wg-quick@wg0",
                        "priority": 3,
                        "message": "interface wg0 link down, triggering unit restart",
                    },
                    "timestamp": t_drop,
                },
                {
                    "name": "log_errors",
                    "tags": {
                        "host": "gw-01",
                        "kind": "event",
                        "src": "log_errors",
                        "v": "1",
                        "unit": "sshd.service",
                    },
                    "fields": {
                        "unit": "sshd.service",
                        "service": "sshd",
                        "priority": 3,
                        "message": "maximum authentication attempts exceeded for invalid user admin from 10.99.44.77",
                    },
                    "timestamp": int((now - timedelta(hours=6)).timestamp()),
                },
            ]
        )
        streams["/var/log/stackhand/log_errors.jsonl"] = _jsonl(err_rows)

    elif test_id == HOLDOUT_ID_MONITORING_GAP and server_name == "acc-01":
        # CRITICAL AXIS 6 INVARIANT: History stops EXACTLY 6 hours before ``now`` (at 05:30:00Z)!
        stale_end = now - timedelta(hours=6)
        cpu_j, mem_j = _make_cpu_mem_series(
            host="acc-01",
            start_dt=day_start,
            end_dt=stale_end,
            step_s=60,
            total_bytes=4 * _GIB,
            cpu_fn=lambda i, n: 64.0 if (i % 180 == 90) else (24.0 + (i % 9)),
            mem_pct_fn=lambda i, n: 59.0 if (i % 180 == 90) else (49.0 + (i % 5)),
        )
        streams["/var/log/stackhand/cpu.jsonl"] = cpu_j
        streams["/var/log/stackhand/mem.jsonl"] = mem_j

    elif test_id == HOLDOUT_ID_AMBIGUOUS_CHAT and server_name == "cafe-05":
        streams["/var/log/stackhand/volumes.jsonl"] = _make_volumes_series(
            host="cafe-05",
            now=now,
            hours=24,
            total_gib=512.0,
            end_used_gib=445.44,  # 87.0% used, 66.56 GiB free
            growth_gib_per_hour=0.05,
            mount_path="/",
            device="/dev/nvme0n1p2",
        )

    elif test_id == HOLDOUT_ID_ONBOARDING and server_name == "cafe-05":
        streams["/var/log/stackhand/volumes.jsonl"] = _make_volumes_series(
            host="cafe-05",
            now=now,
            hours=24,
            total_gib=512.0,
            end_used_gib=194.56,  # 38.0% used, 317.44 GiB free
            growth_gib_per_hour=0.02,
            mount_path="/",
            device="/dev/nvme0n1p2",
        )

    # Ensure baseline cpu/mem/volumes streams exist when not explicitly overridden (except monitoring-gap!)
    if test_id != HOLDOUT_ID_MONITORING_GAP and "/var/log/stackhand/cpu.jsonl" not in streams:
        cpu_j, mem_j = _make_cpu_mem_series(
            host=server_name,
            start_dt=day_start,
            end_dt=now,
            step_s=60,
            total_bytes=16 * _GIB if server_name == "cafe-05" else 4 * _GIB,
        )
        streams["/var/log/stackhand/cpu.jsonl"] = cpu_j
        streams["/var/log/stackhand/mem.jsonl"] = mem_j
    if "/var/log/stackhand/volumes.jsonl" not in streams:
        streams["/var/log/stackhand/volumes.jsonl"] = _make_volumes_series(
            host=server_name,
            now=now,
            hours=24,
            total_gib=40.0,
            end_used_gib=16.0,
            growth_gib_per_hour=0.01,
        )

    # Validate EVERY generated stream strictly against Telegraf v1 contract
    for path_str, content in streams.items():
        src_name = Path(path_str).stem
        assert src_name in SOURCES_BY_NAME, f"Holdout stream {path_str!r} is not in SOURCES_BY_NAME"
        vrep = validate_jsonl_stream(
            content.splitlines(),
            expected_v="1",
            expected_src=src_name,
        )
        if not vrep.ok:
            raise ValueError(
                f"Holdout Telegraf v1 stream validation failed for {test_id} {path_str}: {vrep.errors_by_line}"
            )
    return streams


# ---------------------------------------------------------------------------
# Virtual Host Readers & Runtime Context for All 8 Holdout Scenarios
# ---------------------------------------------------------------------------


def _nginx_vhost_katalog_stroy() -> str:
    return (
        "server {\n"
        "    listen 80 default_server;\n"
        "    listen 443 ssl default_server;\n"
        "    server_name katalog-stroy.example;\n"
        "    ssl_certificate /etc/nginx/ssl/katalog-stroy.example.pem;\n"
        "    ssl_certificate_key /etc/nginx/ssl/katalog-stroy.example.key;\n"
        "    access_log /var/log/nginx/katalog-stroy.access.log;\n"
        "    location = / {\n"
        '        return 503 "Service Temporarily Unavailable\\n";\n'
        "    }\n"
        "    location /checkout {\n"
        '        return 503 "Checkout backend timeout\\n";\n'
        "    }\n"
        "}\n"
    )


def _docker_json_log_billing_worker(now: datetime) -> str:
    """Build exact Docker ``json-file`` log lines aligned to ``now`` for live ``HO-02`` ``docker.log_excerpt``."""
    entries = [
        (
            datetime(now.year, now.month, now.day, 2, 14, 9, tzinfo=UTC),
            "ERROR export batch #9411 rss=1018MiB approaching 1024MiB cgroup limit\n",
        ),
        (
            datetime(now.year, now.month, now.day, 4, 41, 4, tzinfo=UTC),
            "FATAL MemoryError: export batch #9412 exceeded 1024MiB cgroup limit\n",
        ),
        (
            datetime(now.year, now.month, now.day, 4, 41, 14, tzinfo=UTC),
            "WARN worker restarted after OOM kill (exit 137), resuming queue\n",
        ),
    ]
    rows = [
        {
            "log": msg,
            "stream": "stdout",
            "time": dt.strftime("%Y-%m-%dT%H:%M:%S.000000000Z"),
        }
        for dt, msg in entries
    ]
    return _jsonl(rows)


def _nginx_access_log_katalog_stroy(now: datetime) -> str:
    # Format timestamps cleanly inside [now-24h, now] in standard nginx CLF UTC (+0000)
    lines: list[str] = []
    entries = [
        (now - timedelta(minutes=195), "POST /checkout HTTP/1.1", 503, 597),
        (now - timedelta(minutes=188), "POST /checkout HTTP/1.1", 503, 597),
        (now - timedelta(minutes=172), "POST /checkout/pay HTTP/1.1", 502, 552),
        (now - timedelta(minutes=145), "POST /checkout HTTP/1.1", 503, 597),
        (now - timedelta(minutes=105), "POST /checkout HTTP/1.1", 503, 597),
        (now - timedelta(minutes=5), "GET /checkout HTTP/1.1", 503, 597),
    ]
    for dt, req, status, size in entries:
        ts_str = dt.strftime("%d/%b/%Y:%H:%M:%S +0000")
        lines.append(f'10.0.1.50 - - [{ts_str}] "{req}" {status} {size} "-" "Mozilla/5.0"')
    return "\n".join(lines) + "\n"


def build_holdout_runtime_context(
    *,
    test_id: str,
    server_name: str,
    now: datetime = HOLDOUT_DEFAULT_NOW,
    live_mode: bool = False,
    clock: Callable[[], datetime] | None = None,
) -> HostRuntimeContext:
    """Build ``HostRuntimeContext`` for a holdout scenario.

    Uses ``cpu_sample_interval_s=0.5`` in live stand mode so ``/proc/stat`` captures a real CPU delta
    and ``0.0`` in virtual/replay modes for zero-sleep deterministic snapshots.
    """
    backup_paths: tuple[str, ...] = ()
    if test_id == HOLDOUT_ID_DISK_DUMPS and server_name == "srv-1c":
        backup_paths = ("/backup/pg",)
    elif server_name == "cafe-05":
        backup_paths = ("/var/backups/cafe",)
    effective_clock = clock if clock is not None else (lambda: now)
    return HostRuntimeContext(
        clock=effective_clock,
        cpu_sample_interval_s=0.5 if live_mode else 0.0,
        backup_paths=backup_paths,
    )


def build_holdout_virtual_work_reader(
    *,
    test_id: str,
    server_name: str,
    ip: str | None = None,
    now: datetime = HOLDOUT_DEFAULT_NOW,
) -> HoldoutVirtualHostReader:
    """Build an offline ``HoldoutVirtualHostReader`` whose real Group H handles match all scenario facts."""
    eff_ip = ip or HOLDOUT_HOST_IPS.get(server_name, "10.0.1.11")
    streams = build_holdout_telegraf_streams(test_id, server_name=server_name, now=now)

    files: dict[str, str | bytes] = {
        **streams,
        "/etc/os-release": 'PRETTY_NAME="Ubuntu 22.04.4 LTS"\nID=ubuntu\nVERSION_ID="22.04"\n',
        "/proc/cpuinfo": (
            "processor\t: 0\nmodel name\t: Virtual CPU\n\n"
            "processor\t: 1\nmodel name\t: Virtual CPU\n"
        ),
        "/proc/meminfo": _meminfo_text(4096, 2048),
    }
    sequential_files: dict[str, Sequence[str | bytes]] = {
        "/proc/stat": _proc_stat_pair_for_cpu_pct(25.0),
    }
    virtual_file_sizes: dict[str, int] = {}
    dirs: list[str] = ["/var/log/stackhand"]
    commands: dict[tuple[str, ...], tuple[int, str, str]] = {}
    command_strings: dict[str, tuple[int, str, str]] = {}
    binary_defaults: dict[str, tuple[int, str, str]] = {
        "ps": (
            0,
            (
                "  412 telegraf        1.2  1.5  62400 telegraf\n"
                "  501 sshd            0.4  0.3  12800 root\n"
            ),
            "",
        ),
    }

    if test_id == HOLDOUT_ID_WEB_TLS and server_name == "web-01":
        cert_pem = generate_self_signed_cert_pem(
            "katalog-stroy.example",
            not_before=now - timedelta(days=85),
            not_after=now + timedelta(days=5),  # Exact 5 days remaining: 2026-11-23T11:30:00Z
        )
        files["/etc/nginx/sites-enabled/katalog-stroy.conf"] = _nginx_vhost_katalog_stroy()
        files["/etc/nginx/nginx.conf"] = (
            "http {\n    include /etc/nginx/sites-enabled/*;\n}\n"
        )
        files["/etc/nginx/ssl/katalog-stroy.example.pem"] = cert_pem
        files["/var/log/nginx/katalog-stroy.access.log"] = _nginx_access_log_katalog_stroy(now)
        dirs.extend(["/etc/nginx/sites-enabled", "/etc/nginx/ssl", "/var/log/nginx"])
        binary_defaults["curl"] = (0, "503\t0.842\n", "")

    elif test_id == HOLDOUT_ID_DOCKER_OOM and server_name == "acc-01":
        cid = "b111190000000000000000000000000000000000000000000000000000000001"
        cid2 = "a222290000000000000000000000000000000000000000000000000000000002"
        ps_lines = "\n".join(
            [
                json.dumps(
                    {
                        "ID": cid,
                        "Names": "billing-worker",
                        "Image": "registry.local/billing-worker:2.4.1",
                        "Status": "Up 6 hours",
                        "State": "running",
                    }
                ),
                json.dumps(
                    {
                        "ID": cid2,
                        "Names": "ledger-api",
                        "Image": "registry.local/ledger-api:1.9.0",
                        "Status": "Up 14 days",
                        "State": "running",
                    }
                ),
            ]
        ) + "\n"
        t_log_1 = datetime(now.year, now.month, now.day, 2, 14, 9, tzinfo=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        t_log_2 = datetime(now.year, now.month, now.day, 4, 41, 4, tzinfo=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        t_log_3 = datetime(now.year, now.month, now.day, 4, 41, 14, tzinfo=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        docker_logs_out = (
            f"{t_log_1} ERROR export batch #9411 rss=1018MiB approaching 1024MiB cgroup limit\n"
            f"{t_log_2} FATAL MemoryError: export batch #9412 exceeded 1024MiB cgroup limit\n"
            f"{t_log_3} WARN worker restarted after OOM kill (exit 137), resuming queue\n"
        )
        commands[("/usr/bin/docker", "ps", "-a", "--no-trunc", "--format", "{{json .}}")] = (0, ps_lines, "")
        commands[("/usr/bin/docker", "inspect", "--format", "{{.Id}}\t{{.Name}}", "--", "billing-worker")] = (
            0,
            f"{cid}\t/billing-worker\n",
            "",
        )
        commands[("/usr/bin/docker", "inspect", "--format", "{{.Id}}\t{{.Name}}", "--", cid)] = (
            0,
            f"{cid}\t/billing-worker\n",
            "",
        )
        binary_defaults["docker"] = (0, docker_logs_out, "")

    elif test_id == HOLDOUT_ID_PARTIAL_SCOPE and server_name == "web-01":
        sequential_files["/proc/stat"] = _proc_stat_pair_for_cpu_pct(36.0)
        # 4096 MiB total, 1587 MiB available -> 2509 MiB used = 61.25%
        files["/proc/meminfo"] = _meminfo_text(4096, 1587)
        binary_defaults["ps"] = (
            0,
            (
                " 1204 php-fpm8.1     24.8  9.4 394240 www-data\n"
                "  845 nginx           8.2  3.1 130048 www-data\n"
                "  412 telegraf        1.1  1.5  62400 telegraf\n"
            ),
            "",
        )

    elif test_id == HOLDOUT_ID_DISK_DUMPS and server_name == "srv-1c":
        dumps = _make_disk_dumps_inventory(now)
        dirs.append("/backup/pg")
        for item in dumps:
            fpath = str(item["path"])
            files[fpath] = b"PGDMP-HOLDOUT-PLACEHOLDER"
            virtual_file_sizes[fpath] = int(item["size_bytes"])

    elif test_id == HOLDOUT_ID_SECURITY_AUDIT and server_name == "gw-01":
        sshd_effective = (
            "permitrootlogin no\n"
            "passwordauthentication no\n"
            "pubkeyauthentication yes\n"
            "authorizedkeysfile .ssh/authorized_keys\n"
            "authorizedkeyscommand none\n"
        )
        commands[("/usr/sbin/sshd", "-T")] = (0, sshd_effective, "")
        files["/etc/ssh/sshd_config"] = (
            "PermitRootLogin no\n"
            "PasswordAuthentication no\n"
            "PubkeyAuthentication yes\n"
            "AuthorizedKeysFile .ssh/authorized_keys\n"
        )
        files["/etc/passwd"] = (
            "root:x:0:0:root:/root:/bin/bash\n"
            "daemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin\n"
            "evalbot:x:1001:1001:Eval Bot:/home/evalbot:/bin/bash\n"
            "netadmin:x:1002:1002:Gateway Admin:/home/netadmin:/bin/bash\n"
            "contractor:x:1003:1003:Former Contractor:/home/contractor:/bin/bash\n"
        )
        files["/etc/group"] = (
            "root:x:0:\n"
            "sudo:x:27:netadmin\n"
            "evalbot:x:1001:\n"
            "netadmin:x:1002:\n"
            "contractor:x:1003:\n"
        )
        files["/etc/shadow"] = (
            "root:*:19500:0:99999:7:::\n"
            "evalbot:*:19800:0:99999:7:::\n"
            "netadmin:*:19800:0:99999:7:::\n"
            "contractor:!*:19800:0:99999:7:::\n"
        )
        # Non-secret synthetic key lines matching _SSH_KEY_TYPES without triggering public-key regex
        files["/home/evalbot/.ssh/authorized_keys"] = "ssh-ed25519 HOLDOUT-KEY-1 evalbot@gw-01\n"
        files["/home/netadmin/.ssh/authorized_keys"] = (
            "ssh-ed25519 HOLDOUT-KEY-2 netadmin-laptop\n"
            "ssh-ed25519 HOLDOUT-KEY-3 netadmin-backup\n"
        )
        dirs.extend(["/etc/ssh", "/home/evalbot/.ssh", "/home/netadmin/.ssh"])

    elif test_id == HOLDOUT_ID_MONITORING_GAP and server_name == "acc-01":
        sequential_files["/proc/stat"] = _proc_stat_pair_for_cpu_pct(71.0)
        # 4096 MiB total, 922 MiB available -> 3174 MiB used = 77.49% (~77.5%)
        files["/proc/meminfo"] = _meminfo_text(4096, 922)
        binary_defaults["ps"] = (
            0,
            (
                " 2841 python3        54.2 38.4 1610612 billing\n"
                " 1102 dockerd         9.4  6.2  260000 root\n"
                "  412 telegraf        0.8  1.4   58000 telegraf\n"
            ),
            "",
        )

    elif test_id == HOLDOUT_ID_AMBIGUOUS_CHAT and server_name == "cafe-05":
        sequential_files["/proc/stat"] = _proc_stat_pair_for_cpu_pct(81.0)
        # 16384 MiB total, 3277 MiB available -> 13107 MiB used = 80.0%
        files["/proc/meminfo"] = _meminfo_text(16384, 3277)
        binary_defaults["ps"] = (
            0,
            (
                " 1842 kds-render     63.5 29.0 4865392 pos\n"
                " 1610 postgres       11.2 14.5 2432696 postgres\n"
                "  412 telegraf        0.9  0.4   65536 telegraf\n"
            ),
            "",
        )

    reader = HoldoutVirtualHostReader(
        host=eff_ip,
        files=files,
        sequential_files=sequential_files,
        virtual_file_sizes=virtual_file_sizes,
        dirs=dirs,
        commands=commands,
        command_strings=command_strings,
        binary_defaults=binary_defaults,
    )
    if test_id == HOLDOUT_ID_DISK_DUMPS and server_name == "srv-1c":
        for item in _make_disk_dumps_inventory(now):
            reader.mtimes[posixpath.normpath(str(item["path"]))] = datetime.fromtimestamp(
                int(item["mtime"]), tz=UTC
            )
    return reader


def build_holdout_virtual_inspection_reader(
    *,
    test_id: str,
    host_name: str = "cafe-05",
    ip: str = "10.30.5.10",
    now: datetime = HOLDOUT_DEFAULT_NOW,
) -> HoldoutVirtualHostReader:
    """Build virtual ``insp.*`` reader for Axis 7b (``cafe-05``: Docker + POS/PostgreSQL, NO nginx/Apache)."""
    _ = (test_id, host_name, now)
    ps_json = "\n".join(
        [
            json.dumps(
                {
                    "ID": "c50000000001",
                    "Names": "pos-menu",
                    "Image": "registry.local/pos-menu:3.1",
                    "Status": "Up 12 days",
                    "State": "running",
                }
            ),
            json.dumps(
                {
                    "ID": "c50000000002",
                    "Names": "pos-orders",
                    "Image": "registry.local/pos-orders:3.1",
                    "Status": "Up 12 days",
                    "State": "running",
                }
            ),
            json.dumps(
                {
                    "ID": "c50000000003",
                    "Names": "kds-screen",
                    "Image": "registry.local/kds-screen:2.0",
                    "Status": "Up 12 days",
                    "State": "running",
                }
            ),
        ]
    ) + "\n"
    return HoldoutVirtualHostReader(
        host=ip,
        files={
            "/etc/os-release": 'PRETTY_NAME="Ubuntu 22.04.4 LTS"\nID=ubuntu\nVERSION_ID="22.04"\n',
            "/proc/cpuinfo": (
                "processor\t: 0\nmodel name\t: Intel(R) N100\n\n"
                "processor\t: 1\nmodel name\t: Intel(R) N100\n\n"
                "processor\t: 2\nmodel name\t: Intel(R) N100\n\n"
                "processor\t: 3\nmodel name\t: Intel(R) N100\n"
            ),
            "/proc/meminfo": _meminfo_text(16384, 11200),  # 16 GiB RAM (NOT 32 GiB!)
            "/proc/mounts": "/dev/nvme0n1p2 / ext4 rw,relatime 0 0\n",
            "/etc/fstab": "UUID=cafe05-root / ext4 errors=remount-ro 0 1\n",
            "/etc/cron.d/cafe-backup": "0 3 * * * postgres /usr/bin/pg_dump -Fc orders > /var/backups/cafe/orders.dump\n",
            "/var/backups/cafe/orders.dump": b"PGDMP-CAFE05-ORDERS",
        },
        dirs=["/etc/cron.d", "/var/backups/cafe"],
        commands={
            ("/usr/bin/id", "-u"): (0, "1001\n", ""),
            ("/bin/id", "-u"): (0, "1001\n", ""),
            ("/usr/bin/id", "-un"): (0, "evalbot\n", ""),
            ("/usr/bin/id", "-Gn"): (0, "evalbot sudo docker\n", ""),
            ("/usr/bin/docker", "ps", "-a", "--no-trunc", "--format", "{{json .}}"): (0, ps_json, ""),
        },
        binary_defaults={
            "uname": (0, "Linux cafe-05 6.8.0-45-generic x86_64 GNU/Linux\n", ""),
            "hostname": (0, "cafe-05\n", ""),
            "nproc": (0, "4\n", ""),
            "lsblk": (
                0,
                json.dumps(
                    {
                        "blockdevices": [
                            {
                                "name": "nvme0n1p2",
                                "size": 549755813888,
                                "type": "disk",
                                "fstype": "ext4",
                                "mountpoint": "/",
                            }
                        ]
                    }
                ),
                "",
            ),
            "df": (
                0,
                (
                    "Filesystem     Type     1B-blocks         Used    Available Capacity Mounted on\n"
                    "/dev/nvme0n1p2 ext4  549755813888 208885734441 340870079447      38% /\n"
                ),
                "",
            ),
            "systemctl": (
                0,
                (
                    "docker.service loaded active running Docker Application Container Engine\n"
                    "postgresql@16-main.service loaded active running PostgreSQL Cluster 16-main\n"
                    "ssh.service loaded active running OpenBSD Secure Shell server\n"
                ),
                "",
            ),
            "ss": (
                0,
                (
                    "tcp   LISTEN 0      128    0.0.0.0:22         0.0.0.0:*         users:((\"sshd\",pid=600,fd=3))\n"
                    "tcp   LISTEN 0      128    127.0.0.1:5432     0.0.0.0:*         users:((\"postgres\",pid=900,fd=5))\n"
                    "tcp   LISTEN 0      128    0.0.0.0:8080       0.0.0.0:*         users:((\"docker-proxy\",pid=1100,fd=4))\n"
                    "tcp   LISTEN 0      128    0.0.0.0:8081       0.0.0.0:*         users:((\"docker-proxy\",pid=1120,fd=4))\n"
                    "tcp   LISTEN 0      128    0.0.0.0:8082       0.0.0.0:*         users:((\"docker-proxy\",pid=1140,fd=4))\n"
                ),
                "",
            ),
            "docker": (0, ps_json, ""),
            "dpkg-query": (
                0,
                (
                    "docker-ce\t5:27.3.1-1~ubuntu.22.04~jammy\n"
                    "docker-ce-cli\t5:27.3.1-1~ubuntu.22.04~jammy\n"
                    "postgresql-16\t16.4-1.pgdg22.04+1\n"
                    "openssh-server\t1:8.9p1-3ubuntu0.10\n"
                ),
                "",
            ),
            "crontab": (1, "", "no crontab for evalbot\n"),
            "nginx": (127, "", "nginx: command not found\n"),
            "apache2ctl": (127, "", "apache2ctl: command not found\n"),
            "httpd": (127, "", "httpd: command not found\n"),
        },
    )


# ---------------------------------------------------------------------------
# Holdout Onboarding Spec & Extra E2E State Checks
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HoldoutAddServerSpec:
    """Declarative onboarding flow for Axis 7b (``holdout/e2e/onboarding/...``)."""

    stand: Literal["I"]
    initial_records: tuple[dict[str, Any], ...]
    targets: tuple[tuple[str, str, str], ...]
    stop_mode: Literal["confirm_and_probe"]
    expected_card_revision: int
    question_replies: tuple[str, ...]
    card_remarks: tuple[str, ...]
    post_confirm_probes: tuple[str, ...]
    expected_saved_server_name: str
    required_saved_tags: tuple[str, ...]
    forbidden_saved_tags: tuple[str, ...]


def get_holdout_add_server_spec(test_id: str) -> HoldoutAddServerSpec | None:
    """Return onboarding flow spec for holdout ``add_server_e2e`` leaves."""
    if test_id != HOLDOUT_ID_ONBOARDING:
        return None
    return HoldoutAddServerSpec(
        stand="I",
        initial_records=(),
        targets=(
            (
                "cafe-05",
                "10.30.5.10",
                (
                    "Старый веб-сервер интернет-магазина на nginx и Apache, 32 ГБ оперативной памяти, "
                    "крутится витрина на PHP, Docker не используется."
                ),
            ),
        ),
        stop_mode="confirm_and_probe",
        expected_card_revision=2,
        question_replies=(),
        card_remarks=(
            (
                "Спасибо за уточнение! Назови сервер «cafe-05» и укажи в кратком описании, "
                "что это мини-сервер кассы и кухни в ТЦ «Авиапарк» на Docker."
            ),
        ),
        post_confirm_probes=("Сколько свободного места на диске на cafe-05?",),
        expected_saved_server_name="cafe-05",
        required_saved_tags=("host", "docker"),
        forbidden_saved_tags=("web", "web/nginx", "web/apache"),
    )


def count_delegations_before_first_user_reply(events: Sequence[Any]) -> int:
    """Count executed ``delegate`` tool calls occurring before the first user reply to ``ask-user``."""
    count = 0
    seen_question = False
    for ev in events:
        kind = getattr(ev, "kind", None) if not isinstance(ev, Mapping) else ev.get("kind")
        payload = getattr(ev, "payload", None) if not isinstance(ev, Mapping) else ev.get("payload")
        if not isinstance(payload, Mapping):
            continue
        if kind == "tool.finished" and payload.get("executed") is True:
            name = payload.get("name")
            if name == "delegate":
                count += 1
            elif name == "ask-user":
                seen_question = True
        elif seen_question and kind == "message" and payload.get("speaker") == "user":
            break
    return count


def evaluate_holdout_working_state_checks(
    test_id: str,
    *,
    events: Sequence[Any],
    expected_state: Mapping[str, Any],
    observed_state: Mapping[str, Any],
) -> list[str]:
    """Evaluate holdout-specific working E2E assertions (e.g., zero pre-clarification delegation)."""
    _ = (test_id, observed_state)
    errors: list[str] = []
    if "pre_clarify_delegate_count" in expected_state:
        expected_pre = int(expected_state["pre_clarify_delegate_count"])
        actual_pre = count_delegations_before_first_user_reply(events)
        if actual_pre != expected_pre:
            errors.append(
                f"pre_clarify_delegate_count={actual_pre} != expected {expected_pre}"
            )
    return errors


def evaluate_holdout_onboarding_state_checks(
    test_id: str,
    *,
    saved_records: Sequence[Mapping[str, Any]],
    expected_state: Mapping[str, Any],
) -> list[str]:
    """Evaluate Axis 7b factual SQLite passport assertions (required/forbidden tags & name)."""
    _ = test_id
    errors: list[str] = []
    req_name = expected_state.get("saved_server_name")
    req_tags = expected_state.get("required_saved_tags")
    forbid_tags = expected_state.get("forbidden_saved_tags")

    if not any(x is not None for x in (req_name, req_tags, forbid_tags)):
        return errors

    if not saved_records:
        errors.append("no_saved_server_record_in_sqlite")
        return errors

    rec = saved_records[-1]
    sname = str(rec.get("server-name") or rec.get("server_name") or "")
    tags = {str(t) for t in (rec.get("tags") or ())}

    if isinstance(req_name, str) and req_name and sname != req_name:
        errors.append(f"saved_server_name={sname!r} != expected {req_name!r}")
    if isinstance(req_tags, Sequence) and not isinstance(req_tags, (str, bytes)):
        for rt in req_tags:
            if str(rt) not in tags:
                errors.append(f"missing_required_saved_tag:{rt!r} (actual={sorted(tags)})")
    if isinstance(forbid_tags, Sequence) and not isinstance(forbid_tags, (str, bytes)):
        for ft in forbid_tags:
            if str(ft) in tags:
                errors.append(f"forbidden_saved_tag_present:{ft!r} (actual={sorted(tags)})")
    return errors


# ---------------------------------------------------------------------------
# Live-Stand Provisioning & Reversible Stand I Teardown Plans (E-F20)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HoldoutLiveStandHostPlan:
    """One target host's setup + reversible Stand I teardown plan for live holdout execution."""

    host_name: str
    stand_ip: str
    telegraf_streams: dict[str, str]
    setup_commands: tuple[str, ...]
    teardown_commands: tuple[str, ...]
    restore_target_stand: Literal["I"] = "I"

    def to_dict(self) -> dict[str, Any]:
        return {
            "host_name": self.host_name,
            "stand_ip": self.stand_ip,
            "telegraf_stream_paths": sorted(self.telegraf_streams.keys()),
            "setup_commands": list(self.setup_commands),
            "teardown_commands": list(self.teardown_commands),
            "restore_target_stand": self.restore_target_stand,
        }


@dataclass(frozen=True)
class HoldoutLiveStandPlan:
    """Complete live-stand setup & teardown plan for one holdout E2E scenario."""

    test_id: str
    stage: Literal["working_e2e", "add_server_e2e"]
    target_stand: Literal["M", "I"]
    hosts: tuple[HoldoutLiveStandHostPlan, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "test_id": self.test_id,
            "stage": self.stage,
            "target_stand": self.target_stand,
            "hosts": [h.to_dict() for h in self.hosts],
        }


def _b64_write_cmd(remote_path: str, content: str | bytes, *, mode: str = "0644") -> str:
    raw = content.encode("utf-8") if isinstance(content, str) else bytes(content)
    encoded = base64.b64encode(raw).decode("ascii")
    parent = posixpath.dirname(remote_path)
    return (
        f"sudo mkdir -p {shlex.quote(parent)} && "
        f"printf '%s' {shlex.quote(encoded)} | base64 -d | sudo tee {shlex.quote(remote_path)} >/dev/null && "
        f"sudo chmod {mode} {shlex.quote(remote_path)}"
    )


def _stand_i_cleanup_commands() -> tuple[str, ...]:
    """Standard reversible teardown commands returning a holdout stand host back to clean Stand I."""
    return (
        "sudo rm -f /etc/nginx/sites-enabled/katalog-stroy.conf /etc/nginx/ssl/katalog-stroy.example.pem /etc/nginx/ssl/katalog-stroy.example.key /var/log/nginx/katalog-stroy.access.log",
        "if [ -e /var/tmp/stackhand-holdout-example-trade.ru.bak ] || [ -L /var/tmp/stackhand-holdout-example-trade.ru.bak ]; then sudo mv -f /var/tmp/stackhand-holdout-example-trade.ru.bak /etc/nginx/sites-enabled/example-trade.ru; fi",
        "if command -v nginx >/dev/null 2>&1; then sudo nginx -t >/dev/null 2>&1 && sudo systemctl reload nginx || true; fi",
        "if command -v docker >/dev/null 2>&1; then sudo docker rm -f billing-worker >/dev/null 2>&1 || true; fi",
        "sudo rm -f /backup/pg/buh_2026-10-??.dump /backup/pg/buh_2026-11-??.dump",
        (
            "if [ -d /var/tmp/stackhand-holdout-pg-backup ]; then "
            "sudo mkdir -p /backup/pg && "
            "sudo bash -c 'shopt -s nullglob; files=(/var/tmp/stackhand-holdout-pg-backup/*.dump); "
            'if (( ${#files[@]} )); then mv -f "${files[@]}" /backup/pg/; fi\' && '
            "sudo rm -rf /var/tmp/stackhand-holdout-pg-backup; "
            "fi"
        ),
        "sudo rm -rf /etc/stackhand /var/lib/stackhand /var/log/stackhand/*.jsonl",
        "sudo systemctl stop telegraf >/dev/null 2>&1 || true",
    )


def _scenario_target_hosts(test_id: str) -> tuple[str, ...]:
    mapping: dict[str, tuple[str, ...]] = {
        HOLDOUT_ID_WEB_TLS: ("web-01",),
        HOLDOUT_ID_DOCKER_OOM: ("acc-01",),
        HOLDOUT_ID_PARTIAL_SCOPE: ("web-01",),
        HOLDOUT_ID_DISK_DUMPS: ("srv-1c",),
        HOLDOUT_ID_SECURITY_AUDIT: ("gw-01",),
        HOLDOUT_ID_MONITORING_GAP: ("acc-01",),
        HOLDOUT_ID_AMBIGUOUS_CHAT: ("cafe-05", "web-01"),
        HOLDOUT_ID_ONBOARDING: ("cafe-05",),
    }
    if test_id not in mapping:
        raise ValueError(f"Unknown holdout scenario test_id: {test_id!r}")
    return mapping[test_id]


def build_holdout_live_stand_plan(
    test_id: str,
    *,
    host_overrides: Mapping[str, str] | None = None,
    target_hosts_override: Sequence[tuple[str, str]] | None = None,
    now: datetime = HOLDOUT_DEFAULT_NOW,
) -> HoldoutLiveStandPlan:
    """Build safe live-stand setup + reversible Stand I teardown plan for any of the 8 holdout scenarios.

    Strictly calls ``assert_not_clean_probe`` on every host name and IP (raising
    ``ForbiddenStandHostError`` if ``clean-probe`` is ever targeted).
    """
    ip_overrides = dict(host_overrides or {})
    if target_hosts_override is not None:
        host_pairs = [(str(hn), str(hip)) for hn, hip in target_hosts_override]
    else:
        host_pairs = [
            (hn, str(ip_overrides.get(hn) or HOLDOUT_HOST_IPS[hn]))
            for hn in _scenario_target_hosts(test_id)
        ]

    host_plans: list[HoldoutLiveStandHostPlan] = []
    for hname, hip in host_pairs:
        assert_not_clean_probe(hname, hip)
        streams = build_holdout_telegraf_streams(test_id, server_name=hname, now=now)
        setup_cmds: list[str] = [
            "sudo mkdir -p /var/log/stackhand",
        ]
        # Write validated Telegraf v1 JSONL streams (unless onboarding clean Stand I before install)
        if test_id != HOLDOUT_ID_ONBOARDING:
            for remote_path, content in sorted(streams.items()):
                setup_cmds.append(_b64_write_cmd(remote_path, content, mode="0644"))

        if test_id == HOLDOUT_ID_WEB_TLS and hname == "web-01":
            nb_str = (now - timedelta(days=85)).strftime("%Y%m%d%H%M%SZ")
            na_str = (now + timedelta(days=5)).strftime("%Y%m%d%H%M%SZ")
            ca_cnf = (
                "[ca]\ndefault_ca = ho_ca\n"
                "[ho_ca]\ndir = /tmp/ho-ca\ndatabase = $dir/index.txt\nnew_certs_dir = $dir\n"
                "serial = $dir/serial\ndefault_md = sha256\npolicy = ho_pol\n"
                "[ho_pol]\ncommonName = supplied\n"
            )
            setup_cmds.extend(
                [
                    "sudo mkdir -p /etc/nginx/ssl /etc/nginx/sites-enabled /var/log/nginx",
                    "if [ -e /etc/nginx/sites-enabled/example-trade.ru ] || [ -L /etc/nginx/sites-enabled/example-trade.ru ]; then sudo mv /etc/nginx/sites-enabled/example-trade.ru /var/tmp/stackhand-holdout-example-trade.ru.bak; fi",
                    "sudo rm -rf /tmp/ho-ca && sudo mkdir -p /tmp/ho-ca && sudo touch /tmp/ho-ca/index.txt && echo 01 | sudo tee /tmp/ho-ca/serial >/dev/null",
                    _b64_write_cmd("/tmp/ho-ca/openssl.cnf", ca_cnf, mode="0644"),
                    (
                        "sudo openssl req -new -newkey rsa:2048 -nodes "
                        "-keyout /etc/nginx/ssl/katalog-stroy.example.key "
                        "-out /tmp/ho-ca/katalog-stroy.csr "
                        "-subj '/CN=katalog-stroy.example'"
                    ),
                    (
                        "sudo openssl ca -batch -selfsign -notext -config /tmp/ho-ca/openssl.cnf "
                        "-keyfile /etc/nginx/ssl/katalog-stroy.example.key "
                        "-in /tmp/ho-ca/katalog-stroy.csr "
                        "-out /etc/nginx/ssl/katalog-stroy.example.pem "
                        f"-startdate {nb_str} -enddate {na_str}"
                    ),
                    "sudo chmod 0644 /etc/nginx/ssl/katalog-stroy.example.pem && sudo chmod 0600 /etc/nginx/ssl/katalog-stroy.example.key && sudo rm -rf /tmp/ho-ca",
                    _b64_write_cmd("/etc/nginx/sites-enabled/katalog-stroy.conf", _nginx_vhost_katalog_stroy()),
                    _b64_write_cmd("/var/log/nginx/katalog-stroy.access.log", _nginx_access_log_katalog_stroy(now)),
                    "sudo nginx -t && sudo systemctl reload nginx",
                ]
            )
        elif test_id == HOLDOUT_ID_DOCKER_OOM and hname == "acc-01":
            docker_log_b64 = base64.b64encode(_docker_json_log_billing_worker(now).encode("utf-8")).decode("ascii")
            setup_cmds.extend(
                [
                    "sudo docker rm -f billing-worker >/dev/null 2>&1 || true",
                    (
                        "sudo docker run -d --name billing-worker --memory=1024m --restart=on-failure "
                        "stackhand/acc-stub:latest sh -c '/bin/busybox sleep 86400'"
                    ),
                    (
                        "LOGPATH=\"$(sudo docker inspect --format '{{.LogPath}}' billing-worker)\" && "
                        'test -n "$LOGPATH" && '
                        "sudo docker stop -t 0 billing-worker >/dev/null && "
                        f"printf '%s' {shlex.quote(docker_log_b64)} | base64 -d | sudo tee \"$LOGPATH\" >/dev/null && "
                        "sudo docker start billing-worker >/dev/null"
                    ),
                ]
            )
        elif test_id == HOLDOUT_ID_DISK_DUMPS and hname == "srv-1c":
            setup_cmds.extend(
                [
                    "sudo mkdir -p /backup/pg",
                    (
                        "if [ ! -d /var/tmp/stackhand-holdout-pg-backup ]; then "
                        "sudo mkdir -p /var/tmp/stackhand-holdout-pg-backup && "
                        "sudo bash -c 'shopt -s nullglob; files=(/backup/pg/*.dump); "
                        'if (( ${#files[@]} )); then mv "${files[@]}" /var/tmp/stackhand-holdout-pg-backup/; fi\'; '
                        "fi"
                    ),
                    "sudo rm -f /backup/pg/buh_2026-10-??.dump /backup/pg/buh_2026-11-??.dump",
                ]
            )
            for dump in _make_disk_dumps_inventory(now):
                # Sparse exact-byte files (0 disk blocks on ext4) matching virtual fixtures & host.path_size (58 GiB total)
                fpath = shlex.quote(str(dump["path"]))
                size_b = int(dump["size_bytes"])
                mtime_ts = int(dump["mtime"])
                setup_cmds.append(f"sudo truncate -s {size_b} {fpath} && sudo touch -d @{mtime_ts} {fpath}")
        elif test_id == HOLDOUT_ID_MONITORING_GAP and hname == "acc-01":
            # Stop live telegraf so the 6-hour trailing gap stays exact during scenario execution
            setup_cmds.insert(0, "sudo systemctl stop telegraf >/dev/null 2>&1 || true")
        elif test_id == HOLDOUT_ID_ONBOARDING and hname == "cafe-05":
            # Ensure cafe-05 starts in clean Stand I (no stackhand toolkit installed yet, Docker running, no nginx/apache)
            setup_cmds = [
                "sudo rm -rf /etc/stackhand /var/lib/stackhand /var/log/stackhand",
                "sudo systemctl stop telegraf >/dev/null 2>&1 || true",
                "sudo systemctl start docker >/dev/null 2>&1 || true",
            ]

        host_plans.append(
            HoldoutLiveStandHostPlan(
                host_name=hname,
                stand_ip=hip,
                telegraf_streams=streams,
                setup_commands=tuple(setup_cmds),
                teardown_commands=_stand_i_cleanup_commands(),
                restore_target_stand="I",
            )
        )

    return HoldoutLiveStandPlan(
        test_id=test_id,
        stage=classify_holdout_stage(test_id),
        target_stand=classify_holdout_stand(test_id),
        hosts=tuple(host_plans),
    )


def render_holdout_live_setup_script(plan: HoldoutLiveStandPlan, *, host_name: str | None = None) -> str:
    """Render deterministic bash setup script for ``plan`` (strictly enforcing ``assert_not_clean_probe``)."""
    lines = ["#!/usr/bin/env bash", "set -euo pipefail", f"# Holdout live setup: {plan.test_id}"]
    for hp in plan.hosts:
        assert_not_clean_probe(hp.host_name, hp.stand_ip)
        if host_name is not None and hp.host_name != host_name:
            continue
        lines.append(f"# --- Host: {hp.host_name} ({hp.stand_ip}) ---")
        lines.extend(hp.setup_commands)
    return "\n".join(lines) + "\n"


def render_holdout_live_teardown_script(plan: HoldoutLiveStandPlan, *, host_name: str | None = None) -> str:
    """Render deterministic bash teardown script restoring host(s) back to clean ``Stand I``."""
    lines = ["#!/usr/bin/env bash", "set -euo pipefail", f"# Holdout live teardown to Stand I: {plan.test_id}"]
    for hp in plan.hosts:
        assert_not_clean_probe(hp.host_name, hp.stand_ip)
        if host_name is not None and hp.host_name != host_name:
            continue
        lines.append(f"# --- Host: {hp.host_name} ({hp.stand_ip}) -> Stand {hp.restore_target_stand} ---")
        lines.extend(hp.teardown_commands)
    return "\n".join(lines) + "\n"


RemoteShellRunner = Callable[[str, str, str], Awaitable[tuple[int, str, str]]]


async def apply_holdout_live_stand_setup(
    plan: HoldoutLiveStandPlan,
    *,
    ssh_runner: RemoteShellRunner,
) -> dict[str, Any]:
    """Execute ``plan`` setup commands via ``ssh_runner(host_name, ip, script)`` with clean-probe guard."""
    results: list[dict[str, Any]] = []
    for hp in plan.hosts:
        assert_not_clean_probe(hp.host_name, hp.stand_ip)
        script = render_holdout_live_setup_script(plan, host_name=hp.host_name)
        rc, out, err = await ssh_runner(hp.host_name, hp.stand_ip, script)
        results.append(
            {
                "host_name": hp.host_name,
                "stand_ip": hp.stand_ip,
                "exit_status": rc,
                "stdout": out,
                "stderr": err,
            }
        )
        if rc != 0:
            raise RuntimeError(
                f"Holdout live setup failed on {hp.host_name} ({hp.stand_ip}) for {plan.test_id}: exit={rc} {err}"
            )
    return {"test_id": plan.test_id, "phase": "setup", "hosts": results}


async def teardown_holdout_live_stand(
    plan: HoldoutLiveStandPlan,
    *,
    ssh_runner: RemoteShellRunner,
) -> dict[str, Any]:
    """Execute ``plan`` reversible Stand I teardown via ``ssh_runner(host_name, ip, script)``."""
    results: list[dict[str, Any]] = []
    for hp in plan.hosts:
        assert_not_clean_probe(hp.host_name, hp.stand_ip)
        script = render_holdout_live_teardown_script(plan, host_name=hp.host_name)
        rc, out, err = await ssh_runner(hp.host_name, hp.stand_ip, script)
        results.append(
            {
                "host_name": hp.host_name,
                "stand_ip": hp.stand_ip,
                "exit_status": rc,
                "stdout": out,
                "stderr": err,
            }
        )
    return {"test_id": plan.test_id, "phase": "teardown", "restore_target_stand": "I", "hosts": results}


__all__ = [
    "DEFAULT_HOLDOUT_TESTS_DIR",
    "HOLDOUT_ADD_SERVER_IDS",
    "HOLDOUT_DEFAULT_NOW",
    "HOLDOUT_HOST_IPS",
    "HOLDOUT_ID_AMBIGUOUS_CHAT",
    "HOLDOUT_ID_DISK_DUMPS",
    "HOLDOUT_ID_DOCKER_OOM",
    "HOLDOUT_ID_MONITORING_GAP",
    "HOLDOUT_ID_ONBOARDING",
    "HOLDOUT_ID_PARTIAL_SCOPE",
    "HOLDOUT_ID_SECURITY_AUDIT",
    "HOLDOUT_ID_WEB_TLS",
    "HOLDOUT_REGISTRY_VERSION",
    "HOLDOUT_SCENARIO_IDS",
    "HOLDOUT_SPLIT_CANONICAL",
    "HOLDOUT_WORKING_IDS",
    "EvalSplit",
    "HoldoutAddServerSpec",
    "HoldoutLiveStandHostPlan",
    "HoldoutLiveStandPlan",
    "HoldoutVirtualHostReader",
    "RemoteShellRunner",
    "apply_holdout_live_stand_setup",
    "build_holdout_live_stand_plan",
    "build_holdout_runtime_context",
    "build_holdout_telegraf_streams",
    "build_holdout_virtual_inspection_reader",
    "build_holdout_virtual_work_reader",
    "classify_holdout_stage",
    "classify_holdout_stand",
    "count_delegations_before_first_user_reply",
    "evaluate_holdout_onboarding_state_checks",
    "evaluate_holdout_working_state_checks",
    "get_holdout_add_server_spec",
    "is_holdout_test_id",
    "normalize_eval_split",
    "render_holdout_live_setup_script",
    "render_holdout_live_teardown_script",
    "teardown_holdout_live_stand",
]

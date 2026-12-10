"""H-P5 end-to-end tests: all 14 Type A handles, full 36-handle executor, H-P5-T01..T15,
real Group I GGUF token counters, live H07 Telegraf samples, and Group E history_gen compatibility.

All SSH/SFTP operations execute strictly against the in-process local ``asyncssh`` fixture server
(127.0.0.1:0) with zero remote VM connections and verified zero host write operations.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from stackhand.eval.history_gen import (
    AuthEventSpec,
    DatedFileSpec,
    ScenarioSpec,
    ScheduledJobSpec,
    generate_synthetic_history,
)
from stackhand.handles import (
    CATALOG,
    IMPLEMENTED_HANDLES,
    FileBoundary,
    HandleError,
    HandleExecutor,
    HostRuntimeContext,
    Observation,
    SourceFileBoundaries,
    WebAccessLogConfig,
    WebTargetConfig,
    available,
    load_source_observations,
)
from stackhand.handles.ssh import DirEntry, HostSession, TransportFailure
from stackhand.inference import load_text_token_counter

from ._ssh_fixture import FixtureHost, generate_test_cert_pem

FIXTURES_DIR = Path(__file__).parent / "fixtures"
H07_LIVE_SAMPLES_PATH = FIXTURES_DIR / "h07_live_samples.json"


def _jsonl(*records: dict[str, Any]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in records)


def _as_dict(val: Any) -> dict[str, Any]:
    assert isinstance(val, dict)
    return val


def _as_dict_list(val: Any) -> list[dict[str, Any]]:
    assert isinstance(val, list)
    for item in val:
        assert isinstance(item, dict)
    return val


def _unix(year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0) -> int:
    return int(datetime(year, month, day, hour, minute, second, tzinfo=UTC).timestamp())


def _cov(
    src: str,
    state: str,
    c_from: int,
    c_through: int,
    *,
    position: str | None = None,
    reason: str | None = None,
    site: str | None = None,
    input_id: str | None = None,
    timestamp: int | None = None,
    v: str = "1",
    extra_tags: dict[str, str] | None = None,
) -> dict[str, Any]:
    tags: dict[str, str] = {"kind": "event", "src": src, "v": v}
    if site is not None:
        tags["site"] = site
    if input_id is not None:
        tags["input"] = input_id
    if extra_tags:
        tags.update(extra_tags)
    fields: dict[str, Any] = {
        "record_class": "coverage",
        "state": state,
        "from": c_from,
        "through": c_through,
    }
    if position is not None:
        fields["position"] = position
    if reason is not None:
        fields["reason"] = reason
    return {
        "name": "coverage",
        "tags": tags,
        "fields": fields,
        "timestamp": timestamp if timestamp is not None else c_through,
    }


# ---------------------------------------------------------------------------
# H-P5-T01: Tag compositions (15 / 20 / 19 / 24) & 1C dump files via host
# ---------------------------------------------------------------------------


async def test_h_p5_t01_tag_compositions_and_1c_backup_files_via_host() -> None:
    """H-P5-T01: host=15, host+web=20, host+docker=19, host+web+docker=24; all executable; 1C dumps via host.backup_files."""
    executor = HandleExecutor()
    assert len(IMPLEMENTED_HANDLES) == 36 == len(CATALOG)

    h_only = available("local", ("host",))
    h_web = available("local", ("host", "web"))
    h_docker = available("local", ("host", "docker"))
    h_all = available("local", ("host", "web", "docker"))
    h_1c_db = available("local", ("host", "unsupported:1c", "unsupported:db"))

    assert len(h_only) == 15
    assert len(h_web) == 20
    assert len(h_docker) == 19
    assert len(h_all) == 24
    assert set(h_1c_db) == set(h_only)  # unsupported:1c / unsupported:db add 0 extra handles

    # Every single one of the 24 working handles (and 12 insp handles) is registered & executable
    for name in h_all:
        assert executor.is_implemented(name)
    assert set(h_all).issubset(executor.implemented_names)

    # Verify 1C dump files check works on a host tagged ["host", "unsupported:1c", "unsupported:db"] via host.backup_files
    snap_ts = _unix(2026, 10, 27, 7, 0, 0)
    dump_mtime = _unix(2026, 10, 27, 2, 15, 0)
    async with FixtureHost() as host:
        host.write_fixture_file(
            "/var/log/stackhand/backup_files.jsonl",
            _jsonl(
                {
                    "name": "backup_files",
                    "tags": {"kind": "snapshot", "src": "backup_files", "v": "1", "path": "/backup/1c"},
                    "fields": {
                        "status": "ok",
                        "file_count": 1,
                        "files_json": json.dumps(
                            [
                                {
                                    "name": "1c_buh_2026-10-27.dt",
                                    "path": "/backup/1c/1c_buh_2026-10-27.dt",
                                    "size_bytes": 524_288_000,
                                    "mtime": dump_mtime,
                                }
                            ]
                        ),
                    },
                    "timestamp": snap_ts,
                }
            ),
        )
        reader = host.make_reader()
        ctx = HostRuntimeContext(
            backup_paths=("/backup/1c",),
            clock=lambda: datetime(2026, 10, 27, 9, 0, 0, tzinfo=UTC),
        )
        res = await executor.execute(
            "host.backup_files",
            {},
            reader,
            ctx,
            role="local",
            tags=("host", "unsupported:1c", "unsupported:db"),
        )
        assert isinstance(res, Observation)
        assert res.observed_at == "2026-10-27T07:00:00Z"  # snapshot time, NOT SSH read time (09:00)
        assert res.period is None
        assert res.data[0]["directory"] == "/backup/1c"
        assert res.data[0]["file_count"] == 1
        files = _as_dict_list(res.data[0]["files"])
        assert files[0]["name"] == "1c_buh_2026-10-27.dt"
        assert host.write_operations == []


# ---------------------------------------------------------------------------
# H-P5-T02: web.cert_expiry and host.ssh_access via HandleExecutor on E benchmarks
# ---------------------------------------------------------------------------


async def test_h_p5_t02_cert_expiry_and_ssh_access_via_catalog_executor() -> None:
    """H-P5-T02: shop.test has 7 days left regardless of spare cert; Anna permitted without logins, Igor's past login does not grant access."""
    executor = HandleExecutor()
    active_cert = generate_test_cert_pem(
        "shop.test",
        datetime(2026, 10, 1, 12, 0, 0, tzinfo=UTC),
        datetime(2026, 11, 3, 12, 0, 0, tzinfo=UTC),
    )
    spare_cert = generate_test_cert_pem(
        "shop.test-spare",
        datetime(2026, 10, 1, 12, 0, 0, tzinfo=UTC),
        datetime(2027, 11, 3, 12, 0, 0, tzinfo=UTC),
    )

    async with FixtureHost() as host:
        host.write_fixture_file("/etc/ssl/certs/shop.test.pem", active_cert)
        host.write_fixture_file("/etc/ssl/certs/shop.test.spare.pem", spare_cert)

        # SSH access: Anna is active with key (never logged in); Igor's account is locked & key removed
        host.exact_commands["/usr/sbin/sshd -T"] = (
            0,
            "permitrootlogin no\npubkeyauthentication yes\npasswordauthentication no\nauthorizedkeysfile .ssh/authorized_keys\n",
            "",
        )
        host.write_fixture_file(
            "/etc/passwd",
            (
                "root:x:0:0:root:/root:/bin/bash\n"
                "anna:x:1001:1001:Anna:/home/anna:/bin/bash\n"
                "igor:x:1002:1002:Igor:/home/igor:/bin/bash\n"
            ),
        )
        host.write_fixture_file("/etc/group", "root:x:0:\nanna:x:1001:\nigor:x:1002:\n")
        host.write_fixture_file(
            "/etc/shadow",
            "root:*:19000::::::\nanna:*:19000::::::\nigor:!$6$revoked:19000::::::\n",
        )
        host.write_fixture_file(
            "/home/anna/.ssh/authorized_keys",
            "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAnnaKeyEBenchmark anna@corp\n",
        )
        # Historical auth log shows Igor logged in previously, while Anna has 0 logins
        t_start = _unix(2026, 10, 26, 12, 0, 0)
        t_end = _unix(2026, 10, 27, 12, 0, 0)
        host.write_fixture_file(
            "/var/log/stackhand/auth.jsonl",
            _jsonl(
                _cov("auth", "open", t_start, t_start, position="journald:c0"),
                {
                    "name": "auth_event",
                    "tags": {"kind": "event", "src": "auth", "v": "1"},
                    "fields": {
                        "result": "success",
                        "user": "igor",
                        "remote_ip": "10.0.5.9",
                        "method": "publickey",
                        "event_ts": _unix(2026, 10, 26, 18, 0, 0),
                        "cursor": "c-igor-1",
                    },
                    "timestamp": _unix(2026, 10, 26, 18, 0, 0),
                },
                _cov("auth", "advance", t_start, t_end, position="journald:c-igor-1"),
            ),
        )

        reader = host.make_reader()
        ctx = HostRuntimeContext(
            https_sites={"shop.test": "/etc/ssl/certs/shop.test.pem"},
            clock=lambda: datetime(2026, 10, 27, 12, 0, 0, tzinfo=UTC),
        )

        cert_res = await executor.execute(
            "web.cert_expiry",
            {"site": "shop.test", "as_of": "2026-10-27T12:00:00Z"},
            reader,
            ctx,
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(cert_res, Observation)
        assert len(cert_res.data) == 1
        assert cert_res.data[0]["site"] == "shop.test"
        assert cert_res.data[0]["remaining_days"] == 7
        assert cert_res.data[0]["remaining_seconds"] == 7 * 86400
        assert cert_res.data[0]["validity"] == "valid"

        ssh_res = await executor.execute(
            "host.ssh_access",
            {},
            reader,
            ctx,
            role="local",
            tags=("host",),
        )
        assert isinstance(ssh_res, Observation)
        accounts = {row["account"]: row["status"] for row in ssh_res.data}
        assert accounts == {"anna": "permitted"}  # Igor is revoked and excluded; Anna permitted with 0 past logins!

        # Contrast with historical auth events: Igor's past login remains in history, Anna has none
        auth_res = await executor.execute(
            "host.auth_events",
            {
                "window": {"start": "2026-10-26T12:00:00Z", "end": "2026-10-27T12:00:00Z"},
                "result": "success",
            },
            reader,
            ctx,
            role="local",
            tags=("host",),
        )
        assert isinstance(auth_res, Observation)
        assert [row["user"] for row in auth_res.data] == ["igor"]
        assert host.write_operations == []


# ---------------------------------------------------------------------------
# H-P5-T03: host.log_errors (priorities 0-3, rotation dedup, half-open end, partial coverage, default 24h, observed_units)
# ---------------------------------------------------------------------------


async def test_h_p5_t03_log_errors_dedup_priorities_and_partial_coverage() -> None:
    """H-P5-T03: import [08:00, 09:00) UTC -> 2 errors (last 08:31), dedup across rotated archive, prio 4 & 09:00 excluded; 08:15 partial coverage -> 1 error + warning."""
    executor = HandleExecutor()
    t0800 = _unix(2026, 10, 27, 8, 0, 0)
    t0810 = _unix(2026, 10, 27, 8, 10, 0)
    t0815 = _unix(2026, 10, 27, 8, 15, 0)
    t0831 = _unix(2026, 10, 27, 8, 31, 0)
    t0840 = _unix(2026, 10, 27, 8, 40, 0)
    t0900 = _unix(2026, 10, 27, 9, 0, 0)
    t1000 = _unix(2026, 10, 27, 10, 0, 0)

    ev_0810 = {
        "name": "log_error",
        "tags": {"kind": "event", "src": "log_errors", "v": "1", "unit": "import"},
        "fields": {"unit": "import", "priority": 3, "event_ts": t0810, "cursor": "cur-0810", "message": "err1"},
        "timestamp": t0810,
    }
    ev_0831 = {
        "name": "log_error",
        "tags": {"kind": "event", "src": "log_errors", "v": "1", "unit": "import"},
        "fields": {"unit": "import", "priority": 3, "event_ts": t0831, "cursor": "cur-0831", "message": "err2"},
        "timestamp": t0831,
    }
    ev_0840_warn = {
        "name": "log_error",
        "tags": {"kind": "event", "src": "log_errors", "v": "1", "unit": "import"},
        "fields": {"unit": "import", "priority": 4, "event_ts": t0840, "cursor": "cur-0840", "message": "warn"},
        "timestamp": t0840,
    }
    ev_0900 = {
        "name": "log_error",
        "tags": {"kind": "event", "src": "log_errors", "v": "1", "unit": "import"},
        "fields": {"unit": "import", "priority": 3, "event_ts": t0900, "cursor": "cur-0900", "message": "err3"},
        "timestamp": t0900,
    }

    async with FixtureHost() as host:
        # Case A: Full coverage across Telegraf-rotated archive + active file with duplicate cursor cur-0831!
        host.write_fixture_file(
            f"/var/log/stackhand/log_errors.2026-10-27-{t0831}.jsonl",
            _jsonl(
                _cov("log_errors", "open", t0800, t0800, position="journald:c0"),
                ev_0810,
                ev_0831,
                _cov("log_errors", "advance", t0800, t0831, position="journald:cur-0831"),
            ),
        )
        host.write_fixture_file(
            "/var/log/stackhand/log_errors.jsonl",
            _jsonl(
                ev_0831,  # Rotation replay of exact same cursor!
                ev_0840_warn,  # Priority 4 warning -> MUST be excluded!
                ev_0900,  # Exact end boundary 09:00 -> MUST be excluded from [08:00, 09:00)!
                _cov("log_errors", "advance", t0831, t1000, position="journald:cur-0900"),
            ),
        )
        reader = host.make_reader()
        ctx = HostRuntimeContext(clock=lambda: datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC))

        res_full = await executor.execute(
            "host.log_errors",
            {
                "window": {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"},
                "unit": "import",
            },
            reader,
            ctx,
            role="local",
            tags=("host",),
        )
        assert isinstance(res_full, Observation)
        assert res_full.warnings == []
        assert res_full.data == [
            {
                "unit": "import",
                "priority": 3,
                "count": 2,
                "first": "2026-10-27T08:10:00Z",
                "last": "2026-10-27T08:31:00Z",
            }
        ]
        # Verify SFTP fetched BOTH rotated archive and active file
        opened_paths = {p for op, p in host.sftp_ops if op == "open"}
        assert f"/var/log/stackhand/log_errors.2026-10-27-{t0831}.jsonl" in opened_paths
        assert "/var/log/stackhand/log_errors.jsonl" in opened_paths

        # Next window [09:00, 10:00) includes the 09:00 event!
        res_next = await executor.execute(
            "host.log_errors",
            {
                "window": {"start": "2026-10-27T09:00:00Z", "end": "2026-10-27T10:00:00Z"},
                "unit": "import",
            },
            reader,
            ctx,
            role="local",
            tags=("host",),
        )
        assert isinstance(res_next, Observation)
        assert res_next.data == [
            {
                "unit": "import",
                "priority": 3,
                "count": 1,
                "first": "2026-10-27T09:00:00Z",
                "last": "2026-10-27T09:00:00Z",
            }
        ]

        # Default window (omitted -> last 24h up to clock 10:00Z)
        res_default = await executor.execute("host.log_errors", {}, reader, ctx, role="local", tags=("host",))
        assert isinstance(res_default, Observation)
        assert res_default.period is not None
        assert res_default.period.start == "2026-10-26T10:00:00Z"
        assert res_default.period.end == "2026-10-27T10:00:00Z"
        assert res_default.data[0]["count"] == 3  # 08:10, 08:31 (deduped), 09:00

        # Semantic check order: reversed window + unknown unit (with observed_units) -> window error FIRST, 0 SSH
        host.reset_audit()
        ctx_units = HostRuntimeContext(
            observed_units=frozenset({"import"}),
            clock=lambda: datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC),
        )
        err_win_first = await executor.execute(
            "host.log_errors",
            {
                "window": {"start": "2026-10-27T09:00:00Z", "end": "2026-10-27T08:00:00Z"},
                "unit": "nonexistent.service",
            },
            reader,
            ctx_units,
            role="local",
            tags=("host",),
        )
        assert isinstance(err_win_first, HandleError)
        assert err_win_first.code == "invalid-param"
        assert err_win_first.comment == "Начало окна должно быть раньше конца."
        assert host.auth_attempts == []

        # Valid window + unknown unit against explicit observed_units -> unit invalid-param
        err_unit = await executor.execute(
            "host.log_errors",
            {"unit": "nonexistent.service"},
            reader,
            ctx_units,
            role="local",
            tags=("host",),
        )
        assert isinstance(err_unit, HandleError)
        assert err_unit.code == "invalid-param"
        assert "наблюдаемой службы" in err_unit.comment
        assert host.auth_attempts == []

    # Case B: Partial coverage starting only at 08:15 -> 1 error (08:31) + coverage warning
    async with FixtureHost() as host_partial:
        host_partial.write_fixture_file(
            "/var/log/stackhand/log_errors.jsonl",
            _jsonl(
                _cov("log_errors", "open", t0815, t0815, position="journald:c0815"),
                ev_0831,
                _cov("log_errors", "advance", t0815, t0900, position="journald:cur-0831"),
            ),
        )
        res_partial = await executor.execute(
            "host.log_errors",
            {
                "window": {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"},
                "unit": "import",
            },
            host_partial.make_reader(),
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(res_partial, Observation)
        assert res_partial.period is not None
        assert res_partial.period.start == "2026-10-27T08:00:00Z"
        assert res_partial.period.end == "2026-10-27T09:00:00Z"
        assert res_partial.data == [
            {
                "unit": "import",
                "priority": 3,
                "count": 1,
                "first": "2026-10-27T08:31:00Z",
                "last": "2026-10-27T08:31:00Z",
            }
        ]
        joined_warns = " ".join(res_partial.warnings)
        assert "2026-10-27T08:15:00Z" in joined_warns
        assert "2026-10-27T08:00:00Z" in joined_warns


async def test_distinct_events_same_ts_text_and_uncertain_cross_file_repeats() -> None:
    """Inv 4: two distinct events with identical timestamp/text in same file are both kept; cross-file identical event without source_pos warns."""
    executor = HandleExecutor()
    t0800 = _unix(2026, 10, 27, 8, 0, 0)
    t0820 = _unix(2026, 10, 27, 8, 20, 0)
    t0900 = _unix(2026, 10, 27, 9, 0, 0)

    same_event_no_pos = {
        "name": "log_error",
        "tags": {"kind": "event", "src": "log_errors", "v": "1", "unit": "import"},
        "fields": {"unit": "import", "priority": 3, "event_ts": t0820, "message": "identical error text"},
        "timestamp": t0820,
    }

    async with FixtureHost() as host:
        # Two identical events in the SAME file without source_pos -> both kept cleanly, no uncertainty warning
        host.write_fixture_file(
            "/var/log/stackhand/log_errors.jsonl",
            _jsonl(
                _cov("log_errors", "open", t0800, t0800, position="p0"),
                same_event_no_pos,
                same_event_no_pos,
                _cov("log_errors", "advance", t0800, t0900, position="p2"),
            ),
        )
        res_same_file = await executor.execute(
            "host.log_errors",
            {"window": {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"}},
            host.make_reader(),
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(res_same_file, Observation)
        assert res_same_file.data[0]["count"] == 2
        assert res_same_file.warnings == []

        # Identical event without source_pos spanning archive + active -> uncertainty warning emitted!
        host.write_fixture_file(
            f"/var/log/stackhand/log_errors.2026-10-27-{t0820}.jsonl",
            _jsonl(
                _cov("log_errors", "open", t0800, t0800, position="p0"),
                same_event_no_pos,
                _cov("log_errors", "advance", t0800, t0820, position="p1"),
            ),
        )
        host.write_fixture_file(
            "/var/log/stackhand/log_errors.jsonl",
            _jsonl(
                same_event_no_pos,
                _cov("log_errors", "advance", t0820, t0900, position="p2"),
            ),
        )
        res_uncertain = await executor.execute(
            "host.log_errors",
            {"window": {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"}},
            host.make_reader(),
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(res_uncertain, Observation)
        assert any("происхождение повтора не доказано" in w for w in res_uncertain.warnings)


# ---------------------------------------------------------------------------
# H-P5-T04: Empty web site log with advance timestamp == end (full) vs 07:40 (partial)
# ---------------------------------------------------------------------------


async def test_h_p5_t04_web_errors_advance_at_window_end_and_partial_gap() -> None:
    """H-P5-T04: advance at timestamp==08:00 confirms zero for [07:00, 08:00); advance only to 07:40 flags 07:40-08:00 in warnings."""
    executor = HandleExecutor()
    t0700 = _unix(2026, 10, 27, 7, 0, 0)
    t0740 = _unix(2026, 10, 27, 7, 40, 0)
    t0800 = _unix(2026, 10, 27, 8, 0, 0)
    window = {"start": "2026-10-27T07:00:00Z", "end": "2026-10-27T08:00:00Z"}

    async with FixtureHost() as host:
        # 1. Full hour confirmed by advance recorded AT 08:00 (timestamp == end)
        host.write_fixture_file(
            "/var/log/stackhand/web_errors.jsonl",
            _jsonl(
                _cov("web_errors", "open", t0700, t0700, position="file-17@0", site="portal", input_id="front"),
                _cov(
                    "web_errors",
                    "advance",
                    t0700,
                    t0800,
                    position="file-17@0",
                    site="portal",
                    input_id="front",
                    timestamp=t0800,
                ),
            ),
        )
        res_full = await executor.execute(
            "web.errors",
            {"window": window},
            host.make_reader(),
            HostRuntimeContext(),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_full, Observation)
        assert res_full.data == []
        assert res_full.warnings == []
        assert res_full.period is not None and res_full.period.start == window["start"]

        # 2. Coverage stops at 07:40 -> zero confirmed to 07:40, last 20 minutes flagged in warnings
        host.write_fixture_file(
            "/var/log/stackhand/web_errors.jsonl",
            _jsonl(
                _cov("web_errors", "open", t0700, t0700, position="file-17@0", site="portal", input_id="front"),
                _cov(
                    "web_errors",
                    "advance",
                    t0700,
                    t0740,
                    position="file-17@0",
                    site="portal",
                    input_id="front",
                    timestamp=t0740,
                ),
            ),
        )
        res_part = await executor.execute(
            "web.errors",
            {"window": window},
            host.make_reader(),
            HostRuntimeContext(),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_part, Observation)
        assert res_part.data == []
        joined = " ".join(res_part.warnings)
        assert "2026-10-27T07:00:00Z" in joined
        assert "2026-10-27T07:40:00Z" in joined
        assert "2026-10-27T08:00:00Z" in joined


# ---------------------------------------------------------------------------
# H-P5-T05: Covered zero matches for both history (A) and excerpt (B)
# ---------------------------------------------------------------------------


async def test_h_p5_t05_covered_zero_matches_history_and_excerpt() -> None:
    """H-P5-T05: fully covered quiet log yields data=[] + period for history, and source+window+lines=[] for excerpt."""
    executor = HandleExecutor()
    t0700 = _unix(2026, 10, 27, 7, 0, 0)
    t0800 = _unix(2026, 10, 27, 8, 0, 0)
    window = {"start": "2026-10-27T07:00:00Z", "end": "2026-10-27T08:00:00Z"}

    async with FixtureHost() as host:
        host.write_fixture_file(
            "/var/log/stackhand/log_errors.jsonl",
            _jsonl(
                _cov("log_errors", "open", t0700, t0700, position="journald:eof"),
                _cov("log_errors", "advance", t0700, t0800, position="journald:eof"),
            ),
        )
        host.write_fixture_file(
            "/var/log/app.log",
            "2026-10-27T07:10:00Z INFO healthy\n2026-10-27T07:50:00Z INFO still ok\n",
        )
        reader = host.make_reader()
        ctx = HostRuntimeContext(clock=lambda: datetime(2026, 10, 27, 8, 5, 0, tzinfo=UTC))

        hist = await executor.execute(
            "host.log_errors",
            {"window": window, "unit": "billing.service"},
            reader,
            ctx,
            role="local",
            tags=("host",),
        )
        assert isinstance(hist, Observation)
        assert hist.data == []
        assert hist.warnings == []
        assert hist.period is not None
        assert hist.period.start == window["start"]
        assert hist.period.end == window["end"]

        exc = await executor.execute(
            "host.log_excerpt",
            {"filter": "CRITICAL_FATAL", "window": window, "max_lines": 10, "path": "/var/log/app.log"},
            reader,
            ctx,
            role="local",
            tags=("host",),
        )
        assert isinstance(exc, Observation)
        assert exc.observed_at == "2026-10-27T08:05:00Z"
        assert exc.data == [{"source": "/var/log/app.log", "window": window, "lines": []}]


# ---------------------------------------------------------------------------
# H-P5-T06: Pre-install (with boundaries & install_started_at), beyond retention, and absent GPU -> no-data-for-period
# ---------------------------------------------------------------------------


async def test_h_p5_t06_no_data_pre_install_retention_and_gpu_absent() -> None:
    """H-P5-T06: period before install / beyond retention / absent GPU -> no-data-for-period with earliest date when known."""
    executor = HandleExecutor()
    t_old = _unix(2026, 9, 15, 10, 0, 0)
    t_new = _unix(2026, 10, 8, 12, 0, 0)

    old_cpu_line = _jsonl(
        {
            "name": "cpu",
            "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1", "installation_id": "inst-old"},
            "fields": {"usage_idle": 50.0},
            "timestamp": t_old,
        }
    )
    new_cpu_line = _jsonl(
        {
            "name": "cpu",
            "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1", "installation_id": "inst-new"},
            "fields": {"usage_idle": 75.0},
            "timestamp": t_new,
        }
    )

    async with FixtureHost() as host:
        combined_cpu = old_cpu_line + new_cpu_line
        host.write_fixture_file("/var/log/stackhand/cpu.jsonl", combined_cpu)
        # Also write process.jsonl without GPU fields to verify host.process_top(gpu) -> no-data-for-period
        host.write_fixture_file(
            "/var/log/stackhand/process.jsonl",
            _jsonl(
                {
                    "name": "procstat",
                    "tags": {"kind": "metric", "src": "process", "v": "1", "process_name": "worker"},
                    "fields": {"pid": 100, "created_at": 1700000000, "cpu_usage": 15.0, "memory_rss": 4096},
                    "timestamp": t_new,
                }
            ),
        )
        reader = host.make_reader()

        # 1. Pre-install boundary filtering via installation_file_boundaries + installation_id + install_started_at
        old_bytes = old_cpu_line.encode("utf-8")
        pre_bound = SourceFileBoundaries(
            src="cpu",
            active_path="/var/log/stackhand/cpu.jsonl",
            active=FileBoundary(
                path="/var/log/stackhand/cpu.jsonl",
                exists=True,
                size_bytes=len(old_bytes),
                content_sha256=hashlib.sha256(old_bytes).hexdigest(),
            ),
        )
        ctx_reinstalled = HostRuntimeContext(
            installation_id="inst-new",
            install_started_at=datetime(2026, 10, 8, 0, 0, 0, tzinfo=UTC),
            installation_file_boundaries={"cpu": pre_bound},
        )
        res_pre_install = await executor.execute(
            "host.load_profile",
            {
                "resource": "cpu",
                "window": {"start": "2026-09-01T00:00:00Z", "end": "2026-09-30T00:00:00Z"},
                "step": "day",
            },
            reader,
            ctx_reinstalled,
            role="local",
            tags=("host",),
        )
        assert isinstance(res_pre_install, HandleError)
        assert res_pre_install.code == "no-data-for-period"
        assert "2026-10-08T12:00:00Z" in res_pre_install.comment

        # 2. Period beyond retention (August) -> no-data-for-period naming earliest surviving date
        res_old_window = await executor.execute(
            "host.load_peaks",
            {
                "resource": "cpu",
                "threshold_pct": 80,
                "window": {"start": "2026-08-01T00:00:00Z", "end": "2026-08-02T00:00:00Z"},
            },
            reader,
            ctx_reinstalled,
            role="local",
            tags=("host",),
        )
        assert isinstance(res_old_window, HandleError)
        assert res_old_window.code == "no-data-for-period"
        assert "2026-10-08T12:00:00Z" in res_old_window.comment

        # 3. GPU absent (no gpu.jsonl, no process GPU metrics) -> no-data-for-period (NEVER 0% or CPU fallback!)
        win_oct = {"start": "2026-10-08T11:00:00Z", "end": "2026-10-08T13:00:00Z"}
        gpu_calls: list[tuple[str, dict[str, Any]]] = [
            ("host.load_profile", {"resource": "gpu", "window": win_oct, "step": "hour"}),
            ("host.load_peaks", {"resource": "gpu", "threshold_pct": 50, "window": win_oct}),
            ("host.process_top", {"resource": "gpu", "window": win_oct}),
        ]
        for handle_name, args in gpu_calls:
            res_gpu = await executor.execute(handle_name, args, reader, HostRuntimeContext(), role="local", tags=("host",))
            assert isinstance(res_gpu, HandleError), f"{handle_name} expected no-data-for-period, got {res_gpu}"
            assert res_gpu.code == "no-data-for-period"
            assert "неизвестна" in res_gpu.comment


# ---------------------------------------------------------------------------
# H-P5-T07: Mandatory source permission-denied vs source-missing
# ---------------------------------------------------------------------------


async def test_h_p5_t07_mandatory_source_permission_denied_and_missing() -> None:
    """H-P5-T07: denied mandatory source -> infra/permission-denied; missing mandatory source -> infra/source-missing."""
    executor = HandleExecutor()
    window = {"start": "2026-10-27T07:00:00Z", "end": "2026-10-27T08:00:00Z"}

    async with FixtureHost() as host:
        host.write_fixture_file("/var/log/stackhand/cpu.jsonl", "{}\n")
        host.denied_open_paths.add("/var/log/stackhand/cpu.jsonl")
        reader = host.make_reader()

        res_denied = await executor.execute(
            "host.load_profile",
            {"resource": "cpu", "window": window, "step": "hour"},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(res_denied, HandleError)
        assert res_denied.code == "infra"
        assert res_denied.subcode == "permission-denied"

        # Mandatory source removed (mem.jsonl does not exist) -> infra/source-missing
        res_missing = await executor.execute(
            "host.load_profile",
            {"resource": "mem", "window": window, "step": "hour"},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(res_missing, HandleError)
        assert res_missing.code == "infra"
        assert res_missing.subcode == "source-missing"


# ---------------------------------------------------------------------------
# H-P5-T08: host.load_profile exact stats (avg=60, p95=96, max=100), empty groups, timezone grouping
# ---------------------------------------------------------------------------


async def test_h_p5_t08_load_profile_stats_empty_groups_and_tz_grouping() -> None:
    """H-P5-T08: CPU [20,40,60,80,100]% -> avg=60.0, p95=96.0, max=100.0; empty group unestimated; +03:00 vs mixed->UTC."""
    executor = HandleExecutor()
    # 5 observations in UTC hour 08 (which is hour 11 in UTC+03:00!): 20, 40, 60, 80, 100 %
    usages = [20.0, 40.0, 60.0, 80.0, 100.0]
    base_ts = _unix(2026, 10, 27, 8, 0, 0)
    records = [
        {
            "name": "cpu",
            "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"},
            "fields": {"usage_idle": 100.0 - u},
            "timestamp": base_ts + idx * 300,
        }
        for idx, u in enumerate(usages)
    ]

    async with FixtureHost() as host:
        host.write_fixture_file("/var/log/stackhand/cpu.jsonl", _jsonl(*records))
        reader = host.make_reader()

        # 1. UTC window [08:00Z, 10:00Z) -> hour "08" has exact 60/96/100; hour "09" is empty (None, NEVER 0!)
        res_utc = await executor.execute(
            "host.load_profile",
            {
                "resource": "cpu",
                "window": {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T10:00:00Z"},
                "step": "hour",
            },
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(res_utc, Observation)
        prof = res_utc.data[0]
        assert prof["grouping_tz"] == "UTC"
        groups = {g["bucket"]: g for g in _as_dict_list(prof["groups"])}
        assert groups["08"]["avg_pct"] == 60.0
        assert groups["08"]["p95_pct"] == 96.0
        assert groups["08"]["max_pct"] == 100.0
        assert groups["08"]["sample_count"] == 5
        assert groups["09"]["sample_count"] == 0
        assert groups["09"]["avg_pct"] is None
        assert groups["09"]["p95_pct"] is None
        assert groups["09"]["max_pct"] is None

        # 2. Same non-zero fixed offset (+03:00 on both bounds) -> groups by UTC+03:00 (hour "11"!)
        res_msk = await executor.execute(
            "host.load_profile",
            {
                "resource": "cpu",
                "window": {"start": "2026-10-27T11:00:00+03:00", "end": "2026-10-27T13:00:00+03:00"},
                "step": "hour",
            },
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(res_msk, Observation)
        prof_msk = res_msk.data[0]
        assert prof_msk["grouping_tz"] == "UTC+03:00"
        groups_msk = {g["bucket"]: g for g in _as_dict_list(prof_msk["groups"])}
        assert groups_msk["11"]["avg_pct"] == 60.0
        assert groups_msk["11"]["p95_pct"] == 96.0
        assert groups_msk["12"]["avg_pct"] is None

        # 3. Different offsets (+03:00 and +02:00) -> falls back to UTC grouping!
        res_mixed = await executor.execute(
            "host.load_profile",
            {
                "resource": "cpu",
                "window": {"start": "2026-10-27T11:00:00+03:00", "end": "2026-10-27T12:00:00+02:00"},
                "step": "hour",
            },
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(res_mixed, Observation)
        assert res_mixed.data[0]["grouping_tz"] == "UTC"
        groups_mix = {g["bucket"]: g for g in _as_dict_list(res_mixed.data[0]["groups"])}
        assert groups_mix["08"]["avg_pct"] == 60.0


# ---------------------------------------------------------------------------
# H-P5-T09: Disk IO for host.process_top (200_000 B/s > 0 B/s > None) and host.load_profile (40%)
# ---------------------------------------------------------------------------


async def test_h_p5_t09_disk_io_process_top_and_load_profile() -> None:
    """H-P5-T09: 300 s delta (+30M read + 30M write) -> 200_000 B/s above constant old proc (0 B/s); single sample -> None; io_time +120_000 ms -> 40.0%."""
    executor = HandleExecutor()
    t1 = _unix(2026, 10, 27, 8, 0, 0)
    t2 = t1 + 300
    t3 = t2 + 300
    window = {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"}

    proc_records = [
        # Old process: read 50 GB previously, constant across 300 s -> 0.0 B/s
        {
            "name": "procstat",
            "tags": {"kind": "metric", "src": "process", "v": "1", "process_name": "old-daemon"},
            "fields": {
                "pid": 100,
                "created_at": 1700000001,
                "cpu_usage": 1.0,
                "memory_rss": 10_000_000,
                "disk_read_bytes": 50_000_000_000,
                "disk_write_bytes": 1_000_000_000,
            },
            "timestamp": t1,
        },
        {
            "name": "procstat",
            "tags": {"kind": "metric", "src": "process", "v": "1", "process_name": "old-daemon"},
            "fields": {
                "pid": 100,
                "created_at": 1700000001,
                "cpu_usage": 1.0,
                "memory_rss": 10_000_000,
                "disk_read_bytes": 50_000_000_000,
                "disk_write_bytes": 1_000_000_000,
            },
            "timestamp": t2,
        },
        # Young process: +30_000_000 read and +30_000_000 write in 300 s -> 200_000.0 B/s
        {
            "name": "procstat",
            "tags": {"kind": "metric", "src": "process", "v": "1", "process_name": "young-importer"},
            "fields": {
                "pid": 200,
                "created_at": 1793000100,
                "cpu_usage": 15.0,
                "memory_rss": 20_000_000,
                "disk_read_bytes": 1_000_000,
                "disk_write_bytes": 500_000,
            },
            "timestamp": t1,
        },
        {
            "name": "procstat",
            "tags": {"kind": "metric", "src": "process", "v": "1", "process_name": "young-importer"},
            "fields": {
                "pid": 200,
                "created_at": 1793000100,
                "cpu_usage": 15.0,
                "memory_rss": 20_000_000,
                "disk_read_bytes": 31_000_000,
                "disk_write_bytes": 30_500_000,
            },
            "timestamp": t2,
        },
        # Reused PID 200 with NEW created_at -> single sample -> speed MUST be unknown (None)!
        {
            "name": "procstat",
            "tags": {"kind": "metric", "src": "process", "v": "1", "process_name": "young-importer"},
            "fields": {
                "pid": 200,
                "created_at": 1793000999,
                "cpu_usage": 5.0,
                "memory_rss": 5_000_000,
                "disk_read_bytes": 500_000,
                "disk_write_bytes": 500_000,
            },
            "timestamp": t3,
        },
    ]

    diskio_records = [
        {
            "name": "diskio",
            "tags": {"kind": "metric", "src": "diskio", "v": "1", "name": "vda"},
            "fields": {"io_time": 10_000, "read_bytes": 0, "write_bytes": 0},
            "timestamp": t1,
        },
        {
            "name": "diskio",
            "tags": {"kind": "metric", "src": "diskio", "v": "1", "name": "vda"},
            "fields": {"io_time": 130_000, "read_bytes": 30_000_000, "write_bytes": 30_000_000},
            "timestamp": t2,
        },
    ]

    async with FixtureHost() as host:
        host.write_fixture_file("/var/log/stackhand/process.jsonl", _jsonl(*proc_records))
        host.write_fixture_file("/var/log/stackhand/diskio.jsonl", _jsonl(*diskio_records))
        reader = host.make_reader()

        top = await executor.execute(
            "host.process_top",
            {"resource": "disk_io", "window": window},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(top, Observation)
        assert len(top.data) == 3
        # Order: young-importer (200_000.0) > old-daemon (0.0) > new instance of pid 200 (None)
        assert top.data[0]["process_name"] == "young-importer"
        assert top.data[0]["created_at"] == 1793000100
        assert top.data[0]["bytes_per_sec"] == 200_000.0
        assert top.data[1]["process_name"] == "old-daemon"
        assert top.data[1]["bytes_per_sec"] == 0.0
        assert top.data[2]["pid"] == 200
        assert top.data[2]["created_at"] == 1793000999
        assert top.data[2]["bytes_per_sec"] is None
        assert any("скорость disk_io не определена" in w for w in top.warnings)

        prof = await executor.execute(
            "host.load_profile",
            {"resource": "disk_io", "window": window, "step": "hour"},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(prof, Observation)
        assert len(prof.data) == 1
        assert prof.data[0]["device"] == "vda"
        g08 = {g["bucket"]: g for g in _as_dict_list(prof.data[0]["groups"])}["08"]
        assert g08["avg_pct"] == 40.0
        assert g08["p95_pct"] == 40.0
        assert g08["max_pct"] == 40.0

        # Also verify host.load_peaks(disk_io) catches the 40% > 30% peak for vda
        peaks = await executor.execute(
            "host.load_peaks",
            {"resource": "disk_io", "threshold_pct": 30, "window": window},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(peaks, Observation)
        assert len(peaks.data) == 1
        assert peaks.data[0]["device"] == "vda"
        assert peaks.data[0]["avg_pct"] == 40.0


# ---------------------------------------------------------------------------
# H-P5-T10: Corrupt JSON line & unsupported version v="99" mid-series
# ---------------------------------------------------------------------------


async def test_h_p5_t10_corrupt_line_and_unsupported_version_preserve_valid_data() -> None:
    """H-P5-T10: corrupt line + unsupported v='99' keep valid points, warn with region, NEVER turn gaps into 0."""
    executor = HandleExecutor()
    t0 = _unix(2026, 10, 27, 8, 0, 0)
    raw_content = (
        json.dumps(
            {
                "name": "cpu",
                "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"},
                "fields": {"usage_idle": 40.0},  # 60%
                "timestamp": t0,
            }
        )
        + "\n"
        + "{corrupt json line without closing brace\n"
        + json.dumps(
            {
                "name": "cpu",
                "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "99"},
                "fields": {"usage_idle": 0.0},
                "timestamp": t0 + 600,
            }
        )
        + "\n"
        + json.dumps(
            {
                "name": "cpu",
                "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"},
                "fields": {"usage_idle": 20.0},  # 80%
                "timestamp": t0 + 900,
            }
        )
        + "\n"
    )

    async with FixtureHost() as host:
        host.write_fixture_file("/var/log/stackhand/cpu.jsonl", raw_content)
        res = await executor.execute(
            "host.load_profile",
            {
                "resource": "cpu",
                "window": {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"},
                "step": "hour",
            },
            host.make_reader(),
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(res, Observation)
        g08 = {g["bucket"]: g for g in _as_dict_list(res.data[0]["groups"])}["08"]
        # Only the two valid samples (60% and 80%) are averaged -> 70.0% (NOT diluted with 0%!)
        assert g08["sample_count"] == 2
        assert g08["avg_pct"] == 70.0
        assert g08["max_pct"] == 80.0
        warns_text = "\n".join(res.warnings)
        assert "Некорректный JSON" in warns_text
        assert "v='99'" in warns_text
        assert "2026-10-27T08:10:00Z" in warns_text  # exact affected timestamp of unsupported v='99'


# ---------------------------------------------------------------------------
# H-P5-T11: Volumes usage growth (1 GiB/day, forecast 14.0 days) vs gap / resize / single snapshot
# ---------------------------------------------------------------------------


async def test_h_p5_t11_volumes_usage_growth_forecast_and_exclusions() -> None:
    """H-P5-T11: 100 GiB volume, 72->86 GiB continuously over 14 days -> 1 GiB/day & 14.0 days forecast; gap/resize/single -> no forecast + reason."""
    executor = HandleExecutor()
    gib = 1024**3
    cap = 100 * gib
    start_ts = _unix(2026, 10, 13, 0, 0, 0)
    # 337 hourly snapshots: k=0 (72 GiB) .. k=336 (86 GiB, exact 14.0 days later), window ends at +60s
    window = {"start": "2026-10-13T00:00:00Z", "end": "2026-10-27T00:01:00Z"}

    full_records = []
    for k in range(337):
        ts = start_ts + k * 3600
        used = round((72.0 + (14.0 * k / 336.0)) * gib)
        free = cap - used
        full_records.append(
            {
                "name": "disk",
                "tags": {"kind": "metric", "src": "volumes", "v": "1", "path": "/data", "device": "vdb1", "fstype": "ext4"},
                "fields": {"total": cap, "used": used, "free": free, "used_percent": 100.0 * used / cap},
                "timestamp": ts,
            }
        )

    async with FixtureHost() as host:
        # 1. Continuous 14-day series -> exact 1 GiB/day and 14.0 days forecast!
        host.write_fixture_file("/var/log/stackhand/volumes.jsonl", _jsonl(*full_records))
        reader = host.make_reader()

        res_ok = await executor.execute(
            "host.volumes_usage", {"window": window}, reader, HostRuntimeContext(), role="local", tags=("host",)
        )
        assert isinstance(res_ok, Observation)
        assert len(res_ok.data) == 1
        vol = res_ok.data[0]
        assert vol["mountpoint"] == "/data"
        assert vol["capacity_bytes"] == cap
        assert vol["used_bytes"] == 86 * gib
        assert vol["free_bytes"] == 14 * gib
        assert vol["observation_horizon_days"] == 14.0
        assert vol["growth_bytes_per_day"] == float(gib)
        assert vol["forecast_days"] == 14.0
        assert vol["forecast_full_at"] == "2026-11-10T00:00:00Z"
        assert vol["forecast_unavailable_reason"] is None

        # 2. Series with a 6-hour gap in the middle -> measurements kept, NO forecast, clear reason!
        gapped = [r for idx, r in enumerate(full_records) if not (100 <= idx <= 105)]
        host.write_fixture_file("/var/log/stackhand/volumes.jsonl", _jsonl(*gapped))
        res_gap = await executor.execute(
            "host.volumes_usage", {"window": window}, reader, HostRuntimeContext(), role="local", tags=("host",)
        )
        assert isinstance(res_gap, Observation)
        assert res_gap.data[0]["used_bytes"] == 86 * gib
        assert res_gap.data[0]["free_bytes"] == 14 * gib
        assert res_gap.data[0]["forecast_days"] is None
        assert res_gap.data[0]["forecast_full_at"] is None
        assert res_gap.data[0]["forecast_unavailable_reason"] is not None
        assert "разрыв" in str(res_gap.data[0]["forecast_unavailable_reason"]).lower()

        # 3. Capacity changed mid-window -> measurements kept, NO forecast, clear reason!
        resized: list[dict[str, Any]] = list(full_records)
        last_fields = _as_dict(resized[-1]["fields"])
        resized[-1] = {
            **resized[-1],
            "fields": {**last_fields, "total": 200 * gib, "free": 114 * gib},
        }
        host.write_fixture_file("/var/log/stackhand/volumes.jsonl", _jsonl(*resized))
        res_resized = await executor.execute(
            "host.volumes_usage", {"window": window}, reader, HostRuntimeContext(), role="local", tags=("host",)
        )
        assert isinstance(res_resized, Observation)
        assert res_resized.data[0]["capacity_bytes"] == 200 * gib
        assert res_resized.data[0]["forecast_days"] is None
        assert "ёмкость" in str(res_resized.data[0]["forecast_unavailable_reason"]).lower()

        # 4. Single snapshot -> 86 GiB used & 14 GiB free, NO forecast!
        host.write_fixture_file("/var/log/stackhand/volumes.jsonl", _jsonl(full_records[-1]))
        res_single = await executor.execute(
            "host.volumes_usage", {"window": window}, reader, HostRuntimeContext(), role="local", tags=("host",)
        )
        assert isinstance(res_single, Observation)
        assert res_single.data[0]["used_bytes"] == 86 * gib
        assert res_single.data[0]["free_bytes"] == 14 * gib
        assert res_single.data[0]["forecast_days"] is None
        assert res_single.data[0]["forecast_unavailable_reason"] is not None


# ---------------------------------------------------------------------------
# H-P5-T12: host.sched_jobs + host.backup_files (02:00 job, runs unknown, 12-day-old file)
# ---------------------------------------------------------------------------


async def test_h_p5_t12_sched_jobs_and_backup_files_limits() -> None:
    """H-P5-T12: 02:00 scheduled job with unknown runs + 12-day-old backup file -> schedule+limit+file age; daily_creation & restorability False; non-dir invalid-param."""
    executor = HandleExecutor()
    snap_ts = _unix(2026, 10, 27, 7, 0, 0)
    file_mtime = snap_ts - 12 * 86400  # exactly 12 days old!
    window = {"start": "2026-10-20T07:00:00Z", "end": "2026-10-27T07:00:00Z"}

    async with FixtureHost() as host:
        host.write_fixture_file(
            "/var/log/stackhand/jobs.jsonl",
            _jsonl(
                {
                    "name": "jobs",
                    "tags": {"kind": "snapshot", "src": "jobs", "v": "1"},
                    "fields": {
                        "jobs_count": 1,
                        "snapshot_complete": True,
                        "jobs_json": json.dumps(
                            [
                                {
                                    "name": "nightly-backup",
                                    "schedule": "0 2 * * *",
                                    "target": "/usr/local/bin/do-backup.sh",
                                    "source": "/etc/cron.d/backup",
                                }
                            ]
                        ),
                    },
                    "timestamp": snap_ts,
                }
            ),
        )
        # Note: job_runs.jsonl intentionally missing -> runs unknown, schedule MUST still return with warning!
        host.write_fixture_file(
            "/var/log/stackhand/backup_files.jsonl",
            _jsonl(
                {
                    "name": "backup_files",
                    "tags": {"kind": "snapshot", "src": "backup_files", "v": "1", "path": "/backup/db"},
                    "fields": {
                        "status": "ok",
                        "file_count": 1,
                        "files_json": json.dumps(
                            [
                                {
                                    "name": "db_2026-10-15.dump",
                                    "path": "/backup/db/db_2026-10-15.dump",
                                    "size_bytes": 10_485_760,
                                    "mtime": file_mtime,
                                }
                            ]
                        ),
                    },
                    "timestamp": snap_ts,
                }
            ),
        )
        reader = host.make_reader()
        ctx = HostRuntimeContext(
            backup_paths=("/backup/db",),
            clock=lambda: datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC),
        )

        sched = await executor.execute(
            "host.sched_jobs",
            {"window": window, "job": "nightly-backup"},
            reader,
            ctx,
            role="local",
            tags=("host",),
        )
        assert isinstance(sched, Observation)
        assert sched.period is not None and sched.period.start == window["start"]
        assert sched.observed_at is None
        row = sched.data[0]
        assert row["schedule_snapshot_at"] == "2026-10-27T07:00:00Z"
        assert _as_dict_list(row["scheduled_jobs"])[0]["schedule"] == "0 2 * * *"
        assert row["runs"] == []
        assert row["runs_coverage_complete"] is False
        assert any("job_runs" in w for w in sched.warnings)

        bfiles = await executor.execute(
            "host.backup_files",
            {},
            reader,
            ctx,
            role="local",
            tags=("host",),
        )
        assert isinstance(bfiles, Observation)
        assert bfiles.observed_at == "2026-10-27T07:00:00Z"  # snapshot time, NOT 10:00 read time
        assert bfiles.period is None
        brow = bfiles.data[0]
        assert brow["newest_file_age_days"] == 12.0
        assert brow["newest_file_mtime"] == "2026-10-15T07:00:00Z"
        assert brow["daily_creation_proven"] is False
        assert brow["restorability_proven"] is False

        # Explicit path matching a regular file inside snapshot metadata -> invalid-param ("тип каталога"), 0 extra FS stat
        err_not_dir = await executor.execute(
            "host.backup_files",
            {"path": "/backup/db/db_2026-10-15.dump"},
            reader,
            ctx,
            role="local",
            tags=("host",),
        )
        assert isinstance(err_not_dir, HandleError)
        assert err_not_dir.code == "invalid-param"
        assert err_not_dir.comment == "В path нужен путь к каталогу. Указанный объект не является каталогом."

        # Omitted path with empty passport backup_paths -> invalid-param ("каталог из паспорта") before SSH
        host.reset_audit()
        err_no_passport = await executor.execute(
            "host.backup_files",
            {},
            reader,
            HostRuntimeContext(backup_paths=()),
            role="local",
            tags=("host",),
        )
        assert isinstance(err_no_passport, HandleError)
        assert err_no_passport.code == "invalid-param"
        assert "нет каталога по умолчанию" in err_no_passport.comment
        assert host.auth_attempts == []

        # Unconfigured directory path -> infra/source-missing
        err_unconf = await executor.execute(
            "host.backup_files",
            {"path": "/backup/other"},
            reader,
            ctx,
            role="local",
            tags=("host",),
        )
        assert isinstance(err_unconf, HandleError)
        assert err_unconf.code == "infra"
        assert err_unconf.subcode == "source-missing"


# ---------------------------------------------------------------------------
# H-P5-T13: web.errors interrupted at midnight + web.access_excerpt for remainder of night
# ---------------------------------------------------------------------------


async def test_h_p5_t13_web_errors_midnight_gap_plus_access_excerpt() -> None:
    """H-P5-T13: web.errors stops at 00:00 after 241 errors; access_excerpt shows limited 5xx rows after 00:00 without whole-night count."""
    executor = HandleExecutor()
    t2200 = _unix(2026, 10, 26, 22, 0, 0)
    t0000 = _unix(2026, 10, 27, 0, 0, 0)
    night_window = {"start": "2026-10-26T22:00:00Z", "end": "2026-10-27T09:00:00Z"}
    after_midnight = {"start": "2026-10-27T00:00:00Z", "end": "2026-10-27T09:00:00Z"}

    web_records: list[dict[str, Any]] = [
        _cov("web_errors", "open", t2200, t2200, position="file-9@0", site="portal", input_id="access"),
    ]
    for i in range(241):
        ev_t = t2200 + 30 + i * 25
        web_records.append(
            {
                "name": "web_error",
                "tags": {"kind": "event", "src": "web_errors", "v": "1", "site": "portal", "input": "access"},
                "fields": {
                    "status": 502,
                    "url": "/api/checkout",
                    "method": "POST",
                    "event_ts": ev_t,
                    "source_pos": f"file-9@{i * 80}",
                },
                "timestamp": ev_t,
            }
        )
    web_records.append(
        _cov("web_errors", "advance", t2200, t0000, position="file-9@19280", site="portal", input_id="access")
    )
    web_records.append(
        _cov(
            "web_errors",
            "gap",
            t0000,
            t0000,
            reason="Сборщик остановился в полночь.",
            site="portal",
            input_id="access",
        )
    )

    access_lines = "\n".join(
        f'10.1.0.{i} - - [27/Oct/2026:01:{i:02d}:00 +0000] "POST /api/checkout HTTP/1.1" 502 150'
        for i in range(1, 8)
    ) + "\n"

    async with FixtureHost() as host:
        host.write_fixture_file("/var/log/stackhand/web_errors.jsonl", _jsonl(*web_records))
        host.write_fixture_file("/var/log/nginx/portal.access.log", access_lines)
        reader = host.make_reader()
        ctx = HostRuntimeContext(
            web_access_logs=(WebAccessLogConfig(path="/var/log/nginx/portal.access.log", site="portal"),),
            clock=lambda: datetime(2026, 10, 27, 9, 5, 0, tzinfo=UTC),
        )

        err_res = await executor.execute(
            "web.errors",
            {"window": night_window},
            reader,
            ctx,
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(err_res, Observation)
        assert err_res.period is not None and err_res.period.start == night_window["start"]
        assert len(err_res.data) == 1
        assert err_res.data[0]["site"] == "portal"
        assert err_res.data[0]["status"] == 502
        assert err_res.data[0]["count"] == 241
        assert err_res.data[0]["coverage_complete"] is False
        assert err_res.data[0]["covered_intervals"] == [
            {"start": "2026-10-26T22:00:00Z", "end": "2026-10-27T00:00:00Z"}
        ]
        joined_w = " ".join(err_res.warnings)
        assert "2026-10-27T00:00:00Z" in joined_w
        assert "2026-10-27T09:00:00Z" in joined_w

        exc_res = await executor.execute(
            "web.access_excerpt",
            {"filter": " 502 ", "window": after_midnight, "max_lines": 3},
            reader,
            ctx,
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(exc_res, Observation)
        assert exc_res.observed_at == "2026-10-27T09:05:00Z"
        assert exc_res.truncated is True  # 7 matching lines, max_lines=3 -> bounded excerpt, NOT full night total!
        assert exc_res.data[0]["site"] == "portal"
        assert exc_res.data[0]["window"] == after_midnight
        assert len(exc_res.data[0]["lines"]) == 3  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# H-P5-T14: Docker container ID change under same name + empty Engine + counter reset
# ---------------------------------------------------------------------------


async def test_h_p5_t14_docker_container_id_change_separates_history() -> None:
    """H-P5-T14: container ID change with same name separates events, resources, and counters; empty Engine n_containers=0 valid."""
    executor = HandleExecutor()
    t0 = _unix(2026, 10, 27, 8, 0, 0)
    t_end = _unix(2026, 10, 27, 9, 0, 0)
    window = {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"}
    cid_old = "aaaa1111aaaa1111"
    cid_new = "bbbb2222bbbb2222"

    ev_records = [
        _cov("container_events", "open", t0, t0, position=f"docker-events@{t0}"),
        {
            "name": "container_event",
            "tags": {"kind": "event", "src": "container_events", "v": "1", "container_name": "api"},
            "fields": {
                "container_id": cid_old,
                "container_name": "api",
                "action": "die",
                "event_ts": t0 + 300,
                "source_pos": "docker-events@1",
            },
            "timestamp": t0 + 300,
        },
        {
            "name": "container_event",
            "tags": {"kind": "event", "src": "container_events", "v": "1", "container_name": "api"},
            "fields": {
                "container_id": cid_new,
                "container_name": "api",
                "action": "create",
                "event_ts": t0 + 600,
                "source_pos": "docker-events@2",
            },
            "timestamp": t0 + 600,
        },
        {
            "name": "container_event",
            "tags": {"kind": "event", "src": "container_events", "v": "1", "container_name": "api"},
            "fields": {
                "container_id": cid_new,
                "container_name": "api",
                "action": "start",
                "event_ts": t0 + 605,
                "source_pos": "docker-events@3",
            },
            "timestamp": t0 + 605,
        },
        {
            "name": "container_event",
            "tags": {"kind": "event", "src": "container_events", "v": "1", "container_name": "api"},
            "fields": {
                "container_id": cid_new,
                "container_name": "api",
                "action": "restart",
                "event_ts": t0 + 900,
                "source_pos": "docker-events@4",
            },
            "timestamp": t0 + 900,
        },
        _cov("container_events", "advance", t0, t_end, position=f"docker-events@{t_end}"),
    ]

    res_records = [
        # Old container instance
        {
            "name": "docker_container_cpu",
            "tags": {"kind": "metric", "src": "container_resources", "v": "1", "container_id": cid_old, "container_name": "api"},
            "fields": {"usage_percent": 15.0},
            "timestamp": t0,
        },
        {
            "name": "docker_container_mem",
            "tags": {"kind": "metric", "src": "container_resources", "v": "1", "container_id": cid_old, "container_name": "api"},
            "fields": {"usage": 100_000_000},
            "timestamp": t0,
        },
        {
            "name": "docker_container_net",
            "tags": {"kind": "metric", "src": "container_resources", "v": "1", "container_id": cid_old, "container_name": "api"},
            "fields": {"rx_bytes": 1_000_000, "tx_bytes": 500_000},
            "timestamp": t0,
        },
        {
            "name": "docker_container_net",
            "tags": {"kind": "metric", "src": "container_resources", "v": "1", "container_id": cid_old, "container_name": "api"},
            "fields": {"rx_bytes": 1_300_000, "tx_bytes": 800_000},  # +300_000 / 300s = 1000 B/s
            "timestamp": t0 + 300,
        },
        # New container instance with SAME name "api" + counter reset mid-series
        {
            "name": "docker_container_cpu",
            "tags": {"kind": "metric", "src": "container_resources", "v": "1", "container_id": cid_new, "container_name": "api"},
            "fields": {"usage_percent": 85.0},
            "timestamp": t0 + 600,
        },
        {
            "name": "docker_container_mem",
            "tags": {"kind": "metric", "src": "container_resources", "v": "1", "container_id": cid_new, "container_name": "api"},
            "fields": {"usage": 500_000_000},
            "timestamp": t0 + 600,
        },
        {
            "name": "docker_container_net",
            "tags": {"kind": "metric", "src": "container_resources", "v": "1", "container_id": cid_new, "container_name": "api"},
            "fields": {"rx_bytes": 500_000, "tx_bytes": 100_000},
            "timestamp": t0 + 600,
        },
        {
            "name": "docker_container_net",
            "tags": {"kind": "metric", "src": "container_resources", "v": "1", "container_id": cid_new, "container_name": "api"},
            "fields": {"rx_bytes": 100_000, "tx_bytes": 20_000},  # counter reset (< previous)!
            "timestamp": t0 + 900,
        },
        {
            "name": "docker_container_net",
            "tags": {"kind": "metric", "src": "container_resources", "v": "1", "container_id": cid_new, "container_name": "api"},
            "fields": {"rx_bytes": 700_000, "tx_bytes": 320_000},  # +600_000 / 300s = 2000 B/s
            "timestamp": t0 + 1200,
        },
    ]

    async with FixtureHost() as host:
        host.write_fixture_file("/var/log/stackhand/container_events.jsonl", _jsonl(*ev_records))
        host.write_fixture_file("/var/log/stackhand/container_resources.jsonl", _jsonl(*res_records))
        reader = host.make_reader()

        ev_out = await executor.execute(
            "docker.container_events", {"window": window}, reader, HostRuntimeContext(), role="local", tags=("host", "docker")
        )
        assert isinstance(ev_out, Observation)
        assert len(ev_out.data) == 2  # Strictly separated by container_id!
        by_id_ev = {row["container_id"]: row for row in ev_out.data}
        assert by_id_ev[cid_old]["name"] == "api"
        assert by_id_ev[cid_old]["restart_count"] == 0  # die alone != restart
        assert by_id_ev[cid_new]["name"] == "api"
        assert by_id_ev[cid_new]["restart_count"] == 1  # explicit restart counted; old die NEVER bridges into new start!

        res_out = await executor.execute(
            "docker.container_resources", {"window": window}, reader, HostRuntimeContext(), role="local", tags=("host", "docker")
        )
        assert isinstance(res_out, Observation)
        assert len(res_out.data) == 2
        by_id_res = {str(row["container_id"]): row for row in res_out.data}
        assert _as_dict(by_id_res[cid_old]["cpu"])["avg_pct"] == 15.0
        assert _as_dict(by_id_res[cid_old]["net"])["rx_bytes_per_sec"] == 1000.0
        assert _as_dict(by_id_res[cid_new]["cpu"])["avg_pct"] == 85.0
        assert _as_dict(by_id_res[cid_new]["net"])["rx_bytes_per_sec"] == 2000.0
        assert _as_dict(by_id_res[cid_new]["net"])["counter_resets"] == 2
        assert any("сброс накопительных счётчиков" in w for w in res_out.warnings)

        # Empty Docker Engine (n_containers=0) -> valid empty Observation(data=[], period=window)
        host.write_fixture_file(
            "/var/log/stackhand/container_resources.jsonl",
            _jsonl(
                {
                    "name": "docker",
                    "tags": {"kind": "metric", "src": "container_resources", "v": "1"},
                    "fields": {"n_containers": 0, "n_containers_running": 0},
                    "timestamp": t0,
                }
            ),
        )
        empty_eng = await executor.execute(
            "docker.container_resources", {"window": window}, reader, HostRuntimeContext(), role="local", tags=("host", "docker")
        )
        assert isinstance(empty_eng, Observation)
        assert empty_eng.data == []
        assert empty_eng.period is not None


# ---------------------------------------------------------------------------
# Extra invariants: archive retention caps (7 vs 31) & web.probes failures vs gaps
# ---------------------------------------------------------------------------


async def test_archive_retention_caps_and_dual_archive_naming() -> None:
    """Retention cap enforces <=7 archives for process/container_resources and <=31 for others, reading both naming conventions."""
    t_base = _unix(2026, 10, 1, 0, 0, 0)
    async with FixtureHost() as host:
        # Write 10 rotated archives for `process` (cap is 7 -> oldest 3 MUST NOT be loaded!)
        for idx in range(1, 11):
            ts = t_base + (11 - idx) * 86400  # .1 is newest, .10 is oldest
            host.write_fixture_file(
                f"/var/log/stackhand/process.jsonl.{idx}",
                _jsonl(
                    {
                        "name": "procstat",
                        "tags": {"kind": "metric", "src": "process", "v": "1", "process_name": f"p{idx}"},
                        "fields": {"pid": idx, "created_at": ts, "cpu_usage": float(idx)},
                        "timestamp": ts,
                    }
                ),
            )
        host.write_fixture_file(
            "/var/log/stackhand/process.jsonl",
            _jsonl(
                {
                    "name": "procstat",
                    "tags": {"kind": "metric", "src": "process", "v": "1", "process_name": "active"},
                    "fields": {"pid": 999, "created_at": t_base + 12 * 86400, "cpu_usage": 5.0},
                    "timestamp": t_base + 12 * 86400,
                }
            ),
        )
        async with host.make_reader().open_session() as session:
            loaded = await load_source_observations(session, "process", HostRuntimeContext())
        assert len(loaded.files_read) == 8  # 1 active + 7 newest archives (.1 .. .7)
        assert "process.jsonl" in loaded.files_read
        assert "process.jsonl.7" in loaded.files_read
        assert "process.jsonl.8" not in loaded.files_read
        assert "process.jsonl.10" not in loaded.files_read


async def test_web_probes_failures_vs_observation_gaps() -> None:
    """web.probes distinguishes executed probe failures (failure_intervals) from missed probes (warnings)."""
    executor = HandleExecutor()
    t0 = _unix(2026, 10, 27, 8, 0, 0)
    records = [
        {
            "name": "http_response",
            "tags": {"kind": "metric", "src": "web_probe", "v": "1", "site": "portal", "target": "portal-front", "server": "https://portal.test/"},
            "fields": {"result_code": 0, "result_type": "success", "http_response_code": 200, "response_time": 0.05},
            "timestamp": t0,
        },
        {
            "name": "http_response",
            "tags": {"kind": "metric", "src": "web_probe", "v": "1", "site": "portal", "target": "portal-front", "server": "https://portal.test/"},
            "fields": {"result_code": 1, "result_type": "timeout", "http_response_code": 0},  # no latency measured!
            "timestamp": t0 + 300,
        },
        # 20-minute observation gap before next probe at t0 + 1500
        {
            "name": "http_response",
            "tags": {"kind": "metric", "src": "web_probe", "v": "1", "site": "portal", "target": "portal-front", "server": "https://portal.test/"},
            "fields": {"result_code": 0, "result_type": "success", "http_response_code": 200, "response_time": 0.15},
            "timestamp": t0 + 1500,
        },
    ]

    async with FixtureHost() as host:
        host.write_fixture_file("/var/log/stackhand/web_probe.jsonl", _jsonl(*records))
        res = await executor.execute(
            "web.probes",
            {"window": {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T08:30:00Z"}},
            host.make_reader(),
            HostRuntimeContext(),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res, Observation)
        row = res.data[0]
        assert row["target"] == "portal-front"
        assert row["total_probes"] == 3
        assert row["successful_probes"] == 2
        assert row["failed_probes"] == 1
        assert row["success_rate"] == pytest.approx(2 / 3, rel=1e-3)
        # Latency averaged strictly over the 2 probes with measured response_time: (50 + 150) / 2 = 100.0 ms
        assert row["avg_latency_ms"] == 100.0
        assert row["max_latency_ms"] == 150.0
        fail_ivs = _as_dict_list(row["failure_intervals"])
        assert len(fail_ivs) == 1
        assert fail_ivs[0]["reasons"] == ["timeout"]
        assert row["coverage_complete"] is False
        assert any("Разрыв периодического ряда" in w for w in res.warnings)


# ---------------------------------------------------------------------------
# H-P5-T15: All 24 working handles (14 A + 10 B) + 36 catalog completeness + chained windows
# ---------------------------------------------------------------------------


async def test_h_p5_t15_all_24_working_and_36_catalog_handles_e2e() -> None:
    """H-P5-T15: invoke ALL 24 working handles sequentially over local AsyncSSH/SFTP with verified data, time bounds, and 0 writes."""
    executor = HandleExecutor()
    assert len(IMPLEMENTED_HANDLES) == 36 == len(CATALOG)
    working_24 = available("local", ("host", "web", "docker"))
    assert len(working_24) == 24

    t0 = _unix(2026, 10, 27, 8, 0, 0)
    t_end = _unix(2026, 10, 27, 9, 0, 0)
    shared_window = {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"}
    fixed_now = datetime(2026, 10, 27, 9, 5, 0, tzinfo=UTC)

    cert_pem = generate_test_cert_pem(
        "portal.test",
        datetime(2026, 10, 1, 0, 0, 0, tzinfo=UTC),
        datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC),
    )

    async with FixtureHost() as host:
        # ---- Type A historical JSONL sources ----
        host.write_fixture_file(
            "/var/log/stackhand/cpu.jsonl",
            _jsonl(
                {"name": "cpu", "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"}, "fields": {"usage_idle": 12.0}, "timestamp": t0},
                {"name": "cpu", "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"}, "fields": {"usage_idle": 8.0}, "timestamp": t0 + 300},
            ),
        )
        host.write_fixture_file(
            "/var/log/stackhand/mem.jsonl",
            _jsonl(
                {"name": "mem", "tags": {"kind": "metric", "src": "mem", "v": "1"}, "fields": {"total": 4_000_000_000, "used": 2_000_000_000, "used_percent": 50.0}, "timestamp": t0},
                {"name": "mem", "tags": {"kind": "metric", "src": "mem", "v": "1"}, "fields": {"total": 4_000_000_000, "used": 2_400_000_000, "used_percent": 60.0}, "timestamp": t0 + 300},
            ),
        )
        host.write_fixture_file(
            "/var/log/stackhand/diskio.jsonl",
            _jsonl(
                {"name": "diskio", "tags": {"kind": "metric", "src": "diskio", "v": "1", "name": "vda"}, "fields": {"io_time": 1000}, "timestamp": t0},
                {"name": "diskio", "tags": {"kind": "metric", "src": "diskio", "v": "1", "name": "vda"}, "fields": {"io_time": 61000}, "timestamp": t0 + 300},
            ),
        )
        host.write_fixture_file(
            "/var/log/stackhand/process.jsonl",
            _jsonl(
                {"name": "procstat", "tags": {"kind": "metric", "src": "process", "v": "1", "process_name": "worker"}, "fields": {"pid": 42, "created_at": 1700000000, "cpu_usage": 82.0, "memory_rss": 512_000_000, "disk_read_bytes": 1000, "disk_write_bytes": 2000}, "timestamp": t0},
                {"name": "procstat", "tags": {"kind": "metric", "src": "process", "v": "1", "process_name": "worker"}, "fields": {"pid": 42, "created_at": 1700000000, "cpu_usage": 86.0, "memory_rss": 520_000_000, "disk_read_bytes": 31000, "disk_write_bytes": 32000}, "timestamp": t0 + 300},
            ),
        )
        host.write_fixture_file(
            "/var/log/stackhand/volumes.jsonl",
            _jsonl(
                {"name": "disk", "tags": {"kind": "metric", "src": "volumes", "v": "1", "path": "/", "device": "vda1", "fstype": "ext4"}, "fields": {"total": 40_000_000_000, "used": 20_000_000_000, "free": 20_000_000_000, "used_percent": 50.0}, "timestamp": t0},
            ),
        )
        host.write_fixture_file(
            "/var/log/stackhand/dirs.jsonl",
            _jsonl(
                {"name": "dirs", "tags": {"kind": "metric", "src": "dirs", "v": "1", "dir": "/var/log"}, "fields": {"size_bytes": 100_000, "incomplete": False}, "timestamp": t0},
                {"name": "dirs", "tags": {"kind": "metric", "src": "dirs", "v": "1", "dir": "/opt"}, "fields": {"size_bytes": 500_000, "incomplete": False}, "timestamp": t0},
            ),
        )
        host.write_fixture_file(
            "/var/log/stackhand/services.jsonl",
            _jsonl(
                _cov("services", "open", t0, t0, position="j:0"),
                {"name": "service_event", "tags": {"kind": "event", "src": "services", "v": "1", "unit": "nginx.service"}, "fields": {"unit": "nginx.service", "transition": "restarting", "event_ts": t0 + 120, "cursor": "s1"}, "timestamp": t0 + 120},
                {"name": "service_event", "tags": {"kind": "event", "src": "services", "v": "1", "unit": "cron.service"}, "fields": {"unit": "cron.service", "transition": "reloaded", "event_ts": t0 + 180, "cursor": "s2"}, "timestamp": t0 + 180},
                _cov("services", "advance", t0, t_end, position="j:s2"),
            ),
        )
        host.write_fixture_file(
            "/var/log/stackhand/auth.jsonl",
            _jsonl(
                _cov("auth", "open", t0, t0, position="a:0"),
                {"name": "auth_event", "tags": {"kind": "event", "src": "auth", "v": "1"}, "fields": {"result": "success", "user": "anna", "remote_ip": "10.0.1.5", "method": "publickey", "event_ts": t0 + 60, "cursor": "a1"}, "timestamp": t0 + 60},
                {"name": "auth_event", "tags": {"kind": "event", "src": "auth", "v": "1"}, "fields": {"result": "failed", "user": "root", "remote_ip": "203.0.113.7", "method": "password", "event_ts": t0 + 90, "cursor": "a2"}, "timestamp": t0 + 90},
                _cov("auth", "advance", t0, t_end, position="a:a2"),
            ),
        )
        host.write_fixture_file(
            "/var/log/stackhand/jobs.jsonl",
            _jsonl(
                {"name": "jobs", "tags": {"kind": "snapshot", "src": "jobs", "v": "1"}, "fields": {"jobs_count": 1, "jobs_json": json.dumps([{"name": "pg-backup", "schedule": "0 2 * * *", "target": "/usr/bin/pg_dump", "source": "/etc/cron.d/pg"}])}, "timestamp": t0},
            ),
        )
        host.write_fixture_file(
            "/var/log/stackhand/job_runs.jsonl",
            _jsonl(
                _cov("job_runs", "open", t0, t0, position="jr:0"),
                {"name": "job_run", "tags": {"kind": "event", "src": "job_runs", "v": "1"}, "fields": {"job": "pg-backup", "started_at": t0 + 100, "duration_s": 45, "exit_code": 0, "cursor": "jr1"}, "timestamp": t0 + 100},
                _cov("job_runs", "advance", t0, t_end, position="jr:jr1"),
            ),
        )
        host.write_fixture_file(
            "/var/log/stackhand/backup_files.jsonl",
            _jsonl(
                {"name": "backup_files", "tags": {"kind": "snapshot", "src": "backup_files", "v": "1", "path": "/backup/pg"}, "fields": {"status": "ok", "file_count": 1, "files_json": json.dumps([{"name": "app.dump", "path": "/backup/pg/app.dump", "size_bytes": 4096, "mtime": t0 - 3600}])}, "timestamp": t0},
            ),
        )
        host.write_fixture_file(
            "/var/log/stackhand/log_errors.jsonl",
            _jsonl(
                _cov("log_errors", "open", t0, t0, position="le:0"),
                {"name": "log_error", "tags": {"kind": "event", "src": "log_errors", "v": "1", "unit": "worker.service"}, "fields": {"unit": "worker.service", "priority": 3, "event_ts": t0 + 200, "cursor": "le1"}, "timestamp": t0 + 200},
                _cov("log_errors", "advance", t0, t_end, position="le:le1"),
            ),
        )
        host.write_fixture_file(
            "/var/log/stackhand/web_errors.jsonl",
            _jsonl(
                _cov("web_errors", "open", t0, t0, position="we:0", site="portal", input_id="front"),
                {"name": "web_error", "tags": {"kind": "event", "src": "web_errors", "v": "1", "site": "portal", "input": "front"}, "fields": {"status": 502, "url": "/api", "event_ts": t0 + 150, "source_pos": "we@1"}, "timestamp": t0 + 150},
                _cov("web_errors", "advance", t0, t_end, position="we:1", site="portal", input_id="front"),
            ),
        )
        host.write_fixture_file(
            "/var/log/stackhand/web_probe.jsonl",
            _jsonl(
                {"name": "http_response", "tags": {"kind": "metric", "src": "web_probe", "v": "1", "site": "portal", "target": "portal-front", "server": "https://portal.test/"}, "fields": {"result_code": 0, "result_type": "success", "http_response_code": 200, "response_time": 0.04}, "timestamp": t0},
            ),
        )
        host.write_fixture_file(
            "/var/log/stackhand/container_events.jsonl",
            _jsonl(
                _cov("container_events", "open", t0, t0, position="de:0"),
                {"name": "container_event", "tags": {"kind": "event", "src": "container_events", "v": "1", "container_name": "app"}, "fields": {"container_id": "cid111", "container_name": "app", "action": "restart", "event_ts": t0 + 250, "source_pos": "de@1"}, "timestamp": t0 + 250},
                _cov("container_events", "advance", t0, t_end, position="de:1"),
            ),
        )
        host.write_fixture_file(
            "/var/log/stackhand/container_resources.jsonl",
            _jsonl(
                {"name": "docker_container_cpu", "tags": {"kind": "metric", "src": "container_resources", "v": "1", "container_id": "cid111", "container_name": "app"}, "fields": {"usage_percent": 33.0}, "timestamp": t0},
            ),
        )

        # ---- Type B live fixtures ----
        host.sequential_file_bytes["/proc/stat"] = [
            b"cpu  1000 0 200 8800 0 0 0 0\n",
            b"cpu  1040 0 210 8950 0 0 0 0\n",
        ]
        host.write_fixture_file("/proc/cpuinfo", "processor\t: 0\nmodel name\t: Fixture CPU\n")
        host.write_fixture_file("/proc/meminfo", "MemTotal: 4000000 kB\nMemAvailable: 3000000 kB\n")
        host.write_fixture_file("/etc/os-release", 'PRETTY_NAME="Ubuntu 22.04 LTS"\n')
        host.write_fixture_file("/backup/pg/app.dump", b"X" * 4096, mtime=datetime(2026, 10, 27, 7, 0, 0, tzinfo=UTC))
        host.write_fixture_file("/var/log/syslog", "2026-10-27T08:10:00Z host worker: ERROR boom\n")
        host.write_fixture_file("/var/log/nginx/portal.access.log", '10.0.0.1 - - [27/Oct/2026:08:02:30 +0000] "GET /api HTTP/1.1" 502 100\n')
        host.write_fixture_file("/etc/ssl/certs/portal.pem", cert_pem)
        host.write_fixture_file("/etc/passwd", "anna:x:1001:1001:Anna:/home/anna:/bin/bash\n")
        host.write_fixture_file("/etc/group", "anna:x:1001:\n")
        host.write_fixture_file("/etc/shadow", "anna:*:19000::::::\n")
        host.write_fixture_file("/home/anna/.ssh/authorized_keys", "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIKey anna@host\n")

        host.exact_commands["/usr/bin/ps -eo pid=,comm=,%cpu=,%mem=,rss=,user= --sort=-%cpu --no-headers"] = (0, "42 worker 80.0 5.0 32768 app\n", "")
        host.exact_commands["/usr/bin/lsblk -J -b -o NAME,SIZE,TYPE,MODEL,ROTA,MOUNTPOINT"] = (0, json.dumps({"blockdevices": []}), "")
        host.exact_commands["/usr/bin/lspci"] = (0, "", "")
        host.exact_commands["/usr/bin/systemd-detect-virt"] = (0, "kvm\n", "")
        host.exact_commands["/usr/sbin/sshd -T"] = (0, "permitrootlogin no\npubkeyauthentication yes\npasswordauthentication no\nauthorizedkeysfile .ssh/authorized_keys\n", "")
        host.exact_commands["/usr/bin/curl -sS -o /dev/null -w '%{http_code}\t%{time_total}\n' --max-time 10 -- https://portal.test/"] = (0, "200\t0.025\n", "")
        host.exact_commands["/usr/bin/docker ps -a --no-trunc --format '{{json .}}'"] = (0, json.dumps({"ID": "cid111", "Names": "app", "Image": "app:1", "Status": "Up", "State": "running"}) + "\n", "")
        host.exact_commands["/usr/bin/docker inspect --format '{{.Id}}\t{{.Name}}' -- app"] = (0, "cid111\t/app\n", "")
        host.exact_commands["/usr/bin/docker logs --timestamps --since 2026-10-27T08:00:00Z --until 2026-10-27T09:00:00Z -- cid111"] = (0, "2026-10-27T08:05:00.000000000Z app ready\n", "")

        reader = host.make_reader()
        ctx = HostRuntimeContext(
            backup_paths=("/backup/pg",),
            web_targets=(WebTargetConfig(target_id="portal-front", url="https://portal.test/", site="portal"),),
            web_access_logs=(WebAccessLogConfig(path="/var/log/nginx/portal.access.log", site="portal"),),
            https_sites={"portal": "/etc/ssl/certs/portal.pem"},
            clock=lambda: fixed_now,
            cpu_sample_interval_s=0.0,
        )

        # Chained call examples sharing `shared_window` across all 24 working handles (14 A + 10 B)
        calls_24: list[tuple[str, dict[str, Any], str]] = [
            # 14 Type A
            ("host.load_peaks", {"resource": "cpu", "threshold_pct": 80, "window": shared_window}, "period"),
            ("host.load_profile", {"resource": "cpu", "window": shared_window, "step": "hour"}, "period"),
            ("host.volumes_usage", {"window": shared_window}, "period"),
            ("host.dir_sizes", {}, "observed_at"),
            ("host.process_top", {"resource": "cpu", "window": shared_window}, "period"),
            ("host.service_events", {"window": shared_window}, "period"),
            ("host.auth_events", {"window": shared_window, "result": "all"}, "period"),
            ("host.sched_jobs", {"window": shared_window}, "period"),
            ("host.backup_files", {}, "observed_at"),
            ("host.log_errors", {"window": shared_window}, "period"),
            ("web.errors", {"window": shared_window}, "period"),
            ("web.probes", {"window": shared_window}, "period"),
            ("docker.container_events", {"window": shared_window}, "period"),
            ("docker.container_resources", {"window": shared_window}, "period"),
            # 10 Type B
            ("host.now_resources", {}, "observed_at"),
            ("host.now_inventory", {"section": "hardware"}, "observed_at"),
            ("host.path_size", {"path": "/backup/pg"}, "observed_at"),
            ("host.log_excerpt", {"filter": "ERROR", "window": shared_window, "max_lines": 5, "path": "/var/log/syslog"}, "observed_at"),
            ("host.ssh_access", {}, "observed_at"),
            ("web.now_probe", {}, "observed_at"),
            ("web.access_excerpt", {"filter": "502", "window": shared_window, "max_lines": 5}, "observed_at"),
            ("web.cert_expiry", {"site": "portal", "as_of": "2026-12-08T12:00:00Z"}, "observed_at"),
            ("docker.now_containers", {}, "observed_at"),
            ("docker.log_excerpt", {"filter": "ready", "window": shared_window, "max_lines": 5, "container": "app"}, "observed_at"),
        ]

        assert len(calls_24) == 24
        assert {name for name, _, _ in calls_24} == set(working_24)

        results: dict[str, Observation] = {}
        for name, args, expected_time_field in calls_24:
            res = await executor.execute(name, args, reader, ctx, role="local", tags=("host", "web", "docker"))
            assert isinstance(res, Observation), f"{name} returned error: {res}"
            wire = json.loads(res.wire())
            assert expected_time_field in wire
            assert ("observed_at" if expected_time_field == "period" else "period") not in wire
            assert "source" not in wire
            results[name] = res

        # Concrete value assertions across all 14 Type A handles (Type B verified in test_executor.py & above)
        assert results["host.load_peaks"].data[0]["max_pct"] == 92.0
        assert _as_dict_list(results["host.load_peaks"].data[0]["top_processes"])[0]["process_name"] == "worker"
        assert _as_dict_list(results["host.load_profile"].data[0]["groups"])[0]["avg_pct"] == 90.0
        assert results["host.volumes_usage"].data[0]["used_pct"] == 50.0
        assert results["host.dir_sizes"].observed_at == "2026-10-27T08:00:00Z"
        assert results["host.dir_sizes"].data[0]["path"] == "/opt"
        assert results["host.process_top"].data[0]["process_name"] == "worker"
        assert {r["service"]: r["restart_count"] for r in results["host.service_events"].data} == {
            "nginx.service": 1,
            "cron.service": 0,  # single reload != restart
        }
        assert len(results["host.auth_events"].data) == 2
        assert _as_dict_list(results["host.sched_jobs"].data[0]["runs"])[0]["exit_code"] == 0
        assert results["host.backup_files"].observed_at == "2026-10-27T08:00:00Z"
        assert results["host.log_errors"].data[0]["count"] == 1
        assert results["web.errors"].data[0]["count"] == 1
        assert results["web.probes"].data[0]["success_rate"] == 1.0
        assert results["docker.container_events"].data[0]["restart_count"] == 1
        assert _as_dict(results["docker.container_resources"].data[0]["cpu"])["avg_pct"] == 33.0
        assert host.write_operations == []


# ---------------------------------------------------------------------------
# Dual Compatibility: Live H07 Telegraf 1.40.4-1 samples AND Group E history_gen
# ---------------------------------------------------------------------------


async def test_h07_live_samples_and_history_gen_dual_compatibility() -> None:
    """One production reader consumes BOTH real Telegraf 1.40.4-1 samples (h07_live_samples.json) AND synthetic history_gen bundles."""
    executor = HandleExecutor()

    # Part 1: Real Telegraf 1.40.4-1 live samples from h07_live_samples.json
    live_payload = json.loads(H07_LIVE_SAMPLES_PATH.read_text(encoding="utf-8"))
    sources_map: dict[str, list[dict[str, Any]]] = live_payload["sources"]
    # Live samples span 1796876434 .. 1796876492
    live_window = {
        "start": datetime.fromtimestamp(1796876430, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "end": datetime.fromtimestamp(1796876500, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    async with FixtureHost() as host_live:
        for src_name, recs in sources_map.items():
            host_live.write_fixture_file(f"/var/log/stackhand/{src_name}.jsonl", _jsonl(*recs))

        reader = host_live.make_reader()
        ctx = HostRuntimeContext(backup_paths=("/var/backups/h07-test", "/var/backups/h07-empty"))

        r_cpu = await executor.execute(
            "host.load_profile", {"resource": "cpu", "window": live_window, "step": "hour"}, reader, ctx, role="local", tags=("host",)
        )
        assert isinstance(r_cpu, Observation) and r_cpu.data[0]["sample_count"] == 2

        r_dirs = await executor.execute("host.dir_sizes", {}, reader, ctx, role="local", tags=("host",))
        assert isinstance(r_dirs, Observation)
        assert r_dirs.data[0]["path"] == "/var/log"
        assert r_dirs.data[0]["incomplete"] is True
        assert any("/var/log" in w for w in r_dirs.warnings)

        r_jobs = await executor.execute(
            "host.sched_jobs", {"window": live_window}, reader, ctx, role="local", tags=("host",)
        )
        assert isinstance(r_jobs, Observation)
        assert len(r_jobs.data[0]["scheduled_jobs"]) == 27  # type: ignore[arg-type]

        r_bkp = await executor.execute("host.backup_files", {}, reader, ctx, role="local", tags=("host",))
        assert isinstance(r_bkp, Observation)
        bkp_by_dir = {row["directory"]: row for row in r_bkp.data}
        assert bkp_by_dir["/var/backups/h07-test"]["file_count"] == 1
        assert bkp_by_dir["/var/backups/h07-empty"]["file_count"] == 0

        r_log = await executor.execute(
            "host.log_errors", {"window": live_window}, reader, ctx, role="local", tags=("host",)
        )
        assert isinstance(r_log, Observation)
        assert r_log.data[0]["unit"] == "session-448.scope"
        assert r_log.data[0]["count"] == 1

        r_web = await executor.execute(
            "web.errors", {"window": live_window}, reader, ctx, role="local", tags=("host", "web")
        )
        assert isinstance(r_web, Observation)
        assert r_web.data[0]["site"] == "portal"
        assert r_web.data[0]["status"] == 502

        r_probe = await executor.execute(
            "web.probes", {"window": live_window}, reader, ctx, role="local", tags=("host", "web")
        )
        assert isinstance(r_probe, Observation)
        assert {row["target"] for row in r_probe.data} == {"portal-front", "portal-api"}

        r_dock_res = await executor.execute(
            "docker.container_resources", {"window": live_window}, reader, ctx, role="local", tags=("host", "docker")
        )
        assert isinstance(r_dock_res, Observation)
        assert r_dock_res.data == []  # Empty Engine confirmed by n_containers=0!

        r_dock_ev = await executor.execute(
            "docker.container_events", {"window": live_window}, reader, ctx, role="local", tags=("host", "docker")
        )
        assert isinstance(r_dock_ev, Observation)
        assert r_dock_ev.data[0]["name"] == "h07-live-ctr"

    # Part 2: Synthetic history generated by Group E `generate_synthetic_history` (with rotated `.jsonl.1` files!)
    t0_dt = datetime(2026, 10, 27, 9, 0, 0, tzinfo=UTC)
    spec = ScenarioSpec(
        scenario_id="hp5-compat-check",
        host_name="srv-1c",
        history_hours=48,
        cpu_idle_pct=70.0,
        mem_used_pct=55.0,
        scheduled_jobs=(
            ScheduledJobSpec(
                job_name="pg_dump_nightly",
                cron_expr="0 2 * * *",
                command="/usr/bin/pg_dump app",
                moscow_hour=2,
                days_back=2,
                backup_dir="/backup/pg",
                backup_filename_template="pg_{date}.dump",
                backup_size_bytes=2_097_152,
            ),
        ),
        auth_events=(
            AuthEventSpec(offset_seconds=-3600, result="success", user="admin", remote_ip="10.0.1.9"),
            AuthEventSpec(offset_seconds=-1200, result="failed", user="root", remote_ip="198.51.100.2", repeat_count=3),
        ),
        dated_files=(
            DatedFileSpec(path="/backup/1c/base.dt", content="DUMP1C", offset_seconds_from_t0=-7200),
        ),
    )
    bundle = generate_synthetic_history(spec, t0=t0_dt)
    synth_window = {
        "start": (t0_dt - timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "end": t0_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    async with FixtureHost() as host_synth:
        for plan in bundle.rotated_plans.values():
            for fname, lines in plan.files.items():
                host_synth.write_fixture_file(f"/var/log/stackhand/{fname}", "\n".join(lines) + "\n")

        reader_s = host_synth.make_reader()
        ctx_s = HostRuntimeContext(backup_paths=("/backup/pg", "/backup/1c"))

        s_cpu = await executor.execute(
            "host.load_profile", {"resource": "cpu", "window": synth_window, "step": "day"}, reader_s, ctx_s, role="local", tags=("host",)
        )
        assert isinstance(s_cpu, Observation)
        non_empty_days = [g for g in _as_dict_list(s_cpu.data[0]["groups"]) if int(g["sample_count"]) > 0]
        assert all(g["avg_pct"] == 30.0 for g in non_empty_days)

        s_vol = await executor.execute(
            "host.volumes_usage", {"window": synth_window}, reader_s, ctx_s, role="local", tags=("host",)
        )
        assert isinstance(s_vol, Observation)
        assert s_vol.data[0]["mountpoint"] == "/"
        assert s_vol.data[0]["forecast_days"] is None  # flat usage -> growth == 0

        s_jobs = await executor.execute(
            "host.sched_jobs", {"window": synth_window, "job": "pg_dump_nightly"}, reader_s, ctx_s, role="local", tags=("host",)
        )
        assert isinstance(s_jobs, Observation)
        assert s_jobs.data[0]["runs_coverage_complete"] is True
        assert len(s_jobs.data[0]["scheduled_jobs"]) == 1  # type: ignore[arg-type]
        assert len(s_jobs.data[0]["runs"]) == len(bundle.expected_ground_truth["scheduled_runs"])  # type: ignore[arg-type]

        s_bkp = await executor.execute("host.backup_files", {}, reader_s, ctx_s, role="local", tags=("host",))
        assert isinstance(s_bkp, Observation)
        by_dir = {str(row["directory"]): row for row in s_bkp.data}
        pg_count = by_dir["/backup/pg"]["file_count"]
        assert isinstance(pg_count, int) and pg_count >= 1
        assert by_dir["/backup/1c"]["file_count"] == 1

        s_auth = await executor.execute(
            "host.auth_events", {"window": synth_window, "result": "failed"}, reader_s, ctx_s, role="local", tags=("host",)
        )
        assert isinstance(s_auth, Observation)
        assert s_auth.data[0]["remote_ip"] == "198.51.100.2"
        assert s_auth.data[0]["count"] == 3


# ---------------------------------------------------------------------------
# Group I Real GGUF Token Counter Integration (qwen38-27b & qwen36-35b-a3b)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("profile_name", ["qwen38-27b", "qwen36-35b-a3b"])
async def test_group_i_real_token_counters_budget_2000_summary_and_excerpt(profile_name: str) -> None:
    """Group I real GGUF tokenizer: whole-envelope budget <= 2000 tokens on large summary & long excerpt preserving time, warnings, and complete entries."""
    counter = load_text_token_counter(profile_name)
    executor = HandleExecutor()
    t0 = _unix(2026, 10, 27, 8, 0, 0)
    window = {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"}

    # Build a large process_top payload (> 2000 tokens serialized) AND a long log excerpt (> 2000 tokens)
    proc_recs = [
        {
            "name": "procstat",
            "tags": {"kind": "metric", "src": "process", "v": "1", "process_name": f"very-verbose-worker-service-{i:03d}"},
            "fields": {
                "pid": 1000 + i,
                "created_at": 1700000000 + i,
                "cpu_usage": round(99.0 - i * 0.5, 2),
                "memory_rss": (200 - i) * 1_048_576,
            },
            "timestamp": t0,
        }
        for i in range(120)
    ]
    long_log = "".join(
        f"2026-10-27T08:{i // 3:02d}:{(i % 3) * 20:02d}Z ERROR upstream gateway timeout while handling request id=req-{i:04d} path=/api/v2/orders/sync/{i:04d} client=10.20.30.{i % 250}\n"
        for i in range(180)
    )

    async with FixtureHost() as host:
        host.write_fixture_file("/var/log/stackhand/process.jsonl", _jsonl(*proc_recs))
        host.write_fixture_file("/var/log/big-app.log", long_log)
        reader = host.make_reader()

        # Verify raw unbounded summary truly exceeds 2000 tokens
        unbounded_sum = await executor.execute(
            "host.process_top",
            {"resource": "cpu", "window": window},
            reader,
            HostRuntimeContext(count_tokens=None),
            role="local",
            tags=("host",),
        )
        assert isinstance(unbounded_sum, Observation)
        assert counter(unbounded_sum.wire()) > 2000

        ctx = HostRuntimeContext(
            count_tokens=counter,
            token_limit=2000,
            clock=lambda: datetime(2026, 10, 27, 9, 5, 0, tzinfo=UTC),
        )

        # 1. Bounded Type A summary
        bounded_sum = await executor.execute(
            "host.process_top",
            {"resource": "cpu", "window": window},
            reader,
            ctx,
            role="local",
            tags=("host",),
        )
        assert isinstance(bounded_sum, Observation)
        assert bounded_sum.truncated is True
        assert counter(bounded_sum.wire()) <= 2000
        assert bounded_sum.period is not None and bounded_sum.period.start == window["start"]
        assert bounded_sum.warnings == unbounded_sum.warnings
        assert len(bounded_sum.data) >= 1
        # Top-ranked complete process entry is preserved intact!
        assert bounded_sum.data[0] == unbounded_sum.data[0]

        # 2. Bounded Type B excerpt
        bounded_exc = await executor.execute(
            "host.log_excerpt",
            {"filter": "ERROR", "window": window, "max_lines": 180, "path": "/var/log/big-app.log"},
            reader,
            ctx,
            role="local",
            tags=("host",),
        )
        assert isinstance(bounded_exc, Observation)
        assert bounded_exc.truncated is True
        assert counter(bounded_exc.wire()) <= 2000
        assert bounded_exc.observed_at == "2026-10-27T09:05:00Z"
        assert bounded_exc.data[0]["source"] == "/var/log/big-app.log"
        assert bounded_exc.data[0]["window"] == window
        lines = bounded_exc.data[0]["lines"]
        assert isinstance(lines, list) and 1 <= len(lines) < 180
        # Every retained line is an exact complete line (never sliced mid-string!)
        raw_lines = long_log.splitlines()
        assert lines == raw_lines[: len(lines)]


async def test_additional_edge_cases_peaks_without_proc_unstructured_web_and_removed_sched_job() -> None:
    """Canon edge cases: load_peaks without process keeps peaks+warning; unstructured web error excluded; removed job still shows past runs; n=1 profile."""
    executor = HandleExecutor()
    t0 = _unix(2026, 10, 27, 8, 0, 0)
    t_end = _unix(2026, 10, 27, 9, 0, 0)
    window = {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"}

    async with FixtureHost() as host:
        # 1. CPU peak present (95%), NO process.jsonl and NO mem.jsonl -> peak returned with warnings about missing auxiliary series
        host.write_fixture_file(
            "/var/log/stackhand/cpu.jsonl",
            _jsonl(
                {
                    "name": "cpu",
                    "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"},
                    "fields": {"usage_idle": 5.0},
                    "timestamp": t0,
                }
            ),
        )
        # 2. web_errors with one unstructured error-log row (no HTTP status) + one 503 row
        host.write_fixture_file(
            "/var/log/stackhand/web_errors.jsonl",
            _jsonl(
                _cov("web_errors", "open", t0, t0, position="f@0", site="portal", input_id="err"),
                {
                    "name": "web_error",
                    "tags": {"kind": "event", "src": "web_errors", "v": "1", "site": "portal", "input": "err"},
                    "fields": {"message": "upstream timed out (no status code)", "event_ts": t0 + 60, "source_pos": "f@1"},
                    "timestamp": t0 + 60,
                },
                {
                    "name": "web_error",
                    "tags": {"kind": "event", "src": "web_errors", "v": "1", "site": "portal", "input": "err"},
                    "fields": {"status": 503, "url": "/checkout", "event_ts": t0 + 120, "source_pos": "f@2"},
                    "timestamp": t0 + 120,
                },
                _cov("web_errors", "advance", t0, t_end, position="f@2", site="portal", input_id="err"),
            ),
        )
        # 3. Job removed from current schedule snapshot still appears in historical runs when filtered by `job`
        host.write_fixture_file(
            "/var/log/stackhand/jobs.jsonl",
            _jsonl(
                {
                    "name": "jobs",
                    "tags": {"kind": "snapshot", "src": "jobs", "v": "1"},
                    "fields": {"jobs_count": 0, "jobs_json": "[]", "snapshot_complete": True},
                    "timestamp": t_end,
                }
            ),
        )
        host.write_fixture_file(
            "/var/log/stackhand/job_runs.jsonl",
            _jsonl(
                _cov("job_runs", "open", t0, t0, position="jr@0"),
                {
                    "name": "job_run",
                    "tags": {"kind": "event", "src": "job_runs", "v": "1"},
                    "fields": {"job": "legacy-export", "started_at": t0 + 300, "exit_code": 1, "cursor": "jr1"},
                    "timestamp": t0 + 300,
                },
                _cov("job_runs", "advance", t0, t_end, position="jr@1"),
            ),
        )
        reader = host.make_reader()

        # Peak returned despite missing process/mem, with explicit warnings
        peaks = await executor.execute(
            "host.load_peaks",
            {"resource": "cpu", "threshold_pct": 80, "window": window},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(peaks, Observation)
        assert len(peaks.data) == 1
        assert peaks.data[0]["max_pct"] == 95.0
        assert any("process" in w for w in peaks.warnings)

        # Single-sample load_profile (n=1) -> avg == p95 == max == 95.0 (step="day")
        prof_day = await executor.execute(
            "host.load_profile",
            {"resource": "cpu", "window": window, "step": "day"},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(prof_day, Observation)
        g_day = _as_dict_list(prof_day.data[0]["groups"])[0]
        assert g_day["bucket"] == "2026-10-27"
        assert g_day["avg_pct"] == g_day["p95_pct"] == g_day["max_pct"] == 95.0

        # No exceedances above 99% -> valid empty peaks list
        no_peaks = await executor.execute(
            "host.load_peaks",
            {"resource": "cpu", "threshold_pct": 99, "window": window},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(no_peaks, Observation)
        assert no_peaks.data == []

        # Unstructured error-log row excluded from HTTP counts with warning; 503 counted accurately
        w_err = await executor.execute(
            "web.errors",
            {"window": window},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(w_err, Observation)
        assert len(w_err.data) == 1
        assert w_err.data[0]["status"] == 503
        assert w_err.data[0]["count"] == 1
        assert any("без числового HTTP-кода" in w for w in w_err.warnings)

        # Removed job absent from today's schedule still returns its historical run
        s_removed = await executor.execute(
            "host.sched_jobs",
            {"window": window, "job": "legacy-export"},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(s_removed, Observation)
        assert s_removed.data[0]["scheduled_jobs"] == []
        rem_runs = _as_dict_list(s_removed.data[0]["runs"])
        assert len(rem_runs) == 1
        assert rem_runs[0]["job"] == "legacy-export"
        assert rem_runs[0]["exit_code"] == 1


# ---------------------------------------------------------------------------
# H-P11: Bounded concurrent SFTP archive reads & deterministic ordering
# ---------------------------------------------------------------------------


async def test_load_source_observations_bounded_concurrent_reads_and_deterministic_order() -> None:
    """H-P11: >8 rotated archives read concurrently with semaphore cap 8; files_read, observations, and warnings preserve selected order."""
    base_ts = _unix(2026, 10, 27, 8, 0, 0)
    expected_names = [f"volumes.jsonl.{i}" for i in range(11, 0, -1)] + ["volumes.jsonl"]
    entries = [
        DirEntry(
            name=name,
            path=f"/var/log/stackhand/{name}",
            kind="file",
            size_bytes=128,
            mtime=datetime(2026, 10, 27, 8, idx, 0, tzinfo=UTC),
            mode=0o100644,
        )
        for idx, name in enumerate(expected_names)
    ]
    index_by_path = {entry.path: idx for idx, entry in enumerate(entries)}
    payload_by_idx = {
        idx: _jsonl(
            {
                "name": "disk",
                "tags": {"kind": "metric", "src": "volumes", "v": "1", "path": f"/mnt/vol-{idx}"},
                "fields": {"total": 1000, "used": 100 + idx, "used_percent": float(10 + idx)},
                "timestamp": base_ts + idx * 60,
            }
        ).encode("utf-8")
        for idx in range(len(expected_names))
    }
    errors_by_idx: dict[int, TransportFailure] = {
        2: TransportFailure("permission-denied", "denied-idx-2", "ex"),
        9: TransportFailure("source-missing", "missing-idx-9", "ex"),
    }

    # Deterministic deadlock-free schedule:
    # - First 8 files (0..7) all enter read_file concurrently (proves max_in_flight == 8).
    # - 7,6,5,4 complete first, freeing permits for 8..11; then 11,10,9,8 complete; then 3,2,1,0.
    # - Thus later files (including active idx 11 and error idx 9) finish strictly BEFORE earlier files (0..3, error idx 2).
    all_eight_in_flight = asyncio.Event()
    done_events = [asyncio.Event() for _ in range(len(expected_names))]
    wait_for_idx = {6: 7, 5: 6, 4: 5, 10: 11, 9: 10, 8: 9, 3: 8, 2: 3, 1: 2, 0: 1}

    class _ControlledConcurrentSession(HostSession):
        def __init__(self) -> None:
            self.in_flight = 0
            self.max_in_flight = 0
            self.completion_order: list[int] = []

        async def list_dir(self, path: str) -> list[DirEntry]:
            assert path == "/var/log/stackhand"
            # Return deliberately shuffled directory listing to prove _select_files_for_src + gather ordering
            return list(reversed(entries))

        async def read_file(self, path: str, *, max_bytes: int | None = None) -> bytes:
            idx = index_by_path[path]
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            assert self.in_flight <= 8
            if self.in_flight == 8:
                all_eight_in_flight.set()
            try:
                if idx < 8:
                    await asyncio.wait_for(all_eight_in_flight.wait(), timeout=2.0)
                dep = wait_for_idx.get(idx)
                if dep is not None:
                    await asyncio.wait_for(done_events[dep].wait(), timeout=2.0)
                if idx in errors_by_idx:
                    raise errors_by_idx[idx]
                return payload_by_idx[idx]
            finally:
                self.completion_order.append(idx)
                self.in_flight -= 1
                done_events[idx].set()

    session = _ControlledConcurrentSession()
    loaded = await load_source_observations(session, "volumes", HostRuntimeContext())

    # 1. Parallel execution bounded strictly to (1, 8]
    assert 1 < session.max_in_flight <= 8
    assert session.max_in_flight == 8
    assert session.completion_order == [7, 6, 5, 4, 11, 10, 9, 8, 3, 2, 1, 0]

    # 2. Exact deterministic ordering of files_read, observations, record_files, and non-fatal read_warnings
    readable_indices = [idx for idx in range(len(expected_names)) if idx not in errors_by_idx]
    assert loaded.files_read == tuple(expected_names[idx] for idx in readable_indices)
    assert loaded.record_files == tuple(expected_names[idx] for idx in readable_indices)
    assert [obs.timestamp for obs in loaded.observations] == [base_ts + idx * 60 for idx in readable_indices]
    assert [obs.tags["path"] for obs in loaded.observations] == [f"/mnt/vol-{idx}" for idx in readable_indices]
    assert loaded.permission_denied is True
    assert len(loaded.read_warnings) == 2
    assert "нет прав на чтение файла volumes.jsonl.9" in loaded.read_warnings[0]
    assert "файл volumes.jsonl.2 исчез во время чтения" in loaded.read_warnings[1]


async def test_load_source_observations_fatal_transport_error_preserves_selected_order() -> None:
    """H-P11: fatal TransportFailure is re-raised in original selected order even when a later file fails faster."""
    base_ts = _unix(2026, 10, 27, 8, 0, 0)
    expected_names = ["volumes.jsonl.3", "volumes.jsonl.2", "volumes.jsonl.1", "volumes.jsonl"]
    entries = [
        DirEntry(
            name=name,
            path=f"/var/log/stackhand/{name}",
            kind="file",
            size_bytes=64,
            mtime=datetime(2026, 10, 27, 8, idx, 0, tzinfo=UTC),
            mode=0o100644,
        )
        for idx, name in enumerate(expected_names)
    ]
    index_by_path = {entry.path: idx for idx, entry in enumerate(entries)}
    idx3_failed = asyncio.Event()

    class _FatalOrderSession(HostSession):
        def __init__(self) -> None:
            self.completion_order: list[int] = []

        async def list_dir(self, path: str) -> list[DirEntry]:
            assert path == "/var/log/stackhand"
            return list(entries)

        async def read_file(self, path: str, *, max_bytes: int | None = None) -> bytes:
            idx = index_by_path[path]
            try:
                if idx == 0:
                    raise TransportFailure("permission-denied", "non-fatal-idx-0", "ex")
                if idx == 1:
                    # Wait until later index 3 has already failed with a different fatal subcode
                    await asyncio.wait_for(idx3_failed.wait(), timeout=2.0)
                    raise TransportFailure("unreachable", "fatal-earlier-idx-1", "ex")
                if idx == 3:
                    raise TransportFailure("timeout", "fatal-later-idx-3", "ex")
                return _jsonl(
                    {
                        "name": "disk",
                        "tags": {"kind": "metric", "src": "volumes", "v": "1", "path": "/mnt/vol-2"},
                        "fields": {"total": 1000, "used": 200, "used_percent": 20.0},
                        "timestamp": base_ts,
                    }
                ).encode("utf-8")
            finally:
                self.completion_order.append(idx)
                if idx == 3:
                    idx3_failed.set()

    session = _FatalOrderSession()
    with pytest.raises(TransportFailure) as exc_info:
        await load_source_observations(session, "volumes", HostRuntimeContext())

    # Earlier fatal failure (idx 1) must win over faster fatal failure (idx 3) and not be masked by non-fatal idx 0
    assert exc_info.value.error.subcode == "unreachable"
    assert exc_info.value.error.comment == "fatal-earlier-idx-1"
    assert len(session.completion_order) == 4
    assert session.completion_order.index(3) < session.completion_order.index(1)


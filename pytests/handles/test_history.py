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

        async def read_file(
            self,
            path: str,
            *,
            max_bytes: int | None = None,
            known_size: int | None = None,
        ) -> bytes:
            _ = (max_bytes, known_size)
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

        async def read_file(
            self,
            path: str,
            *,
            max_bytes: int | None = None,
            known_size: int | None = None,
        ) -> bytes:
            _ = (max_bytes, known_size)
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


# ---------------------------------------------------------------------------
# H-P13: Parallel multi-source loading & provably-equivalent windowed reading
# ---------------------------------------------------------------------------


def _make_8_file_day_windows(end_ts: int) -> list[tuple[str, int, int]]:
    """Return 8 realistic rotated file spans ``(suffix, start_ts, stop_ts)`` oldest -> newest -> active.

    Covers 7 full days:
    - ``.7`` .. ``.2``: 24h archives going backwards from ``end_ts - 28h``
    - ``.1``: 24h archive ``[end_ts - 28h, end_ts - 4h)``
    - ``""`` (active): latest 4h ``[end_ts - 4h, end_ts)``
    """
    active_start = end_ts - 4 * 3600
    spans: list[tuple[str, int, int]] = []
    for rot_idx in range(7, 0, -1):
        stop = active_start - (rot_idx - 1) * 86_400
        start = stop - 86_400
        spans.append((f".{rot_idx}", start, stop))
    spans.append(("", active_start, end_ts))
    return spans


def _wrap_full_read_loader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Force ``load_source_observations`` inside ``stackhand.handles.history`` into full-read mode."""
    from stackhand.handles import history as hist_mod

    real_loader = hist_mod.load_source_observations

    async def _full_only(
        session: HostSession,
        src: str,
        context: HostRuntimeContext,
        *,
        required: bool = True,
        supported_versions: Any = None,
        dir_cache: Any = None,
        window_start_ts: float | None = None,
        window_end_ts: float | None = None,
        safety_margin_s: float = 0.0,
        _dir_lock: Any = None,
        _dir_errors: Any = None,
    ) -> Any:
        _ = (window_start_ts, window_end_ts, safety_margin_s)
        kwargs: dict[str, Any] = {
            "required": required,
            "dir_cache": dir_cache,
            "window_start_ts": None,
            "window_end_ts": None,
            "safety_margin_s": 0.0,
            "_dir_lock": _dir_lock,
            "_dir_errors": _dir_errors,
        }
        if supported_versions is not None:
            kwargs["supported_versions"] = supported_versions
        return await real_loader(session, src, context, **kwargs)

    monkeypatch.setattr(hist_mod, "load_source_observations", _full_only)


async def test_h_p13_load_peaks_parallel_aux_loading_and_deterministic_warnings() -> None:
    """H-P13: host.load_peaks loads aux sources concurrently over narrow peak span with deterministic warning order."""
    from contextlib import asynccontextmanager

    end_ts = _unix(2026, 10, 27, 12, 0, 0)
    w_start_dt = datetime.fromtimestamp(end_ts - 28 * 3600, tz=UTC)
    w_end_dt = datetime.fromtimestamp(end_ts, tz=UTC)
    peak_t1 = end_ts - 2 * 3600
    peak_t2 = peak_t1 + 300
    spans = _make_8_file_day_windows(end_ts)

    files: dict[str, bytes] = {}
    entries: list[DirEntry] = []

    def _add_file(name: str, payload: bytes, mtime_ts: int) -> None:
        path = f"/var/log/stackhand/{name}"
        files[path] = payload
        entries.append(
            DirEntry(
                name=name,
                path=path,
                kind="file",
                size_bytes=len(payload),
                mtime=datetime.fromtimestamp(mtime_ts, tz=UTC),
                mode=0o100644,
            )
        )

    for suffix, f_start, f_stop in spans:
        # CPU: peak strictly inside active file [peak_t1, peak_t2]
        cpu_recs: list[dict[str, Any]] = []
        ts = f_start
        while ts < f_stop:
            idle = 5.0 if peak_t1 <= ts <= peak_t2 else 75.0
            cpu_recs.append(
                {
                    "name": "cpu",
                    "tags": {"kind": "metric", "src": "cpu", "v": "1", "cpu": "cpu-total"},
                    "fields": {"usage_idle": idle},
                    "timestamp": ts,
                }
            )
            ts += 300
        _add_file(f"cpu.jsonl{suffix}", _jsonl(*cpu_recs).encode("utf-8"), f_stop)

        # MEM: valid in active and .2; .1 will raise non-fatal permission-denied to test deterministic warnings
        mem_recs = [
            {
                "name": "mem",
                "tags": {"kind": "metric", "src": "mem", "v": "1"},
                "fields": {"used_percent": 68.5},
                "timestamp": t,
            }
            for t in range(f_start, f_stop, 300)
        ]
        _add_file(f"mem.jsonl{suffix}", _jsonl(*mem_recs).encode("utf-8"), f_stop)

        # PROCESS: valid across all 8 files
        proc_recs = [
            {
                "name": "procstat",
                "tags": {"kind": "metric", "src": "process", "v": "1", "process_name": "python3"},
                "fields": {"pid": 4242, "created_at": 1000, "cpu_usage": 88.0, "memory_rss": 512_000_000},
                "timestamp": t,
            }
            for t in range(f_start, f_stop, 300)
        ]
        _add_file(f"process.jsonl{suffix}", _jsonl(*proc_recs).encode("utf-8"), f_stop)

    # Deliberately omit diskio & gpu files so diskio produces a missing-aux warning (ordered AFTER mem's warning!)
    aux_both_in_flight = asyncio.Event()
    proc_completed = asyncio.Event()

    class _ParallelAuxSession(HostSession):
        def __init__(self) -> None:
            self.list_dir_calls = 0
            self.read_paths: list[str] = []
            self.active_aux_counts: dict[str, int] = {}
            self.max_aux_sources_in_flight = 0
            self.known_sizes_by_path: dict[str, int | None] = {}

        async def list_dir(self, path: str) -> list[DirEntry]:
            assert path == "/var/log/stackhand"
            self.list_dir_calls += 1
            return list(entries)

        async def read_file(
            self,
            path: str,
            *,
            max_bytes: int | None = None,
            known_size: int | None = None,
        ) -> bytes:
            _ = max_bytes
            self.read_paths.append(path)
            self.known_sizes_by_path[path] = known_size
            fname = Path(path).name
            src = fname.split(".jsonl", 1)[0]
            if src in {"mem", "process"}:
                self.active_aux_counts[src] = self.active_aux_counts.get(src, 0) + 1
                in_flight_srcs = {k for k, v in self.active_aux_counts.items() if v > 0}
                self.max_aux_sources_in_flight = max(
                    self.max_aux_sources_in_flight,
                    len(in_flight_srcs),
                )
                if {"mem", "process"} <= in_flight_srcs:
                    aux_both_in_flight.set()
            try:
                if fname == "mem.jsonl":
                    await asyncio.wait_for(aux_both_in_flight.wait(), timeout=2.0)
                    # Force mem to finish strictly AFTER process completes to prove deterministic warning order
                    await asyncio.wait_for(proc_completed.wait(), timeout=2.0)
                elif fname == "process.jsonl":
                    await asyncio.wait_for(aux_both_in_flight.wait(), timeout=2.0)
                if fname == "mem.jsonl.1":
                    raise TransportFailure("permission-denied", "mem-archive-denied", "ex")
                return files[path]
            finally:
                if fname == "process.jsonl":
                    proc_completed.set()
                if src in {"mem", "process"}:
                    self.active_aux_counts[src] = max(0, self.active_aux_counts.get(src, 1) - 1)

    session = _ParallelAuxSession()

    class _FakeReader:
        @asynccontextmanager
        async def open_session(self, timeout_s: float = 30.0) -> Any:
            _ = timeout_s
            yield session

    executor = HandleExecutor()
    res = await executor.execute(
        "host.load_peaks",
        {
            "resource": "cpu",
            "threshold_pct": 80.0,
            "window": {
                "start": w_start_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "end": w_end_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
        },
        _FakeReader(),  # type: ignore[arg-type]
        HostRuntimeContext(),
    )

    assert isinstance(res, Observation)
    assert session.list_dir_calls == 1
    assert session.max_aux_sources_in_flight >= 2

    # Windowed reading skipped .3..7 for primary cpu AND for aux mem/process!
    read_names = {Path(p).name for p in session.read_paths}
    for old_idx in range(3, 8):
        assert f"cpu.jsonl.{old_idx}" not in read_names
        assert f"mem.jsonl.{old_idx}" not in read_names
        assert f"process.jsonl.{old_idx}" not in read_names

    # Active files received known_size=None while immutable rotated archives received positive known_size
    assert session.known_sizes_by_path["/var/log/stackhand/cpu.jsonl"] is None
    assert session.known_sizes_by_path["/var/log/stackhand/cpu.jsonl.1"] == len(files["/var/log/stackhand/cpu.jsonl.1"])
    assert session.known_sizes_by_path["/var/log/stackhand/process.jsonl"] is None
    assert session.known_sizes_by_path["/var/log/stackhand/process.jsonl.1"] == len(
        files["/var/log/stackhand/process.jsonl.1"]
    )

    # Exact peak payload & deterministic warnings order: mem (permission_denied) strictly before diskio (missing)
    assert len(res.data) == 1
    row = _as_dict(res.data[0])
    other = _as_dict(row["other_resources"])
    assert _as_dict(other["mem"])["avg_pct"] == 68.5
    top_procs = _as_dict_list(row["top_processes"])
    assert top_procs[0]["process_name"] == "python3"
    mem_warn_idx = next(i for i, w in enumerate(res.warnings) if "mem.jsonl.1" in w)
    diskio_warn_idx = next(i for i, w in enumerate(res.warnings) if "diskio" in w)
    assert mem_warn_idx < diskio_warn_idx


async def test_h_p13_load_peaks_parallel_aux_fatal_error_deterministic_order() -> None:
    """H-P13: fatal TransportFailure from earlier aux source deterministically wins even when later aux fails faster."""
    from contextlib import asynccontextmanager

    end_ts = _unix(2026, 10, 27, 12, 0, 0)
    w_start_dt = datetime.fromtimestamp(end_ts - 3600, tz=UTC)
    w_end_dt = datetime.fromtimestamp(end_ts, tz=UTC)

    cpu_payload = _jsonl(
        {
            "name": "cpu",
            "tags": {"kind": "metric", "src": "cpu", "v": "1", "cpu": "cpu-total"},
            "fields": {"usage_idle": 5.0},
            "timestamp": end_ts - 1800,
        }
    ).encode("utf-8")
    entries = [
        DirEntry(name="cpu.jsonl", path="/var/log/stackhand/cpu.jsonl", kind="file", size_bytes=len(cpu_payload), mtime=w_end_dt, mode=0o100644),
        DirEntry(name="mem.jsonl", path="/var/log/stackhand/mem.jsonl", kind="file", size_bytes=64, mtime=w_end_dt, mode=0o100644),
        DirEntry(name="process.jsonl", path="/var/log/stackhand/process.jsonl", kind="file", size_bytes=64, mtime=w_end_dt, mode=0o100644),
    ]
    proc_failed = asyncio.Event()

    class _FatalAuxSession(HostSession):
        def __init__(self) -> None:
            pass

        async def list_dir(self, path: str) -> list[DirEntry]:
            assert path == "/var/log/stackhand"
            return list(entries)

        async def read_file(
            self,
            path: str,
            *,
            max_bytes: int | None = None,
            known_size: int | None = None,
        ) -> bytes:
            _ = (max_bytes, known_size)
            if path.endswith("/cpu.jsonl"):
                return cpu_payload
            if path.endswith("/process.jsonl"):
                proc_failed.set()
                raise TransportFailure("timeout", "later-process-timeout", "ex")
            if path.endswith("/mem.jsonl"):
                await asyncio.wait_for(proc_failed.wait(), timeout=2.0)
                raise TransportFailure("unreachable", "earlier-mem-unreachable", "ex")
            raise AssertionError(f"unexpected path: {path}")

    class _FakeReader:
        @asynccontextmanager
        async def open_session(self, timeout_s: float = 30.0) -> Any:
            _ = timeout_s
            yield _FatalAuxSession()

    from stackhand.handles.catalog import LoadPeaksArgs, Window
    from stackhand.handles.history import host_load_peaks

    with pytest.raises(TransportFailure) as exc_info:
        await host_load_peaks(
            LoadPeaksArgs(
                resource="cpu",
                threshold_pct=80.0,
                window=Window.from_datetimes(w_start_dt, w_end_dt),
            ),
            _FakeReader(),  # type: ignore[arg-type]
            HostRuntimeContext(),
        )
    assert exc_info.value.error.subcode == "unreachable"
    assert exc_info.value.error.comment == "earlier-mem-unreachable"


async def test_h_p13_sched_jobs_parallel_jobs_and_runs_loading(monkeypatch: pytest.MonkeyPatch) -> None:
    """H-P13: host.sched_jobs loads jobs (full) + job_runs (windowed) concurrently with 1 list_dir and exact parity."""
    from contextlib import asynccontextmanager

    end_ts = _unix(2026, 10, 27, 12, 0, 0)
    w_start = end_ts - 28 * 3600
    w_start_dt = datetime.fromtimestamp(w_start, tz=UTC)
    w_end_dt = datetime.fromtimestamp(end_ts, tz=UTC)
    spans = _make_8_file_day_windows(end_ts)

    files: dict[str, bytes] = {}
    entries: list[DirEntry] = []

    def _add_file(name: str, payload: bytes, mtime_ts: int) -> None:
        path = f"/var/log/stackhand/{name}"
        files[path] = payload
        entries.append(
            DirEntry(
                name=name,
                path=path,
                kind="file",
                size_bytes=len(payload),
                mtime=datetime.fromtimestamp(mtime_ts, tz=UTC),
                mode=0o100644,
            )
        )

    # jobs: schedule snapshot lives in jobs.jsonl.1 while jobs.jsonl is empty -> proves jobs stays full-read!
    jobs_snap = _jsonl(
        {
            "name": "jobs",
            "tags": {"kind": "snapshot", "src": "jobs", "v": "1"},
            "fields": {
                "jobs_json": json.dumps(
                    [{"name": "nightly-backup", "schedule": "0 3 * * *", "target": "/usr/local/bin/backup.sh", "source": "cron"}]
                )
            },
            "timestamp": end_ts - 90_000,
        }
    ).encode("utf-8")
    _add_file("jobs.jsonl.1", jobs_snap, end_ts - 90_000)
    _add_file("jobs.jsonl", b"", end_ts)

    # job_runs: 8 rotated files with continuous coverage & 1 run per day
    for idx, (suffix, f_start, f_stop) in enumerate(spans):
        recs: list[dict[str, Any]] = []
        if idx == 0:
            recs.append(_cov("job_runs", "open", f_start, f_start, timestamp=f_start))
        ts = f_start
        while ts < f_stop:
            nxt = min(ts + 3600, f_stop)
            recs.append(_cov("job_runs", "advance", ts, nxt, timestamp=nxt))
            ts = nxt
        run_ts = f_start + 1800
        recs.append(
            {
                "name": "job_runs",
                "tags": {"kind": "event", "src": "job_runs", "v": "1"},
                "fields": {
                    "job": "nightly-backup",
                    "started_at": run_ts,
                    "finished_at": run_ts + 45,
                    "duration_s": 45.0,
                    "exit_code": 0,
                    "source_pos": f"run-{idx}",
                },
                "timestamp": run_ts + 45,
            }
        )
        _add_file(f"job_runs.jsonl{suffix}", _jsonl(*recs).encode("utf-8"), f_stop)

    both_sources_in_flight = asyncio.Event()

    class _SchedConcurrentSession(HostSession):
        def __init__(self, *, use_barrier: bool) -> None:
            self.use_barrier = use_barrier
            self.list_dir_calls = 0
            self.read_paths: list[str] = []
            self.in_flight_counts: dict[str, int] = {}
            self.max_sources_in_flight = 0

        async def list_dir(self, path: str) -> list[DirEntry]:
            assert path == "/var/log/stackhand"
            self.list_dir_calls += 1
            return list(entries)

        async def read_file(
            self,
            path: str,
            *,
            max_bytes: int | None = None,
            known_size: int | None = None,
        ) -> bytes:
            _ = (max_bytes, known_size)
            self.read_paths.append(path)
            src = Path(path).name.split(".jsonl", 1)[0]
            self.in_flight_counts[src] = self.in_flight_counts.get(src, 0) + 1
            in_flight_srcs = {k for k, v in self.in_flight_counts.items() if v > 0}
            self.max_sources_in_flight = max(self.max_sources_in_flight, len(in_flight_srcs))
            if self.use_barrier and {"jobs", "job_runs"} <= in_flight_srcs:
                both_sources_in_flight.set()
            try:
                if self.use_barrier and Path(path).name in {"jobs.jsonl", "job_runs.jsonl"}:
                    await asyncio.wait_for(both_sources_in_flight.wait(), timeout=2.0)
                return files[path]
            finally:
                self.in_flight_counts[src] = max(0, self.in_flight_counts.get(src, 1) - 1)

    def _make_reader(sess: _SchedConcurrentSession) -> Any:
        class _R:
            @asynccontextmanager
            async def open_session(self, timeout_s: float = 30.0) -> Any:
                _ = timeout_s
                yield sess

        return _R()

    args = {
        "window": {
            "start": w_start_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end": w_end_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
    }
    executor = HandleExecutor()

    sess_win = _SchedConcurrentSession(use_barrier=True)
    res_win = await executor.execute("host.sched_jobs", args, _make_reader(sess_win), HostRuntimeContext())
    assert isinstance(res_win, Observation)
    assert sess_win.list_dir_calls == 1
    assert sess_win.max_sources_in_flight == 2

    read_names = {Path(p).name for p in sess_win.read_paths}
    assert {"jobs.jsonl", "jobs.jsonl.1"} <= read_names
    for old_idx in range(3, 8):
        assert f"job_runs.jsonl.{old_idx}" not in read_names

    # Compare bit-for-bit against forced full-archive reading
    _wrap_full_read_loader(monkeypatch)
    sess_full = _SchedConcurrentSession(use_barrier=False)
    res_full = await executor.execute("host.sched_jobs", args, _make_reader(sess_full), HostRuntimeContext())
    assert isinstance(res_full, Observation)
    assert len({Path(p).name for p in sess_full.read_paths}) == 10  # 2 jobs + 8 job_runs
    assert res_win.wire() == res_full.wire()


async def test_h_p13_windowed_equivalence_docker_container_resources_8_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H-P13: 8-file docker.container_resources windowed reading skips .3..7 and matches full read bit-for-bit."""
    end_ts = _unix(2026, 10, 27, 12, 0, 0)
    w_start = end_ts - 28 * 3600
    w_start_dt = datetime.fromtimestamp(w_start, tz=UTC)
    w_end_dt = datetime.fromtimestamp(end_ts, tz=UTC)
    spans = _make_8_file_day_windows(end_ts)

    async with FixtureHost() as host:
        rx_c1 = 1_000_000
        tx_c1 = 500_000
        rd_c1 = 2_000_000
        wr_c1 = 1_500_000
        rx_c2 = 300_000
        tx_c2 = 150_000
        reset_at = end_ts - 10 * 3600

        for suffix, f_start, f_stop in spans:
            lines: list[str] = []
            if suffix == ".5":
                # Malformed line outside window -> must NOT affect warnings in either mode
                lines.append("{corrupt-old-archive-line")
            ts = f_start
            while ts < f_stop:
                if ts == reset_at:
                    # Mid-window counter reset for container 1
                    rx_c1 = 10_000
                    tx_c1 = 5_000
                else:
                    rx_c1 += 30_000
                    tx_c1 += 15_000
                rd_c1 += 60_000
                wr_c1 += 45_000
                rx_c2 += 12_000
                tx_c2 += 9_000
                recs = [
                    {
                        "name": "docker_container_cpu",
                        "tags": {"kind": "metric", "src": "container_resources", "v": "1", "container_id": "cid-web", "container_name": "web"},
                        "fields": {"usage_percent": 15.0 + (ts % 900) / 100.0},
                        "timestamp": ts,
                    },
                    {
                        "name": "docker_container_mem",
                        "tags": {"kind": "metric", "src": "container_resources", "v": "1", "container_id": "cid-web", "container_name": "web"},
                        "fields": {"usage": 200_000_000 + (ts % 3600) * 100},
                        "timestamp": ts,
                    },
                    {
                        "name": "docker_container_blkio",
                        "tags": {"kind": "metric", "src": "container_resources", "v": "1", "container_id": "cid-web", "container_name": "web", "device": "total"},
                        "fields": {"io_service_bytes_recursive_read": rd_c1, "io_service_bytes_recursive_write": wr_c1},
                        "timestamp": ts,
                    },
                    {
                        "name": "docker_container_net",
                        "tags": {"kind": "metric", "src": "container_resources", "v": "1", "container_id": "cid-web", "container_name": "web", "network": "total"},
                        "fields": {"rx_bytes": rx_c1, "tx_bytes": tx_c1},
                        "timestamp": ts,
                    },
                    {
                        "name": "docker_container_net",
                        "tags": {"kind": "metric", "src": "container_resources", "v": "1", "container_id": "cid-api", "container_name": "api", "network": "total"},
                        "fields": {"rx_bytes": rx_c2, "tx_bytes": tx_c2},
                        "timestamp": ts,
                    },
                ]
                for rec in recs:
                    lines.append(json.dumps(rec, separators=(",", ":")))
                if suffix == ".1" and ts == w_start + 3600:
                    # Malformed line INSIDE window -> must produce identical warning in both modes
                    lines.append("{corrupt-in-window-line")
                ts += 300
            host.write_fixture_file(
                f"/var/log/stackhand/container_resources.jsonl{suffix}",
                "\n".join(lines) + "\n",
                mtime=datetime.fromtimestamp(f_stop, tz=UTC),
            )

        reader = host.make_reader(retry_delay_s=0.02)
        executor = HandleExecutor()
        args = {
            "window": {
                "start": w_start_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "end": w_end_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        }

        host.reset_audit()
        res_win = await executor.execute("docker.container_resources", args, reader, HostRuntimeContext())
        assert isinstance(res_win, Observation)
        opened_win = {Path(p).name for op, p in host.sftp_ops if op == "open"}
        assert opened_win == {
            "container_resources.jsonl",
            "container_resources.jsonl.1",
            "container_resources.jsonl.2",
        }
        # Confirm 0 fstat() on rotated archives .1 and .2!
        fstat_win = {Path(p).name for op, p in host.sftp_ops if op == "fstat"}
        assert fstat_win == {"container_resources.jsonl"}

        _wrap_full_read_loader(monkeypatch)
        host.reset_audit()
        res_full = await executor.execute("docker.container_resources", args, reader, HostRuntimeContext())
        assert isinstance(res_full, Observation)
        opened_full = {Path(p).name for op, p in host.sftp_ops if op == "open"}
        assert len(opened_full) == 8
        assert res_win.wire() == res_full.wire()


async def test_h_p13_windowed_equivalence_load_peaks_and_profile_diskio_8_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H-P13: 8-file disk_io cumulative counters in load_peaks & load_profile skip .3..7 and match full read bit-for-bit."""
    end_ts = _unix(2026, 10, 27, 12, 0, 0)
    w_start = end_ts - 28 * 3600
    w_start_dt = datetime.fromtimestamp(w_start, tz=UTC)
    w_end_dt = datetime.fromtimestamp(end_ts, tz=UTC)
    peak_start = end_ts - 6 * 3600
    peak_end = peak_start + 1500
    spans = _make_8_file_day_windows(end_ts)

    async with FixtureHost() as host:
        io_ms = 1_000_000.0
        proc_r = 10_000.0
        proc_w = 5_000.0

        for suffix, f_start, f_stop in spans:
            dio_recs: list[dict[str, Any]] = []
            cpu_recs: list[dict[str, Any]] = []
            mem_recs: list[dict[str, Any]] = []
            proc_recs: list[dict[str, Any]] = []
            ts = f_start
            while ts < f_stop:
                # 90% disk busy during peak_start..peak_end (270_000 ms per 300 s), 20% otherwise (60_000 ms)
                delta_io = 270_000.0 if peak_start < ts <= peak_end else 60_000.0
                io_ms += delta_io
                proc_r += 600_000.0 if peak_start <= ts <= peak_end else 30_000.0
                proc_w += 300_000.0 if peak_start <= ts <= peak_end else 15_000.0
                dio_recs.append(
                    {
                        "name": "diskio",
                        "tags": {"kind": "metric", "src": "diskio", "v": "1", "name": "sda"},
                        "fields": {"io_time": io_ms},
                        "timestamp": ts,
                    }
                )
                cpu_recs.append(
                    {
                        "name": "cpu",
                        "tags": {"kind": "metric", "src": "cpu", "v": "1", "cpu": "cpu-total"},
                        "fields": {"usage_idle": 30.0 if peak_start <= ts <= peak_end else 80.0},
                        "timestamp": ts,
                    }
                )
                mem_recs.append(
                    {
                        "name": "mem",
                        "tags": {"kind": "metric", "src": "mem", "v": "1"},
                        "fields": {"used_percent": 55.0},
                        "timestamp": ts,
                    }
                )
                proc_recs.append(
                    {
                        "name": "procstat",
                        "tags": {"kind": "metric", "src": "process", "v": "1", "process_name": "postgres"},
                        "fields": {
                            "pid": 9001,
                            "created_at": 100,
                            "cpu_usage": 40.0,
                            "memory_rss": 400_000_000,
                            "disk_read_bytes": proc_r,
                            "disk_write_bytes": proc_w,
                        },
                        "timestamp": ts,
                    }
                )
                ts += 300

            mtime = datetime.fromtimestamp(f_stop, tz=UTC)
            host.write_fixture_file(f"/var/log/stackhand/diskio.jsonl{suffix}", _jsonl(*dio_recs), mtime=mtime)
            host.write_fixture_file(f"/var/log/stackhand/cpu.jsonl{suffix}", _jsonl(*cpu_recs), mtime=mtime)
            host.write_fixture_file(f"/var/log/stackhand/mem.jsonl{suffix}", _jsonl(*mem_recs), mtime=mtime)
            host.write_fixture_file(f"/var/log/stackhand/process.jsonl{suffix}", _jsonl(*proc_recs), mtime=mtime)

        reader = host.make_reader(retry_delay_s=0.02)
        executor = HandleExecutor()
        win_arg = {
            "start": w_start_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end": w_end_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

        # 1. host.load_peaks(resource="disk_io")
        host.reset_audit()
        peaks_win = await executor.execute(
            "host.load_peaks",
            {"resource": "disk_io", "threshold_pct": 80.0, "window": win_arg},
            reader,
            HostRuntimeContext(),
        )
        assert isinstance(peaks_win, Observation)
        assert len(peaks_win.data) == 1
        opened_peaks_win = {Path(p).name for op, p in host.sftp_ops if op == "open"}
        for src in ("diskio", "cpu", "mem", "process"):
            for old_idx in range(3, 8):
                assert f"{src}.jsonl.{old_idx}" not in opened_peaks_win

        # 2. host.load_profile(resource="disk_io")
        host.reset_audit()
        prof_win = await executor.execute(
            "host.load_profile",
            {"resource": "disk_io", "step": "hour", "window": win_arg},
            reader,
            HostRuntimeContext(),
        )
        assert isinstance(prof_win, Observation)
        opened_prof_win = {Path(p).name for op, p in host.sftp_ops if op == "open"}
        assert opened_prof_win == {"diskio.jsonl", "diskio.jsonl.1", "diskio.jsonl.2"}

        # Compare both handles bit-for-bit against forced full 8-file reading
        _wrap_full_read_loader(monkeypatch)
        peaks_full = await executor.execute(
            "host.load_peaks",
            {"resource": "disk_io", "threshold_pct": 80.0, "window": win_arg},
            reader,
            HostRuntimeContext(),
        )
        prof_full = await executor.execute(
            "host.load_profile",
            {"resource": "disk_io", "step": "hour", "window": win_arg},
            reader,
            HostRuntimeContext(),
        )
        assert isinstance(peaks_full, Observation)
        assert isinstance(prof_full, Observation)
        assert peaks_win.wire() == peaks_full.wire()
        assert prof_win.wire() == prof_full.wire()


async def test_h_p13_windowed_equivalence_event_handles_8_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H-P13: 8-file event handles (web.errors, host.log_errors, docker.container_events) skip .3..7 and match bit-for-bit."""
    end_ts = _unix(2026, 10, 27, 12, 0, 0)
    w_start = end_ts - 28 * 3600
    w_start_dt = datetime.fromtimestamp(w_start, tz=UTC)
    w_end_dt = datetime.fromtimestamp(end_ts, tz=UTC)
    spans = _make_8_file_day_windows(end_ts)

    async with FixtureHost() as host:
        dup_ev_ts = end_ts - 4 * 3600  # right at .1 / active rotation seam
        for idx, (suffix, f_start, f_stop) in enumerate(spans):
            web_recs: list[dict[str, Any]] = []
            log_recs: list[dict[str, Any]] = []
            ctr_recs: list[dict[str, Any]] = []

            if idx == 0:
                web_recs.append(_cov("web_errors", "open", f_start, f_start, site="shop.local", timestamp=f_start))
                web_recs.append(_cov("web_errors", "open", f_start, f_start, site="api.local", timestamp=f_start))
                log_recs.append(_cov("log_errors", "open", f_start, f_start, timestamp=f_start))
                ctr_recs.append(_cov("container_events", "open", f_start, f_start, timestamp=f_start))
            if suffix == ".5":
                # Old retired site present ONLY in .5 (outside window)
                web_recs.append(
                    {
                        "name": "web_errors",
                        "tags": {"kind": "event", "src": "web_errors", "v": "1", "site": "legacy.local"},
                        "fields": {"status_code": 502, "url": "/old", "source_pos": "leg-1"},
                        "timestamp": f_start + 120,
                    }
                )

            ts = f_start
            while ts < f_stop:
                nxt = min(ts + 3600, f_stop)
                web_recs.append(_cov("web_errors", "advance", ts, nxt, site="shop.local", timestamp=nxt))
                web_recs.append(_cov("web_errors", "advance", ts, nxt, site="api.local", timestamp=nxt))
                log_recs.append(_cov("log_errors", "advance", ts, nxt, timestamp=nxt))
                ctr_recs.append(_cov("container_events", "advance", ts, nxt, timestamp=nxt))
                ts = nxt

            ev_ts = f_start + 1800
            web_recs.append(
                {
                    "name": "web_errors",
                    "tags": {"kind": "event", "src": "web_errors", "v": "1", "site": "shop.local"},
                    "fields": {"status_code": 502, "url": "/checkout", "source_pos": f"shop-{idx}"},
                    "timestamp": ev_ts,
                }
            )
            web_recs.append(
                {
                    "name": "web_errors",
                    "tags": {"kind": "event", "src": "web_errors", "v": "1", "site": "api.local"},
                    "fields": {"status_code": 500, "url": "/v1/orders", "source_pos": f"api-{idx}"},
                    "timestamp": ev_ts + 60,
                }
            )
            # Duplicate source_pos across .1 and active to prove cross-file dedup parity
            if suffix in {".1", ""}:
                web_recs.append(
                    {
                        "name": "web_errors",
                        "tags": {"kind": "event", "src": "web_errors", "v": "1", "site": "shop.local"},
                        "fields": {"status_code": 503, "url": "/seam", "source_pos": "seam-pos-99"},
                        "timestamp": dup_ev_ts,
                    }
                )
            log_recs.append(
                {
                    "name": "log_errors",
                    "tags": {"kind": "event", "src": "log_errors", "v": "1"},
                    "fields": {"unit": "nginx.service", "priority": 3, "message": "upstream timeout", "source_pos": f"log-{idx}"},
                    "timestamp": ev_ts,
                }
            )
            ctr_recs.append(
                {
                    "name": "container_events",
                    "tags": {"kind": "event", "src": "container_events", "v": "1"},
                    "fields": {
                        "container_id": "cid-app",
                        "container_name": "app",
                        "action": "die",
                        "source_pos": f"ctr-die-{idx}",
                    },
                    "timestamp": ev_ts,
                }
            )
            ctr_recs.append(
                {
                    "name": "container_events",
                    "tags": {"kind": "event", "src": "container_events", "v": "1"},
                    "fields": {
                        "container_id": "cid-app",
                        "container_name": "app",
                        "action": "start",
                        "source_pos": f"ctr-start-{idx}",
                    },
                    "timestamp": ev_ts + 10,
                }
            )

            mtime = datetime.fromtimestamp(f_stop, tz=UTC)
            host.write_fixture_file(f"/var/log/stackhand/web_errors.jsonl{suffix}", _jsonl(*web_recs), mtime=mtime)
            host.write_fixture_file(f"/var/log/stackhand/log_errors.jsonl{suffix}", _jsonl(*log_recs), mtime=mtime)
            host.write_fixture_file(
                f"/var/log/stackhand/container_events.jsonl{suffix}",
                _jsonl(*ctr_recs),
                mtime=mtime,
            )

        reader = host.make_reader(retry_delay_s=0.02)
        executor = HandleExecutor()
        win_arg = {
            "window": {
                "start": w_start_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "end": w_end_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        }

        win_results: dict[str, Observation] = {}
        for handle_name, src in (
            ("web.errors", "web_errors"),
            ("host.log_errors", "log_errors"),
            ("docker.container_events", "container_events"),
        ):
            host.reset_audit()
            res = await executor.execute(handle_name, win_arg, reader, HostRuntimeContext())
            assert isinstance(res, Observation)
            opened = {Path(p).name for op, p in host.sftp_ops if op == "open"}
            assert opened == {f"{src}.jsonl", f"{src}.jsonl.1", f"{src}.jsonl.2"}
            win_results[handle_name] = res

        _wrap_full_read_loader(monkeypatch)
        for handle_name in ("web.errors", "host.log_errors", "docker.container_events"):
            res_full = await executor.execute(handle_name, win_arg, reader, HostRuntimeContext())
            assert isinstance(res_full, Observation)
            assert win_results[handle_name].wire() == res_full.wire()


async def test_h_p13_windowed_no_data_reads_all_archives_for_exact_earliest_ts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H-P13: 0 domain observations in window (no_data) MUST read all older archives for exact earliest_available_ts."""
    end_ts = _unix(2026, 10, 27, 12, 0, 0)
    # Request window [end_ts - 28h, end_ts], while archive history ends 48h ago (data only in [end_ts - 9d, end_ts - 48h])!
    w_start_dt = datetime.fromtimestamp(end_ts - 28 * 3600, tz=UTC)
    w_end_dt = datetime.fromtimestamp(end_ts, tz=UTC)
    old_end = end_ts - 48 * 3600
    spans = _make_8_file_day_windows(old_end)

    async with FixtureHost() as host:
        for idx, (suffix, f_start, f_stop) in enumerate(spans):
            cr_rec = {
                "name": "docker_container_cpu",
                "tags": {"kind": "metric", "src": "container_resources", "v": "1", "container_id": "cid-1", "container_name": "app"},
                "fields": {"usage_percent": 12.0},
                "timestamp": f_start + 60,
            }
            we_rec = {
                "name": "web_errors",
                "tags": {"kind": "event", "src": "web_errors", "v": "1", "site": "shop.local"},
                "fields": {"status_code": 500, "url": "/old", "source_pos": f"old-{idx}"},
                "timestamp": f_start + 120,
            }
            dio_recs = [
                {
                    "name": "diskio",
                    "tags": {"kind": "metric", "src": "diskio", "v": "1", "name": "sda"},
                    "fields": {"io_time": 1000.0 + idx * 100.0},
                    "timestamp": f_start + 180,
                }
            ]
            # Degenerate case: put ONLY 1 solitary diskio sample inside the window in active (cannot form delta pair!)
            if suffix == "":
                dio_recs.append(
                    {
                        "name": "diskio",
                        "tags": {"kind": "metric", "src": "diskio", "v": "1", "name": "sda"},
                        "fields": {"io_time": 9000.0},
                        "timestamp": end_ts - 600,
                    }
                )
            mtime = datetime.fromtimestamp(f_stop, tz=UTC)
            host.write_fixture_file(f"/var/log/stackhand/container_resources.jsonl{suffix}", _jsonl(cr_rec), mtime=mtime)
            host.write_fixture_file(f"/var/log/stackhand/web_errors.jsonl{suffix}", _jsonl(we_rec), mtime=mtime)
            host.write_fixture_file(f"/var/log/stackhand/diskio.jsonl{suffix}", _jsonl(*dio_recs), mtime=mtime)

        reader = host.make_reader(retry_delay_s=0.02)
        executor = HandleExecutor()
        win_dict = {
            "start": w_start_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end": w_end_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

        cases: list[tuple[str, dict[str, Any], str]] = [
            ("docker.container_resources", {"window": win_dict}, "container_resources"),
            ("web.errors", {"window": win_dict}, "web_errors"),
            ("host.load_peaks", {"resource": "disk_io", "threshold_pct": 80.0, "window": win_dict}, "diskio"),
        ]

        win_errors: dict[str, HandleError] = {}
        for handle_name, args, src in cases:
            host.reset_audit()
            res = await executor.execute(handle_name, args, reader, HostRuntimeContext())
            assert isinstance(res, HandleError)
            assert res.code == "no-data-for-period"
            opened = {Path(p).name for op, p in host.sftp_ops if op == "open"}
            # ALL 8 files MUST have been read so earliest_available_ts from .7 is exact!
            assert f"{src}.jsonl.7" in opened
            assert len(opened) == 8
            win_errors[handle_name] = res

        _wrap_full_read_loader(monkeypatch)
        for handle_name, args, _src in cases:
            res_full = await executor.execute(handle_name, args, reader, HostRuntimeContext())
            assert isinstance(res_full, HandleError)
            assert win_errors[handle_name].wire() == res_full.wire()


async def test_h_p13_windowed_unordered_class0_and_empty_wave_boundary_fall_back_safely() -> None:
    """H-P13: class-0 unordered archives, empty/errored wave boundary, and legacy mock read_file without known_size."""
    end_ts = _unix(2026, 10, 27, 12, 0, 0)
    w_start = end_ts - 6 * 3600

    # --- Case A: unordered class-0 archive filename falls back to full reading ---
    async with FixtureHost() as host:
        for name, ts in (
            ("cpu.jsonl", end_ts - 600),
            ("cpu.jsonl.1", end_ts - 4 * 3600),
            ("cpu.jsonl.2", end_ts - 12 * 3600),
            ("cpu.jsonl.3", end_ts - 24 * 3600),
            ("cpu.2026-10-20.jsonl", end_ts - 2 * 3600),  # class 0 (no epoch timestamp), holds in-window data!
        ):
            rec = {
                "name": "cpu",
                "tags": {"kind": "metric", "src": "cpu", "v": "1", "cpu": "cpu-total", "srcfile": name},
                "fields": {"usage_idle": 50.0},
                "timestamp": ts,
            }
            host.write_fixture_file(f"/var/log/stackhand/{name}", _jsonl(rec), mtime=datetime.fromtimestamp(ts, tz=UTC))

        reader = host.make_reader(retry_delay_s=0.02)
        async with reader.open_session(10.0) as session:
            host.reset_audit()
            loaded = await load_source_observations(
                session,
                "cpu",
                HostRuntimeContext(),
                window_start_ts=w_start,
                window_end_ts=end_ts,
                safety_margin_s=3600.0,
            )
            assert loaded.all_files_read is True
            assert len(loaded.files_read) == 5
            assert "cpu.2026-10-20.jsonl" in loaded.files_read
            assert "cpu.jsonl.3" in loaded.files_read

    # --- Case B: empty OR unreadable oldest file in Wave 1 (.2) must NOT prematurely stop before .3 ---
    for fail_mode in ("empty", "permission-denied"):
        async with FixtureHost() as host:
            specs = [
                ("cpu.jsonl", end_ts - 600, True),
                ("cpu.jsonl.1", end_ts - 10 * 3600, True),  # already <= cutoff_ts, yet .2 is oldest in Wave 1!
                ("cpu.jsonl.2", end_ts - 14 * 3600, False),
                ("cpu.jsonl.3", end_ts - 20 * 3600, True),
                ("cpu.jsonl.4", end_ts - 36 * 3600, True),
            ]
            for name, ts, write_rec in specs:
                payload = (
                    _jsonl(
                        {
                            "name": "cpu",
                            "tags": {"kind": "metric", "src": "cpu", "v": "1", "cpu": "cpu-total"},
                            "fields": {"usage_idle": 40.0},
                            "timestamp": ts,
                        }
                    )
                    if write_rec
                    else ""
                )
                host.write_fixture_file(f"/var/log/stackhand/{name}", payload, mtime=datetime.fromtimestamp(ts, tz=UTC))
            if fail_mode == "permission-denied":
                host.denied_open_paths.add("/var/log/stackhand/cpu.jsonl.2")

            reader = host.make_reader(retry_delay_s=0.02)
            async with reader.open_session(10.0) as session:
                loaded = await load_source_observations(
                    session,
                    "cpu",
                    HostRuntimeContext(),
                    window_start_ts=w_start,
                    window_end_ts=end_ts,
                    safety_margin_s=3600.0,
                )
                # Wave 2 MUST have been read so cpu.jsonl.3 is included!
                assert "cpu.jsonl.3" in loaded.files_read
                assert "cpu.jsonl.4" in loaded.files_read

    # --- Case C: external mock session whose read_file does NOT accept known_size works seamlessly ---
    legacy_payload = _jsonl(
        {
            "name": "cpu",
            "tags": {"kind": "metric", "src": "cpu", "v": "1", "cpu": "cpu-total"},
            "fields": {"usage_idle": 33.0},
            "timestamp": end_ts - 300,
        }
    ).encode("utf-8")

    class _LegacyMockSession:
        async def list_dir(self, path: str) -> list[DirEntry]:
            assert path == "/var/log/stackhand"
            return [
                DirEntry(
                    name="cpu.jsonl.1",
                    path="/var/log/stackhand/cpu.jsonl.1",
                    kind="file",
                    size_bytes=len(legacy_payload),
                    mtime=datetime.fromtimestamp(end_ts - 300, tz=UTC),
                    mode=0o100644,
                )
            ]

        async def read_file(self, path: str, *, max_bytes: int | None = None) -> bytes:
            _ = (path, max_bytes)
            return legacy_payload

    legacy_loaded = await load_source_observations(
        _LegacyMockSession(),  # type: ignore[arg-type]
        "cpu",
        HostRuntimeContext(),
    )
    assert legacy_loaded.files_read == ("cpu.jsonl.1",)
    assert len(legacy_loaded.observations) == 1


async def test_h_p13_windowed_telegraf_class2_multiwave_and_narrow_peak_span(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H-P13: Telegraf timestamped class-2 archives, Wave-2 stop (skipping .7), and narrow aux peak span on 5-day window."""
    end_ts = _unix(2026, 10, 27, 12, 0, 0)
    # 5-day primary window -> primary cpu MUST read Wave 1 + Wave 2 (skipping only oldest 7th archive),
    # while peak sits strictly in last 2 hours -> aux mem/process read ONLY Wave 1 (active + 2 newest archives)!
    w_start = end_ts - 5 * 86_400
    w_start_dt = datetime.fromtimestamp(w_start, tz=UTC)
    w_end_dt = datetime.fromtimestamp(end_ts, tz=UTC)
    peak_t1 = end_ts - 2 * 3600
    peak_t2 = peak_t1 + 600
    spans = _make_8_file_day_windows(end_ts)

    async with FixtureHost() as host:
        oldest_cpu_arch = ""
        oldest_mem_arch = ""
        mid_mem_arch = ""
        for rot_pos, (suffix, f_start, f_stop) in enumerate(spans):
            # Use Telegraf native class-2 timestamped filenames for rotated archives: <src>.YYYY-MM-DD-<epoch>.jsonl
            if suffix:
                date_str = datetime.fromtimestamp(f_stop, tz=UTC).strftime("%Y-%m-%d")
                cpu_name = f"cpu.{date_str}-{f_stop}.jsonl"
                mem_name = f"mem.{date_str}-{f_stop}.jsonl"
                proc_name = f"process.{date_str}-{f_stop}.jsonl"
            else:
                cpu_name = "cpu.jsonl"
                mem_name = "mem.jsonl"
                proc_name = "process.jsonl"
            if rot_pos == 0:
                oldest_cpu_arch = cpu_name
                oldest_mem_arch = mem_name
            if rot_pos == 3:
                mid_mem_arch = mem_name

            cpu_recs = [
                {
                    "name": "cpu",
                    "tags": {"kind": "metric", "src": "cpu", "v": "1", "cpu": "cpu-total"},
                    "fields": {"usage_idle": 6.0 if peak_t1 <= t <= peak_t2 else 78.0},
                    "timestamp": t,
                }
                for t in range(f_start, f_stop, 300)
            ]
            mem_recs = [
                {
                    "name": "mem",
                    "tags": {"kind": "metric", "src": "mem", "v": "1"},
                    "fields": {"used_percent": 61.25},
                    "timestamp": t,
                }
                for t in range(f_start, f_stop, 300)
            ]
            proc_recs = [
                {
                    "name": "procstat",
                    "tags": {"kind": "metric", "src": "process", "v": "1", "process_name": "worker"},
                    "fields": {"pid": 700, "created_at": 1, "cpu_usage": 82.0, "memory_rss": 128_000_000},
                    "timestamp": t,
                }
                for t in range(f_start, f_stop, 300)
            ]
            mtime = datetime.fromtimestamp(f_stop, tz=UTC)
            host.write_fixture_file(f"/var/log/stackhand/{cpu_name}", _jsonl(*cpu_recs), mtime=mtime)
            host.write_fixture_file(f"/var/log/stackhand/{mem_name}", _jsonl(*mem_recs), mtime=mtime)
            host.write_fixture_file(f"/var/log/stackhand/{proc_name}", _jsonl(*proc_recs), mtime=mtime)

        reader = host.make_reader(retry_delay_s=0.02)
        executor = HandleExecutor()
        args = {
            "resource": "cpu",
            "threshold_pct": 80.0,
            "window": {
                "start": w_start_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "end": w_end_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
        }

        host.reset_audit()
        res_win = await executor.execute("host.load_peaks", args, reader, HostRuntimeContext())
        assert isinstance(res_win, Observation)
        opened_names = {Path(p).name for op, p in host.sftp_ops if op == "open"}
        cpu_opened = {n for n in opened_names if n.startswith("cpu.")}
        mem_opened = {n for n in opened_names if n.startswith("mem.")}
        proc_opened = {n for n in opened_names if n.startswith("process.")}

        # Primary 5-day window needed Wave 1 (3) + Wave 2 (4) = 7 files, skipping ONLY oldest 7th archive!
        assert len(cpu_opened) == 7
        assert oldest_cpu_arch not in cpu_opened
        # Aux mem & process used narrower peak span [peak_t1, peak_t2 + 1s) -> ONLY Wave 1 (3 files)!
        assert len(mem_opened) == 3
        assert len(proc_opened) == 3
        assert oldest_mem_arch not in mem_opened
        assert mid_mem_arch not in mem_opened

        # Bit-for-bit identical to forced full 24-file read!
        _wrap_full_read_loader(monkeypatch)
        res_full = await executor.execute("host.load_peaks", args, reader, HostRuntimeContext())
        assert isinstance(res_full, Observation)
        assert res_win.wire() == res_full.wire()




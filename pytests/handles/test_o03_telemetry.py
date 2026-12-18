"""O-03 & O-04 (04.6) Group H observability tests aligned with OD-002.

Covers:
- 03.2 / T02: SSH connection attempt telemetry (auth_rejected, host_key_rejected, timeout,
  unreachable, key_parse_error, cancelled, ok, error_code, duration_ns excluding retry sleep).
- 03.3 / T03: Proof of zero result, SafeCoverageBounds & OD-002 flat coverage fields
  (coverage_known, full_coverage, covered_intervals, uncovered_intervals, gap_count,
  missing_reason), and Type-B empty-lines excerpt window/observed_at preservation.
- 03.5 / T05 & T13: Pre-execution invalid-param (0 SSH, source_kind='validation') vs post-SSH
  invalid-param, and all 36 CATALOG handles (handle_class / OD-002 tool_class / source_kind).
- 04.6: Duck-typed ReplaySentinelCredentials guard across HostReader, HandleExecutor,
  SystemToolkitInstaller (install/reconcile_install/compensate_install), and SystemServerRemover.
- Wire-format invariance & secret scrubbing.

100% CPU-only, deterministic, zero-sleep tests using embedded local ``FixtureHost`` and mocks.
"""

from __future__ import annotations

import asyncio
import errno
import json
import time
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, cast

import asyncssh
import pytest
from pydantic import JsonValue

from stackhand.app.servers import InstallIntent, TransportCredentials
from stackhand.handles import (
    CATALOG,
    Arguments,
    Connection,
    CoverageEvaluation,
    CoverageGap,
    CoverageInterval,
    HandleError,
    HandleExecutionOutcome,
    HandleExecutor,
    HandleTelemetryMeta,
    HostReader,
    HostRuntimeContext,
    InstallPolicy,
    Observation,
    RoleName,
    SafeCoverageBounds,
    SshConnectAttempt,
    SystemServerRemover,
    SystemToolkitInstaller,
    TransportFailure,
    WebAccessLogConfig,
    Window,
    classify_handle,
    classify_tool_class,
    collect_ssh_attempts,
    evaluate_event_coverage,
    excerpt_entry,
    infra_error,
    invalid_param,
    no_data,
    parse_observation_stream,
    safe_coverage_bounds_from_evaluations,
)

from ._ssh_fixture import FixtureHost, get_unused_localhost_port

WINDOW_1H = {"start": "2026-10-27T07:00:00Z", "end": "2026-10-27T08:00:00Z"}
FIXED_OBS_DT = datetime(2026, 10, 27, 8, 5, 17, tzinfo=UTC)
FIXED_OBS_ISO = "2026-10-27T08:05:17Z"


def _unix(y: int, m: int, d: int, hh: int = 0, mm: int = 0, ss: int = 0) -> int:
    return int(datetime(y, m, d, hh, mm, ss, tzinfo=UTC).timestamp())


def _jsonl(*records: dict[str, Any]) -> str:
    return "\n".join(json.dumps(rec, ensure_ascii=False) for rec in records) + "\n"


def _cov(
    src: str,
    state: str,
    c_from: int,
    c_through: int,
    *,
    position: str = "file-1@0",
    site: str | None = None,
    input_id: str | None = None,
    reason: str | None = None,
    timestamp: int | None = None,
) -> dict[str, Any]:
    tags: dict[str, str] = {"kind": "event", "src": src, "v": "1"}
    if site is not None:
        tags["site"] = site
    if input_id is not None:
        tags["input"] = input_id
    fields: dict[str, Any] = {
        "record_class": "coverage",
        "state": state,
        "from": c_from,
        "through": c_through,
        "position": position,
    }
    if reason is not None:
        fields["reason"] = reason
    return {
        "name": "coverage",
        "tags": tags,
        "fields": fields,
        "timestamp": c_through if timestamp is None else timestamp,
    }


def _event(
    name: str,
    src: str,
    event_ts: int,
    fields: dict[str, Any],
    *,
    site: str | None = None,
    input_id: str | None = None,
    source_pos: str | None = None,
) -> dict[str, Any]:
    tags: dict[str, str] = {"kind": "event", "src": src, "v": "1"}
    if site is not None:
        tags["site"] = site
    if input_id is not None:
        tags["input"] = input_id
    merged_fields: dict[str, Any] = {"event_ts": event_ts, **fields}
    if source_pos is not None:
        merged_fields["source_pos"] = source_pos
    return {"name": name, "tags": tags, "fields": merged_fields, "timestamp": event_ts}


def _metric(
    name: str,
    src: str,
    ts: int,
    fields: dict[str, Any],
    *,
    extra_tags: dict[str, str] | None = None,
) -> dict[str, Any]:
    tags: dict[str, str] = {"kind": "metric", "src": src, "v": "1"}
    if extra_tags:
        tags.update(extra_tags)
    return {"name": name, "tags": tags, "fields": fields, "timestamp": ts}


# ---------------------------------------------------------------------------
# 1. O-03 03.2 / T02 — SSH Connection Attempt Telemetry (OD-002 exact contract)
# ---------------------------------------------------------------------------


async def test_o03_02_ssh_auth_rejected_two_attempts_excludes_retry_sleep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """03.2 / T02 / OD-002: auth failure emits attempts 1 & 2 with duration_ns strictly excluding retry sleep."""
    async with FixtureHost() as host:
        wrong_key = asyncssh.generate_private_key("ssh-ed25519").export_private_key()
        wrong_conn = replace(host.make_connection(), private_key=wrong_key)
        observer_records: list[SshConnectAttempt] = []
        reader = HostReader(wrong_conn, retry_delay_s=5.0, attempt_observer=observer_records.append)

        # Deterministic fake monotonic_ns + zero-sleep interceptor for retry_delay_s=5.0
        fake_now_ns = [1_000_000_000]
        per_attempt_durations = iter([11_000_000, 17_000_000])
        real_connect = asyncssh.connect
        real_sleep = asyncio.sleep
        slept_delays: list[float] = []

        async def wrapped_connect(*args: Any, **kwargs: Any) -> Any:
            try:
                return await real_connect(*args, **kwargs)
            finally:
                fake_now_ns[0] += next(per_attempt_durations)

        async def instant_retry_sleep(delay: float, *args: Any, **kwargs: Any) -> Any:
            if delay == 5.0:
                slept_delays.append(delay)
                fake_now_ns[0] += int(delay * 1_000_000_000)
                return None
            return await real_sleep(delay, *args, **kwargs)

        monkeypatch.setattr(asyncssh, "connect", wrapped_connect)
        monkeypatch.setattr(asyncio, "sleep", instant_retry_sleep)
        monkeypatch.setattr(time, "monotonic_ns", lambda: fake_now_ns[0])

        call_observer_records: list[SshConnectAttempt] = []
        with collect_ssh_attempts() as scoped_records, pytest.raises(TransportFailure) as exc_info:
            await reader.before_delegate(attempt_observer=call_observer_records.append)

        assert exc_info.value.error.code == "infra"
        assert exc_info.value.error.subcode == "auth-rejected"
        assert slept_delays == [5.0]
        assert len(host.auth_attempts) == 2

        # All three collection channels (init observer, call observer, ContextVar collector) see identical attempts
        assert observer_records == call_observer_records == scoped_records
        assert len(scoped_records) == 2

        a1, a2 = scoped_records
        assert a1 == SshConnectAttempt(
            attempt_no=1,
            duration_ns=11_000_000,
            outcome="auth_rejected",
            terminates_retry=False,
            error_code="auth-rejected",
        )
        assert a2 == SshConnectAttempt(
            attempt_no=2,
            duration_ns=17_000_000,
            outcome="auth_rejected",
            terminates_retry=True,
            error_code="auth-rejected",
        )
        # Strictly excludes the 5_000_000_000 ns inter-attempt sleep!
        assert a1.duration_ns < 5_000_000_000
        assert a2.duration_ns < 5_000_000_000
        assert a1.to_safe_dict() == {
            "attempt_no": 1,
            "duration_ns": 11_000_000,
            "outcome": "auth_rejected",
            "terminates_retry": False,
            "error_code": "auth-rejected",
        }
        assert a2.to_safe_dict() == {
            "attempt_no": 2,
            "duration_ns": 17_000_000,
            "outcome": "auth_rejected",
            "terminates_retry": True,
            "error_code": "auth-rejected",
        }


async def test_o03_02_ssh_key_parse_error_before_attempt_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """03.2 / T02 / OD-002: corrupt private key emits attempt_no=0 key_parse_error with 0 connect calls."""
    async with FixtureHost() as host:
        bad_conn = replace(host.make_connection(), private_key=b"CORRUPT-PRIVATE-KEY-MATERIAL")
        reader = HostReader(bad_conn, retry_delay_s=0.0)

        connect_calls = 0

        async def forbidden_connect(*args: Any, **kwargs: Any) -> Any:
            nonlocal connect_calls
            connect_calls += 1
            raise AssertionError("asyncssh.connect must not be called on key parse error")

        monkeypatch.setattr(asyncssh, "connect", forbidden_connect)

        with collect_ssh_attempts() as attempts, pytest.raises(TransportFailure) as exc_info:
            await reader.before_delegate()

        assert exc_info.value.error.subcode == "auth-rejected"
        assert connect_calls == 0
        assert host.auth_attempts == []
        assert len(attempts) == 1
        assert attempts[0].attempt_no == 0
        assert attempts[0].outcome == "key_parse_error"
        assert attempts[0].terminates_retry is True
        assert attempts[0].error_code == "key-parse-error"
        assert attempts[0].duration_ns >= 0


async def test_o03_02_ssh_host_key_rejected_terminates_retry_immediately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """03.2 / T02 / OD-002: host-key rejection terminates retry loop immediately (0 attempt 2)."""
    async with FixtureHost() as host:
        other_host_key = asyncssh.generate_private_key("ssh-ed25519")
        host.write_known_hosts(key=other_host_key)
        reader = host.make_reader(retry_delay_s=0.0)

        real_connect = asyncssh.connect
        connect_calls = 0

        async def spy_connect(*args: Any, **kwargs: Any) -> Any:
            nonlocal connect_calls
            connect_calls += 1
            return await real_connect(*args, **kwargs)

        monkeypatch.setattr(asyncssh, "connect", spy_connect)

        # Case A: mismatched host key -> single attempt_no=1, host_key_rejected, terminates_retry=True
        with collect_ssh_attempts() as mismatch_attempts, pytest.raises(TransportFailure) as exc_info:
            await reader.before_delegate()

        assert exc_info.value.error.subcode == "unreachable"
        assert connect_calls == 1
        assert host.auth_attempts == []
        assert len(mismatch_attempts) == 1
        assert mismatch_attempts[0].attempt_no == 1
        assert mismatch_attempts[0].outcome == "host_key_rejected"
        assert mismatch_attempts[0].terminates_retry is True
        assert mismatch_attempts[0].error_code == "unreachable"
        assert mismatch_attempts[0].duration_ns >= 0

        # Case B: empty known_hosts file -> single attempt_no=1, host_key_rejected, terminates_retry=True
        connect_calls = 0
        host.known_hosts_path.write_text("", encoding="utf-8")
        with collect_ssh_attempts() as empty_kh_attempts, pytest.raises(TransportFailure) as empty_exc:
            await reader.before_delegate()

        assert empty_exc.value.error.subcode == "unreachable"
        assert connect_calls == 1
        assert len(empty_kh_attempts) == 1
        assert empty_kh_attempts[0].attempt_no == 1
        assert empty_kh_attempts[0].outcome == "host_key_rejected"
        assert empty_kh_attempts[0].terminates_retry is True
        assert empty_kh_attempts[0].error_code == "unreachable"

        # Case C: missing known_hosts path -> pre-attempt attempt_no=0, host_key_rejected, 0 connect calls
        connect_calls = 0
        missing_kh = str(Path(host.known_hosts_path).with_name("missing_known_hosts"))
        missing_reader = host.make_reader(
            connection=host.make_connection(known_hosts=missing_kh),
            retry_delay_s=0.0,
        )
        with collect_ssh_attempts() as missing_attempts, pytest.raises(TransportFailure) as missing_exc:
            await missing_reader.before_delegate()

        assert missing_exc.value.error.subcode == "unreachable"
        assert connect_calls == 0
        assert len(missing_attempts) == 1
        assert missing_attempts[0].attempt_no == 0
        assert missing_attempts[0].outcome == "host_key_rejected"
        assert missing_attempts[0].terminates_retry is True
        assert missing_attempts[0].error_code == "unreachable"


async def test_o03_02_ssh_timeout_unreachable_cancelled_and_retry_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """03.2 / T02 / OD-002: timeout, unreachable (refused/OSError), cancelled (re-raised), retry->ok recovery."""
    async with FixtureHost() as host:
        # 1. Real closed localhost port -> unreachable x2
        closed_port = get_unused_localhost_port()
        closed_reader = HostReader(host.make_connection(port=closed_port), retry_delay_s=0.0)
        with collect_ssh_attempts() as refused_attempts, pytest.raises(TransportFailure) as refused_exc:
            await closed_reader.before_delegate()
        assert refused_exc.value.error.subcode == "unreachable"
        assert [(a.attempt_no, a.outcome, a.terminates_retry, a.error_code) for a in refused_attempts] == [
            (1, "unreachable", False, "unreachable"),
            (2, "unreachable", True, "unreachable"),
        ]

        # 2. Mocked TimeoutError x2 (with zero-sleep synthetic monotonic clock proving sleep excluded)
        real_connect = asyncssh.connect
        real_sleep = asyncio.sleep
        fake_ns = [5_000_000_000]

        async def timeout_connect(*args: Any, **kwargs: Any) -> Any:
            fake_ns[0] += 25_000_000
            raise TimeoutError("connect timed out to 10.20.30.40")

        async def instant_sleep(delay: float, *args: Any, **kwargs: Any) -> Any:
            if delay == 3.0:
                fake_ns[0] += 3_000_000_000
                return None
            return await real_sleep(delay, *args, **kwargs)

        monkeypatch.setattr(asyncssh, "connect", timeout_connect)
        monkeypatch.setattr(asyncio, "sleep", instant_sleep)
        monkeypatch.setattr(time, "monotonic_ns", lambda: fake_ns[0])

        timeout_reader = host.make_reader(retry_delay_s=3.0)
        with collect_ssh_attempts() as timeout_attempts, pytest.raises(TransportFailure) as timeout_exc:
            await timeout_reader.before_delegate()
        assert timeout_exc.value.error.subcode == "timeout"
        assert timeout_attempts == [
            SshConnectAttempt(
                attempt_no=1,
                duration_ns=25_000_000,
                outcome="timeout",
                terminates_retry=False,
                error_code="timeout",
            ),
            SshConnectAttempt(
                attempt_no=2,
                duration_ns=25_000_000,
                outcome="timeout",
                terminates_retry=True,
                error_code="timeout",
            ),
        ]

        # 3. Mocked generic OSError -> outcome="unreachable" x2
        async def generic_os_error_connect(*args: Any, **kwargs: Any) -> Any:
            fake_ns[0] += 7_000_000
            raise OSError(errno.ENETUNREACH, "network unreachable")

        monkeypatch.setattr(asyncssh, "connect", generic_os_error_connect)
        err_reader = host.make_reader(retry_delay_s=0.0)
        with collect_ssh_attempts() as generic_attempts, pytest.raises(TransportFailure) as gen_exc:
            await err_reader.before_delegate()
        assert gen_exc.value.error.subcode == "unreachable"
        assert [(a.attempt_no, a.outcome, a.terminates_retry, a.error_code) for a in generic_attempts] == [
            (1, "unreachable", False, "unreachable"),
            (2, "unreachable", True, "unreachable"),
        ]

        # 4. CancelledError during asyncssh.connect -> recorded as outcome="cancelled", terminates_retry=True, re-raised!
        async def cancelled_connect(*args: Any, **kwargs: Any) -> Any:
            fake_ns[0] += 9_000_000
            raise asyncio.CancelledError()

        monkeypatch.setattr(asyncssh, "connect", cancelled_connect)
        cancel_reader = host.make_reader(retry_delay_s=0.0)
        with collect_ssh_attempts() as cancel_attempts, pytest.raises(asyncio.CancelledError):
            await cancel_reader.before_delegate()
        assert cancel_attempts == [
            SshConnectAttempt(
                attempt_no=1,
                duration_ns=9_000_000,
                outcome="cancelled",
                terminates_retry=True,
                error_code="cancelled",
            )
        ]

        # 5. Transient timeout on attempt 1 -> real connect succeeds on attempt 2 (preflight + HandleExecutor)
        call_num = 0

        async def transient_then_real_connect(*args: Any, **kwargs: Any) -> Any:
            nonlocal call_num
            call_num += 1
            if call_num == 1:
                fake_ns[0] += 13_000_000
                raise TimeoutError("transient timeout")
            fake_ns[0] += 19_000_000
            return await real_connect(*args, **kwargs)

        monkeypatch.setattr(asyncssh, "connect", transient_then_real_connect)
        step = ("/usr/local/libexec/stackhand-h05-probe", "apply", "host")
        host.allow_sudo_step(step)
        recovery_reader = host.make_reader(retry_delay_s=3.0)

        preflight_observed: list[SshConnectAttempt] = []
        await recovery_reader.preflight(
            InstallPolicy((step,)),
            attempt_observer=preflight_observed.append,
        )
        assert preflight_observed == [
            SshConnectAttempt(
                attempt_no=1,
                duration_ns=13_000_000,
                outcome="timeout",
                terminates_retry=False,
                error_code="timeout",
            ),
            SshConnectAttempt(
                attempt_no=2,
                duration_ns=19_000_000,
                outcome="ok",
                terminates_retry=True,
                error_code=None,
            ),
        ]

        # Verify HandleExecutor.execute_with_telemetry captures SSH attempts cleanly as well
        call_num = 0
        executor = HandleExecutor()
        host.write_fixture_file("/var/log/app.log", "2026-10-27T07:10:00Z INFO hello\n")
        outcome = await executor.execute_with_telemetry(
            "host.log_excerpt",
            {"path": "/var/log/app.log", "window": WINDOW_1H, "filter": "INFO", "max_lines": 5},
            recovery_reader,
            HostRuntimeContext(clock=lambda: FIXED_OBS_DT),
            role="local",
            tags=("host",),
        )
        assert isinstance(outcome.result, Observation)
        assert outcome.ssh_attempts == (
            SshConnectAttempt(
                attempt_no=1,
                duration_ns=13_000_000,
                outcome="timeout",
                terminates_retry=False,
                error_code="timeout",
            ),
            SshConnectAttempt(
                attempt_no=2,
                duration_ns=19_000_000,
                outcome="ok",
                terminates_retry=True,
                error_code=None,
            ),
        )
        assert outcome.meta.ssh_attempts == outcome.ssh_attempts
        assert outcome.result.telemetry_meta == outcome.meta
        assert outcome.duration_ns >= 0


async def test_o03_telemetry_secret_scrubbing_invariant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """03.2 / 03.5 / T10: ZERO credentials, IPs, usernames, paths, log lines, or exception text in telemetry."""
    sentinel_key = "SENTINEL_PRIVATE_KEY_998877"
    sentinel_user = "sentinel_ssh_user_4433"
    sentinel_host = "198.51.100.77"
    sentinel_kh = "/tmp/sentinel_known_hosts_path_5544"
    sentinel_path = "/var/secret/sentinel_remote_log_6655.log"
    sentinel_log = "SENTINEL_HOST_LOG_LINE_PAYLOAD_7766"
    sentinel_filter = "SENTINEL_FILTER_TOKEN_8877"
    sentinel_exc = "SENTINEL_RAW_EXCEPTION_DETAIL_1122"
    sentinel_site = "sentinel-secret-site.internal"
    sentinel_gap_reason = "SENTINEL_GAP_REASON_FREE_TEXT_3344"

    all_sentinels = (
        sentinel_key,
        sentinel_user,
        sentinel_host,
        sentinel_kh,
        sentinel_path,
        sentinel_log,
        sentinel_filter,
        sentinel_exc,
        sentinel_site,
        sentinel_gap_reason,
    )

    async with FixtureHost() as host:
        secret_kh_path = host.root / "kh_file"
        secret_kh_path.write_text("", encoding="utf-8")
        conn_bad_key = Connection(
            host=sentinel_host,
            user=sentinel_user,
            private_key=f"-----BEGIN FAKE KEY-----\n{sentinel_key}\n-----END FAKE KEY-----",
            known_hosts=sentinel_kh,
            port=22,
        )
        reader_bad_key = HostReader(conn_bad_key, retry_delay_s=0.0)
        with collect_ssh_attempts() as key_attempts, pytest.raises(TransportFailure):
            await reader_bad_key.before_delegate()

        async def noisy_connect(*args: Any, **kwargs: Any) -> Any:
            raise asyncssh.PermissionDenied(f"{sentinel_exc} for {sentinel_user}@{sentinel_host}")

        monkeypatch.setattr(asyncssh, "connect", noisy_connect)
        conn_noisy = host.make_connection(user=sentinel_user, known_hosts=str(secret_kh_path))
        reader_noisy = HostReader(conn_noisy, retry_delay_s=0.0)
        with collect_ssh_attempts() as auth_attempts, pytest.raises(TransportFailure):
            await reader_noisy.before_delegate()

        # SafeCoverageBounds with sentinel site & sentinel gap reason
        t0700 = _unix(2026, 10, 27, 7, 0, 0)
        t0720 = _unix(2026, 10, 27, 7, 20, 0)
        t0730 = _unix(2026, 10, 27, 7, 30, 0)
        t0800 = _unix(2026, 10, 27, 8, 0, 0)
        stream = parse_observation_stream(
            _jsonl(
                _cov("web_errors", "open", t0700, t0700, site=sentinel_site),
                _cov("web_errors", "advance", t0700, t0720, site=sentinel_site),
                _cov("web_errors", "gap", t0720, t0730, site=sentinel_site, reason=sentinel_gap_reason),
                _cov("web_errors", "open", t0730, t0730, site=sentinel_site),
                _cov("web_errors", "advance", t0730, t0800, site=sentinel_site),
            )
        )
        ev = evaluate_event_coverage(stream.observations, t0700, t0800, src="web_errors", site=sentinel_site)
        bounds = safe_coverage_bounds_from_evaluations((ev,))

        # HandleTelemetryMeta from HandleExecutor with sentinel path, filter, log line, and error comment
        executor = HandleExecutor()
        outcome_invalid = await executor.execute_with_telemetry(
            "host.log_excerpt",
            {
                "path": f"{sentinel_path}\x00tail",
                "window": WINDOW_1H,
                "filter": sentinel_filter,
                "max_lines": 5,
            },
            host.make_reader(),
            HostRuntimeContext(clock=lambda: FIXED_OBS_DT),
            role="local",
            tags=("host",),
        )
        assert isinstance(outcome_invalid.result, HandleError)

        # Real log line containing sentinel
        monkeypatch.undo()
        host.write_fixture_file(sentinel_path, f"2026-10-27T07:10:00Z ERROR {sentinel_log}\n")
        outcome_ok = await executor.execute_with_telemetry(
            "host.log_excerpt",
            {
                "path": sentinel_path,
                "window": WINDOW_1H,
                "filter": sentinel_filter,
                "max_lines": 5,
            },
            host.make_reader(),
            HostRuntimeContext(clock=lambda: FIXED_OBS_DT),
            role="local",
            tags=("host",),
        )

        noisy_err_meta = HandleTelemetryMeta(
            handle_name="host.log_excerpt",
            handle_class="type_b",
            tool_class="handle_b",
            source_kind="oneshot_ssh",
            requested_window=WINDOW_1H,
            coverage_bounds=bounds,
            coverage_known=True,
            full_coverage=False,
            covered_intervals=bounds.covered_intervals,
            uncovered_intervals=bounds.uncovered_intervals,
            gap_count=bounds.gaps_count,
            missing_reason="coverage_gap",
            error_code="infra",
            error_subcode="auth-rejected",
            ssh_attempts=tuple(key_attempts + auth_attempts),
        )

        dumped_blobs = [
            json.dumps([a.to_safe_dict() for a in key_attempts], ensure_ascii=False),
            json.dumps([a.to_safe_dict() for a in auth_attempts], ensure_ascii=False),
            json.dumps(bounds.to_safe_dict(), ensure_ascii=False),
            json.dumps(outcome_invalid.meta.to_safe_dict(), ensure_ascii=False),
            json.dumps(outcome_ok.meta.to_safe_dict(), ensure_ascii=False),
            json.dumps(noisy_err_meta.to_safe_dict(), ensure_ascii=False),
        ]
        for blob in dumped_blobs:
            for sentinel in all_sentinels:
                assert sentinel not in blob, f"Sentinel {sentinel!r} leaked into telemetry: {blob}"


# ---------------------------------------------------------------------------
# 2. O-03 03.3 / T03 — Proof of Zero Result, Coverage Bounds & Type-B Empty Excerpts
# ---------------------------------------------------------------------------


async def test_o03_03_web_errors_four_way_proof_of_zero_no_data_gap_and_truncation() -> None:
    """03.3 / T03 / OD-002: single-source comparison on web.errors (full zero, no-data, gap/partial, truncated)."""
    executor = HandleExecutor()
    t0700 = _unix(2026, 10, 27, 7, 0, 0)
    t0715 = _unix(2026, 10, 27, 7, 15, 0)
    t0720 = _unix(2026, 10, 27, 7, 20, 0)
    t0730 = _unix(2026, 10, 27, 7, 30, 0)
    t0740 = _unix(2026, 10, 27, 7, 40, 0)
    t0800 = _unix(2026, 10, 27, 8, 0, 0)

    async with FixtureHost() as host:
        reader = host.make_reader(retry_delay_s=0.0)

        # (a) Full coverage [07:00, 08:00) with 404 events present, queried for status=502 -> measured zero!
        host.write_fixture_file(
            "/var/log/stackhand/web_errors.jsonl",
            _jsonl(
                _cov("web_errors", "open", t0700, t0700, site="shop", input_id="access"),
                _event(
                    "web_error",
                    "web_errors",
                    t0715,
                    {"status_code": 404, "url": "/missing"},
                    site="shop",
                    input_id="access",
                    source_pos="f1@100",
                ),
                _cov("web_errors", "advance", t0700, t0800, site="shop", input_id="access", timestamp=t0800),
            ),
        )
        out_full_zero = await executor.execute_with_telemetry(
            "web.errors",
            {"window": WINDOW_1H, "status": 502},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(out_full_zero.result, Observation)
        assert out_full_zero.result.data == []
        assert out_full_zero.result.warnings == []
        assert out_full_zero.result.truncated is False
        assert out_full_zero.meta.handle_name == "web.errors"
        assert out_full_zero.meta.handle_class == "type_a"
        assert out_full_zero.meta.tool_class == "handle_a"
        assert out_full_zero.meta.source_kind == "telegraf_history"
        assert out_full_zero.meta.requested_window == WINDOW_1H
        assert out_full_zero.meta.window_start == WINDOW_1H["start"]
        assert out_full_zero.meta.window_end == WINDOW_1H["end"]
        assert out_full_zero.meta.observed_at is None
        assert out_full_zero.meta.coverage_known is True
        assert out_full_zero.meta.full_coverage is True
        assert out_full_zero.meta.covered_intervals == (("2026-10-27T07:00:00Z", "2026-10-27T08:00:00Z"),)
        assert out_full_zero.meta.uncovered_intervals == ()
        assert out_full_zero.meta.gap_count == 0
        assert out_full_zero.meta.missing_reason is None
        assert out_full_zero.meta.has_warnings is False
        assert out_full_zero.meta.warnings_count == 0
        assert out_full_zero.meta.truncated is False
        assert out_full_zero.meta.is_empty_result is True
        assert out_full_zero.meta.error_code is None
        assert out_full_zero.meta.pre_execution_invalid_param is False
        assert out_full_zero.meta.coverage_bounds == SafeCoverageBounds(
            coverage_status="full",
            covered_from="2026-10-27T07:00:00Z",
            covered_to="2026-10-27T08:00:00Z",
            gaps_count=0,
            has_gap=False,
            segments_count=1,
            streams_total=1,
            streams_full=1,
            streams_partial=0,
            streams_no_data=0,
            covered_intervals=(("2026-10-27T07:00:00Z", "2026-10-27T08:00:00Z"),),
            uncovered_intervals=(),
        )
        assert len(out_full_zero.ssh_attempts) == 1
        assert out_full_zero.ssh_attempts[0].outcome == "ok"
        assert out_full_zero.ssh_attempts[0].error_code is None

        # (b) No history for period [07:00, 08:00) (file only has coverage from an earlier hour)
        t0400 = _unix(2026, 10, 27, 4, 0, 0)
        t0500 = _unix(2026, 10, 27, 5, 0, 0)
        host.write_fixture_file(
            "/var/log/stackhand/web_errors.jsonl",
            _jsonl(
                _cov("web_errors", "open", t0400, t0400, site="shop", input_id="access"),
                _cov("web_errors", "advance", t0400, t0500, site="shop", input_id="access"),
            ),
        )
        out_no_data = await executor.execute_with_telemetry(
            "web.errors",
            {"window": WINDOW_1H, "status": 502},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(out_no_data.result, HandleError)
        assert out_no_data.result.code == "no-data-for-period"
        assert out_no_data.meta.error_code == "no-data-for-period"
        assert out_no_data.meta.error_subcode is None
        assert out_no_data.meta.coverage_known is True
        assert out_no_data.meta.full_coverage is False
        assert out_no_data.meta.covered_intervals == ()
        assert out_no_data.meta.uncovered_intervals == (("2026-10-27T07:00:00Z", "2026-10-27T08:00:00Z"),)
        assert out_no_data.meta.missing_reason == "no_data_for_period"
        assert out_no_data.meta.coverage_bounds is not None
        assert out_no_data.meta.coverage_bounds.coverage_status == "no_data"
        assert out_no_data.meta.coverage_bounds.covered_from is None
        assert out_no_data.meta.coverage_bounds.covered_to is None
        assert out_no_data.meta.coverage_bounds.has_gap is False

        # (c1) Explicit interior gap [07:20, 07:30) -> partial coverage, has_gap=True, gap_count=1, warnings
        host.write_fixture_file(
            "/var/log/stackhand/web_errors.jsonl",
            _jsonl(
                _cov("web_errors", "open", t0700, t0700, site="shop", input_id="access"),
                _cov("web_errors", "advance", t0700, t0720, site="shop", input_id="access"),
                _cov(
                    "web_errors",
                    "gap",
                    t0720,
                    t0730,
                    site="shop",
                    input_id="access",
                    reason="collector restart",
                ),
                _cov("web_errors", "open", t0730, t0730, site="shop", input_id="access"),
                _cov("web_errors", "advance", t0730, t0800, site="shop", input_id="access"),
            ),
        )
        out_gap = await executor.execute_with_telemetry(
            "web.errors",
            {"window": WINDOW_1H, "status": 502},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(out_gap.result, Observation)
        assert out_gap.result.data == []
        assert out_gap.meta.has_warnings is True
        assert out_gap.meta.warnings_count >= 1
        assert out_gap.meta.truncated is False
        assert out_gap.meta.coverage_known is True
        assert out_gap.meta.full_coverage is False
        assert out_gap.meta.gap_count == 1
        assert out_gap.meta.missing_reason == "coverage_gap"
        assert out_gap.meta.covered_intervals == (
            ("2026-10-27T07:00:00Z", "2026-10-27T07:20:00Z"),
            ("2026-10-27T07:30:00Z", "2026-10-27T08:00:00Z"),
        )
        assert out_gap.meta.uncovered_intervals == (("2026-10-27T07:20:00Z", "2026-10-27T07:30:00Z"),)
        assert out_gap.meta.coverage_bounds == SafeCoverageBounds(
            coverage_status="partial",
            covered_from="2026-10-27T07:00:00Z",
            covered_to="2026-10-27T08:00:00Z",
            gaps_count=1,
            has_gap=True,
            segments_count=2,
            streams_total=1,
            streams_full=0,
            streams_partial=1,
            streams_no_data=0,
            covered_intervals=(
                ("2026-10-27T07:00:00Z", "2026-10-27T07:20:00Z"),
                ("2026-10-27T07:30:00Z", "2026-10-27T08:00:00Z"),
            ),
            uncovered_intervals=(("2026-10-27T07:20:00Z", "2026-10-27T07:30:00Z"),),
        )

        # (c2) Trailing uncovered boundary (advance stopped at 07:40) -> partial with covered_to=07:40!
        host.write_fixture_file(
            "/var/log/stackhand/web_errors.jsonl",
            _jsonl(
                _cov("web_errors", "open", t0700, t0700, site="shop", input_id="access"),
                _cov("web_errors", "advance", t0700, t0740, site="shop", input_id="access"),
            ),
        )
        out_trailing_gap = await executor.execute_with_telemetry(
            "web.errors",
            {"window": WINDOW_1H, "status": 502},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(out_trailing_gap.result, Observation)
        assert out_trailing_gap.meta.has_warnings is True
        assert out_trailing_gap.meta.full_coverage is False
        assert out_trailing_gap.meta.gap_count == 1
        assert out_trailing_gap.meta.covered_intervals == (("2026-10-27T07:00:00Z", "2026-10-27T07:40:00Z"),)
        assert out_trailing_gap.meta.uncovered_intervals == (("2026-10-27T07:40:00Z", "2026-10-27T08:00:00Z"),)
        assert out_trailing_gap.meta.coverage_bounds == SafeCoverageBounds(
            coverage_status="partial",
            covered_from="2026-10-27T07:00:00Z",
            covered_to="2026-10-27T07:40:00Z",
            gaps_count=1,
            has_gap=True,
            segments_count=1,
            streams_total=1,
            streams_full=0,
            streams_partial=1,
            streams_no_data=0,
            covered_intervals=(("2026-10-27T07:00:00Z", "2026-10-27T07:40:00Z"),),
            uncovered_intervals=(("2026-10-27T07:40:00Z", "2026-10-27T08:00:00Z"),),
        )

        # (d) Truncated result (tight token budget trims rows -> truncated=True propagated into telemetry_meta!)
        many_status_events = [
            _event(
                "web_error",
                "web_errors",
                t0700 + i * 10,
                {"status_code": 500 + (i % 10), "url": f"/api/v1/resource/{i}"},
                site=f"site-{i % 4}",
                input_id="access",
                source_pos=f"f1@{i}",
            )
            for i in range(40)
        ]
        cov_all_sites = [
            rec
            for s_idx in range(4)
            for rec in (
                _cov("web_errors", "open", t0700, t0700, site=f"site-{s_idx}", input_id="access"),
                _cov("web_errors", "advance", t0700, t0800, site=f"site-{s_idx}", input_id="access"),
            )
        ]
        host.write_fixture_file(
            "/var/log/stackhand/web_errors.jsonl",
            _jsonl(*cov_all_sites, *many_status_events),
        )
        ctx_tight = HostRuntimeContext(
            count_tokens=lambda s: len(s.encode("utf-8")),
            token_limit=600,
        )
        out_trunc = await executor.execute_with_telemetry(
            "web.errors",
            {"window": WINDOW_1H},
            reader,
            ctx_tight,
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(out_trunc.result, Observation)
        assert out_trunc.result.truncated is True
        assert out_trunc.meta.truncated is True
        assert out_trunc.result.telemetry_meta is not None
        assert out_trunc.result.telemetry_meta.truncated is True
        assert out_trunc.meta.full_coverage is True
        assert out_trunc.meta.coverage_bounds is not None
        assert out_trunc.meta.coverage_bounds.coverage_status == "full"
        assert len(out_trunc.result.wire().encode("utf-8")) <= 600


async def test_o03_03_type_b_empty_excerpts_preserve_window_and_observed_at() -> None:
    """03.3 / T03: Type-B excerpts with lines=[] preserve requested_window AND observed_at distinctly from wall clock."""
    executor = HandleExecutor()
    distinct_obs_dt = datetime(2025, 3, 14, 9, 26, 53, tzinfo=UTC)
    distinct_obs_iso = "2025-03-14T09:26:53Z"
    excerpt_win = {"start": "2025-03-14T08:00:00Z", "end": "2025-03-14T09:00:00Z"}

    async with FixtureHost() as host:
        host.write_fixture_file(
            "/var/log/app.log",
            "2025-03-14T08:10:00Z INFO healthy\n2025-03-14T08:50:00Z INFO ok\n",
        )
        host.write_fixture_file(
            "/var/log/nginx/shop.access.log",
            '10.0.0.1 - - [14/Mar/2025:08:15:00 +0000] "GET /health HTTP/1.1" 200 12\n',
        )
        host.exact_commands[
            "/usr/bin/docker inspect --format '{{.Id}}\t{{.Name}}' -- api-worker"
        ] = (0, "abc123def456\t/api-worker\n", "")
        host.exact_commands[
            "/usr/bin/docker logs --timestamps --since 2025-03-14T08:00:00Z --until 2025-03-14T09:00:00Z -- abc123def456"
        ] = (0, "2025-03-14T08:20:00Z INFO worker ready\n", "")

        reader = host.make_reader(retry_delay_s=0.0)
        ctx = HostRuntimeContext(
            clock=lambda: distinct_obs_dt,
            web_access_logs=(WebAccessLogConfig(path="/var/log/nginx/shop.access.log", site="shop"),),
        )

        cases: list[tuple[str, dict[str, Any], tuple[str, ...]]] = [
            (
                "host.log_excerpt",
                {"path": "/var/log/app.log", "window": excerpt_win, "filter": "NO_SUCH_PATTERN", "max_lines": 20},
                ("host",),
            ),
            (
                "web.access_excerpt",
                {"window": excerpt_win, "filter": "502 Bad Gateway", "max_lines": 20},
                ("host", "web"),
            ),
            (
                "docker.log_excerpt",
                {"container": "api-worker", "window": excerpt_win, "filter": "OOMKilled", "max_lines": 20},
                ("host", "docker"),
            ),
        ]

        for handle_name, args, tags in cases:
            outcome = await executor.execute_with_telemetry(
                handle_name,
                args,
                reader,
                ctx,
                role="local",
                tags=tags,
            )
            assert isinstance(outcome.result, Observation)
            assert len(outcome.result.data) == 1
            assert outcome.result.data[0]["lines"] == []
            assert outcome.result.observed_at == distinct_obs_iso

            meta = outcome.meta
            assert meta.handle_name == handle_name
            assert meta.handle_class == "type_b"
            assert meta.tool_class == "handle_b"
            assert meta.source_kind == "oneshot_ssh"
            assert meta.requested_window == excerpt_win
            assert meta.window_start == excerpt_win["start"]
            assert meta.window_end == excerpt_win["end"]
            assert meta.observed_at == distinct_obs_iso
            assert meta.coverage_known is False
            assert meta.full_coverage is None
            assert meta.is_empty_result is True
            assert meta.has_warnings is False
            assert meta.warnings_count == 0
            assert meta.truncated is False
            assert meta.pre_execution_invalid_param is False
            assert len(outcome.ssh_attempts) == 1
            assert outcome.ssh_attempts[0].outcome == "ok"


def test_o03_wire_format_model_dump_and_tool_schemas_unchanged() -> None:
    """Critical wire-format invariant: Observation/HandleError wire, model_dump, equality & 36 schemas untouched."""
    win = Window(start="2026-10-27T07:00:00Z", end="2026-10-27T08:00:00Z")
    meta_obs = HandleTelemetryMeta(
        handle_name="web.errors",
        handle_class="type_a",
        tool_class="handle_a",
        source_kind="telegraf_history",
        requested_window={"start": win.start, "end": win.end},
        coverage_bounds=SafeCoverageBounds(
            coverage_status="full",
            covered_from=win.start,
            covered_to=win.end,
            segments_count=1,
            streams_total=1,
            streams_full=1,
            covered_intervals=((win.start, win.end),),
        ),
        coverage_known=True,
        full_coverage=True,
        covered_intervals=((win.start, win.end),),
        is_empty_result=True,
    )

    obs_period_raw = Observation(data=[], period=win, warnings=[], truncated=False)
    obs_period_meta = obs_period_raw.with_telemetry_meta(meta_obs)
    assert obs_period_raw.telemetry_meta is None  # non-mutating
    assert obs_period_meta.telemetry_meta == meta_obs
    assert obs_period_meta.wire() == obs_period_raw.wire()
    assert obs_period_meta.model_dump() == obs_period_raw.model_dump()
    assert set(json.loads(obs_period_meta.wire()).keys()) == {"data", "period", "warnings", "truncated"}
    assert "source" not in json.loads(obs_period_meta.wire())
    assert "telemetry_meta" not in obs_period_meta.wire()
    assert Observation.model_validate_json(obs_period_meta.wire()) == obs_period_meta

    # Observation.bounded() preserves telemetry_meta and updates truncated WITHOUT mutating original
    rows: list[dict[str, JsonValue]] = [{"row": i, "payload": "x" * 60} for i in range(30)]
    big_obs = Observation(data=rows, period=win, warnings=["warn-1"]).with_telemetry_meta(
        replace(meta_obs, is_empty_result=False, has_warnings=True, warnings_count=1)
    )
    trimmed = big_obs.bounded(lambda s: len(s.encode("utf-8")), limit=300)
    assert trimmed.truncated is True
    assert trimmed.telemetry_meta is not None
    assert trimmed.telemetry_meta.truncated is True
    assert trimmed.telemetry_meta.coverage_bounds == meta_obs.coverage_bounds
    assert trimmed.telemetry_meta.has_warnings is True
    assert trimmed.telemetry_meta.warnings_count == 1
    assert big_obs.truncated is False
    assert big_obs.telemetry_meta is not None
    assert big_obs.telemetry_meta.truncated is False

    # Excerpt observation (observed_at)
    obs_exc = Observation(
        data=[excerpt_entry("/var/log/a.log", win, [])],
        observed_at=FIXED_OBS_ISO,
    ).with_telemetry_meta(meta_obs)
    assert set(json.loads(obs_exc.wire()).keys()) == {"data", "observed_at", "warnings", "truncated"}
    assert Observation.model_validate_json(obs_exc.wire()) == obs_exc

    # HandleError envelopes (invalid-param, no-data-for-period, infra)
    meta_err = HandleTelemetryMeta(
        handle_name="host.path_size",
        handle_class="type_b",
        tool_class="handle_b",
        source_kind="validation",
        missing_reason="pre_execution_invalid_param",
        error_code="invalid-param",
        pre_execution_invalid_param=True,
    )
    for err in (
        invalid_param("Комментарий.", "Пример."),
        no_data(win, earliest=FIXED_OBS_ISO),
        infra_error("timeout", "Таймаут.", "Повторите позже."),
    ):
        wrapped = err.with_telemetry_meta(meta_err)
        assert err.telemetry_meta is None
        assert wrapped.telemetry_meta == meta_err
        assert wrapped.wire() == err.wire()
        assert wrapped.model_dump() == err.model_dump()
        expected_keys = {"code", "subcode", "comment", "example"} if err.code == "infra" else {"code", "comment", "example"}
        assert set(json.loads(wrapped.wire()).keys()) == expected_keys
        assert HandleError.model_validate_json(wrapped.wire()) == wrapped

    # JSON schemas of Observation, HandleError, and all 36 Handle.tool_schema() contain zero telemetry fields
    for schema in (Observation.model_json_schema(), HandleError.model_json_schema()):
        props = schema.get("properties", {})
        assert "telemetry_meta" not in props
        assert "_telemetry_meta" not in props
        assert "source" not in props
        assert "coverage_bounds" not in props

    assert len(CATALOG) == 36
    for handle in CATALOG:
        tschema = handle.tool_schema()
        serialized = json.dumps(tschema, ensure_ascii=False)
        assert "telemetry_meta" not in serialized
        assert "coverage_bounds" not in serialized
        assert "$ref" not in serialized


async def test_o03_03_type_a_representative_handles_coverage_bounds() -> None:
    """03.3: coverage_bounds & OD-002 flat fields across periodic, event, and snapshot Type-A handles."""
    executor = HandleExecutor()
    t0700 = _unix(2026, 10, 27, 7, 0, 0)
    t0800 = _unix(2026, 10, 27, 8, 0, 0)

    async with FixtureHost() as host:
        reader = host.make_reader(retry_delay_s=0.0)

        # 1. host.load_profile (periodic cpu metrics every 300 s -> full coverage)
        cpu_records = [
            _metric("cpu", "cpu", t0700 + i * 300, {"usage_idle": 75.0}, extra_tags={"cpu": "cpu-total"})
            for i in range(12)
        ]
        host.write_fixture_file("/var/log/stackhand/cpu.jsonl", _jsonl(*cpu_records))
        out_prof = await executor.execute_with_telemetry(
            "host.load_profile",
            {"resource": "cpu", "window": WINDOW_1H, "step": "hour"},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(out_prof.result, Observation)
        assert out_prof.meta.requested_window == {**WINDOW_1H, "step": "hour"}
        assert out_prof.meta.window_start == WINDOW_1H["start"]
        assert out_prof.meta.window_end == WINDOW_1H["end"]
        assert out_prof.meta.coverage_known is True
        assert out_prof.meta.full_coverage is True
        assert out_prof.meta.coverage_bounds is not None
        assert out_prof.meta.coverage_bounds.coverage_status == "full"
        assert out_prof.meta.coverage_bounds.has_gap is False

        # 2. host.log_errors (event stream with full coverage, 0 matching unit errors)
        host.write_fixture_file(
            "/var/log/stackhand/log_errors.jsonl",
            _jsonl(
                _cov("log_errors", "open", t0700, t0700, position="j@0"),
                _cov("log_errors", "advance", t0700, t0800, position="j@0"),
            ),
        )
        out_logs = await executor.execute_with_telemetry(
            "host.log_errors",
            {"window": WINDOW_1H, "unit": "nginx.service"},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(out_logs.result, Observation)
        assert out_logs.result.data == []
        assert out_logs.meta.is_empty_result is True
        assert out_logs.meta.full_coverage is True
        assert out_logs.meta.missing_reason is None
        assert out_logs.meta.coverage_bounds is not None
        assert out_logs.meta.coverage_bounds.coverage_status == "full"

        # 3. docker.container_events (point-gap inside window -> partial with gap_count == 1)
        t0730 = _unix(2026, 10, 27, 7, 30, 0)
        host.write_fixture_file(
            "/var/log/stackhand/container_events.jsonl",
            _jsonl(
                _cov("container_events", "open", t0700, t0700, position="d@0"),
                _cov("container_events", "advance", t0700, t0730, position="d@0"),
                _cov("container_events", "gap", t0730, t0730, position="d@0", reason="daemon restart"),
                _cov("container_events", "open", t0730, t0730, position="d@1"),
                _cov("container_events", "advance", t0730, t0800, position="d@1"),
            ),
        )
        out_docker = await executor.execute_with_telemetry(
            "docker.container_events",
            {"window": WINDOW_1H},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host", "docker"),
        )
        assert isinstance(out_docker.result, Observation)
        assert out_docker.meta.coverage_known is True
        assert out_docker.meta.full_coverage is False
        assert out_docker.meta.gap_count == 1
        assert out_docker.meta.missing_reason == "coverage_gap"
        assert out_docker.meta.coverage_bounds is not None
        assert out_docker.meta.coverage_bounds.coverage_status == "partial"
        assert out_docker.meta.coverage_bounds.segments_count == 2

        # 4. host.dir_sizes (snapshot Type-A: clean -> full, incomplete -> partial)
        host.write_fixture_file(
            "/var/log/stackhand/dirs.jsonl",
            _jsonl(
                _metric(
                    "dir_size",
                    "dirs",
                    t0800,
                    {"size_bytes": 1024, "count": 3, "incomplete": False},
                    extra_tags={"dir": "/var/log"},
                )
            ),
        )
        out_dirs_full = await executor.execute_with_telemetry(
            "host.dir_sizes",
            {},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(out_dirs_full.result, Observation)
        assert out_dirs_full.meta.observed_at == "2026-10-27T08:00:00Z"
        assert out_dirs_full.meta.full_coverage is True
        assert out_dirs_full.meta.coverage_bounds is not None
        assert out_dirs_full.meta.coverage_bounds.coverage_status == "full"

        host.write_fixture_file(
            "/var/log/stackhand/dirs.jsonl",
            _jsonl(
                _metric(
                    "dir_size",
                    "dirs",
                    t0800,
                    {"size_bytes": 1024, "count": 3, "incomplete": True, "inaccessible_count": 2},
                    extra_tags={"dir": "/var/log"},
                )
            ),
        )
        out_dirs_partial = await executor.execute_with_telemetry(
            "host.dir_sizes",
            {},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(out_dirs_partial.result, Observation)
        assert out_dirs_partial.meta.full_coverage is False
        assert out_dirs_partial.meta.missing_reason == "coverage_gap"
        assert out_dirs_partial.meta.coverage_bounds is not None
        assert out_dirs_partial.meta.coverage_bounds.coverage_status == "partial"
        assert out_dirs_partial.meta.has_warnings is True

    # 5. Direct unit checks on safe_coverage_bounds_from_evaluations edge cases
    assert safe_coverage_bounds_from_evaluations(()).coverage_status == "unknown"
    assert safe_coverage_bounds_from_evaluations((), empty_status="no_data").coverage_status == "no_data"

    ev_full = CoverageEvaluation(
        window_start=float(t0700),
        window_end=float(t0800),
        full_coverage=True,
        covered_intervals=(CoverageInterval(float(t0700), float(t0800)),),
        uncovered_intervals=(),
        gaps=(),
        domain_events=(),
        coverage_records=(),
        warnings=(),
    )
    ev_empty = CoverageEvaluation(
        window_start=float(t0700),
        window_end=float(t0800),
        full_coverage=False,
        covered_intervals=(),
        uncovered_intervals=(CoverageInterval(float(t0700), float(t0800)),),
        gaps=(),
        domain_events=(),
        coverage_records=(),
        warnings=(),
    )
    mixed = safe_coverage_bounds_from_evaluations((ev_full, ev_empty))
    assert mixed.coverage_status == "partial"
    assert mixed.streams_total == 2
    assert mixed.streams_full == 1
    assert mixed.streams_no_data == 1
    assert mixed.has_gap is True
    assert mixed.gaps_count == 1

    # Explicit span gap + separate trailing uncovered interval -> gaps_count == 2 (no double counting!)
    t0720 = _unix(2026, 10, 27, 7, 20, 0)
    t0750 = _unix(2026, 10, 27, 7, 50, 0)
    ev_two_gaps = CoverageEvaluation(
        window_start=float(t0700),
        window_end=float(t0800),
        full_coverage=False,
        covered_intervals=(
            CoverageInterval(float(t0700), float(t0720)),
            CoverageInterval(float(t0730), float(t0750)),
        ),
        uncovered_intervals=(
            CoverageInterval(float(t0720), float(t0730)),
            CoverageInterval(float(t0750), float(t0800)),
        ),
        gaps=(CoverageGap(start=float(t0720), end=float(t0730), reason="restart"),),
        domain_events=(),
        coverage_records=(),
        warnings=(),
    )
    two_gap_bounds = safe_coverage_bounds_from_evaluations((ev_two_gaps,))
    assert two_gap_bounds.coverage_status == "partial"
    assert two_gap_bounds.gaps_count == 2
    assert two_gap_bounds.covered_from == "2026-10-27T07:00:00Z"
    assert two_gap_bounds.covered_to == "2026-10-27T07:50:00Z"


# ---------------------------------------------------------------------------
# 3. O-03 03.5 / T05 & T13 — Pre-Execution invalid-param & 36-Handle Catalog
# ---------------------------------------------------------------------------


async def test_o03_05_pre_execution_invalid_param_zero_ssh_vs_post_ssh_invalid_param(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """03.5 / T05: pre-execution NUL / reversed window -> 0 SSH & 0 handler calls, source_kind='validation';
    post-SSH invalid-param -> source_kind='oneshot_ssh', pre_execution_invalid_param=False."""
    async with FixtureHost() as host:
        reader = host.make_reader(retry_delay_s=0.0)

        handler_calls: list[str] = []

        async def spy_handler(
            args: Arguments,
            r: HostReader,
            ctx: HostRuntimeContext,
            timeout_s: float,
        ) -> HandleError | Observation:
            _ = (args, r, ctx, timeout_s)
            handler_calls.append("called")
            raise AssertionError("Handler must NEVER be called on pre-execution invalid-param")

        connect_calls = 0

        async def forbidden_connect(*args: Any, **kwargs: Any) -> Any:
            nonlocal connect_calls
            connect_calls += 1
            raise AssertionError("asyncssh.connect must NEVER be called on pre-execution invalid-param")

        monkeypatch.setattr(asyncssh, "connect", forbidden_connect)

        spy_executor = HandleExecutor(
            {
                "host.path_size": spy_handler,
                "insp.path_check": spy_handler,
                "web.errors": spy_handler,
            }
        )

        # 1. NUL byte on host.path_size
        nul_path = "/var/log\x00/syslog"
        out_path_size = await spy_executor.execute_with_telemetry(
            "host.path_size",
            {"path": nul_path},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(out_path_size.result, HandleError)
        assert out_path_size.result.code == "invalid-param"
        assert out_path_size.ssh_attempts == ()
        assert out_path_size.meta.handle_class == "type_b"
        assert out_path_size.meta.tool_class == "handle_b"
        assert out_path_size.meta.source_kind == "validation"
        assert out_path_size.meta.pre_execution_invalid_param is True
        assert out_path_size.meta.missing_reason == "pre_execution_invalid_param"
        assert out_path_size.meta.error_code == "invalid-param"
        assert out_path_size.meta.error_subcode is None
        assert out_path_size.meta.requested_window is None
        dumped_ps = json.dumps(out_path_size.meta.to_safe_dict(), ensure_ascii=False)
        assert "\x00" not in dumped_ps
        assert "/var/log" not in dumped_ps

        # 2. NUL byte on insp.path_check
        out_insp_path = await spy_executor.execute_with_telemetry(
            "insp.path_check",
            {"path": nul_path},
            reader,
            HostRuntimeContext(),
            role="inspector",
        )
        assert isinstance(out_insp_path.result, HandleError)
        assert out_insp_path.result.code == "invalid-param"
        assert out_insp_path.ssh_attempts == ()
        assert out_insp_path.meta.handle_class == "insp"
        assert out_insp_path.meta.tool_class == "handle_insp"
        assert out_insp_path.meta.source_kind == "validation"
        assert out_insp_path.meta.pre_execution_invalid_param is True
        assert out_insp_path.meta.missing_reason == "pre_execution_invalid_param"
        assert out_insp_path.meta.error_code == "invalid-param"
        assert "\x00" not in json.dumps(out_insp_path.meta.to_safe_dict(), ensure_ascii=False)

        # 3. Reversed window on web.errors
        reversed_win = {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T07:00:00Z"}
        out_rev = await spy_executor.execute_with_telemetry(
            "web.errors",
            {"window": reversed_win},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(out_rev.result, HandleError)
        assert out_rev.result.code == "invalid-param"
        assert out_rev.ssh_attempts == ()
        assert out_rev.meta.handle_class == "type_a"
        assert out_rev.meta.tool_class == "handle_a"
        assert out_rev.meta.source_kind == "validation"
        assert out_rev.meta.pre_execution_invalid_param is True
        assert out_rev.meta.requested_window == reversed_win
        assert out_rev.meta.window_start == reversed_win["start"]
        assert out_rev.meta.window_end == reversed_win["end"]

        assert handler_calls == []
        assert connect_calls == 0
        assert host.auth_attempts == []

        # 4. Contrast with POST-SSH invalid-param
        monkeypatch.undo()
        real_executor = HandleExecutor()
        host.write_fixture_file(
            "/etc/nginx/sites-enabled/shop.conf",
            "server {\n  listen 443 ssl;\n  server_name shop.example.ru;\n  ssl_certificate /etc/ssl/shop.pem;\n}\n",
        )
        host.write_fixture_file("/etc/not-a-dir", "plain file\n")

        out_cert = await real_executor.execute_with_telemetry(
            "web.cert_expiry",
            {"site": "nonexistent.example.ru"},
            reader,
            HostRuntimeContext(),  # empty https_sites -> triggers SSH auto-discovery!
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(out_cert.result, HandleError)
        assert out_cert.result.code == "invalid-param"
        assert len(out_cert.ssh_attempts) == 1
        assert out_cert.ssh_attempts[0].outcome == "ok"
        assert out_cert.meta.source_kind == "oneshot_ssh"
        assert out_cert.meta.pre_execution_invalid_param is False
        assert out_cert.meta.error_code == "invalid-param"

        out_not_dir = await real_executor.execute_with_telemetry(
            "host.path_size",
            {"path": "/etc/not-a-dir"},
            reader,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        assert isinstance(out_not_dir.result, HandleError)
        assert out_not_dir.result.code == "invalid-param"
        assert len(out_not_dir.ssh_attempts) == 1
        assert out_not_dir.meta.source_kind == "oneshot_ssh"
        assert out_not_dir.meta.pre_execution_invalid_param is False


async def test_o03_t13_all_36_catalog_handles_classify_and_attach_telemetry() -> None:
    """O-03-T13 & OD-002: all 36 CATALOG handles (14/10/12) classify to exact handle_class/tool_class/source_kind."""
    assert len(CATALOG) == 36

    counts: dict[tuple[str, str, str], int] = {}
    for handle in CATALOG:
        h_class, s_kind = classify_handle(handle.name)
        t_class = classify_tool_class(handle.name)
        triple = (h_class, t_class, s_kind)
        counts[triple] = counts.get(triple, 0) + 1
        if handle.kind == "A":
            assert triple == ("type_a", "handle_a", "telegraf_history")
        elif handle.kind == "B":
            assert triple == ("type_b", "handle_b", "oneshot_ssh")
        else:
            assert handle.kind == "inspection"
            assert triple == ("insp", "handle_insp", "insp_ssh")

    assert counts == {
        ("type_a", "handle_a", "telegraf_history"): 14,
        ("type_b", "handle_b", "oneshot_ssh"): 10,
        ("insp", "handle_insp", "insp_ssh"): 12,
    }

    def _make_stub(handle_name: str, handle_kind: str) -> Any:
        async def _stub(
            arguments: Arguments,
            reader: HostReader,
            ctx: HostRuntimeContext,
            timeout_s: float,
        ) -> Observation:
            _ = (reader, timeout_s)
            win = getattr(arguments, "window", None)
            if handle_kind == "A" and isinstance(win, Window):
                return Observation(data=[{"ok": True}], period=win, warnings=[], truncated=False)
            return Observation(data=[{"ok": True}], observed_at=ctx.now_iso(), warnings=[], truncated=False)

        _stub.__name__ = f"stub_{handle_name.replace('.', '_')}"
        return _stub

    stub_handlers = {h.name: _make_stub(h.name, h.kind) for h in CATALOG}
    executor = HandleExecutor(stub_handlers)
    ctx = HostRuntimeContext(
        clock=lambda: FIXED_OBS_DT,
        backup_paths=("/backup/pg",),
    )

    async with FixtureHost() as host:
        reader = host.make_reader(retry_delay_s=0.0)
        for handle in CATALOG:
            role: RoleName = "inspector" if handle.role == "inspector" else "local"
            tags = () if role == "inspector" else ("host", "web", "docker")
            outcome = await executor.execute_with_telemetry(
                handle.name,
                dict(handle.example_arguments),
                reader,
                ctx,
                role=role,
                tags=tags,
            )
            assert isinstance(outcome, HandleExecutionOutcome)
            assert isinstance(outcome.result, Observation)
            expected_class, expected_source = classify_handle(handle.name)
            expected_tool_class = classify_tool_class(handle.name)
            assert outcome.meta.handle_name == handle.name
            assert outcome.meta.handle_class == expected_class
            assert outcome.meta.tool_class == expected_tool_class
            assert outcome.meta.source_kind == expected_source
            assert outcome.meta.pre_execution_invalid_param is False
            assert outcome.meta.error_code is None
            assert outcome.result.telemetry_meta == outcome.meta
            assert outcome.duration_ns >= 0
            safe_payload = outcome.meta.to_safe_dict()
            assert safe_payload["tool_class"] == expected_tool_class
            assert json.loads(json.dumps(safe_payload, ensure_ascii=False)) == safe_payload


# ---------------------------------------------------------------------------
# 4. O-04 (04.6) — Duck-Typed ReplaySentinelCredentials Guard
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _DummyReplaySentinelCredentials:
    """Duck-typed replay sentinel matching O-04 (04.6) without importing stackhand.observability."""

    is_replay_sentinel: bool = True
    ip: str = "127.0.0.1"
    host: str = "127.0.0.1"
    user: str = "replay"
    port: int = 22
    known_hosts: str = "/dev/null"
    private_key: bytes = b"SENTINEL-REPLAY-DO-NOT-CONNECT"

    def get_ssh_key(self) -> str:
        raise AssertionError("get_ssh_key() must NEVER be called on ReplaySentinelCredentials")


async def test_o04_06_replay_sentinel_rejected_by_host_reader_and_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """04.6: ReplaySentinelCredentials(is_replay_sentinel=True) raises ValueError with 0 SSH/install actions."""
    sentinel = _DummyReplaySentinelCredentials()
    connect_calls = 0

    async def forbidden_connect(*args: Any, **kwargs: Any) -> Any:
        nonlocal connect_calls
        connect_calls += 1
        raise AssertionError("asyncssh.connect must NEVER run for ReplaySentinelCredentials")

    monkeypatch.setattr(asyncssh, "connect", forbidden_connect)

    # 1. HostReader entrypoints: _connect, open_session, before_delegate, preflight
    reader = HostReader(cast(Any, sentinel), retry_delay_s=0.0)
    policy = InstallPolicy((("/usr/local/libexec/stackhand-h05-probe", "apply", "host"),))

    with collect_ssh_attempts() as attempts:
        with pytest.raises(ValueError, match="ReplaySentinelCredentials"):
            await reader._connect(5.0)
        with pytest.raises(ValueError, match="ReplaySentinelCredentials"):
            async with reader.open_session():
                pass  # pragma: no cover
        with pytest.raises(ValueError, match="ReplaySentinelCredentials"):
            await reader.before_delegate()
        with pytest.raises(ValueError, match="ReplaySentinelCredentials"):
            await reader.preflight(policy)

    # Also test HandleExecutor rejecting a HostReader carrying ReplaySentinelCredentials
    executor = HandleExecutor()
    with (
        collect_ssh_attempts() as exec_attempts,
        pytest.raises(ValueError, match="ReplaySentinelCredentials"),
    ):
        await executor.execute_with_telemetry(
            "insp.hardware",
            {},
            reader,
            HostRuntimeContext(),
            role="inspector",
        )

    # 2. SystemToolkitInstaller: install, reconcile_install, compensate_install
    script_runs = 0

    class _ForbiddenScriptExecutor:
        async def run(self, connection: Any, request: Any, *, timeout_s: float) -> dict[str, Any]:
            nonlocal script_runs
            script_runs += 1
            raise AssertionError("Script executor must NEVER run for ReplaySentinelCredentials")

    installer = SystemToolkitInstaller(
        script_executor=_ForbiddenScriptExecutor(),
        retry_delay_s=0.0,
    )
    intent = InstallIntent(
        operation_id="op-replay-1",
        session_id="sess-replay-1",
        server_id="srv-replay-1",
        card_revision=1,
        manifest_version="1",
        ip="127.0.0.1",
        user="replay",
        server_name="replay-host",
        short_desc="replay host",
        full_desc="replay host full desc",
        tags=("host",),
        tags_short_desc={"host": "host"},
        tags_full_desc={"host": "host"},
        inspected_on=date(2026, 10, 27),
        install_spec=None,
        status="pending",
        created_at="2026-10-27T07:00:00Z",
        updated_at="2026-10-27T07:00:00Z",
    )
    sentinel_creds = cast(TransportCredentials, sentinel)

    with pytest.raises(ValueError, match="ReplaySentinelCredentials"):
        await installer.install(intent=intent, credentials=sentinel_creds)
    with pytest.raises(ValueError, match="ReplaySentinelCredentials"):
        await installer.reconcile_install(intent=intent, credentials=sentinel_creds)
    with pytest.raises(ValueError, match="ReplaySentinelCredentials"):
        await installer.compensate_install(intent=intent, credentials=sentinel_creds)

    # 3. SystemServerRemover: remove
    remover = SystemServerRemover(
        script_executor=_ForbiddenScriptExecutor(),
        retry_delay_s=0.0,
    )
    with pytest.raises(ValueError, match="ReplaySentinelCredentials"):
        await remover.remove(
            server_id="srv-replay-1",
            operation_id="op-replay-remove-1",
            manifest_version="1",
            credentials=sentinel_creds,
        )

    assert attempts == []
    assert exec_attempts == []
    assert connect_calls == 0
    assert script_runs == 0

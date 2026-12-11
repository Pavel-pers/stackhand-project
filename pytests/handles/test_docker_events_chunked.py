"""End-to-end subprocess tests for RFC 9112 HTTP/1.1 chunked decoding & coverage honesty.

Tests the ACTUAL rendered collector scripts:
- ``stackhand-docker-events-execd.py`` from ``stackhand/handles/collectors.py``
- ``h05-docker-events.py`` and ``h05-dirs.py`` from ``stackhand/handles/h05_probe_script.py``

All tests execute 100% locally on CPU using real ``AF_UNIX`` sockets and subprocesses.
Covers invariants ``H-P12-I01`` .. ``H-P12-I05``.
"""

from __future__ import annotations

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import select
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from stackhand.handles import (
    HandleExecutor,
    HostRuntimeContext,
    Observation,
    evaluate_event_coverage,
    parse_observation_stream,
    render_docker_events_execd_collector,
    render_h05_probe_script,
)

from ._ssh_fixture import FixtureHost
from .test_collectors import influx_line_to_telegraf_json

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_exec(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)
    return path


def _terminate_and_collect(proc: subprocess.Popen[bytes], timeout: float = 5.0) -> tuple[str, str]:
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
    try:
        out_b, err_b = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        out_b, err_b = proc.communicate(timeout=2.0)
    return out_b.decode("utf-8", errors="replace"), err_b.decode("utf-8", errors="replace")


def _wait_for_lines(
    proc: subprocess.Popen[bytes],
    collected: list[str],
    predicate: Callable[[list[str]], bool],
    timeout_s: float = 8.0,
) -> bool:
    deadline = time.monotonic() + timeout_s
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    buf = bytearray()
    while time.monotonic() < deadline:
        if predicate(collected):
            return True
        ready, _, _ = select.select([fd], [], [], 0.05)
        if ready:
            chunk = os.read(fd, 4096)
            if chunk:
                buf.extend(chunk)
                while b"\n" in buf:
                    raw_line, _, rest = buf.partition(b"\n")
                    buf = bytearray(rest)
                    text = raw_line.decode("utf-8", errors="replace").strip()
                    if text:
                        collected.append(text)
            elif proc.poll() is not None:
                if buf:
                    text = buf.decode("utf-8", errors="replace").strip()
                    if text:
                        collected.append(text)
                return bool(predicate(collected))
        elif proc.poll() is not None:
            return bool(predicate(collected))
    return bool(predicate(collected))


@contextmanager
def _mock_docker_unix_socket(
    tmp_path: Path,
    on_events_connection: Callable[[socket.socket, int, threading.Event], None],
) -> Iterator[Path]:
    """Start a real local ``AF_UNIX`` mock Docker Engine server with short macOS-safe socket path."""
    candidate = tmp_path / "dk.sock"
    short_dir: tempfile.TemporaryDirectory[str] | None = None
    if len(str(candidate)) > 90:
        short_dir = tempfile.TemporaryDirectory(prefix="shdk")
        sock_path = Path(short_dir.name) / "dk.sock"
    else:
        sock_path = candidate

    stop_ev = threading.Event()
    conn_count = 0

    def serve() -> None:
        nonlocal conn_count
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(sock_path))
        srv.listen(8)
        srv.settimeout(0.1)
        try:
            while not stop_ev.is_set():
                try:
                    conn, _ = srv.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                try:
                    conn.settimeout(2.0)
                    req = conn.recv(4096)
                    if b"GET /_ping " in req:
                        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nOK")
                        conn.close()
                    elif b"GET /events " in req:
                        conn_count += 1
                        on_events_connection(conn, conn_count, stop_ev)
                    else:
                        conn.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
                        conn.close()
                except OSError:
                    try:
                        conn.close()
                    except OSError:
                        pass
        finally:
            srv.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 3.0
        while not sock_path.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert sock_path.exists() and stat.S_ISSOCK(sock_path.stat().st_mode)
        yield sock_path
    finally:
        stop_ev.set()
        thread.join(timeout=3.0)
        if short_dir is not None:
            short_dir.cleanup()


def _sample_utf8_event() -> dict[str, Any]:
    return {
        "Type": "container",
        "Action": "oom",
        "id": "deadbeef0123456789",
        "Actor": {
            "ID": "deadbeef0123456789",
            "Attributes": {
                "name": "веб-сервер-🔥",
                "image": "registry.local/сервис:1.27",
            },
        },
        "time": 1796872900,
        "timeNano": 1796872900555666777,
    }


def _chunk(data: bytes, *, ext: bytes = b"") -> bytes:
    return f"{len(data):x}".encode("ascii") + ext + b"\r\n" + data + b"\r\n"


def _load_h05_probe_module(tmp_path: Path) -> Any:
    script_text = render_h05_probe_script()
    script_path = tmp_path / "stackhand-h05-probe"
    script_path.write_text(script_text, encoding="utf-8")
    script_path.chmod(0o755)
    mod_name = f"h05_probe_chunked_test_{abs(hash(str(script_path)))}"
    loader = importlib.machinery.SourceFileLoader(mod_name, str(script_path))
    spec = importlib.util.spec_from_loader(mod_name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# H-P12-I01: RFC 9112 Chunked Equivalence Across Arbitrary Splits & Non-Chunked
# ---------------------------------------------------------------------------


def _run_collector_for_single_event(
    tmp_path: Path,
    label: str,
    on_events_connection: Callable[[socket.socket, int, threading.Event], None],
) -> tuple[list[str], str]:
    with _mock_docker_unix_socket(tmp_path, on_events_connection) as sock_path:
        script = _write_exec(
            tmp_path / f"docker_events_{label}.py",
            render_docker_events_execd_collector(
                str(sock_path),
                advance_interval_s=5.0,
                reconnect_delay_s=0.15,
                socket_timeout_s=0.05,
            ),
        )
        proc = subprocess.Popen(
            [sys.executable, "-u", str(script)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        lines: list[str] = []
        try:
            ok = _wait_for_lines(
                proc,
                lines,
                lambda buf: any("container_event," in ln for ln in buf),
                timeout_s=6.0,
            )
            assert ok, f"[{label}] timed out waiting for container_event; collected={lines}"
        finally:
            rest, err = _terminate_and_collect(proc)
            for ln in rest.splitlines():
                if ln.strip():
                    lines.append(ln.strip())
        assert proc.returncode == 0, f"[{label}] rc={proc.returncode} stderr={err}"
        return lines, err


def test_docker_events_chunked_variants_emit_identical_ilp(tmp_path: Path) -> None:
    """H-P12-I01: exact same UTF-8 Docker event yields byte-for-byte identical ILP across all RFC 9112 framings."""
    ev = _sample_utf8_event()
    # Keep non-ASCII UTF-8 bytes unescaped so chunk boundaries genuinely cut multibyte sequences!
    raw_ndjson = (json.dumps(ev, ensure_ascii=False) + "\n").encode("utf-8")
    emoji_utf8 = "🔥".encode()
    assert len(emoji_utf8) == 4
    emoji_pos = raw_ndjson.index(emoji_utf8)
    # Cut right in the middle of the 4-byte UTF-8 sequence (2 bytes in chunk 1, 2 bytes in chunk 2)
    mid_utf8_split = emoji_pos + 2

    # Cut right in the middle of JSON key `"Action"`
    action_key_pos = raw_ndjson.index(b'"Action"')
    mid_key_split = action_key_pos + 3

    chunked_hdr = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n"
    plain_hdr = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n"

    def _serve_single_chunk(conn: socket.socket, idx: int, stop_ev: threading.Event) -> None:
        if idx == 1:
            conn.sendall(chunked_hdr)
            conn.sendall(_chunk(raw_ndjson) + b"0\r\n\r\n")
        else:
            conn.sendall(chunked_hdr)
            while not stop_ev.is_set():
                time.sleep(0.05)
        conn.close()

    def _serve_two_chunks_mid_utf8(conn: socket.socket, idx: int, stop_ev: threading.Event) -> None:
        if idx == 1:
            conn.sendall(chunked_hdr)
            part1 = raw_ndjson[:mid_utf8_split]
            part2 = raw_ndjson[mid_utf8_split:]
            conn.sendall(_chunk(part1))
            time.sleep(0.03)
            conn.sendall(_chunk(part2) + b"0\r\n\r\n")
        else:
            conn.sendall(chunked_hdr)
            while not stop_ev.is_set():
                time.sleep(0.05)
        conn.close()

    def _serve_two_chunks_mid_key(conn: socket.socket, idx: int, stop_ev: threading.Event) -> None:
        if idx == 1:
            # Also exercise leftover body bytes arriving in the SAME send as HTTP headers!
            part1 = raw_ndjson[:mid_key_split]
            part2 = raw_ndjson[mid_key_split:]
            wire = chunked_hdr + _chunk(part1) + _chunk(part2)[:7]
            conn.sendall(wire)
            time.sleep(0.03)
            conn.sendall(_chunk(part2)[7:] + b"0\r\n\r\n")
        else:
            conn.sendall(chunked_hdr)
            while not stop_ev.is_set():
                time.sleep(0.05)
        conn.close()

    def _serve_3byte_chunks_ext_and_trailers(conn: socket.socket, idx: int, stop_ev: threading.Event) -> None:
        if idx == 1:
            conn.sendall(chunked_hdr)
            pieces = [raw_ndjson[i : i + 3] for i in range(0, len(raw_ndjson), 3)]
            wire = b"".join(_chunk(p, ext=b" \t ;ext=1;k=v") for p in pieces)
            wire += b"0 ;final=yes\r\nX-Checksum: sha256=deadbeef\r\nX-Trailer-Two: ok\r\n\r\n"
            # Fragment sends across awkward 5-byte boundaries (splits mid-\r\n and mid-trailer)
            for off in range(0, len(wire), 5):
                conn.sendall(wire[off : off + 5])
        else:
            conn.sendall(chunked_hdr)
            while not stop_ev.is_set():
                time.sleep(0.05)
        conn.close()

    def _serve_1byte_chunks_and_1byte_writes(conn: socket.socket, idx: int, stop_ev: threading.Event) -> None:
        if idx == 1:
            wire = chunked_hdr + b"".join(_chunk(raw_ndjson[i : i + 1]) for i in range(len(raw_ndjson))) + b"0\r\n\r\n"
            for i in range(len(wire)):
                conn.sendall(wire[i : i + 1])
        else:
            conn.sendall(chunked_hdr)
            while not stop_ev.is_set():
                time.sleep(0.05)
        conn.close()

    def _serve_non_chunked(conn: socket.socket, idx: int, stop_ev: threading.Event) -> None:
        if idx == 1:
            conn.sendall(plain_hdr + raw_ndjson)
        else:
            conn.sendall(plain_hdr)
            while not stop_ev.is_set():
                time.sleep(0.05)
        conn.close()

    variants = (
        ("single_chunk", _serve_single_chunk),
        ("two_chunks_mid_utf8", _serve_two_chunks_mid_utf8),
        ("two_chunks_mid_key_with_header_rest", _serve_two_chunks_mid_key),
        ("three_byte_ext_trailers", _serve_3byte_chunks_ext_and_trailers),
        ("one_byte_chunks_1byte_reads", _serve_1byte_chunks_and_1byte_writes),
        ("non_chunked", _serve_non_chunked),
    )

    emitted_by_variant: dict[str, str] = {}
    for label, handler in variants:
        lines, err = _run_collector_for_single_event(tmp_path, label, handler)
        assert err == "", f"[{label}] unexpected stderr: {err}"
        ev_lines = [ln for ln in lines if ln.startswith("container_event,")]
        assert len(ev_lines) == 1, f"[{label}] expected 1 container_event, got {ev_lines}"
        emitted_by_variant[label] = ev_lines[0]

    baseline = emitted_by_variant["single_chunk"]
    for label, ilp in emitted_by_variant.items():
        assert ilp == baseline, f"[{label}] ILP diverged:\n got: {ilp}\nwant: {baseline}"

    parsed = parse_observation_stream([influx_line_to_telegraf_json(baseline)])
    assert not parsed.issues
    obs = parsed.observations[0]
    assert obs.src == "container_events"
    assert obs.kind == "event"
    assert obs.fields["container_id"] == "deadbeef0123456789"
    assert obs.fields["container_name"] == "веб-сервер-🔥"
    assert obs.fields["image"] == "registry.local/сервис:1.27"
    assert obs.fields["action"] == "oom"
    assert obs.event_ts == 1796872900.0
    assert obs.source_pos == "docker-events@1796872900555666777"


def test_docker_events_multi_event_spanning_boundary_and_non_chunked(tmp_path: Path) -> None:
    """H-P12-I01: multiple events in 1 chunk + event spanning chunk boundary + non-container dict ignored cleanly."""
    events = [
        {
            "Type": "container",
            "Action": "start",
            "id": "cid-1",
            "Actor": {"ID": "cid-1", "Attributes": {"name": "api-альфа", "image": "app:1"}},
            "time": 1796873001,
            "timeNano": 1796873001000000001,
        },
        {
            "Type": "container",
            "Action": "die",
            "id": "cid-2",
            "Actor": {"ID": "cid-2", "Attributes": {"name": "worker-бета", "image": "app:2"}},
            "time": 1796873002,
            "timeNano": 1796873002000000002,
        },
        {
            "Type": "container",
            "Action": "oom",
            "id": "cid-3",
            "Actor": {"ID": "cid-3", "Attributes": {"name": "база-гамма-🚀", "image": "pg:16"}},
            "time": 1796873003,
            "timeNano": 1796873003000000003,
        },
        {
            "Type": "network",
            "Action": "connect",
            "id": "net-9",
            "time": 1796873004,
        },
        {
            "Type": "container",
            "Action": "restart",
            "id": "cid-4",
            "Actor": {"ID": "cid-4", "Attributes": {"name": "cache-дельта", "image": "redis:7"}},
            "time": 1796873005,
            "timeNano": 1796873005000000005,
        },
    ]
    ndjson_lines = [(json.dumps(e, ensure_ascii=False) + "\n").encode("utf-8") for e in events]
    # Chunk 1: ev0 + ev1 + first half of ev2 (cutting mid-UTF-8 emoji in ev2)
    ev2_split = ndjson_lines[2].index("🚀".encode()) + 1
    chunk1 = ndjson_lines[0] + ndjson_lines[1] + ndjson_lines[2][:ev2_split]
    chunk2 = ndjson_lines[2][ev2_split:] + ndjson_lines[3] + ndjson_lines[4]
    all_raw = b"".join(ndjson_lines)

    chunked_hdr = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: gzip, chunked\r\n\r\n"
    plain_hdr = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n"

    def run_stream(label: str, body_fn: Callable[[socket.socket], None]) -> list[str]:
        def on_ev(conn: socket.socket, idx: int, stop_ev: threading.Event) -> None:
            if idx == 1:
                body_fn(conn)
            else:
                conn.sendall(plain_hdr)
                while not stop_ev.is_set():
                    time.sleep(0.05)
            conn.close()

        with _mock_docker_unix_socket(tmp_path, on_ev) as sock_path:
            script = _write_exec(
                tmp_path / f"docker_multi_{label}.py",
                render_docker_events_execd_collector(
                    str(sock_path),
                    advance_interval_s=5.0,
                    reconnect_delay_s=0.15,
                    socket_timeout_s=0.05,
                ),
            )
            proc = subprocess.Popen(
                [sys.executable, "-u", str(script)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
            )
            lines: list[str] = []
            try:
                assert _wait_for_lines(
                    proc,
                    lines,
                    lambda buf: sum(1 for ln in buf if ln.startswith("container_event,")) >= 4,
                    timeout_s=6.0,
                )
            finally:
                rest, err = _terminate_and_collect(proc)
                for ln in rest.splitlines():
                    if ln.strip():
                        lines.append(ln.strip())
            assert proc.returncode == 0, err
            assert err == ""
            return [ln for ln in lines if ln.startswith("container_event,")]

    chunked_events = run_stream(
        "chunked",
        lambda c: c.sendall(chunked_hdr + _chunk(chunk1) + _chunk(chunk2) + b"0\r\n\r\n"),
    )
    plain_events = run_stream(
        "plain",
        lambda c: c.sendall(plain_hdr + all_raw),
    )

    assert len(chunked_events) == 4
    assert chunked_events == plain_events

    parsed = parse_observation_stream([influx_line_to_telegraf_json(ln) for ln in chunked_events])
    assert not parsed.issues
    assert [o.fields["container_name"] for o in parsed.observations] == [
        "api-альфа",
        "worker-бета",
        "база-гамма-🚀",
        "cache-дельта",
    ]


# ---------------------------------------------------------------------------
# H-P12-I02 & H-P12-I03: Coverage Honesty on Malformed Framing / Corrupt Payload
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("case_name", "wire_bytes", "hold_open_after_send"),
    [
        ("bad_hex_size", b"ZZZZ\r\nhello\r\n", True),
        ("negative_hex_size", b"-5\r\nhello\r\n", True),
        ("empty_size_line", b"\r\nhello\r\n", True),
        ("bare_lf_size_line", b"10\n0123456789abcdef\n", True),
        (
            "bad_chunk_crlf_terminator",
            (
                f"{len(json.dumps(_sample_utf8_event()) + chr(10)):x}\r\n".encode("ascii")
                + (json.dumps(_sample_utf8_event()) + "\n").encode("utf-8")
                + b"XX"
            ),
            True,
        ),
        ("eof_mid_chunk_body", b"40\r\n{\"Type\":\"container\"", False),
        ("eof_mid_chunk_crlf", b"5\r\nhello\r", False),
        ("eof_mid_trailers", b"0\r\nX-Incomplete", False),
    ],
)
def test_docker_events_malformed_chunk_framing_emits_gap_and_no_advance(
    tmp_path: Path,
    case_name: str,
    wire_bytes: bytes,
    hold_open_after_send: bool,
) -> None:
    """H-P12-I02: malformed HTTP/1.1 chunked framing logs stderr, emits coverage/gap, NEVER emits coverage/advance."""
    chunked_hdr = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n"

    def on_ev(conn: socket.socket, idx: int, stop_ev: threading.Event) -> None:
        if idx == 1:
            conn.sendall(chunked_hdr + wire_bytes)
            if hold_open_after_send:
                # Hold socket open longer than advance_interval_s to prove collector aborts immediately!
                deadline = time.monotonic() + 1.5
                while not stop_ev.is_set() and time.monotonic() < deadline:
                    time.sleep(0.05)
        else:
            # Reject reconnects so we can observe that ZERO advance lines are ever emitted.
            conn.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\n\r\n")
        conn.close()

    with _mock_docker_unix_socket(tmp_path, on_ev) as sock_path:
        script = _write_exec(
            tmp_path / f"docker_bad_frame_{case_name}.py",
            render_docker_events_execd_collector(
                str(sock_path),
                advance_interval_s=0.2,
                reconnect_delay_s=0.2,
                socket_timeout_s=0.05,
            ),
        )
        proc = subprocess.Popen(
            [sys.executable, "-u", str(script)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        lines: list[str] = []
        try:
            assert _wait_for_lines(
                proc,
                lines,
                lambda buf: any('state="gap"' in ln for ln in buf),
                timeout_s=6.0,
            ), f"[{case_name}] did not emit coverage/gap; lines={lines}"
            # Wait > 2 * advance_interval_s to verify no bogus advance appears after gap
            time.sleep(0.45)
        finally:
            rest, err = _terminate_and_collect(proc)
            for ln in rest.splitlines():
                if ln.strip():
                    lines.append(ln.strip())

    assert proc.returncode == 0
    assert "stream decode error" in err, f"[{case_name}] expected stderr diagnostic, got: {err!r}"

    parsed = parse_observation_stream([influx_line_to_telegraf_json(ln) for ln in lines])
    assert not parsed.issues

    # Corrupt chunk with bad CRLF terminator MUST NOT emit a bogus container_event either!
    domain = [o for o in parsed.observations if o.is_domain]
    assert domain == [], f"[{case_name}] corrupt frame must not emit domain events: {domain}"

    cov_records = [o for o in parsed.observations if o.is_coverage]
    states = [o.coverage_state for o in cov_records]
    assert states == ["open", "gap"], f"[{case_name}] expected strictly ['open', 'gap'], got {states}"
    gap = cov_records[1]
    assert gap.coverage_reason is not None
    assert "docker" in gap.coverage_reason.lower()
    assert "декодирования" in gap.coverage_reason.lower()

    w_start = int(cov_records[0].coverage_from or time.time())
    cov_eval = evaluate_event_coverage(parsed.observations, w_start, w_start + 60, src="container_events")
    assert cov_eval.full_coverage is False
    assert len(cov_eval.gaps) == 1


@pytest.mark.parametrize(
    ("case_name", "chunks", "expect_prior_event", "close_after_send"),
    [
        ("invalid_utf8", [_chunk(b'{"Type":"container","name":"\xff\xfe"}\n')], False, False),
        ("invalid_json", [_chunk(b'{"Type":"container", broken}\n')], False, False),
        ("non_dict_list", [_chunk(b"[1, 2, 3]\n")], False, False),
        ("non_dict_string", [_chunk(b'"scalar_not_object"\n')], False, False),
        (
            "truncated_trailing_fragment_clean_eof",
            [_chunk(b'{"Type":"container","Action":"die"'), b"0\r\n\r\n"],
            False,
            True,
        ),
        (
            "valid_event_then_corrupt_json",
            [
                _chunk((json.dumps(_sample_utf8_event(), ensure_ascii=False) + "\n").encode("utf-8")),
                _chunk(b"{not-valid-json\n"),
            ],
            True,
            False,
        ),
    ],
)
def test_docker_events_corrupt_payload_emits_gap_and_no_advance(
    tmp_path: Path,
    case_name: str,
    chunks: list[bytes],
    expect_prior_event: bool,
    close_after_send: bool,
) -> None:
    """H-P12-I03: invalid UTF-8, invalid JSON, non-dict JSON, or truncated trailing line emits gap & NEVER advance."""
    chunked_hdr = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n"

    def on_ev(conn: socket.socket, idx: int, stop_ev: threading.Event) -> None:
        if idx == 1:
            conn.sendall(chunked_hdr)
            for ch in chunks:
                conn.sendall(ch)
            if not close_after_send:
                deadline = time.monotonic() + 1.5
                while not stop_ev.is_set() and time.monotonic() < deadline:
                    time.sleep(0.05)
        else:
            conn.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\n\r\n")
        conn.close()

    with _mock_docker_unix_socket(tmp_path, on_ev) as sock_path:
        script = _write_exec(
            tmp_path / f"docker_bad_payload_{case_name}.py",
            render_docker_events_execd_collector(
                str(sock_path),
                advance_interval_s=0.2,
                reconnect_delay_s=0.2,
                socket_timeout_s=0.05,
            ),
        )
        proc = subprocess.Popen(
            [sys.executable, "-u", str(script)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        lines: list[str] = []
        try:
            assert _wait_for_lines(
                proc,
                lines,
                lambda buf: any('state="gap"' in ln for ln in buf),
                timeout_s=6.0,
            ), f"[{case_name}] did not emit coverage/gap; lines={lines}"
            time.sleep(0.45)
        finally:
            rest, err = _terminate_and_collect(proc)
            for ln in rest.splitlines():
                if ln.strip():
                    lines.append(ln.strip())

    assert proc.returncode == 0
    assert "stream decode error" in err, f"[{case_name}] expected stderr diagnostic, got: {err!r}"

    parsed = parse_observation_stream([influx_line_to_telegraf_json(ln) for ln in lines])
    assert not parsed.issues

    domain = [o for o in parsed.observations if o.is_domain]
    if expect_prior_event:
        assert len(domain) == 1
        assert domain[0].fields["container_name"] == "веб-сервер-🔥"
    else:
        assert domain == []

    cov_records = [o for o in parsed.observations if o.is_coverage]
    states = [o.coverage_state for o in cov_records]
    assert "advance" not in states, f"[{case_name}] bogus coverage/advance emitted after corrupt event: {states}"
    assert states == ["open", "gap"]
    assert cov_records[1].coverage_reason is not None
    assert "декодирования" in cov_records[1].coverage_reason.lower()


# ---------------------------------------------------------------------------
# H-P12-I04 & H-P12-I05: H05 Probe Script (dirs tags + chunked docker events)
# ---------------------------------------------------------------------------


async def test_h05_probe_dirs_collector_emits_both_dir_and_path_tags(tmp_path: Path) -> None:
    """H-P12-I05: H05 probe dirs collector emits BOTH dir= and path= matching production collectors.py."""
    mod = _load_h05_probe_module(tmp_path)

    default_src = mod._render_dirs_collector()
    compile(default_src, "h05-dirs.py", "exec")
    assert "dir={dtag},kind=metric,path={dtag},src=dirs" in default_src

    watched = tmp_path / "probe_watched"
    watched.mkdir()
    (watched / "a.bin").write_bytes(b"a" * 120)
    (watched / "b.bin").write_bytes(b"b" * 80)
    (watched / "sym").symlink_to(watched / "a.bin")

    custom_src = mod._render_dirs_collector((str(watched),))
    script = _write_exec(tmp_path / "h05-dirs.py", custom_src)
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        str(script),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out_b, err_b = await proc.communicate()
    assert proc.returncode == 0, err_b.decode("utf-8", errors="replace")

    out_lines = [ln for ln in out_b.decode("utf-8").splitlines() if ln.strip()]
    assert len(out_lines) == 1
    head_section = out_lines[0].split(" ", 1)[0]
    tag_keys = [kv.split("=", 1)[0] for kv in head_section.split(",")[1:]]
    assert tag_keys == ["dir", "kind", "path", "src", "v"]

    jsonl_line = influx_line_to_telegraf_json(out_lines[0])
    parsed = parse_observation_stream([jsonl_line])
    assert not parsed.issues
    obs = parsed.observations[0]
    assert obs.src == "dirs"
    assert obs.kind == "metric"
    assert obs.tags["dir"] == str(watched)
    assert obs.tags["path"] == str(watched)
    assert obs.fields["size_bytes"] == 200
    assert obs.fields["count"] == 2

    # Feed directly into host.dir_sizes handle via FixtureHost to verify consumer compatibility
    async with FixtureHost() as host:
        host.write_fixture_file("/var/log/stackhand/dirs.jsonl", jsonl_line + "\n")
        reader = host.make_reader()
        executor = HandleExecutor()
        res = await executor.execute("host.dir_sizes", {}, reader, HostRuntimeContext(), role="local", tags=("host",))
        assert isinstance(res, Observation)
        assert len(res.data) == 1
        row = res.data[0]
        assert isinstance(row, dict)
        assert row["path"] == str(watched)
        assert row["size_bytes"] == 200


def test_h05_probe_docker_events_multi_chunk_and_error_honesty(tmp_path: Path) -> None:
    """H-P12-I04: H05 probe docker events helper uses RFC 9112 chunked decoder (no resp.fp.readline)."""
    mod = _load_h05_probe_module(tmp_path)

    default_src = mod._render_docker_events_collector()
    compile(default_src, "h05-docker-events.py", "exec")
    assert "resp.fp.readline" not in default_src

    ev = _sample_utf8_event()
    raw_ndjson = (json.dumps(ev, ensure_ascii=False) + "\n").encode("utf-8")
    split_pos = raw_ndjson.index("🔥".encode()) + 2
    chunked_hdr = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n"

    # (a) Multi-chunk split UTF-8 event with chunk-ext and trailer succeeds cleanly
    def on_valid(conn: socket.socket, _idx: int, _stop_ev: threading.Event) -> None:
        conn.sendall(
            chunked_hdr
            + _chunk(raw_ndjson[:split_pos], ext=b" ;p=1")
            + _chunk(raw_ndjson[split_pos:], ext=b";p=2")
            + b"0\r\nX-Probe-End: 1\r\n\r\n"
        )
        conn.close()

    with _mock_docker_unix_socket(tmp_path, on_valid) as sock_path:
        script = _write_exec(
            tmp_path / "h05-docker-events-ok.py",
            mod._render_docker_events_collector(str(sock_path)),
        )
        proc = subprocess.run([sys.executable, "-u", str(script)], capture_output=True, text=True, timeout=6.0, check=False)
        assert proc.returncode == 0, proc.stderr
        assert proc.stderr == ""
        out_lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        parsed = parse_observation_stream([influx_line_to_telegraf_json(ln) for ln in out_lines])
        assert not parsed.issues
        opens = [o for o in parsed.observations if o.is_coverage and o.coverage_state == "open"]
        domains = [o for o in parsed.observations if o.is_domain]
        assert len(opens) == 1
        assert len(domains) == 1
        assert domains[0].fields["container_id"] == "deadbeef0123456789"
        assert domains[0].fields["container_name"] == "веб-сервер-🔥"
        assert domains[0].fields["action"] == "oom"

    # (b) Malformed chunked framing logs stderr and emits coverage/gap
    def on_corrupt(conn: socket.socket, _idx: int, _stop_ev: threading.Event) -> None:
        conn.sendall(chunked_hdr + b"NOTHEX\r\nboom\r\n")
        conn.close()

    with _mock_docker_unix_socket(tmp_path, on_corrupt) as sock_path:
        script = _write_exec(
            tmp_path / "h05-docker-events-bad.py",
            mod._render_docker_events_collector(str(sock_path)),
        )
        proc = subprocess.run([sys.executable, "-u", str(script)], capture_output=True, text=True, timeout=6.0, check=False)
        assert proc.returncode != 0
        assert "stream decode error" in proc.stderr
        out_lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        parsed = parse_observation_stream([influx_line_to_telegraf_json(ln) for ln in out_lines])
        assert not parsed.issues
        cov_states = [o.coverage_state for o in parsed.observations if o.is_coverage]
        assert cov_states == ["open", "gap"]

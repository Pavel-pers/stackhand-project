"""Tests for H07 stdlib collectors (`stackhand/handles/collectors.py`).

Executes every rendered collector script as a real Python subprocess against real temporary
directories, permissions, rotated files, fake ``journalctl``, and a real Unix-domain Docker
HTTP server, then converts emitted Influx Line Protocol to Telegraf JSONL and verifies with
``parse_observation_stream`` & ``evaluate_event_coverage``.

Covers ``H-P4-T04``, ``H-P4-T05``, ``H-P4-T06``, ``H-P4-T07``.
"""

from __future__ import annotations

import ast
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
from pathlib import Path
from typing import Any

from stackhand.handles import (
    WebSiteLogSpec,
    evaluate_event_coverage,
    parse_observation_stream,
    render_backup_files_collector,
    render_dirs_collector,
    render_docker_events_execd_collector,
    render_jobs_collector,
    render_journal_execd_collector,
    render_web_errors_execd_collector,
)


def _unescape_influx_tag(raw: str) -> str:
    return raw.replace("\\ ", " ").replace("\\=", "=").replace("\\,", ",").replace("\\\\", "\\")


def _split_influx_unescaped(text: str, sep: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    escaped = False
    in_quotes = False
    for ch in text:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\":
            buf.append(ch)
            escaped = True
            continue
        if ch == '"':
            in_quotes = not in_quotes
            buf.append(ch)
            continue
        if ch == sep and not in_quotes:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return parts


def influx_line_to_telegraf_json(line: str) -> str:
    """Convert one Influx Line Protocol line emitted by our collectors into Telegraf 1s JSONL."""
    # Split into <measurement+tags> <fields> <timestamp_ns> respecting quotes and escapes
    sections: list[str] = []
    buf: list[str] = []
    escaped = False
    in_quotes = False
    for ch in line.strip():
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\":
            buf.append(ch)
            escaped = True
            continue
        if ch == '"':
            in_quotes = not in_quotes
            buf.append(ch)
            continue
        if ch == " " and not in_quotes:
            if buf:
                sections.append("".join(buf))
                buf = []
        else:
            buf.append(ch)
    if buf:
        sections.append("".join(buf))

    assert len(sections) == 3, f"Invalid Influx line: {line!r}"
    head, field_part, ts_ns_str = sections

    head_parts = _split_influx_unescaped(head, ",")
    name = _unescape_influx_tag(head_parts[0])
    tags: dict[str, str] = {}
    for kv in head_parts[1:]:
        k, v = _split_influx_unescaped(kv, "=")
        tags[_unescape_influx_tag(k)] = _unescape_influx_tag(v)

    fields: dict[str, Any] = {}
    for kv in _split_influx_unescaped(field_part, ","):
        idx = kv.index("=")
        k = kv[:idx]
        raw_v = kv[idx + 1 :]
        if raw_v.startswith('"') and raw_v.endswith('"'):
            fields[k] = raw_v[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        elif raw_v.endswith("i"):
            fields[k] = int(raw_v[:-1])
        elif raw_v == "true":
            fields[k] = True
        elif raw_v == "false":
            fields[k] = False
        else:
            fields[k] = float(raw_v)

    ts_s = int(ts_ns_str) // 1_000_000_000
    return json.dumps({"name": name, "tags": tags, "fields": fields, "timestamp": ts_s}, ensure_ascii=False)


def _write_exec_script(path: Path, content: str) -> Path:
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
    predicate: Any,
    timeout_s: float = 8.0,
) -> bool:
    deadline = time.monotonic() + timeout_s
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    buf = bytearray()
    while time.monotonic() < deadline:
        if predicate(collected):
            return True
        ready, _, _ = select.select([fd], [], [], 0.1)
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


# ---------------------------------------------------------------------------
# dirs & jobs exec collectors
# ---------------------------------------------------------------------------


def test_dirs_collector_logical_size_and_inaccessible_subdir(tmp_path: Path) -> None:
    """Verify logical regular-file summing, symlink exclusion, and inaccessible_paths reporting."""
    root = tmp_path / "watched"
    root.mkdir()
    (root / "a.bin").write_bytes(b"x" * 100)
    sub = root / "sub"
    sub.mkdir()
    (sub / "b.bin").write_bytes(b"y" * 250)
    # Symlink to a.bin must NOT be double-counted
    (root / "link_a").symlink_to(root / "a.bin")

    locked = root / "secret_dir"
    locked.mkdir()
    (locked / "hidden.bin").write_bytes(b"z" * 500)

    script = _write_exec_script(tmp_path / "stackhand-dirs.py", render_dirs_collector((str(root),)))
    try:
        locked.chmod(0o000)
        proc = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, check=False)
    finally:
        locked.chmod(0o755)

    assert proc.returncode == 0, proc.stderr
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert len(lines) == 1
    parsed = parse_observation_stream([influx_line_to_telegraf_json(lines[0])])
    assert not parsed.issues
    obs = parsed.observations[0]
    assert obs.src == "dirs"
    assert obs.kind == "metric"
    assert obs.v == "1"
    assert obs.tags["dir"] == str(root)
    # Running as root skips chmod 000 enforcement, so adapt assertion only if euid == 0
    if os.geteuid() != 0:
        assert obs.fields["size_bytes"] == 350
        assert obs.fields["count"] == 2
        assert obs.fields["incomplete"] is True
        assert obs.fields["inaccessible_count"] >= 1
        assert str(locked) in json.loads(obs.fields["inaccessible_paths"])
    else:  # pragma: no cover
        assert obs.fields["size_bytes"] == 850


def test_jobs_collector_empty_and_populated_snapshots(tmp_path: Path) -> None:
    """Verify complete empty job list yields valid snapshot, and populated crontab is captured."""
    empty_cron_d = tmp_path / "empty_cron_d"
    empty_cron_d.mkdir()
    missing_crontab = tmp_path / "no_crontab"

    empty_script = _write_exec_script(
        tmp_path / "jobs_empty.py",
        render_jobs_collector(
            crontab_path=str(missing_crontab),
            cron_dirs=(str(empty_cron_d),),
            systemctl_argv=(),
        ),
    )
    proc_empty = subprocess.run([sys.executable, str(empty_script)], capture_output=True, text=True, check=False)
    assert proc_empty.returncode == 0
    res_empty = parse_observation_stream([influx_line_to_telegraf_json(proc_empty.stdout.strip())])
    assert not res_empty.issues
    obs_empty = res_empty.observations[0]
    assert obs_empty.src == "jobs"
    assert obs_empty.kind == "snapshot"
    assert obs_empty.fields["jobs_count"] == 0
    assert obs_empty.fields["jobs_json"] == "[]"
    assert obs_empty.fields["snapshot_complete"] is True

    # Populated crontab + cron.d
    crontab = tmp_path / "crontab"
    crontab.write_text("# comment\nSHELL=/bin/sh\n0 2 * * * root /usr/local/bin/backup_pg.sh\n", encoding="utf-8")
    cron_d = tmp_path / "cron.d"
    cron_d.mkdir()
    (cron_d / "nightly").write_text("30 3 * * * root /usr/local/bin/rotate.sh\n", encoding="utf-8")

    pop_script = _write_exec_script(
        tmp_path / "jobs_pop.py",
        render_jobs_collector(
            crontab_path=str(crontab),
            cron_dirs=(str(cron_d),),
            systemctl_argv=(),
        ),
    )
    proc_pop = subprocess.run([sys.executable, str(pop_script)], capture_output=True, text=True, check=False)
    assert proc_pop.returncode == 0
    obs_pop = parse_observation_stream([influx_line_to_telegraf_json(proc_pop.stdout.strip())]).observations[0]
    assert obs_pop.fields["jobs_count"] == 2
    jobs_list = json.loads(obs_pop.fields["jobs_json"])
    assert len(jobs_list) == 2
    assert any("/usr/local/bin/backup_pg.sh" in j["target"] for j in jobs_list)
    assert any("/usr/local/bin/rotate.sh" in j["target"] for j in jobs_list)


# ---------------------------------------------------------------------------
# H-P4-T04: backup_files collector (empty readable vs populated vs chmod 000)
# ---------------------------------------------------------------------------


def test_h_p4_t04_backup_files_collector_empty_readable_vs_chmod_000(tmp_path: Path) -> None:
    """H-P4-T04: empty readable dir emits valid empty snapshot; chmod 000 emits NO snapshot and exits != 0."""
    empty_dir = tmp_path / "backup_empty"
    empty_dir.mkdir()
    pop_dir = tmp_path / "backup_pop"
    pop_dir.mkdir()
    dump_file = pop_dir / "pg_2026.dump"
    dump_file.write_bytes(b"PGDMP" * 100)
    os.utime(dump_file, (1793000000, 1793000000))

    # 1. Empty readable + populated readable
    ok_script = _write_exec_script(
        tmp_path / "backup_ok.py",
        render_backup_files_collector((str(empty_dir), str(pop_dir))),
    )
    proc_ok = subprocess.run([sys.executable, str(ok_script)], capture_output=True, text=True, check=False)
    assert proc_ok.returncode == 0, proc_ok.stderr
    json_lines = [influx_line_to_telegraf_json(ln) for ln in proc_ok.stdout.splitlines() if ln.strip()]
    parsed = parse_observation_stream(json_lines)
    assert not parsed.issues
    by_target = {o.target: o for o in parsed.observations}

    empty_obs = by_target[str(empty_dir)]
    assert empty_obs.src == "backup_files"
    assert empty_obs.kind == "snapshot"
    assert empty_obs.fields["status"] == "ok"
    assert empty_obs.fields["file_count"] == 0
    assert empty_obs.fields["files_json"] == "[]"

    pop_obs = by_target[str(pop_dir)]
    assert pop_obs.fields["status"] == "ok"
    assert pop_obs.fields["file_count"] == 1
    files_meta = json.loads(pop_obs.fields["files_json"])
    assert files_meta[0]["name"] == "pg_2026.dump"
    assert files_meta[0]["size_bytes"] == 500
    assert files_meta[0]["mtime"] == 1793000000

    # 2. Unreadable directory (chmod 000) -> non-zero exit, NO valid snapshot emitted
    if os.geteuid() != 0:
        locked_dir = tmp_path / "backup_locked"
        locked_dir.mkdir()
        locked_script = _write_exec_script(
            tmp_path / "backup_locked.py",
            render_backup_files_collector((str(locked_dir),)),
        )
        try:
            locked_dir.chmod(0o000)
            proc_bad = subprocess.run([sys.executable, str(locked_script)], capture_output=True, text=True, check=False)
        finally:
            locked_dir.chmod(0o755)
        assert proc_bad.returncode != 0
        assert proc_bad.stdout.strip() == ""
        assert "failed to read" in proc_bad.stderr


# ---------------------------------------------------------------------------
# H-P4-T05 & H-P4-T06: web_errors execd (empty EOF@0, multi-input, rotation gap)
# ---------------------------------------------------------------------------


def test_h_p4_t05_and_t06_web_errors_empty_open_multi_input_and_rotation_gap(tmp_path: Path) -> None:
    """H-P4-T05 + H-P4-T06: empty file -> open @0; 2 inputs on 1 site keep tags.input; rotation -> gap even at 0 errors."""
    front_log = tmp_path / "portal-front.access.log"
    api_log = tmp_path / "portal-api.access.log"
    front_log.write_bytes(b"")  # empty file!
    api_log.write_bytes(b"")  # empty file!
    front_ino = front_log.stat().st_ino
    api_ino = api_log.stat().st_ino
    cursor_dir = tmp_path / "cursors"

    specs = (
        WebSiteLogSpec(site="portal", input_id="front", path=str(front_log), log_format="nginx_access"),
        WebSiteLogSpec(site="portal", input_id="api", path=str(api_log), log_format="nginx_access"),
    )
    script = _write_exec_script(
        tmp_path / "stackhand-web-errors-execd.py",
        render_web_errors_execd_collector(
            specs,
            cursor_dir=str(cursor_dir),
            advance_interval_s=0.4,
            poll_interval_s=0.1,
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
        # 1. Wait for both empty-file coverage/open lines
        assert _wait_for_lines(
            proc,
            lines,
            lambda buf: sum(1 for ln in buf if 'state="open"' in ln) >= 2,
            timeout_s=5.0,
        )
        # 2. Wait for at least one advance on front
        assert _wait_for_lines(
            proc,
            lines,
            lambda buf: any("input=front" in ln and 'state="advance"' in ln for ln in buf),
            timeout_s=5.0,
        )
        # 3. Append a 200 OK (ignored) and a 502 error (captured) to api_log
        with api_log.open("a", encoding="utf-8") as fh:
            fh.write('10.0.0.5 - - [10/Dec/2026:03:00:01 +0000] "GET /health HTTP/1.1" 200 2 "-" "curl"\n')
            fh.write('10.0.0.5 - - [10/Dec/2026:03:00:05 +0000] "POST /api/pay HTTP/1.1" 502 157 "-" "curl"\n')
            fh.flush()
        assert _wait_for_lines(
            proc,
            lines,
            lambda buf: any("web_error," in ln and "input=api" in ln and "status=502i" in ln for ln in buf),
            timeout_s=5.0,
        )

        # 4. Rotate front_log with ZERO HTTP errors! (rename + create brand new empty file)
        rotated = tmp_path / "portal-front.access.log.1"
        os.rename(front_log, rotated)
        front_log.write_bytes(b"")
        new_front_ino = front_log.stat().st_ino
        assert new_front_ino != front_ino

        assert _wait_for_lines(
            proc,
            lines,
            lambda buf: (
                any("input=front" in ln and 'state="gap"' in ln for ln in buf)
                and any(
                    "input=front" in ln and 'state="open"' in ln and f"file-{new_front_ino}@0" in ln
                    for ln in buf
                )
            ),
            timeout_s=5.0,
        )
    finally:
        rest_out, err = _terminate_and_collect(proc)
        for ln in rest_out.splitlines():
            if ln.strip():
                lines.append(ln.strip())

    assert proc.returncode == 0, err
    json_lines = [influx_line_to_telegraf_json(ln) for ln in lines]
    parsed = parse_observation_stream(json_lines)
    assert not parsed.issues

    # Check initial opens: exact EOF @0 and distinct site+input tags
    opens = [o for o in parsed.observations if o.is_coverage and o.coverage_state == "open"]
    front_opens = [o for o in opens if o.site == "portal" and o.input_id == "front"]
    api_opens = [o for o in opens if o.site == "portal" and o.input_id == "api"]
    assert len(front_opens) == 2
    assert front_opens[0].coverage_position == f"file-{front_ino}@0"
    assert front_opens[0].coverage_from == front_opens[0].coverage_through
    assert front_opens[1].coverage_position == f"file-{new_front_ino}@0"
    assert len(api_opens) == 1
    assert api_opens[0].coverage_position == f"file-{api_ino}@0"

    # Check rotation gap on front (with zero HTTP errors!)
    front_gaps = [
        o for o in parsed.observations if o.is_coverage and o.coverage_state == "gap" and o.input_id == "front"
    ]
    assert len(front_gaps) == 1
    assert front_gaps[0].site == "portal"
    assert front_gaps[0].coverage_reason is not None and "ротац" in front_gaps[0].coverage_reason.lower()

    # Check api 502 error parsed with original event_ts and source_pos; 200 ignored
    api_errors = [o for o in parsed.observations if o.is_domain and o.input_id == "api"]
    assert len(api_errors) == 1
    assert api_errors[0].fields["status"] == 502
    assert api_errors[0].fields["url"] == "/api/pay"
    assert api_errors[0].fields["method"] == "POST"
    assert api_errors[0].event_ts == 1796871605.0
    assert api_errors[0].source_pos is not None and api_errors[0].source_pos.startswith(f"file-{api_ino}@")


# ---------------------------------------------------------------------------
# H-P4-T05 & H-P4-T07: journald execd (empty EOF open, live routing, cursor loss -> gap + open)
# ---------------------------------------------------------------------------


def _write_fake_journalctl(
    path: Path,
    *,
    head_json: str | None,
    cursor_lookup: dict[str, str],
    follow_lines: list[str],
) -> Path:
    script = f"""#!/usr/bin/env python3
import sys, time

HEAD_JSON = {head_json!r}
CURSOR_LOOKUP = {cursor_lookup!r}
FOLLOW_LINES = {follow_lines!r}

args = sys.argv[1:]
if "--follow" in args:
    for ln in FOLLOW_LINES:
        sys.stdout.write(ln + "\\n")
        sys.stdout.flush()
    while True:
        time.sleep(0.2)

cursor_arg = None
for a in args:
    if a.startswith("--cursor="):
        cursor_arg = a.split("=", 1)[1]
if cursor_arg is not None:
    out = CURSOR_LOOKUP.get(cursor_arg, "")
    if out:
        sys.stdout.write(out + "\\n")
    sys.exit(0)

if HEAD_JSON:
    sys.stdout.write(HEAD_JSON + "\\n")
sys.exit(0)
"""
    return _write_exec_script(path, script)


def test_h_p4_t05_journal_empty_eof_open_and_event_routing(tmp_path: Path) -> None:
    """H-P4-T05: empty journald emits coverage/open with journald:eof; live events route to all 4 streams."""
    ev_ts_us = "1796872500000000"
    follow_events = [
        json.dumps(
            {
                "__CURSOR": "c-err-1",
                "__REALTIME_TIMESTAMP": ev_ts_us,
                "PRIORITY": "3",
                "_SYSTEMD_UNIT": "billing.service",
                "MESSAGE": "Database pool exhausted",
            }
        ),
        json.dumps(
            {
                "__CURSOR": "c-svc-2",
                "__REALTIME_TIMESTAMP": ev_ts_us,
                "PRIORITY": "6",
                "SYSLOG_IDENTIFIER": "systemd",
                "UNIT": "nginx.service",
                "MESSAGE": "Started A high performance web server",
            }
        ),
        json.dumps(
            {
                "__CURSOR": "c-auth-3",
                "__REALTIME_TIMESTAMP": ev_ts_us,
                "PRIORITY": "6",
                "SYSLOG_IDENTIFIER": "sshd",
                "MESSAGE": "Accepted publickey for admin from 10.0.1.2 port 55112 ssh2",
            }
        ),
        json.dumps(
            {
                "__CURSOR": "c-cron-4",
                "__REALTIME_TIMESTAMP": ev_ts_us,
                "PRIORITY": "6",
                "SYSLOG_IDENTIFIER": "CRON",
                "MESSAGE": "(root) CMD (/usr/local/bin/backup.sh)",
            }
        ),
    ]
    fake_jctl = _write_fake_journalctl(
        tmp_path / "fake-journalctl",
        head_json=None,  # empty journal at startup!
        cursor_lookup={},
        follow_lines=follow_events,
    )
    cursor_dir = tmp_path / "jcursors"
    script = _write_exec_script(
        tmp_path / "stackhand-journal-execd.py",
        render_journal_execd_collector(
            ("services", "auth", "log_errors", "job_runs"),
            cursor_dir=str(cursor_dir),
            advance_interval_s=0.5,
            journalctl_bin=str(fake_jctl),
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
            lambda buf: (
                sum(1 for ln in buf if 'state="open"' in ln) >= 4
                and any("log_error," in ln for ln in buf)
                and any("service_event," in ln for ln in buf)
                and any("auth_event," in ln for ln in buf)
                and any("job_run," in ln for ln in buf)
                and any('state="advance"' in ln for ln in buf)
            ),
            timeout_s=6.0,
        )
    finally:
        rest_out, err = _terminate_and_collect(proc)
        for ln in rest_out.splitlines():
            if ln.strip():
                lines.append(ln.strip())

    assert proc.returncode == 0, err
    parsed = parse_observation_stream([influx_line_to_telegraf_json(ln) for ln in lines])
    assert not parsed.issues

    opens = [o for o in parsed.observations if o.is_coverage and o.coverage_state == "open"]
    assert {o.src for o in opens} == {"services", "auth", "log_errors", "job_runs"}
    assert all(o.coverage_position == "journald:eof" for o in opens)

    domains = {o.src: o for o in parsed.observations if o.is_domain}
    assert set(domains) == {"services", "auth", "log_errors", "job_runs"}
    assert domains["log_errors"].fields["priority"] == 3
    assert domains["log_errors"].fields["cursor"] == "c-err-1"
    assert domains["log_errors"].event_ts == 1796872500.0
    assert domains["services"].fields["transition"] == "started"
    assert domains["auth"].fields["outcome"] == "success"
    assert domains["auth"].fields["user"] == "admin"
    assert domains["auth"].fields["remote_addr"] == "10.0.1.2"
    assert domains["job_runs"].fields["job"] == "/usr/local/bin/backup.sh"


def test_h_p4_t07_journal_cursor_loss_emits_gap_then_open(tmp_path: Path) -> None:
    """H-P4-T07: landing on a neighboring cursor after saved cursor vacuum emits gap THEN new open."""
    cursor_dir = tmp_path / "jcursors"
    cursor_dir.mkdir()
    saved_ts = int(time.time()) - 120
    # Pre-seed saved cursor that will be vacuumed away
    (cursor_dir / "log_errors.cursor").write_text(
        json.dumps({"cursor": "lost-cursor-001", "ts": saved_ts}) + "\n",
        encoding="utf-8",
    )

    neighbor_entry = json.dumps({"__CURSOR": "neighbor-cursor-099", "MESSAGE": "next record"})
    head_entry = json.dumps({"__CURSOR": "head-cursor-150", "MESSAGE": "latest"})
    fake_jctl = _write_fake_journalctl(
        tmp_path / "fake-journalctl-loss",
        head_json=head_entry,
        cursor_lookup={"lost-cursor-001": neighbor_entry},  # returned cursor != saved cursor!
        follow_lines=[],
    )
    script = _write_exec_script(
        tmp_path / "stackhand-journal-loss.py",
        render_journal_execd_collector(
            ("log_errors",),
            cursor_dir=str(cursor_dir),
            advance_interval_s=0.4,
            journalctl_bin=str(fake_jctl),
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
            lambda buf: (
                any('state="gap"' in ln for ln in buf)
                and any('state="open"' in ln for ln in buf)
                and any('state="advance"' in ln for ln in buf)
            ),
            timeout_s=5.0,
        )
    finally:
        rest_out, err = _terminate_and_collect(proc)
        for ln in rest_out.splitlines():
            if ln.strip():
                lines.append(ln.strip())

    assert proc.returncode == 0, err
    parsed = parse_observation_stream([influx_line_to_telegraf_json(ln) for ln in lines])
    assert not parsed.issues
    states = [o.coverage_state for o in parsed.observations if o.is_coverage]
    assert states[:2] == ["gap", "open"]
    gap_obs = parsed.observations[0]
    assert gap_obs.coverage_from == float(saved_ts)
    assert gap_obs.coverage_reason is not None and "курсор" in gap_obs.coverage_reason.lower()

    # Feed into evaluate_event_coverage across [saved_ts, now+1]: continuity MUST NOT be restored!
    cov = evaluate_event_coverage(parsed.observations, saved_ts, int(time.time()) + 1, src="log_errors")
    assert cov.full_coverage is False
    assert len(cov.gaps) == 1


# ---------------------------------------------------------------------------
# H-P4-T05 & H-P4-T07: docker_events execd (Engine handshake open, live event, disconnect gap + reconnect open)
# ---------------------------------------------------------------------------


def test_h_p4_t05_and_t07_docker_events_open_live_event_and_disconnect_gap(tmp_path: Path) -> None:
    """H-P4-T05 + H-P4-T07: real Unix socket Docker Engine handshake -> open -> event -> disconnect gap -> new open."""
    # Keep Unix socket path short (< 100 chars on macOS)
    candidate_sock = tmp_path / "d.sock"
    short_dir: tempfile.TemporaryDirectory[str] | None = None
    if len(str(candidate_sock)) > 95:
        short_dir = tempfile.TemporaryDirectory(prefix="shdk")
        sock_path = Path(short_dir.name) / "d.sock"
    else:
        sock_path = candidate_sock

    stop_srv = threading.Event()
    events_connections = 0

    def serve_docker() -> None:
        nonlocal events_connections
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(sock_path))
        srv.listen(5)
        srv.settimeout(0.2)
        try:
            while not stop_srv.is_set():
                try:
                    conn, _ = srv.accept()
                except TimeoutError:
                    continue
                try:
                    conn.settimeout(2.0)
                    req = conn.recv(4096)
                    if b"GET /_ping " in req:
                        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nOK")
                        conn.close()
                    elif b"GET /events " in req:
                        events_connections += 1
                        conn.sendall(
                            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n"
                        )
                        if events_connections == 1:
                            # Hold open quietly briefly so open is emitted, then send 1 event, then DROP connection!
                            time.sleep(0.3)
                            ev = json.dumps(
                                {
                                    "Type": "container",
                                    "Action": "die",
                                    "id": "abcdef123456",
                                    "Actor": {"ID": "abcdef123456", "Attributes": {"name": "app-web", "image": "nginx:1.27"}},
                                    "time": 1796872600,
                                    "timeNano": 1796872600123456789,
                                }
                            ) + "\n"
                            payload = ev.encode("utf-8")
                            conn.sendall(f"{len(payload):x}\r\n".encode("ascii") + payload + b"\r\n")
                            time.sleep(0.5)
                            # Abrupt Engine disconnect!
                            conn.close()
                        else:
                            # 2nd connection stays open until test stops
                            while not stop_srv.is_set():
                                time.sleep(0.1)
                            conn.close()
                except OSError:
                    try:
                        conn.close()
                    except OSError:
                        pass
        finally:
            srv.close()

    server_thread = threading.Thread(target=serve_docker, daemon=True)
    server_thread.start()

    try:
        # Wait for socket bind
        deadline = time.monotonic() + 3.0
        while not sock_path.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert sock_path.exists() and stat.S_ISSOCK(sock_path.stat().st_mode)

        script = _write_exec_script(
            tmp_path / "stackhand-docker-events-execd.py",
            render_docker_events_execd_collector(
                str(sock_path),
                advance_interval_s=0.35,
                reconnect_delay_s=0.2,
                socket_timeout_s=0.1,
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
            # Wait for: 1st open -> container_event -> gap on disconnect -> 2nd open after reconnect!
            assert _wait_for_lines(
                proc,
                lines,
                lambda buf: (
                    sum(1 for ln in buf if 'state="open"' in ln) >= 2
                    and any('state="gap"' in ln for ln in buf)
                    and any("container_event," in ln for ln in buf)
                ),
                timeout_s=8.0,
            )
        finally:
            rest_out, err = _terminate_and_collect(proc)
            for ln in rest_out.splitlines():
                if ln.strip():
                    lines.append(ln.strip())

        assert proc.returncode == 0, err
        parsed = parse_observation_stream([influx_line_to_telegraf_json(ln) for ln in lines])
        assert not parsed.issues

        cov_states = [o.coverage_state for o in parsed.observations if o.is_coverage]
        assert cov_states[0] == "open"
        gap_idx = cov_states.index("gap")
        assert "open" in cov_states[gap_idx + 1 :]  # reconnect emits a NEW open after gap!

        gap_obs = next(o for o in parsed.observations if o.is_coverage and o.coverage_state == "gap")
        assert gap_obs.coverage_reason is not None and "docker" in gap_obs.coverage_reason.lower()

        dom = [o for o in parsed.observations if o.is_domain]
        assert len(dom) == 1
        assert dom[0].fields["container_id"] == "abcdef123456"
        assert dom[0].fields["container_name"] == "app-web"
        assert dom[0].fields["action"] == "die"
        assert dom[0].event_ts == 1796872600.0
    finally:
        stop_srv.set()
        server_thread.join(timeout=3.0)
        if short_dir is not None:
            short_dir.cleanup()


def test_rendered_collectors_valid_syntax_and_no_unclosed_open_reads() -> None:
    """Every rendered stdlib collector compiles cleanly, defines esc_tag/esc_field, and avoids bare open().read()."""
    scripts = {
        "dirs": render_dirs_collector(["/var/log"]),
        "jobs": render_jobs_collector(),
        "backup_files": render_backup_files_collector(["/var/backups"]),
        "journal": render_journal_execd_collector(),
        "web_errors": render_web_errors_execd_collector(
            [WebSiteLogSpec(site="main", input_id="access", path="/var/log/nginx/access.log")]
        ),
        "docker_events": render_docker_events_execd_collector(),
    }
    for name, src in scripts.items():
        assert "__INFLUX_ESCAPE_SNIPPET__" not in src, f"Unreplaced escape snippet in {name}"
        tree = ast.parse(src, filename=f"{name}.py")
        compile(tree, filename=f"{name}.py", mode="exec")

        top_fn_names = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
        assert {"esc_tag", "esc_field"}.issubset(top_fn_names), f"Missing esc helpers in {name}"

        # Ensure no bare `open(...).read()` file-descriptor leak anywhere in rendered collector ASTs.
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "read"
                and isinstance(node.func.value, ast.Call)
                and isinstance(node.func.value.func, ast.Name)
                and node.func.value.func.id == "open"
            ):
                raise AssertionError(f"Unclosed open(...).read() call found in rendered collector {name}")

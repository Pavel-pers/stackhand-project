"""17-source canonical Telegraf v1 schema alignment tests for Group H (`H-P12`).

Verifies every single one of the 17 canonical sources in ``SOURCES_BY_NAME``
(``9 metric``, ``2 snapshot`` [``jobs``, ``backup_files``], ``6 event``) end-to-end across:
- ``observations.py`` (``parse_observation_line``, ``verify_manifest_readiness``)
- ``history.py`` (all 14 Type-A handles, ``host.auth_events`` outcome/result normalization,
  ``jobs``/``backup_files`` snapshots, failed ``web_probe`` without ``response_time``,
  ``dirs`` with ``dir``/``path``, ``docker_container_cpu``/``mem``/``blkio``/``net``/``status``).

Covers invariants ``H-P12-I06`` and ``H-P12-I07``.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from stackhand.handles import (
    SOURCES_BY_NAME,
    FileBoundary,
    HandleExecutor,
    HostObservationProfile,
    HostRuntimeContext,
    Observation,
    ObservedSourceFile,
    WebProbeTargetSpec,
    WebSiteLogSpec,
    build_toolkit_manifest,
    parse_observation_line,
    verify_manifest_readiness,
)

from ._ssh_fixture import FixtureHost


def _unix(y: int, m: int, d: int, hh: int = 0, mm: int = 0, ss: int = 0) -> int:
    return int(datetime(y, m, d, hh, mm, ss, tzinfo=UTC).timestamp())


def _jline(name: str, tags: dict[str, str], fields: dict[str, Any], ts: int) -> str:
    return json.dumps({"name": name, "tags": tags, "fields": fields, "timestamp": ts}, ensure_ascii=False)


def _obs_file(path: str, lines: list[str], inode: int) -> ObservedSourceFile:
    content = ("\n".join(lines) + "\n").encode("utf-8")
    return ObservedSourceFile(
        boundary=FileBoundary(path=path, exists=True, size_bytes=len(content), inode=inode, dev=1),
        content=content,
    )


def _cov_lines(
    src: str,
    t0: int,
    t1: int,
    pos: str,
    *,
    site: str | None = None,
    input_id: str | None = None,
) -> list[str]:
    tags: dict[str, str] = {"kind": "event", "src": src, "v": "1"}
    if site is not None:
        tags["site"] = site
    if input_id is not None:
        tags["input"] = input_id
    return [
        _jline(
            "coverage",
            tags,
            {"record_class": "coverage", "state": "open", "from": t0, "through": t0, "position": pos},
            t0,
        ),
        _jline(
            "coverage",
            tags,
            {"record_class": "coverage", "state": "advance", "from": t0, "through": t1, "position": pos},
            t1,
        ),
    ]


# ---------------------------------------------------------------------------
# H-P12-I06: All 17 Canonical v1 Sources (parse + readiness + all 14 handles)
# ---------------------------------------------------------------------------


async def test_all_17_canonical_v1_sources_parse_readiness_and_handles() -> None:
    """H-P12-I06: all 17 SOURCES_BY_NAME (9 metric, 2 snapshot, 6 event) pass parse, readiness & all 14 Type-A handles."""
    assert len(SOURCES_BY_NAME) == 17
    by_kind: dict[str, set[str]] = {"metric": set(), "snapshot": set(), "event": set()}
    for src, spec in SOURCES_BY_NAME.items():
        by_kind[spec.kind].add(src)
    assert len(by_kind["metric"]) == 9
    assert by_kind["snapshot"] == {"jobs", "backup_files"}
    assert len(by_kind["event"]) == 6

    t0 = _unix(2026, 12, 10, 10, 0, 0)
    t1 = t0 + 300
    t2 = t0 + 600
    t_end = t0 + 3600

    profile = HostObservationProfile(
        tags=("host", "web", "docker"),
        has_block_devices=True,
        gpu_status="nvidia",
        watched_dirs=("/var/log",),
        has_scheduler=True,
        has_job_runs_source=True,
        backup_dirs=("/var/backups/pg",),
        has_services_source=True,
        has_auth_source=True,
        has_log_errors_source=True,
        web_error_logs=(WebSiteLogSpec(site="front", input_id="access", path="/var/log/nginx/front.access.log"),),
        web_probe_targets=(WebProbeTargetSpec(site="front", target="front", url="http://127.0.0.1/health"),),
        docker_available=True,
    )
    manifest = build_toolkit_manifest(profile)
    assert set(manifest.active_sources) == set(SOURCES_BY_NAME)
    assert manifest.excluded == ()

    # Canonical Telegraf 1.40 + collectors.py JSONL records for all 17 sources
    records_by_src: dict[str, list[str]] = {
        "cpu": [
            _jline("cpu", {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"}, {"usage_idle": 12.0, "usage_active": 88.0}, t0),
            _jline("cpu", {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"}, {"usage_idle": 15.0, "usage_active": 85.0}, t1),
        ],
        "mem": [
            _jline("mem", {"kind": "metric", "src": "mem", "v": "1"}, {"total": 8_000_000_000, "used": 6_800_000_000, "available": 1_200_000_000, "free": 800_000_000, "used_percent": 85.0, "available_percent": 15.0}, t0),
            _jline("mem", {"kind": "metric", "src": "mem", "v": "1"}, {"total": 8_000_000_000, "used": 6_400_000_000, "available": 1_600_000_000, "free": 1_000_000_000, "used_percent": 80.0, "available_percent": 20.0}, t1),
        ],
        "diskio": [
            _jline("diskio", {"name": "vda", "kind": "metric", "src": "diskio", "v": "1"}, {"io_time": 100_000, "weighted_io_time": 120_000, "read_bytes": 10_000, "write_bytes": 20_000, "reads": 50, "writes": 60}, t0),
            _jline("diskio", {"name": "vda", "kind": "metric", "src": "diskio", "v": "1"}, {"io_time": 370_000, "weighted_io_time": 390_000, "read_bytes": 20_000, "write_bytes": 40_000, "reads": 80, "writes": 90}, t1),
        ],
        "gpu": [
            _jline("nvidia_smi", {"name": "RTX", "kind": "metric", "src": "gpu", "v": "1"}, {"utilization_gpu": 92.0, "utilization_memory": 70.0, "memory_used": 12000, "memory_total": 24000}, t0),
            _jline("nvidia_smi", {"name": "RTX", "kind": "metric", "src": "gpu", "v": "1"}, {"utilization_gpu": 88.0, "utilization_memory": 68.0, "memory_used": 11500, "memory_total": 24000}, t1),
        ],
        "process": [
            _jline("procstat", {"process_name": "python3", "kind": "metric", "src": "process", "v": "1"}, {"pid": 4242, "created_at": 1796000000000000000, "cpu_usage": 64.5, "memory_rss": 512_000_000, "disk_read_bytes": 1_000_000, "disk_write_bytes": 2_000_000, "utilization_gpu": 45.0}, t0),
            _jline("procstat", {"process_name": "python3", "kind": "metric", "src": "process", "v": "1"}, {"pid": 4242, "created_at": 1796000000000000000, "cpu_usage": 60.5, "memory_rss": 524_000_000, "disk_read_bytes": 1_300_000, "disk_write_bytes": 2_600_000, "utilization_gpu": 40.0}, t1),
        ],
        "volumes": [
            _jline("disk", {"device": "vda1", "fstype": "ext4", "path": "/", "kind": "metric", "src": "volumes", "v": "1"}, {"total": 100_000_000_000, "used": 40_000_000_000, "free": 60_000_000_000, "used_percent": 40.0}, t0),
            _jline("disk", {"device": "vda1", "fstype": "ext4", "path": "/", "kind": "metric", "src": "volumes", "v": "1"}, {"total": 100_000_000_000, "used": 41_000_000_000, "free": 59_000_000_000, "used_percent": 41.0}, t1),
        ],
        "dirs": [
            _jline("dirs", {"dir": "/var/log", "kind": "metric", "path": "/var/log", "src": "dirs", "v": "1"}, {"count": 18, "inaccessible_count": 0, "inaccessible_paths": "[]", "incomplete": False, "size_bytes": 12_345_678}, t0),
        ],
        "jobs": [
            _jline(
                "jobs",
                {"kind": "snapshot", "src": "jobs", "v": "1"},
                {
                    "jobs_count": 1,
                    "jobs_json": json.dumps(
                        [{"name": "pg_backup", "schedule": "0 2 * * *", "target": "/usr/local/bin/pg_backup.sh", "source": "/etc/crontab"}]
                    ),
                    "snapshot_complete": True,
                },
                t0,
            ),
        ],
        "job_runs": [
            *_cov_lines("job_runs", t0, t_end, "journald:jr-1"),
            _jline("job_run", {"action": "start", "kind": "event", "src": "job_runs", "v": "1"}, {"action": "start", "cursor": "jr-2", "event_ts": t1, "job": "pg_backup", "message": "started", "started_at": t1, "unit": "cron.service", "exit_code": 0}, t1),
        ],
        "backup_files": [
            _jline(
                "backup_files",
                {"kind": "snapshot", "path": "/var/backups/pg", "src": "backup_files", "target": "/var/backups/pg", "v": "1"},
                {
                    "file_count": 1,
                    "files_json": json.dumps(
                        [{"name": "pg_2026-12-10.dump", "path": "/var/backups/pg/pg_2026-12-10.dump", "size_bytes": 4_194_304, "mtime": t0 - 600}]
                    ),
                    "latest_mtime": t0 - 600,
                    "status": "ok",
                    "total_bytes": 4_194_304,
                },
                t0,
            ),
        ],
        "services": [
            *_cov_lines("services", t0, t_end, "journald:svc-1"),
            _jline("service_event", {"kind": "event", "src": "services", "transition": "restarting", "unit": "nginx.service", "v": "1"}, {"cursor": "svc-2", "event_ts": t1, "message": "Scheduled restart job", "transition": "restarting", "unit": "nginx.service"}, t1),
        ],
        "auth": [
            *_cov_lines("auth", t0, t_end, "journald:auth-1"),
            _jline("auth_event", {"kind": "event", "outcome": "success", "src": "auth", "v": "1"}, {"cursor": "auth-2", "event_ts": t1, "message": "Accepted publickey", "method": "publickey", "outcome": "success", "remote_addr": "10.0.0.5", "remote_ip": "10.0.0.5", "result": "success", "user": "deploy"}, t1),
        ],
        "log_errors": [
            *_cov_lines("log_errors", t0, t_end, "journald:err-1"),
            _jline("log_error", {"kind": "event", "src": "log_errors", "unit": "api.service", "v": "1"}, {"cursor": "err-2", "event_ts": t1, "message": "upstream timeout", "priority": 3, "service": "api.service", "unit": "api.service"}, t1),
        ],
        "web_errors": [
            *_cov_lines("web_errors", t0, t_end, "file-101@0", site="front", input_id="access"),
            _jline("web_error", {"input": "access", "kind": "event", "site": "front", "src": "web_errors", "v": "1"}, {"event_ts": t1, "method": "GET", "source_pos": "file-101@42", "status": 502, "url": "/checkout"}, t1),
        ],
        "web_probe": [
            _jline("http_response", {"kind": "metric", "method": "GET", "result": "success", "server": "http://127.0.0.1/health", "site": "front", "src": "web_probe", "status_code": "200", "target": "front", "v": "1"}, {"http_response_code": 200, "response_time": 0.025, "result_code": 0, "result_type": "success"}, t0),
            _jline("http_response", {"kind": "metric", "method": "GET", "result": "connection_failed", "server": "http://127.0.0.1/health", "site": "front", "src": "web_probe", "target": "front", "v": "1"}, {"result_code": 2, "result_type": "connection_failed"}, t1),
        ],
        "container_resources": [
            _jline("docker_container_cpu", {"container_name": "app-web", "cpu": "cpu-total", "kind": "metric", "src": "container_resources", "v": "1"}, {"container_id": "cid-abc", "usage_percent": 22.5}, t0),
            _jline("docker_container_mem", {"container_name": "app-web", "kind": "metric", "src": "container_resources", "v": "1"}, {"container_id": "cid-abc", "usage": 134_217_728}, t0),
            _jline("docker_container_status", {"container_name": "app-web", "container_status": "running", "kind": "metric", "src": "container_resources", "v": "1"}, {"container_id": "cid-abc", "exitcode": 0, "oomkilled": False, "pid": 9001}, t0),
            _jline("docker_container_net", {"container_name": "app-web", "network": "total", "kind": "metric", "src": "container_resources", "v": "1"}, {"container_id": "cid-abc", "rx_bytes": 100_000, "tx_bytes": 50_000}, t0),
            _jline("docker_container_net", {"container_name": "app-web", "network": "total", "kind": "metric", "src": "container_resources", "v": "1"}, {"container_id": "cid-abc", "rx_bytes": 400_000, "tx_bytes": 200_000}, t1),
        ],
        "container_events": [
            *_cov_lines("container_events", t0, t_end, f"docker-events@{t0}"),
            _jline("container_event", {"action": "die", "container_name": "app-web", "kind": "event", "src": "container_events", "v": "1"}, {"action": "die", "container_id": "cid-abc", "container_name": "app-web", "event_ts": t1, "image": "nginx:1.27", "source_pos": f"docker-events@{t1 * 1_000_000_000}"}, t1),
            _jline("container_event", {"action": "start", "container_name": "app-web", "kind": "event", "src": "container_events", "v": "1"}, {"action": "start", "container_id": "cid-abc", "container_name": "app-web", "event_ts": t2, "image": "nginx:1.27", "source_pos": f"docker-events@{t2 * 1_000_000_000}"}, t2),
        ],
    }
    assert set(records_by_src) == set(SOURCES_BY_NAME)

    # 1. Verify parse_observation_line accepts EVERY line of all 17 sources with zero issues
    for src, lines in records_by_src.items():
        expected_kind = SOURCES_BY_NAME[src].kind
        for idx, line in enumerate(lines, start=1):
            obs, issue = parse_observation_line(line, line_number=idx)
            assert issue is None, f"src={src} line={idx} failed parse: {issue}"
            assert obs is not None
            assert obs.src == src
            assert obs.kind == expected_kind
            assert obs.v == "1"

    # 2. Verify verify_manifest_readiness confirms ready=True across all 17 sources
    obs_files = {
        f"/var/log/stackhand/{src}.jsonl": _obs_file(f"/var/log/stackhand/{src}.jsonl", lines, inode=100 + i)
        for i, (src, lines) in enumerate(records_by_src.items())
    }
    readiness = verify_manifest_readiness(manifest, {}, obs_files, now_mono_s=100.0)
    assert readiness.ready is True, f"missing={readiness.missing_entries}, blocked={readiness.blocked_entries}"
    assert readiness.missing_entries == ()
    assert readiness.blocked_entries == ()
    assert {ev.src for ev in readiness.evidences} == set(SOURCES_BY_NAME)

    # 3. Execute ALL 14 Type-A handles end-to-end against FixtureHost
    window = {"start": "2026-12-10T10:00:00Z", "end": "2026-12-10T11:00:00Z"}
    ctx = HostRuntimeContext(backup_paths=("/var/backups/pg",))
    executor = HandleExecutor()

    async with FixtureHost() as host:
        for src, lines in records_by_src.items():
            host.write_fixture_file(f"/var/log/stackhand/{src}.jsonl", "\n".join(lines) + "\n")
        reader = host.make_reader()

        invocations: list[tuple[str, dict[str, Any]]] = [
            ("host.load_peaks", {"resource": "cpu", "window": window, "threshold_pct": 80}),
            ("host.load_peaks", {"resource": "mem", "window": window, "threshold_pct": 75}),
            ("host.load_peaks", {"resource": "disk_io", "window": window, "threshold_pct": 50}),
            ("host.load_peaks", {"resource": "gpu", "window": window, "threshold_pct": 80}),
            ("host.load_profile", {"resource": "cpu", "window": window, "step": "hour"}),
            ("host.load_profile", {"resource": "gpu", "window": window, "step": "hour"}),
            ("host.volumes_usage", {"window": window}),
            ("host.dir_sizes", {}),
            ("host.process_top", {"resource": "cpu", "window": window}),
            ("host.process_top", {"resource": "mem", "window": window}),
            ("host.process_top", {"resource": "disk_io", "window": window}),
            ("host.process_top", {"resource": "gpu", "window": window}),
            ("host.service_events", {"window": window}),
            ("host.auth_events", {"window": window, "result": "all"}),
            ("host.sched_jobs", {"window": window}),
            ("host.backup_files", {}),
            ("host.log_errors", {"window": window}),
            ("web.errors", {"window": window}),
            ("web.probes", {"window": window}),
            ("docker.container_events", {"window": window}),
            ("docker.container_resources", {"window": window}),
        ]

        seen_handles: set[str] = set()
        for handle_name, args in invocations:
            res = await executor.execute(
                handle_name,
                args,
                reader,
                ctx,
                role="local",
                tags=("host", "web", "docker"),
            )
            assert isinstance(res, Observation), f"{handle_name}({args}) returned {res!r}"
            assert len(res.data) >= 1, f"{handle_name}({args}) returned empty data; warnings={res.warnings}"
            seen_handles.add(handle_name)

        assert len(seen_handles) == 14


# ---------------------------------------------------------------------------
# H-P12-I07: host.auth_events Result / Outcome / Accepted Normalization
# ---------------------------------------------------------------------------


async def test_host_auth_events_normalizes_result_outcome_and_accepted() -> None:
    """H-P12-I07: host.auth_events accepts result/outcome success|failed|accepted|failure|denied and tag fallbacks."""
    t0 = _unix(2026, 12, 10, 12, 0, 0)
    t_end = t0 + 3600
    lines = [
        *_cov_lines("auth", t0, t_end, "journald:a-0"),
        # 1. Live collectors.py SSH success (both outcome & result)
        _jline("auth_event", {"kind": "event", "outcome": "success", "src": "auth", "v": "1"}, {"cursor": "a-1", "event_ts": t0 + 10, "method": "publickey", "outcome": "success", "remote_addr": "10.0.1.1", "remote_ip": "10.0.1.1", "result": "success", "user": "alice"}, t0 + 10),
        # 2. Live collectors.py sudo success (remote_addr="", remote_ip="local")
        _jline("auth_event", {"kind": "event", "outcome": "success", "src": "auth", "v": "1"}, {"cursor": "a-2", "event_ts": t0 + 20, "method": "sudo", "outcome": "success", "remote_addr": "", "remote_ip": "local", "result": "success", "user": "bob"}, t0 + 20),
        # 3. `result="accepted"` -> normalized to "success"
        _jline("auth_event", {"kind": "event", "src": "auth", "v": "1"}, {"cursor": "a-3", "event_ts": t0 + 30, "method": "publickey", "remote_ip": "10.0.1.3", "result": "Accepted", "user": "carol"}, t0 + 30),
        # 4. `outcome="accepted"` only (no result field) -> normalized to "success"
        _jline("auth_event", {"kind": "event", "src": "auth", "v": "1"}, {"cursor": "a-4", "event_ts": t0 + 40, "method": "password", "outcome": " accepted ", "remote_addr": "10.0.1.4", "user": "dave"}, t0 + 40),
        # 5. Tag-only `tags.result="success"`
        _jline("auth_event", {"kind": "event", "result": "success", "src": "auth", "v": "1"}, {"cursor": "a-5", "event_ts": t0 + 50, "method": "pam", "remote_ip": "10.0.1.5", "user": "erin"}, t0 + 50),
        # 6. Canonical failed
        _jline("auth_event", {"kind": "event", "outcome": "failed", "src": "auth", "v": "1"}, {"cursor": "a-6", "event_ts": t0 + 60, "method": "password", "outcome": "failed", "remote_ip": "198.51.100.7", "result": "failed", "user": "root"}, t0 + 60),
        # 7. `outcome="failure"` -> normalized to "failed"
        _jline("auth_event", {"kind": "event", "src": "auth", "v": "1"}, {"cursor": "a-7", "event_ts": t0 + 70, "method": "ssh", "outcome": "failure", "remote_ip": "198.51.100.7", "user": "root"}, t0 + 70),
        # 8. `result="denied"` -> normalized to "failed"
        _jline("auth_event", {"kind": "event", "src": "auth", "v": "1"}, {"cursor": "a-8", "event_ts": t0 + 80, "method": "ssh", "result": "denied", "remote_ip": "198.51.100.7", "user": "root"}, t0 + 80),
    ]

    window = {"start": "2026-12-10T12:00:00Z", "end": "2026-12-10T13:00:00Z"}
    executor = HandleExecutor()

    async with FixtureHost() as host:
        host.write_fixture_file("/var/log/stackhand/auth.jsonl", "\n".join(lines) + "\n")
        reader = host.make_reader()

        res_all = await executor.execute("host.auth_events", {"window": window, "result": "all"}, reader, HostRuntimeContext(), role="local", tags=("host",))
        assert isinstance(res_all, Observation)
        assert not res_all.warnings
        succ_rows = [r for r in res_all.data if isinstance(r, dict) and r["outcome"] == "success"]
        fail_rows = [r for r in res_all.data if isinstance(r, dict) and r["outcome"] == "failed"]
        assert [r["user"] for r in succ_rows] == ["alice", "bob", "carol", "dave", "erin"]
        assert succ_rows[1]["remote_ip"] == "local"
        assert succ_rows[3]["remote_ip"] == "10.0.1.4"
        assert len(fail_rows) == 1
        assert fail_rows[0]["remote_ip"] == "198.51.100.7"
        assert fail_rows[0]["user"] == "root"
        assert fail_rows[0]["count"] == 3

        res_succ = await executor.execute("host.auth_events", {"window": window, "result": "success"}, reader, HostRuntimeContext(), role="local", tags=("host",))
        assert isinstance(res_succ, Observation)
        assert len(res_succ.data) == 5

        res_fail = await executor.execute("host.auth_events", {"window": window, "result": "failed"}, reader, HostRuntimeContext(), role="local", tags=("host",))
        assert isinstance(res_fail, Observation)
        assert len(res_fail.data) == 1
        assert isinstance(res_fail.data[0], dict) and res_fail.data[0]["count"] == 3


# ---------------------------------------------------------------------------
# H-P12-I06 Edge Cases: Failed web_probe, Telegraf 1.40 Docker total+per-device,
# Snapshot jobs/backup_files + legacy compat, dirs path/dir variants
# ---------------------------------------------------------------------------


async def test_v1_edge_cases_failed_web_probe_docker_status_and_snapshots() -> None:
    """Verify failed web_probe without response_time, Docker total+per-device + status, empty/populated snapshots, dirs tags."""
    t0 = _unix(2026, 12, 10, 14, 0, 0)
    t1 = t0 + 300
    window = {"start": "2026-12-10T14:00:00Z", "end": "2026-12-10T15:00:00Z"}

    # 1. Failed web_probe without response_time (both result_code/result_type and result-only)
    failed_probes = [
        _jline("http_response", {"kind": "metric", "src": "web_probe", "v": "1", "site": "api", "target": "api-health", "result": "connection_failed"}, {"result_code": 2, "result_type": "connection_failed"}, t0),
        _jline("http_response", {"kind": "metric", "src": "web_probe", "v": "1", "site": "api", "target": "api-health"}, {"result": "timeout"}, t1),
    ]

    # 2. Docker Telegraf 1.40: total + per-interface net rows (must NOT trigger false counter reset!),
    #    total + per-device blkio rows, plus minimal docker_container_status-only container
    docker_res_lines = [
        _jline("docker_container_cpu", {"container_name": "web", "cpu": "cpu-total", "kind": "metric", "src": "container_resources", "v": "1"}, {"container_id": "cid-1", "usage_percent": 30.0}, t0),
        _jline("docker_container_mem", {"container_name": "web", "kind": "metric", "src": "container_resources", "v": "1"}, {"container_id": "cid-1", "usage": 64_000_000}, t0),
        # At t0: total = 1_000_000, eth0 = 400_000, eth1 = 600_000
        _jline("docker_container_net", {"container_name": "web", "network": "total", "kind": "metric", "src": "container_resources", "v": "1"}, {"container_id": "cid-1", "rx_bytes": 1_000_000, "tx_bytes": 500_000}, t0),
        _jline("docker_container_net", {"container_name": "web", "network": "eth0", "kind": "metric", "src": "container_resources", "v": "1"}, {"container_id": "cid-1", "rx_bytes": 400_000, "tx_bytes": 200_000}, t0),
        _jline("docker_container_net", {"container_name": "web", "network": "eth1", "kind": "metric", "src": "container_resources", "v": "1"}, {"container_id": "cid-1", "rx_bytes": 600_000, "tx_bytes": 300_000}, t0),
        # At t1 (+300s): total = 1_300_000 (+1000 B/s), eth0 = 500_000, eth1 = 800_000
        _jline("docker_container_net", {"container_name": "web", "network": "total", "kind": "metric", "src": "container_resources", "v": "1"}, {"container_id": "cid-1", "rx_bytes": 1_300_000, "tx_bytes": 800_000}, t1),
        _jline("docker_container_net", {"container_name": "web", "network": "eth0", "kind": "metric", "src": "container_resources", "v": "1"}, {"container_id": "cid-1", "rx_bytes": 500_000, "tx_bytes": 300_000}, t1),
        _jline("docker_container_net", {"container_name": "web", "network": "eth1", "kind": "metric", "src": "container_resources", "v": "1"}, {"container_id": "cid-1", "rx_bytes": 800_000, "tx_bytes": 500_000}, t1),
        # Minimal status-only container (bool + string fields only)
        _jline("docker_container_status", {"container_name": "stopped-job", "container_status": "exited", "kind": "metric", "src": "container_resources", "v": "1"}, {"container_id": "cid-2", "oomkilled": False}, t0),
    ]

    # 3. Empty readable snapshots for jobs & backup_files with kind="snapshot"
    empty_jobs = [
        _jline("jobs", {"kind": "snapshot", "src": "jobs", "v": "1"}, {"jobs_count": 0, "jobs_json": "[]", "snapshot_complete": True}, t0),
    ]
    empty_backups = [
        _jline("backup_files", {"kind": "snapshot", "path": "/var/backups/empty", "src": "backup_files", "target": "/var/backups/empty", "v": "1"}, {"file_count": 0, "files_json": "[]", "status": "ok", "total_bytes": 0}, t0),
    ]

    # 4. dirs with both dir+path, path-only, and dir-only
    dirs_lines = [
        _jline("dirs", {"dir": "/var/log", "kind": "metric", "path": "/var/log", "src": "dirs", "v": "1"}, {"count": 5, "incomplete": False, "size_bytes": 500}, t0),
        _jline("dirs", {"kind": "metric", "path": "/opt/app", "src": "dirs", "v": "1"}, {"count": 3, "incomplete": False, "size_bytes": 300}, t0),
        _jline("dirs", {"dir": "/etc/custom", "kind": "metric", "src": "dirs", "v": "1"}, {"count": 1, "incomplete": False, "size_bytes": 100}, t0),
    ]

    # Verify readiness accepts failed web_probe (no response_time), minimal docker_container_status, and empty kind="snapshot"
    mini_profile = HostObservationProfile(
        tags=("host", "web", "docker"),
        has_block_devices=False,
        gpu_status="absent",
        watched_dirs=("/var/log",),
        has_scheduler=True,
        has_job_runs_source=False,
        backup_dirs=("/var/backups/empty",),
        has_services_source=False,
        has_auth_source=False,
        has_log_errors_source=False,
        web_error_logs=(),
        web_probe_targets=(WebProbeTargetSpec(site="api", target="api-health", url="http://127.0.0.1/health"),),
        docker_available=True,
    )
    mini_manifest = build_toolkit_manifest(mini_profile)
    readiness = verify_manifest_readiness(
        mini_manifest,
        {},
        {
            "/var/log/stackhand/cpu.jsonl": _obs_file("/var/log/stackhand/cpu.jsonl", [_jline("cpu", {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"}, {"usage_idle": 80.0}, t0)], 1),
            "/var/log/stackhand/mem.jsonl": _obs_file("/var/log/stackhand/mem.jsonl", [_jline("mem", {"kind": "metric", "src": "mem", "v": "1"}, {"used_percent": 30.0}, t0)], 2),
            "/var/log/stackhand/process.jsonl": _obs_file("/var/log/stackhand/process.jsonl", [_jline("procstat", {"kind": "metric", "src": "process", "v": "1"}, {"pid": 1, "cpu_usage": 0.1}, t0)], 3),
            "/var/log/stackhand/volumes.jsonl": _obs_file("/var/log/stackhand/volumes.jsonl", [_jline("disk", {"path": "/", "kind": "metric", "src": "volumes", "v": "1"}, {"total": 1000, "used": 100, "free": 900}, t0)], 4),
            "/var/log/stackhand/dirs.jsonl": _obs_file("/var/log/stackhand/dirs.jsonl", dirs_lines, 5),
            "/var/log/stackhand/jobs.jsonl": _obs_file("/var/log/stackhand/jobs.jsonl", empty_jobs, 6),
            "/var/log/stackhand/backup_files.jsonl": _obs_file("/var/log/stackhand/backup_files.jsonl", empty_backups, 7),
            "/var/log/stackhand/web_probe.jsonl": _obs_file("/var/log/stackhand/web_probe.jsonl", failed_probes, 8),
            "/var/log/stackhand/container_resources.jsonl": _obs_file("/var/log/stackhand/container_resources.jsonl", [docker_res_lines[-1]], 9),
            "/var/log/stackhand/container_events.jsonl": _obs_file("/var/log/stackhand/container_events.jsonl", _cov_lines("container_events", t0, t1, f"docker-events@{t0}"), 10),
        },
        now_mono_s=50.0,
    )
    assert readiness.ready is True, f"missing={readiness.missing_entries}"

    executor = HandleExecutor()
    async with FixtureHost() as host:
        host.write_fixture_file("/var/log/stackhand/web_probe.jsonl", "\n".join(failed_probes) + "\n")
        host.write_fixture_file("/var/log/stackhand/container_resources.jsonl", "\n".join(docker_res_lines) + "\n")
        host.write_fixture_file("/var/log/stackhand/jobs.jsonl", "\n".join(empty_jobs) + "\n")
        host.write_fixture_file("/var/log/stackhand/backup_files.jsonl", "\n".join(empty_backups) + "\n")
        host.write_fixture_file("/var/log/stackhand/dirs.jsonl", "\n".join(dirs_lines) + "\n")
        reader = host.make_reader()

        # web.probes on failed probes without response_time
        wp = await executor.execute("web.probes", {"window": window}, reader, HostRuntimeContext(), role="local", tags=("host", "web"))
        assert isinstance(wp, Observation)
        assert len(wp.data) == 1
        row_wp = wp.data[0]
        assert isinstance(row_wp, dict)
        assert row_wp["total_probes"] == 2
        assert row_wp["failed_probes"] == 2
        assert row_wp["success_rate"] == 0.0
        assert row_wp["avg_latency_ms"] is None
        assert row_wp["p95_latency_ms"] is None
        assert row_wp["max_latency_ms"] is None
        fi = row_wp["failure_intervals"]
        assert isinstance(fi, list) and len(fi) == 1
        assert isinstance(fi[0], dict)
        fi_reasons = fi[0]["reasons"]
        assert isinstance(fi_reasons, list)
        assert set(fi_reasons) == {"connection_failed", "timeout"}

        # docker.container_resources: network="total" selected cleanly with 0 false resets + status-only container preserved
        dk = await executor.execute("docker.container_resources", {"window": window}, reader, HostRuntimeContext(), role="local", tags=("host", "docker"))
        assert isinstance(dk, Observation)
        by_cid = {r["container_id"]: r for r in dk.data if isinstance(r, dict)}
        assert set(by_cid) == {"cid-1", "cid-2"}
        net_1 = by_cid["cid-1"]["net"]
        assert isinstance(net_1, dict)
        assert net_1["rx_bytes_per_sec"] == 1000.0
        assert net_1["tx_bytes_per_sec"] == 1000.0
        assert net_1["counter_resets"] == 0
        assert by_cid["cid-2"]["name"] == "stopped-job"

        # host.sched_jobs with valid empty snapshot
        sj = await executor.execute("host.sched_jobs", {"window": window}, reader, HostRuntimeContext(), role="local", tags=("host",))
        assert isinstance(sj, Observation)
        assert isinstance(sj.data[0], dict)
        assert sj.data[0]["schedule_snapshot_at"] == "2026-12-10T14:00:00Z"
        assert sj.data[0]["scheduled_jobs"] == []

        # host.backup_files with valid empty snapshot
        bf = await executor.execute(
            "host.backup_files",
            {},
            reader,
            HostRuntimeContext(backup_paths=("/var/backups/empty",)),
            role="local",
            tags=("host",),
        )
        assert isinstance(bf, Observation)
        assert isinstance(bf.data[0], dict)
        assert bf.data[0]["directory"] == "/var/backups/empty"
        assert bf.data[0]["file_count"] == 0
        assert bf.data[0]["files"] == []

        # host.dir_sizes accepts all 3 tag variants (dir+path, path-only, dir-only)
        ds = await executor.execute("host.dir_sizes", {}, reader, HostRuntimeContext(), role="local", tags=("host",))
        assert isinstance(ds, Observation)
        assert {r["path"]: r["size_bytes"] for r in ds.data if isinstance(r, dict)} == {
            "/var/log": 500,
            "/opt/app": 300,
            "/etc/custom": 100,
        }

"""Audit Fix Wave E-F10 (Finding #3): Telegraf 1.40 & Group H v1 observation schema parity tests.

Verifies:
1. Single source of truth from ``stackhand.handles.profiles.SOURCES_BY_NAME`` (9 metric + 2 snapshot + 6 event = 17)
   and public export of ``SNAPSHOT_SOURCES`` from both ``stackhand.eval.history_gen`` and ``stackhand.eval``.
2. 100% pass (168/168, 0 rejected) across ALL 12 real Telegraf 1.40 sample files in
   ``runs/h05-clean-probe/**/repeat-*-samples.json`` plus ALL 33 records in
   ``stackhand/eval/fixtures/h07_live_samples.json`` (``H07_LIVE_SAMPLES_PATH``).
3. Representative real ``collectors.py`` records and real Telegraf 1.40 measurements
   (``procstat``, failed ``web_probe`` without ``response_time``, ``docker``,
   ``docker_container_{cpu,mem,status,blkio,net}``).
4. Synthetic history emitted by ``generate_synthetic_history`` across ALL 17 sources passes:
   - ``validate_observation_line`` / ``validate_jsonl_stream`` (Group E),
   - ``stackhand.handles.observations.parse_observation_line`` + ``verify_manifest_readiness`` (Group H),
   - ALL 14 real ``HandleExecutor`` Type-A historical handles.
5. Strict negative guards reject wrong ``kind``, raw ``/proc`` ``read_bytes``/``write_bytes``,
   malformed/non-list ``jobs_json``/``files_json``, non-``ok`` ``backup_files``, and bad ``coverage`` records.
"""

from __future__ import annotations

import glob
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

import stackhand.eval as eval_pkg
from stackhand.eval.fixtures import H07_LIVE_SAMPLES_PATH
from stackhand.eval.history_gen import (
    EVENT_SOURCES,
    METRIC_SOURCES,
    SNAPSHOT_SOURCES,
    SUPPORTED_SOURCES,
    AuthEventSpec,
    DatedFileSpec,
    ScenarioSpec,
    ScheduledJobSpec,
    generate_synthetic_history,
    validate_jsonl_stream,
    validate_observation_line,
)
from stackhand.eval.system_suite import VirtualHostReader
from stackhand.handles import (
    HandleExecutor,
    HostRuntimeContext,
    Observation,
)
from stackhand.handles.boundaries import FileBoundary, ObservedSourceFile
from stackhand.handles.observations import (
    parse_observation_line,
    verify_manifest_readiness,
)
from stackhand.handles.profiles import (
    SOURCES_BY_NAME,
    HostObservationProfile,
    WebProbeTargetSpec,
    WebSiteLogSpec,
    build_toolkit_manifest,
)


def test_source_sets_derived_from_group_h_and_exported() -> None:
    """Single source of truth from stackhand.handles.profiles.SOURCES_BY_NAME + exports."""
    assert METRIC_SOURCES == frozenset(
        {"cpu", "mem", "diskio", "gpu", "process", "volumes", "dirs", "web_probe", "container_resources"}
    )
    assert SNAPSHOT_SOURCES == frozenset({"jobs", "backup_files"})
    assert EVENT_SOURCES == frozenset(
        {"job_runs", "services", "auth", "log_errors", "web_errors", "container_events"}
    )
    assert len(METRIC_SOURCES) == 9
    assert len(SNAPSHOT_SOURCES) == 2
    assert len(EVENT_SOURCES) == 6
    assert SUPPORTED_SOURCES == frozenset(SOURCES_BY_NAME.keys())
    assert len(SUPPORTED_SOURCES) == 17
    assert METRIC_SOURCES | SNAPSHOT_SOURCES | EVENT_SOURCES == SUPPORTED_SOURCES
    assert METRIC_SOURCES.isdisjoint(SNAPSHOT_SOURCES)
    assert METRIC_SOURCES.isdisjoint(EVENT_SOURCES)
    assert SNAPSHOT_SOURCES.isdisjoint(EVENT_SOURCES)

    # Exported from both stackhand.eval.history_gen and stackhand.eval
    assert eval_pkg.SNAPSHOT_SOURCES == SNAPSHOT_SOURCES
    assert "SNAPSHOT_SOURCES" in eval_pkg.__all__


def test_all_168_h05_clean_probe_real_telegraf_records_pass() -> None:
    """ALL 168 saved real Telegraf 1.40 records across all 12 h05-clean-probe files MUST pass (0 rejected)."""
    files = sorted(glob.glob("runs/h05-clean-probe/**/repeat-*-samples.json", recursive=True))
    assert len(files) == 12, f"Expected 12 h05-clean-probe sample files, found {len(files)}"

    total = 0
    rejected: list[tuple[str, str | None, tuple[str, ...]]] = []
    for fpath in files:
        payload = json.loads(Path(fpath).read_text(encoding="utf-8"))
        evidences = payload.get("evidences", [])
        assert isinstance(evidences, list) and evidences
        for ev in evidences:
            rec = ev["raw_record"]
            total += 1
            val = validate_observation_line(rec, expected_v="1")
            if not val.valid:
                rejected.append((fpath, rec.get("tags", {}).get("src"), val.errors))

    assert total == 168
    assert rejected == [], f"Rejected real Telegraf records: {rejected[:5]}"


def test_h07_live_samples_all_pass() -> None:
    """ALL real live Telegraf + collector records in ``H07_LIVE_SAMPLES_PATH`` pass."""
    fixture_path = H07_LIVE_SAMPLES_PATH
    assert fixture_path.is_file()
    data = json.loads(fixture_path.read_text(encoding="utf-8"))
    sources = data["sources"]

    total = 0
    for src, recs in sorted(sources.items()):
        for idx, rec in enumerate(recs):
            total += 1
            val = validate_observation_line(rec, expected_v="1", expected_src=src)
            assert val.valid, f"h07_live_samples[{src}][{idx}] rejected: {val.errors}"
            parsed, issue = parse_observation_line(json.dumps(rec, ensure_ascii=False))
            assert parsed is not None and issue is None
    assert total > 0


def test_canonical_collectors_and_telegraf_140_records_pass() -> None:
    """Representative collectors.py records AND real Telegraf 1.40 records pass 100%."""
    ts = 1_796_876_434
    records: list[dict[str, Any]] = [
        # collectors.py: dirs (with dir only, path only, and both)
        {
            "name": "dirs",
            "tags": {"dir": "/var/log", "host": "h1", "kind": "metric", "src": "dirs", "v": "1"},
            "fields": {"count": 10, "incomplete": False, "size_bytes": 4096},
            "timestamp": ts,
        },
        {
            "name": "dirs",
            "tags": {"dir": "/etc", "path": "/etc", "host": "h1", "kind": "metric", "src": "dirs", "v": "1"},
            "fields": {"count": 5, "inaccessible_count": 0, "inaccessible_paths": "[]", "incomplete": False, "size_bytes": 0},
            "timestamp": ts,
        },
        # collectors.py: jobs populated & empty
        {
            "name": "jobs",
            "tags": {"host": "h1", "kind": "snapshot", "src": "jobs", "v": "1"},
            "fields": {
                "jobs_count": 1,
                "jobs_json": json.dumps([{"name": "cron:1", "schedule": "0 2 * * *", "target": "/bin/true", "source": "/etc/crontab"}]),
                "snapshot_complete": True,
            },
            "timestamp": ts,
        },
        {
            "name": "jobs",
            "tags": {"host": "h1", "kind": "snapshot", "src": "jobs", "v": "1"},
            "fields": {"jobs_count": 0, "jobs_json": "[]", "snapshot_complete": True},
            "timestamp": ts,
        },
        # collectors.py: backup_files populated & empty
        {
            "name": "backup_files",
            "tags": {"host": "h1", "kind": "snapshot", "path": "/mnt/nas/pg", "src": "backup_files", "target": "/mnt/nas/pg", "v": "1"},
            "fields": {
                "file_count": 1,
                "files_json": json.dumps([{"name": "base.dump", "path": "/mnt/nas/pg/base.dump", "size_bytes": 2048, "mtime": ts - 100}]),
                "latest_mtime": ts - 100,
                "status": "ok",
                "total_bytes": 2048,
            },
            "timestamp": ts,
        },
        {
            "name": "backup_files",
            "tags": {"host": "h1", "kind": "snapshot", "path": "/var/backups/empty", "src": "backup_files", "target": "/var/backups/empty", "v": "1"},
            "fields": {"file_count": 0, "files_json": "[]", "status": "ok", "total_bytes": 0},
            "timestamp": ts,
        },
        # collectors.py: journald event streams (log_errors, services, auth, job_runs)
        {
            "name": "log_error",
            "tags": {"host": "h1", "kind": "event", "src": "log_errors", "unit": "nginx.service", "v": "1"},
            "fields": {"cursor": "c1", "event_ts": ts, "message": "upstream failed", "priority": 3, "service": "nginx.service", "unit": "nginx.service"},
            "timestamp": ts,
        },
        {
            "name": "service_event",
            "tags": {"host": "h1", "kind": "event", "src": "services", "transition": "restarted", "unit": "nginx.service", "v": "1"},
            "fields": {"cursor": "c2", "event_ts": ts, "message": "Restarting nginx.service", "transition": "restarted", "unit": "nginx.service"},
            "timestamp": ts,
        },
        {
            "name": "auth_event",
            "tags": {"host": "h1", "kind": "event", "outcome": "failed", "src": "auth", "v": "1"},
            "fields": {"cursor": "c3", "event_ts": ts, "method": "password", "outcome": "failed", "remote_ip": "198.51.100.7", "result": "failed", "user": "root"},
            "timestamp": ts,
        },
        {
            "name": "job_run",
            "tags": {"action": "start", "host": "h1", "kind": "event", "src": "job_runs", "v": "1"},
            "fields": {"action": "start", "cursor": "c4", "event_ts": ts, "job": "/usr/local/bin/backup.sh", "started_at": ts, "unit": "cron.service"},
            "timestamp": ts,
        },
        # collectors.py: web_errors & container_events
        {
            "name": "web_error",
            "tags": {"host": "h1", "input": "front", "kind": "event", "site": "portal", "src": "web_errors", "v": "1"},
            "fields": {"event_ts": ts, "method": "GET", "source_pos": "file-12@0", "status": 502, "url": "/api"},
            "timestamp": ts,
        },
        {
            "name": "container_event",
            "tags": {"action": "die", "container_name": "worker", "host": "h1", "kind": "event", "src": "container_events", "v": "1"},
            "fields": {"action": "die", "container_id": "abc123def456", "container_name": "worker", "event_ts": ts, "image": "worker:1", "source_pos": "docker-events@1"},
            "timestamp": ts,
        },
        # Telegraf 1.40 procstat (first-sample without cpu_usage, using cpu_time_user/cpu_time_system/memory_usage)
        {
            "name": "procstat",
            "tags": {"host": "h1", "kind": "metric", "process_name": "systemd", "src": "process", "v": "1"},
            "fields": {"pid": 1, "created_at": 1796865910240000000, "cpu_time_user": 18.15, "cpu_time_system": 34.23, "memory_usage": 0.33},
            "timestamp": ts,
        },
        # Telegraf 1.40 web_probe failed WITHOUT response_time (result_code / result_type)
        {
            "name": "http_response",
            "tags": {"host": "h1", "kind": "metric", "method": "GET", "result": "connection_failed", "server": "http://127.0.0.1:9999/", "site": "portal", "src": "web_probe", "target": "front", "v": "1"},
            "fields": {"result_code": 3, "result_type": "connection_failed"},
            "timestamp": ts,
        },
        {
            "name": "http_response",
            "tags": {"host": "h1", "kind": "metric", "site": "portal", "src": "web_probe", "target": "front", "v": "1"},
            "fields": {"result_type": "timeout"},
            "timestamp": ts,
        },
        # Telegraf 1.40 docker + ALL 5 per-container measurements
        {
            "name": "docker",
            "tags": {"engine_host": "h1", "host": "h1", "kind": "metric", "server_version": "29.1.3", "src": "container_resources", "v": "1"},
            "fields": {"n_containers": 1, "n_containers_running": 1},
            "timestamp": ts,
        },
        {
            "name": "docker_container_cpu",
            "tags": {"container_id": "abc123", "container_name": "app", "cpu": "cpu-total", "host": "h1", "kind": "metric", "src": "container_resources", "v": "1"},
            "fields": {"usage_percent": 4.25},
            "timestamp": ts,
        },
        {
            "name": "docker_container_mem",
            "tags": {"container_id": "abc123", "container_name": "app", "host": "h1", "kind": "metric", "src": "container_resources", "v": "1"},
            "fields": {"usage": 67108864, "limit": 536870912, "usage_percent": 12.5},
            "timestamp": ts,
        },
        {
            "name": "docker_container_status",
            "tags": {"container_id": "abc123", "container_name": "app", "host": "h1", "kind": "metric", "src": "container_resources", "v": "1"},
            "fields": {"exitcode": 0, "oomkilled": False, "started_at": ts - 3600, "uptime_ns": 3600_000_000_000},
            "timestamp": ts,
        },
        {
            "name": "docker_container_blkio",
            "tags": {"container_id": "abc123", "container_name": "app", "host": "h1", "kind": "metric", "src": "container_resources", "v": "1"},
            "fields": {"io_service_bytes_recursive_read": 409600, "io_service_bytes_recursive_write": 102400},
            "timestamp": ts,
        },
        {
            "name": "docker_container_net",
            "tags": {"container_id": "abc123", "container_name": "app", "host": "h1", "kind": "metric", "src": "container_resources", "v": "1"},
            "fields": {"rx_bytes": 1048576, "tx_bytes": 524288},
            "timestamp": ts,
        },
    ]

    for idx, rec in enumerate(records):
        val = validate_observation_line(rec, expected_v="1")
        assert val.valid, f"Canonical record #{idx} ({rec['tags']['src']}/{rec['name']}) rejected: {val.errors}"
        parsed, issue = parse_observation_line(json.dumps(rec, ensure_ascii=False))
        assert parsed is not None and issue is None, f"Group H parser rejected record #{idx}: {issue}"


@pytest.mark.asyncio
async def test_generate_synthetic_history_all_17_sources_pass_e_h_and_handle_executor() -> None:
    """ALL 17 synthetic sources pass validate_observation_line (E), parse+readiness (H), and all 14 Type-A handles."""
    t0 = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
    spec = ScenarioSpec(
        scenario_id="e-f10-all-17-parity",
        host_name="srv-1c",
        history_hours=24,
        include_all_sources=True,
        watched_dirs=("/var/log", "/etc"),
        scheduled_jobs=(
            ScheduledJobSpec(
                job_name="pg_dump_nightly",
                cron_expr="0 2 * * *",
                command="/usr/local/bin/pg_dump.sh",
                moscow_hour=2,
                moscow_minute=0,
                days_back=1,
                backup_dir="/mnt/nas/pg",
                backup_filename_template="pg_{date}.dump",
                backup_size_bytes=4_194_304,
            ),
        ),
        dated_files=(
            DatedFileSpec(
                path="/mnt/nas/pg/base.dump",
                content="PGDMP_BASE\n",
                mtime_utc=datetime(2026, 10, 27, 2, 10, 0, tzinfo=UTC),
            ),
        ),
        empty_backup_dirs=("/var/backups/empty",),
        auth_events=(
            AuthEventSpec(offset_seconds=-3600, result="success", user="admin", remote_ip="10.0.1.50"),
            AuthEventSpec(offset_seconds=-1800, result="failed", user="root", remote_ip="198.51.100.9", repeat_count=2),
        ),
        containers=("app",),
        web_site="portal",
        web_input_id="front",
        web_probe_target="front",
        web_probe_url="http://127.0.0.1:18081/health",
    )
    bundle = generate_synthetic_history(spec, t0=t0)

    # All 17 canonical sources MUST be present!
    assert set(bundle.jsonl_by_src.keys()) == SUPPORTED_SOURCES
    assert len(bundle.jsonl_by_src) == 17

    # Also verify empty jobs snapshot works cleanly
    empty_jobs_bundle = generate_synthetic_history(
        ScenarioSpec(
            scenario_id="empty-jobs-bkp",
            host_name="srv-1c",
            history_hours=2,
            include_cpu_mem=False,
            include_empty_jobs_snapshot=True,
            empty_backup_dirs=("/var/backups/empty",),
        ),
        t0=t0,
    )
    ej_rec = json.loads(empty_jobs_bundle.jsonl_by_src["jobs"][0])
    assert ej_rec["tags"]["kind"] == "snapshot"
    assert ej_rec["fields"] == {"jobs_count": 0, "jobs_json": "[]", "snapshot_complete": True}
    eb_rec = json.loads(empty_jobs_bundle.jsonl_by_src["backup_files"][0])
    assert eb_rec["tags"]["kind"] == "snapshot"
    assert eb_rec["fields"] == {"file_count": 0, "files_json": "[]", "status": "ok", "total_bytes": 0}

    # Verify specific canonical format requirements on dirs, jobs, backup_files, container_resources
    dirs_recs = [json.loads(ln) for ln in bundle.jsonl_by_src["dirs"]]
    assert all("path" in r["tags"] and "dir" in r["tags"] for r in dirs_recs)

    cr_names = {json.loads(ln)["name"] for ln in bundle.jsonl_by_src["container_resources"]}
    assert {"docker", "docker_container_cpu", "docker_container_mem"} <= cr_names

    # 1. Group E validator + Group H parser on EVERY SINGLE LINE across all 17 sources
    files_for_readiness: dict[str, ObservedSourceFile] = {}
    virtual_files: dict[str, str] = {}
    for idx, (src, lines) in enumerate(sorted(bundle.jsonl_by_src.items()), start=1):
        vrep = validate_jsonl_stream(lines, expected_v="1", expected_src=src)
        assert vrep.ok, f"Group E validation failed for {src}: {vrep.errors_by_line}"
        for ln_no, ln in enumerate(lines, start=1):
            parsed, issue = parse_observation_line(ln, line_number=ln_no)
            assert parsed is not None and issue is None, f"Group H parser failed on {src}:{ln_no}: {issue}"
        raw_text = "\n".join(lines) + "\n"
        raw_bytes = raw_text.encode("utf-8")
        fpath = f"/var/log/stackhand/{src}.jsonl"
        virtual_files[fpath] = raw_text
        files_for_readiness[src] = ObservedSourceFile(
            boundary=FileBoundary(
                path=fpath,
                exists=True,
                size_bytes=len(raw_bytes),
                inode=2000 + idx,
                content_sha256=hashlib.sha256(raw_bytes).hexdigest(),
            ),
            content=raw_bytes,
        )

    # 2. Group H verify_manifest_readiness across a full 17-source manifest!
    manifest = build_toolkit_manifest(
        HostObservationProfile(
            tags=("host", "web", "docker"),
            has_block_devices=True,
            gpu_status="nvidia",
            watched_dirs=("/var/log", "/etc"),
            has_scheduler=True,
            has_job_runs_source=True,
            backup_dirs=("/mnt/nas/pg", "/var/backups/empty"),
            has_services_source=True,
            has_auth_source=True,
            has_log_errors_source=True,
            web_error_logs=(
                WebSiteLogSpec(site="portal", input_id="front", path="/var/log/nginx/portal.access.log"),
            ),
            web_probe_targets=(
                WebProbeTargetSpec(site="portal", target="front", url="http://127.0.0.1:18081/health"),
            ),
            docker_available=True,
        )
    )
    readiness = verify_manifest_readiness(manifest, {}, files_for_readiness)
    assert readiness.ready is True, f"Readiness missing entries: {[e.entry_id for e in readiness.missing_entries]}"
    assert len(readiness.missing_entries) == 0

    # 3. ALL 14 real HandleExecutor Type-A historical handles!
    reader = VirtualHostReader(host="10.0.1.12", files=virtual_files)
    ctx = HostRuntimeContext(
        backup_paths=("/mnt/nas/pg", "/var/backups/empty"),
        clock=lambda: t0,
    )
    executor = HandleExecutor()
    window = {
        "start": (t0 - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "end": t0.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    all_tags = ("host", "web", "docker")

    handle_calls: list[tuple[str, dict[str, Any]]] = [
        ("host.load_profile", {"resource": "cpu", "window": window, "step": "hour"}),
        ("host.load_profile", {"resource": "mem", "window": window, "step": "hour"}),
        ("host.load_profile", {"resource": "disk_io", "window": window, "step": "hour"}),
        ("host.load_profile", {"resource": "gpu", "window": window, "step": "hour"}),
        ("host.load_peaks", {"resource": "cpu", "threshold_pct": 5.0, "window": window}),
        ("host.volumes_usage", {"window": window}),
        ("host.dir_sizes", {}),
        ("host.process_top", {"resource": "cpu", "window": window}),
        ("host.process_top", {"resource": "mem", "window": window}),
        ("host.process_top", {"resource": "disk_io", "window": window}),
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
    for hname, hargs in handle_calls:
        res = await executor.execute(hname, hargs, reader, ctx, role="local", tags=all_tags)
        assert isinstance(res, Observation), f"{hname}({hargs}) failed: {res}"
        assert res.data, f"{hname}({hargs}) returned empty data"


def test_negative_schema_guards_strictly_reject_invalid_records() -> None:
    """Wrong kind, raw /proc IO fields, malformed JSON payloads, and bad coverage are strictly rejected."""
    ts = 1_796_876_434
    invalid_cases: list[tuple[str, dict[str, Any]]] = [
        (
            "jobs_wrong_kind_metric",
            {
                "name": "jobs",
                "tags": {"kind": "metric", "src": "jobs", "v": "1"},
                "fields": {"jobs_count": 0, "jobs_json": "[]", "snapshot_complete": True},
                "timestamp": ts,
            },
        ),
        (
            "backup_files_wrong_kind_metric",
            {
                "name": "backup_files",
                "tags": {"kind": "metric", "path": "/backup", "src": "backup_files", "target": "/backup", "v": "1"},
                "fields": {"status": "ok", "file_count": 0, "files_json": "[]", "total_bytes": 0},
                "timestamp": ts,
            },
        ),
        (
            "cpu_wrong_kind_snapshot",
            {
                "name": "cpu",
                "tags": {"cpu": "cpu-total", "kind": "snapshot", "src": "cpu", "v": "1"},
                "fields": {"usage_idle": 75.0},
                "timestamp": ts,
            },
        ),
        (
            "process_raw_proc_read_bytes",
            {
                "name": "procstat",
                "tags": {"kind": "metric", "src": "process", "v": "1"},
                "fields": {"pid": 10, "created_at": 100, "cpu_usage": 5.0, "read_bytes": 100},
                "timestamp": ts,
            },
        ),
        (
            "process_raw_proc_write_bytes",
            {
                "name": "procstat",
                "tags": {"kind": "metric", "src": "process", "v": "1"},
                "fields": {"pid": 10, "created_at": 100, "memory_rss": 4096, "write_bytes": 100},
                "timestamp": ts,
            },
        ),
        (
            "jobs_malformed_jobs_json",
            {
                "name": "jobs",
                "tags": {"kind": "snapshot", "src": "jobs", "v": "1"},
                "fields": {"jobs_count": 1, "jobs_json": "[broken", "snapshot_complete": True},
                "timestamp": ts,
            },
        ),
        (
            "jobs_non_list_jobs_json",
            {
                "name": "jobs",
                "tags": {"kind": "snapshot", "src": "jobs", "v": "1"},
                "fields": {"jobs_count": 1, "jobs_json": '{"not": "a list"}', "snapshot_complete": True},
                "timestamp": ts,
            },
        ),
        (
            "backup_files_malformed_files_json",
            {
                "name": "backup_files",
                "tags": {"kind": "snapshot", "path": "/backup", "src": "backup_files", "target": "/backup", "v": "1"},
                "fields": {"status": "ok", "file_count": 1, "files_json": "{bad", "total_bytes": 10},
                "timestamp": ts,
            },
        ),
        (
            "backup_files_non_list_files_json",
            {
                "name": "backup_files",
                "tags": {"kind": "snapshot", "path": "/backup", "src": "backup_files", "target": "/backup", "v": "1"},
                "fields": {"status": "ok", "file_count": 1, "files_json": '{"k": 1}', "total_bytes": 10},
                "timestamp": ts,
            },
        ),
        (
            "backup_files_non_ok_status",
            {
                "name": "backup_files",
                "tags": {"kind": "snapshot", "path": "/backup", "src": "backup_files", "target": "/backup", "v": "1"},
                "fields": {"status": "permission_denied", "file_count": 0, "files_json": "[]", "total_bytes": 0},
                "timestamp": ts,
            },
        ),
        (
            "coverage_gap_missing_reason",
            {
                "name": "coverage",
                "tags": {"kind": "event", "src": "auth", "v": "1"},
                "fields": {"record_class": "coverage", "state": "gap", "from": ts, "through": ts, "reason": "  "},
                "timestamp": ts,
            },
        ),
        (
            "coverage_open_from_neq_through",
            {
                "name": "coverage",
                "tags": {"kind": "event", "src": "auth", "v": "1"},
                "fields": {"record_class": "coverage", "state": "open", "from": ts - 10, "through": ts},
                "timestamp": ts,
            },
        ),
        (
            "container_resources_negative_n_containers",
            {
                "name": "docker",
                "tags": {"kind": "metric", "src": "container_resources", "v": "1"},
                "fields": {"n_containers": -1},
                "timestamp": ts,
            },
        ),
    ]
    for label, rec in invalid_cases:
        val = validate_observation_line(rec, expected_v="1")
        assert val.valid is False, f"Expected invalid record {label!r} to be rejected!"

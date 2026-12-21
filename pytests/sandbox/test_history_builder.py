"""S-P2-T06, S-P2-T07, S-P2-T08: 17 Type-A sources, real Group H history.py readbacks, backup sync & 6 LoggerModes."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from stackhand.eval.history_gen import (
    EVENT_SOURCES,
    METRIC_SOURCES,
    MOSCOW_TZ,
    SNAPSHOT_SOURCES,
    check_retention_compliance,
    validate_observation_line,
)
from stackhand.handles import (
    ALL_17_SOURCES,
    SOURCES_BY_NAME,
    CommandResult,
    DirEntry,
    HandleError,
    HandleExecutor,
    HostRuntimeContext,
    Observation,
    PathStat,
    ToolkitManifest,
    TransportFailure,
    Window,
    parse_observation_line,
    parse_observation_stream,
    verify_manifest_readiness,
)
from stackhand.handles.boundaries import FileBoundary, ObservedSourceFile
from stackhand.handles.profiles import extract_backup_dirs_from_passport
from stackhand.sandbox.history_builder import (
    HistoryBundle,
    build_host_history_bundle,
    sync_backup_path_with_passport,
)
from stackhand.sandbox.models import (
    AuthEventHistoryEntry,
    BackupFileHistoryEntry,
    DirSizeHistoryEntry,
    DockerEventHistoryEntry,
    DockerResourceHistoryEntry,
    LogErrorHistoryEntry,
    ProcessHistoryEntry,
    ResourcePeakEvent,
    SchedJobHistoryEntry,
    ServiceEventHistoryEntry,
    VolumeHistoryEntry,
    WebErrorHistoryEntry,
    WebProbeOutageEntry,
)
from stackhand.sandbox.presets import build_stand_defaults


class _LocalLogDirSession:
    """Read-only HostSession backed by a local materialized `/var/log/stackhand` directory."""

    def __init__(self, log_dir: Path, *, denied_paths: set[str] | None = None) -> None:
        self._log_dir = log_dir
        self._denied = denied_paths or set()

    def _resolve(self, remote_path: str) -> Path:
        prefix = "/var/log/stackhand"
        if remote_path == prefix:
            return self._log_dir
        if remote_path.startswith(prefix + "/"):
            return self._log_dir / remote_path[len(prefix) + 1 :]
        raise TransportFailure("source-missing", f"Path {remote_path} not mapped", "check path")

    async def list_dir(self, path: str) -> list[DirEntry]:
        if path in self._denied:
            raise TransportFailure("permission-denied", f"Denied dir {path}", "check perms")
        local = self._resolve(path)
        if not local.is_dir():
            raise TransportFailure("source-missing", f"Missing dir {path}", "check path")
        entries: list[DirEntry] = []
        for child in sorted(local.iterdir(), key=lambda p: p.name):
            st = child.stat()
            entries.append(
                DirEntry(
                    name=child.name,
                    path=f"{path.rstrip('/')}/{child.name}",
                    kind="file" if child.is_file() else "directory",
                    size_bytes=st.st_size,
                    mtime=datetime.fromtimestamp(st.st_mtime, tz=UTC),
                    mode=st.st_mode,
                )
            )
        return entries

    async def read_file(self, path: str, *, max_bytes: int | None = None) -> bytes:
        if path in self._denied:
            raise TransportFailure("permission-denied", f"Denied file {path}", "check perms")
        local = self._resolve(path)
        if not local.is_file():
            raise TransportFailure("source-missing", f"Missing file {path}", "check path")
        data = local.read_bytes()
        return data[:max_bytes] if max_bytes is not None else data

    async def stat_path(self, path: str, *, follow_symlinks: bool = True) -> PathStat:
        del follow_symlinks
        local = self._resolve(path)
        if not local.exists():
            return PathStat(exists=False, kind=None, size_bytes=None, mtime=None, mode=None)
        st = local.stat()
        return PathStat(
            exists=True,
            kind="directory" if local.is_dir() else "file",
            size_bytes=st.st_size,
            mtime=datetime.fromtimestamp(st.st_mtime, tz=UTC),
            mode=st.st_mode,
        )

    async def run_fixed(self, argv: tuple[str, ...]) -> CommandResult:
        return CommandResult(argv=argv, exit_status=127, stdout="", stderr="unused")


class _LocalLogDirReader:
    def __init__(self, log_dir: Path, *, denied_paths: set[str] | None = None) -> None:
        self._log_dir = log_dir
        self._denied = denied_paths or set()

    @asynccontextmanager
    async def open_session(self, timeout_s: float = 30.0) -> AsyncIterator[_LocalLogDirSession]:
        del timeout_s
        yield _LocalLogDirSession(self._log_dir, denied_paths=self._denied)


def _materialize_bundle(tmp_path: Path, bundle: HistoryBundle) -> Path:
    log_dir = tmp_path / "var_log_stackhand"
    log_dir.mkdir(parents=True, exist_ok=True)
    for rel_name, content in bundle.files.items():
        (log_dir / rel_name).write_text(content, encoding="utf-8")
    return log_dir


def test_all_17_sources_validate_with_eval_and_handles_parsers() -> None:
    """S-P2-T06: all 17 Type-A sources pass validate_observation_line AND parse_observation_stream."""
    stand_m = build_stand_defaults("M")
    srv = next(s for s in stand_m.servers if s.host_name == "web-01")
    srv.history_state.host.gpu_present = True
    srv.history_state.host.gpu_baseline_pct = 42.0
    srv.history_state.host.backup_dir = "/backup/pg"
    srv.history_state.host.backup_files = [
        BackupFileHistoryEntry(filename="buh_2026.dump", size_mb=256.0, age_hours=3.0)
    ]
    srv.history_state.host.service_events = [
        ServiceEventHistoryEntry(unit="nginx.service", transition="restarted", restarts=2, hours_ago=2.0)
    ]
    srv.history_state.host.auth_events = [
        AuthEventHistoryEntry(username="admin", source_ip="198.51.100.7", outcome="failed", count=5, hours_ago=1.5)
    ]
    srv.history_state.host.log_errors = [
        LogErrorHistoryEntry(unit="nginx.service", priority=3, count=4, first_hours_ago=3.0, last_hours_ago=1.0)
    ]
    srv.history_state.web.error_events = [
        WebErrorHistoryEntry(status_code=502, count=6, top_url="/api/price", first_hours_ago=2.0, last_hours_ago=0.5)
    ]
    srv.history_state.docker.container_resources = [
        DockerResourceHistoryEntry(container="acc-api", cpu_pct=12.5, mem_mb=256.0)
    ]
    srv.history_state.docker.container_events = [
        DockerEventHistoryEntry(container="acc-api", action="restart", restarts=2, exit_code=1, hours_ago=1.0)
    ]

    anchor = datetime(2026, 12, 10, 15, 0, 0, tzinfo=UTC)
    bundle = build_host_history_bundle(srv, anchor, include_all_17_sources=True)

    # Canonical manifest.json parses cleanly and covers all 17 sources.
    assert bundle.manifest_json is not None
    manifest = ToolkitManifest.from_json(bundle.manifest_json)
    expected_17 = {spec.src for spec in ALL_17_SOURCES}
    assert set(bundle.active_sources) == expected_17
    assert set(manifest.active_sources) == expected_17

    seen_sources: set[str] = set()
    seen_kinds_by_src: dict[str, set[str]] = {}
    seen_names_by_src: dict[str, set[str]] = {}
    coverage_count = 0
    total_lines = 0

    assert len(METRIC_SOURCES) == 9
    assert SNAPSHOT_SOURCES == frozenset({"jobs", "backup_files"})
    assert len(EVENT_SOURCES) == 6

    for fname, content in bundle.files.items():
        lines = [ln for ln in content.splitlines() if ln.strip()]
        assert lines, f"Expected non-empty JSONL in {fname}"
        # 1. Real Group H observations.parse_observation_stream
        parsed_stream = parse_observation_stream(lines)
        assert parsed_stream.issues == (), f"parse_observation_stream issues in {fname}: {parsed_stream.issues}"
        assert len(parsed_stream.observations) == len(lines)

        # 2. Real Group E history_gen.validate_observation_line
        for ln, obs in zip(lines, parsed_stream.observations, strict=True):
            total_lines += 1
            val = validate_observation_line(ln, expected_v="1")
            assert val.valid, f"validate_observation_line failed in {fname}: {val.errors}"
            assert "installation_id" not in obs.tags
            assert obs.kind == SOURCES_BY_NAME[obs.src].kind
            assert val.kind == SOURCES_BY_NAME[obs.src].kind
            seen_sources.add(obs.src)
            seen_kinds_by_src.setdefault(obs.src, set()).add(obs.kind)
            seen_names_by_src.setdefault(obs.src, set()).add(obs.name)
            if obs.is_coverage:
                coverage_count += 1
                if obs.coverage_state in ("open", "advance"):
                    assert obs.coverage_position is not None and obs.coverage_position.strip()
            elif obs.src == "jobs":
                assert obs.name == "jobs"
                assert obs.kind == "snapshot"
                assert obs.fields["snapshot_complete"] is True
                assert isinstance(obs.fields["jobs_count"], int)
                assert isinstance(json.loads(obs.fields["jobs_json"]), list)
            elif obs.src == "backup_files":
                assert obs.name == "backup_files"
                assert obs.kind == "snapshot"
                assert obs.tags["path"] == "/backup/pg"
                assert obs.tags["target"] == "/backup/pg"
                assert obs.fields["status"] == "ok"
                assert isinstance(obs.fields["file_count"], int)
                assert isinstance(obs.fields["total_bytes"], int)
                assert isinstance(json.loads(obs.fields["files_json"]), list)
            elif obs.src == "dirs":
                assert obs.name == "dirs"
                assert "path" in obs.tags and "dir" in obs.tags
                assert obs.tags["path"] == obs.tags["dir"]
                assert obs.fields["inaccessible_count"] == 0
                assert obs.fields["inaccessible_paths"] == "[]"
            elif obs.src == "process":
                assert "read_bytes" not in obs.fields
                assert "write_bytes" not in obs.fields
                assert "disk_read_bytes" in obs.fields
                assert "disk_write_bytes" in obs.fields

    assert seen_sources == expected_17
    for spec in ALL_17_SOURCES:
        assert seen_kinds_by_src[spec.src] == {spec.kind}
    assert seen_names_by_src["container_resources"] == {
        "docker",
        "docker_container_cpu",
        "docker_container_mem",
        "docker_container_blkio",
        "docker_container_net",
    }
    assert coverage_count > 0
    assert total_lines > 100


def test_retention_caps_7_and_31_and_no_installation_id() -> None:
    """S-P2-T06: rotated archives strictly respect 7 (process/container_resources) and 31 (others) caps."""
    stand_m = build_stand_defaults("M")
    srv = next(s for s in stand_m.servers if s.host_name == "acc-01")
    srv.history_state.host.window_days = 31
    srv.history_state.host.volumes = [
        VolumeHistoryEntry(
            mountpoint="/",
            device="/dev/vda1",
            capacity_gib=40.0,
            used_gib=25.0,
            growth_gib_per_day=0.2,
            history_days=31,
        )
    ]

    anchor = datetime(2026, 12, 10, 15, 0, 0, tzinfo=UTC)
    bundle = build_host_history_bundle(srv, anchor, include_all_17_sources=True)

    files_by_src: dict[str, list[str]] = {}
    for fname in bundle.files:
        src = fname.split(".jsonl", 1)[0]
        files_by_src.setdefault(src, []).append(fname)

    for spec in ALL_17_SOURCES:
        src_files = files_by_src[spec.src]
        ok, actual, max_total = check_retention_compliance(spec.src, src_files)
        assert ok, f"Retention exceeded for {spec.src}: {actual} > {max_total}"
        if spec.src in ("process", "container_resources"):
            assert max_total == 8  # 1 active + 7 archives
        else:
            assert max_total == 32  # 1 active + 31 archives


@pytest.mark.asyncio
async def test_all_14_real_history_handles_read_generated_bundle(tmp_path: Path) -> None:
    """S-P2-T07: all 14 real stackhand/handles/history.py handles read exact configured values."""
    stand_m = build_stand_defaults("M")
    srv = next(s for s in stand_m.servers if s.host_name == "srv-1c")
    srv.history_state.host.window_days = 7
    srv.history_state.host.cpu_baseline_pct = 20.0
    srv.history_state.host.cpu_peaks = [
        ResourcePeakEvent(hours_ago=2.0, duration_minutes=30, peak_pct=92.0, process_name="worker")
    ]
    srv.history_state.host.mem_baseline_pct = 45.0
    srv.history_state.host.diskio_baseline_pct = 15.0
    srv.history_state.host.process_top = [
        ProcessHistoryEntry(name="postgres", cpu_pct=18.0, mem_rss_mb=512.0, disk_io_mb_s=4.0),
        ProcessHistoryEntry(name="worker", cpu_pct=5.0, mem_rss_mb=128.0, disk_io_mb_s=1.0),
    ]
    srv.history_state.host.volumes = [
        VolumeHistoryEntry(
            mountpoint="/",
            device="/dev/vda1",
            capacity_gib=40.0,
            used_gib=20.0,
            growth_gib_per_day=1.0,
            history_days=14,
        )
    ]
    srv.history_state.host.dir_sizes = [
        DirSizeHistoryEntry(path="/backup/pg", size_mb=1024.0, snapshot_hours_ago=1.0),
        DirSizeHistoryEntry(path="/var/log", size_mb=256.0, snapshot_hours_ago=1.0),
    ]
    srv.history_state.host.sched_jobs = [
        SchedJobHistoryEntry(
            name="backup_1c",
            schedule="0 2 * * *",
            command="/usr/local/bin/backup_1c.sh",
            timezone="Europe/Moscow",
            runs_count_7d=7,
            failed_runs_7d=1,
            last_run_hours_ago=5.0,
            last_duration_s=42.0,
            last_exit_code=2,
        )
    ]
    srv.history_state.host.backup_dir = "/backup/pg"
    srv.history_state.host.backup_files = [
        BackupFileHistoryEntry(filename="buh_latest.dump", size_mb=320.0, age_hours=5.0),
        BackupFileHistoryEntry(filename="zup_latest.dump", size_mb=192.0, age_hours=5.0),
    ]
    srv.history_state.host.service_events = [
        ServiceEventHistoryEntry(unit="postgresql.service", transition="restarted", restarts=3, hours_ago=3.0)
    ]
    srv.history_state.host.auth_events = [
        AuthEventHistoryEntry(
            username="ops", source_ip="198.51.100.5", method="publickey", outcome="success", count=2, hours_ago=2.0
        ),
        AuthEventHistoryEntry(
            username="root", source_ip="203.0.113.99", method="password", outcome="failed", count=9, hours_ago=1.0
        ),
    ]
    srv.history_state.host.log_errors = [
        LogErrorHistoryEntry(
            unit="postgresql.service",
            priority=3,
            count=5,
            first_hours_ago=4.0,
            last_hours_ago=1.0,
            sample_message="deadlock detected",
        )
    ]
    srv.history_state.web.site = "example-trade.ru"
    srv.history_state.web.error_events = [
        WebErrorHistoryEntry(
            status_code=502,
            count=12,
            top_url="/checkout",
            first_hours_ago=3.0,
            last_hours_ago=0.5,
        )
    ]
    srv.history_state.web.probe_target = "example-trade.ru"
    srv.history_state.web.probe_url = "http://127.0.0.1:80/"
    srv.history_state.web.probe_avg_latency_ms = 30.0
    srv.history_state.web.probe_outages = [
        WebProbeOutageEntry(hours_ago=2.0, duration_minutes=15, status_code=502)
    ]
    srv.history_state.docker.container_resources = [
        DockerResourceHistoryEntry(container="acc-worker", cpu_pct=15.0, mem_mb=256.0)
    ]
    srv.history_state.docker.container_events = [
        DockerEventHistoryEntry(container="acc-worker", action="restart", restarts=3, exit_code=137, hours_ago=1.5)
    ]

    anchor = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    bundle = build_host_history_bundle(srv, anchor, include_all_17_sources=True)
    log_dir = _materialize_bundle(tmp_path, bundle)

    reader: Any = _LocalLogDirReader(log_dir)
    ctx = HostRuntimeContext(
        backup_paths=("/backup/pg",),
        clock=lambda: anchor,
    )
    executor = HandleExecutor()

    win_24h = Window.from_datetimes(anchor - timedelta(hours=24), anchor)
    win_7d = Window.from_datetimes(anchor - timedelta(days=7), anchor)
    win_14d = Window.from_datetimes(anchor - timedelta(days=14), anchor)

    # 1. host.load_peaks
    r_peaks = await executor.execute(
        "host.load_peaks",
        {"window": win_24h, "resource": "cpu", "threshold_pct": 80.0},
        reader,
        ctx,
    )
    assert isinstance(r_peaks, Observation)
    assert len(r_peaks.data) == 1
    peak_row: Any = r_peaks.data[0]
    assert peak_row["max_pct"] == 92.0
    assert any(p["process_name"] == "worker" for p in peak_row["top_processes"])

    # 2. host.load_profile (7d)
    r_prof = await executor.execute(
        "host.load_profile",
        {"window": win_7d, "resource": "cpu", "step": "day"},
        reader,
        ctx,
    )
    assert isinstance(r_prof, Observation)
    prof_row: Any = r_prof.data[0]
    assert prof_row["sample_count"] >= 2000
    assert all(g["sample_count"] > 0 for g in prof_row["groups"])

    # 3. host.volumes_usage (14d constant capacity -> exact forecast_days ~20.0!)
    r_vol = await executor.execute("host.volumes_usage", {"window": win_14d}, reader, ctx)
    assert isinstance(r_vol, Observation)
    vol_row: Any = r_vol.data[0]
    assert vol_row["mountpoint"] == "/"
    assert vol_row["forecast_unavailable_reason"] is None
    assert vol_row["forecast_days"] is not None
    assert 19.5 <= float(vol_row["forecast_days"]) <= 20.5

    # 4. host.dir_sizes
    r_dirs = await executor.execute("host.dir_sizes", {}, reader, ctx)
    assert isinstance(r_dirs, Observation)
    assert r_dirs.data[0]["path"] == "/backup/pg"  # type: ignore[index]

    # 5. host.process_top
    r_ptop = await executor.execute("host.process_top", {"window": win_24h, "resource": "cpu"}, reader, ctx)
    assert isinstance(r_ptop, Observation)
    assert r_ptop.data[0]["process_name"] == "postgres"  # type: ignore[index]

    # 6. host.service_events
    r_svc = await executor.execute("host.service_events", {"window": win_24h}, reader, ctx)
    assert isinstance(r_svc, Observation)
    svc_row: Any = r_svc.data[0]
    assert svc_row["service"] == "postgresql.service"
    assert svc_row["restart_count"] == 3

    # 7. host.auth_events
    r_auth = await executor.execute("host.auth_events", {"window": win_24h, "result": "all"}, reader, ctx)
    assert isinstance(r_auth, Observation)
    failed_auth = [row for row in r_auth.data if isinstance(row, dict) and row.get("outcome") == "failed"]
    assert len(failed_auth) == 1
    assert failed_auth[0]["count"] == 9

    # 8. host.sched_jobs (7d, Europe/Moscow 02:00 schedule!)
    r_sched = await executor.execute("host.sched_jobs", {"window": win_7d}, reader, ctx)
    assert isinstance(r_sched, Observation)
    sched_row: Any = r_sched.data[0]
    assert sched_row["schedule_snapshot_at"] is not None
    assert len(sched_row["scheduled_jobs"]) == 1
    assert sched_row["scheduled_jobs"][0]["job"] == "backup_1c"
    assert sched_row["scheduled_jobs"][0]["schedule"] == "0 2 * * *"
    assert sched_row["scheduled_jobs"][0]["target"] == "/usr/local/bin/backup_1c.sh"
    assert sched_row["scheduled_jobs"][0]["command"] == "/usr/local/bin/backup_1c.sh"
    assert sched_row["scheduled_jobs"][0]["schedule_tz"] == "Europe/Moscow"
    assert sched_row["runs_coverage_complete"] is True
    assert len(sched_row["runs"]) == 7
    assert sum(1 for r in sched_row["runs"] if r.get("exit_code", 0) != 0) == 1
    # Verify every scheduled run started strictly at 02:00 Europe/Moscow!
    for run in sched_row["runs"]:
        started_msk = datetime.fromisoformat(run["started_at"]).astimezone(MOSCOW_TZ)
        assert (started_msk.hour, started_msk.minute) == (2, 0)

    # 9. host.backup_files
    r_bf = await executor.execute("host.backup_files", {}, reader, ctx)
    assert isinstance(r_bf, Observation)
    bf_row: Any = r_bf.data[0]
    assert bf_row["directory"] == "/backup/pg"
    assert bf_row["file_count"] == 2
    by_bname = {item["name"]: item for item in bf_row["files"]}
    assert by_bname["buh_latest.dump"]["path"] == "/backup/pg/buh_latest.dump"
    assert by_bname["buh_latest.dump"]["size_bytes"] == 320 * 1024 * 1024
    assert by_bname["buh_latest.dump"]["mtime"] == "2026-12-10T07:00:00Z"
    assert by_bname["zup_latest.dump"]["size_bytes"] == 192 * 1024 * 1024

    # 10. host.log_errors
    r_le = await executor.execute("host.log_errors", {"window": win_24h}, reader, ctx)
    assert isinstance(r_le, Observation)
    le_row: Any = r_le.data[0]
    assert le_row["unit"] == "postgresql.service"
    assert le_row["count"] == 5

    # 11. web.errors
    r_we = await executor.execute("web.errors", {"window": win_24h}, reader, ctx)
    assert isinstance(r_we, Observation)
    we_row: Any = r_we.data[0]
    assert we_row["site"] == "example-trade.ru"
    assert we_row["status"] == 502
    assert we_row["count"] == 12
    assert we_row["top_urls"][0]["url"] == "/checkout"

    # 12. web.probes
    r_wp = await executor.execute("web.probes", {"window": win_24h}, reader, ctx)
    assert isinstance(r_wp, Observation)
    wp_row: Any = r_wp.data[0]
    assert wp_row["failed_probes"] >= 3
    assert len(wp_row["failure_intervals"]) == 1

    # 13. docker.container_resources
    r_cr = await executor.execute("docker.container_resources", {"window": win_24h}, reader, ctx)
    assert isinstance(r_cr, Observation)
    cr_row: Any = r_cr.data[0]
    assert cr_row["name"] == "acc-worker"
    assert cr_row["cpu"]["avg_pct"] == 15.0
    assert cr_row["mem"]["avg_bytes"] == 256 * 1024 * 1024
    assert cr_row["blkio"]["read_bytes_per_sec"] > 0
    assert cr_row["net"]["rx_bytes_per_sec"] > 0

    # 14. docker.container_events
    r_ce = await executor.execute("docker.container_events", {"window": win_24h}, reader, ctx)
    assert isinstance(r_ce, Observation)
    ce_row: Any = r_ce.data[0]
    assert ce_row["name"] == "acc-worker"
    assert ce_row["restart_count"] == 3


@pytest.mark.asyncio
async def test_backup_path_sync_and_intentional_mismatch_with_passport(tmp_path: Path) -> None:
    """S-P2-T07: backup path sync updates tags_full_desc['host'] for real extract_backup_dirs_from_passport."""
    stand_m = build_stand_defaults("M")
    srv1c = next(s for s in stand_m.servers if s.host_name == "srv-1c")

    # 1. Synced change: /backup/pg -> /mnt/nas/pg
    srv1c.history_state.sync_backup_path_with_passport = True
    srv1c.history_state.host.backup_dir = "/mnt/nas/pg"
    synced = sync_backup_path_with_passport(srv1c)

    extracted = extract_backup_dirs_from_passport(
        synced.passport.full_desc,
        synced.passport.tags_full_desc,
    )
    assert extracted == ("/mnt/nas/pg",)

    anchor = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    bundle = build_host_history_bundle(synced, anchor)
    log_dir = _materialize_bundle(tmp_path / "synced", bundle)
    res_ok = await HandleExecutor().execute(
        "host.backup_files",
        {},
        _LocalLogDirReader(log_dir),  # type: ignore[arg-type]
        HostRuntimeContext(backup_paths=extracted, clock=lambda: anchor),
    )
    assert isinstance(res_ok, Observation)
    assert res_ok.data[0]["directory"] == "/mnt/nas/pg"  # type: ignore[index]

    # 2. Intentional mismatch: passport points to /backup/pg while backup_dir=/mnt/nas/pg and sync=False
    srv1c_mismatch = synced.model_copy(deep=True)
    srv1c_mismatch.passport.tags_full_desc["host"] = "Ubuntu 22.04; cron 0 2 * * *, путь бэкапов: /backup/pg."
    srv1c_mismatch.history_state.sync_backup_path_with_passport = False
    srv1c_mismatch.history_state.host.backup_dir = "/mnt/nas/pg"

    not_synced = sync_backup_path_with_passport(srv1c_mismatch)
    extracted_mismatch = extract_backup_dirs_from_passport(
        not_synced.passport.full_desc,
        not_synced.passport.tags_full_desc,
    )
    assert extracted_mismatch == ("/backup/pg",)

    bundle_m = build_host_history_bundle(not_synced, anchor)
    log_dir_m = _materialize_bundle(tmp_path / "mismatch", bundle_m)
    res_miss = await HandleExecutor().execute(
        "host.backup_files",
        {},
        _LocalLogDirReader(log_dir_m),  # type: ignore[arg-type]
        HostRuntimeContext(backup_paths=extracted_mismatch, clock=lambda: anchor),
    )
    assert isinstance(res_miss, HandleError)
    assert res_miss.subcode == "source-missing"


@pytest.mark.asyncio
async def test_all_six_logger_modes_against_real_history_handles(tmp_path: Path) -> None:
    """S-P2-T08: verify all 6 LoggerModes against real Group H history.py handles."""
    anchor = datetime(2026, 12, 10, 15, 0, 0, tzinfo=UTC)
    win_24h = Window.from_datetimes(anchor - timedelta(hours=24), anchor)
    executor = HandleExecutor()
    ctx = HostRuntimeContext(backup_paths=("/backup/pg",), clock=lambda: anchor)

    base = next(s for s in build_stand_defaults("M").servers if s.host_name == "acc-01")

    # 1. frozen_synthetic
    s_frozen = base.model_copy(deep=True)
    s_frozen.history_state.logger_mode = "frozen_synthetic"
    b_frozen = build_host_history_bundle(s_frozen, anchor)
    assert b_frozen.telegraf_action == "stop"
    assert not b_frozen.remove_toolkit
    assert b_frozen.manifest_json is not None
    r_frozen = await executor.execute(
        "host.load_profile",
        {"window": win_24h, "resource": "cpu", "step": "hour"},
        _LocalLogDirReader(_materialize_bundle(tmp_path / "frozen", b_frozen)),  # type: ignore[arg-type]
        ctx,
    )
    assert isinstance(r_frozen, Observation)
    assert r_frozen.warnings == []

    # 2. live_telegraf
    s_live = base.model_copy(deep=True)
    s_live.history_state.logger_mode = "live_telegraf"
    b_live = build_host_history_bundle(s_live, anchor)
    assert b_live.telegraf_action == "start"
    assert not b_live.remove_toolkit
    assert b_live.manifest_json is not None

    # 3. stale (frozen at apply_started_at - 6h -> uncovered tail warning in history.py!)
    s_stale = base.model_copy(deep=True)
    s_stale.history_state.logger_mode = "stale"
    s_stale.history_state.stale_hours = 6.0
    b_stale = build_host_history_bundle(s_stale, anchor)
    assert b_stale.telegraf_action == "stop"
    stale_dir = _materialize_bundle(tmp_path / "stale", b_stale)
    r_stale_cpu = await executor.execute(
        "host.load_profile",
        {"window": win_24h, "resource": "cpu", "step": "hour"},
        _LocalLogDirReader(stale_dir),  # type: ignore[arg-type]
        ctx,
    )
    assert isinstance(r_stale_cpu, Observation)
    assert any("Конец окна не покрыт" in w for w in r_stale_cpu.warnings)
    r_stale_auth = await executor.execute(
        "host.auth_events",
        {"window": win_24h, "result": "all"},
        _LocalLogDirReader(stale_dir),  # type: ignore[arg-type]
        ctx,
    )
    assert isinstance(r_stale_auth, Observation)
    assert any("Непокрытый участок" in w for w in r_stale_auth.warnings)

    # 4. empty (confirmed 0 for event/docker-empty handles, no-data-for-period for metric handles)
    s_empty = base.model_copy(deep=True)
    s_empty.history_state.logger_mode = "empty"
    b_empty = build_host_history_bundle(s_empty, anchor)
    empty_dir = _materialize_bundle(tmp_path / "empty", b_empty)
    r_empty_auth = await executor.execute(
        "host.auth_events",
        {"window": win_24h, "result": "all"},
        _LocalLogDirReader(empty_dir),  # type: ignore[arg-type]
        ctx,
    )
    assert isinstance(r_empty_auth, Observation)
    assert r_empty_auth.data == []
    assert r_empty_auth.warnings == []

    r_empty_ctr = await executor.execute(
        "docker.container_resources",
        {"window": win_24h},
        _LocalLogDirReader(empty_dir),  # type: ignore[arg-type]
        ctx,
    )
    assert isinstance(r_empty_ctr, Observation)
    assert r_empty_ctr.data == []

    r_empty_cpu = await executor.execute(
        "host.load_profile",
        {"window": win_24h, "resource": "cpu", "step": "hour"},
        _LocalLogDirReader(empty_dir),  # type: ignore[arg-type]
        ctx,
    )
    assert isinstance(r_empty_cpu, HandleError)
    assert r_empty_cpu.code == "no-data-for-period"

    # 5. permission_denied (specific subset ["auth"] -> auth fails permission-denied, cpu still readable!)
    s_perm = base.model_copy(deep=True)
    s_perm.history_state.logger_mode = "permission_denied"
    s_perm.history_state.permission_denied_sources = ["auth"]
    b_perm = build_host_history_bundle(s_perm, anchor)
    assert b_perm.permission_denied_paths
    assert all("/auth.jsonl" in p for p in b_perm.permission_denied_paths)
    perm_dir = _materialize_bundle(tmp_path / "perm", b_perm)
    perm_reader: Any = _LocalLogDirReader(perm_dir, denied_paths=set(b_perm.permission_denied_paths))
    r_perm_auth = await executor.execute(
        "host.auth_events", {"window": win_24h, "result": "all"}, perm_reader, ctx
    )
    assert isinstance(r_perm_auth, HandleError)
    assert r_perm_auth.subcode == "permission-denied"
    r_perm_cpu = await executor.execute(
        "host.load_profile", {"window": win_24h, "resource": "cpu", "step": "hour"}, perm_reader, ctx
    )
    assert isinstance(r_perm_cpu, Observation)

    # Also verify empty permission_denied_sources denies ALL active sources.
    s_perm_all = base.model_copy(deep=True)
    s_perm_all.history_state.logger_mode = "permission_denied"
    s_perm_all.history_state.permission_denied_sources = []
    b_perm_all = build_host_history_bundle(s_perm_all, anchor)
    assert len(b_perm_all.permission_denied_paths) == len(b_perm_all.files)

    # 6. absent (0 files, manifest=None, remove_toolkit=True, telegraf stopped)
    s_absent = base.model_copy(deep=True)
    s_absent.history_state.logger_mode = "absent"
    b_absent = build_host_history_bundle(s_absent, anchor)
    assert b_absent.files == {}
    assert b_absent.manifest_json is None
    assert b_absent.remove_toolkit is True
    assert b_absent.telegraf_action == "stop"
    assert json.loads(b_frozen.manifest_json)["toolkit_version"] == "1"


def _observed_files_for_manifest(
    bundle: HistoryBundle,
    manifest: ToolkitManifest,
) -> dict[str, list[ObservedSourceFile]]:
    """Build real Group H ``ObservedSourceFile`` lists (active + rotated archives) keyed by manifest file path."""
    base_dir = manifest.log_dir.rstrip("/") or "/"
    grouped: dict[str, list[ObservedSourceFile]] = {}
    for rel_name, content in sorted(bundle.files.items()):
        src = rel_name.split(".jsonl", 1)[0]
        active_path = f"{base_dir}/{src}.jsonl"
        raw_bytes = content.encode("utf-8")
        is_archive = rel_name != f"{src}.jsonl"
        obs_file = ObservedSourceFile(
            boundary=FileBoundary(
                path=f"{base_dir}/{rel_name}",
                exists=True,
                size_bytes=len(raw_bytes),
                is_archive=is_archive,
            ),
            content=raw_bytes,
        )
        grouped.setdefault(active_path, []).append(obs_file)
    return grouped


@pytest.mark.asyncio
async def test_cross_layer_17_source_parity_eval_manifest_readiness_and_handles(tmp_path: Path) -> None:
    """S-P5: ALL 17 sources pass Group E validate_observation_line, Group H parse/verify_manifest_readiness & handles."""
    stand_m = build_stand_defaults("M")
    srv = next(s for s in stand_m.servers if s.host_name == "srv-1c")
    srv.history_state.host.window_days = 7
    srv.history_state.host.gpu_present = True
    srv.history_state.host.gpu_baseline_pct = 36.5
    srv.history_state.host.process_top = [
        ProcessHistoryEntry(name="postgres", cpu_pct=22.0, mem_rss_mb=512.0, disk_io_mb_s=6.0),
        ProcessHistoryEntry(name="rphost", cpu_pct=11.0, mem_rss_mb=256.0, disk_io_mb_s=2.0),
    ]
    srv.history_state.host.volumes = [
        VolumeHistoryEntry(
            mountpoint="/",
            device="/dev/vda1",
            capacity_gib=60.0,
            used_gib=30.0,
            growth_gib_per_day=1.5,
            history_days=14,
        )
    ]
    srv.history_state.host.dir_sizes = [
        DirSizeHistoryEntry(path="/backup/pg", size_mb=640.0, snapshot_hours_ago=1.0),
        DirSizeHistoryEntry(path="/var/log", size_mb=128.0, snapshot_hours_ago=1.0),
    ]
    srv.history_state.host.sched_jobs = [
        SchedJobHistoryEntry(
            name="backup_1c",
            schedule="0 2 * * *",
            command="/usr/local/bin/backup_1c.sh",
            timezone="Europe/Moscow",
            runs_count_7d=7,
            failed_runs_7d=0,
            last_run_hours_ago=4.0,
            last_duration_s=35.0,
            last_exit_code=0,
        ),
        SchedJobHistoryEntry(
            name="import_price",
            schedule="15 * * * *",
            command="/usr/local/bin/import_price.sh",
            timezone="Europe/Moscow",
            runs_count_7d=24,
            failed_runs_7d=1,
            last_run_hours_ago=1.0,
            last_duration_s=12.0,
            last_exit_code=1,
        ),
    ]
    srv.history_state.host.backup_dir = "/backup/pg"
    srv.history_state.host.backup_files = [
        BackupFileHistoryEntry(filename="buh_2026_12_10.dump", size_mb=400.0, age_hours=2.0),
        BackupFileHistoryEntry(filename="zup_2026_12_10.dump", size_mb=150.0, age_hours=6.0),
    ]
    srv.history_state.host.service_events = [
        ServiceEventHistoryEntry(unit="postgresql.service", transition="restarted", restarts=2, hours_ago=2.0)
    ]
    srv.history_state.host.auth_events = [
        AuthEventHistoryEntry(
            username="ops", source_ip="198.51.100.12", method="publickey", outcome="success", count=1, hours_ago=1.0
        )
    ]
    srv.history_state.host.log_errors = [
        LogErrorHistoryEntry(
            unit="postgresql.service", priority=2, count=3, first_hours_ago=3.0, last_hours_ago=1.0
        )
    ]
    srv.history_state.web.site = "1c-portal.local"
    srv.history_state.web.probe_target = "1c-portal.local"
    srv.history_state.web.probe_url = "http://127.0.0.1:8080/health"
    srv.history_state.web.error_events = [
        WebErrorHistoryEntry(status_code=503, count=4, top_url="/1c/hs/ping", first_hours_ago=2.0, last_hours_ago=0.5)
    ]
    srv.history_state.docker.container_resources = [
        DockerResourceHistoryEntry(container="acc-api", cpu_pct=18.5, mem_mb=384.0),
        DockerResourceHistoryEntry(container="acc-worker", cpu_pct=9.25, mem_mb=192.0),
    ]
    srv.history_state.docker.container_events = [
        DockerEventHistoryEntry(container="acc-worker", action="die", restarts=1, exit_code=137, hours_ago=1.0)
    ]

    anchor = datetime(2026, 12, 10, 14, 0, 0, tzinfo=UTC)
    bundle = build_host_history_bundle(srv, anchor, include_all_17_sources=True)
    assert bundle.manifest_json is not None
    manifest = ToolkitManifest.from_json(bundle.manifest_json)
    expected_17 = {spec.src for spec in ALL_17_SOURCES}
    assert set(manifest.active_sources) == expected_17

    # Layer 1 (Group E) & Layer 2a (Group H parse_observation_line): verify EVERY line across ALL 17 sources.
    parsed_by_src: dict[str, list[Any]] = {}
    for fname, content in bundle.files.items():
        expected_src = fname.split(".jsonl", 1)[0]
        for line_no, raw_ln in enumerate(content.splitlines(), start=1):
            if not raw_ln.strip():
                continue
            eval_res = validate_observation_line(raw_ln, expected_v="1", expected_src=expected_src)
            assert eval_res.valid, f"Group E rejected {fname}:{line_no}: {eval_res.errors}"
            assert eval_res.kind == SOURCES_BY_NAME[expected_src].kind

            obs, issue = parse_observation_line(raw_ln, line_number=line_no)
            assert issue is None, f"Group H rejected {fname}:{line_no}: {issue}"
            assert obs is not None
            assert obs.src == expected_src
            assert obs.kind == SOURCES_BY_NAME[expected_src].kind
            assert "installation_id" not in obs.tags
            parsed_by_src.setdefault(expected_src, []).append(obs)

    assert set(parsed_by_src) == expected_17

    # Layer 2b (Group H verify_manifest_readiness): ALL 17 manifest entries ready (0 missing, 0 blocked)!
    observed_files = _observed_files_for_manifest(bundle, manifest)
    readiness = verify_manifest_readiness(manifest, boundaries={}, files_by_path=observed_files)
    assert readiness.ready is True, f"Manifest readiness failed; missing={readiness.missing_entries}"
    assert readiness.missing_entries == ()
    assert readiness.blocked_entries == ()
    assert len(readiness.evidences) == len(manifest.entries)
    assert {ev.src for ev in readiness.evidences} == expected_17
    for ev in readiness.evidences:
        assert ev.kind == SOURCES_BY_NAME[ev.src].kind
    bf_ev = next(ev for ev in readiness.evidences if ev.src == "backup_files")
    assert bf_ev.kind == "snapshot"
    assert bf_ev.target == "/backup/pg"
    jobs_ev = next(ev for ev in readiness.evidences if ev.src == "jobs")
    assert jobs_ev.kind == "snapshot"

    # Layer 3 (Real Group H HandleExecutor Type-A handles return exact configured sandbox values)
    log_dir = _materialize_bundle(tmp_path, bundle)
    reader: Any = _LocalLogDirReader(log_dir)
    ctx = HostRuntimeContext(backup_paths=("/backup/pg",), clock=lambda: anchor)
    executor = HandleExecutor()
    win_24h = Window.from_datetimes(anchor - timedelta(hours=24), anchor)
    win_7d = Window.from_datetimes(anchor - timedelta(days=7), anchor)
    win_14d = Window.from_datetimes(anchor - timedelta(days=14), anchor)

    # host.sched_jobs (both jobs in canonical snapshot + runs)
    r_sched = await executor.execute("host.sched_jobs", {"window": win_7d}, reader, ctx)
    assert isinstance(r_sched, Observation)
    sched_payload: Any = r_sched.data[0]
    assert {j["job"] for j in sched_payload["scheduled_jobs"]} == {"backup_1c", "import_price"}
    assert len(sched_payload["runs"]) == 31

    # host.backup_files (exact sizes & mtimes from canonical files_json snapshot)
    r_bf = await executor.execute("host.backup_files", {}, reader, ctx)
    assert isinstance(r_bf, Observation)
    bf_data: Any = r_bf.data[0]
    assert bf_data["directory"] == "/backup/pg"
    assert bf_data["file_count"] == 2
    assert bf_data["files"][0]["name"] == "buh_2026_12_10.dump"
    assert bf_data["files"][0]["size_bytes"] == 400 * 1024 * 1024
    assert bf_data["files"][0]["mtime"] == "2026-12-10T12:00:00Z"
    assert bf_data["files"][1]["name"] == "zup_2026_12_10.dump"
    assert bf_data["files"][1]["size_bytes"] == 150 * 1024 * 1024
    assert bf_data["files"][1]["mtime"] == "2026-12-10T08:00:00Z"

    # host.dir_sizes (canonical dirs measurement with path & dir tags)
    r_dirs = await executor.execute("host.dir_sizes", {}, reader, ctx)
    assert isinstance(r_dirs, Observation)
    dirs_by_path = {row["path"]: row for row in r_dirs.data if isinstance(row, dict)}
    assert dirs_by_path["/backup/pg"]["size_bytes"] == 640 * 1024 * 1024
    assert dirs_by_path["/var/log"]["size_bytes"] == 128 * 1024 * 1024

    # docker.container_resources (canonical docker + docker_container_cpu/mem/blkio/net)
    r_cr = await executor.execute("docker.container_resources", {"window": win_24h}, reader, ctx)
    assert isinstance(r_cr, Observation)
    ctr_by_name: dict[str, Any] = {str(row["name"]): row for row in r_cr.data if isinstance(row, dict)}
    assert set(ctr_by_name) == {"acc-api", "acc-worker"}
    assert ctr_by_name["acc-api"]["cpu"]["avg_pct"] == 18.5
    assert ctr_by_name["acc-api"]["mem"]["avg_bytes"] == 384 * 1024 * 1024
    assert ctr_by_name["acc-api"]["blkio"]["read_bytes_per_sec"] > 0
    assert ctr_by_name["acc-api"]["net"]["tx_bytes_per_sec"] > 0
    assert ctr_by_name["acc-worker"]["cpu"]["avg_pct"] == 9.25
    assert ctr_by_name["acc-worker"]["mem"]["avg_bytes"] == 192 * 1024 * 1024

    # host.process_top across cpu, mem, disk_io, gpu (canonical Telegraf procstat fields)
    for res_kind, expected_top in (("cpu", "postgres"), ("mem", "postgres"), ("disk_io", "postgres"), ("gpu", "postgres")):
        r_pt = await executor.execute("host.process_top", {"window": win_24h, "resource": res_kind}, reader, ctx)
        assert isinstance(r_pt, Observation)
        top_row: Any = r_pt.data[0]
        assert top_row["process_name"] == expected_top
        if res_kind == "disk_io":
            assert top_row["bytes_per_sec"] > 0

    # host.volumes_usage (14d constant capacity -> exact forecast ~20.0 days)
    r_vol = await executor.execute("host.volumes_usage", {"window": win_14d}, reader, ctx)
    assert isinstance(r_vol, Observation)
    vol_row: Any = r_vol.data[0]
    assert vol_row["capacity_bytes"] == 60 * 1024**3
    assert vol_row["used_bytes"] == 30 * 1024**3
    assert 19.5 <= float(vol_row["forecast_days"]) <= 20.5


@pytest.mark.asyncio
async def test_empty_jobs_empty_and_multi_backup_dirs_and_failed_web_probe_parity(tmp_path: Path) -> None:
    """S-P5: verify empty jobs snapshot, empty & multi-dir backup_files snapshots, and failed web_probe w/o response_time."""
    anchor = datetime(2026, 12, 10, 15, 0, 0, tzinfo=UTC)
    win_24h = Window.from_datetimes(anchor - timedelta(hours=24), anchor)
    executor = HandleExecutor()

    # 1. Empty jobs snapshot + empty backup dir + failed connection web_probe (status_code=0, NO response_time)
    srv_empty = next(s for s in build_stand_defaults("M").servers if s.host_name == "web-01")
    srv_empty.history_state.host.sched_jobs = []
    srv_empty.history_state.host.backup_dir = "/var/backups/empty"
    srv_empty.history_state.host.backup_files = []
    srv_empty.history_state.web.probe_avg_latency_ms = 25.0
    srv_empty.history_state.web.probe_outages = [
        WebProbeOutageEntry(hours_ago=2.0, duration_minutes=15, status_code=0)
    ]

    bundle_empty = build_host_history_bundle(srv_empty, anchor, include_all_17_sources=True)
    assert bundle_empty.manifest_json is not None
    manifest_empty = ToolkitManifest.from_json(bundle_empty.manifest_json)

    # Check raw canonical snapshot records directly
    jobs_obs, jobs_issue = parse_observation_line(bundle_empty.files["jobs.jsonl"].strip())
    assert jobs_issue is None and jobs_obs is not None
    assert jobs_obs.name == "jobs"
    assert jobs_obs.kind == "snapshot"
    assert jobs_obs.fields == {"jobs_count": 0, "jobs_json": "[]", "snapshot_complete": True}
    assert validate_observation_line(bundle_empty.files["jobs.jsonl"].strip(), expected_v="1", expected_src="jobs").valid

    bf_obs, bf_issue = parse_observation_line(bundle_empty.files["backup_files.jsonl"].strip())
    assert bf_issue is None and bf_obs is not None
    assert bf_obs.name == "backup_files"
    assert bf_obs.kind == "snapshot"
    assert bf_obs.tags["path"] == "/var/backups/empty"
    assert bf_obs.tags["target"] == "/var/backups/empty"
    assert bf_obs.fields == {"status": "ok", "file_count": 0, "files_json": "[]", "total_bytes": 0}
    assert "latest_mtime" not in bf_obs.fields
    assert validate_observation_line(
        bundle_empty.files["backup_files.jsonl"].strip(), expected_v="1", expected_src="backup_files"
    ).valid

    # Check failed connection web_probe records omit response_time & pass both E and H validators
    wp_failed_no_rt = 0
    for fname, content in bundle_empty.files.items():
        if not fname.startswith("web_probe.jsonl"):
            continue
        for ln in content.splitlines():
            if not ln.strip():
                continue
            assert validate_observation_line(ln, expected_v="1", expected_src="web_probe").valid
            obs, issue = parse_observation_line(ln)
            assert issue is None and obs is not None
            if obs.fields.get("result_type") == "connection_failed":
                wp_failed_no_rt += 1
                assert "response_time" not in obs.fields
                assert "http_response_code" not in obs.fields
                assert obs.fields["result_code"] == 3
    assert wp_failed_no_rt >= 3

    # Manifest readiness MUST pass even with empty jobs, empty backup dir, and failed probes!
    readiness_empty = verify_manifest_readiness(
        manifest_empty, boundaries={}, files_by_path=_observed_files_for_manifest(bundle_empty, manifest_empty)
    )
    assert readiness_empty.ready is True

    # Real HandleExecutor readbacks for empty jobs, empty backup dir, and connection-failed web_probe
    empty_dir = _materialize_bundle(tmp_path / "empty_snaps", bundle_empty)
    ctx_empty = HostRuntimeContext(backup_paths=("/var/backups/empty",), clock=lambda: anchor)
    r_jobs_empty = await executor.execute(
        "host.sched_jobs", {"window": win_24h}, _LocalLogDirReader(empty_dir), ctx_empty  # type: ignore[arg-type]
    )
    assert isinstance(r_jobs_empty, Observation)
    jobs_row: Any = r_jobs_empty.data[0]
    assert jobs_row["schedule_snapshot_at"] is not None
    assert jobs_row["scheduled_jobs"] == []
    assert jobs_row["runs"] == []
    assert jobs_row["runs_coverage_complete"] is True

    r_bf_empty = await executor.execute(
        "host.backup_files", {}, _LocalLogDirReader(empty_dir), ctx_empty  # type: ignore[arg-type]
    )
    assert isinstance(r_bf_empty, Observation)
    bf_empty_row: Any = r_bf_empty.data[0]
    assert bf_empty_row["directory"] == "/var/backups/empty"
    assert bf_empty_row["file_count"] == 0
    assert bf_empty_row["files"] == []
    assert bf_empty_row["newest_file_mtime"] is None

    r_wp_fail = await executor.execute(
        "web.probes", {"window": win_24h}, _LocalLogDirReader(empty_dir), ctx_empty  # type: ignore[arg-type]
    )
    assert isinstance(r_wp_fail, Observation)
    wp_row: Any = r_wp_fail.data[0]
    assert wp_row["failed_probes"] == wp_failed_no_rt
    assert wp_row["failure_intervals"][0]["reasons"] == ["connection_failed"]
    # Successful probes had 25 ms latency; connection_failed probes omitted response_time so avg stays 25.0 ms!
    assert wp_row["avg_latency_ms"] == 25.0

    # 2. Multiple backup directories (primary /backup/pg populated + secondary /mnt/nas/pg populated)
    srv_multi = next(s for s in build_stand_defaults("M").servers if s.host_name == "srv-1c")
    srv_multi.history_state.host.backup_dir = "/backup/pg"
    srv_multi.history_state.host.backup_files = [
        BackupFileHistoryEntry(filename="local_buh.dump", size_mb=200.0, age_hours=3.0),
        BackupFileHistoryEntry(filename="/mnt/nas/pg/offsite_buh.dump", size_mb=512.0, age_hours=1.0),
    ]
    bundle_multi = build_host_history_bundle(srv_multi, anchor)
    assert bundle_multi.manifest_json is not None
    manifest_multi = ToolkitManifest.from_json(bundle_multi.manifest_json)
    assert manifest_multi.backup_dirs == ("/backup/pg", "/mnt/nas/pg")

    readiness_multi = verify_manifest_readiness(
        manifest_multi, boundaries={}, files_by_path=_observed_files_for_manifest(bundle_multi, manifest_multi)
    )
    assert readiness_multi.ready is True
    bf_targets = {ev.target for ev in readiness_multi.evidences if ev.src == "backup_files"}
    assert bf_targets == {"/backup/pg", "/mnt/nas/pg"}

    multi_dir = _materialize_bundle(tmp_path / "multi_backups", bundle_multi)
    ctx_multi = HostRuntimeContext(backup_paths=("/backup/pg", "/mnt/nas/pg"), clock=lambda: anchor)
    r_bf_multi = await executor.execute(
        "host.backup_files", {}, _LocalLogDirReader(multi_dir), ctx_multi  # type: ignore[arg-type]
    )
    assert isinstance(r_bf_multi, Observation)
    by_dir: dict[str, Any] = {str(row["directory"]): row for row in r_bf_multi.data if isinstance(row, dict)}
    assert set(by_dir) == {"/backup/pg", "/mnt/nas/pg"}
    assert by_dir["/backup/pg"]["file_count"] == 1
    assert by_dir["/backup/pg"]["files"][0]["name"] == "local_buh.dump"
    assert by_dir["/backup/pg"]["files"][0]["size_bytes"] == 200 * 1024 * 1024
    assert by_dir["/mnt/nas/pg"]["file_count"] == 1
    assert by_dir["/mnt/nas/pg"]["files"][0]["name"] == "offsite_buh.dump"
    assert by_dir["/mnt/nas/pg"]["files"][0]["size_bytes"] == 512 * 1024 * 1024


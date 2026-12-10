"""S-P2-T06, S-P2-T07, S-P2-T08: 17 Type-A sources, real Group H history.py readbacks, backup sync & 6 LoggerModes."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from stackhand.app.production import extract_backup_dirs_from_passport
from stackhand.eval.history_gen import (
    MOSCOW_TZ,
    check_retention_compliance,
    validate_observation_line,
)
from stackhand.handles import (
    ALL_17_SOURCES,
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
    parse_observation_stream,
)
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
    coverage_count = 0
    total_lines = 0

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
            seen_sources.add(obs.src)
            if obs.is_coverage:
                coverage_count += 1
                if obs.coverage_state in ("open", "advance"):
                    assert obs.coverage_position is not None and obs.coverage_position.strip()

    assert seen_sources == expected_17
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

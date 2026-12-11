"""S05. Generator for all 17 Type-A observation sources, canonical manifest.json, and backup passport sync."""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from stackhand.app.production import extract_backup_dirs_from_passport
from stackhand.eval.history_gen import (
    EVENT_SOURCES,
    METRIC_SOURCES,
    MOSCOW_TZ,
    SNAPSHOT_SOURCES,
    make_auth_event_record,
    make_coverage_record,
    moscow_scheduled_times,
    plan_rotated_files,
    validate_observation_line,
)
from stackhand.handles.catalog import normalize_tags
from stackhand.handles.profiles import (
    ALL_17_SOURCES,
    DEFAULT_LOG_DIR,
    DEFAULT_WATCHED_DIRS,
    SOURCES_BY_NAME,
    HostObservationProfile,
    WebLogFormat,
    WebProbeTargetSpec,
    WebSiteLogSpec,
    build_toolkit_manifest,
)
from stackhand.sandbox.models import (
    BackupFileHistoryEntry,
    DirSizeHistoryEntry,
    DockerEventHistoryEntry,
    DockerResourceHistoryEntry,
    ProcessHistoryEntry,
    ResourcePeakEvent,
    SchedJobHistoryEntry,
    ServerSandboxConfig,
    VolumeHistoryEntry,
    WebErrorHistoryEntry,
)

TelegrafAction = Literal["stop", "start"]

_BACKUP_CLAUSE_RE = re.compile(r"(?:бэкап|резервн|backup|дамп|dump|nas)", re.IGNORECASE)
_POSIX_PATH_RE = re.compile(r"(?<![A-Za-z0-9_.\-/])(/[A-Za-z0-9_.\-/]+)")
_RU_BACKUP_PATHS_PHRASE_RE = re.compile(r"(?i)(пут[ьи]\s+бэкап\w*\s*:\s*)([^;.\n]+)")
_SYSTEM_NON_BACKUP_PREFIXES = ("/etc", "/usr", "/var/log", "/proc", "/sys", "/dev")
_DAILY_CRON_RE = re.compile(r"^(\d{1,2})\s+(\d{1,2})\s+\*\s+\*\s+\*$")
_HOURLY_CRON_RE = re.compile(r"^(\d{1,2})\s+\*\s+\*\s+\*\s+\*$")

_GIB = 1024**3
_MIB = 1024**2
_DEFAULT_MEM_TOTAL_BYTES = 4 * _GIB
_STEP_5M = 300
_STEP_1H = 3600


@dataclass(frozen=True)
class HistoryBundle:
    """Generated ``/var/log/stackhand`` JSONL files, ``manifest.json``, and logger deployment instructions."""

    files: dict[str, str]
    manifest_json: str | None
    permission_denied_paths: tuple[str, ...]
    remove_toolkit: bool
    telegraf_action: TelegrafAction
    active_sources: tuple[str, ...]
    anchor_utc: str


def _normalize_dir_path(path: str) -> str:
    cleaned = re.sub(r"/{2,}", "/", path.strip())
    return cleaned.rstrip("/") or "/"


def _rewrite_backup_clauses(text: str, new_backup_dir: str) -> tuple[str, bool]:
    """Replace non-system POSIX paths inside backup-related clauses with ``new_backup_dir``."""
    replaced_any = False

    if _RU_BACKUP_PATHS_PHRASE_RE.search(text):
        text = _RU_BACKUP_PATHS_PHRASE_RE.sub(f"путь бэкапов: {new_backup_dir}", text)
        return text, True

    parts = re.split(r"([\n;]+|(?<=[.!?])\s+)", text)
    out_parts: list[str] = []
    for idx, part in enumerate(parts):
        if idx % 2 == 1:
            out_parts.append(part)
            continue
        if not _BACKUP_CLAUSE_RE.search(part):
            out_parts.append(part)
            continue

        inserted_in_clause = False

        def _replace_match(m: re.Match[str]) -> str:
            nonlocal replaced_any, inserted_in_clause
            raw_path = m.group(1).rstrip(".,;:!?)\"'»")
            trailing = m.group(1)[len(raw_path) :]
            if raw_path.startswith(_SYSTEM_NON_BACKUP_PREFIXES):
                return m.group(0)
            replaced_any = True
            if inserted_in_clause:
                return trailing
            inserted_in_clause = True
            return f"{new_backup_dir}{trailing}"

        updated_part = _POSIX_PATH_RE.sub(_replace_match, part)
        updated_part = re.sub(r",\s*(?=[.;]|$)", "", updated_part)
        out_parts.append(updated_part)

    return "".join(out_parts), replaced_any


def sync_backup_path_with_passport(server: ServerSandboxConfig) -> ServerSandboxConfig:
    """Synchronize configured backup directory into ``passport.tags_full_desc["host"]``.

    - When ``history_state.sync_backup_path_with_passport`` is ``True`` and a backup directory is
      configured (``history_state.host.backup_dir`` or ``live_state.host.backup_target_dir``),
      updates ``passport.tags_full_desc["host"]`` (and any conflicting backup clause in
      ``passport.full_desc``) so real ``extract_backup_dirs_from_passport`` extracts the exact
      configured directory.
    - When ``sync_backup_path_with_passport`` is ``False``, returns an unchanged deep copy so
      intentional passport-vs-disk mismatches can be tested.
    """
    cloned = server.model_copy(deep=True)
    if not cloned.history_state.sync_backup_path_with_passport:
        return cloned

    raw_backup_dir = cloned.history_state.host.backup_dir or cloned.live_state.host.backup_target_dir
    if not raw_backup_dir:
        return cloned

    clean_dir = _normalize_dir_path(raw_backup_dir)
    tags_full = dict(cloned.passport.tags_full_desc)

    # Rewrite conflicting backup path mentions in full_desc if any exist.
    if cloned.passport.full_desc:
        full_extracted = extract_backup_dirs_from_passport(cloned.passport.full_desc)
        if full_extracted and full_extracted != (clean_dir,):
            rewritten_full, _ = _rewrite_backup_clauses(cloned.passport.full_desc, clean_dir)
            cloned.passport.full_desc = rewritten_full

    # Update other tags' full descriptions only if they contain conflicting backup paths.
    for tag_key, tag_val in list(tags_full.items()):
        if tag_key == "host":
            continue
        other_extracted = extract_backup_dirs_from_passport("", {tag_key: tag_val})
        if other_extracted and other_extracted != (clean_dir,):
            rewritten_other, _ = _rewrite_backup_clauses(tag_val, clean_dir)
            tags_full[tag_key] = rewritten_other

    # Authoritatively update tags_full_desc["host"].
    host_desc = tags_full.get("host", "").strip()
    if host_desc:
        updated_host, replaced = _rewrite_backup_clauses(host_desc, clean_dir)
        if not replaced:
            sep = " " if updated_host.endswith((".", ";")) else "; "
            updated_host = f"{updated_host}{sep}путь бэкапов: {clean_dir}."
        tags_full["host"] = updated_host
    else:
        tags_full["host"] = f"Хост {cloned.host_name}; путь бэкапов: {clean_dir}."

    cloned.passport.tags_full_desc = tags_full
    return cloned


def _as_utc_anchor(dt: datetime) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        return dt.replace(tzinfo=UTC, microsecond=0)
    return dt.astimezone(UTC).replace(microsecond=0)


def _canonical_kind(src: str) -> str:
    """Return canonical ``tags.kind`` for ``src`` directly from Group H ``SOURCES_BY_NAME``."""
    return SOURCES_BY_NAME[src].kind


def _dump_validated_line(record: dict[str, Any], *, expected_src: str) -> str:
    """Serialize one JSONL observation line after verifying ``validate_observation_line``."""
    # Invariant: NEVER emit tags.installation_id on synthetic observations.
    tags = record.get("tags")
    if isinstance(tags, dict) and "installation_id" in tags:
        raise ValueError(f"Synthetic observation for {expected_src!r} must omit tags.installation_id.")

    val = validate_observation_line(record, expected_v="1", expected_src=expected_src)
    if not val.valid:
        raise ValueError(f"Invalid synthetic observation for {expected_src!r}: {val.errors}")
    return json.dumps(record, ensure_ascii=False, separators=(",", ":"))


def _periodic_timestamps(start_epoch: int, end_epoch: int, step_s: int) -> list[int]:
    """Build chronological timestamps at ``end_epoch - 30 - k*step_s`` covering ``[start_epoch, end_epoch)``."""
    last_ts = end_epoch - 30
    if last_ts <= 0:
        return []
    lower_bound = start_epoch - step_s
    points: list[int] = []
    cur = last_ts
    while cur >= lower_bound and cur > 0:
        points.append(cur)
        cur -= step_s
    points.reverse()
    return points


def _peak_intervals(
    peaks: Sequence[ResourcePeakEvent],
    *,
    anchor_epoch: int,
    end_epoch: int,
    step_s: int,
) -> list[tuple[int, int, float, str]]:
    """Convert relative ``ResourcePeakEvent`` specs into ``(start_ts, end_ts, peak_pct, process_name)``."""
    intervals: list[tuple[int, int, float, str]] = []
    for peak in peaks:
        p_end = min(end_epoch - 30, anchor_epoch - round(peak.hours_ago * 3600))
        dur_s = max(step_s, int(peak.duration_minutes) * 60)
        p_start = p_end - dur_s
        if p_end > 0 and p_start > 0:
            intervals.append((p_start, p_end, float(peak.peak_pct), peak.process_name))
    return intervals


def _value_with_peaks(
    ts: int,
    baseline: float,
    peaks: Sequence[tuple[int, int, float, str]],
) -> float:
    val = baseline
    for p_start, p_end, peak_pct, _proc in peaks:
        if p_start <= ts <= p_end:
            val = max(val, peak_pct)
    return max(0.0, min(100.0, val))


def _build_coverage_chain(
    *,
    src: str,
    start_epoch: int,
    end_epoch: int,
    pos_prefix: str,
    site: str | None = None,
    input_id: str | None = None,
    step_s: int = _STEP_1H,
) -> list[dict[str, Any]]:
    """Build contiguous ``open`` -> hourly ``advance`` coverage records with non-empty ``fields.position``."""
    if end_epoch <= start_epoch:
        return [
            make_coverage_record(
                src=src,
                state="open",
                cov_from=start_epoch,
                cov_through=start_epoch,
                position=f"{pos_prefix}@0",
                site=site,
                input_id=input_id,
                timestamp=start_epoch,
            )
        ]

    records: list[dict[str, Any]] = [
        make_coverage_record(
            src=src,
            state="open",
            cov_from=start_epoch,
            cov_through=start_epoch,
            position=f"{pos_prefix}@0",
            site=site,
            input_id=input_id,
            timestamp=start_epoch,
        )
    ]
    cursor = start_epoch
    idx = 1
    while cursor < end_epoch:
        nxt = min(end_epoch, cursor + step_s)
        records.append(
            make_coverage_record(
                src=src,
                state="advance",
                cov_from=cursor,
                cov_through=nxt,
                position=f"{pos_prefix}@{idx}",
                site=site,
                input_id=input_id,
                timestamp=nxt,
            )
        )
        cursor = nxt
        idx += 1
    return records


def _merge_event_and_coverage(
    coverage_records: Sequence[dict[str, Any]],
    domain_records: Sequence[dict[str, Any]],
    *,
    src: str,
) -> list[str]:
    combined: list[tuple[int, int, dict[str, Any]]] = []
    for rec in coverage_records:
        order = 0 if rec["fields"].get("state") == "open" else 2
        combined.append((int(rec["timestamp"]), order, rec))
    for rec in domain_records:
        combined.append((int(rec["timestamp"]), 1, rec))
    combined.sort(key=lambda item: (item[0], item[1]))
    return [_dump_validated_line(item[2], expected_src=src) for item in combined]


def _stable_pid(host_name: str, proc_name: str, index: int) -> int:
    digest = hashlib.sha256(f"{host_name}:{proc_name}:{index}".encode()).hexdigest()
    return 1000 + (int(digest[:6], 16) % 28000)


def _stable_container_id(host_name: str, container_name: str) -> str:
    return hashlib.sha256(f"ctr:{host_name}:{container_name}".encode()).hexdigest()[:12]


def _scheduled_run_times(
    job: SchedJobHistoryEntry,
    *,
    anchor_utc: datetime,
    window_start_epoch: int,
    end_epoch: int,
    window_days: int,
) -> list[int]:
    """Compute chronological Unix UTC run start timestamps respecting ``Europe/Moscow`` cron schedules."""
    target_count = int(job.runs_count_7d)
    if target_count <= 0:
        return []

    sched = job.schedule.strip()
    m_daily = _DAILY_CRON_RE.match(sched)
    m_hourly = _HOURLY_CRON_RE.match(sched)

    candidates: list[int] = []
    if m_daily is not None:
        minute = int(m_daily.group(1))
        hour = int(m_daily.group(2))
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            dts = moscow_scheduled_times(
                anchor_utc,
                hour=hour,
                minute=minute,
                days_back=max(window_days, target_count),
            )
            candidates = [
                int(dt.timestamp())
                for dt in dts
                if window_start_epoch <= int(dt.timestamp()) < end_epoch
            ]
    elif m_hourly is not None:
        minute = int(m_hourly.group(1))
        if 0 <= minute <= 59:
            end_msk = datetime.fromtimestamp(end_epoch, tz=UTC).astimezone(MOSCOW_TZ)
            cur_msk = end_msk.replace(minute=minute, second=0, microsecond=0)
            if int(cur_msk.astimezone(UTC).timestamp()) >= end_epoch:
                cur_msk -= timedelta(hours=1)
            for _ in range(max(target_count + 2, window_days * 24)):
                ts = int(cur_msk.astimezone(UTC).timestamp())
                if ts < window_start_epoch:
                    break
                if ts < end_epoch:
                    candidates.append(ts)
                cur_msk -= timedelta(hours=1)
            candidates.reverse()

    if len(candidates) >= target_count:
        return candidates[-target_count:]

    # Fallback / supplement: anchor most recent run at last_run_hours_ago and space backwards in window.
    anchor_epoch = int(anchor_utc.timestamp())
    last_ts = min(end_epoch - 60, anchor_epoch - round(job.last_run_hours_ago * 3600))
    if last_ts < window_start_epoch:
        last_ts = max(window_start_epoch + 60, end_epoch - 60)

    if target_count == 1:
        return [last_ts] if window_start_epoch <= last_ts < end_epoch else []

    span = max(target_count * 60, last_ts - window_start_epoch)
    spacing = max(60, span // target_count)
    out = [last_ts - i * spacing for i in range(target_count)]
    out.reverse()
    return [t for t in out if window_start_epoch <= t < end_epoch]


def _resolve_backup_dirs_and_files(
    server: ServerSandboxConfig,
    *,
    effective_backup_dir: str | None,
    anchor_epoch: int,
    is_empty_mode: bool,
    include_all_17_sources: bool,
) -> tuple[tuple[str, ...], dict[str, list[dict[str, Any]]]]:
    """Group configured backup files into canonical per-directory snapshots (handling empty & multi-dir)."""
    host_hist = server.history_state.host
    entries = list(host_hist.backup_files)
    if include_all_17_sources and not entries and not is_empty_mode and host_hist.backup_dir is None:
        entries = [BackupFileHistoryEntry(filename="daily_latest.dump", size_mb=128.0, age_hours=4.0)]

    by_dir: dict[str, list[dict[str, Any]]] = {}
    if effective_backup_dir is not None:
        by_dir[effective_backup_dir] = []

    if not is_empty_mode:
        for bentry in entries:
            raw_fname = bentry.filename.strip()
            if not raw_fname:
                continue
            size_bytes = max(0, round(float(bentry.size_mb) * _MIB))
            mtime = max(1, anchor_epoch - round(float(bentry.age_hours) * 3600))

            if raw_fname.startswith("/"):
                full_path = _normalize_dir_path(raw_fname)
                if effective_backup_dir is not None:
                    prefix = "/" if effective_backup_dir == "/" else f"{effective_backup_dir}/"
                    if full_path.startswith(prefix):
                        bdir = effective_backup_dir
                        rel_name = full_path[len(prefix) :] or posixpath.basename(full_path)
                    else:
                        bdir = _normalize_dir_path(posixpath.dirname(full_path))
                        rel_name = posixpath.basename(full_path)
                else:
                    bdir = _normalize_dir_path(posixpath.dirname(full_path))
                    rel_name = posixpath.basename(full_path)
            else:
                if effective_backup_dir is None:
                    continue
                bdir = effective_backup_dir
                rel_name = re.sub(r"/{2,}", "/", raw_fname.lstrip("/"))
                full_path = f"/{rel_name}" if bdir == "/" else f"{bdir}/{rel_name}"

            by_dir.setdefault(bdir, []).append(
                {
                    "name": rel_name,
                    "path": full_path,
                    "size_bytes": int(size_bytes),
                    "mtime": int(mtime),
                }
            )

    ordered_dirs: list[str] = []
    if effective_backup_dir is not None and effective_backup_dir in by_dir:
        ordered_dirs.append(effective_backup_dir)
    for bdir in sorted(by_dir):
        if bdir not in ordered_dirs:
            ordered_dirs.append(bdir)

    for bdir in ordered_dirs:
        by_dir[bdir].sort(key=lambda item: (-int(item["mtime"]), str(item["name"])))

    return tuple(ordered_dirs), by_dir


def _build_manifest_for_server(
    server: ServerSandboxConfig,
    *,
    effective_backup_dirs: Sequence[str],
    active_srcs: set[str],
    log_dir: str = DEFAULT_LOG_DIR,
) -> str:
    """Build canonical Group H ``ToolkitManifest`` JSON for ``/etc/stackhand/manifest.json``."""
    raw_tags = list(server.passport.tags) if server.passport.tags else ["host"]
    if "host" not in raw_tags:
        raw_tags.insert(0, "host")
    if ("web_errors" in active_srcs or "web_probe" in active_srcs) and "web" not in normalize_tags(raw_tags):
        raw_tags.append("web")
    if (
        "container_resources" in active_srcs or "container_events" in active_srcs
    ) and "docker" not in normalize_tags(raw_tags):
        raw_tags.append("docker")

    host_hist = server.history_state.host
    web_hist = server.history_state.web
    web_live = server.live_state.web

    watched_dirs = tuple(
        dict.fromkeys(
            [_normalize_dir_path(entry.path) for entry in host_hist.dir_sizes] or list(DEFAULT_WATCHED_DIRS)
        )
    )
    backup_dirs: tuple[str, ...] = tuple(dict.fromkeys(_normalize_dir_path(d) for d in effective_backup_dirs))

    web_logs: tuple[WebSiteLogSpec, ...] = ()
    web_probes: tuple[WebProbeTargetSpec, ...] = ()
    if "web" in normalize_tags(raw_tags):
        log_fmt: WebLogFormat = "apache_access" if web_live.server_type == "apache" else "nginx_access"
        web_logs = (
            WebSiteLogSpec(
                site=web_hist.site,
                input_id=f"{web_hist.site}:access",
                path=web_live.access_log_path,
                log_format=log_fmt,
            ),
        )
        probe_url = web_hist.probe_url or web_live.probe_url or f"http://127.0.0.1:{web_live.listen_port}/"
        web_probes = (
            WebProbeTargetSpec(
                site=web_hist.site,
                target=web_hist.probe_target,
                url=probe_url,
            ),
        )

    gpu_status: Literal["absent", "nvidia"] = "nvidia" if "gpu" in active_srcs else "absent"
    profile = HostObservationProfile(
        tags=tuple(raw_tags),
        has_block_devices="diskio" in active_srcs,
        gpu_status=gpu_status,
        watched_dirs=watched_dirs,
        has_scheduler="jobs" in active_srcs,
        has_job_runs_source="job_runs" in active_srcs,
        backup_dirs=backup_dirs,
        has_services_source="services" in active_srcs,
        has_auth_source="auth" in active_srcs,
        has_log_errors_source="log_errors" in active_srcs,
        web_error_logs=web_logs,
        web_probe_targets=web_probes,
        docker_available=("docker" in normalize_tags(raw_tags)),
    )
    manifest = build_toolkit_manifest(profile, log_dir=log_dir)
    return manifest.to_json()


def _resolve_active_sources(
    server: ServerSandboxConfig,
    *,
    has_backup_dirs: bool,
    include_all_17_sources: bool,
) -> tuple[str, ...]:
    if include_all_17_sources:
        return tuple(spec.src for spec in ALL_17_SOURCES)

    normalized_tags = normalize_tags(server.passport.tags or ["host"])
    host_hist = server.history_state.host
    web_hist = server.history_state.web
    docker_hist = server.history_state.docker

    active: list[str] = [
        "cpu",
        "mem",
        "diskio",
    ]
    if host_hist.gpu_present:
        active.append("gpu")
    active.extend(["process", "volumes", "dirs", "jobs", "job_runs"])
    if has_backup_dirs:
        active.append("backup_files")
    active.extend(["services", "auth", "log_errors"])

    include_web = (
        "web" in normalized_tags
        or server.live_state.web.enabled
        or bool(web_hist.error_events)
        or bool(web_hist.probe_outages)
    )
    if include_web:
        active.extend(["web_errors", "web_probe"])

    include_docker = (
        "docker" in normalized_tags
        or server.live_state.docker.enabled
        or bool(docker_hist.container_resources)
        or bool(docker_hist.container_events)
    )
    if include_docker:
        active.extend(["container_resources", "container_events"])

    return tuple(active)


def build_host_history_bundle(
    server: ServerSandboxConfig,
    apply_started_at: datetime,
    *,
    include_all_17_sources: bool = False,
    log_dir: str = DEFAULT_LOG_DIR,
) -> HistoryBundle:
    """Generate all applicable (or all 17) Type-A JSONL sources and ``manifest.json`` for one host.

    Anchored strictly to ``apply_started_at`` (UTC for windows, ``Europe/Moscow`` for cron schedules),
    respecting retention caps (7 for ``process``/``container_resources``, 31 for others), omitting
    ``tags.installation_id``, and handling all 6 ``LoggerMode`` modes.
    """
    anchor_utc = _as_utc_anchor(apply_started_at)
    anchor_iso = anchor_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    hist = server.history_state
    mode = hist.logger_mode

    if mode == "absent":
        return HistoryBundle(
            files={},
            manifest_json=None,
            permission_denied_paths=(),
            remove_toolkit=True,
            telegraf_action="stop",
            active_sources=(),
            anchor_utc=anchor_iso,
        )

    host_name = server.host_name
    host_hist = hist.host
    web_hist = hist.web
    docker_hist = hist.docker

    anchor_epoch = int(anchor_utc.timestamp())
    if mode == "stale":
        effective_end_utc = anchor_utc - timedelta(hours=float(hist.stale_hours))
    else:
        effective_end_utc = anchor_utc
    end_epoch = int(effective_end_utc.timestamp())

    is_empty_mode = mode == "empty"

    effective_backup_dir = (
        _normalize_dir_path(host_hist.backup_dir)
        if host_hist.backup_dir
        else (
            _normalize_dir_path(server.live_state.host.backup_target_dir)
            if server.live_state.host.backup_target_dir
            else ("/backup/pg" if include_all_17_sources else None)
        )
    )
    effective_backup_dirs, backup_files_by_dir = _resolve_backup_dirs_and_files(
        server,
        effective_backup_dir=effective_backup_dir,
        anchor_epoch=anchor_epoch,
        is_empty_mode=is_empty_mode,
        include_all_17_sources=include_all_17_sources,
    )

    active_sources = _resolve_active_sources(
        server,
        has_backup_dirs=bool(effective_backup_dirs),
        include_all_17_sources=include_all_17_sources,
    )
    active_set = set(active_sources)

    window_days = max(1, min(31, int(host_hist.window_days)))
    window_start_epoch = int((anchor_utc - timedelta(days=window_days)).timestamp())
    if end_epoch <= window_start_epoch:
        window_start_epoch = end_epoch - 86_400

    # Enforce 7-day ceiling on high-volume sources (process, container_resources) so 0 archives drop.
    short_window_days = min(window_days, 7)
    short_start_epoch = int((anchor_utc - timedelta(days=short_window_days)).timestamp())
    if end_epoch <= short_start_epoch:
        short_start_epoch = end_epoch - 86_400

    raw_lines_by_src: dict[str, list[str]] = {}

    cpu_peaks = _peak_intervals(host_hist.cpu_peaks, anchor_epoch=anchor_epoch, end_epoch=end_epoch, step_s=_STEP_5M)
    mem_peaks = _peak_intervals(host_hist.mem_peaks, anchor_epoch=anchor_epoch, end_epoch=end_epoch, step_s=_STEP_5M)
    diskio_peaks = _peak_intervals(
        host_hist.diskio_peaks, anchor_epoch=anchor_epoch, end_epoch=end_epoch, step_s=_STEP_5M
    )

    ts_5m = _periodic_timestamps(window_start_epoch, end_epoch, _STEP_5M)
    ts_5m_short = _periodic_timestamps(short_start_epoch, end_epoch, _STEP_5M)

    # 1. cpu
    if "cpu" in active_set:
        if is_empty_mode:
            raw_lines_by_src["cpu"] = []
        else:
            cpu_lines: list[str] = []
            for ts in ts_5m:
                active_pct = _value_with_peaks(ts, host_hist.cpu_baseline_pct, cpu_peaks)
                idle_pct = max(0.0, min(100.0, 100.0 - active_pct))
                rec = {
                    "name": "cpu",
                    "tags": {
                        "cpu": "cpu-total",
                        "host": host_name,
                        "kind": _canonical_kind("cpu"),
                        "src": "cpu",
                        "v": "1",
                    },
                    "fields": {
                        "usage_idle": round(idle_pct, 2),
                        "usage_active": round(active_pct, 2),
                    },
                    "timestamp": ts,
                }
                cpu_lines.append(_dump_validated_line(rec, expected_src="cpu"))
            raw_lines_by_src["cpu"] = cpu_lines

    # 2. mem
    if "mem" in active_set:
        if is_empty_mode:
            raw_lines_by_src["mem"] = []
        else:
            mem_lines: list[str] = []
            total_b = _DEFAULT_MEM_TOTAL_BYTES
            for ts in ts_5m:
                used_pct = _value_with_peaks(ts, host_hist.mem_baseline_pct, mem_peaks)
                used_b = round(total_b * (used_pct / 100.0))
                avail_b = max(0, total_b - used_b)
                rec = {
                    "name": "mem",
                    "tags": {
                        "host": host_name,
                        "kind": _canonical_kind("mem"),
                        "src": "mem",
                        "v": "1",
                    },
                    "fields": {
                        "total": total_b,
                        "used": used_b,
                        "available": avail_b,
                        "free": avail_b,
                        "used_percent": round(used_pct, 2),
                        "available_percent": round(max(0.0, 100.0 - used_pct), 2),
                    },
                    "timestamp": ts,
                }
                mem_lines.append(_dump_validated_line(rec, expected_src="mem"))
            raw_lines_by_src["mem"] = mem_lines

    # 3. diskio (cumulative io_time ms counter)
    if "diskio" in active_set:
        if is_empty_mode:
            raw_lines_by_src["diskio"] = []
        else:
            dio_lines: list[str] = []
            io_time_ms = 100_000
            read_bytes = 10_000_000
            write_bytes = 5_000_000
            reads = 1000
            writes = 500
            prev_ts: int | None = None
            for ts in ts_5m:
                busy_pct = _value_with_peaks(ts, host_hist.diskio_baseline_pct, diskio_peaks)
                if prev_ts is not None:
                    dt_s = max(1, ts - prev_ts)
                    io_time_ms += round(busy_pct * dt_s * 10.0)
                    read_bytes += round(busy_pct * dt_s * 4096)
                    write_bytes += round(busy_pct * dt_s * 2048)
                    reads += max(1, round(busy_pct * 2))
                    writes += max(1, round(busy_pct))
                prev_ts = ts
                rec = {
                    "name": "diskio",
                    "tags": {
                        "name": "vda",
                        "host": host_name,
                        "kind": _canonical_kind("diskio"),
                        "src": "diskio",
                        "v": "1",
                    },
                    "fields": {
                        "io_time": io_time_ms,
                        "weighted_io_time": io_time_ms,
                        "read_bytes": read_bytes,
                        "write_bytes": write_bytes,
                        "reads": reads,
                        "writes": writes,
                    },
                    "timestamp": ts,
                }
                dio_lines.append(_dump_validated_line(rec, expected_src="diskio"))
            raw_lines_by_src["diskio"] = dio_lines

    # 4. gpu
    if "gpu" in active_set:
        if is_empty_mode:
            raw_lines_by_src["gpu"] = []
        else:
            gpu_lines: list[str] = []
            gpu_pct = round(float(host_hist.gpu_baseline_pct), 2)
            for ts in ts_5m:
                rec = {
                    "name": "nvidia_smi",
                    "tags": {
                        "index": "0",
                        "host": host_name,
                        "kind": _canonical_kind("gpu"),
                        "src": "gpu",
                        "v": "1",
                    },
                    "fields": {
                        "utilization_gpu": gpu_pct,
                        "utilization_memory": round(min(100.0, gpu_pct * 0.8), 2),
                        "memory_total": 49152,
                        "memory_used": round(49152 * (gpu_pct / 100.0)),
                    },
                    "timestamp": ts,
                }
                gpu_lines.append(_dump_validated_line(rec, expected_src="gpu"))
            raw_lines_by_src["gpu"] = gpu_lines

    # 5. process (max 7 archives retention, correlated with cpu/mem/diskio peaks)
    if "process" in active_set:
        if is_empty_mode:
            raw_lines_by_src["process"] = []
        else:
            proc_entries = list(host_hist.process_top)
            known_names = {p.name for p in proc_entries}
            for _s, _e, _pct, pname in (*cpu_peaks, *mem_peaks, *diskio_peaks):
                if pname not in known_names:
                    proc_entries.append(
                        ProcessHistoryEntry(name=pname, cpu_pct=3.0, mem_rss_mb=128.0, disk_io_mb_s=0.5)
                    )
                    known_names.add(pname)
            if not proc_entries:
                proc_entries = [
                    ProcessHistoryEntry(name="systemd", cpu_pct=1.5, mem_rss_mb=48.0, disk_io_mb_s=0.1)
                ]

            proc_meta: list[tuple[ProcessHistoryEntry, int, int]] = []
            for idx, entry in enumerate(proc_entries):
                pid = _stable_pid(host_name, entry.name, idx)
                created_at = max(1, short_start_epoch - 3600 - idx * 60) * 1_000_000_000
                proc_meta.append((entry, pid, created_at))

            proc_counters: dict[int, list[int]] = {pid: [0, 0] for _, pid, _ in proc_meta}
            proc_lines: list[str] = []
            prev_proc_ts: int | None = None
            for ts in ts_5m_short:
                dt_s = (ts - prev_proc_ts) if prev_proc_ts is not None else _STEP_5M
                prev_proc_ts = ts
                for entry, pid, created_at in proc_meta:
                    p_cpu = float(entry.cpu_pct)
                    p_rss_b = round(float(entry.mem_rss_mb) * _MIB)
                    p_io_mb_s = float(entry.disk_io_mb_s)

                    for s, e, peak_pct, pname in cpu_peaks:
                        if s <= ts <= e and pname == entry.name:
                            p_cpu = max(p_cpu, round(peak_pct * 0.85, 2))
                    for s, e, peak_pct, pname in mem_peaks:
                        if s <= ts <= e and pname == entry.name:
                            p_rss_b = max(p_rss_b, round(_DEFAULT_MEM_TOTAL_BYTES * (peak_pct / 100.0) * 0.6))
                    for s, e, peak_pct, pname in diskio_peaks:
                        if s <= ts <= e and pname == entry.name:
                            p_io_mb_s = max(p_io_mb_s, round(peak_pct * 0.8, 2))

                    delta_total = round(p_io_mb_s * _MIB * max(1, dt_s))
                    delta_r = round(delta_total * 0.6)
                    delta_w = delta_total - delta_r
                    proc_counters[pid][0] += delta_r
                    proc_counters[pid][1] += delta_w

                    fields: dict[str, Any] = {
                        "pid": pid,
                        "created_at": created_at,
                        "cpu_usage": round(p_cpu, 2),
                        "memory_rss": p_rss_b,
                        "disk_read_bytes": proc_counters[pid][0],
                        "disk_write_bytes": proc_counters[pid][1],
                    }
                    if "gpu" in active_set:
                        fields["gpu_usage"] = round(float(host_hist.gpu_baseline_pct), 2)

                    rec = {
                        "name": "procstat",
                        "tags": {
                            "process_name": entry.name,
                            "host": host_name,
                            "kind": _canonical_kind("process"),
                            "src": "process",
                            "v": "1",
                        },
                        "fields": fields,
                        "timestamp": ts,
                    }
                    proc_lines.append(_dump_validated_line(rec, expected_src="process"))
            raw_lines_by_src["process"] = proc_lines

    # 6. volumes (14d hourly, constant capacity, exact growth_gib_per_day -> forecast_days)
    if "volumes" in active_set:
        if is_empty_mode:
            raw_lines_by_src["volumes"] = []
        else:
            volumes = list(host_hist.volumes) or [
                VolumeHistoryEntry(
                    mountpoint="/",
                    device="/dev/vda1",
                    capacity_gib=40.0,
                    used_gib=15.0,
                    growth_gib_per_day=0.1,
                    history_days=14,
                )
            ]
            vol_records: list[tuple[int, str, dict[str, Any]]] = []
            for vol in volumes:
                vol_days = max(1, min(31, int(vol.history_days)))
                vol_start = int((anchor_utc - timedelta(days=vol_days)).timestamp())
                if end_epoch <= vol_start:
                    vol_start = end_epoch - 86_400
                vol_ts = _periodic_timestamps(vol_start, end_epoch, _STEP_1H)
                total_bytes = round(vol.capacity_gib * _GIB)
                end_used_bytes = min(total_bytes, round(vol.used_gib * _GIB))
                growth_bps_day = float(vol.growth_gib_per_day) * _GIB
                last_vol_ts = vol_ts[-1] if vol_ts else end_epoch - 30
                for ts in vol_ts:
                    days_before_end = max(0.0, (last_vol_ts - ts) / 86_400.0)
                    used_bytes = round(end_used_bytes - growth_bps_day * days_before_end)
                    used_bytes = max(0, min(total_bytes, used_bytes))
                    free_bytes = max(0, total_bytes - used_bytes)
                    used_pct = round((100.0 * used_bytes) / total_bytes, 2) if total_bytes > 0 else 0.0
                    rec = {
                        "name": "disk",
                        "tags": {
                            "path": vol.mountpoint,
                            "device": vol.device,
                            "fstype": "ext4",
                            "host": host_name,
                            "kind": _canonical_kind("volumes"),
                            "src": "volumes",
                            "v": "1",
                        },
                        "fields": {
                            "total": total_bytes,
                            "used": used_bytes,
                            "free": free_bytes,
                            "used_percent": used_pct,
                        },
                        "timestamp": ts,
                    }
                    vol_records.append((ts, vol.mountpoint, rec))
            vol_records.sort(key=lambda item: (item[0], item[1]))
            raw_lines_by_src["volumes"] = [
                _dump_validated_line(item[2], expected_src="volumes") for item in vol_records
            ]

    # 7. dirs (canonical stackhand-dirs.py schema: name="dirs", tags.path & tags.dir)
    if "dirs" in active_set:
        if is_empty_mode:
            raw_lines_by_src["dirs"] = []
        else:
            dirs = list(host_hist.dir_sizes) or [
                DirSizeHistoryEntry(path="/var/log", size_mb=120.0, snapshot_hours_ago=1.0)
            ]
            dir_records: list[tuple[int, str, dict[str, Any]]] = []
            for dentry in dirs:
                norm_dir = _normalize_dir_path(dentry.path)
                snap_ts = min(end_epoch - 30, anchor_epoch - round(dentry.snapshot_hours_ago * 3600))
                snap_ts = max(window_start_epoch, snap_ts)
                rec = {
                    "name": "dirs",
                    "tags": {
                        "dir": norm_dir,
                        "host": host_name,
                        "kind": _canonical_kind("dirs"),
                        "path": norm_dir,
                        "src": "dirs",
                        "v": "1",
                    },
                    "fields": {
                        "count": max(1, round(dentry.size_mb / 4.0)),
                        "inaccessible_count": 0,
                        "inaccessible_paths": "[]",
                        "incomplete": False,
                        "size_bytes": round(dentry.size_mb * _MIB),
                    },
                    "timestamp": snap_ts,
                }
                dir_records.append((snap_ts, norm_dir, rec))
            dir_records.sort(key=lambda item: (item[0], item[1]))
            raw_lines_by_src["dirs"] = [
                _dump_validated_line(item[2], expected_src="dirs") for item in dir_records
            ]

    # 8. jobs (canonical Group H v1 batch snapshot: kind="snapshot", jobs_count, jobs_json, snapshot_complete)
    if "jobs" in active_set:
        snap_ts = max(1, end_epoch - 30)
        jobs_payload: list[dict[str, Any]] = []
        if not is_empty_mode:
            for job in host_hist.sched_jobs:
                jobs_payload.append(
                    {
                        "name": job.name,
                        "schedule": job.schedule,
                        "target": job.command,
                        "command": job.command,
                        "source": "/etc/cron.d/stackhand",
                        "schedule_tz": job.timezone,
                    }
                )
        jobs_rec = {
            "name": "jobs",
            "tags": {
                "host": host_name,
                "kind": _canonical_kind("jobs"),
                "src": "jobs",
                "v": "1",
            },
            "fields": {
                "jobs_count": len(jobs_payload),
                "jobs_json": json.dumps(jobs_payload, ensure_ascii=False),
                "snapshot_complete": True,
            },
            "timestamp": snap_ts,
        }
        raw_lines_by_src["jobs"] = [_dump_validated_line(jobs_rec, expected_src="jobs")]

    # 9. job_runs (event stream with coverage & Europe/Moscow local times)
    if "job_runs" in active_set:
        cov = _build_coverage_chain(
            src="job_runs",
            start_epoch=window_start_epoch,
            end_epoch=end_epoch,
            pos_prefix="journal-cron",
        )
        run_recs: list[dict[str, Any]] = []
        if not is_empty_mode:
            run_seq = 0
            for job in host_hist.sched_jobs:
                run_times = _scheduled_run_times(
                    job,
                    anchor_utc=anchor_utc,
                    window_start_epoch=window_start_epoch,
                    end_epoch=end_epoch,
                    window_days=window_days,
                )
                n_runs = len(run_times)
                failed_n = min(int(job.failed_runs_7d), n_runs)
                for idx, started_ts in enumerate(run_times):
                    run_seq += 1
                    is_last = idx == n_runs - 1
                    is_failed = idx >= (n_runs - failed_n)
                    if is_last:
                        exit_code = int(job.last_exit_code)
                        if is_failed and exit_code == 0:
                            exit_code = 1
                    else:
                        exit_code = 1 if is_failed else 0
                    dur_s = round(float(job.last_duration_s), 2)
                    finished_ts = min(end_epoch - 1, started_ts + max(1, round(dur_s)))
                    run_recs.append(
                        {
                            "name": "job_run",
                            "tags": {
                                "action": "finish",
                                "host": host_name,
                                "kind": _canonical_kind("job_runs"),
                                "src": "job_runs",
                                "v": "1",
                            },
                            "fields": {
                                "job": job.name,
                                "event_ts": started_ts,
                                "started_at": started_ts,
                                "finished_at": finished_ts,
                                "duration_s": dur_s,
                                "exit_code": exit_code,
                                "action": "finished",
                                "output_tail": (
                                    f"{job.name} exited with status {exit_code}"
                                    if exit_code != 0
                                    else f"{job.name} completed ok"
                                ),
                                "source_pos": f"cron-run@{run_seq}",
                            },
                            "timestamp": finished_ts,
                        }
                    )
        raw_lines_by_src["job_runs"] = _merge_event_and_coverage(cov, run_recs, src="job_runs")

    # 10. backup_files (canonical Group H v1 per-directory snapshot: kind="snapshot", tags.path & tags.target)
    if "backup_files" in active_set and effective_backup_dirs:
        bf_lines: list[str] = []
        snap_ts = max(1, end_epoch - 30)
        for bdir in effective_backup_dirs:
            flist = backup_files_by_dir.get(bdir, [])
            total_bytes = sum(int(item["size_bytes"]) for item in flist)
            bf_fields: dict[str, Any] = {
                "status": "ok",
                "file_count": len(flist),
                "files_json": json.dumps(flist, ensure_ascii=False),
                "total_bytes": total_bytes,
            }
            if flist:
                bf_fields["latest_mtime"] = max(int(item["mtime"]) for item in flist)
            rec = {
                "name": "backup_files",
                "tags": {
                    "host": host_name,
                    "kind": _canonical_kind("backup_files"),
                    "path": bdir,
                    "src": "backup_files",
                    "target": bdir,
                    "v": "1",
                },
                "fields": bf_fields,
                "timestamp": snap_ts,
            }
            bf_lines.append(_dump_validated_line(rec, expected_src="backup_files"))
        raw_lines_by_src["backup_files"] = bf_lines

    # 11. services (event stream)
    if "services" in active_set:
        cov = _build_coverage_chain(
            src="services",
            start_epoch=window_start_epoch,
            end_epoch=end_epoch,
            pos_prefix="journal-services",
        )
        svc_recs: list[dict[str, Any]] = []
        if not is_empty_mode:
            seq = 0
            for ev in host_hist.service_events:
                base_ts = min(end_epoch - 1, max(window_start_epoch, anchor_epoch - round(ev.hours_ago * 3600)))
                count = max(1, int(ev.restarts)) if ev.transition == "restarted" else max(1, int(ev.restarts or 1))
                for idx in range(count):
                    seq += 1
                    ts = min(end_epoch - 1, max(window_start_epoch, base_ts - (count - 1 - idx) * 60))
                    is_restart = ev.transition == "restarted" or ev.restarts > 0
                    svc_recs.append(
                        {
                            "name": "service_event",
                            "tags": {
                                "host": host_name,
                                "kind": _canonical_kind("services"),
                                "src": "services",
                                "transition": ev.transition,
                                "unit": ev.unit,
                                "v": "1",
                            },
                            "fields": {
                                "unit": ev.unit,
                                "transition": ev.transition,
                                "restart": is_restart,
                                "event_ts": ts,
                                "message": f"{ev.unit}: {ev.transition}",
                                "source_pos": f"svc-ev@{seq}",
                            },
                            "timestamp": ts,
                        }
                    )
        raw_lines_by_src["services"] = _merge_event_and_coverage(cov, svc_recs, src="services")

    # 12. auth (event stream via make_auth_event_record)
    if "auth" in active_set:
        cov = _build_coverage_chain(
            src="auth",
            start_epoch=window_start_epoch,
            end_epoch=end_epoch,
            pos_prefix="journal-auth",
        )
        auth_recs: list[dict[str, Any]] = []
        if not is_empty_mode:
            seq = 0
            for aev in host_hist.auth_events:
                base_ts = min(end_epoch - 1, max(window_start_epoch, anchor_epoch - round(aev.hours_ago * 3600)))
                for idx in range(int(aev.count)):
                    seq += 1
                    ts = min(end_epoch - 1, max(window_start_epoch, base_ts - (aev.count - 1 - idx) * 5))
                    auth_rec: dict[str, Any] = make_auth_event_record(
                        timestamp=ts,
                        result=aev.outcome,
                        user=aev.username,
                        remote_ip=aev.source_ip,
                        method=aev.method,
                        v="1",
                        account_role="scenario_user",
                        event_uid=f"auth-{seq}",
                    )
                    auth_rec["tags"]["host"] = host_name
                    auth_rec["tags"]["kind"] = _canonical_kind("auth")
                    auth_rec["fields"]["event_ts"] = ts
                    auth_rec["fields"]["source_pos"] = f"auth-ev@{seq}"
                    auth_recs.append(auth_rec)
        raw_lines_by_src["auth"] = _merge_event_and_coverage(cov, auth_recs, src="auth")

    # 13. log_errors (event stream, priority 0..3)
    if "log_errors" in active_set:
        cov = _build_coverage_chain(
            src="log_errors",
            start_epoch=window_start_epoch,
            end_epoch=end_epoch,
            pos_prefix="journal-errors",
        )
        le_recs: list[dict[str, Any]] = []
        if not is_empty_mode:
            seq = 0
            for lev in host_hist.log_errors:
                t_first = min(
                    end_epoch - 1,
                    max(window_start_epoch, anchor_epoch - round(lev.first_hours_ago * 3600)),
                )
                t_last = min(
                    end_epoch - 1,
                    max(t_first, anchor_epoch - round(lev.last_hours_ago * 3600)),
                )
                cnt = int(lev.count)
                for idx in range(cnt):
                    seq += 1
                    if cnt == 1:
                        ts = t_last
                    else:
                        ts = round(t_first + (t_last - t_first) * (idx / (cnt - 1)))
                    le_recs.append(
                        {
                            "name": "log_error",
                            "tags": {
                                "host": host_name,
                                "kind": _canonical_kind("log_errors"),
                                "src": "log_errors",
                                "unit": lev.unit,
                                "v": "1",
                            },
                            "fields": {
                                "service": lev.unit,
                                "unit": lev.unit,
                                "priority": int(lev.priority),
                                "event_ts": ts,
                                "message": lev.sample_message,
                                "source_pos": f"log-err@{seq}",
                            },
                            "timestamp": ts,
                        }
                    )
        raw_lines_by_src["log_errors"] = _merge_event_and_coverage(cov, le_recs, src="log_errors")

    # 14. web_errors (multi-site event stream)
    if "web_errors" in active_set:
        site_id = web_hist.site
        input_id = f"{site_id}:access"
        cov = _build_coverage_chain(
            src="web_errors",
            start_epoch=window_start_epoch,
            end_epoch=end_epoch,
            pos_prefix=f"web-log-{site_id}",
            site=site_id,
            input_id=input_id,
        )
        we_recs: list[dict[str, Any]] = []
        if not is_empty_mode:
            we_entries: list[WebErrorHistoryEntry] = list(web_hist.error_events)
            seq = 0
            for wev in we_entries:
                t_first = min(
                    end_epoch - 1,
                    max(window_start_epoch, anchor_epoch - round(wev.first_hours_ago * 3600)),
                )
                t_last = min(
                    end_epoch - 1,
                    max(t_first, anchor_epoch - round(wev.last_hours_ago * 3600)),
                )
                cnt = int(wev.count)
                for idx in range(cnt):
                    seq += 1
                    if cnt == 1:
                        ts = t_last
                    else:
                        ts = round(t_first + (t_last - t_first) * (idx / (cnt - 1)))
                    we_recs.append(
                        {
                            "name": "web_error",
                            "tags": {
                                "host": host_name,
                                "site": site_id,
                                "input": input_id,
                                "kind": _canonical_kind("web_errors"),
                                "src": "web_errors",
                                "v": "1",
                            },
                            "fields": {
                                "status": int(wev.status_code),
                                "status_code": int(wev.status_code),
                                "url": wev.top_url,
                                "method": "GET",
                                "event_ts": ts,
                                "source_pos": f"web-err@{seq}",
                            },
                            "timestamp": ts,
                        }
                    )
        raw_lines_by_src["web_errors"] = _merge_event_and_coverage(cov, we_recs, src="web_errors")

    # 15. web_probe (periodic HTTP probe metric; failed connection probes omit response_time per Telegraf 1.40)
    if "web_probe" in active_set:
        if is_empty_mode:
            raw_lines_by_src["web_probe"] = []
        else:
            wp_lines: list[str] = []
            outage_spans: list[tuple[int, int, int]] = []
            for out in web_hist.probe_outages:
                o_end = min(end_epoch - 30, anchor_epoch - round(out.hours_ago * 3600))
                o_start = o_end - max(_STEP_5M, int(out.duration_minutes) * 60)
                outage_spans.append((o_start, o_end, int(out.status_code)))

            total_pts = len(ts_5m)
            rate_fail_indices: set[int] = set()
            if not outage_spans and web_hist.probe_success_rate_pct < 100.0 and total_pts > 0:
                fail_count = min(
                    total_pts,
                    max(1, round(total_pts * (100.0 - float(web_hist.probe_success_rate_pct)) / 100.0)),
                )
                rate_fail_indices = set(range(total_pts - fail_count, total_pts))

            base_rt_s = round(float(web_hist.probe_avg_latency_ms) / 1000.0, 6)
            wp_kind = _canonical_kind("web_probe")
            for idx, ts in enumerate(ts_5m):
                fail_status: int | None = None
                for o_start, o_end, sc in outage_spans:
                    if o_start <= ts <= o_end:
                        fail_status = sc
                        break
                if fail_status is None and idx in rate_fail_indices:
                    fail_status = 502

                wp_tags: dict[str, str] = {
                    "host": host_name,
                    "kind": wp_kind,
                    "method": "GET",
                    "server": web_hist.probe_url,
                    "site": web_hist.site,
                    "src": "web_probe",
                    "target": web_hist.probe_target,
                    "v": "1",
                }
                if fail_status is not None and fail_status < 400:
                    wp_tags["result"] = "connection_failed"
                    wp_fields: dict[str, Any] = {
                        "result_code": 3,
                        "result_type": "connection_failed",
                    }
                elif fail_status is not None:
                    result_type = f"http_{fail_status}"
                    wp_tags["result"] = result_type
                    wp_tags["status_code"] = str(fail_status)
                    wp_fields = {
                        "http_response_code": fail_status,
                        "response_time": round(max(base_rt_s, 1.5), 6),
                        "result_code": 1,
                        "result_type": result_type,
                    }
                else:
                    wp_tags["result"] = "success"
                    wp_tags["status_code"] = "200"
                    wp_fields = {
                        "http_response_code": 200,
                        "response_time": base_rt_s,
                        "result_code": 0,
                        "result_type": "success",
                    }

                rec = {
                    "name": "http_response",
                    "tags": wp_tags,
                    "fields": wp_fields,
                    "timestamp": ts,
                }
                wp_lines.append(_dump_validated_line(rec, expected_src="web_probe"))
            raw_lines_by_src["web_probe"] = wp_lines

    # 16. container_resources (canonical Telegraf 1.40 inputs.docker, max 7 archives retention)
    if "container_resources" in active_set:
        cr_lines: list[str] = []
        cr_kind = _canonical_kind("container_resources")
        ctrs: list[DockerResourceHistoryEntry] = list(docker_hist.container_resources)
        if include_all_17_sources and not ctrs and not is_empty_mode:
            ctrs = [DockerResourceHistoryEntry(container="app", cpu_pct=4.5, mem_mb=128.0)]

        if is_empty_mode or not ctrs:
            for ts in ts_5m_short:
                rec = {
                    "name": "docker",
                    "tags": {
                        "engine_host": host_name,
                        "host": host_name,
                        "kind": cr_kind,
                        "server_version": "29.1.3",
                        "src": "container_resources",
                        "v": "1",
                    },
                    "fields": {
                        "n_containers": 0,
                        "n_containers_paused": 0,
                        "n_containers_running": 0,
                        "n_containers_stopped": 0,
                    },
                    "timestamp": ts,
                }
                cr_lines.append(_dump_validated_line(rec, expected_src="container_resources"))
        else:
            ctr_counters: dict[str, list[int]] = {c.container: [0, 0, 0, 0] for c in ctrs}
            ctr_count = len(ctrs)
            for ts in ts_5m_short:
                engine_rec = {
                    "name": "docker",
                    "tags": {
                        "engine_host": host_name,
                        "host": host_name,
                        "kind": cr_kind,
                        "server_version": "29.1.3",
                        "src": "container_resources",
                        "v": "1",
                    },
                    "fields": {
                        "n_containers": ctr_count,
                        "n_containers_paused": 0,
                        "n_containers_running": ctr_count,
                        "n_containers_stopped": 0,
                    },
                    "timestamp": ts,
                }
                cr_lines.append(_dump_validated_line(engine_rec, expected_src="container_resources"))

                for ctr in ctrs:
                    cid = _stable_container_id(host_name, ctr.container)
                    c_cnt = ctr_counters[ctr.container]
                    c_cnt[0] += 65_536
                    c_cnt[1] += 32_768
                    c_cnt[2] += 131_072
                    c_cnt[3] += 98_304
                    mem_usage_bytes = max(0, round(float(ctr.mem_mb) * _MIB))
                    mem_limit_bytes = max(512 * _MIB, mem_usage_bytes * 2)
                    mem_pct = round(100.0 * mem_usage_bytes / mem_limit_bytes, 2) if mem_limit_bytes > 0 else 0.0

                    cpu_rec = {
                        "name": "docker_container_cpu",
                        "tags": {
                            "container_id": cid,
                            "container_name": ctr.container,
                            "cpu": "cpu-total",
                            "host": host_name,
                            "kind": cr_kind,
                            "src": "container_resources",
                            "v": "1",
                        },
                        "fields": {
                            "usage_percent": round(float(ctr.cpu_pct), 2),
                        },
                        "timestamp": ts,
                    }
                    mem_rec = {
                        "name": "docker_container_mem",
                        "tags": {
                            "container_id": cid,
                            "container_name": ctr.container,
                            "host": host_name,
                            "kind": cr_kind,
                            "src": "container_resources",
                            "v": "1",
                        },
                        "fields": {
                            "usage": mem_usage_bytes,
                            "limit": mem_limit_bytes,
                            "usage_percent": mem_pct,
                        },
                        "timestamp": ts,
                    }
                    blkio_rec = {
                        "name": "docker_container_blkio",
                        "tags": {
                            "container_id": cid,
                            "container_name": ctr.container,
                            "device": "total",
                            "host": host_name,
                            "kind": cr_kind,
                            "src": "container_resources",
                            "v": "1",
                        },
                        "fields": {
                            "io_service_bytes_recursive_read": c_cnt[0],
                            "io_service_bytes_recursive_write": c_cnt[1],
                        },
                        "timestamp": ts,
                    }
                    net_rec = {
                        "name": "docker_container_net",
                        "tags": {
                            "container_id": cid,
                            "container_name": ctr.container,
                            "host": host_name,
                            "kind": cr_kind,
                            "network": "total",
                            "src": "container_resources",
                            "v": "1",
                        },
                        "fields": {
                            "rx_bytes": c_cnt[2],
                            "tx_bytes": c_cnt[3],
                        },
                        "timestamp": ts,
                    }
                    for sub_rec in (cpu_rec, mem_rec, blkio_rec, net_rec):
                        cr_lines.append(_dump_validated_line(sub_rec, expected_src="container_resources"))
        raw_lines_by_src["container_resources"] = cr_lines

    # 17. container_events (event stream)
    if "container_events" in active_set:
        cov = _build_coverage_chain(
            src="container_events",
            start_epoch=window_start_epoch,
            end_epoch=end_epoch,
            pos_prefix="docker-events",
        )
        ce_recs: list[dict[str, Any]] = []
        ce_kind = _canonical_kind("container_events")
        if not is_empty_mode:
            ce_entries: list[DockerEventHistoryEntry] = list(docker_hist.container_events)
            seq = 0
            for cev in ce_entries:
                cid = _stable_container_id(host_name, cev.container)
                base_ts = min(
                    end_epoch - 1,
                    max(window_start_epoch, anchor_epoch - round(cev.hours_ago * 3600)),
                )
                if cev.action == "restart" and cev.restarts >= 1:
                    cnt = int(cev.restarts)
                    for idx in range(cnt):
                        seq += 1
                        ts = min(end_epoch - 1, max(window_start_epoch, base_ts - (cnt - 1 - idx) * 60))
                        ce_recs.append(
                            {
                                "name": "container_event",
                                "tags": {
                                    "action": "restart",
                                    "host": host_name,
                                    "container_name": cev.container,
                                    "kind": ce_kind,
                                    "src": "container_events",
                                    "v": "1",
                                },
                                "fields": {
                                    "container_id": cid,
                                    "container_name": cev.container,
                                    "action": "restart",
                                    "restart": True,
                                    "exit_code": int(cev.exit_code),
                                    "event_ts": ts,
                                    "source_pos": f"docker-ev@{seq}",
                                },
                                "timestamp": ts,
                            }
                        )
                elif cev.action == "die" and cev.restarts >= 1:
                    cnt = int(cev.restarts)
                    for idx in range(cnt):
                        die_ts = min(end_epoch - 15, max(window_start_epoch, base_ts - (cnt - 1 - idx) * 90))
                        start_ts = min(end_epoch - 1, die_ts + 10)
                        seq += 1
                        ce_recs.append(
                            {
                                "name": "container_event",
                                "tags": {
                                    "action": "die",
                                    "host": host_name,
                                    "container_name": cev.container,
                                    "kind": ce_kind,
                                    "src": "container_events",
                                    "v": "1",
                                },
                                "fields": {
                                    "container_id": cid,
                                    "container_name": cev.container,
                                    "action": "die",
                                    "exit_code": int(cev.exit_code),
                                    "event_ts": die_ts,
                                    "source_pos": f"docker-ev@{seq}",
                                },
                                "timestamp": die_ts,
                            }
                        )
                        seq += 1
                        ce_recs.append(
                            {
                                "name": "container_event",
                                "tags": {
                                    "action": "start",
                                    "host": host_name,
                                    "container_name": cev.container,
                                    "kind": ce_kind,
                                    "src": "container_events",
                                    "v": "1",
                                },
                                "fields": {
                                    "container_id": cid,
                                    "container_name": cev.container,
                                    "action": "start",
                                    "event_ts": start_ts,
                                    "source_pos": f"docker-ev@{seq}",
                                },
                                "timestamp": start_ts,
                            }
                        )
                else:
                    seq += 1
                    ce_recs.append(
                        {
                            "name": "container_event",
                            "tags": {
                                "action": cev.action,
                                "host": host_name,
                                "container_name": cev.container,
                                "kind": ce_kind,
                                "src": "container_events",
                                "v": "1",
                            },
                            "fields": {
                                "container_id": cid,
                                "container_name": cev.container,
                                "action": cev.action,
                                "exit_code": int(cev.exit_code),
                                "event_ts": base_ts,
                                "source_pos": f"docker-ev@{seq}",
                            },
                            "timestamp": base_ts,
                        }
                    )
                    for r_idx in range(int(cev.restarts)):
                        seq += 1
                        r_ts = min(end_epoch - 1, base_ts + (r_idx + 1) * 15)
                        ce_recs.append(
                            {
                                "name": "container_event",
                                "tags": {
                                    "action": "restart",
                                    "host": host_name,
                                    "container_name": cev.container,
                                    "kind": ce_kind,
                                    "src": "container_events",
                                    "v": "1",
                                },
                                "fields": {
                                    "container_id": cid,
                                    "container_name": cev.container,
                                    "action": "restart",
                                    "restart": True,
                                    "exit_code": int(cev.exit_code),
                                    "event_ts": r_ts,
                                    "source_pos": f"docker-ev@{seq}",
                                },
                                "timestamp": r_ts,
                            }
                        )
        raw_lines_by_src["container_events"] = _merge_event_and_coverage(cov, ce_recs, src="container_events")

    # Apply canonical Telegraf rotation & retention caps (1+7 for process/container_resources, 1+31 others).
    files: dict[str, str] = {}
    files_by_src: dict[str, list[str]] = {}
    base_dir = log_dir.rstrip("/") or "/"

    for src in active_sources:
        lines = raw_lines_by_src.get(src, [])
        if not lines:
            rel_name = f"{src}.jsonl"
            files[rel_name] = ""
            files_by_src[src] = [rel_name]
            continue

        plan = plan_rotated_files(src, lines)
        files_by_src[src] = []
        for fname, flines in plan.files.items():
            files[fname] = ("\n".join(flines) + "\n") if flines else ""
            files_by_src[src].append(fname)

    # Permission-denied targets for evalbot (chmod 000 on ALL active + archive files of denied sources).
    denied_paths: list[str] = []
    if mode == "permission_denied":
        denied_srcs = (
            set(hist.permission_denied_sources) if hist.permission_denied_sources else set(active_sources)
        )
        for src in active_sources:
            if src in denied_srcs:
                for fname in files_by_src.get(src, []):
                    denied_paths.append(f"{base_dir}/{fname}")

    manifest_json = _build_manifest_for_server(
        server,
        effective_backup_dirs=effective_backup_dirs,
        active_srcs=active_set,
        log_dir=log_dir,
    )

    telegraf_action: TelegrafAction = "start" if mode == "live_telegraf" else "stop"

    return HistoryBundle(
        files=files,
        manifest_json=manifest_json,
        permission_denied_paths=tuple(denied_paths),
        remove_toolkit=False,
        telegraf_action=telegraf_action,
        active_sources=active_sources,
        anchor_utc=anchor_iso,
    )


__all__ = [
    "EVENT_SOURCES",
    "METRIC_SOURCES",
    "SNAPSHOT_SOURCES",
    "HistoryBundle",
    "TelegrafAction",
    "build_host_history_bundle",
    "sync_backup_path_with_passport",
]

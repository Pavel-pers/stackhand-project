"""Host event & audit Type-A handles: service_events, auth_events, sched_jobs, backup_files, log_errors."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace
from datetime import timedelta
from pathlib import PurePosixPath
from typing import Any

from pydantic import JsonValue

from .._common import (
    attach_validation_meta,
    ctx_or_default,
    format_utc_iso,
    is_finite_number,
    is_non_empty_str,
)
from .._context import HostRuntimeContext
from ..catalog import (
    Arguments,
    AuthEventsArgs,
    BackupFilesArgs,
    LogErrorsArgs,
    SchedJobsArgs,
    Window,
    Window24hArgs,
)
from ..observations import (
    CoverageEvaluation,
    ParsedObservation,
    evaluate_event_coverage,
)
from ..results import HandleResult, Observation, infra_error, no_data
from ..ssh import DirEntry, HostReader, TransportFailure
from ..telemetry import (
    SafeCoverageBounds,
    safe_coverage_bounds_from_evaluations,
    safe_snapshot_coverage_bounds,
)
from ..validation import ValidationContext, validate_handle_arguments
from ._common import (
    DEFAULT_EVENT_SAFETY_MARGIN_S,
    SECONDS_PER_DAY,
    attach_history_meta,
    dedup_warnings,
    format_interval_list,
    format_intervals_text,
    is_strict_int,
    json_int,
    round_stat,
    ts_to_dt,
)
from .reader import detect_uncertain_cross_file_repeats, resolve_source_loader

# ---------------------------------------------------------------------------
# 6. host.service_events
# ---------------------------------------------------------------------------


def _is_confirmed_service_restart(obs: ParsedObservation, transition: str) -> bool:
    if obs.fields.get("restart") is True:
        return True
    low = transition.lower()
    if low in {"restart", "restarting", "restarted"}:
        return True
    msg = str(obs.fields.get("message") or "")
    return "Scheduled restart job" in msg or "Restarting " in msg


async def host_service_events(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, Window24hArgs):
        raise TypeError(f"Для host.service_events ожидается Window24hArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("host.service_events", arguments)
    if pre_err is not None:
        return attach_validation_meta("host.service_events", arguments, pre_err)

    ctx = ctx_or_default(context)
    loader = resolve_source_loader()
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()

    async with reader.open_session(timeout_s) as session:
        loaded = await loader(
            session,
            "services",
            ctx,
            required=True,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=DEFAULT_EVENT_SAFETY_MARGIN_S,
        )

    window_issues = loaded.issues_in_window(w_start, w_end)
    cov = evaluate_event_coverage(
        loaded.observations,
        w_start,
        w_end,
        src="services",
        parse_issues=[i.issue for i in window_issues],
    )

    if not cov.covered_intervals and not cov.domain_events:
        return attach_history_meta(
            "host.service_events",
            arguments,
            no_data(window, earliest=loaded.earliest_dt()),
            safe_coverage_bounds_from_evaluations((cov,), empty_status="no_data"),
        )

    warnings: list[str] = list(loaded.read_warnings)
    warnings.extend(item.format_warning() for item in window_issues)
    warnings.extend(detect_uncertain_cross_file_repeats(loaded, w_start, w_end))
    if not cov.full_coverage:
        if cov.covered_intervals:
            warnings.append(
                f"Источник services: фактически покрытые участки окна — {format_intervals_text(cov.covered_intervals)}."
            )
        warnings.extend(w for w in cov.warnings if not w.startswith("Строка "))

    by_service: dict[str, list[ParsedObservation]] = defaultdict(list)
    for ev in cov.domain_events:
        svc = str(ev.fields.get("unit") or ev.tags.get("unit") or ev.fields.get("service") or "unknown")
        by_service[svc].append(ev)

    rows: list[dict[str, JsonValue]] = []
    for svc in sorted(by_service):
        evs = sorted(by_service[svc], key=lambda e: e.effective_ts)
        restarts = 0
        ev_items: list[JsonValue] = []
        for ev in evs:
            transition = str(
                ev.fields.get("transition") or ev.tags.get("transition") or ev.fields.get("state") or "unknown"
            )
            if _is_confirmed_service_restart(ev, transition):
                restarts += 1
            entry: dict[str, JsonValue] = {
                "event_ts": format_utc_iso(ev.effective_ts),
                "transition": transition,
            }
            msg = ev.fields.get("message")
            if is_non_empty_str(msg):
                entry["message"] = msg
            ev_items.append(entry)
        rows.append(
            {
                "service": svc,
                "restart_count": restarts,
                "event_count": len(ev_items),
                "events": ev_items,
            }
        )

    return attach_history_meta(
        "host.service_events",
        arguments,
        Observation(
            data=rows,
            period=window,
            warnings=dedup_warnings(warnings),
            truncated=False,
        ),
        safe_coverage_bounds_from_evaluations((cov,)),
    )


# ---------------------------------------------------------------------------
# 7. host.auth_events
# ---------------------------------------------------------------------------

_AUTH_SUCCESS_VALUES: frozenset[str] = frozenset({"success", "accepted", "ok", "succeeded"})
_AUTH_FAILED_VALUES: frozenset[str] = frozenset({"failed", "failure", "fail", "denied", "rejected", "invalid"})


def _normalize_auth_outcome(obs: ParsedObservation) -> str | None:
    """Extract and normalize auth outcome from canonical fields/tags into ``'success'`` or ``'failed'``."""
    for raw in (
        obs.fields.get("result"),
        obs.fields.get("outcome"),
        obs.tags.get("result"),
        obs.tags.get("outcome"),
    ):
        if not isinstance(raw, str):
            continue
        norm = raw.strip().lower()
        if norm in _AUTH_SUCCESS_VALUES:
            return "success"
        if norm in _AUTH_FAILED_VALUES:
            return "failed"
    return None


async def host_auth_events(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, AuthEventsArgs):
        raise TypeError(f"Для host.auth_events ожидается AuthEventsArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("host.auth_events", arguments)
    if pre_err is not None:
        return attach_validation_meta("host.auth_events", arguments, pre_err)

    ctx = ctx_or_default(context)
    loader = resolve_source_loader()
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    result_filter = arguments.result

    async with reader.open_session(timeout_s) as session:
        loaded = await loader(
            session,
            "auth",
            ctx,
            required=True,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=DEFAULT_EVENT_SAFETY_MARGIN_S,
        )

    window_issues = loaded.issues_in_window(w_start, w_end)
    cov = evaluate_event_coverage(
        loaded.observations,
        w_start,
        w_end,
        src="auth",
        parse_issues=[i.issue for i in window_issues],
    )

    if not cov.covered_intervals and not cov.domain_events:
        return attach_history_meta(
            "host.auth_events",
            arguments,
            no_data(window, earliest=loaded.earliest_dt()),
            safe_coverage_bounds_from_evaluations((cov,), empty_status="no_data"),
        )

    warnings: list[str] = list(loaded.read_warnings)
    warnings.extend(item.format_warning() for item in window_issues)
    warnings.extend(detect_uncertain_cross_file_repeats(loaded, w_start, w_end))
    if not cov.full_coverage:
        if cov.covered_intervals:
            warnings.append(
                f"Источник auth: фактически покрытые участки окна — {format_intervals_text(cov.covered_intervals)}."
            )
        warnings.extend(w for w in cov.warnings if not w.startswith("Строка "))

    success_rows: list[dict[str, JsonValue]] = []
    failed_buckets: dict[tuple[str, str], list[float]] = defaultdict(list)

    for ev in cov.domain_events:
        outcome = _normalize_auth_outcome(ev)
        if outcome is None:
            continue
        if result_filter != "all" and outcome != result_filter:
            continue
        user = str(ev.fields.get("user") or ev.tags.get("user") or "unknown")
        remote_ip = str(
            ev.fields.get("remote_ip")
            or ev.fields.get("remote_addr")
            or ev.tags.get("remote_ip")
            or "unknown"
        )
        method = str(ev.fields.get("method") or ev.tags.get("method") or "unknown")

        if outcome == "success":
            success_rows.append(
                {
                    "outcome": "success",
                    "event_ts": format_utc_iso(ev.effective_ts),
                    "user": user,
                    "remote_ip": remote_ip,
                    "method": method,
                }
            )
        else:
            failed_buckets[(remote_ip, user)].append(ev.effective_ts)

    failed_rows: list[dict[str, JsonValue]] = []
    for (remote_ip, user), times in failed_buckets.items():
        times.sort()
        failed_rows.append(
            {
                "outcome": "failed",
                "remote_ip": remote_ip,
                "user": user,
                "count": len(times),
                "first": format_utc_iso(times[0]),
                "last": format_utc_iso(times[-1]),
            }
        )
    failed_rows.sort(key=lambda r: (-json_int(r["count"]), str(r["remote_ip"]), str(r["user"])))

    rows = success_rows + failed_rows
    return attach_history_meta(
        "host.auth_events",
        arguments,
        Observation(
            data=rows,
            period=window,
            warnings=dedup_warnings(warnings),
            truncated=False,
        ),
        safe_coverage_bounds_from_evaluations((cov,)),
    )


# ---------------------------------------------------------------------------
# 8. host.sched_jobs (dual HD-009 jobs snapshot + job_runs event coverage)
# ---------------------------------------------------------------------------


def _extract_latest_schedule_snapshot(
    observations: Sequence[ParsedObservation],
) -> tuple[float | None, list[dict[str, JsonValue]]]:
    """Parse latest ``jobs`` snapshot supporting BOTH batch ``jobs_json`` and per-row ``history_gen``."""
    domain = [o for o in observations if o.is_domain]
    if not domain:
        return None, []

    # Separate batch snapshot rows (live collectors.py) vs per-row records (history_gen.py)
    batch_rows = [
        o for o in domain if "jobs_json" in o.fields or isinstance(o.fields.get("jobs"), list)
    ]
    if batch_rows:
        latest = max(batch_rows, key=lambda o: o.effective_ts)
        raw_jobs: list[Any] = []
        if isinstance(latest.fields.get("jobs"), list):
            raw_jobs = list(latest.fields["jobs"])
        elif isinstance(latest.fields.get("jobs_json"), str):
            try:
                parsed = json.loads(latest.fields["jobs_json"])
                if isinstance(parsed, list):
                    raw_jobs = parsed
            except json.JSONDecodeError:
                raw_jobs = []
        items: list[dict[str, JsonValue]] = []
        for raw_item in raw_jobs:
            if not isinstance(raw_item, dict):
                continue
            jname = str(raw_item.get("name") or raw_item.get("job") or "")
            if not jname:
                continue
            entry: dict[str, JsonValue] = {
                "job": jname,
                "schedule": str(raw_item.get("schedule") or ""),
                "target": str(
                    raw_item.get("target") or raw_item.get("target_path") or raw_item.get("command") or ""
                ),
                "source": str(raw_item.get("source") or ""),
            }
            if is_non_empty_str(raw_item.get("command")):
                entry["command"] = str(raw_item["command"])
            if is_non_empty_str(raw_item.get("schedule_tz")):
                entry["schedule_tz"] = str(raw_item["schedule_tz"])
            items.append(entry)
        return latest.effective_ts, items

    # Per-row format (history_gen.py)
    latest_ts = max(o.effective_ts for o in domain)
    latest_rows = [o for o in domain if latest_ts - o.effective_ts <= 60.0]
    items = []
    for obs in latest_rows:
        if obs.fields.get("empty_snapshot"):
            continue
        jname = str(obs.fields.get("job") or obs.fields.get("name") or "")
        if not jname:
            continue
        entry = {
            "job": jname,
            "schedule": str(obs.fields.get("schedule") or ""),
            "target": str(obs.fields.get("target_path") or obs.fields.get("target") or obs.fields.get("command") or ""),
            "source": str(obs.fields.get("source") or "schedule"),
        }
        if is_non_empty_str(obs.fields.get("command")):
            entry["command"] = str(obs.fields["command"])
        if is_non_empty_str(obs.fields.get("schedule_tz")):
            entry["schedule_tz"] = str(obs.fields["schedule_tz"])
        items.append(entry)
    return latest_ts, items


def _normalize_job_run_observations(observations: Sequence[ParsedObservation]) -> list[ParsedObservation]:
    """Ensure ``job_runs`` domain records use ``started_at`` as ``event_ts`` when present."""
    normalized: list[ParsedObservation] = []
    for obs in observations:
        item = obs
        if item.is_domain and item.event_ts is None:
            started_at = item.fields.get("started_at")
            if is_finite_number(started_at) and float(started_at) > 0:
                item = replace(item, event_ts=float(started_at))
        normalized.append(item)
    return normalized


async def host_sched_jobs(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, SchedJobsArgs):
        raise TypeError(f"Для host.sched_jobs ожидается SchedJobsArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("host.sched_jobs", arguments)
    if pre_err is not None:
        return attach_validation_meta("host.sched_jobs", arguments, pre_err)

    ctx = ctx_or_default(context)
    loader = resolve_source_loader()
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    job_filter = arguments.job

    dir_cache: dict[str, list[DirEntry]] = {}
    dir_lock = asyncio.Lock()
    dir_errors: dict[str, TransportFailure] = {}
    async with reader.open_session(timeout_s) as session:
        jobs_res, runs_res = await asyncio.gather(
            loader(
                session,
                "jobs",
                ctx,
                required=False,
                dir_cache=dir_cache,
                _dir_lock=dir_lock,
                _dir_errors=dir_errors,
            ),
            loader(
                session,
                "job_runs",
                ctx,
                required=False,
                dir_cache=dir_cache,
                window_start_ts=w_start,
                window_end_ts=w_end,
                safety_margin_s=DEFAULT_EVENT_SAFETY_MARGIN_S,
                _dir_lock=dir_lock,
                _dir_errors=dir_errors,
            ),
            return_exceptions=True,
        )
    if isinstance(jobs_res, BaseException):
        raise jobs_res
    if isinstance(runs_res, BaseException):
        raise runs_res
    jobs_loaded = jobs_res
    runs_loaded = runs_res

    # Both sources inaccessible/missing -> infra error (permission-denied has priority)
    if (not jobs_loaded.exists or jobs_loaded.permission_denied) and (
        not runs_loaded.exists or runs_loaded.permission_denied
    ):
        if jobs_loaded.permission_denied or runs_loaded.permission_denied:
            return attach_history_meta(
                "host.sched_jobs",
                arguments,
                infra_error(
                    subcode="permission-denied",
                    comment="Нет прав на чтение источников расписания и запусков заданий (jobs, job_runs).",
                    example="Проверьте права учётки на чтение каталога и файлов логов.",
                ),
                SafeCoverageBounds(coverage_status="no_data"),
            )
        return attach_history_meta(
            "host.sched_jobs",
            arguments,
            infra_error(
                subcode="source-missing",
                comment="Источники расписания (jobs) и запусков заданий (job_runs) отсутствуют на сервере.",
                example="Проверьте наличие файлов jobs.jsonl и job_runs.jsonl в каталоге логов.",
            ),
            SafeCoverageBounds(coverage_status="no_data"),
        )

    warnings: list[str] = []
    warnings.extend(jobs_loaded.read_warnings)
    warnings.extend(jobs_loaded.all_issue_warnings())
    warnings.extend(runs_loaded.read_warnings)
    runs_window_issues = runs_loaded.issues_in_window(w_start, w_end)
    warnings.extend(item.format_warning() for item in runs_window_issues)

    schedule_ts, scheduled_jobs = (
        _extract_latest_schedule_snapshot(jobs_loaded.observations)
        if jobs_loaded.exists and not jobs_loaded.permission_denied
        else (None, [])
    )
    if schedule_ts is None:
        warnings.append("Снимок расписания (jobs) недоступен; показаны только наблюдаемые запуски.")

    runs_cov: CoverageEvaluation | None = None
    runs_available = runs_loaded.exists and not runs_loaded.permission_denied
    if runs_available:
        norm_runs = _normalize_job_run_observations(runs_loaded.observations)
        runs_cov = evaluate_event_coverage(
            norm_runs,
            w_start,
            w_end,
            src="job_runs",
            parse_issues=[i.issue for i in runs_window_issues],
        )
        warnings.extend(detect_uncertain_cross_file_repeats(runs_loaded, w_start, w_end))
        if not runs_cov.full_coverage:
            if runs_cov.covered_intervals:
                warnings.append(
                    f"Источник job_runs: фактически покрытые участки окна — "
                    f"{format_intervals_text(runs_cov.covered_intervals)}."
                )
            else:
                warnings.append(
                    "История фактических запусков (job_runs) за запрошенное окно отсутствует или не подтверждена."
                )
            warnings.extend(w for w in runs_cov.warnings if not w.startswith("Строка "))
    else:
        warnings.append(
            "Журнал фактических запусков (job_runs) недоступен; по одному расписанию факты запусков не установлены."
        )

    # If neither schedule nor run history has any usable data
    has_runs_data = runs_cov is not None and (bool(runs_cov.covered_intervals) or bool(runs_cov.domain_events))
    if schedule_ts is None and not has_runs_data:
        candidates = [t for t in (jobs_loaded.earliest_available_ts, runs_loaded.earliest_available_ts) if t is not None]
        earliest = ts_to_dt(min(candidates)) if candidates else None
        return attach_history_meta(
            "host.sched_jobs",
            arguments,
            no_data(window, earliest=earliest),
            SafeCoverageBounds(coverage_status="no_data"),
        )

    # Filter BOTH schedule and historical runs by `job` independently
    if job_filter is not None:
        scheduled_jobs = [item for item in scheduled_jobs if item.get("job") == job_filter]

    run_rows: list[JsonValue] = []
    if runs_cov is not None:
        for ev in runs_cov.domain_events:
            jname = str(ev.fields.get("job") or ev.fields.get("unit") or "unknown")
            if job_filter is not None and jname != job_filter:
                continue
            run_entry: dict[str, JsonValue] = {
                "job": jname,
                "started_at": format_utc_iso(ev.effective_ts),
            }
            if is_finite_number(ev.fields.get("finished_at")):
                run_entry["finished_at"] = format_utc_iso(float(ev.fields["finished_at"]))
            if is_finite_number(ev.fields.get("duration_s")):
                run_entry["duration_s"] = round_stat(float(ev.fields["duration_s"]), 2)
            if is_strict_int(ev.fields.get("exit_code")):
                run_entry["exit_code"] = int(ev.fields["exit_code"])
            if is_non_empty_str(ev.fields.get("action")):
                run_entry["action"] = str(ev.fields["action"])
            excerpt = ev.fields.get("output_tail") or ev.fields.get("message")
            if is_non_empty_str(excerpt):
                run_entry["output_excerpt"] = str(excerpt)[:300]
            run_rows.append(run_entry)

    payload: dict[str, JsonValue] = {
        "schedule_snapshot_at": format_utc_iso(schedule_ts) if schedule_ts is not None else None,
        "scheduled_jobs": list(scheduled_jobs),
        "runs": run_rows,
        "runs_coverage_complete": bool(runs_cov.full_coverage) if runs_cov is not None else False,
        "runs_covered_intervals": format_interval_list(runs_cov.covered_intervals) if runs_cov is not None else [],
    }

    sched_bounds = (
        safe_coverage_bounds_from_evaluations((runs_cov,), empty_status="no_data")
        if runs_cov is not None
        else SafeCoverageBounds(
            coverage_status="partial",
            has_gap=True,
            gaps_count=1,
            streams_total=1,
            streams_no_data=1,
        )
    )

    return attach_history_meta(
        "host.sched_jobs",
        arguments,
        Observation(
            data=[payload],
            period=window,
            warnings=dedup_warnings(warnings),
            truncated=False,
        ),
        sched_bounds,
    )


# ---------------------------------------------------------------------------
# 9. host.backup_files (dual HD-009 snapshot + metadata type validation)
# ---------------------------------------------------------------------------


def _norm_dir_path(path: str) -> str:
    stripped = path.rstrip("/")
    return stripped if stripped else "/"


async def host_backup_files(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, BackupFilesArgs):
        raise TypeError(f"Для host.backup_files ожидается BackupFilesArgs, получено {type(arguments).__name__}.")
    ctx = ctx_or_default(context)
    loader = resolve_source_loader()
    pre_err = validate_handle_arguments(
        "host.backup_files",
        arguments,
        ValidationContext(backup_paths=ctx.backup_paths),
    )
    if pre_err is not None:
        return attach_validation_meta("host.backup_files", arguments, pre_err)

    explicit_path = arguments.path is not None
    target_dirs = (
        [_norm_dir_path(arguments.path)]
        if arguments.path is not None
        else [_norm_dir_path(p) for p in ctx.backup_paths]
    )

    async with reader.open_session(timeout_s) as session:
        loaded = await loader(session, "backup_files", ctx, required=True)

    warnings: list[str] = list(loaded.read_warnings)
    warnings.extend(loaded.all_issue_warnings())

    # Organize batch directory snapshots (collectors.py) and per-row file entries (history_gen.py)
    batch_by_dir: dict[str, list[ParsedObservation]] = defaultdict(list)
    per_row_files: list[tuple[float, str, int, int]] = []
    known_regular_file_paths: set[str] = set()
    non_dir_metadata: dict[str, str] = {}

    for obs in loaded.observations:
        if not obs.is_domain:
            continue
        fields = obs.fields
        dir_tag = obs.tags.get("path") or obs.tags.get("target") or obs.tags.get("dir")
        raw_kind = fields.get("path_kind") or fields.get("object_type")
        status_val = str(fields.get("status") or "").lower()

        if dir_tag:
            norm_d = _norm_dir_path(dir_tag)
            if is_non_empty_str(raw_kind) and raw_kind.lower() not in {"dir", "directory"}:
                non_dir_metadata[norm_d] = raw_kind.lower()
            elif status_val in {"not_a_directory", "not_dir"}:
                non_dir_metadata[norm_d] = "file"

        if "files_json" in fields or "file_count" in fields or status_val or fields.get("empty_snapshot"):
            if dir_tag:
                norm_d = _norm_dir_path(dir_tag)
                batch_by_dir[norm_d].append(obs)
                if isinstance(fields.get("files_json"), str):
                    try:
                        parsed_files = json.loads(fields["files_json"])
                        if isinstance(parsed_files, list):
                            for item in parsed_files:
                                if isinstance(item, dict) and is_non_empty_str(item.get("path")):
                                    known_regular_file_paths.add(_norm_dir_path(str(item["path"])))
                    except json.JSONDecodeError:
                        pass
                elif isinstance(fields.get("files"), list):
                    for item in fields["files"]:
                        if isinstance(item, dict) and is_non_empty_str(item.get("path")):
                            known_regular_file_paths.add(_norm_dir_path(str(item["path"])))
            continue

        # Per-row format (history_gen.py)
        fpath = fields.get("path")
        fsize = fields.get("size_bytes")
        fmtime = fields.get("mtime")
        if is_non_empty_str(fpath) and is_finite_number(fsize) and is_finite_number(fmtime):
            norm_f = _norm_dir_path(fpath)
            known_regular_file_paths.add(norm_f)
            per_row_files.append((obs.effective_ts, norm_f, int(fsize), int(fmtime)))

    # Check snapshot-proven non-directory type for explicit `path` (NEVER runs live FS stat!)
    if explicit_path:
        req_dir = target_dirs[0]
        if req_dir in non_dir_metadata:
            type_err = validate_handle_arguments(
                "host.backup_files",
                arguments,
                ValidationContext(backup_paths=ctx.backup_paths, path_kind=non_dir_metadata[req_dir]),
            )
            assert type_err is not None
            return attach_history_meta("host.backup_files", arguments, type_err, None)
        if req_dir not in batch_by_dir and req_dir in known_regular_file_paths:
            type_err = validate_handle_arguments(
                "host.backup_files",
                arguments,
                ValidationContext(backup_paths=ctx.backup_paths, path_kind="file"),
            )
            assert type_err is not None
            return attach_history_meta("host.backup_files", arguments, type_err, None)

    rows: list[dict[str, JsonValue]] = []
    snapshot_timestamps: list[float] = []
    denied_dirs: list[str] = []
    missing_dirs: list[str] = []

    for tdir in target_dirs:
        if tdir in batch_by_dir:
            latest = max(batch_by_dir[tdir], key=lambda o: o.effective_ts)
            status_val = str(latest.fields.get("status") or "ok").lower()
            if status_val == "permission_denied":
                denied_dirs.append(tdir)
                continue
            if status_val not in {"ok", ""}:
                missing_dirs.append(tdir)
                continue

            files_list: list[dict[str, Any]] = []
            if isinstance(latest.fields.get("files_json"), str):
                try:
                    decoded = json.loads(latest.fields["files_json"])
                    if isinstance(decoded, list):
                        files_list = [x for x in decoded if isinstance(x, dict)]
                except json.JSONDecodeError:
                    warnings.append(f"Повреждённый список files_json в снимке каталога {tdir}.")
            elif isinstance(latest.fields.get("files"), list):
                files_list = [x for x in latest.fields["files"] if isinstance(x, dict)]

            norm_files: list[tuple[int, str, dict[str, JsonValue]]] = []
            for fitem in files_list:
                fname = str(fitem.get("name") or PurePosixPath(str(fitem.get("path") or "")).name)
                fpath_str = str(fitem.get("path") or f"{tdir.rstrip('/')}/{fname}")
                fsize_val = int(fitem.get("size_bytes") or 0)
                fmtime_val = int(fitem.get("mtime") or 0)
                norm_files.append(
                    (
                        fmtime_val,
                        fname,
                        {
                            "name": fname,
                            "path": fpath_str,
                            "size_bytes": fsize_val,
                            "mtime": format_utc_iso(fmtime_val),
                        },
                    )
                )
            norm_files.sort(key=lambda tup: (-tup[0], tup[1]))
            snap_ts = latest.effective_ts
            snapshot_timestamps.append(snap_ts)
            newest_mtime = norm_files[0][0] if norm_files else None
            rows.append(
                {
                    "directory": tdir,
                    "snapshot_at": format_utc_iso(snap_ts),
                    "file_count": len(norm_files),
                    "files": [item[2] for item in norm_files],
                    "newest_file_mtime": format_utc_iso(newest_mtime) if newest_mtime is not None else None,
                    "newest_file_age_days": (
                        round_stat((snap_ts - newest_mtime) / SECONDS_PER_DAY, 2)
                        if newest_mtime is not None
                        else None
                    ),
                    "daily_creation_proven": False,
                    "restorability_proven": False,
                }
            )
            continue

        # Fallback: match per-row records (history_gen.py) under directory `tdir`
        prefix = "/" if tdir == "/" else f"{tdir}/"
        latest_file_map: dict[str, tuple[float, int, int]] = {}
        for rec_ts, fpath_str, fsize_val, fmtime_val in per_row_files:
            if fpath_str.startswith(prefix):
                prev = latest_file_map.get(fpath_str)
                if prev is None or rec_ts >= prev[0]:
                    latest_file_map[fpath_str] = (rec_ts, fsize_val, fmtime_val)

        if latest_file_map:
            snap_ts = max(v[0] for v in latest_file_map.values())
            snapshot_timestamps.append(snap_ts)
            norm_files = []
            for fpath_str, (_rec_ts, fsize_val, fmtime_val) in latest_file_map.items():
                rel_name = fpath_str[len(prefix) :]
                norm_files.append(
                    (
                        fmtime_val,
                        rel_name,
                        {
                            "name": rel_name,
                            "path": fpath_str,
                            "size_bytes": fsize_val,
                            "mtime": format_utc_iso(fmtime_val),
                        },
                    )
                )
            norm_files.sort(key=lambda tup: (-tup[0], tup[1]))
            newest_mtime = norm_files[0][0]
            rows.append(
                {
                    "directory": tdir,
                    "snapshot_at": format_utc_iso(snap_ts),
                    "file_count": len(norm_files),
                    "files": [item[2] for item in norm_files],
                    "newest_file_mtime": format_utc_iso(newest_mtime),
                    "newest_file_age_days": round_stat((snap_ts - newest_mtime) / SECONDS_PER_DAY, 2),
                    "daily_creation_proven": False,
                    "restorability_proven": False,
                }
            )
        else:
            missing_dirs.append(tdir)

    if not rows:
        if denied_dirs:
            return attach_history_meta(
                "host.backup_files",
                arguments,
                infra_error(
                    subcode="permission-denied",
                    comment=f"Запрещено чтение каталога резервных копий {', '.join(denied_dirs)}.",
                    example="Проверьте права чтения указанного каталога резервных копий.",
                ),
                SafeCoverageBounds(coverage_status="no_data"),
            )
        return attach_history_meta(
            "host.backup_files",
            arguments,
            infra_error(
                subcode="source-missing",
                comment=f"Для каталога резервных копий {', '.join(target_dirs)} отсутствует источник снимков backup_files.",
                example="Убедитесь, что каталог включён в сборщик снимков резервных копий сервера.",
            ),
            SafeCoverageBounds(coverage_status="no_data"),
        )

    for d in denied_dirs:
        warnings.append(f"Каталог резервных копий {d} недоступен для чтения (permission-denied).")
    for d in missing_dirs:
        warnings.append(f"Для каталога резервных копий {d} отсутствует снимок в backup_files.")

    latest_overall = max(snapshot_timestamps)
    obs_at = format_utc_iso(latest_overall)
    has_backup_issues = (
        bool(loaded.read_warnings)
        or bool(loaded.all_issue_warnings())
        or bool(denied_dirs)
        or bool(missing_dirs)
    )
    backup_bounds = safe_snapshot_coverage_bounds(
        observed_at=obs_at,
        has_issues=has_backup_issues,
        gaps_count=len(denied_dirs) + len(missing_dirs),
        segments_count=len(rows),
        streams_total=len(target_dirs),
        streams_ok=len(rows),
    )
    return attach_history_meta(
        "host.backup_files",
        arguments,
        Observation(
            data=rows,
            observed_at=obs_at,
            warnings=dedup_warnings(warnings),
            truncated=False,
        ),
        backup_bounds,
    )


# ---------------------------------------------------------------------------
# 10. host.log_errors (H12)
# ---------------------------------------------------------------------------


async def host_log_errors(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, LogErrorsArgs):
        raise TypeError(f"Для host.log_errors ожидается LogErrorsArgs, получено {type(arguments).__name__}.")
    ctx = ctx_or_default(context)
    loader = resolve_source_loader()
    pre_err = validate_handle_arguments(
        "host.log_errors",
        arguments,
        ValidationContext(observed_units=ctx.observed_units),
    )
    if pre_err is not None:
        return attach_validation_meta("host.log_errors", arguments, pre_err)

    if arguments.window is not None:
        window = arguments.window
    else:
        now_dt = ctx.now_utc()
        window = Window.from_datetimes(now_dt - timedelta(hours=24), now_dt)

    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    unit_filter = arguments.unit

    async with reader.open_session(timeout_s) as session:
        loaded = await loader(
            session,
            "log_errors",
            ctx,
            required=True,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=DEFAULT_EVENT_SAFETY_MARGIN_S,
        )

    window_issues = loaded.issues_in_window(w_start, w_end)
    cov = evaluate_event_coverage(
        loaded.observations,
        w_start,
        w_end,
        src="log_errors",
        parse_issues=[i.issue for i in window_issues],
    )

    if not cov.covered_intervals and not cov.domain_events:
        return attach_history_meta(
            "host.log_errors",
            arguments,
            no_data(window, earliest=loaded.earliest_dt()),
            safe_coverage_bounds_from_evaluations((cov,), empty_status="no_data"),
        )

    warnings: list[str] = list(loaded.read_warnings)
    warnings.extend(item.format_warning() for item in window_issues)
    warnings.extend(detect_uncertain_cross_file_repeats(loaded, w_start, w_end))
    if not cov.full_coverage:
        if cov.covered_intervals:
            warnings.append(
                f"Источник log_errors: фактически покрытые участки окна — "
                f"{format_intervals_text(cov.covered_intervals)}."
            )
        warnings.extend(w for w in cov.warnings if not w.startswith("Строка "))

    grouped: dict[tuple[str, int], list[float]] = defaultdict(list)
    for ev in cov.domain_events:
        prio = ev.fields.get("priority")
        if not is_strict_int(prio) or not (0 <= prio <= 3):
            # Exclude warnings (priority 4+) and records without integer priority 0..3
            continue
        ev_unit = str(
            ev.fields.get("unit")
            or ev.fields.get("service")
            or ev.tags.get("unit")
            or ev.tags.get("service")
            or "unknown"
        )
        if unit_filter is not None and ev_unit != unit_filter:
            continue
        grouped[(ev_unit, prio)].append(ev.effective_ts)

    rows: list[dict[str, JsonValue]] = []
    for (ev_unit, prio), times in grouped.items():
        times.sort()
        rows.append(
            {
                "unit": ev_unit,
                "priority": prio,
                "count": len(times),
                "first": format_utc_iso(times[0]),
                "last": format_utc_iso(times[-1]),
            }
        )

    rows.sort(key=lambda r: (json_int(r["priority"]), -json_int(r["count"]), str(r["unit"])))

    return attach_history_meta(
        "host.log_errors",
        arguments,
        Observation(
            data=rows,
            period=window,
            warnings=dedup_warnings(warnings),
            truncated=False,
        ),
        safe_coverage_bounds_from_evaluations((cov,)),
    )


__all__ = [
    "host_auth_events",
    "host_backup_files",
    "host_log_errors",
    "host_sched_jobs",
    "host_service_events",
]

"""Host resource & capacity Type-A handles: load_peaks, load_profile, volumes_usage, dir_sizes, process_top."""

from __future__ import annotations

import asyncio
import itertools
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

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
    LoadPeaksArgs,
    LoadProfileArgs,
    ProcessTopArgs,
    VolumesUsageArgs,
)
from ..observations import (
    CoverageInterval,
    ParsedObservation,
    evaluate_periodic_coverage,
)
from ..results import HandleResult, Observation, infra_error, no_data
from ..ssh import DirEntry, HostReader, TransportFailure
from ..telemetry import (
    SafeCoverageBounds,
    safe_coverage_bounds_from_evaluations,
    safe_snapshot_coverage_bounds,
)
from ..validation import validate_handle_arguments
from ._common import (
    MIN_PERIODIC_SAFETY_MARGIN_S,
    SECONDS_PER_DAY,
    attach_history_meta,
    dedup_warnings,
    expected_profile_buckets,
    format_interval_list,
    is_strict_int,
    json_float,
    json_int,
    mean,
    p95_linear,
    resolve_grouping_tz,
    round_stat,
    ts_to_dt,
)
from .reader import LoadedSource, resolve_source_loader

# ---------------------------------------------------------------------------
# Resource metric extractors (CPU, MEM, GPU, Disk IO)
# ---------------------------------------------------------------------------


def _extract_cpu_pct(obs: ParsedObservation) -> float | None:
    idle = obs.fields.get("usage_idle")
    if is_finite_number(idle):
        val = 100.0 - float(idle)
        if 0.0 <= val <= 100.0:
            return val
    active = obs.fields.get("usage_active")
    if is_finite_number(active):
        val = float(active)
        if 0.0 <= val <= 100.0:
            return val
    return None


def _extract_mem_pct(obs: ParsedObservation) -> float | None:
    pct = obs.fields.get("used_percent")
    if is_finite_number(pct) and 0.0 <= float(pct) <= 100.0:
        return float(pct)
    used = obs.fields.get("used")
    total = obs.fields.get("total")
    if is_finite_number(used) and is_finite_number(total) and float(total) > 0:
        val = 100.0 * float(used) / float(total)
        if 0.0 <= val <= 100.0:
            return val
    return None


def _extract_gpu_pct(obs: ParsedObservation) -> float | None:
    for key in ("utilization_gpu", "gpu_busy_percent", "usage_pct", "gpu_pct"):
        val = obs.fields.get(key)
        if is_finite_number(val) and 0.0 <= float(val) <= 100.0:
            return float(val)
    return None


def _select_cpu_records(observations: Sequence[ParsedObservation]) -> list[ParsedObservation]:
    domain = [o for o in observations if o.is_domain]
    totals = [o for o in domain if o.tags.get("cpu") == "cpu-total"]
    return totals if totals else domain


def _extract_scalar_series(
    resource: str,
    observations: Sequence[ParsedObservation],
    w_start: float,
    w_end: float,
) -> list[tuple[float, float]]:
    """Extract chronological ``(ts, pct)`` points strictly inside ``[w_start, w_end)``."""
    if resource == "cpu":
        candidates = _select_cpu_records(observations)
        extractor = _extract_cpu_pct
    elif resource == "mem":
        candidates = [o for o in observations if o.is_domain]
        extractor = _extract_mem_pct
    elif resource == "gpu":
        candidates = [o for o in observations if o.is_domain]
        extractor = _extract_gpu_pct
    else:
        return []

    by_ts: dict[float, float] = {}
    for obs in candidates:
        ts = obs.effective_ts
        if not (w_start <= ts < w_end):
            continue
        val = extractor(obs)
        if val is not None:
            by_ts[ts] = val
    return sorted(by_ts.items(), key=lambda pair: pair[0])


def _extract_diskio_device_series(
    observations: Sequence[ParsedObservation],
    w_start: float,
    w_end: float,
    *,
    max_step_s: float,
) -> tuple[dict[str, list[tuple[float, float, float]]], list[str]]:
    """Compute per-device ``(t_start, t_end, busy_pct)`` pairs from consecutive ``io_time`` counters.

    Formula (``handle-implementations.md``): ``100.0 * delta(io_time_ms) / (dt_s * 1000.0)``.
    Counter resets (``io2 < io1``) and coverage gaps (``dt_s > max_step_s``) split segments.
    """
    by_device: dict[str, dict[float, float]] = defaultdict(dict)
    for obs in observations:
        if not obs.is_domain:
            continue
        ts = obs.effective_ts
        if not (w_start <= ts < w_end):
            continue
        io_time = obs.fields.get("io_time")
        if not is_finite_number(io_time):
            continue
        dev = obs.tags.get("name") or obs.tags.get("device") or str(obs.fields.get("name") or "disk")
        by_device[dev][ts] = float(io_time)

    result: dict[str, list[tuple[float, float, float]]] = {}
    warnings: list[str] = []

    for dev in sorted(by_device):
        pts = sorted(by_device[dev].items(), key=lambda pair: pair[0])
        pairs: list[tuple[float, float, float]] = []
        resets = 0
        for (t1, io1), (t2, io2) in itertools.pairwise(pts):
            dt_s = t2 - t1
            if dt_s <= 0 or dt_s > max_step_s:
                continue
            if io2 < io1:
                resets += 1
                continue
            busy_pct = 100.0 * (io2 - io1) / (dt_s * 1000.0)
            pairs.append((t1, t2, busy_pct))
        if resets > 0:
            warnings.append(
                f"Устройство {dev}: зафиксирован сброс счётчика io_time ({resets} раз); "
                "приращения через границу сброса исключены."
            )
        if pairs:
            result[dev] = pairs
        elif pts:
            warnings.append(
                f"Устройство {dev}: недостаточно последовательных сопоставимых замеров io_time "
                "для вычисления занятости в %."
            )

    return result, warnings


def _resource_to_src(resource: str) -> str:
    return "diskio" if resource == "disk_io" else resource


def _summarize_processes_for_interval(
    proc_obs: Sequence[ParsedObservation],
    p_start: float,
    p_end: float,
    resource: str,
    max_step_s: float,
    *,
    limit: int = 5,
) -> list[JsonValue]:
    """Summarize top processes observed during ``[p_start, p_end]`` for ``host.load_peaks``."""
    grouped: dict[tuple[int, int | str | None], list[ParsedObservation]] = defaultdict(list)
    for obs in proc_obs:
        if not obs.is_domain:
            continue
        if not (p_start <= obs.effective_ts <= p_end):
            continue
        raw_pid = obs.fields.get("pid")
        if is_strict_int(raw_pid):
            pid = raw_pid
        elif is_non_empty_str(obs.tags.get("pid")) and str(obs.tags.get("pid")).isdigit():
            pid = int(obs.tags["pid"])
        else:
            continue
        created = obs.fields.get("created_at")
        created_key: int | str | None = (
            int(created) if is_strict_int(created) else (str(created) if is_non_empty_str(created) else None)
        )
        grouped[(pid, created_key)].append(obs)

    rows: list[tuple[float, dict[str, JsonValue]]] = []
    for (pid, _created), items in grouped.items():
        items.sort(key=lambda o: o.effective_ts)
        pname = (
            items[-1].tags.get("process_name")
            or str(items[-1].fields.get("process_name") or items[-1].fields.get("comm") or f"pid-{pid}")
        )
        if resource == "mem":
            vals = [float(o.fields["memory_rss"]) for o in items if is_finite_number(o.fields.get("memory_rss"))]
            if not vals:
                continue
            avg_rss = round(mean(vals))
            rows.append((float(avg_rss), {"pid": pid, "process_name": pname, "avg_rss_bytes": avg_rss}))
        elif resource == "disk_io":
            pts = [
                (o.effective_ts, float(o.fields["disk_read_bytes"]), float(o.fields["disk_write_bytes"]))
                for o in items
                if is_finite_number(o.fields.get("disk_read_bytes"))
                and is_finite_number(o.fields.get("disk_write_bytes"))
            ]
            total_delta = 0.0
            total_dt = 0.0
            for (t1, r1, w1), (t2, r2, w2) in itertools.pairwise(pts):
                dt = t2 - t1
                if 0 < dt <= max_step_s and r2 >= r1 and w2 >= w1:
                    total_delta += (r2 - r1) + (w2 - w1)
                    total_dt += dt
            if total_dt <= 0:
                continue
            bps = round_stat(total_delta / total_dt, 2)
            rows.append((bps, {"pid": pid, "process_name": pname, "bytes_per_sec": bps}))
        elif resource == "gpu":
            gpu_vals = [
                float(o.fields[k])
                for o in items
                for k in ("gpu_usage", "gpu_pct", "utilization_gpu")
                if is_finite_number(o.fields.get(k))
            ]
            if gpu_vals:
                avg_gpu = round_stat(mean(gpu_vals), 2)
                rows.append((avg_gpu, {"pid": pid, "process_name": pname, "avg_gpu_pct": avg_gpu}))
            else:
                cpu_vals = [float(o.fields["cpu_usage"]) for o in items if is_finite_number(o.fields.get("cpu_usage"))]
                if cpu_vals:
                    avg_cpu = round_stat(mean(cpu_vals), 2)
                    rows.append((avg_cpu, {"pid": pid, "process_name": pname, "avg_cpu_pct": avg_cpu}))
        else:
            vals = [float(o.fields["cpu_usage"]) for o in items if is_finite_number(o.fields.get("cpu_usage"))]
            if not vals:
                continue
            avg_cpu = round_stat(mean(vals), 2)
            rows.append((avg_cpu, {"pid": pid, "process_name": pname, "avg_cpu_pct": avg_cpu}))

    rows.sort(key=lambda pair: (-pair[0], str(pair[1].get("process_name") or "")))
    return [item for _, item in rows[:limit]]


# ---------------------------------------------------------------------------
# 1. host.load_peaks
# ---------------------------------------------------------------------------


async def host_load_peaks(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, LoadPeaksArgs):
        raise TypeError(f"Для host.load_peaks ожидается LoadPeaksArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("host.load_peaks", arguments)
    if pre_err is not None:
        return attach_validation_meta("host.load_peaks", arguments, pre_err)

    ctx = ctx_or_default(context)
    loader = resolve_source_loader()
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    resource = arguments.resource
    threshold = float(arguments.threshold_pct)
    primary_src = _resource_to_src(resource)
    step_s = float(ctx.expected_step_for(primary_src, 300))
    max_step_s = step_s * 1.5

    dir_cache: dict[str, list[DirEntry]] = {}
    warnings: list[str] = []

    async with reader.open_session(timeout_s) as session:
        primary_loaded = await loader(
            session,
            primary_src,
            ctx,
            required=(resource != "gpu"),
            dir_cache=dir_cache,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=max(step_s * 2.0, MIN_PERIODIC_SAFETY_MARGIN_S),
        )
        warnings.extend(primary_loaded.read_warnings)
        warnings.extend(primary_loaded.issue_warnings_for_window(w_start, w_end))

        if not primary_loaded.exists:
            if primary_loaded.permission_denied:
                return attach_history_meta(
                    "host.load_peaks",
                    arguments,
                    infra_error(
                        subcode="permission-denied",
                        comment=f"Нет прав на чтение источника {primary_src}.",
                        example="Проверьте права учётки на чтение каталога и файлов логов.",
                    ),
                    SafeCoverageBounds(coverage_status="no_data"),
                )
            return attach_history_meta(
                "host.load_peaks",
                arguments,
                no_data(window, earliest=None),
                SafeCoverageBounds(coverage_status="no_data"),
            )

        cov = evaluate_periodic_coverage(
            primary_loaded.observations,
            w_start,
            w_end,
            expected_step_s=step_s,
            src=primary_src,
        )
        if not cov.full_coverage:
            warnings.extend(cov.warnings)

        # Build peak intervals strictly above threshold_pct; split across coverage gaps
        peak_specs: list[tuple[float, float, str | None, list[float]]] = []
        if resource == "disk_io":
            dev_series, dio_warns = _extract_diskio_device_series(
                primary_loaded.observations,
                w_start,
                w_end,
                max_step_s=max_step_s,
            )
            warnings.extend(dio_warns)
            if not dev_series:
                if not primary_loaded.all_files_read:
                    primary_loaded = await loader(
                        session,
                        primary_src,
                        ctx,
                        required=(resource != "gpu"),
                        dir_cache=dir_cache,
                    )
                return attach_history_meta(
                    "host.load_peaks",
                    arguments,
                    no_data(window, earliest=primary_loaded.earliest_dt()),
                    SafeCoverageBounds(coverage_status="no_data"),
                )
            for dev, pairs in sorted(dev_series.items()):
                cur_start: float | None = None
                cur_end: float | None = None
                cur_vals: list[float] = []
                for t1, t2, pct in pairs:
                    if pct > threshold:
                        if cur_start is not None and cur_end is not None and (t1 - cur_end) <= max_step_s:
                            cur_end = t2
                            cur_vals.append(pct)
                        else:
                            if cur_start is not None and cur_end is not None:
                                peak_specs.append((cur_start, cur_end, dev, cur_vals))
                            cur_start, cur_end, cur_vals = t1, t2, [pct]
                    else:
                        if cur_start is not None and cur_end is not None:
                            peak_specs.append((cur_start, cur_end, dev, cur_vals))
                            cur_start = cur_end = None
                            cur_vals = []
                if cur_start is not None and cur_end is not None:
                    peak_specs.append((cur_start, cur_end, dev, cur_vals))
        else:
            scalar_pts = _extract_scalar_series(resource, primary_loaded.observations, w_start, w_end)
            if not scalar_pts:
                if not primary_loaded.all_files_read:
                    primary_loaded = await loader(
                        session,
                        primary_src,
                        ctx,
                        required=(resource != "gpu"),
                        dir_cache=dir_cache,
                    )
                return attach_history_meta(
                    "host.load_peaks",
                    arguments,
                    no_data(window, earliest=primary_loaded.earliest_dt()),
                    SafeCoverageBounds(coverage_status="no_data"),
                )
            cur_start = None
            cur_end = None
            cur_vals = []
            for ts, pct in scalar_pts:
                if pct > threshold:
                    if cur_start is not None and cur_end is not None and (ts - cur_end) <= max_step_s:
                        cur_end = ts
                        cur_vals.append(pct)
                    else:
                        if cur_start is not None and cur_end is not None:
                            peak_specs.append((cur_start, cur_end, None, cur_vals))
                        cur_start, cur_end, cur_vals = ts, ts, [pct]
                else:
                    if cur_start is not None and cur_end is not None:
                        peak_specs.append((cur_start, cur_end, None, cur_vals))
                        cur_start = cur_end = None
                        cur_vals = []
            if cur_start is not None and cur_end is not None:
                peak_specs.append((cur_start, cur_end, None, cur_vals))

        if not peak_specs:
            return attach_history_meta(
                "host.load_peaks",
                arguments,
                Observation(
                    data=[],
                    period=window,
                    warnings=dedup_warnings(warnings),
                    truncated=False,
                ),
                safe_coverage_bounds_from_evaluations((cov,)),
            )

        # Load auxiliary resources and process metrics concurrently over the narrow peak span
        # (optional — missing/unreadable yields warnings only; preserve exact warning & fatal-error order).
        min_peak_start = min(item[0] for item in peak_specs)
        max_peak_end = max(item[1] for item in peak_specs)
        aux_resources = tuple(aux_res for aux_res in ("cpu", "mem", "disk_io", "gpu") if aux_res != resource)
        dir_lock = asyncio.Lock()
        dir_errors: dict[str, TransportFailure] = {}

        async def _load_aux_resource(aux_res: str) -> LoadedSource:
            aux_src = _resource_to_src(aux_res)
            aux_step_s = float(ctx.expected_step_for(aux_src, 300))
            aux_w_start = (min_peak_start - aux_step_s * 1.5) if aux_res == "disk_io" else min_peak_start
            return await loader(
                session,
                aux_src,
                ctx,
                required=False,
                dir_cache=dir_cache,
                window_start_ts=aux_w_start,
                window_end_ts=max_peak_end + 1.0,
                safety_margin_s=max(aux_step_s * 2.0, MIN_PERIODIC_SAFETY_MARGIN_S),
                _dir_lock=dir_lock,
                _dir_errors=dir_errors,
            )

        proc_step_s = float(ctx.expected_step_for("process", 300))
        aux_results = await asyncio.gather(
            *(_load_aux_resource(aux_res) for aux_res in aux_resources),
            loader(
                session,
                "process",
                ctx,
                required=False,
                dir_cache=dir_cache,
                window_start_ts=min_peak_start,
                window_end_ts=max_peak_end + 1.0,
                safety_margin_s=max(proc_step_s * 2.0, MIN_PERIODIC_SAFETY_MARGIN_S),
                _dir_lock=dir_lock,
                _dir_errors=dir_errors,
            ),
            return_exceptions=True,
        )
        for item in aux_results:
            if isinstance(item, BaseException):
                raise item

        aux_loaded: dict[str, LoadedSource] = {}
        for aux_res, loaded_aux in zip(aux_resources, aux_results[:-1], strict=True):
            assert isinstance(loaded_aux, LoadedSource)
            aux_src = _resource_to_src(aux_res)
            aux_loaded[aux_res] = loaded_aux
            if loaded_aux.permission_denied:
                warnings.extend(loaded_aux.read_warnings)
            elif not loaded_aux.exists and aux_res != "gpu":
                warnings.append(
                    f"Дополнительный ряд {aux_src} отсутствует; сопоставление по {aux_res} на пиках недоступно."
                )

        proc_loaded = aux_results[-1]
        assert isinstance(proc_loaded, LoadedSource)
        if not proc_loaded.exists or proc_loaded.permission_denied:
            warnings.extend(proc_loaded.read_warnings)
            warnings.append(
                "Замеры процессов (process) недоступны; ведущие процессы на пиковых интервалах не определены."
            )

    peak_specs.sort(key=lambda item: (item[0], item[2] or ""))
    proc_step = float(ctx.expected_step_for("process", 300)) * 1.5
    missing_proc_on_peak = False
    rows: list[dict[str, JsonValue]] = []

    for p_start, p_end, device, vals in peak_specs:
        other_resources: dict[str, JsonValue] = {}
        for aux_res, loaded_aux in aux_loaded.items():
            if not loaded_aux.exists or not loaded_aux.observations:
                continue
            if aux_res == "disk_io":
                dio_step = float(ctx.expected_step_for("diskio", 300)) * 1.5
                dev_map, _ = _extract_diskio_device_series(
                    loaded_aux.observations, p_start - dio_step, p_end + 1.0, max_step_s=dio_step
                )
                dev_summary: dict[str, JsonValue] = {}
                for dname, dpairs in dev_map.items():
                    in_peak = [pct for t1, t2, pct in dpairs if t2 >= p_start and t1 <= p_end]
                    if in_peak:
                        dev_summary[dname] = {
                            "avg_pct": round_stat(mean(in_peak), 2),
                            "max_pct": round_stat(max(in_peak), 2),
                        }
                if dev_summary:
                    other_resources["disk_io"] = dev_summary
            else:
                pts = _extract_scalar_series(aux_res, loaded_aux.observations, p_start, p_end + 1e-6)
                if pts:
                    aux_vals = [v for _, v in pts]
                    other_resources[aux_res] = {
                        "avg_pct": round_stat(mean(aux_vals), 2),
                        "max_pct": round_stat(max(aux_vals), 2),
                    }

        top_procs = (
            _summarize_processes_for_interval(
                proc_loaded.observations,
                p_start,
                p_end,
                resource,
                proc_step,
            )
            if proc_loaded.exists and proc_loaded.observations
            else []
        )
        if proc_loaded.exists and not top_procs:
            missing_proc_on_peak = True

        row: dict[str, JsonValue] = {
            "resource": resource,
            "start": format_utc_iso(p_start),
            "end": format_utc_iso(p_end),
            "avg_pct": round_stat(mean(vals), 2),
            "max_pct": round_stat(max(vals), 2),
            "sample_count": len(vals),
            "other_resources": other_resources,
            "top_processes": top_procs,
        }
        if device is not None:
            row["device"] = device
        rows.append(row)

    if missing_proc_on_peak:
        warnings.append(
            "За часть пиковых интервалов отсутствуют сопоставимые замеры процессов (process)."
        )

    return attach_history_meta(
        "host.load_peaks",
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
# 2. host.load_profile
# ---------------------------------------------------------------------------


def _build_profile_summary_row(
    *,
    resource: str,
    step: str,
    grouping_tz: str,
    expected_buckets: Sequence[str],
    values_by_bucket: Mapping[str, list[float]],
    device: str | None = None,
) -> dict[str, JsonValue]:
    groups: list[JsonValue] = []
    non_empty_avgs: list[tuple[float, str]] = []
    total_samples = 0

    for bucket in expected_buckets:
        vals = values_by_bucket.get(bucket, [])
        if vals:
            avg_v = round_stat(mean(vals), 4)
            p95_v = round_stat(p95_linear(vals), 4)
            max_v = round_stat(max(vals), 4)
            total_samples += len(vals)
            non_empty_avgs.append((avg_v, bucket))
            groups.append(
                {
                    "bucket": bucket,
                    "sample_count": len(vals),
                    "avg_pct": avg_v,
                    "p95_pct": p95_v,
                    "max_pct": max_v,
                }
            )
        else:
            # Empty group stays strictly without fabricated estimates (H-P5-T08)
            groups.append(
                {
                    "bucket": bucket,
                    "sample_count": 0,
                    "avg_pct": None,
                    "p95_pct": None,
                    "max_pct": None,
                }
            )

    ranked = sorted(non_empty_avgs, key=lambda pair: (pair[0], pair[1]))
    n_nonempty = len(ranked)
    k = min(3, max(1, n_nonempty // 2)) if n_nonempty >= 2 else n_nonempty
    quiet_windows: list[JsonValue] = [
        {"bucket": b, "avg_pct": a} for a, b in ranked[:k]
    ]
    busy_windows: list[JsonValue] = [
        {"bucket": b, "avg_pct": a} for a, b in sorted(ranked[-k:], key=lambda pair: (-pair[0], pair[1]))
    ] if k > 0 else []

    row: dict[str, JsonValue] = {
        "resource": resource,
        "unit": "%",
        "step": step,
        "grouping_tz": grouping_tz,
        "groups": groups,
        "quiet_windows": quiet_windows,
        "busy_windows": busy_windows,
        "sample_count": total_samples,
    }
    if device is not None:
        row["device"] = device
    return row


async def host_load_profile(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, LoadProfileArgs):
        raise TypeError(f"Для host.load_profile ожидается LoadProfileArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("host.load_profile", arguments)
    if pre_err is not None:
        return attach_validation_meta("host.load_profile", arguments, pre_err)

    ctx = ctx_or_default(context)
    loader = resolve_source_loader()
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    resource = arguments.resource
    step = arguments.step
    primary_src = _resource_to_src(resource)
    step_s = float(ctx.expected_step_for(primary_src, 300))
    max_step_s = step_s * 1.5

    dir_cache: dict[str, list[DirEntry]] = {}
    async with reader.open_session(timeout_s) as session:
        loaded = await loader(
            session,
            primary_src,
            ctx,
            required=(resource != "gpu"),
            dir_cache=dir_cache,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=max(step_s * 2.0, MIN_PERIODIC_SAFETY_MARGIN_S),
        )

        if not loaded.exists:
            if loaded.permission_denied:
                return attach_history_meta(
                    "host.load_profile",
                    arguments,
                    infra_error(
                        subcode="permission-denied",
                        comment=f"Нет прав на чтение источника {primary_src}.",
                        example="Проверьте права учётки на чтение каталога и файлов логов.",
                    ),
                    SafeCoverageBounds(coverage_status="no_data"),
                )
            return attach_history_meta(
                "host.load_profile",
                arguments,
                no_data(window, earliest=None),
                SafeCoverageBounds(coverage_status="no_data"),
            )

        warnings: list[str] = list(loaded.read_warnings)
        warnings.extend(loaded.issue_warnings_for_window(w_start, w_end))

        cov = evaluate_periodic_coverage(
            loaded.observations,
            w_start,
            w_end,
            expected_step_s=step_s,
            src=primary_src,
        )
        if not cov.full_coverage:
            warnings.extend(cov.warnings)

        group_tz, grouping_tz_label = resolve_grouping_tz(window)
        expected_buckets = expected_profile_buckets(window, step, group_tz)
        rows: list[dict[str, JsonValue]] = []

        if resource == "disk_io":
            dev_series, dio_warns = _extract_diskio_device_series(
                loaded.observations,
                w_start,
                w_end,
                max_step_s=max_step_s,
            )
            warnings.extend(dio_warns)
            if not dev_series:
                if not loaded.all_files_read:
                    loaded = await loader(
                        session,
                        primary_src,
                        ctx,
                        required=(resource != "gpu"),
                        dir_cache=dir_cache,
                    )
                return attach_history_meta(
                    "host.load_profile",
                    arguments,
                    no_data(window, earliest=loaded.earliest_dt()),
                    SafeCoverageBounds(coverage_status="no_data"),
                )
            for dev, pairs in sorted(dev_series.items()):
                buckets: dict[str, list[float]] = defaultdict(list)
                for t_start, _t_end, pct in pairs:
                    local_dt = datetime.fromtimestamp(t_start, tz=UTC).astimezone(group_tz)
                    bkey = f"{local_dt.hour:02d}" if step == "hour" else local_dt.date().isoformat()
                    buckets[bkey].append(pct)
                rows.append(
                    _build_profile_summary_row(
                        resource="disk_io",
                        step=step,
                        grouping_tz=grouping_tz_label,
                        expected_buckets=expected_buckets,
                        values_by_bucket=buckets,
                        device=dev,
                    )
                )
        else:
            pts = _extract_scalar_series(resource, loaded.observations, w_start, w_end)
            if not pts:
                if not loaded.all_files_read:
                    loaded = await loader(
                        session,
                        primary_src,
                        ctx,
                        required=(resource != "gpu"),
                        dir_cache=dir_cache,
                    )
                return attach_history_meta(
                    "host.load_profile",
                    arguments,
                    no_data(window, earliest=loaded.earliest_dt()),
                    SafeCoverageBounds(coverage_status="no_data"),
                )
            buckets = defaultdict(list)
            for ts, pct in pts:
                local_dt = datetime.fromtimestamp(ts, tz=UTC).astimezone(group_tz)
                bkey = f"{local_dt.hour:02d}" if step == "hour" else local_dt.date().isoformat()
                buckets[bkey].append(pct)
            rows.append(
                _build_profile_summary_row(
                    resource=resource,
                    step=step,
                    grouping_tz=grouping_tz_label,
                    expected_buckets=expected_buckets,
                    values_by_bucket=buckets,
                )
            )

    if not cov.full_coverage or loaded.issues_in_window(w_start, w_end):
        warnings.append(
            f"Сравнение интервалов профиля {resource} ограничено пропусками или ошибками разбора в окне."
        )

    return attach_history_meta(
        "host.load_profile",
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
# 3. host.volumes_usage
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _VolumePoint:
    ts: float
    total: int
    used: int
    free: int
    used_pct: float
    fstype: str


async def host_volumes_usage(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, VolumesUsageArgs):
        raise TypeError(f"Для host.volumes_usage ожидается VolumesUsageArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("host.volumes_usage", arguments)
    if pre_err is not None:
        return attach_validation_meta("host.volumes_usage", arguments, pre_err)

    ctx = ctx_or_default(context)
    loader = resolve_source_loader()
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    step_s = float(ctx.expected_step_for("volumes", 3600))
    max_step_s = step_s * 1.5

    async with reader.open_session(timeout_s) as session:
        loaded = await loader(session, "volumes", ctx, required=True)

    warnings: list[str] = list(loaded.read_warnings)
    window_issues = loaded.issues_in_window(w_start, w_end)
    warnings.extend(item.format_warning() for item in window_issues)
    has_unsupported_in_window = any(item.issue.kind == "unsupported_version" for item in window_issues)

    by_volume: dict[tuple[str, str], dict[float, _VolumePoint]] = defaultdict(dict)
    for obs in loaded.observations:
        if not obs.is_domain:
            continue
        ts = obs.effective_ts
        if not (w_start <= ts < w_end):
            continue
        total = obs.fields.get("total")
        used = obs.fields.get("used")
        free = obs.fields.get("free")
        if not (is_finite_number(total) and is_finite_number(used) and is_finite_number(free)):
            continue
        if float(total) <= 0 or float(used) < 0 or float(free) < 0:
            continue
        mountpoint = obs.tags.get("path") or obs.tags.get("mountpoint") or str(obs.fields.get("path") or "")
        if not mountpoint:
            continue
        device = obs.tags.get("device") or ""
        fstype = obs.tags.get("fstype") or ""
        raw_pct = obs.fields.get("used_percent")
        used_pct = float(raw_pct) if is_finite_number(raw_pct) else (100.0 * float(used) / float(total))
        by_volume[(mountpoint, device)][ts] = _VolumePoint(
            ts=ts,
            total=int(total),
            used=int(used),
            free=int(free),
            used_pct=used_pct,
            fstype=fstype,
        )

    if not by_volume:
        return attach_history_meta(
            "host.volumes_usage",
            arguments,
            no_data(window, earliest=loaded.earliest_dt()),
            SafeCoverageBounds(coverage_status="no_data"),
        )

    cov = evaluate_periodic_coverage(
        loaded.observations,
        w_start,
        w_end,
        expected_step_s=step_s,
        src="volumes",
    )
    if not cov.full_coverage:
        warnings.extend(cov.warnings)

    n_full_steps = int((w_end - w_start) // step_s)
    rows: list[dict[str, JsonValue]] = []

    for (mountpoint, device), pts_map in by_volume.items():
        snaps = [pts_map[ts] for ts in sorted(pts_map)]
        first = snaps[0]
        last = snaps[-1]
        horizon_days = (last.ts - first.ts) / SECONDS_PER_DAY if len(snaps) >= 2 else 0.0

        capacity_constant = len({s.total for s in snaps}) == 1
        growth_bytes_per_day: float | None = None
        if len(snaps) >= 2 and last.ts > first.ts and capacity_constant:
            growth_bytes_per_day = (last.used - first.used) / horizon_days

        forecast_days: float | None = None
        forecast_full_at: str | None = None
        forecast_reason: str | None = None

        if len(snaps) < 2 or last.ts <= first.ts:
            forecast_reason = (
                "Недостаточно снимков для расчёта роста и прогноза "
                "(требуется не менее двух снимков с разным временем)."
            )
        elif not capacity_constant:
            forecast_reason = (
                "Ёмкость тома изменялась в пределах окна; прогноз по несопоставимым снимкам не строится."
            )
        elif (first.ts - w_start) > step_s or (w_end - last.ts) > step_s:
            forecast_reason = (
                "Первая или последняя точка ряда отстоит от границ окна более чем на один шаг сбора; "
                "покрытие окна неполное."
            )
        elif has_unsupported_in_window or any(
            (snaps[i].ts - snaps[i - 1].ts) > max_step_s for i in range(1, len(snaps))
        ) or (n_full_steps >= 2 and len(snaps) < n_full_steps):
            forecast_reason = (
                "В ряде наблюдений тома имеются разрывы или пропущенные шаги сбора; прогноз не строится."
            )
        elif growth_bytes_per_day is None or growth_bytes_per_day <= 0:
            forecast_reason = "За наблюдаемый период положительный рост занятого места отсутствует."
        else:
            raw_days = last.free / growth_bytes_per_day
            forecast_days = round_stat(raw_days, 2)
            forecast_full_at = format_utc_iso(last.ts + raw_days * SECONDS_PER_DAY)

        row: dict[str, JsonValue] = {
            "mountpoint": mountpoint,
            "device": device,
            "fstype": last.fstype,
            "capacity_bytes": last.total,
            "used_bytes": last.used,
            "free_bytes": last.free,
            "used_pct": round_stat(last.used_pct, 2),
            "latest_snapshot_at": format_utc_iso(last.ts),
            "observed_from": format_utc_iso(first.ts),
            "observed_to": format_utc_iso(last.ts),
            "snapshot_count": len(snaps),
            "observation_horizon_days": round_stat(horizon_days, 4),
            "growth_bytes_per_day": (
                round_stat(growth_bytes_per_day, 2) if growth_bytes_per_day is not None else None
            ),
            "forecast_days": forecast_days,
            "forecast_full_at": forecast_full_at,
            "forecast_unavailable_reason": forecast_reason,
        }
        rows.append(row)

    rows.sort(key=lambda r: (-json_float(r["used_pct"]), str(r["mountpoint"])))

    return attach_history_meta(
        "host.volumes_usage",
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
# 4. host.dir_sizes
# ---------------------------------------------------------------------------


async def host_dir_sizes(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    _ = arguments
    ctx = ctx_or_default(context)
    loader = resolve_source_loader()

    async with reader.open_session(timeout_s) as session:
        loaded = await loader(session, "dirs", ctx, required=True)

    warnings: list[str] = list(loaded.read_warnings)
    warnings.extend(loaded.all_issue_warnings())

    valid_entries: list[tuple[float, str, ParsedObservation, int]] = []
    for obs in loaded.observations:
        if not obs.is_domain:
            continue
        dir_path = obs.tags.get("dir") or obs.tags.get("path") or str(obs.fields.get("path") or "")
        if not dir_path:
            continue
        raw_size = obs.fields.get("size_bytes", obs.fields.get("size", obs.fields.get("logical_bytes")))
        if not is_finite_number(raw_size) or float(raw_size) < 0:
            continue
        valid_entries.append((obs.effective_ts, dir_path, obs, int(raw_size)))

    if not valid_entries:
        return attach_history_meta(
            "host.dir_sizes",
            arguments,
            infra_error(
                subcode="source-missing",
                comment="В источнике dirs отсутствуют пригодные датированные снимки размеров каталогов.",
                example="Проверьте наличие актуального снимка размеров каталогов на сервере.",
            ),
            SafeCoverageBounds(coverage_status="no_data"),
        )

    latest_ts = max(item[0] for item in valid_entries)
    # Keep entries belonging to the latest snapshot batch (within 60 s of latest_ts), latest per path
    latest_by_path: dict[str, tuple[float, ParsedObservation, int]] = {}
    for ts, dir_path, obs, size_bytes in valid_entries:
        if latest_ts - ts <= 60.0:
            prev = latest_by_path.get(dir_path)
            if prev is None or ts >= prev[0]:
                latest_by_path[dir_path] = (ts, obs, size_bytes)

    rows: list[dict[str, JsonValue]] = []
    for dir_path, (ts, obs, size_bytes) in latest_by_path.items():
        incomplete = bool(obs.fields.get("incomplete"))
        inacc_count_raw = obs.fields.get("inaccessible_count")
        inacc_count = int(inacc_count_raw) if is_finite_number(inacc_count_raw) else 0
        if inacc_count > 0:
            incomplete = True

        inacc_paths: list[JsonValue] = []
        raw_inacc = obs.fields.get("inaccessible_paths")
        if isinstance(raw_inacc, str) and raw_inacc.strip():
            try:
                parsed_inacc = json.loads(raw_inacc)
                if isinstance(parsed_inacc, list):
                    inacc_paths = [str(p) for p in parsed_inacc]
            except json.JSONDecodeError:
                pass
        elif isinstance(raw_inacc, list):
            inacc_paths = [str(p) for p in raw_inacc]

        if incomplete:
            warnings.append(
                f"Снимок каталога {dir_path} неполон: недоступно объектов — {inacc_count or len(inacc_paths)}."
            )

        row: dict[str, JsonValue] = {
            "path": dir_path,
            "size_bytes": size_bytes,
            "snapshot_at": format_utc_iso(ts),
            "incomplete": incomplete,
        }
        if is_finite_number(obs.fields.get("count")):
            row["file_count"] = int(obs.fields["count"])
        if inacc_paths:
            row["inaccessible_paths"] = inacc_paths
        rows.append(row)

    rows.sort(key=lambda r: (-json_int(r["size_bytes"]), str(r["path"])))
    obs_at = format_utc_iso(latest_ts)
    incomplete_count = sum(1 for r in rows if r.get("incomplete") is True)
    has_snap_issues = (
        bool(loaded.read_warnings)
        or bool(loaded.all_issue_warnings())
        or incomplete_count > 0
    )
    snap_bounds = safe_snapshot_coverage_bounds(
        observed_at=obs_at,
        has_issues=has_snap_issues,
        gaps_count=incomplete_count,
        segments_count=len(rows),
        streams_total=len(rows),
        streams_ok=len(rows),
    )

    return attach_history_meta(
        "host.dir_sizes",
        arguments,
        Observation(
            data=rows,
            observed_at=obs_at,
            warnings=dedup_warnings(warnings),
            truncated=False,
        ),
        snap_bounds,
    )


# ---------------------------------------------------------------------------
# 5. host.process_top
# ---------------------------------------------------------------------------


def _extract_proc_gpu_pct(obs: ParsedObservation) -> float | None:
    for key in ("gpu_usage", "gpu_pct", "utilization_gpu", "gpu_busy_percent"):
        val = obs.fields.get(key)
        if is_finite_number(val) and 0.0 <= float(val) <= 100.0:
            return float(val)
    return None


async def host_process_top(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, ProcessTopArgs):
        raise TypeError(f"Для host.process_top ожидается ProcessTopArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("host.process_top", arguments)
    if pre_err is not None:
        return attach_validation_meta("host.process_top", arguments, pre_err)

    ctx = ctx_or_default(context)
    loader = resolve_source_loader()
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    resource = arguments.resource
    step_s = float(ctx.expected_step_for("process", 300))
    max_step_s = step_s * 1.5

    dir_cache: dict[str, list[DirEntry]] = {}
    async with reader.open_session(timeout_s) as session:
        loaded = await loader(
            session,
            "process",
            ctx,
            required=(resource != "gpu"),
            dir_cache=dir_cache,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=max(step_s * 2.0, MIN_PERIODIC_SAFETY_MARGIN_S),
        )

        if not loaded.exists:
            if loaded.permission_denied:
                return attach_history_meta(
                    "host.process_top",
                    arguments,
                    infra_error(
                        subcode="permission-denied",
                        comment="Нет прав на чтение источника процессов (process).",
                        example="Проверьте права учётки на чтение каталога и файлов логов.",
                    ),
                    SafeCoverageBounds(coverage_status="no_data"),
                )
            return attach_history_meta(
                "host.process_top",
                arguments,
                no_data(window, earliest=None),
                SafeCoverageBounds(coverage_status="no_data"),
            )

        warnings: list[str] = list(loaded.read_warnings)
        warnings.extend(loaded.issue_warnings_for_window(w_start, w_end))

        cov = evaluate_periodic_coverage(
            loaded.observations,
            w_start,
            w_end,
            expected_step_s=step_s,
            src="process",
        )
        if not cov.full_coverage:
            warnings.extend(cov.warnings)

        # Group strictly by process instance identity (pid, created_at)
        instances: dict[tuple[int, int | str | None], list[ParsedObservation]] = defaultdict(list)
        earliest_gpu_proc_ts: float | None = None

        for obs in loaded.observations:
            if not obs.is_domain:
                continue
            if (
                resource == "gpu"
                and _extract_proc_gpu_pct(obs) is not None
                and (earliest_gpu_proc_ts is None or obs.effective_ts < earliest_gpu_proc_ts)
            ):
                earliest_gpu_proc_ts = obs.effective_ts
            if not (w_start <= obs.effective_ts < w_end):
                continue
            raw_pid = obs.fields.get("pid")
            if is_strict_int(raw_pid):
                pid = raw_pid
            elif is_non_empty_str(obs.tags.get("pid")) and str(obs.tags.get("pid")).isdigit():
                pid = int(obs.tags["pid"])
            else:
                continue
            raw_created = obs.fields.get("created_at")
            created_key: int | str | None = (
                int(raw_created)
                if is_strict_int(raw_created)
                else (str(raw_created) if is_non_empty_str(raw_created) else None)
            )
            instances[(pid, created_key)].append(obs)

        if not instances:
            if not loaded.all_files_read:
                full_loaded = await loader(
                    session,
                    "process",
                    ctx,
                    required=(resource != "gpu"),
                    dir_cache=dir_cache,
                )
                if resource == "gpu":
                    gpu_ts = [
                        o.effective_ts
                        for o in full_loaded.observations
                        if o.is_domain and _extract_proc_gpu_pct(o) is not None
                    ]
                    earliest_gpu_proc_ts = min(gpu_ts) if gpu_ts else None
                else:
                    loaded = full_loaded
            earliest = ts_to_dt(earliest_gpu_proc_ts) if resource == "gpu" and earliest_gpu_proc_ts else (
                None if resource == "gpu" else loaded.earliest_dt()
            )
            return attach_history_meta(
                "host.process_top",
                arguments,
                no_data(window, earliest=earliest),
                SafeCoverageBounds(coverage_status="no_data"),
            )

        rows: list[tuple[bool, float, dict[str, JsonValue]]] = []
        unknown_io_instances: list[str] = []

        for (pid, created_key), items in instances.items():
            items.sort(key=lambda o: o.effective_ts)
            # Deduplicate identical timestamps within same instance keeping last
            dedup_items: dict[float, ParsedObservation] = {o.effective_ts: o for o in items}
            ordered = [dedup_items[t] for t in sorted(dedup_items)]
            pname = (
                ordered[-1].tags.get("process_name")
                or str(ordered[-1].fields.get("process_name") or ordered[-1].fields.get("comm") or f"pid-{pid}")
            )
            obs_from = format_utc_iso(ordered[0].effective_ts)
            obs_to = format_utc_iso(ordered[-1].effective_ts)

            if resource == "cpu":
                vals = [float(o.fields["cpu_usage"]) for o in ordered if is_finite_number(o.fields.get("cpu_usage"))]
                if not vals:
                    continue
                avg_v = round_stat(mean(vals), 2)
                max_v = round_stat(max(vals), 2)
                row: dict[str, JsonValue] = {
                    "pid": pid,
                    "created_at": created_key,
                    "process_name": pname,
                    "resource": "cpu",
                    "unit": "%",
                    "value": avg_v,
                    "avg_cpu_pct": avg_v,
                    "max_cpu_pct": max_v,
                    "observed_from": obs_from,
                    "observed_to": obs_to,
                    "sample_count": len(vals),
                }
                rows.append((True, avg_v, row))

            elif resource == "mem":
                vals = [float(o.fields["memory_rss"]) for o in ordered if is_finite_number(o.fields.get("memory_rss"))]
                if not vals:
                    continue
                avg_rss = round(mean(vals))
                max_rss = round(max(vals))
                row = {
                    "pid": pid,
                    "created_at": created_key,
                    "process_name": pname,
                    "resource": "mem",
                    "unit": "bytes",
                    "value": avg_rss,
                    "avg_rss_bytes": avg_rss,
                    "max_rss_bytes": max_rss,
                    "observed_from": obs_from,
                    "observed_to": obs_to,
                    "sample_count": len(vals),
                }
                rows.append((True, float(avg_rss), row))

            elif resource == "gpu":
                vals = [v for o in ordered if (v := _extract_proc_gpu_pct(o)) is not None]
                if not vals:
                    continue
                avg_gpu = round_stat(mean(vals), 2)
                max_gpu = round_stat(max(vals), 2)
                row = {
                    "pid": pid,
                    "created_at": created_key,
                    "process_name": pname,
                    "resource": "gpu",
                    "unit": "%",
                    "value": avg_gpu,
                    "avg_gpu_pct": avg_gpu,
                    "max_gpu_pct": max_gpu,
                    "observed_from": obs_from,
                    "observed_to": obs_to,
                    "sample_count": len(vals),
                }
                rows.append((True, avg_gpu, row))

            elif resource == "disk_io":
                pts = [
                    (o.effective_ts, float(o.fields["disk_read_bytes"]), float(o.fields["disk_write_bytes"]))
                    for o in ordered
                    if is_finite_number(o.fields.get("disk_read_bytes"))
                    and is_finite_number(o.fields.get("disk_write_bytes"))
                ]
                if not pts:
                    continue
                total_delta = 0.0
                total_dt = 0.0
                segments: list[tuple[float, float]] = []
                for (t1, r1, w1), (t2, r2, w2) in itertools.pairwise(pts):
                    dt = t2 - t1
                    if dt <= 0 or dt > max_step_s:
                        continue
                    if r2 < r1 or w2 < w1:
                        continue
                    total_delta += (r2 - r1) + (w2 - w1)
                    total_dt += dt
                    if segments and segments[-1][1] == t1:
                        segments[-1] = (segments[-1][0], t2)
                    else:
                        segments.append((t1, t2))

                cov_ivs = [CoverageInterval(s, e) for s, e in segments]
                if total_dt > 0:
                    bps = round_stat(total_delta / total_dt, 2)
                    row = {
                        "pid": pid,
                        "created_at": created_key,
                        "process_name": pname,
                        "resource": "disk_io",
                        "unit": "bytes/s",
                        "value": bps,
                        "bytes_per_sec": bps,
                        "observed_from": obs_from,
                        "observed_to": obs_to,
                        "covered_intervals": format_interval_list(cov_ivs),
                        "sample_count": len(pts),
                    }
                    rows.append((True, bps, row))
                else:
                    unknown_io_instances.append(f"{pname}(pid={pid})")
                    row = {
                        "pid": pid,
                        "created_at": created_key,
                        "process_name": pname,
                        "resource": "disk_io",
                        "unit": "bytes/s",
                        "value": None,
                        "bytes_per_sec": None,
                        "observed_from": obs_from,
                        "observed_to": obs_to,
                        "covered_intervals": [],
                        "sample_count": len(pts),
                    }
                    rows.append((False, -1.0, row))

        if not rows:
            if not loaded.all_files_read:
                full_loaded = await loader(
                    session,
                    "process",
                    ctx,
                    required=(resource != "gpu"),
                    dir_cache=dir_cache,
                )
                if resource == "gpu":
                    gpu_ts = [
                        o.effective_ts
                        for o in full_loaded.observations
                        if o.is_domain and _extract_proc_gpu_pct(o) is not None
                    ]
                    earliest_gpu_proc_ts = min(gpu_ts) if gpu_ts else None
                else:
                    loaded = full_loaded
            if resource == "gpu":
                earliest_gpu = ts_to_dt(earliest_gpu_proc_ts) if earliest_gpu_proc_ts is not None else None
                return attach_history_meta(
                    "host.process_top",
                    arguments,
                    no_data(window, earliest=earliest_gpu),
                    SafeCoverageBounds(coverage_status="no_data"),
                )
            return attach_history_meta(
                "host.process_top",
                arguments,
                no_data(window, earliest=loaded.earliest_dt()),
                SafeCoverageBounds(coverage_status="no_data"),
            )

    if unknown_io_instances:
        sample_names = ", ".join(unknown_io_instances[:5])
        warnings.append(
            f"Для экземпляров процесса с единственным замером или без пригодных пар ({sample_names}) "
            "скорость disk_io не определена."
        )

    # Known numeric values descending first, then unknown-speed rows
    rows.sort(key=lambda item: (0 if item[0] else 1, -item[1], str(item[2]["process_name"]), json_int(item[2]["pid"])))

    return attach_history_meta(
        "host.process_top",
        arguments,
        Observation(
            data=[item[2] for item in rows],
            period=window,
            warnings=dedup_warnings(warnings),
            truncated=False,
        ),
        safe_coverage_bounds_from_evaluations((cov,)),
    )


__all__ = [
    "host_dir_sizes",
    "host_load_peaks",
    "host_load_profile",
    "host_process_top",
    "host_volumes_usage",
]

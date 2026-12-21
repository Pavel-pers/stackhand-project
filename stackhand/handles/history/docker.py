"""Docker Type-A handles: docker.container_events and docker.container_resources."""

from __future__ import annotations

import itertools
from collections import defaultdict
from collections.abc import Sequence

from pydantic import JsonValue

from .._common import (
    attach_validation_meta,
    ctx_or_default,
    format_utc_iso,
    is_finite_number,
    is_non_empty_str,
)
from .._context import HostRuntimeContext
from ..catalog import Arguments, Window24hArgs
from ..observations import (
    ParsedObservation,
    evaluate_event_coverage,
    evaluate_periodic_coverage,
)
from ..results import HandleResult, Observation, no_data
from ..ssh import DirEntry, HostReader
from ..telemetry import SafeCoverageBounds, safe_coverage_bounds_from_evaluations
from ..validation import validate_handle_arguments
from ._common import (
    DEFAULT_EVENT_SAFETY_MARGIN_S,
    MIN_PERIODIC_SAFETY_MARGIN_S,
    attach_history_meta,
    dedup_warnings,
    format_interval_list,
    format_intervals_text,
    mean,
    round_stat,
)
from .reader import detect_uncertain_cross_file_repeats, resolve_source_loader

# ---------------------------------------------------------------------------
# 13. docker.container_events
# ---------------------------------------------------------------------------


async def docker_container_events(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, Window24hArgs):
        raise TypeError(
            f"Для docker.container_events ожидается Window24hArgs, получено {type(arguments).__name__}."
        )
    pre_err = validate_handle_arguments("docker.container_events", arguments)
    if pre_err is not None:
        return attach_validation_meta("docker.container_events", arguments, pre_err)

    ctx = ctx_or_default(context)
    loader = resolve_source_loader()
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()

    async with reader.open_session(timeout_s) as session:
        loaded = await loader(
            session,
            "container_events",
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
        src="container_events",
        parse_issues=[i.issue for i in window_issues],
    )

    if not cov.covered_intervals and not cov.domain_events:
        return attach_history_meta(
            "docker.container_events",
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
                f"Источник container_events: фактически покрытые участки окна — "
                f"{format_intervals_text(cov.covered_intervals)}."
            )
        warnings.extend(w for w in cov.warnings if not w.startswith("Строка "))

    # Group strictly by container_id so reusing a container name preserves instance boundary (H-P5-T14)
    by_cid: dict[str, list[ParsedObservation]] = defaultdict(list)
    for ev in cov.domain_events:
        cid = str(ev.fields.get("container_id") or ev.fields.get("id") or ev.tags.get("container_id") or "")
        if not cid:
            cname_fallback = str(ev.fields.get("container_name") or ev.tags.get("container_name") or "unknown")
            cid = f"unknown:{cname_fallback}"
        by_cid[cid].append(ev)

    gap_times = [g.start for g in cov.gaps]

    def _has_gap_between(t1: float, t2: float) -> bool:
        return any(t1 <= gt <= t2 for gt in gap_times)

    rows: list[dict[str, JsonValue]] = []
    for cid, evs in by_cid.items():
        evs.sort(key=lambda e: e.effective_ts)
        cname = next(
            (
                str(e.fields.get("container_name") or e.tags.get("container_name") or e.fields.get("name"))
                for e in reversed(evs)
                if is_non_empty_str(e.fields.get("container_name") or e.tags.get("container_name") or e.fields.get("name"))
            ),
            "",
        )
        restart_count = 0
        last_die_ts: float | None = None
        last_die_start_ts: float | None = None
        event_items: list[JsonValue] = []

        for ev in evs:
            action = str(ev.fields.get("action") or ev.tags.get("action") or "unknown")
            low = action.lower()
            ts = ev.effective_ts

            if low == "die":
                last_die_ts = ts
            elif low == "start" and last_die_ts is not None and not _has_gap_between(last_die_ts, ts):
                restart_count += 1
                last_die_ts = None
                last_die_start_ts = ts
            elif low == "restart" or ev.fields.get("restart") is True:
                if last_die_start_ts is not None and abs(ts - last_die_start_ts) <= 5.0:
                    last_die_start_ts = None
                else:
                    restart_count += 1
                    last_die_ts = None

            ev_dict: dict[str, JsonValue] = {
                "event_ts": format_utc_iso(ts),
                "action": action,
                "name": str(
                    ev.fields.get("container_name") or ev.tags.get("container_name") or ev.fields.get("name") or cname
                ),
                "container_id": cid,
            }
            if is_non_empty_str(ev.fields.get("image")):
                ev_dict["image"] = str(ev.fields["image"])
            event_items.append(ev_dict)

        rows.append(
            {
                "container_id": cid,
                "name": cname,
                "restart_count": restart_count,
                "event_count": len(event_items),
                "first_event_at": format_utc_iso(evs[0].effective_ts),
                "last_event_at": format_utc_iso(evs[-1].effective_ts),
                "events": event_items,
            }
        )

    rows.sort(key=lambda r: (str(r["first_event_at"]), str(r["container_id"])))

    return attach_history_meta(
        "docker.container_events",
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
# 14. docker.container_resources
# ---------------------------------------------------------------------------


def _compute_counter_rate(
    pts: Sequence[tuple[float, float]],
    max_step_s: float,
) -> tuple[float | None, int]:
    """Compute average bytes/s from monotonic cumulative counter pairs, resetting segments on drop or gap."""
    ordered = sorted(pts, key=lambda p: p[0])
    total_delta = 0.0
    total_dt = 0.0
    resets = 0
    for (t1, v1), (t2, v2) in itertools.pairwise(ordered):
        dt = t2 - t1
        if dt <= 0 or dt > max_step_s:
            continue
        if v2 < v1:
            resets += 1
            continue
        total_delta += v2 - v1
        total_dt += dt
    if total_dt <= 0:
        return None, resets
    return round_stat(total_delta / total_dt, 2), resets


async def docker_container_resources(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, Window24hArgs):
        raise TypeError(
            f"Для docker.container_resources ожидается Window24hArgs, получено {type(arguments).__name__}."
        )
    pre_err = validate_handle_arguments("docker.container_resources", arguments)
    if pre_err is not None:
        return attach_validation_meta("docker.container_resources", arguments, pre_err)

    ctx = ctx_or_default(context)
    loader = resolve_source_loader()
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    step_s = float(ctx.expected_step_for("container_resources", 300))
    max_step_s = step_s * 1.5

    dir_cache: dict[str, list[DirEntry]] = {}
    async with reader.open_session(timeout_s) as session:
        loaded = await loader(
            session,
            "container_resources",
            ctx,
            required=True,
            dir_cache=dir_cache,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=max(step_s * 2.0, MIN_PERIODIC_SAFETY_MARGIN_S),
        )

        warnings: list[str] = list(loaded.read_warnings)
        warnings.extend(loaded.issue_warnings_for_window(w_start, w_end))

        window_domain = [
            obs
            for obs in loaded.observations
            if obs.is_domain and w_start <= obs.effective_ts < w_end
        ]
        if not window_domain:
            if not loaded.all_files_read:
                loaded = await loader(
                    session,
                    "container_resources",
                    ctx,
                    required=True,
                    dir_cache=dir_cache,
                )
            return attach_history_meta(
                "docker.container_resources",
                arguments,
                no_data(window, earliest=loaded.earliest_dt()),
                SafeCoverageBounds(coverage_status="no_data"),
            )

        cov = evaluate_periodic_coverage(
            loaded.observations,
            w_start,
            w_end,
            expected_step_s=step_s,
            src="container_resources",
        )
        if not cov.full_coverage:
            warnings.extend(cov.warnings)

        # Separate Engine-level summary (`docker` with `n_containers`) vs per-container observations
        empty_engine_confirmed = False
        by_cid: dict[str, list[ParsedObservation]] = defaultdict(list)

        for obs in window_domain:
            if obs.name == "docker" and "n_containers" in obs.fields:
                nc = obs.fields.get("n_containers")
                if is_finite_number(nc) and int(nc) == 0:
                    empty_engine_confirmed = True
                continue
            if obs.name == "docker" and not (
                obs.tags.get("container_id") or obs.fields.get("container_id") or obs.tags.get("container_name")
            ):
                continue

            cid = str(
                obs.tags.get("container_id")
                or obs.fields.get("container_id")
                or obs.fields.get("id")
                or ""
            )
            cname = str(obs.tags.get("container_name") or obs.fields.get("name") or "")
            if not cid:
                if not cname:
                    continue
                cid = f"name:{cname}"
            by_cid[cid].append(obs)

        if not by_cid:
            if empty_engine_confirmed:
                return attach_history_meta(
                    "docker.container_resources",
                    arguments,
                    Observation(
                        data=[],
                        period=window,
                        warnings=dedup_warnings(warnings),
                        truncated=False,
                    ),
                    safe_coverage_bounds_from_evaluations((cov,)),
                )
            if not loaded.all_files_read:
                loaded = await loader(
                    session,
                    "container_resources",
                    ctx,
                    required=True,
                    dir_cache=dir_cache,
                )
            return attach_history_meta(
                "docker.container_resources",
                arguments,
                no_data(window, earliest=loaded.earliest_dt()),
                SafeCoverageBounds(coverage_status="no_data"),
            )

    rows: list[dict[str, JsonValue]] = []
    for cid, obs_list in by_cid.items():
        obs_list.sort(key=lambda o: o.effective_ts)
        cname = next(
            (
                str(o.tags.get("container_name") or o.fields.get("name"))
                for o in reversed(obs_list)
                if is_non_empty_str(o.tags.get("container_name") or o.fields.get("name"))
            ),
            "",
        )

        cpu_vals: list[float] = []
        mem_bytes_vals: list[float] = []
        blkio_read_pts: list[tuple[float, float]] = []
        blkio_write_pts: list[tuple[float, float]] = []
        net_rx_pts: list[tuple[float, float]] = []
        net_tx_pts: list[tuple[float, float]] = []

        has_blkio_total = any(
            o.name == "docker_container_blkio" and o.tags.get("device") == "total" for o in obs_list
        )
        has_net_total = any(
            o.name == "docker_container_net" and o.tags.get("network") == "total" for o in obs_list
        )

        for obs in obs_list:
            ts = obs.effective_ts
            f = obs.fields

            # CPU (%)
            if obs.name == "docker_container_cpu":
                cpu_v = f.get("usage_percent")
                if not is_finite_number(cpu_v):
                    cpu_v = f.get("cpu_usage")
                if is_finite_number(cpu_v):
                    cpu_vals.append(float(cpu_v))
            elif is_finite_number(f.get("cpu_usage")):
                cpu_vals.append(float(f["cpu_usage"]))

            # Memory (bytes)
            if obs.name == "docker_container_mem":
                mem_v = f.get("usage")
                if not is_finite_number(mem_v):
                    mem_v = f.get("mem_usage")
                if is_finite_number(mem_v):
                    mem_bytes_vals.append(float(mem_v))
            elif is_finite_number(f.get("mem_usage")):
                mem_bytes_vals.append(float(f["mem_usage"]))

            # Cumulative Block IO counters (bytes); prefer device="total" when Telegraf emits both total & per-device
            if not (has_blkio_total and obs.name == "docker_container_blkio" and obs.tags.get("device") != "total"):
                for rk in ("io_service_bytes_recursive_read", "blkio_read_bytes", "read_bytes"):
                    if is_finite_number(f.get(rk)):
                        blkio_read_pts.append((ts, float(f[rk])))
                        break
                for wk in ("io_service_bytes_recursive_write", "blkio_write_bytes", "write_bytes"):
                    if is_finite_number(f.get(wk)):
                        blkio_write_pts.append((ts, float(f[wk])))
                        break

            # Cumulative Network counters (bytes); prefer network="total" when Telegraf emits both total & per-iface
            if not (has_net_total and obs.name == "docker_container_net" and obs.tags.get("network") != "total"):
                if is_finite_number(f.get("rx_bytes")):
                    net_rx_pts.append((ts, float(f["rx_bytes"])))
                if is_finite_number(f.get("tx_bytes")):
                    net_tx_pts.append((ts, float(f["tx_bytes"])))

        ctr_cov = evaluate_periodic_coverage(
            obs_list,
            w_start,
            w_end,
            expected_step_s=step_s,
            src="container_resources",
        )

        row: dict[str, JsonValue] = {
            "container_id": cid,
            "name": cname,
            "observed_from": format_utc_iso(obs_list[0].effective_ts),
            "observed_to": format_utc_iso(obs_list[-1].effective_ts),
            "covered_intervals": format_interval_list(ctr_cov.covered_intervals),
        }
        if cpu_vals:
            row["cpu"] = {
                "unit": "%",
                "avg_pct": round_stat(mean(cpu_vals), 2),
                "max_pct": round_stat(max(cpu_vals), 2),
                "sample_count": len(cpu_vals),
            }
        if mem_bytes_vals:
            row["mem"] = {
                "unit": "bytes",
                "avg_bytes": round(mean(mem_bytes_vals)),
                "max_bytes": round(max(mem_bytes_vals)),
                "sample_count": len(mem_bytes_vals),
            }

        total_resets = 0
        if blkio_read_pts or blkio_write_pts:
            read_rate, r_resets = _compute_counter_rate(blkio_read_pts, max_step_s)
            write_rate, w_resets = _compute_counter_rate(blkio_write_pts, max_step_s)
            total_resets += r_resets + w_resets
            row["blkio"] = {
                "unit": "bytes/s",
                "read_bytes_per_sec": read_rate,
                "write_bytes_per_sec": write_rate,
                "counter_resets": r_resets + w_resets,
            }
        if net_rx_pts or net_tx_pts:
            rx_rate, rx_resets = _compute_counter_rate(net_rx_pts, max_step_s)
            tx_rate, tx_resets = _compute_counter_rate(net_tx_pts, max_step_s)
            total_resets += rx_resets + tx_resets
            row["net"] = {
                "unit": "bytes/s",
                "rx_bytes_per_sec": rx_rate,
                "tx_bytes_per_sec": tx_rate,
                "counter_resets": rx_resets + tx_resets,
            }

        if total_resets > 0:
            warnings.append(
                f"Контейнер {cname or cid} ({cid}): обнаружен сброс накопительных счётчиков ({total_resets} раз); "
                "скорость вычислена раздельно по непрерывным отрезкам."
            )

        rows.append(row)

    rows.sort(key=lambda r: (str(r["name"]), str(r["observed_from"]), str(r["container_id"])))

    return attach_history_meta(
        "docker.container_resources",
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
    "docker_container_events",
    "docker_container_resources",
]

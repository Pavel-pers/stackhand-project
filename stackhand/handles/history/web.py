"""Web Type-A handles: web.errors and web.probes."""

from __future__ import annotations

from collections import Counter, defaultdict

from pydantic import JsonValue

from .._common import (
    attach_validation_meta,
    ctx_or_default,
    format_utc_iso,
    is_finite_number,
    is_non_empty_str,
)
from .._context import HostRuntimeContext
from ..catalog import Arguments, WebErrorsArgs, Window24hArgs
from ..observations import (
    CoverageEvaluation,
    ParsedObservation,
    evaluate_event_coverage,
    evaluate_periodic_coverage,
)
from ..results import HandleResult, Observation, no_data
from ..ssh import HostReader
from ..telemetry import SafeCoverageBounds, safe_coverage_bounds_from_evaluations
from ..validation import validate_handle_arguments
from ._common import (
    DEFAULT_EVENT_SAFETY_MARGIN_S,
    MIN_PERIODIC_SAFETY_MARGIN_S,
    attach_history_meta,
    dedup_warnings,
    format_interval_list,
    format_intervals_text,
    is_strict_int,
    json_int,
    json_str_list,
    mean,
    p95_linear,
    round_stat,
)
from .reader import detect_uncertain_cross_file_repeats, resolve_source_loader

# ---------------------------------------------------------------------------
# 11. web.errors
# ---------------------------------------------------------------------------


async def web_errors(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, WebErrorsArgs):
        raise TypeError(f"Для web.errors ожидается WebErrorsArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("web.errors", arguments)
    if pre_err is not None:
        return attach_validation_meta("web.errors", arguments, pre_err)

    ctx = ctx_or_default(context)
    loader = resolve_source_loader()
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    status_filter = arguments.status

    async with reader.open_session(timeout_s) as session:
        loaded = await loader(
            session,
            "web_errors",
            ctx,
            required=True,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=DEFAULT_EVENT_SAFETY_MARGIN_S,
        )

    window_issues = loaded.issues_in_window(w_start, w_end)
    warnings: list[str] = list(loaded.read_warnings)
    warnings.extend(item.format_warning() for item in window_issues)

    # Discover every logical site present in records (keeping each site isolated!)
    named_sites = sorted({obs.site for obs in loaded.observations if obs.site is not None})
    sites: list[str | None] = [*named_sites]
    if not sites and loaded.observations:
        sites = [None]

    if not sites:
        return attach_history_meta(
            "web.errors",
            arguments,
            no_data(window, earliest=loaded.earliest_dt()),
            SafeCoverageBounds(coverage_status="no_data"),
        )

    any_site_usable = False
    all_site_covs: list[CoverageEvaluation] = []
    usable_site_covs: list[CoverageEvaluation] = []
    rows: list[dict[str, JsonValue]] = []

    for site in sites:
        site_label = site if site is not None else "default"
        # Capture CoverageEvaluation BEFORE HTTP status filtering (O-03 03.3 / T03).
        site_cov = evaluate_event_coverage(
            loaded.observations,
            w_start,
            w_end,
            src="web_errors",
            site=site,
            parse_issues=[i.issue for i in window_issues],
        )
        all_site_covs.append(site_cov)
        if not site_cov.covered_intervals and not site_cov.domain_events:
            continue
        any_site_usable = True
        usable_site_covs.append(site_cov)

        warnings.extend(detect_uncertain_cross_file_repeats(loaded, w_start, w_end, site=site))
        if not site_cov.full_coverage:
            if site_cov.covered_intervals:
                warnings.append(
                    f"Сайт {site_label} (web_errors): подтверждённое покрытие окна — "
                    f"{format_intervals_text(site_cov.covered_intervals)}."
                )
            for w in site_cov.warnings:
                if not w.startswith("Строка "):
                    warnings.append(f"Сайт {site_label}: {w}")

        by_status: dict[int, list[ParsedObservation]] = defaultdict(list)
        unstructured_count = 0
        for ev in site_cov.domain_events:
            raw_code = ev.fields.get("status_code", ev.fields.get("status"))
            if not is_strict_int(raw_code) or not (400 <= raw_code <= 599):
                unstructured_count += 1
                continue
            if status_filter is not None and raw_code != status_filter:
                continue
            by_status[raw_code].append(ev)

        if unstructured_count > 0:
            warnings.append(
                f"Сайт {site_label}: пропущено {unstructured_count} записей без числового HTTP-кода 400–599; "
                "неструктурированные сообщения не включаются в HTTP-счётчики."
            )

        covered_serialized = format_interval_list(site_cov.covered_intervals)
        for code, evs in sorted(by_status.items()):
            evs.sort(key=lambda e: e.effective_ts)
            url_counts: Counter[str] = Counter()
            for ev in evs:
                raw_url = ev.fields.get("url")
                if is_non_empty_str(raw_url):
                    url_counts[raw_url] += 1
            row: dict[str, JsonValue] = {
                "site": site_label,
                "status": code,
                "count": len(evs),
                "first": format_utc_iso(evs[0].effective_ts),
                "last": format_utc_iso(evs[-1].effective_ts),
                "covered_intervals": covered_serialized,
                "coverage_complete": site_cov.full_coverage,
            }
            if url_counts:
                row["top_urls"] = [
                    {"url": u, "count": cnt}
                    for u, cnt in sorted(url_counts.items(), key=lambda p: (-p[1], p[0]))[:5]
                ]
            rows.append(row)

    if not any_site_usable:
        return attach_history_meta(
            "web.errors",
            arguments,
            no_data(window, earliest=loaded.earliest_dt()),
            safe_coverage_bounds_from_evaluations(all_site_covs, empty_status="no_data"),
        )

    rows.sort(key=lambda r: (str(r["site"]), -json_int(r["count"]), json_int(r["status"])))

    return attach_history_meta(
        "web.errors",
        arguments,
        Observation(
            data=rows,
            period=window,
            warnings=dedup_warnings(warnings),
            truncated=False,
        ),
        safe_coverage_bounds_from_evaluations(usable_site_covs, empty_status="no_data"),
    )


# ---------------------------------------------------------------------------
# 12. web.probes
# ---------------------------------------------------------------------------


def _classify_web_probe(obs: ParsedObservation) -> tuple[bool, str | None, float | None]:
    """Return ``(is_success, failure_reason, latency_ms_or_None)`` for one ``web_probe`` record."""
    fields = obs.fields
    rt = fields.get("response_time")
    latency_ms = float(rt) * 1000.0 if is_finite_number(rt) and float(rt) >= 0 else None

    result_code = fields.get("result_code")
    result_type = str(
        fields.get("result_type") or fields.get("result") or obs.tags.get("result") or ""
    ).strip().lower()
    http_code = fields.get("http_response_code")
    if not is_strict_int(http_code) and is_strict_int(fields.get("status_code")):
        http_code = fields.get("status_code")
    if not is_strict_int(http_code) and is_non_empty_str(obs.tags.get("status_code")):
        raw_sc = str(obs.tags["status_code"])
        if raw_sc.isdigit():
            http_code = int(raw_sc)

    failed_reason: str | None = None
    if is_strict_int(result_code) and result_code != 0:
        failed_reason = result_type or f"result_code={result_code}"
    elif result_type and result_type != "success":
        failed_reason = result_type
    elif is_strict_int(http_code) and http_code >= 400:
        failed_reason = f"http_{http_code}"
    elif is_strict_int(http_code) and http_code == 0:
        failed_reason = result_type or "no_response"

    return (failed_reason is None), failed_reason, latency_ms


async def web_probes(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, Window24hArgs):
        raise TypeError(f"Для web.probes ожидается Window24hArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("web.probes", arguments)
    if pre_err is not None:
        return attach_validation_meta("web.probes", arguments, pre_err)

    ctx = ctx_or_default(context)
    loader = resolve_source_loader()
    window = arguments.window
    w_start = window.start_utc.timestamp()
    w_end = window.end_utc.timestamp()
    step_s = float(ctx.expected_step_for("web_probe", 300))
    max_step_s = step_s * 1.5

    async with reader.open_session(timeout_s) as session:
        loaded = await loader(
            session,
            "web_probe",
            ctx,
            required=True,
            window_start_ts=w_start,
            window_end_ts=w_end,
            safety_margin_s=max(step_s * 2.0, MIN_PERIODIC_SAFETY_MARGIN_S),
        )

    warnings: list[str] = list(loaded.read_warnings)
    warnings.extend(loaded.issue_warnings_for_window(w_start, w_end))

    by_target: dict[str, list[ParsedObservation]] = defaultdict(list)
    for obs in loaded.observations:
        if not obs.is_domain:
            continue
        if not (w_start <= obs.effective_ts < w_end):
            continue
        tgt = obs.target or obs.site or obs.tags.get("server") or "default"
        by_target[tgt].append(obs)

    if not by_target:
        return attach_history_meta(
            "web.probes",
            arguments,
            no_data(window, earliest=loaded.earliest_dt()),
            SafeCoverageBounds(coverage_status="no_data"),
        )

    target_covs: list[CoverageEvaluation] = []
    # Warn if any configured target in backend context had no observations in window
    for cfg_tgt in ctx.web_targets:
        if cfg_tgt.target_id not in by_target and (cfg_tgt.site is None or cfg_tgt.site not in by_target):
            warnings.append(
                f"Цель пробы {cfg_tgt.target_id} ({cfg_tgt.url}): за окно наблюдений не зафиксировано."
            )
            target_covs.append(
                evaluate_periodic_coverage(
                    (),
                    w_start,
                    w_end,
                    expected_step_s=step_s,
                    src="web_probe",
                    target=cfg_tgt.target_id,
                )
            )

    rows: list[dict[str, JsonValue]] = []
    for target_id in sorted(by_target):
        obs_list = sorted(by_target[target_id], key=lambda o: o.effective_ts)
        site_val = next((o.site for o in obs_list if o.site is not None), None)
        url_val = next((o.tags.get("server") for o in obs_list if o.tags.get("server")), None)

        cov = evaluate_periodic_coverage(
            obs_list,
            w_start,
            w_end,
            expected_step_s=step_s,
            src="web_probe",
        )
        target_covs.append(cov)
        if not cov.full_coverage:
            for w in cov.warnings:
                warnings.append(f"Цель {target_id}: {w}")

        total = len(obs_list)
        succ = 0
        latencies_ms: list[float] = []
        fail_intervals: list[JsonValue] = []
        cur_fail_start: float | None = None
        cur_fail_end: float | None = None
        cur_fail_count = 0
        cur_fail_reasons: list[str] = []

        for obs in obs_list:
            ok, reason, lat_ms = _classify_web_probe(obs)
            if lat_ms is not None:
                latencies_ms.append(lat_ms)
            if ok:
                succ += 1
                if cur_fail_start is not None and cur_fail_end is not None:
                    fail_intervals.append(
                        {
                            "start": format_utc_iso(cur_fail_start),
                            "end": format_utc_iso(cur_fail_end),
                            "failed_probes": cur_fail_count,
                            "reasons": json_str_list(sorted(set(cur_fail_reasons))),
                        }
                    )
                    cur_fail_start = cur_fail_end = None
                    cur_fail_count = 0
                    cur_fail_reasons = []
            else:
                ts = obs.effective_ts
                if cur_fail_start is not None and cur_fail_end is not None and (ts - cur_fail_end) <= max_step_s:
                    cur_fail_end = ts
                    cur_fail_count += 1
                    if reason:
                        cur_fail_reasons.append(reason)
                else:
                    if cur_fail_start is not None and cur_fail_end is not None:
                        fail_intervals.append(
                            {
                                "start": format_utc_iso(cur_fail_start),
                                "end": format_utc_iso(cur_fail_end),
                                "failed_probes": cur_fail_count,
                                "reasons": json_str_list(sorted(set(cur_fail_reasons))),
                            }
                        )
                    cur_fail_start = cur_fail_end = ts
                    cur_fail_count = 1
                    cur_fail_reasons = [reason] if reason else []

        if cur_fail_start is not None and cur_fail_end is not None:
            fail_intervals.append(
                {
                    "start": format_utc_iso(cur_fail_start),
                    "end": format_utc_iso(cur_fail_end),
                    "failed_probes": cur_fail_count,
                    "reasons": json_str_list(sorted(set(cur_fail_reasons))),
                }
            )

        row: dict[str, JsonValue] = {
            "target": target_id,
            "total_probes": total,
            "successful_probes": succ,
            "failed_probes": total - succ,
            "success_rate": round_stat(succ / total, 4),
            "avg_latency_ms": round_stat(mean(latencies_ms), 2) if latencies_ms else None,
            "p95_latency_ms": round_stat(p95_linear(latencies_ms), 2) if latencies_ms else None,
            "max_latency_ms": round_stat(max(latencies_ms), 2) if latencies_ms else None,
            "failure_intervals": fail_intervals,
            "coverage_complete": cov.full_coverage,
        }
        if site_val is not None:
            row["site"] = site_val
        if url_val is not None:
            row["url"] = url_val
        rows.append(row)

    return attach_history_meta(
        "web.probes",
        arguments,
        Observation(
            data=rows,
            period=window,
            warnings=dedup_warnings(warnings),
            truncated=False,
        ),
        safe_coverage_bounds_from_evaluations(target_covs, empty_status="no_data"),
    )


__all__ = [
    "web_errors",
    "web_probes",
]

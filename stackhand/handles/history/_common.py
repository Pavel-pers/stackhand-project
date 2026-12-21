"""Shared stats, window, warning, timezone, and telemetry helpers for ``stackhand.handles.history``."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, TypeGuard

from pydantic import JsonValue

from .._common import format_utc_iso
from ..catalog import Arguments, Window
from ..observations import CoverageInterval
from ..results import HandleResult
from ..telemetry import SafeCoverageBounds, build_handle_telemetry_meta

SECONDS_PER_DAY = 86_400.0
DEFAULT_EVENT_SAFETY_MARGIN_S = 3600.0
MIN_PERIODIC_SAFETY_MARGIN_S = 3600.0


def attach_history_meta(
    handle_name: str,
    arguments: Arguments,
    result: HandleResult,
    coverage_bounds: SafeCoverageBounds | None,
) -> HandleResult:
    meta = build_handle_telemetry_meta(
        handle_name,
        result,
        arguments=arguments,
        source_kind="telegraf_history",
        coverage_bounds=coverage_bounds,
    )
    return result.with_telemetry_meta(meta)


def is_strict_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def json_int(value: JsonValue, default: int = 0) -> int:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def json_float(value: JsonValue, default: float = 0.0) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def ts_to_dt(ts: float) -> datetime:
    return datetime.fromtimestamp(float(ts), tz=UTC)


def p95_linear(values: Sequence[float]) -> float:
    """Exact linear-interpolation p95 at 0-based position ``0.95 * (n - 1)``."""
    if not values:
        raise ValueError("Невозможно вычислить p95 для пустого набора значений.")
    ordered = sorted(float(v) for v in values)
    n = len(ordered)
    if n == 1:
        return ordered[0]
    pos = 0.95 * (n - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (pos - lo) * (ordered[hi] - ordered[lo])


def mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def round_stat(value: float, digits: int = 4) -> float:
    rounded = round(float(value), digits)
    return 0.0 if rounded == 0.0 else rounded


def dedup_warnings(warnings: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in warnings:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def json_str_list(items: Iterable[str]) -> list[JsonValue]:
    return list(items)


def format_interval_list(intervals: Sequence[CoverageInterval]) -> list[JsonValue]:
    return [{"start": format_utc_iso(iv.start), "end": format_utc_iso(iv.end)} for iv in intervals]


def format_intervals_text(intervals: Sequence[CoverageInterval]) -> str:
    return ", ".join(f"{format_utc_iso(iv.start)}–{format_utc_iso(iv.end)}" for iv in intervals)


def resolve_grouping_tz(window: Window) -> tuple[timezone, str]:
    """Resolve grouping timezone per ``handles.md`` & ``handle-implementations.md``.

    Uses the shared fixed offset when both ``start`` and ``end`` specify the exact same
    non-zero fixed offset (without ``Z``); otherwise groups in ``UTC``.
    """
    start_off = window.start_dt.utcoffset()
    end_off = window.end_dt.utcoffset()
    uses_z = window.start.endswith(("Z", "z")) or window.end.endswith(("Z", "z"))
    if (
        not uses_z
        and start_off is not None
        and end_off is not None
        and start_off == end_off
        and start_off != timedelta(0)
    ):
        total_min = int(start_off.total_seconds() // 60)
        sign = "+" if total_min >= 0 else "-"
        abs_min = abs(total_min)
        hh, mm = divmod(abs_min, 60)
        return timezone(start_off), f"UTC{sign}{hh:02d}:{mm:02d}"
    return UTC, "UTC"


def expected_profile_buckets(window: Window, step: str, tz: timezone) -> list[str]:
    """Enumerate ordered bucket keys touched by ``[window.start_utc, window.end_utc)`` in ``tz``."""
    start_local = window.start_utc.astimezone(tz)
    end_local = window.end_utc.astimezone(tz)
    if step == "hour":
        # Walk distinct hours of day touched by [start_local, end_local)
        touched_hours: set[int] = set()
        cursor = start_local.replace(minute=0, second=0, microsecond=0)
        limit_hours = 0
        while cursor < end_local and limit_hours < 48:
            touched_hours.add(cursor.hour)
            cursor += timedelta(hours=1)
            limit_hours += 1
        return [f"{h:02d}" for h in sorted(touched_hours)]

    # step == "day"
    days: list[str] = []
    cur_date = start_local.date()
    # End is exclusive: subtract 1 microsecond to get the last included local calendar date
    last_included_date = (end_local - timedelta(microseconds=1)).date()
    while cur_date <= last_included_date:
        days.append(cur_date.isoformat())
        cur_date += timedelta(days=1)
    return days


# Internal underscore aliases for direct inspection parity
_attach_history_meta = attach_history_meta
_p95_linear = p95_linear
_resolve_grouping_tz = resolve_grouping_tz

__all__ = [
    "DEFAULT_EVENT_SAFETY_MARGIN_S",
    "MIN_PERIODIC_SAFETY_MARGIN_S",
    "SECONDS_PER_DAY",
    "attach_history_meta",
    "dedup_warnings",
    "expected_profile_buckets",
    "format_interval_list",
    "format_intervals_text",
    "is_strict_int",
    "json_float",
    "json_int",
    "json_str_list",
    "mean",
    "p95_linear",
    "resolve_grouping_tz",
    "round_stat",
    "ts_to_dt",
]

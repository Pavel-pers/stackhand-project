"""O-03 & O-04 (04.6). Secret-free handle telemetry, SSH attempt records, coverage bounds, and replay guard.

This module defines non-wire sidecar telemetry structures aligned with cross-group decision
``OD-002`` (``SshConnectAttempt``, ``SafeCoverageBounds``, ``HandleTelemetryMeta``,
``HandleExecutionOutcome``) inspired by Pydantic AI's ``ToolReturn.metadata`` separation.
None of these fields ever enter ``Observation.wire()``, ``HandleError.wire()``,
``model_dump()``, or tool JSON Schemas, and their ``to_safe_dict()`` outputs strictly exclude
credentials, private keys, IP addresses, hostnames, usernames, remote file paths, host log
lines, raw exception messages, and free-text error comments.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from .catalog import Arguments, Window, get_handle

if TYPE_CHECKING:
    from .observations import CoverageEvaluation
    from .results import HandleError, HandleResult, Observation

SshConnectOutcome = Literal[
    "ok",
    "auth_rejected",
    "host_key_rejected",
    "timeout",
    "unreachable",
    "key_parse_error",
    "cancelled",
]
CoverageStatus = Literal["full", "partial", "no_data", "unknown"]
HandleClass = Literal["type_a", "type_b", "insp"]
ToolClass = Literal["handle_a", "handle_b", "handle_insp"]
SourceKind = Literal["telegraf_history", "oneshot_ssh", "insp_ssh", "validation"]

_ALLOWED_WINDOW_KEYS: frozenset[str] = frozenset({"start", "end", "step"})
_ALLOWED_MISSING_REASONS: frozenset[str] = frozenset(
    {
        "no_data_for_period",
        "coverage_gap",
        "partial_coverage",
        "coverage_unknown",
        "pre_execution_invalid_param",
        "invalid_param",
        "infra_error",
    }
)
_HANDLE_TO_TOOL_CLASS: Mapping[HandleClass, ToolClass] = {
    "type_a": "handle_a",
    "type_b": "handle_b",
    "insp": "handle_insp",
}
_REPLAY_SENTINEL_ERROR_MSG = (
    "ReplaySentinelCredentials cannot be used for live SSH or toolkit operations."
)


def _format_utc_iso(ts: float) -> str:
    dt = datetime.fromtimestamp(float(ts), tz=UTC)
    if dt.microsecond == 0:
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return dt.isoformat().replace("+00:00", "Z")


def _require_non_negative_int(value: int, field_name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"Поле {field_name} должно быть неотрицательным целым числом.")


def _reject_replay_sentinel(obj: object) -> None:
    """Duck-typed 04.6 guard rejecting ``ReplaySentinelCredentials`` before any live SSH/toolkit I/O.

    Avoids importing ``stackhand.observability`` so Group H remains decoupled while immediately
    rejecting sentinel credentials directly or wrapped inside a ``Connection`` / ``HostReader``.
    """
    if obj is None:
        return
    if getattr(obj, "is_replay_sentinel", False) is True:
        raise ValueError(_REPLAY_SENTINEL_ERROR_MSG)
    for attr in ("credentials", "connection", "private_key"):
        nested = getattr(obj, attr, None)
        if nested is not None and nested is not obj:
            if getattr(nested, "is_replay_sentinel", False) is True:
                raise ValueError(_REPLAY_SENTINEL_ERROR_MSG)
            if attr == "connection":
                inner_key = getattr(nested, "private_key", None)
                if inner_key is not None and getattr(inner_key, "is_replay_sentinel", False) is True:
                    raise ValueError(_REPLAY_SENTINEL_ERROR_MSG)
                inner_creds = getattr(nested, "credentials", None)
                if inner_creds is not None and getattr(inner_creds, "is_replay_sentinel", False) is True:
                    raise ValueError(_REPLAY_SENTINEL_ERROR_MSG)


@dataclass(frozen=True)
class SshConnectAttempt:
    """Secret-free monotonic telemetry record for one SSH key-parse or connect attempt (``OD-002``)."""

    attempt_no: int
    duration_ns: int
    outcome: SshConnectOutcome
    terminates_retry: bool
    error_code: str | None = None

    def __post_init__(self) -> None:
        _require_non_negative_int(self.attempt_no, "attempt_no")
        _require_non_negative_int(self.duration_ns, "duration_ns")
        if not isinstance(self.terminates_retry, bool):
            raise TypeError("Поле terminates_retry должно иметь тип bool.")
        if self.error_code is not None and not isinstance(self.error_code, str):
            raise TypeError("Поле error_code должно быть строкой или None.")

    def to_safe_dict(self) -> dict[str, int | str | bool | None]:
        """Return strictly safe JSON primitives (never host/IP, username, key, or raw exception)."""
        return {
            "attempt_no": self.attempt_no,
            "duration_ns": self.duration_ns,
            "outcome": self.outcome,
            "terminates_retry": self.terminates_retry,
            "error_code": self.error_code,
        }


SshAttemptObserver = Callable[[SshConnectAttempt], None]

_SSH_ATTEMPT_OBSERVERS: ContextVar[tuple[SshAttemptObserver, ...]] = ContextVar(
    "_stackhand_ssh_attempt_observers",
    default=(),
)


@contextmanager
def collect_ssh_attempts(
    observer: SshAttemptObserver | None = None,
) -> Iterator[list[SshConnectAttempt]]:
    """Scoped context manager collecting every ``SshConnectAttempt`` emitted in this async context.

    Supports nested scopes cleanly so outer callers (e.g. Group A's ``execute_delegate`` or U/O
    span wrappers) and inner callers (e.g. ``HandleExecutor``) both receive all attempts without
    mutating existing call signatures or creating OTel spans inside ``stackhand/handles/ssh.py``.
    """
    collected: list[SshConnectAttempt] = []

    def _sink(attempt: SshConnectAttempt) -> None:
        collected.append(attempt)
        if observer is not None:
            observer(attempt)

    prev = _SSH_ATTEMPT_OBSERVERS.get()
    token = _SSH_ATTEMPT_OBSERVERS.set((*prev, _sink))
    try:
        yield collected
    finally:
        _SSH_ATTEMPT_OBSERVERS.reset(token)


def emit_ssh_attempt(
    attempt: SshConnectAttempt,
    *,
    local_observers: Sequence[SshAttemptObserver | None] = (),
) -> None:
    """Dispatch one ``SshConnectAttempt`` to local and scoped ``ContextVar`` observers."""
    seen_ids: set[int] = set()
    for obs in local_observers:
        if obs is not None and id(obs) not in seen_ids:
            seen_ids.add(id(obs))
            obs(attempt)
    for obs in _SSH_ATTEMPT_OBSERVERS.get():
        if id(obs) not in seen_ids:
            seen_ids.add(id(obs))
            obs(attempt)


@dataclass(frozen=True)
class SafeCoverageBounds:
    """Secret-free summary of confirmed coverage bounds and gaps across one or more streams."""

    coverage_status: CoverageStatus
    covered_from: str | None = None
    covered_to: str | None = None
    gaps_count: int = 0
    has_gap: bool = False
    segments_count: int = 0
    streams_total: int = 0
    streams_full: int = 0
    streams_partial: int = 0
    streams_no_data: int = 0
    covered_intervals: tuple[tuple[str, str], ...] = ()
    uncovered_intervals: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        _require_non_negative_int(self.gaps_count, "gaps_count")
        _require_non_negative_int(self.segments_count, "segments_count")
        _require_non_negative_int(self.streams_total, "streams_total")
        _require_non_negative_int(self.streams_full, "streams_full")
        _require_non_negative_int(self.streams_partial, "streams_partial")
        _require_non_negative_int(self.streams_no_data, "streams_no_data")

    def to_safe_dict(self) -> dict[str, Any]:
        """Return strictly safe JSON primitives (never raw event lines, paths, site names, or gap text)."""
        return {
            "coverage_status": self.coverage_status,
            "covered_from": self.covered_from,
            "covered_to": self.covered_to,
            "gaps_count": self.gaps_count,
            "has_gap": self.has_gap,
            "segments_count": self.segments_count,
            "streams_total": self.streams_total,
            "streams_full": self.streams_full,
            "streams_partial": self.streams_partial,
            "streams_no_data": self.streams_no_data,
            "covered_intervals": [[s, e] for s, e in self.covered_intervals],
            "uncovered_intervals": [[s, e] for s, e in self.uncovered_intervals],
        }


def safe_coverage_bounds_from_evaluations(
    evaluations: Sequence[CoverageEvaluation],
    *,
    empty_status: CoverageStatus = "unknown",
) -> SafeCoverageBounds:
    """Aggregate one or more ``CoverageEvaluation`` objects into a secret-free ``SafeCoverageBounds``.

    Classification rules:
    - Empty sequence -> ``coverage_status=empty_status`` (default ``"unknown"``).
    - Every stream has ``full_coverage=True`` and zero ``gaps`` -> ``"full"`` with ``has_gap=False``.
    - Every stream has zero ``covered_intervals``, zero ``gaps``, and zero ``domain_events`` ->
      ``"no_data"`` with ``covered_from=None`` and ``covered_to=None``.
    - Otherwise -> ``"partial"``, counting explicit ``CoverageGap`` records plus any uncovered
      boundary/interior intervals not already subsumed by a span gap (avoiding double counting)
      and any unconfirmed split between adjacent segments.
    """
    if not evaluations:
        return SafeCoverageBounds(coverage_status=empty_status)

    streams_total = len(evaluations)
    streams_full = 0
    streams_partial = 0
    streams_no_data = 0
    segments_count = 0
    total_gaps = 0
    covered_starts: list[float] = []
    covered_ends: list[float] = []
    raw_covered_pairs: set[tuple[float, float]] = set()
    raw_uncovered_pairs: set[tuple[float, float]] = set()

    for ev in evaluations:
        segments_count += len(ev.covered_intervals)
        for iv in ev.covered_intervals:
            covered_starts.append(iv.start)
            covered_ends.append(iv.end)
            raw_covered_pairs.add((iv.start, iv.end))
        for uiv in ev.uncovered_intervals:
            raw_uncovered_pairs.add((uiv.start, uiv.end))

        if ev.full_coverage and not ev.gaps:
            streams_full += 1
            continue

        if not ev.covered_intervals and not ev.gaps and not ev.domain_events:
            streams_no_data += 1
            continue

        streams_partial += 1
        stream_gaps = len(ev.gaps)
        span_gaps = [g for g in ev.gaps if g.end > g.start]
        for uncovered in ev.uncovered_intervals:
            covered_by_explicit = any(
                g.start <= uncovered.start and g.end >= uncovered.end for g in span_gaps
            )
            if not covered_by_explicit:
                stream_gaps += 1
        # Two or more unmerged segments without explicit gaps/uncovered intervals still break continuity.
        if stream_gaps == 0 and len(ev.covered_intervals) > 1:
            stream_gaps = len(ev.covered_intervals) - 1
        total_gaps += stream_gaps

    covered_iso_pairs = tuple(
        (_format_utc_iso(s), _format_utc_iso(e)) for s, e in sorted(raw_covered_pairs)
    )
    uncovered_iso_pairs = tuple(
        (_format_utc_iso(s), _format_utc_iso(e)) for s, e in sorted(raw_uncovered_pairs)
    )

    if streams_full == streams_total:
        return SafeCoverageBounds(
            coverage_status="full",
            covered_from=_format_utc_iso(min(covered_starts)) if covered_starts else None,
            covered_to=_format_utc_iso(max(covered_ends)) if covered_ends else None,
            gaps_count=0,
            has_gap=False,
            segments_count=segments_count,
            streams_total=streams_total,
            streams_full=streams_full,
            streams_partial=0,
            streams_no_data=0,
            covered_intervals=covered_iso_pairs,
            uncovered_intervals=(),
        )

    if streams_no_data == streams_total:
        return SafeCoverageBounds(
            coverage_status="no_data",
            covered_from=None,
            covered_to=None,
            gaps_count=0,
            has_gap=False,
            segments_count=0,
            streams_total=streams_total,
            streams_full=0,
            streams_partial=0,
            streams_no_data=streams_no_data,
            covered_intervals=(),
            uncovered_intervals=uncovered_iso_pairs,
        )

    # Partial overall coverage: if some streams had no_data alongside active streams, count each
    # missing stream as an uncovered gap too so has_gap & gaps_count reflect the missing stream.
    effective_gaps = total_gaps + streams_no_data
    has_gap = effective_gaps > 0 or streams_partial > 0 or streams_no_data > 0
    return SafeCoverageBounds(
        coverage_status="partial",
        covered_from=_format_utc_iso(min(covered_starts)) if covered_starts else None,
        covered_to=_format_utc_iso(max(covered_ends)) if covered_ends else None,
        gaps_count=effective_gaps,
        has_gap=has_gap,
        segments_count=segments_count,
        streams_total=streams_total,
        streams_full=streams_full,
        streams_partial=streams_partial,
        streams_no_data=streams_no_data,
        covered_intervals=covered_iso_pairs,
        uncovered_intervals=uncovered_iso_pairs,
    )


def safe_snapshot_coverage_bounds(
    *,
    observed_at: str | None,
    has_issues: bool,
    gaps_count: int = 0,
    segments_count: int = 1,
    streams_total: int = 1,
    streams_ok: int = 1,
) -> SafeCoverageBounds:
    """Build ``SafeCoverageBounds`` for snapshot Type-A handles (``host.dir_sizes``, ``host.backup_files``)."""
    if observed_at is None or streams_ok == 0:
        return SafeCoverageBounds(
            coverage_status="no_data",
            covered_from=None,
            covered_to=None,
            gaps_count=0,
            has_gap=False,
            segments_count=0,
            streams_total=streams_total,
            streams_full=0,
            streams_partial=0,
            streams_no_data=streams_total,
            covered_intervals=(),
            uncovered_intervals=(),
        )
    missing_streams = max(0, streams_total - streams_ok)
    snap_intervals: tuple[tuple[str, str], ...] = ((observed_at, observed_at),)
    if not has_issues and gaps_count == 0 and missing_streams == 0:
        return SafeCoverageBounds(
            coverage_status="full",
            covered_from=observed_at,
            covered_to=observed_at,
            gaps_count=0,
            has_gap=False,
            segments_count=segments_count,
            streams_total=streams_total,
            streams_full=streams_ok,
            streams_partial=0,
            streams_no_data=0,
            covered_intervals=snap_intervals,
            uncovered_intervals=(),
        )
    eff_gaps = max(gaps_count, missing_streams, 1 if has_issues else 0)
    partial_streams = streams_ok if (has_issues or gaps_count > 0) else 0
    full_streams = 0 if partial_streams > 0 else streams_ok
    return SafeCoverageBounds(
        coverage_status="partial",
        covered_from=observed_at,
        covered_to=observed_at,
        gaps_count=eff_gaps,
        has_gap=True,
        segments_count=segments_count,
        streams_total=streams_total,
        streams_full=full_streams,
        streams_partial=partial_streams,
        streams_no_data=missing_streams,
        covered_intervals=snap_intervals,
        uncovered_intervals=(),
    )


@dataclass(frozen=True)
class HandleTelemetryMeta:
    """Non-wire sidecar observability metadata attached to ``Observation`` or ``HandleError`` (``OD-002``)."""

    handle_name: str
    handle_class: HandleClass
    tool_class: ToolClass
    source_kind: SourceKind
    requested_window: dict[str, str] | None = None
    window_start: str | None = None
    window_end: str | None = None
    observed_at: str | None = None
    coverage_bounds: SafeCoverageBounds | None = None
    coverage_known: bool = False
    full_coverage: bool | None = None
    covered_intervals: tuple[tuple[str, str], ...] = ()
    uncovered_intervals: tuple[tuple[str, str], ...] = ()
    gap_count: int = 0
    missing_reason: str | None = None
    has_warnings: bool = False
    warnings_count: int = 0
    truncated: bool = False
    error_code: str | None = None
    error_subcode: str | None = None
    pre_execution_invalid_param: bool = False
    is_empty_result: bool = False
    ssh_attempts: tuple[SshConnectAttempt, ...] = ()

    def __post_init__(self) -> None:
        _require_non_negative_int(self.warnings_count, "warnings_count")
        _require_non_negative_int(self.gap_count, "gap_count")
        expected_tool_class = _HANDLE_TO_TOOL_CLASS[self.handle_class]
        if self.tool_class != expected_tool_class:
            raise ValueError(
                f"Несогласованные handle_class={self.handle_class!r} и tool_class={self.tool_class!r}."
            )
        if self.missing_reason is not None and self.missing_reason not in _ALLOWED_MISSING_REASONS:
            raise ValueError(f"Недопустимый код missing_reason: {self.missing_reason!r}.")
        if self.requested_window is not None:
            sanitized = {
                k: str(v)
                for k, v in self.requested_window.items()
                if k in _ALLOWED_WINDOW_KEYS and isinstance(v, str)
            }
            object.__setattr__(self, "requested_window", sanitized)
            if self.window_start is None and "start" in sanitized:
                object.__setattr__(self, "window_start", sanitized["start"])
            if self.window_end is None and "end" in sanitized:
                object.__setattr__(self, "window_end", sanitized["end"])

    def to_safe_dict(self) -> dict[str, Any]:
        """Return strictly safe JSON-serializable primitives free of secrets, paths, logs, and comments."""
        safe_window: dict[str, str] | None = None
        if self.requested_window is not None:
            safe_window = {
                k: v
                for k, v in self.requested_window.items()
                if k in _ALLOWED_WINDOW_KEYS and isinstance(v, str)
            }
        return {
            "handle_name": self.handle_name,
            "handle_class": self.handle_class,
            "tool_class": self.tool_class,
            "source_kind": self.source_kind,
            "requested_window": safe_window,
            "window_start": self.window_start,
            "window_end": self.window_end,
            "observed_at": self.observed_at,
            "coverage_bounds": (
                self.coverage_bounds.to_safe_dict() if self.coverage_bounds is not None else None
            ),
            "coverage_known": self.coverage_known,
            "full_coverage": self.full_coverage,
            "covered_intervals": [[s, e] for s, e in self.covered_intervals],
            "uncovered_intervals": [[s, e] for s, e in self.uncovered_intervals],
            "gap_count": self.gap_count,
            "missing_reason": self.missing_reason,
            "has_warnings": self.has_warnings,
            "warnings_count": self.warnings_count,
            "truncated": self.truncated,
            "error_code": self.error_code,
            "error_subcode": self.error_subcode,
            "pre_execution_invalid_param": self.pre_execution_invalid_param,
            "is_empty_result": self.is_empty_result,
            "ssh_attempts": [attempt.to_safe_dict() for attempt in self.ssh_attempts],
        }


@dataclass(frozen=True)
class HandleExecutionOutcome:
    """Typed outcome of ``HandleExecutor.execute_with_telemetry`` pairing result and sidecar telemetry."""

    result: HandleResult
    meta: HandleTelemetryMeta
    ssh_attempts: tuple[SshConnectAttempt, ...]
    duration_ns: int

    def __post_init__(self) -> None:
        _require_non_negative_int(self.duration_ns, "duration_ns")


def tool_class_for_handle_class(handle_class: HandleClass) -> ToolClass:
    """Map Group H ``HandleClass`` to cross-group ``OD-002`` ``ToolClass``."""
    return _HANDLE_TO_TOOL_CLASS[handle_class]


def classify_handle(handle_name: str) -> tuple[HandleClass, SourceKind]:
    """Map any canonical 36-handle ``CATALOG`` name to ``(handle_class, default source_kind)``."""
    handle = get_handle(handle_name)
    if handle.kind == "A":
        return ("type_a", "telegraf_history")
    if handle.kind == "B":
        return ("type_b", "oneshot_ssh")
    return ("insp", "insp_ssh")


def classify_tool_class(handle_name: str) -> ToolClass:
    """Map any canonical 36-handle ``CATALOG`` name to ``OD-002`` ``ToolClass``."""
    handle_class, _ = classify_handle(handle_name)
    return _HANDLE_TO_TOOL_CLASS[handle_class]


def extract_safe_requested_window(
    arguments: Arguments | Mapping[str, Any] | None,
) -> dict[str, str] | None:
    """Extract ONLY safe window bounds (``start``, ``end``, optional ``step``) from handle arguments.

    NEVER inspects or copies ``path``, ``filter``, ``unit``, ``site``, ``container``, or other
    free-form parameters.
    """
    if arguments is None:
        return None
    raw_window: Any
    raw_step: Any
    if isinstance(arguments, Mapping):
        raw_window = arguments.get("window")
        raw_step = arguments.get("step")
    else:
        raw_window = getattr(arguments, "window", None)
        raw_step = getattr(arguments, "step", None)

    out: dict[str, str] | None = None
    if isinstance(raw_window, Window):
        out = {"start": raw_window.start, "end": raw_window.end}
    elif isinstance(raw_window, Mapping):
        start_val = raw_window.get("start")
        end_val = raw_window.get("end")
        if isinstance(start_val, str) and isinstance(end_val, str):
            out = {"start": start_val, "end": end_val}

    if out is not None and isinstance(raw_step, str) and raw_step in {"hour", "day"}:
        out["step"] = raw_step
    return out


def is_observation_empty(observation: Observation) -> bool:
    """Return ``True`` when tabular ``data`` is empty or every excerpt entry has ``lines == []``."""
    if not observation.data:
        return True
    if all(
        isinstance(entry, dict)
        and "source" in entry
        and "window" in entry
        and isinstance(entry.get("lines"), list)
        for entry in observation.data
    ):
        return all(
            len(entry["lines"]) == 0
            for entry in observation.data
            if isinstance(entry["lines"], list)
        )
    return False


def _derive_coverage_fields(
    coverage_bounds: SafeCoverageBounds | None,
    *,
    error_code: str | None,
    pre_execution_invalid_param: bool,
) -> tuple[bool, bool | None, tuple[tuple[str, str], ...], tuple[tuple[str, str], ...], int, str | None]:
    """Derive flat ``OD-002`` coverage fields from ``SafeCoverageBounds`` and error status."""
    if pre_execution_invalid_param:
        return (False, None, (), (), 0, "pre_execution_invalid_param")

    if coverage_bounds is not None:
        status = coverage_bounds.coverage_status
        if status == "full":
            return (
                True,
                True,
                coverage_bounds.covered_intervals,
                (),
                0,
                None,
            )
        if status == "partial":
            reason = "coverage_gap" if coverage_bounds.has_gap else "partial_coverage"
            return (
                True,
                False,
                coverage_bounds.covered_intervals,
                coverage_bounds.uncovered_intervals,
                coverage_bounds.gaps_count,
                reason,
            )
        if status == "no_data":
            reason = "infra_error" if error_code == "infra" else "no_data_for_period"
            return (
                True,
                False,
                (),
                coverage_bounds.uncovered_intervals,
                0,
                reason,
            )
        # coverage_status == "unknown"
        return (False, None, (), (), 0, "coverage_unknown")

    # No coverage_bounds (Type-B oneshot, insp.*, or error without coverage)
    if error_code == "no-data-for-period":
        return (False, None, (), (), 0, "no_data_for_period")
    if error_code == "infra":
        return (False, None, (), (), 0, "infra_error")
    if error_code == "invalid-param":
        return (False, None, (), (), 0, "invalid_param")
    return (False, None, (), (), 0, None)


def build_validation_error_meta(
    handle_name: str,
    arguments: Arguments | Mapping[str, Any] | None,
    error: HandleError,
) -> HandleTelemetryMeta:
    """Build ``HandleTelemetryMeta`` for a pre-execution ``invalid-param`` rejection (0 SSH calls)."""
    handle_class, _default_source = classify_handle(handle_name)
    tool_class = _HANDLE_TO_TOOL_CLASS[handle_class]
    req_window = extract_safe_requested_window(arguments)
    return HandleTelemetryMeta(
        handle_name=handle_name,
        handle_class=handle_class,
        tool_class=tool_class,
        source_kind="validation",
        requested_window=req_window,
        window_start=req_window.get("start") if req_window is not None else None,
        window_end=req_window.get("end") if req_window is not None else None,
        observed_at=None,
        coverage_bounds=None,
        coverage_known=False,
        full_coverage=None,
        covered_intervals=(),
        uncovered_intervals=(),
        gap_count=0,
        missing_reason="pre_execution_invalid_param",
        has_warnings=False,
        warnings_count=0,
        truncated=False,
        error_code=error.code,
        error_subcode=error.subcode,
        pre_execution_invalid_param=True,
        is_empty_result=False,
        ssh_attempts=(),
    )


def build_handle_telemetry_meta(
    handle_name: str,
    result: HandleResult,
    *,
    arguments: Arguments | Mapping[str, Any] | None = None,
    source_kind: SourceKind | None = None,
    coverage_bounds: SafeCoverageBounds | None = None,
    ssh_attempts: Sequence[SshConnectAttempt] = (),
    pre_execution_invalid_param: bool = False,
) -> HandleTelemetryMeta:
    """Construct complete, secret-free ``HandleTelemetryMeta`` for an executed handle result."""
    handle_class, default_source = classify_handle(handle_name)
    tool_class = _HANDLE_TO_TOOL_CLASS[handle_class]
    effective_source: SourceKind = (
        "validation"
        if pre_execution_invalid_param
        else (source_kind if source_kind is not None else default_source)
    )
    req_window = extract_safe_requested_window(arguments)

    if hasattr(result, "data"):
        # Observation branch (duck-typed to keep telemetry.py acyclic with results.py)
        obs: Any = result
        if req_window is None and obs.period is not None:
            req_window = {"start": obs.period.start, "end": obs.period.end}
        (
            cov_known,
            full_cov,
            cov_ivs,
            uncov_ivs,
            gap_cnt,
            miss_reason,
        ) = _derive_coverage_fields(
            coverage_bounds,
            error_code=None,
            pre_execution_invalid_param=False,
        )
        return HandleTelemetryMeta(
            handle_name=handle_name,
            handle_class=handle_class,
            tool_class=tool_class,
            source_kind=effective_source,
            requested_window=req_window,
            window_start=req_window.get("start") if req_window is not None else None,
            window_end=req_window.get("end") if req_window is not None else None,
            observed_at=obs.observed_at,
            coverage_bounds=coverage_bounds,
            coverage_known=cov_known,
            full_coverage=full_cov,
            covered_intervals=cov_ivs,
            uncovered_intervals=uncov_ivs,
            gap_count=gap_cnt,
            missing_reason=miss_reason,
            has_warnings=bool(obs.warnings),
            warnings_count=len(obs.warnings),
            truncated=bool(obs.truncated),
            error_code=None,
            error_subcode=None,
            pre_execution_invalid_param=False,
            is_empty_result=is_observation_empty(obs),
            ssh_attempts=tuple(ssh_attempts),
        )

    # HandleError branch
    err: Any = result
    (
        cov_known,
        full_cov,
        cov_ivs,
        uncov_ivs,
        gap_cnt,
        miss_reason,
    ) = _derive_coverage_fields(
        coverage_bounds,
        error_code=err.code,
        pre_execution_invalid_param=pre_execution_invalid_param,
    )
    return HandleTelemetryMeta(
        handle_name=handle_name,
        handle_class=handle_class,
        tool_class=tool_class,
        source_kind=effective_source,
        requested_window=req_window,
        window_start=req_window.get("start") if req_window is not None else None,
        window_end=req_window.get("end") if req_window is not None else None,
        observed_at=None,
        coverage_bounds=coverage_bounds,
        coverage_known=cov_known,
        full_coverage=full_cov,
        covered_intervals=cov_ivs,
        uncovered_intervals=uncov_ivs,
        gap_count=gap_cnt,
        missing_reason=miss_reason,
        has_warnings=False,
        warnings_count=0,
        truncated=False,
        error_code=err.code,
        error_subcode=err.subcode,
        pre_execution_invalid_param=pre_execution_invalid_param,
        is_empty_result=False,
        ssh_attempts=tuple(ssh_attempts),
    )


__all__ = [
    "CoverageStatus",
    "HandleClass",
    "HandleExecutionOutcome",
    "HandleTelemetryMeta",
    "SafeCoverageBounds",
    "SourceKind",
    "SshAttemptObserver",
    "SshConnectAttempt",
    "SshConnectOutcome",
    "ToolClass",
    "_reject_replay_sentinel",
    "build_handle_telemetry_meta",
    "build_validation_error_meta",
    "classify_handle",
    "classify_tool_class",
    "collect_ssh_attempts",
    "emit_ssh_attempt",
    "extract_safe_requested_window",
    "is_observation_empty",
    "safe_coverage_bounds_from_evaluations",
    "safe_snapshot_coverage_bounds",
    "tool_class_for_handle_class",
]

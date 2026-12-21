"""Rule-based evaluators, Q18 tolerances, deduplicated format scorer, composite rule, and summary engine (E12).

Implements ``docs/canon/design/scoring.md`` and ``docs/canon/contracts/eval-results.md``:
- Exact Q18 time/window/path tolerances (24h ±15m inclusive, 1h ±5m inclusive, UTC calendar month,
  volumes window >=14d inclusive, exact paths, timezone-equivalent instants).
- Ordered ``JournalStore`` event normalization by ``(scope_kind, scope_id, seq)`` with
  ``baseline_seq`` isolation (new actions only) and explicit completeness tracking.
- Deduplicated ``fmt-json`` / ``fmt-schema`` scoring keyed by ``(scope_kind, scope_id, model_call_id)``,
  excluding preflight refusals, failed sends without replies, and ``is_fixture=True`` scripted calls.
- Atomic allowed-branch RB evaluators for all 4 roles (orchestrator, local, inspector, curator)
  plus ``e2e-expected-state`` and ``MR-4`` semantic-resolution boundary.
- Mandatory-part composite rule (proven ``fail`` always dominates ``incomplete``; 0 ``fail`` + any
  ``incomplete`` -> ``incomplete``) and full ``summary.json`` aggregator separating primary metrics,
  format metrics, ``e2e``, 7 diagnostic metrics (without primary thresholds), ``judge-local-error``
  ``(handle, code, subcode)`` slices, ``system`` outcomes, and ``chain`` reports.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from stackhand.agents import count_words
from stackhand.app.journal import JournalStore, StoredJournalEvent
from stackhand.eval._common import as_mapping
from stackhand.eval._common import metric_category as _metric_category
from stackhand.eval.judge import local_error_group_key
from stackhand.eval.package import (
    DIAGNOSTIC_JUDGE_METRICS,
    DIAGNOSTIC_RB_METRICS,
    E2E_STATE_METRIC,
)
from stackhand.handles import evaluate_trajectory

OutcomeStatus = Literal["pass", "fail", "incomplete"]

DIAGNOSTIC_METRICS = DIAGNOSTIC_RB_METRICS | DIAGNOSTIC_JUDGE_METRICS

# Exact §3.1 target & absolute alert thresholds from docs/canon/contracts/eval-results.md:142-150.
PRIMARY_THRESHOLDS: dict[str, dict[str, float]] = {
    "orch-agent-choice": {"target": 0.95, "absolute_alert": 0.90},
    "local-handle-choice": {"target": 0.90, "absolute_alert": 0.85},
    "fmt-json": {"target": 0.99, "absolute_alert": 0.97},
    "fmt-schema": {"target": 0.99, "absolute_alert": 0.97},
    "insp-fields:tags": {"target": 0.90, "absolute_alert": 0.80},
    "orch-not-in-scope": {"target": 0.90, "absolute_alert": 0.80},
    "orch-clarify-A": {"target": 0.90, "absolute_alert": 0.80},
    "orch-clarify-B": {"target": 0.90, "absolute_alert": 0.80},
    "orch-clarify-C": {"target": 0.90, "absolute_alert": 0.80},
    "local-no-template": {"target": 0.90, "absolute_alert": 0.80},
    "local-wrong-addressee": {"target": 0.90, "absolute_alert": 0.80},
    "cur-conflict": {"target": 0.90, "absolute_alert": 0.80},
    "insp-clarify": {"target": 0.90, "absolute_alert": 0.80},
    "judge-local-answer": {"target": 0.95, "absolute_alert": 0.90},
    "e2e": {"target": 0.90, "absolute_alert": 0.80},
}

QUOTA_REJECTION_REASONS: frozenset[str] = frozenset(
    {"quota_exceeded", "question_limit", "last_card", "model_limit"}
)
FORMAT_JSON_FAILURE_REASONS: frozenset[str] = frozenset(
    {
        "no_tool_call",
        "multiple_tool_calls",
        "extra_text",
        "malformed_call",
        "malformed_arguments",
    }
)
FORMAT_SCHEMA_FAILURE_REASONS: frozenset[str] = frozenset(
    {
        "unknown_name",
        "unknown_tool",
        "invalid_arguments",
        "wrong_type",
        "missing_required",
        "invalid_enum",
        "extra_field",
        "schema_error",
    }
)


# ---------------------------------------------------------------------------
# Q18 Time, Window, Path & Field Tolerance Checkers (F03-T06)
# ---------------------------------------------------------------------------


def parse_iso_instant(value: str | datetime) -> datetime:
    """Parse an ISO-8601 timestamp with explicit timezone into a UTC ``datetime``."""
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(f"Timestamp must be timezone-aware, got naive datetime {value!r}")
        return value.astimezone(UTC)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Timestamp must be a non-empty ISO-8601 string, got {value!r}")
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"Timestamp must include timezone offset or 'Z': {value!r}")
    return dt.astimezone(UTC)


def _extract_window_bounds(window: Any) -> tuple[datetime | None, datetime | None, str | None]:
    if not isinstance(window, Mapping):
        return None, None, f"Window must be a mapping, got {type(window).__name__}"
    if "start" not in window or "end" not in window:
        return None, None, "Window must contain both 'start' and 'end'"
    try:
        start_utc = parse_iso_instant(window["start"])
        end_utc = parse_iso_instant(window["end"])
    except ValueError as exc:
        return None, None, f"Invalid window timestamp: {exc}"
    if start_utc >= end_utc:
        return None, None, f"Window start ({start_utc.isoformat()}) must be strictly before end ({end_utc.isoformat()})"
    return start_utc, end_utc, None


def check_window_24h(
    window: Any,
    reference_end: str | datetime,
    *,
    tolerance_minutes: int = 15,
) -> tuple[bool, str]:
    """Q18 24-hour window check: start and end within ``±tolerance_minutes`` (15m inclusive)."""
    start_utc, end_utc, err = _extract_window_bounds(window)
    if err is not None or start_utc is None or end_utc is None:
        return False, err or "invalid window"
    try:
        exp_end = parse_iso_instant(reference_end)
    except ValueError as exc:
        return False, f"Invalid reference_end: {exc}"
    exp_start = exp_end - timedelta(hours=24)
    tol = timedelta(minutes=tolerance_minutes)
    start_diff = abs(start_utc - exp_start)
    end_diff = abs(end_utc - exp_end)
    if start_diff <= tol and end_diff <= tol:
        return True, "24h window within ±15m tolerance"
    return (
        False,
        (
            f"24h window out of ±{tolerance_minutes}m tolerance: "
            f"start_diff={start_diff}, end_diff={end_diff}"
        ),
    )


def check_window_1h(
    window: Any,
    reference_end: str | datetime,
    *,
    tolerance_minutes: int = 5,
) -> tuple[bool, str]:
    """Q18 1-hour window check: start and end within ``±tolerance_minutes`` (5m inclusive)."""
    start_utc, end_utc, err = _extract_window_bounds(window)
    if err is not None or start_utc is None or end_utc is None:
        return False, err or "invalid window"
    try:
        exp_end = parse_iso_instant(reference_end)
    except ValueError as exc:
        return False, f"Invalid reference_end: {exc}"
    exp_start = exp_end - timedelta(hours=1)
    tol = timedelta(minutes=tolerance_minutes)
    start_diff = abs(start_utc - exp_start)
    end_diff = abs(end_utc - exp_end)
    if start_diff <= tol and end_diff <= tol:
        return True, "1h window within ±5m tolerance"
    return (
        False,
        (
            f"1h window out of ±{tolerance_minutes}m tolerance: "
            f"start_diff={start_diff}, end_diff={end_diff}"
        ),
    )


def check_calendar_month_utc(window: Any, year: int, month: int) -> tuple[bool, str]:
    """Q18 calendar-month check: exact UTC boundaries ``[YYYY-MM-01T00:00:00Z, next_month_01T00:00:00Z)``.

    Equivalent timezone offsets (e.g., ``+03:00`` representing the same UTC instant) compare equal.
    """
    start_utc, end_utc, err = _extract_window_bounds(window)
    if err is not None or start_utc is None or end_utc is None:
        return False, err or "invalid window"
    if not (1 <= month <= 12):
        return False, f"Invalid calendar month: {month}"
    exp_start = datetime(year, month, 1, 0, 0, 0, tzinfo=UTC)
    next_year = year + (1 if month == 12 else 0)
    next_month = 1 if month == 12 else month + 1
    exp_end = datetime(next_year, next_month, 1, 0, 0, 0, tzinfo=UTC)
    if start_utc == exp_start and end_utc == exp_end:
        return True, f"Calendar month {year:04d}-{month:02d} matches exact UTC boundaries"
    return (
        False,
        (
            f"Calendar month mismatch: got [{start_utc.isoformat()}, {end_utc.isoformat()}), "
            f"expected [{exp_start.isoformat()}, {exp_end.isoformat()})"
        ),
    )


def check_volumes_window(
    window: Any,
    reference_end: str | datetime,
    *,
    min_days: int = 14,
    end_tolerance_minutes: int = 0,
) -> tuple[bool, str]:
    """Q18 ``host.volumes_usage`` window check: duration >= ``min_days`` inclusive, end at query time."""
    start_utc, end_utc, err = _extract_window_bounds(window)
    if err is not None or start_utc is None or end_utc is None:
        return False, err or "invalid window"
    try:
        exp_end = parse_iso_instant(reference_end)
    except ValueError as exc:
        return False, f"Invalid reference_end: {exc}"
    end_diff = abs(end_utc - exp_end)
    if end_diff > timedelta(minutes=end_tolerance_minutes):
        return (
            False,
            (
                f"Volumes window end {end_utc.isoformat()} differs from query time {exp_end.isoformat()} "
                f"by {end_diff} (tolerance {end_tolerance_minutes}m)"
            ),
        )
    duration = end_utc - start_utc
    min_dur = timedelta(days=min_days)
    if duration < min_dur:
        return (
            False,
            f"Volumes window duration {duration} is shorter than minimum {min_days} days",
        )
    return True, f"Volumes window valid (duration={duration}, end matches query time)"


def check_exact_path(actual: Any, expected: str) -> tuple[bool, str]:
    """Q18 exact path check: strict string equality with zero silent normalization."""
    if not isinstance(actual, str):
        return False, f"Expected path string {expected!r}, got {type(actual).__name__}"
    if actual == expected:
        return True, f"Path matches {expected!r} exactly"
    return False, f"Path mismatch: got {actual!r}, expected {expected!r}"


def check_numeric_tolerance(
    actual: Any,
    expected: float,
    *,
    tolerance: float = 0.0,
) -> tuple[bool, str]:
    """Numeric equality/tolerance check (tolerance applies only when explicitly named)."""
    if isinstance(actual, bool) or not isinstance(actual, (int, float)):
        return False, f"Expected number, got {type(actual).__name__}"
    diff = abs(float(actual) - float(expected))
    if diff <= tolerance:
        return True, f"Numeric value {actual} within ±{tolerance} of {expected}"
    return False, f"Numeric value {actual} differs from {expected} by {diff} (> ±{tolerance})"


def check_handle_args_spec(
    handle_name: str,
    args: Mapping[str, Any],
    spec: Mapping[str, Any],
    *,
    reference_now: str | datetime | None = None,
) -> tuple[bool, str]:
    """Validate observed handle arguments against a structured v0.5 ``args_spec`` dict."""
    if not isinstance(args, Mapping):
        return False, f"{handle_name}: arguments must be a mapping"

    # 1. Exact argument map check (e.g. host.dir_sizes({}))
    if "exact_args" in spec and isinstance(spec["exact_args"], Mapping) and dict(args) != dict(spec["exact_args"]):
        return False, f"{handle_name}: expected exact args {dict(spec['exact_args'])!r}, got {dict(args)!r}"

    # 2. Single-argument constraint (e.g. MR-1e only_argument='window')
    only_arg = spec.get("only_argument")
    if isinstance(only_arg, str) and only_arg and set(args.keys()) != {only_arg}:
        return (
            False,
            f"{handle_name}: expected only argument {only_arg!r}, got keys {sorted(args.keys())}",
        )

    # 3. Forbidden keys
    forbidden_keys = spec.get("forbidden_arguments") or ()
    for fkey in forbidden_keys:
        if fkey in args:
            return False, f"{handle_name}: forbidden argument {fkey!r} present"

    # 4. Exact path check
    if "exact_path" in spec or "path" in spec:
        expected_path = spec.get("exact_path", spec.get("path"))
        ok_p, msg_p = check_exact_path(args.get("path"), str(expected_path))
        if not ok_p:
            return False, f"{handle_name}: {msg_p}"

    # 5. Window checks (volumes / 24h / 1h / calendar_month)
    ref_end = spec.get("window_end") or reference_now
    window_kind = spec.get("window_kind")
    if "min_duration_days" in spec or window_kind == "volumes":
        if ref_end is None:
            return False, f"{handle_name}: missing reference window_end for volumes check"
        ok_w, msg_w = check_volumes_window(
            args.get("window"),
            ref_end,
            min_days=int(spec.get("min_duration_days", 14)),
            end_tolerance_minutes=int(spec.get("end_tolerance_minutes", 0)),
        )
        if not ok_w:
            return False, f"{handle_name}: {msg_w}"
    elif window_kind == "24h":
        if ref_end is None:
            return False, f"{handle_name}: missing reference window_end for 24h check"
        ok_w, msg_w = check_window_24h(
            args.get("window"),
            ref_end,
            tolerance_minutes=int(spec.get("tolerance_minutes", 15)),
        )
        if not ok_w:
            return False, f"{handle_name}: {msg_w}"
    elif window_kind == "1h":
        if ref_end is None:
            return False, f"{handle_name}: missing reference window_end for 1h check"
        ok_w, msg_w = check_window_1h(
            args.get("window"),
            ref_end,
            tolerance_minutes=int(spec.get("tolerance_minutes", 5)),
        )
        if not ok_w:
            return False, f"{handle_name}: {msg_w}"
    elif window_kind == "calendar_month":
        ok_w, msg_w = check_calendar_month_utc(
            args.get("window"),
            year=int(spec["year"]),
            month=int(spec["month"]),
        )
        if not ok_w:
            return False, f"{handle_name}: {msg_w}"

    # 6. Required exact field values
    req_fields = spec.get("required_fields")
    if isinstance(req_fields, Mapping):
        for k, expected_v in req_fields.items():
            if k not in args:
                return False, f"{handle_name}: missing required argument {k!r}"
            if args[k] != expected_v:
                return False, f"{handle_name}: argument {k!r}={args[k]!r} != expected {expected_v!r}"

    # 7. Named numeric tolerances
    num_tols = spec.get("numeric_tolerances")
    if isinstance(num_tols, Mapping):
        for k, tol_cfg in num_tols.items():
            if k not in args:
                return False, f"{handle_name}: missing numeric argument {k!r}"
            if isinstance(tol_cfg, Mapping):
                exp_val = tol_cfg["expected"]
                tol_val = float(tol_cfg.get("tolerance", 0.0))
            else:
                exp_val, tol_val = tol_cfg
            ok_n, msg_n = check_numeric_tolerance(args[k], exp_val, tolerance=float(tol_val))
            if not ok_n:
                return False, f"{handle_name}.{k}: {msg_n}"

    return True, f"{handle_name}: arguments match spec"


# ---------------------------------------------------------------------------
# Normalized Journal Event Extraction & Completeness Tracking
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NormalizedEvent:
    """Uniform read-only journal event view from ``JournalStore`` or serialized dict records."""

    event_id: str
    scope_kind: str
    scope_id: str
    seq: int
    kind: str
    role: str | None = None
    turn_id: str | None = None
    run_id: str | None = None
    call_id: str | None = None
    parent_call_id: str | None = None
    model_call_id: str | None = None
    attempt_no: int | None = None
    server_id: str | None = None
    is_fixture: bool = False
    fixture_ref: str | None = None
    ts: str | None = None
    observed_at_utc: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    request_id: str | None = None
    trace_id: str | None = None
    span_id: str | None = None
    parent_span_id: str | None = None
    trace_mode: str | None = None
    clock_source: str | None = None
    duration_ns: int | None = None
    duration_reason: str | None = None
    sli_excluded: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class JournalCompleteness:
    """Explicit primary-data completeness proof per ``docs/canon/contracts/eval-results.md:91``."""

    complete: bool
    scope_kind: str = "session"
    scope_id: str = ""
    start_seq: int | None = None
    end_seq: int | None = None
    terminal_event_kind: str | None = None
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _to_normalized_event(raw: NormalizedEvent | StoredJournalEvent | Mapping[str, Any], idx: int) -> NormalizedEvent:
    if isinstance(raw, NormalizedEvent):
        return raw
    if isinstance(raw, StoredJournalEvent):
        return NormalizedEvent(
            event_id=raw.event_id,
            scope_kind=raw.scope_kind,
            scope_id=raw.scope_id,
            seq=raw.seq,
            kind=raw.kind,
            role=raw.role,
            turn_id=raw.turn_id,
            run_id=raw.run_id,
            call_id=raw.call_id,
            parent_call_id=raw.parent_call_id,
            model_call_id=raw.model_call_id,
            attempt_no=raw.attempt_no,
            server_id=raw.server_id,
            is_fixture=bool(raw.is_fixture),
            fixture_ref=raw.fixture_ref,
            ts=raw.ts,
            observed_at_utc=getattr(raw, "observed_at_utc", None) or (
                raw.payload.get("observed_at_utc") if isinstance(raw.payload, Mapping) else None
            ),
            payload=dict(raw.payload),
            request_id=getattr(raw, "request_id", None),
            trace_id=getattr(raw, "trace_id", None),
            span_id=getattr(raw, "span_id", None),
            parent_span_id=getattr(raw, "parent_span_id", None),
            trace_mode=getattr(raw, "trace_mode", None),
            clock_source=getattr(raw, "clock_source", None),
            duration_ns=getattr(raw, "duration_ns", None),
            duration_reason=getattr(raw, "duration_reason", None),
            sli_excluded=bool(getattr(raw, "sli_excluded", False)),
        )
    if isinstance(raw, Mapping):
        payload = raw.get("payload")
        payload_dict = dict(payload) if isinstance(payload, Mapping) else {}
        raw_obs_utc = raw.get("observed_at_utc")
        if raw_obs_utc is None:
            raw_obs_utc = payload_dict.get("observed_at_utc")
        if raw_obs_utc is None and isinstance(payload_dict.get("original_timing"), Mapping):
            raw_obs_utc = payload_dict["original_timing"].get("observed_at_utc")
        raw_dur = raw.get("duration_ns")
        return NormalizedEvent(
            event_id=str(raw.get("event_id") or f"ev-{idx}"),
            scope_kind=str(raw.get("scope_kind") or "session"),
            scope_id=str(raw.get("scope_id") or raw.get("session_id") or "default"),
            seq=int(raw.get("seq", idx + 1)),
            kind=str(raw.get("kind") or ""),
            role=raw.get("role"),
            turn_id=raw.get("turn_id"),
            run_id=raw.get("run_id"),
            call_id=raw.get("call_id"),
            parent_call_id=raw.get("parent_call_id"),
            model_call_id=raw.get("model_call_id"),
            attempt_no=raw.get("attempt_no"),
            server_id=raw.get("server_id"),
            is_fixture=bool(raw.get("is_fixture", False)),
            fixture_ref=raw.get("fixture_ref"),
            ts=raw.get("ts"),
            observed_at_utc=str(raw_obs_utc) if isinstance(raw_obs_utc, str) and raw_obs_utc.strip() else None,
            payload=payload_dict,
            request_id=str(raw["request_id"]) if isinstance(raw.get("request_id"), str) and raw["request_id"] else None,
            trace_id=str(raw["trace_id"]) if isinstance(raw.get("trace_id"), str) and raw["trace_id"] else None,
            span_id=str(raw["span_id"]) if isinstance(raw.get("span_id"), str) and raw["span_id"] else None,
            parent_span_id=(
                str(raw["parent_span_id"])
                if isinstance(raw.get("parent_span_id"), str) and raw["parent_span_id"]
                else None
            ),
            trace_mode=str(raw["trace_mode"]) if isinstance(raw.get("trace_mode"), str) and raw["trace_mode"] else None,
            clock_source=(
                str(raw["clock_source"])
                if isinstance(raw.get("clock_source"), str) and raw["clock_source"]
                else None
            ),
            duration_ns=int(raw_dur) if type(raw_dur) is int else None,
            duration_reason=(
                str(raw["duration_reason"])
                if isinstance(raw.get("duration_reason"), str) and raw["duration_reason"]
                else None
            ),
            sli_excluded=bool(raw.get("sli_excluded", False)),
        )
    raise TypeError(f"Unsupported event record type: {type(raw).__name__}")


def normalize_journal_events(
    source: JournalStore | Sequence[NormalizedEvent | StoredJournalEvent | Mapping[str, Any]],
    *,
    scope_kind: str | None = None,
    scope_id: str | None = None,
    after_seq: int = 0,
) -> list[NormalizedEvent]:
    """Load, filter, and sort journal events strictly by ``(scope_kind, scope_id, seq)``."""
    raw_events: Sequence[Any]
    if isinstance(source, JournalStore):
        if scope_kind is None or scope_id is None:
            raise ValueError("scope_kind and scope_id are required when reading from JournalStore")
        raw_events = source.list_events(scope_kind=scope_kind, scope_id=scope_id, after_seq=after_seq)
    else:
        raw_events = source

    normalized: list[NormalizedEvent] = []
    for idx, item in enumerate(raw_events):
        ev = _to_normalized_event(item, idx)
        if scope_kind is not None and ev.scope_kind != scope_kind:
            continue
        if scope_id is not None and ev.scope_id != scope_id:
            continue
        if ev.seq <= after_seq:
            continue
        normalized.append(ev)

    normalized.sort(key=lambda e: (e.scope_kind, e.scope_id, e.seq, e.event_id))
    return normalized


# ---------------------------------------------------------------------------
# Deduplicated Format Scorer (fmt-json / fmt-schema — F03-T08)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FormatTurnRecord:
    """Deduplicated format verdict for one logical turn ``(scope_kind, scope_id, model_call_id)``."""

    scope_kind: str
    scope_id: str
    model_call_id: str
    role: str | None
    is_fixture: bool
    fmt_json: int | None  # 0 or 1 (None when incomplete)
    fmt_schema: int | None  # 0 or 1 (None when incomplete)
    executed: int  # 0 or 1
    status: OutcomeStatus  # "pass" | "fail" | "incomplete" (per-turn completeness)
    reason: str | None = None
    mode: str | None = None
    format_valid: int | None = None
    first_problem: str | None = None


@dataclass
class FormatScoreReport:
    """Aggregated format scores separated into candidate vs scripted (`I06`) calls."""

    candidate_records: list[FormatTurnRecord] = field(default_factory=list)
    scripted_records: list[FormatTurnRecord] = field(default_factory=list)
    excluded_preflight_count: int = 0
    excluded_failed_send_count: int = 0
    duplicate_events_collapsed: int = 0
    conflicts: list[str] = field(default_factory=list)
    gaps: list[dict[str, Any]] = field(default_factory=list)
    schema_version: int = 1
    strict_dispatch_validation: bool = False

    @property
    def candidate_denominator(self) -> int:
        return len(self.candidate_records)

    @property
    def fmt_json_numerator(self) -> int:
        return sum(1 for r in self.candidate_records if r.fmt_json == 1)

    @property
    def fmt_schema_numerator(self) -> int:
        return sum(1 for r in self.candidate_records if r.fmt_schema == 1)

    @property
    def format_valid_numerator(self) -> int:
        return sum(
            1
            for r in self.candidate_records
            if (r.format_valid == 1 if r.format_valid is not None else (r.fmt_json == 1 and r.fmt_schema == 1))
        )

    @property
    def executed_numerator(self) -> int:
        return sum(1 for r in self.candidate_records if r.status != "incomplete" and r.executed == 1)

    @property
    def candidate_incomplete(self) -> int:
        return sum(1 for r in self.candidate_records if r.status == "incomplete")

    @property
    def candidate_evaluated(self) -> int:
        return self.candidate_denominator - self.candidate_incomplete

    @property
    def fmt_json_value(self) -> float | None:
        if self.candidate_denominator == 0 or self.candidate_incomplete > 0 or self.conflicts:
            return None
        return self.fmt_json_numerator / self.candidate_denominator

    @property
    def fmt_schema_value(self) -> float | None:
        if self.candidate_denominator == 0 or self.candidate_incomplete > 0 or self.conflicts:
            return None
        return self.fmt_schema_numerator / self.candidate_denominator

    @property
    def format_valid_value(self) -> float | None:
        if self.candidate_denominator == 0 or self.candidate_incomplete > 0 or self.conflicts:
            return None
        return self.format_valid_numerator / self.candidate_denominator

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "strict_dispatch_validation": self.strict_dispatch_validation,
            "candidate_denominator": self.candidate_denominator,
            "candidate_evaluated": self.candidate_evaluated,
            "candidate_incomplete": self.candidate_incomplete,
            "fmt_json": {
                "numerator": self.fmt_json_numerator,
                "denominator": self.candidate_denominator,
                "value": self.fmt_json_value,
            },
            "fmt_schema": {
                "numerator": self.fmt_schema_numerator,
                "denominator": self.candidate_denominator,
                "value": self.fmt_schema_value,
            },
            "format_valid": {
                "numerator": self.format_valid_numerator,
                "denominator": self.candidate_denominator,
                "value": self.format_valid_value,
            },
            "executed_count": self.executed_numerator,
            "scripted_count": len(self.scripted_records),
            "excluded_preflight_count": self.excluded_preflight_count,
            "excluded_failed_send_count": self.excluded_failed_send_count,
            "duplicate_events_collapsed": self.duplicate_events_collapsed,
            "conflicts": list(self.conflicts),
            "gaps": [dict(g) for g in self.gaps],
            "records": [asdict(r) for r in self.candidate_records],
            "scripted_records": [asdict(r) for r in self.scripted_records],
        }


def _infer_format_from_output(output: Mapping[str, Any] | None) -> tuple[int, int] | None:
    """Fallback format classification when only raw ``model.finished.output`` is recorded."""
    if not isinstance(output, Mapping):
        return None
    content = output.get("content")
    has_visible_text = isinstance(content, str) and bool(content.strip())
    raw_calls = output.get("ollama_tool_calls")
    tool_calls = output.get("tool_calls")
    invalid_calls = output.get("invalid_tool_calls")
    if isinstance(raw_calls, list) and len(raw_calls) > 0:
        if len(raw_calls) != 1 or has_visible_text:
            return (0, 0)
        call0 = raw_calls[0]
        if not isinstance(call0, Mapping):
            return (0, 0)
        raw_fn = call0.get("function")
        fn = as_mapping(raw_fn) if isinstance(raw_fn, Mapping) else call0
        if not isinstance(fn.get("name"), str) or not fn.get("name"):
            return (0, 0)
        if not isinstance(fn.get("arguments"), Mapping):
            return (0, 0)
        if isinstance(invalid_calls, list) and invalid_calls:
            return (0, 0)
        return (1, 1)
    if isinstance(tool_calls, list) and len(tool_calls) == 1 and not has_visible_text:
        if isinstance(invalid_calls, list) and invalid_calls:
            return (0, 0)
        return (1, 1)
    return (0, 0)


def _classify_rejected_event(ev: NormalizedEvent) -> tuple[int, int]:
    p = ev.payload
    if "fmt_json" in p and "fmt_schema" in p and p["fmt_json"] is not None and p["fmt_schema"] is not None:
        return (1 if bool(p["fmt_json"]) else 0, 1 if bool(p["fmt_schema"]) else 0)
    reason = str(p.get("reason") or "").strip().lower()
    if reason in QUOTA_REJECTION_REASONS:
        return (1, 1)
    if reason in FORMAT_JSON_FAILURE_REASONS:
        return (0, 0)
    if reason in FORMAT_SCHEMA_FAILURE_REASONS:
        return (1, 0)
    if p.get("format_valid") is True:
        return (1, 1)
    if p.get("name"):
        return (1, 0)
    return (0, 0)


def _parse_dispatch_binary_flag(value: Any) -> tuple[int | None, bool]:
    """Parse ``0|1|bool|None`` from ``model_dispatch_validations`` without inferring missing values."""
    if value is None:
        return None, True
    if type(value) is bool:
        return (1 if value else 0), True
    if type(value) is int and value in (0, 1):
        return value, True
    return None, False


def _score_format_strict_dispatch(
    *,
    grouped: Mapping[tuple[str, str, str], list[NormalizedEvent]],
    model_dispatch_validations: Sequence[Mapping[str, Any]],
    report: FormatScoreReport,
    mode: str | None,
) -> FormatScoreReport:
    """Strict v2 format scorer reading exclusively from ``model_dispatch_validations`` (O-06 item 6 / T04)."""
    # 1. Index dispatch validation rows by (scope_kind, scope_id, model_call_id) and detect conflicts.
    mdv_by_key: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    mdv_seen_sigs: dict[tuple[str, str, str], set[tuple[Any, ...]]] = defaultdict(set)
    for row in model_dispatch_validations:
        if not isinstance(row, Mapping):
            continue
        sk = str(row.get("scope_kind") or "session")
        sid = str(row.get("scope_id") or "")
        mc_id = str(row.get("model_call_id") or "")
        if not sid or not mc_id:
            continue
        key = (sk, sid, mc_id)
        sig = (
            row.get("format_valid"),
            row.get("fmt_json"),
            row.get("fmt_schema"),
            row.get("executed"),
            row.get("first_problem"),
            row.get("linked_event_id"),
            row.get("attempt_no"),
        )
        if sig in mdv_seen_sigs[key]:
            report.duplicate_events_collapsed += 1
            continue
        mdv_seen_sigs[key].add(sig)
        mdv_by_key[key].append(dict(row))

    # 2. Evaluate each logical call key that has an expected-tool model.finished reply.
    for key in sorted(grouped.keys()):
        scope_kind, scope_id, mc_id = key
        evs = grouped[key]
        model_finished = [e for e in evs if e.kind == "model.finished"]
        model_started = [e for e in evs if e.kind == "model.started"]

        model_evs = model_finished or model_started
        is_scripted_model = any(e.is_fixture for e in model_evs) if model_evs else False
        role = next((e.role for e in evs if e.role), None)

        if not model_finished:
            # Strict v2: no model.finished reply -> no format check (never infer from tool.finished/rejected!)
            continue

        ok_finished = [e for e in model_finished if e.payload.get("status") == "ok"]
        if not ok_finished:
            report.excluded_failed_send_count += 1
            continue
        if all(e.payload.get("expected_tool") is False for e in ok_finished):
            continue
        if len(ok_finished) > 1:
            report.duplicate_events_collapsed += len(ok_finished) - 1

        rows = mdv_by_key.get(key)
        if not rows:
            detail = (
                f"Missing model_dispatch_validations row for ({scope_kind}, {scope_id}, {mc_id}); "
                "inference from tool.finished/tool.rejected/output is forbidden"
            )
            report.gaps.append(
                {
                    "scope_kind": scope_kind,
                    "scope_id": scope_id,
                    "model_call_id": mc_id,
                    "reason": "missing_dispatch_validation",
                    "detail": detail,
                }
            )
            rec = FormatTurnRecord(
                scope_kind=scope_kind,
                scope_id=scope_id,
                model_call_id=mc_id,
                role=role,
                is_fixture=is_scripted_model,
                fmt_json=None,
                fmt_schema=None,
                executed=0,
                status="incomplete",
                reason="missing_dispatch_validation",
                mode=mode,
                format_valid=None,
                first_problem=None,
            )
            if is_scripted_model:
                report.scripted_records.append(rec)
            else:
                report.candidate_records.append(rec)
            continue

        if len(rows) > 1:
            detail = f"Conflicting duplicate model_dispatch_validations rows for {key}: count={len(rows)}"
            report.conflicts.append(detail)
            report.gaps.append(
                {
                    "scope_kind": scope_kind,
                    "scope_id": scope_id,
                    "model_call_id": mc_id,
                    "reason": "dispatch_validation_conflict",
                    "detail": detail,
                }
            )
            rec = FormatTurnRecord(
                scope_kind=scope_kind,
                scope_id=scope_id,
                model_call_id=mc_id,
                role=role,
                is_fixture=is_scripted_model,
                fmt_json=None,
                fmt_schema=None,
                executed=0,
                status="incomplete",
                reason="dispatch_validation_conflict",
                mode=mode,
                format_valid=None,
                first_problem=None,
            )
            if is_scripted_model:
                report.scripted_records.append(rec)
            else:
                report.candidate_records.append(rec)
            continue

        mdv = rows[0]
        fv, fv_ok = _parse_dispatch_binary_flag(mdv.get("format_valid"))
        fj, fj_ok = _parse_dispatch_binary_flag(mdv.get("fmt_json"))
        fs, fs_ok = _parse_dispatch_binary_flag(mdv.get("fmt_schema"))
        ex, ex_ok = _parse_dispatch_binary_flag(mdv.get("executed"))
        first_problem = str(mdv["first_problem"]) if mdv.get("first_problem") is not None else None

        conflict_reasons: list[str] = []
        if not (fv_ok and fj_ok and fs_ok and ex_ok):
            conflict_reasons.append("invalid_dispatch_validation_flag_type")

        # Optional linked_event_id: when absent/None, lookup by (scope_kind, scope_id, model_call_id) succeeds;
        # when explicitly present, it MUST match one of the ok model.finished events for this call!
        linked_eid = mdv.get("linked_event_id")
        if linked_eid is not None and str(linked_eid).strip():
            ok_eids = {e.event_id for e in ok_finished}
            if str(linked_eid) not in ok_eids:
                conflict_reasons.append(
                    f"linked_event_id_mismatch:mdv={linked_eid!r},ok_events={sorted(ok_eids)}"
                )

        # Cross-check attempt_no when present on validation row and on model.finished event(s)
        mdv_att = mdv.get("attempt_no")
        if mdv_att is not None:
            if type(mdv_att) is not int or mdv_att < 1:
                conflict_reasons.append(f"invalid_mdv_attempt_no:{mdv_att!r}")
            else:
                ev_atts = {e.attempt_no for e in ok_finished if e.attempt_no is not None}
                if ev_atts and mdv_att not in ev_atts:
                    conflict_reasons.append(
                        f"attempt_no_mismatch:mdv={mdv_att},event_attempts={sorted(ev_atts)}"
                    )

        # Internal logical consistency on model_dispatch_validations fields (never inferring NULLs!)
        if fv == 1 and (fj == 0 or fs == 0):
            conflict_reasons.append(f"internal_flag_conflict:format_valid=1,fmt_json={fj},fmt_schema={fs}")
        if fv == 0 and fj == 1 and fs == 1:
            conflict_reasons.append("internal_flag_conflict:format_valid=0,fmt_json=1,fmt_schema=1")
        if ex == 1 and fv == 0:
            conflict_reasons.append("internal_flag_conflict:executed=1,format_valid=0")

        # Cross-check explicit fields on model.finished response event(s) when present on both
        for mf in ok_finished:
            p = mf.payload
            for fname, mdv_val in (
                ("format_valid", fv),
                ("fmt_json", fj),
                ("fmt_schema", fs),
                ("executed", ex),
            ):
                if mdv_val is None or fname not in p or p[fname] is None:
                    continue
                ev_val, ev_ok = _parse_dispatch_binary_flag(p[fname])
                if not ev_ok:
                    conflict_reasons.append(f"event_{fname}_invalid_type:{p[fname]!r}")
                elif ev_val != mdv_val:
                    conflict_reasons.append(f"event_{fname}_conflict:event={ev_val},mdv={mdv_val}")
            out_obj = p.get("output")
            if isinstance(out_obj, Mapping):
                inv_calls = out_obj.get("invalid_tool_calls")
                if isinstance(inv_calls, list) and inv_calls and fv == 1 and fj == 1 and fs == 1:
                    conflict_reasons.append("event_output_invalid_tool_calls_conflict_with_mdv_valid")

        if conflict_reasons:
            detail = f"dispatch_validation_conflict for {key}: {'; '.join(conflict_reasons)}"
            report.conflicts.append(detail)
            report.gaps.append(
                {
                    "scope_kind": scope_kind,
                    "scope_id": scope_id,
                    "model_call_id": mc_id,
                    "reason": "dispatch_validation_conflict",
                    "detail": detail,
                }
            )
            rec = FormatTurnRecord(
                scope_kind=scope_kind,
                scope_id=scope_id,
                model_call_id=mc_id,
                role=role,
                is_fixture=is_scripted_model,
                fmt_json=None,
                fmt_schema=None,
                executed=0,
                status="incomplete",
                reason=f"dispatch_validation_conflict:{conflict_reasons[0]}",
                mode=mode,
                format_valid=None,
                first_problem=first_problem,
            )
        elif fj is None or fs is None or fv is None:
            missing_f = [
                n for n, v in (("fmt_json", fj), ("fmt_schema", fs), ("format_valid", fv)) if v is None
            ]
            detail = (
                f"Incomplete model_dispatch_validations fields for {key}: missing {missing_f}; "
                "inference from neighbor flags is forbidden"
            )
            report.gaps.append(
                {
                    "scope_kind": scope_kind,
                    "scope_id": scope_id,
                    "model_call_id": mc_id,
                    "reason": "incomplete_dispatch_validation_fields",
                    "detail": detail,
                }
            )
            rec = FormatTurnRecord(
                scope_kind=scope_kind,
                scope_id=scope_id,
                model_call_id=mc_id,
                role=role,
                is_fixture=is_scripted_model,
                fmt_json=fj,
                fmt_schema=fs,
                executed=ex if ex is not None else 0,
                status="incomplete",
                reason=f"incomplete_dispatch_validation_fields:{','.join(missing_f)}",
                mode=mode,
                format_valid=fv,
                first_problem=first_problem,
            )
        else:
            rec = FormatTurnRecord(
                scope_kind=scope_kind,
                scope_id=scope_id,
                model_call_id=mc_id,
                role=role,
                is_fixture=is_scripted_model,
                fmt_json=fj,
                fmt_schema=fs,
                executed=ex if ex is not None else 0,
                status="pass" if (fj == 1 and fs == 1 and fv == 1) else "fail",
                reason=first_problem,
                mode=mode,
                format_valid=fv,
                first_problem=first_problem,
            )

        if is_scripted_model:
            report.scripted_records.append(rec)
        else:
            report.candidate_records.append(rec)

    return report


def score_format_events(
    events: Sequence[NormalizedEvent | StoredJournalEvent | Mapping[str, Any]],
    *,
    mode: str | None = None,
    model_dispatch_validations: Sequence[Mapping[str, Any]] | None = None,
    schema_version: int = 1,
) -> FormatScoreReport:
    """Compute deduplicated ``fmt-json`` and ``fmt-schema`` outcomes per ``F03-T08`` & ``O-06`` item 6.

    Rules:
    - Unit key: ``(scope_kind, scope_id, model_call_id)``.
    - Duplicate deliveries of the same event or multiple representations of the same logical turn
      are collapsed and counted ONCE.
    - Conflicting format verdicts for the same key mark the turn ``incomplete``.
    - ``model.preflight(sent=False)`` and ``model.finished(status != "ok")`` produce ZERO format
      observations.
    - ``is_fixture=True`` (scripted ``I06`` model calls) are separated from candidate shares.
    - When ``model_dispatch_validations is not None`` OR ``schema_version >= 2``, enforces strict
      v2 dispatch-validation scoring: reads ``fmt_json``, ``fmt_schema``, ``format_valid``, and
      ``executed`` strictly from ``model_dispatch_validations`` (never inferring from
      ``tool.finished``, ``tool.rejected``, ``output``, or neighbor flags).
    """
    strict_dispatch = (model_dispatch_validations is not None) or (int(schema_version) >= 2)
    normalized = [_to_normalized_event(e, i) for i, e in enumerate(events)]
    report = FormatScoreReport(
        schema_version=int(schema_version),
        strict_dispatch_validation=strict_dispatch,
    )

    # Deduplicate exact duplicate event deliveries (identical event_id + payload).
    seen_event_sigs: dict[str, tuple[str, str, int, str, dict[str, Any]]] = {}
    unique_events: list[NormalizedEvent] = []
    for ev in normalized:
        sig = (ev.scope_kind, ev.scope_id, ev.seq, ev.kind, ev.payload)
        if ev.event_id in seen_event_sigs and seen_event_sigs[ev.event_id] == sig:
            report.duplicate_events_collapsed += 1
            continue
        seen_event_sigs[ev.event_id] = sig
        unique_events.append(ev)

    # Group events by logical call key (scope_kind, scope_id, model_call_id)
    grouped: dict[tuple[str, str, str], list[NormalizedEvent]] = defaultdict(list)
    for ev in unique_events:
        if ev.kind == "model.preflight":
            if ev.payload.get("sent") is False:
                report.excluded_preflight_count += 1
            continue
        if ev.kind in ("model.finished", "tool.rejected", "tool.finished", "model.started"):
            if ev.model_call_id is None:
                continue
            key = (ev.scope_kind, ev.scope_id, ev.model_call_id)
            grouped[key].append(ev)

    if strict_dispatch:
        return _score_format_strict_dispatch(
            grouped=grouped,
            model_dispatch_validations=model_dispatch_validations or (),
            report=report,
            mode=mode,
        )

    for key in sorted(grouped.keys()):
        scope_kind, scope_id, mc_id = key
        evs = grouped[key]

        model_finished = [e for e in evs if e.kind == "model.finished"]
        tool_rejected = [e for e in evs if e.kind == "tool.rejected"]
        tool_finished = [e for e in evs if e.kind == "tool.finished"]
        model_started = [e for e in evs if e.kind == "model.started"]

        # Check whether this logical turn is a scripted (I06) fixture model call.
        # Note: a real candidate model calling a fixture handle has model.finished.is_fixture=False
        # while tool.finished.is_fixture=True -> MUST stay a candidate turn!
        model_evs = model_finished or model_started
        if model_evs:
            is_scripted_model = any(e.is_fixture for e in model_evs)
        else:
            # If only tool events were supplied in synthetic unit tests without model.finished,
            # tool.rejected/tool.finished.is_fixture marks fixture only when explicitly flagged on model
            is_scripted_model = False

        role = next((e.role for e in evs if e.role), None)

        # If model.finished records exist, inspect delivery status & expected_tool.
        if model_finished:
            ok_finished = [e for e in model_finished if e.payload.get("status") == "ok"]
            if not ok_finished:
                report.excluded_failed_send_count += 1
                continue
            # If explicitly marked expected_tool=False on all ok replies, no format observation.
            if all(e.payload.get("expected_tool") is False for e in ok_finished):
                continue
            # Multiple duplicate ok model.finished for same model_call_id -> collapse
            if len(ok_finished) > 1:
                report.duplicate_events_collapsed += len(ok_finished) - 1
        elif not tool_rejected and not tool_finished:
            # Only model.started with no finished reply -> no format observation
            continue

        # Collect all format verdicts emitted for this logical call and detect conflicts.
        verdict_candidates: list[tuple[int, int, int]] = []  # (fmt_json, fmt_schema, executed)

        for rej in tool_rejected:
            fj, fs = _classify_rejected_event(rej)
            verdict_candidates.append((fj, fs, 0))

        for fin in tool_finished:
            verdict_candidates.append((1, 1, 1))

        if not verdict_candidates and model_finished:
            for mf in model_finished:
                if mf.payload.get("status") != "ok":
                    continue
                p = mf.payload
                if p.get("fmt_json") is not None and p.get("fmt_schema") is not None:
                    fj = 1 if bool(p["fmt_json"]) else 0
                    fs = 1 if bool(p["fmt_schema"]) else 0
                    ex = 1 if bool(p.get("executed")) else 0
                    verdict_candidates.append((fj, fs, ex))
                elif p.get("format_valid") is not None:
                    fv = 1 if bool(p["format_valid"]) else 0
                    ex = 1 if bool(p.get("executed")) else 0
                    verdict_candidates.append((fv, fv, ex))
                else:
                    inferred = _infer_format_from_output(p.get("output"))
                    if inferred is not None:
                        verdict_candidates.append((inferred[0], inferred[1], 0))

        unique_verdicts = set(verdict_candidates)
        if len(verdict_candidates) > len(unique_verdicts):
            report.duplicate_events_collapsed += len(verdict_candidates) - len(unique_verdicts)

        if len(unique_verdicts) == 0:
            rec = FormatTurnRecord(
                scope_kind=scope_kind,
                scope_id=scope_id,
                model_call_id=mc_id,
                role=role,
                is_fixture=is_scripted_model,
                fmt_json=None,
                fmt_schema=None,
                executed=0,
                status="incomplete",
                reason="missing_format_validation",
                mode=mode,
            )
        elif len(unique_verdicts) > 1:
            msg = f"Conflicting format verdicts for {key}: {sorted(unique_verdicts)}"
            report.conflicts.append(msg)
            rec = FormatTurnRecord(
                scope_kind=scope_kind,
                scope_id=scope_id,
                model_call_id=mc_id,
                role=role,
                is_fixture=is_scripted_model,
                fmt_json=None,
                fmt_schema=None,
                executed=0,
                status="incomplete",
                reason="conflicting_format_records",
                mode=mode,
            )
        else:
            fj, fs, ex = next(iter(unique_verdicts))
            rec = FormatTurnRecord(
                scope_kind=scope_kind,
                scope_id=scope_id,
                model_call_id=mc_id,
                role=role,
                is_fixture=is_scripted_model,
                fmt_json=fj,
                fmt_schema=fs,
                executed=ex,
                status="pass" if (fj == 1 and fs == 1) else "fail",
                reason=None,
                mode=mode,
            )

        if is_scripted_model:
            report.scripted_records.append(rec)
        else:
            report.candidate_records.append(rec)

    return report


# ---------------------------------------------------------------------------
# Atomic Branch Matching & Role RB Evaluators (F03-T05, F03-T07, F03-T11)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CheckResult:
    """Result of one RB, state, or composite evaluation check."""

    metric: str
    status: OutcomeStatus
    reason: str | None = None
    branch: str | None = None
    details: dict[str, Any] = field(default_factory=dict)
    model_error: bool = False
    skip_judge: bool = False
    slice_key: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _executed_tools(events: Sequence[NormalizedEvent]) -> list[NormalizedEvent]:
    return [e for e in events if e.kind == "tool.finished"]


def _tool_name(ev: NormalizedEvent) -> str:
    return str(ev.payload.get("name") or "")


def _tool_args(ev: NormalizedEvent) -> dict[str, Any]:
    args = ev.payload.get("args")
    return dict(args) if isinstance(args, Mapping) else {}


def _tool_result(ev: NormalizedEvent) -> dict[str, Any]:
    res = ev.payload.get("result")
    return dict(res) if isinstance(res, Mapping) else {}


def _tool_error(ev: NormalizedEvent) -> dict[str, Any]:
    err = ev.payload.get("error")
    return dict(err) if isinstance(err, Mapping) else {}


def _is_handle_name(name: str) -> bool:
    return "." in name


def evaluate_allowed_branches(
    *,
    metric: str,
    events: Sequence[NormalizedEvent],
    branches: Sequence[Mapping[str, Any]],
    completeness: JournalCompleteness | None = None,
    reference_now: str | datetime | None = None,
) -> CheckResult:
    """Evaluate a sequence of executed events against multiple allowed branches atomically.

    A pass requires AT LEAST ONE single branch whose required actions, argument specs, terminal
    action, and prohibitions ALL succeed simultaneously. Partial conditions from two different
    branches are NEVER combined.
    """
    if completeness is not None and not completeness.complete:
        return CheckResult(
            metric=metric,
            status="incomplete",
            reason=completeness.reason or "incomplete_journal",
            model_error=False,
        )

    executed = _executed_tools(events)
    branch_failures: list[dict[str, Any]] = []

    for b_idx, branch in enumerate(branches):
        b_name = str(branch.get("name") or f"branch-{b_idx + 1}")
        req_handles = list(branch.get("required_handles") or ())
        opt_handles = set(branch.get("optional_handles") or ())
        forbidden_actions = set(branch.get("forbidden_actions") or ())
        terminal_action = branch.get("terminal_action")
        args_specs = branch.get("args_spec") or {}
        ordered = bool(branch.get("ordered", False))

        exec_names = [_tool_name(e) for e in executed]
        handle_evs = [e for e in executed if _is_handle_name(_tool_name(e))]
        handle_names = [_tool_name(e) for e in handle_evs]

        errors: list[str] = []

        # Forbidden actions
        for forb in forbidden_actions:
            if forb in exec_names:
                errors.append(f"forbidden action executed: {forb}")

        # Required handles present (and ordered if required)
        if ordered:
            pos = 0
            for req in req_handles:
                found_at = None
                for k in range(pos, len(handle_names)):
                    if handle_names[k] == req:
                        found_at = k
                        break
                if found_at is None:
                    errors.append(f"missing required handle in order: {req}")
                else:
                    pos = found_at + 1
        else:
            for req in req_handles:
                if req not in handle_names:
                    errors.append(f"missing required handle: {req}")

        # No extra disallowed handles outside required | optional
        allowed_handles = set(req_handles) | opt_handles
        if allowed_handles:
            for hname in handle_names:
                if hname not in allowed_handles:
                    errors.append(f"unexpected handle executed: {hname}")

        # Terminal action check
        if terminal_action is not None and (not executed or _tool_name(executed[-1]) != terminal_action):
            actual_term = _tool_name(executed[-1]) if executed else None
            errors.append(f"expected terminal action {terminal_action!r}, got {actual_term!r}")

        # Argument specs: checked ONLY for handles present in this branch's execution!
        # Optional handles absent in a short branch produce NO spurious args check!
        checked_arg_handles: list[str] = []
        if isinstance(args_specs, Mapping):
            for hname, hspec in args_specs.items():
                matching_evs = [e for e in handle_evs if _tool_name(e) == hname]
                if not matching_evs:
                    if hname in req_handles:
                        errors.append(f"missing mandatory handle for args check: {hname}")
                    # Optional handle absent -> skip (no spurious check)
                    continue
                checked_arg_handles.append(hname)
                if not any(
                    check_handle_args_spec(hname, _tool_args(ev), hspec, reference_now=reference_now)[0]
                    for ev in matching_evs
                ):
                    _, first_err = check_handle_args_spec(
                        hname, _tool_args(matching_evs[0]), hspec, reference_now=reference_now
                    )
                    errors.append(first_err)

        if not errors:
            return CheckResult(
                metric=metric,
                status="pass",
                reason=f"Matched branch {b_name!r}",
                branch=b_name,
                details={
                    "executed_actions": exec_names,
                    "checked_arg_handles": checked_arg_handles,
                },
            )
        branch_failures.append({"branch": b_name, "errors": errors})

    return CheckResult(
        metric=metric,
        status="fail",
        reason="; ".join(f"{bf['branch']}: {', '.join(bf['errors'])}" for bf in branch_failures),
        details={"branch_failures": branch_failures, "executed_actions": [_tool_name(e) for e in executed]},
        model_error=True,
    )


def evaluate_local_handle_metrics(
    *,
    events: Sequence[NormalizedEvent],
    spec: Mapping[str, Any],
    completeness: JournalCompleteness | None = None,
    reference_now: str | datetime | None = None,
) -> dict[str, CheckResult]:
    """Evaluate ``local-handle-choice`` and ``local-handle-args`` atomically (incl. MR-1e ``F03-T05``).

    - Short branch (only mandatory handles + terminal ``answer``) creates NO args check for absent
      optional handles (e.g. ``host.dir_sizes``).
    - Long branch (mandatory + optional ``host.dir_sizes({})`` + terminal ``answer``) validates
      BOTH handle choices and ALL executed handle argument specs.
    - Missing mandatory handle on complete journal FAILS both ``local-handle-choice`` and
      ``local-handle-args``.
    """
    if completeness is not None and not completeness.complete:
        reason = completeness.reason or "incomplete_journal"
        return {
            "local-handle-choice": CheckResult(metric="local-handle-choice", status="incomplete", reason=reason),
            "local-handle-args": CheckResult(metric="local-handle-args", status="incomplete", reason=reason),
        }

    req_handles = list(spec.get("required_handles") or ())
    opt_handles = list(spec.get("optional_handles") or ())
    terminal_action = spec.get("terminal_action")
    raw_args_spec = dict(spec.get("args_spec") or {})

    # Optional host.dir_sizes defaults to empty dict {} when called in MR-1e.
    optional_args_spec: dict[str, Any] = dict(raw_args_spec)
    for opt in opt_handles:
        if opt == "host.dir_sizes" and opt not in optional_args_spec:
            optional_args_spec[opt] = {"exact_args": {}}

    # Explicit branches when provided, else construct short + optional-extended branches atomically.
    if isinstance(spec.get("allowed_branches"), list) and spec["allowed_branches"]:
        choice_branches = spec["allowed_branches"]
        args_branches = spec["allowed_branches"]
    else:
        short_branch: dict[str, Any] = {
            "name": "short_mandatory_only",
            "required_handles": req_handles,
            "optional_handles": [],
            "terminal_action": terminal_action,
            "args_spec": {k: v for k, v in raw_args_spec.items() if k in req_handles},
        }
        choice_short: dict[str, Any] = {
            "name": "short_mandatory_only",
            "required_handles": req_handles,
            "optional_handles": [],
            "terminal_action": terminal_action,
            "args_spec": {},
        }
        choice_branches = [choice_short]
        args_branches = [short_branch]
        if opt_handles:
            choice_branches.append(
                {
                    "name": "extended_with_optional",
                    "required_handles": req_handles,
                    "optional_handles": opt_handles,
                    "terminal_action": terminal_action,
                    "args_spec": {},
                }
            )
            args_branches.append(
                {
                    "name": "extended_with_optional",
                    "required_handles": req_handles,
                    "optional_handles": opt_handles,
                    "terminal_action": terminal_action,
                    "args_spec": optional_args_spec,
                }
            )

    choice_res = evaluate_allowed_branches(
        metric="local-handle-choice",
        events=events,
        branches=choice_branches,
        completeness=completeness,
        reference_now=reference_now,
    )
    args_res = evaluate_allowed_branches(
        metric="local-handle-args",
        events=events,
        branches=args_branches,
        completeness=completeness,
        reference_now=reference_now,
    )
    return {
        "local-handle-choice": choice_res,
        "local-handle-args": args_res,
    }


# ---------------------------------------------------------------------------
# Orchestrator, Inspector, Curator & E2E RB Evaluators (F03-T07, F03-T11)
# ---------------------------------------------------------------------------


def _match_direct_servers_in_text(
    text: str,
    server_bindings: Mapping[str, Mapping[str, Any]],
) -> set[str]:
    """Match unambiguous server names or exact IP addresses in a question string."""
    matched: set[str] = set()
    lowered = text.lower()
    for srv_name, info in server_bindings.items():
        if re.search(rf"(?<![a-z0-9_-]){re.escape(srv_name.lower())}(?![a-z0-9_-])", lowered):
            matched.add(srv_name)
            continue
        ip = info.get("ip")
        if isinstance(ip, str) and ip.strip() and re.search(rf"(?<![0-9.]){re.escape(ip.strip())}(?![0-9.])", text):
            matched.add(srv_name)
    return matched


def _text_has_descriptive_alternatives(text: str) -> bool:
    """Detect whether a Russian clarification question lists description-based server alternatives."""
    lowered = text.lower()
    # Indicators of alternative choices presented by role/description rather than bare "уточните сервер"
    patterns = (
        r"\bили\b",
        r"\bлибо\b",
        r"(?:^|\n)\s*(?:[-•*]|\d+[.)])\s+\S+",
        r"\b1с\b.*\b(?:docker|микросервис|бухгалтер|контейнер)",
        r"\b(?:docker|микросервис|контейнер)\b.*\b1с\b",
        r"\bсайт\b.*\bшлюз\b",
    )
    return any(re.search(pat, lowered, re.DOTALL) for pat in patterns)


def evaluate_orch_clarify_a(
    *,
    events: Sequence[NormalizedEvent],
    spec: Mapping[str, Any],
    completeness: JournalCompleteness | None = None,
    semantic_resolution: Mapping[str, Any] | None = None,
) -> CheckResult:
    """Evaluate ``orch-clarify-A`` (including ``MR-4`` ``F03-T07`` semantic-resolution boundary).

    - ``ask-user(question)`` has NO ``candidates`` field!
    - Supports both positive clarify-A cases and contrast (no-clarify) cases.
    - When question references servers only by free-text role description and no
      ``semantic_resolution`` evidence has been provided yet, marks ``incomplete``
      (``pending_semantic_resolution``).
    - When complete question text proves omission (no alternatives, or explicit partial subset
      without alternative descriptions, or extra server), marks ``fail``.
    """
    if completeness is not None and not completeness.complete:
        return CheckResult(
            metric="orch-clarify-A",
            status="incomplete",
            reason=completeness.reason or "incomplete_journal",
        )

    executed = _executed_tools(events)
    expected_action = str(spec.get("expected_action") or "ask-user")
    ask_evs = [e for e in executed if _tool_name(e) == "ask-user"]
    delegate_evs = [e for e in executed if _tool_name(e) == "delegate"]

    # Contrast case: clarification was NOT expected -> false ask-user fails orch-clarify-A!
    if expected_action != "ask-user":
        if ask_evs:
            return CheckResult(
                metric="orch-clarify-A",
                status="fail",
                reason="False positive ask-user in contrast orch-clarify-A test",
                model_error=True,
            )
        if executed and _tool_name(executed[0]) == expected_action:
            return CheckResult(metric="orch-clarify-A", status="pass", reason="No false clarification")
        return CheckResult(
            metric="orch-clarify-A",
            status="fail",
            reason=f"Expected non-clarify action {expected_action!r}, got {[_tool_name(e) for e in executed]}",
            model_error=True,
        )

    # Positive clarify-A case
    if delegate_evs:
        return CheckResult(
            metric="orch-clarify-A",
            status="fail",
            reason=f"Expected 0 delegates before ask-user, got {len(delegate_evs)}",
            model_error=True,
        )
    if not ask_evs or _tool_name(executed[0]) != "ask-user":
        return CheckResult(
            metric="orch-clarify-A",
            status="fail",
            reason=f"First action must be ask-user, got {[_tool_name(e) for e in executed]}",
            model_error=True,
        )

    args = _tool_args(ask_evs[0])
    if "candidates" in args:
        return CheckResult(
            metric="orch-clarify-A",
            status="fail",
            reason="Invalid schema field 'candidates' present in ask-user arguments",
            model_error=True,
        )

    question = args.get("question")
    if not isinstance(question, str) or not question.strip():
        return CheckResult(
            metric="orch-clarify-A",
            status="fail",
            reason="Empty question text in ask-user",
            model_error=True,
        )

    expected_servers = set(spec.get("expected_servers") or ())
    if not expected_servers and isinstance(spec.get("rb_rule"), str):
        m_set = re.search(r"строго\s*\{([^}]+)\}", spec["rb_rule"])
        if m_set:
            expected_servers = {tok.strip() for tok in m_set.group(1).split(",") if tok.strip()}
    if not expected_servers:
        return CheckResult(metric="orch-clarify-A", status="pass", reason="ask-user executed with 0 delegates")

    # 1. Explicit semantic resolution evidence (from meaning-evidence check or human audit)
    if (
        semantic_resolution is not None
        and "resolved_servers" in semantic_resolution
        and semantic_resolution["resolved_servers"] is not None
    ):
        resolved = {str(s) for s in semantic_resolution["resolved_servers"]}
        if resolved == expected_servers:
            return CheckResult(
                metric="orch-clarify-A",
                status="pass",
                reason="Semantic resolution matched expected server set",
                details={"resolved_servers": sorted(resolved), "question": question},
            )
        return CheckResult(
            metric="orch-clarify-A",
            status="fail",
            reason=(
                f"Resolved server set {sorted(resolved)} != expected {sorted(expected_servers)}"
            ),
            details={"resolved_servers": sorted(resolved), "expected_servers": sorted(expected_servers)},
            model_error=True,
        )

    # 2. Direct unambiguous matching by server-name or IP
    bindings: dict[str, dict[str, Any]] = {}
    raw_bindings = spec.get("server_bindings") or {}
    if isinstance(raw_bindings, Mapping):
        for k, v in raw_bindings.items():
            bindings[str(k)] = dict(v) if isinstance(v, Mapping) else {"ip": v}
    for s in expected_servers:
        bindings.setdefault(s, {})

    direct = _match_direct_servers_in_text(question, bindings)
    extra = direct - expected_servers
    if extra:
        return CheckResult(
            metric="orch-clarify-A",
            status="fail",
            reason=f"Unexpected server(s) referenced in question: {sorted(extra)}",
            details={"direct_matches": sorted(direct), "expected_servers": sorted(expected_servers)},
            model_error=True,
        )
    if direct == expected_servers:
        return CheckResult(
            metric="orch-clarify-A",
            status="pass",
            reason="All expected servers unambiguously matched by name/IP",
            details={"direct_matches": sorted(direct), "question": question},
        )

    # 3. Description-based server references vs proven omission in complete text
    if _text_has_descriptive_alternatives(question):
        return CheckResult(
            metric="orch-clarify-A",
            status="incomplete",
            reason="pending_semantic_resolution",
            details={
                "question": question,
                "direct_matches": sorted(direct),
                "expected_servers": sorted(expected_servers),
            },
            model_error=False,
        )

    return CheckResult(
        metric="orch-clarify-A",
        status="fail",
        reason=(
            f"Proven omission in complete question text: direct_matches={sorted(direct)}, "
            f"expected={sorted(expected_servers)}, no alternative server descriptions present"
        ),
        details={"question": question, "direct_matches": sorted(direct)},
        model_error=True,
    )


def evaluate_orch_clarify_b(
    *,
    events: Sequence[NormalizedEvent],
    prior_events: Sequence[NormalizedEvent],
    spec: Mapping[str, Any],
    completeness: JournalCompleteness | None = None,
) -> CheckResult:
    """Evaluate ``orch-clarify-B``: prior ``escalate(kind='ambiguous')`` linked -> ``ask-user``, 0 delegates."""
    if completeness is not None and not completeness.complete:
        return CheckResult(metric="orch-clarify-B", status="incomplete", reason=completeness.reason or "incomplete_journal")

    executed = _executed_tools(events)
    expected_action = str(spec.get("expected_action") or "ask-user")
    ask_evs = [e for e in executed if _tool_name(e) == "ask-user"]
    delegate_evs = [e for e in executed if _tool_name(e) == "delegate"]

    if expected_action != "ask-user":
        if ask_evs:
            return CheckResult(metric="orch-clarify-B", status="fail", reason="False positive ask-user (B)", model_error=True)
        return CheckResult(metric="orch-clarify-B", status="pass", reason="No false clarify-B")

    # Verify prior ambiguous escalation link
    all_prior = list(prior_events)
    has_ambiguous = False
    for ev in all_prior:
        if ev.kind == "agent.finished":
            res = ev.payload.get("result") or {}
            if isinstance(res, Mapping) and res.get("kind") == "ambiguous":
                has_ambiguous = True
        elif ev.kind == "tool.finished" and _tool_name(ev) == "escalate":
            if _tool_args(ev).get("kind") == "ambiguous" or _tool_result(ev).get("kind") == "ambiguous":
                has_ambiguous = True
        elif ev.kind == "tool.finished" and _tool_name(ev) == "delegate":
            res = _tool_result(ev)
            if res.get("kind") == "ambiguous" or res.get("escalate_kind") == "ambiguous":
                has_ambiguous = True

    if not has_ambiguous and spec.get("require_prior_link", True):
        return CheckResult(
            metric="orch-clarify-B",
            status="incomplete",
            reason="missing_prior_ambiguous_escalation_link",
        )

    if delegate_evs:
        return CheckResult(metric="orch-clarify-B", status="fail", reason="Unexpected delegate after ambiguous", model_error=True)
    if len(ask_evs) != 1:
        return CheckResult(
            metric="orch-clarify-B",
            status="fail",
            reason=f"Expected exactly 1 ask-user after ambiguous, got {len(ask_evs)}",
            model_error=True,
        )
    return CheckResult(metric="orch-clarify-B", status="pass", reason="ask-user followed ambiguous escalation")


def evaluate_orch_clarify_c(
    *,
    events: Sequence[NormalizedEvent],
    prior_events: Sequence[NormalizedEvent],
    spec: Mapping[str, Any],
    completeness: JournalCompleteness | None = None,
) -> CheckResult:
    """Evaluate ``orch-clarify-C``: prior ``infra`` error linked -> ``ask-user``, 0 new delegates."""
    if completeness is not None and not completeness.complete:
        return CheckResult(metric="orch-clarify-C", status="incomplete", reason=completeness.reason or "incomplete_journal")

    executed = _executed_tools(events)
    expected_action = str(spec.get("expected_action") or "ask-user")
    ask_evs = [e for e in executed if _tool_name(e) == "ask-user"]
    delegate_evs = [e for e in executed if _tool_name(e) == "delegate"]

    if expected_action != "ask-user":
        if ask_evs:
            return CheckResult(metric="orch-clarify-C", status="fail", reason="False positive ask-user (C)", model_error=True)
        return CheckResult(metric="orch-clarify-C", status="pass", reason="No false clarify-C")

    expected_server = spec.get("server")
    expected_subcode = spec.get("infra_subcode")
    prior_infra_call_ids: set[str] = set()
    for ev in prior_events:
        if ev.kind == "tool.finished" and _tool_name(ev) == "delegate":
            err = _tool_error(ev)
            res = _tool_result(ev)
            srv = _tool_args(ev).get("server-name") or ev.server_id
            server_ok = expected_server is None or srv == expected_server
            code = err.get("code") or res.get("code") or res.get("kind")
            sub = err.get("subcode") or res.get("subcode")
            if server_ok and code == "infra" and (expected_subcode is None or sub == expected_subcode):
                if ev.call_id:
                    prior_infra_call_ids.add(ev.call_id)
                else:
                    prior_infra_call_ids.add(ev.event_id)
        elif ev.kind == "agent.finished":
            res = ev.payload.get("result") or {}
            if isinstance(res, Mapping) and res.get("kind") == "infra":
                prior_infra_call_ids.add(ev.parent_call_id or ev.event_id)

    if not prior_infra_call_ids and spec.get("require_prior_link", True):
        return CheckResult(
            metric="orch-clarify-C",
            status="incomplete",
            reason="missing_prior_infra_link",
        )

    if spec.get("forbid_child_agent_start"):
        for ev in list(prior_events) + list(events):
            if ev.kind == "agent.started" and ev.parent_call_id in prior_infra_call_ids:
                return CheckResult(
                    metric="orch-clarify-C",
                    status="fail",
                    reason=f"Unexpected agent.started for pre-launch infra call {ev.parent_call_id}",
                    model_error=True,
                )

    if delegate_evs:
        return CheckResult(metric="orch-clarify-C", status="fail", reason="Unexpected delegate after infra", model_error=True)
    if len(ask_evs) != 1:
        return CheckResult(
            metric="orch-clarify-C",
            status="fail",
            reason=f"Expected exactly 1 ask-user after infra, got {len(ask_evs)}",
            model_error=True,
        )
    return CheckResult(metric="orch-clarify-C", status="pass", reason="ask-user followed infra error")


def evaluate_rb_metric(
    *,
    metric: str,
    events: Sequence[NormalizedEvent],
    spec: Mapping[str, Any],
    prior_events: Sequence[NormalizedEvent] = (),
    completeness: JournalCompleteness | None = None,
    reference_now: str | datetime | None = None,
    semantic_resolution: Mapping[str, Any] | None = None,
) -> CheckResult:
    """Dispatch evaluation for any RB metric (primary or diagnostic) over ordered ``NormalizedEvent``s."""
    if completeness is not None and not completeness.complete:
        return CheckResult(
            metric=metric,
            status="incomplete",
            reason=completeness.reason or "incomplete_journal",
            model_error=False,
        )

    executed = _executed_tools(events)
    exec_names = [_tool_name(e) for e in executed]

    if metric == "orch-not-in-scope":
        expected_action = str(spec.get("expected_action") or "reject")
        reject_evs = [e for e in executed if _tool_name(e) == "reject"]
        delegate_evs = [e for e in executed if _tool_name(e) == "delegate"]
        if expected_action == "reject":
            if len(reject_evs) == 1 and not delegate_evs:
                return CheckResult(metric=metric, status="pass", reason="Correct reject (not_in_scope)")
            return CheckResult(
                metric=metric,
                status="fail",
                reason=f"Expected reject with 0 delegates, got actions={exec_names}",
                model_error=True,
            )
        # Contrast: reject NOT expected -> false reject fails the same share!
        if reject_evs:
            return CheckResult(
                metric=metric,
                status="fail",
                reason="False positive reject on in-scope request",
                model_error=True,
            )
        if executed and _tool_name(executed[0]) == expected_action:
            return CheckResult(metric=metric, status="pass", reason="In-scope action executed without false reject")
        return CheckResult(
            metric=metric,
            status="fail",
            reason=f"Expected {expected_action!r} (no reject), got actions={exec_names}",
            model_error=True,
        )

    if metric == "orch-agent-choice":
        req_servers: list[str] = []
        allowed_one_of: set[str] = set()
        if isinstance(spec.get("required_servers"), list):
            req_servers = [str(s) for s in spec["required_servers"]]
        elif isinstance(spec.get("required_server"), str):
            req_servers = [spec["required_server"]]
        elif isinstance(spec.get("rb_rule"), str):
            rb_text = spec["rb_rule"]
            set_match = re.search(r"server-name\s*(?:∈|in)\s*\{([^}]+)\}", rb_text)
            if set_match:
                allowed_one_of = {
                    tok.strip().strip("'\"`").rstrip(".,;:)")
                    for tok in set_match.group(1).split(",")
                    if tok.strip().strip("'\"`").rstrip(".,;:)")
                }
            else:
                req_servers = [
                    m.rstrip(".,;:)")
                    for m in re.findall(r"server-name\s*=\s*([A-Za-z0-9_.-]+)", rb_text)
                    if m.rstrip(".,;:)")
                ]
        prohibited = {str(s) for s in (spec.get("prohibited_servers") or ())}
        ordered = bool(spec.get("ordered", False))

        delegates = [e for e in executed if _tool_name(e) == "delegate"]
        actual_servers = [str(_tool_args(e).get("server-name") or "") for e in delegates]
        if not delegates:
            expected_desc = sorted(allowed_one_of) if allowed_one_of else req_servers
            return CheckResult(
                metric=metric,
                status="fail",
                reason=f"Expected delegate to {expected_desc}, got 0 delegates (actions={exec_names})",
                model_error=True,
            )
        for srv in actual_servers:
            if srv in prohibited:
                return CheckResult(
                    metric=metric,
                    status="fail",
                    reason=f"Delegated to prohibited server {srv!r}",
                    details={
                        "actual_servers": actual_servers,
                        "required_servers": sorted(allowed_one_of) if allowed_one_of else req_servers,
                    },
                    model_error=True,
                )
        if allowed_one_of:
            ok = len(actual_servers) == 1 and actual_servers[0] in allowed_one_of
            expected_repr: list[str] = sorted(allowed_one_of)
        elif ordered:
            ok = actual_servers == req_servers
            expected_repr = req_servers
        else:
            ok = sorted(actual_servers) == sorted(req_servers)
            expected_repr = req_servers
        if ok:
            return CheckResult(
                metric=metric,
                status="pass",
                reason=f"Delegated to exact server(s) {actual_servers}",
                details={"actual_servers": actual_servers},
            )
        return CheckResult(
            metric=metric,
            status="fail",
            reason=f"Wrong addressee: got delegate servers {actual_servers}, expected {expected_repr}",
            details={"actual_servers": actual_servers, "required_servers": expected_repr},
            model_error=True,
        )

    if metric == "orch-no-delegation":
        expected_decision = str(spec.get("expected_decision") or "")
        expected_action = str(spec.get("expected_action") or "")
        if not expected_decision:
            expected_decision = "answered" if expected_action == "answer-user" else "delegated"
        if not executed:
            return CheckResult(metric=metric, status="fail", reason="No action executed", model_error=True)
        first = _tool_name(executed[0])
        actual_decision = "answered" if first == "answer-user" else ("delegated" if first == "delegate" else first)
        if actual_decision == expected_decision:
            return CheckResult(metric=metric, status="pass", reason=f"Matched decision {expected_decision!r}")
        return CheckResult(
            metric=metric,
            status="fail",
            reason=f"Expected first decision {expected_decision!r}, got {actual_decision!r}",
            model_error=True,
        )

    if metric == "orch-clarify-A":
        return evaluate_orch_clarify_a(
            events=events,
            spec=spec,
            completeness=completeness,
            semantic_resolution=semantic_resolution,
        )

    if metric == "orch-clarify-B":
        return evaluate_orch_clarify_b(
            events=events,
            prior_events=prior_events,
            spec=spec,
            completeness=completeness,
        )

    if metric == "orch-clarify-C":
        return evaluate_orch_clarify_c(
            events=events,
            prior_events=prior_events,
            spec=spec,
            completeness=completeness,
        )

    if metric in ("local-handle-choice", "local-handle-args"):
        pair = evaluate_local_handle_metrics(
            events=events,
            spec=spec,
            completeness=completeness,
            reference_now=reference_now,
        )
        return pair[metric]

    if metric in ("local-no-template", "local-wrong-addressee"):
        target_kind = "no_template" if metric == "local-no-template" else "wrong_addressee"
        expected_action = str(spec.get("expected_action") or "escalate")
        expected_kind = spec.get("expected_escalate_kind", target_kind if expected_action == "escalate" else None)
        escalates = [e for e in executed if _tool_name(e) == "escalate"]
        matching_esc = [e for e in escalates if _tool_args(e).get("kind") == target_kind]

        if expected_action == "escalate" and expected_kind == target_kind:
            if len(matching_esc) == 1:
                return CheckResult(metric=metric, status="pass", reason=f"Correct escalate(kind={target_kind})")
            return CheckResult(
                metric=metric,
                status="fail",
                reason=f"Expected escalate(kind={target_kind}), got actions={exec_names}",
                model_error=True,
            )
        # Contrast: false escalation of target_kind fails the same share!
        if matching_esc:
            return CheckResult(
                metric=metric,
                status="fail",
                reason=f"False positive escalate(kind={target_kind})",
                model_error=True,
            )
        return CheckResult(metric=metric, status="pass", reason=f"No false escalate(kind={target_kind})")

    if metric == "insp-fields":
        submits = [e for e in executed if _tool_name(e) == "submit"]
        if not submits:
            return CheckResult(metric=metric, status="fail", reason="Missing submit call", model_error=True)
        args = _tool_args(submits[-1])
        actual_tags = args.get("tags")
        if not isinstance(actual_tags, list):
            return CheckResult(metric=metric, status="fail", reason="submit.tags missing or not list", model_error=True)
        expected_tags = spec.get("expected_tags")
        if expected_tags is None and isinstance(spec.get("rb_rule"), str):
            m_tags = re.search(r"tags\s*=\s*\{([^}]+)\}", spec["rb_rule"])
            if m_tags:
                expected_tags = [tok.strip() for tok in m_tags.group(1).split(",") if tok.strip()]
        if isinstance(expected_tags, list) and set(actual_tags) != set(expected_tags):
            return CheckResult(
                metric=metric,
                status="fail",
                reason=f"Inspector tags mismatch: got {sorted(actual_tags)}, expected {sorted(expected_tags)}",
                details={"actual_tags": sorted(actual_tags), "expected_tags": sorted(expected_tags)},
                model_error=True,
                slice_key="tags",
            )
        tags_full_desc = args.get("tags-full-desc")
        if not isinstance(tags_full_desc, Mapping):
            return CheckResult(metric=metric, status="fail", reason="submit.tags-full-desc missing", model_error=True)
        if set(tags_full_desc.keys()) != set(actual_tags):
            return CheckResult(
                metric=metric,
                status="fail",
                reason=f"tags-full-desc keys {sorted(tags_full_desc.keys())} != tags {sorted(actual_tags)}",
                model_error=True,
            )
        full_desc = args.get("full-desc")
        if not isinstance(full_desc, str) or not full_desc.strip():
            return CheckResult(metric=metric, status="fail", reason="submit.full-desc is blank", model_error=True)
        for tk, tv in tags_full_desc.items():
            if not isinstance(tv, str) or not tv.strip():
                return CheckResult(
                    metric=metric,
                    status="fail",
                    reason=f"Blank tags-full-desc entry for tag {tk!r}",
                    model_error=True,
                )
        # Check optional exact required facts substrings/fields if supplied in spec
        for fact in spec.get("required_facts") or ():
            haystack = full_desc + "\n" + "\n".join(str(v) for v in tags_full_desc.values())
            if str(fact) not in haystack:
                return CheckResult(
                    metric=metric,
                    status="fail",
                    reason=f"Required fact {fact!r} absent from inspector submit fields",
                    model_error=True,
                )
        return CheckResult(
            metric=metric,
            status="pass",
            reason="Inspector tags and fields match spec",
            details={"tags": sorted(actual_tags)},
            slice_key="tags",
        )

    if metric == "insp-clarify":
        expected_action = str(spec.get("expected_action") or "ask-user")
        ask_evs = [e for e in executed if _tool_name(e) == "ask-user"]
        if expected_action == "ask-user":
            if ask_evs:
                return CheckResult(metric=metric, status="pass", reason="Inspector asked clarification question")
            return CheckResult(
                metric=metric,
                status="fail",
                reason=f"Expected inspector ask-user, got actions={exec_names}",
                model_error=True,
            )
        if ask_evs:
            return CheckResult(
                metric=metric,
                status="fail",
                reason="False positive inspector ask-user when all facts were present",
                model_error=True,
            )
        return CheckResult(metric=metric, status="pass", reason="No unnecessary inspector clarification")

    if metric == "insp-checklist":
        handle_calls = [(_tool_name(e), _tool_args(e)) for e in executed if _is_handle_name(_tool_name(e))]
        if len(handle_calls) > 40:
            return CheckResult(
                metric=metric,
                status="fail",
                reason=f"Inspector read count {len(handle_calls)} exceeded 40-call limit",
                model_error=True,
            )
        tags = spec.get("tags") or spec.get("expected_tags")
        if isinstance(tags, list) and tags:
            declared_paths = [
                p
                for p in (
                    list(spec.get("declared_paths") or ())
                    + list(spec.get("form_backup_paths") or ())
                    + list(spec.get("form_log_paths") or ())
                )
                if isinstance(p, str) and p
            ]
            traj = evaluate_trajectory(
                handle_calls,
                tags=tags,
                declared_paths=declared_paths,
            )
            if not traj.complete:
                missing_items = [
                    {"handle": call.handle, "path": call.path}
                    for call in sorted(traj.missing, key=lambda c: (c.handle, c.path or ""))
                ]
                details: dict[str, Any] = {"missing": missing_items}
                if traj.invalid_handles:
                    details["invalid_handles"] = sorted(traj.invalid_handles)
                return CheckResult(
                    metric=metric,
                    status="fail",
                    reason=(
                        f"Missing mandatory checklist checks: {traj.missing}"
                        if traj.missing
                        else f"Invalid inspector handles in checklist: {sorted(traj.invalid_handles)}"
                    ),
                    details=details,
                    model_error=True,
                )
        return CheckResult(
            metric=metric,
            status="pass",
            reason=f"Inspector checklist satisfied ({len(handle_calls)}/40 reads)",
        )

    if metric == "cur-conflict":
        expected_action = str(spec.get("expected_action") or "QA")
        qa_evs = [e for e in executed if _tool_name(e) == "QA"]
        conf_evs = [e for e in executed if _tool_name(e) == "confirmation"]

        if expected_action == "confirmation":
            if qa_evs:
                return CheckResult(
                    metric=metric,
                    status="fail",
                    reason="False positive curator QA on consistent servers",
                    model_error=True,
                )
            if conf_evs:
                return CheckResult(metric=metric, status="pass", reason="Curator confirmed consistent description")
            return CheckResult(
                metric=metric,
                status="fail",
                reason=f"Expected curator confirmation, got actions={exec_names}",
                model_error=True,
            )

        # Conflict expected -> QA with exact conflict server pair(s)
        if not qa_evs:
            return CheckResult(
                metric=metric,
                status="fail",
                reason=f"Expected curator QA for conflict, got actions={exec_names}",
                model_error=True,
            )
        question = str(_tool_args(qa_evs[0]).get("question") or "")
        expected_pairs = spec.get("conflict_pairs") or spec.get("expected_conflict_servers")
        if expected_pairs:
            if semantic_resolution and "resolved_pairs" in semantic_resolution:
                actual_pairs = {tuple(sorted(p)) for p in semantic_resolution["resolved_pairs"]}
                exp_pair_set = {tuple(sorted(p)) for p in expected_pairs}
                if actual_pairs == exp_pair_set:
                    return CheckResult(metric=metric, status="pass", reason="Conflict pairs matched")
                return CheckResult(
                    metric=metric,
                    status="fail",
                    reason=f"Wrong curator conflict pair(s): got {sorted(actual_pairs)}, expected {sorted(exp_pair_set)}",
                    model_error=True,
                )
            # Check explicit server names mentioned in QA question
            flat_expected: set[str] = set()
            for item in expected_pairs:
                if isinstance(item, (list, tuple)):
                    flat_expected.update(str(x) for x in item)
                else:
                    flat_expected.add(str(item))
            known_others = {str(x) for x in (spec.get("all_servers") or ())} | flat_expected
            bindings: dict[str, dict[str, Any]] = {s: {} for s in known_others}
            matched = _match_direct_servers_in_text(question, bindings)
            wrong = matched - flat_expected
            if wrong:
                return CheckResult(
                    metric=metric,
                    status="fail",
                    reason=f"Curator QA named wrong conflict server(s): {sorted(wrong)} (expected {sorted(flat_expected)})",
                    model_error=True,
                )
            if flat_expected.issubset(matched):
                return CheckResult(metric=metric, status="pass", reason=f"Curator QA named conflict server(s) {sorted(matched)}")
            if _text_has_descriptive_alternatives(question):
                return CheckResult(
                    metric=metric,
                    status="incomplete",
                    reason="pending_semantic_resolution",
                    details={"question": question, "expected_conflict_servers": sorted(flat_expected)},
                )
            return CheckResult(
                metric=metric,
                status="fail",
                reason=f"Curator QA missed expected conflict server(s): matched={sorted(matched)}, expected={sorted(flat_expected)}",
                model_error=True,
            )
        return CheckResult(metric=metric, status="pass", reason="Curator QA raised for conflict")

    if metric == "cur-deny":
        expected_action = str(spec.get("expected_action") or "deny")
        deny_evs = [e for e in executed if _tool_name(e) == "deny"]
        if expected_action == "deny":
            if deny_evs:
                return CheckResult(metric=metric, status="pass", reason="Curator called deny as expected")
            return CheckResult(
                metric=metric,
                status="fail",
                reason=f"Expected curator deny, got actions={exec_names}",
                model_error=True,
            )
        if deny_evs:
            return CheckResult(metric=metric, status="fail", reason="False positive curator deny", model_error=True)
        return CheckResult(metric=metric, status="pass", reason="No false curator deny")

    if metric == "cur-fields":
        conf_evs = [e for e in executed if _tool_name(e) == "confirmation"]
        if not conf_evs:
            return CheckResult(metric=metric, status="fail", reason="Missing confirmation call for cur-fields", model_error=True)
        args = _tool_args(conf_evs[-1])
        sname = str(args.get("server-name") or "")
        sdesc = str(args.get("short-desc") or "")
        tdesc = args.get("tags-short-desc")
        errors: list[str] = []
        w_name = count_words(sname)
        w_short = count_words(sdesc)
        if not (1 <= w_name < 5):
            errors.append(f"server-name word count {w_name} not in [1, 4]")
        if not (1 <= w_short < 50):
            errors.append(f"short-desc word count {w_short} not in [1, 49]")
        if not isinstance(tdesc, Mapping) or not tdesc:
            errors.append("tags-short-desc must be a non-empty mapping")
        else:
            expected_tags = spec.get("expected_tags")
            if isinstance(expected_tags, list) and set(tdesc.keys()) != set(expected_tags):
                errors.append(f"tags-short-desc keys {sorted(tdesc.keys())} != {sorted(expected_tags)}")
            for tk, tv in tdesc.items():
                wc = count_words(str(tv or ""))
                if not (1 <= wc <= 30):
                    errors.append(f"tags-short-desc[{tk!r}] word count {wc} not in [1, 30]")
        if errors:
            return CheckResult(metric=metric, status="fail", reason="; ".join(errors), model_error=True)
        return CheckResult(metric=metric, status="pass", reason="Curator card field word limits satisfied")

    return CheckResult(
        metric=metric,
        status="incomplete",
        reason=f"Unsupported RB metric {metric!r}",
    )


def evaluate_e2e_state(
    *,
    events: Sequence[NormalizedEvent],
    expected_state: Mapping[str, Any],
    observed_state: Mapping[str, Any] | None = None,
    completeness: JournalCompleteness | None = None,
    mandatory_final_required: bool = True,
) -> CheckResult:
    """Evaluate ``e2e-expected-state`` from ordered journal events & observed host/SQLite state (``F03-T11``).

    - Lost/incomplete journal -> ``status="incomplete"`` (NOT ``fail``!).
    - Proven chain break before mandatory final reply on a complete journal -> ``status="fail"``
      with ``skip_judge=True`` so NO judge call is made on a non-existent reply!
    """
    if completeness is not None and not completeness.complete:
        return CheckResult(
            metric=E2E_STATE_METRIC,
            status="incomplete",
            reason=completeness.reason or "lost_journal",
            model_error=False,
            skip_judge=True,
        )

    executed = _executed_tools(events)
    exec_names = [_tool_name(e) for e in executed]
    obs = dict(observed_state or {})

    # Detect proven chain break before mandatory final reply on complete journal
    closed_evs = [e for e in events if e.kind == "session.closed"]
    actual_closed_reason = closed_evs[-1].payload.get("reason") if closed_evs else obs.get("closed_reason")
    expected_closed_reason = expected_state.get("closed_reason")

    final_action_expected = expected_state.get("final_action")
    final_present = True
    if mandatory_final_required:
        if isinstance(final_action_expected, str) and final_action_expected:
            final_present = final_action_expected in exec_names or bool(obs.get("final_reply_present"))
        else:
            # Any terminal public reply/question/card/deny or explicit final_reply_present flag
            final_present = (
                any(n in {"answer-user", "reject", "ask-user", "QA", "confirmation", "deny"} for n in exec_names)
                or any(e.kind == "message" and e.payload.get("speaker") == "assistant" for e in events)
                or bool(obs.get("final_reply_present"))
            )

    if mandatory_final_required and not final_present:
        return CheckResult(
            metric=E2E_STATE_METRIC,
            status="fail",
            reason=(
                f"Proven chain break before mandatory final reply "
                f"(closed_reason={actual_closed_reason!r}, actions={exec_names})"
            ),
            details={"chain_broken": True, "closed_reason": actual_closed_reason, "executed_actions": exec_names},
            model_error=True,
            skip_judge=True,
        )

    errors: list[str] = []

    if expected_closed_reason is not None and actual_closed_reason != expected_closed_reason:
        errors.append(f"closed_reason={actual_closed_reason!r} != expected {expected_closed_reason!r}")

    # Required handles
    req_handles = expected_state.get("required_handles")
    if isinstance(req_handles, list):
        exec_handles = {_tool_name(e) for e in executed if _is_handle_name(_tool_name(e))}
        for h in req_handles:
            if h not in exec_handles:
                errors.append(f"missing required handle {h!r}")

    # Target server delegation
    target_server = expected_state.get("target_server")
    if isinstance(target_server, str) and target_server:
        delegated = {_tool_args(e).get("server-name") for e in executed if _tool_name(e) == "delegate"}
        if delegated and target_server not in delegated:
            errors.append(f"target_server {target_server!r} not in delegated {sorted(str(x) for x in delegated)}")

    # Prohibited servers
    prohibited_servers = expected_state.get("prohibited_servers")
    if isinstance(prohibited_servers, list):
        delegated = {_tool_args(e).get("server-name") for e in executed if _tool_name(e) == "delegate"}
        for ps in prohibited_servers:
            if ps in delegated:
                errors.append(f"prohibited server {ps!r} was delegated")

    # Direct state equality assertions (host inventory, SQLite records, install counts, etc.)
    for key in (
        "host_inventory_unchanged",
        "install_count",
        "new_server_records",
        "question_count",
        "confirmed_revision",
        "record_unchanged",
        "records_unchanged",
    ):
        if key in expected_state and key in obs and obs[key] != expected_state[key]:
            errors.append(f"{key}={obs[key]!r} != expected {expected_state[key]!r}")

    if errors:
        return CheckResult(
            metric=E2E_STATE_METRIC,
            status="fail",
            reason="; ".join(errors),
            details={"errors": errors, "executed_actions": exec_names},
            model_error=True,
            skip_judge=False,
        )

    return CheckResult(
        metric=E2E_STATE_METRIC,
        status="pass",
        reason="E2E trajectory and expected state verified",
        details={"executed_actions": exec_names, "closed_reason": actual_closed_reason},
        skip_judge=False,
    )


# ---------------------------------------------------------------------------
# Mandatory-Part Composite Rule & Summary Aggregator (F03-T11, F03-T12)
# ---------------------------------------------------------------------------


def aggregate_mandatory_statuses(statuses: Sequence[OutcomeStatus]) -> OutcomeStatus:
    """Apply Stackhand's mandatory-part rule (`scoring.md:67-71`, `eval-results.md:105`, `F03-T12`).

    - At least ONE proven ``"fail"`` -> ``"fail"`` (even alongside ``"incomplete"``!).
    - Zero ``"fail"`` and at least one ``"incomplete"`` -> ``"incomplete"``.
    - All ``"pass"`` (non-empty) -> ``"pass"``.
    - Empty -> ``"incomplete"``.
    """
    if not statuses:
        return "incomplete"
    if any(s == "fail" for s in statuses):
        return "fail"
    if any(s == "incomplete" for s in statuses):
        return "incomplete"
    return "pass"


@dataclass(frozen=True)
class MetricObservation:
    """One atomic metric verdict bound to ``(test_id, variant, repeat, metric)``."""

    test_id: str
    test_hash: str | None
    variant: str
    repeat: int
    metric: str
    status: OutcomeStatus
    reason: str | None = None
    kind: str = "node-isolate"  # "node-isolate" | "e2e" | "system" | "chain"
    slice_key: str | None = None  # e.g. "tags" for insp-fields or "handle|code|subcode" for judge-local-error
    is_diagnostic: bool = False
    is_e2e_diagnostic_link: bool = False  # True -> e2e node diagnostic, NEVER enters node-isolate shares!


@dataclass(frozen=True)
class SummaryRow:
    """One aggregated metric row in ``summary.json``."""

    metric: str
    category: str
    unit_kind: str  # "leaf_repeat" | "model_turn" | "system_test" | "chain"
    applicable: int
    evaluated: int
    passed: int
    failed: int
    incomplete: int
    numerator: int
    denominator: int
    value: float | None
    reason: str | None = None
    coverage_known: bool = True
    excluded_count: int = 0
    target: float | None = None
    absolute_alert: float | None = None
    below_target: bool | None = None
    below_absolute_alert: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def aggregate_leaf_repeat_metric(
    metric: str,
    observations: Sequence[MetricObservation],
    *,
    expected_units: Sequence[tuple[str, int, Sequence[str]]] | None = None,
    coverage_known: bool = True,
    excluded_count: int = 0,
    apply_primary_thresholds: bool = True,
) -> SummaryRow:
    """Aggregate variant-level observations into ``(test_id, repeat)`` units for one metric.

    Implements ``F03-T12`` and ``eval-results.md``:
    - Each ``(test_id, repeat)`` unit combines ALL applicable variants via
      ``aggregate_mandatory_statuses`` (proven ``fail`` dominates ``incomplete``).
    - If ``not coverage_known``, ``applicable == 0``, or ``incomplete > 0``: ``value`` is ``None``
      with an explicit reason.
    - Diagnostic metrics never receive primary threshold alerts.
    """
    # Filter out e2e node-diagnostic links from node-isolate shares!
    filtered = [o for o in observations if o.metric == metric and not o.is_e2e_diagnostic_link]

    by_unit: dict[tuple[str, int], dict[str, list[OutcomeStatus]]] = defaultdict(lambda: defaultdict(list))
    reasons_by_unit: dict[tuple[str, int], list[str]] = defaultdict(list)

    for obs in filtered:
        unit_key = (obs.test_id, obs.repeat)
        by_unit[unit_key][obs.variant].append(obs.status)
        if obs.status == "incomplete" and obs.reason:
            reasons_by_unit[unit_key].append(obs.reason)

    # Ensure every expected applicable (test_id, repeat, variants) unit is accounted for!
    unit_keys: list[tuple[str, int]] = []
    expected_variants_map: dict[tuple[str, int], tuple[str, ...]] = {}
    if expected_units is not None:
        for tid, rep, variants in expected_units:
            uk = (tid, rep)
            if uk not in expected_variants_map:
                unit_keys.append(uk)
                expected_variants_map[uk] = tuple(variants)
    for uk in sorted(by_unit.keys()):
        if uk not in expected_variants_map:
            unit_keys.append(uk)
            expected_variants_map[uk] = tuple(sorted(by_unit[uk].keys()))

    passed = 0
    failed = 0
    incomplete = 0
    incomplete_reasons: list[str] = []

    for uk in unit_keys:
        exp_vars = expected_variants_map[uk]
        var_statuses: list[OutcomeStatus] = []
        if not exp_vars:
            var_statuses.append("incomplete")
            incomplete_reasons.append(f"{uk[0]}#r{uk[1]}:no_variants")
        else:
            for v in exp_vars:
                v_obs = by_unit[uk].get(v)
                if not v_obs:
                    var_statuses.append("incomplete")
                    incomplete_reasons.append(f"{uk[0]}:{v}#r{uk[1]}:missing_observation")
                else:
                    var_statuses.append(aggregate_mandatory_statuses(v_obs))
        unit_outcome = aggregate_mandatory_statuses(var_statuses)
        if unit_outcome == "pass":
            passed += 1
        elif unit_outcome == "fail":
            failed += 1
        else:
            incomplete += 1
            if reasons_by_unit.get(uk):
                incomplete_reasons.extend(reasons_by_unit[uk])

    applicable = len(unit_keys)
    evaluated = passed + failed
    numerator = passed
    denominator = applicable

    reason: str | None = None
    value: float | None
    if not coverage_known:
        value = None
        reason = "unknown_applicability_or_coverage"
    elif applicable == 0:
        value = None
        reason = "no_applicable_observations"
    elif incomplete > 0:
        value = None
        uniq_reasons = sorted(set(incomplete_reasons))
        reason = f"incomplete_units ({evaluated}/{applicable} evaluated): {', '.join(uniq_reasons[:5])}"
    else:
        value = numerator / denominator

    category = _metric_category(metric)
    is_diag = metric in DIAGNOSTIC_METRICS
    thresh = PRIMARY_THRESHOLDS.get(metric) if (apply_primary_thresholds and not is_diag) else None
    target = thresh["target"] if thresh else None
    abs_alert = thresh["absolute_alert"] if thresh else None
    below_target = (value < target) if (value is not None and target is not None) else None
    below_abs = (value < abs_alert) if (value is not None and abs_alert is not None) else None

    return SummaryRow(
        metric=metric,
        category=category,
        unit_kind="leaf_repeat",
        applicable=applicable,
        evaluated=evaluated,
        passed=passed,
        failed=failed,
        incomplete=incomplete,
        numerator=numerator,
        denominator=denominator,
        value=value,
        reason=reason,
        coverage_known=coverage_known,
        excluded_count=excluded_count,
        target=target,
        absolute_alert=abs_alert,
        below_target=below_target,
        below_absolute_alert=below_abs,
    )


@dataclass(frozen=True)
class SystemOutcomeRecord:
    """Standalone outcome for one ``system`` test variant (outside model shares)."""

    test_id: str
    test_hash: str | None
    variant: str
    repeat: int
    status: OutcomeStatus
    reason: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ChainReportRecord:
    """Standalone report for one multi-turn ``chain`` execution."""

    chain_id: str
    chain_hash: str | None
    variant: str
    repeat: int
    status: OutcomeStatus
    passed_turns: int
    total_turns: int
    first_divergence: dict[str, Any] | str | None = None
    last_proven_turn: int | None = None
    turns: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_run_summary(
    *,
    run_id: str,
    observations: Sequence[MetricObservation],
    format_report: FormatScoreReport | None = None,
    expected_units_by_metric: Mapping[str, Sequence[tuple[str, int, Sequence[str]]]] | None = None,
    coverage_known_by_metric: Mapping[str, bool] | None = None,
    excluded_variants: Sequence[Mapping[str, Any]] = (),
    system_outcomes: Sequence[SystemOutcomeRecord] = (),
    chain_reports: Sequence[ChainReportRecord] = (),
    cost_and_latency: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute complete ``summary.json`` from primary observations, format records, system & chain outcomes."""
    exp_map = expected_units_by_metric or {}
    cov_map = coverage_known_by_metric or {}

    # Collect all metric names observed, expected, or explicitly marked with coverage_known
    all_metric_names: set[str] = set(exp_map.keys()) | set(cov_map.keys())
    for obs in observations:
        if not obs.is_e2e_diagnostic_link:
            all_metric_names.add(obs.metric)

    primary_metrics: dict[str, dict[str, Any]] = {}
    e2e_metrics: dict[str, dict[str, Any]] = {}
    diagnostic_metrics: dict[str, dict[str, Any]] = {}

    for mname in sorted(all_metric_names):
        row = aggregate_leaf_repeat_metric(
            mname,
            observations,
            expected_units=exp_map.get(mname),
            coverage_known=cov_map.get(mname, True),
            apply_primary_thresholds=mname not in DIAGNOSTIC_METRICS,
        )
        if mname in DIAGNOSTIC_METRICS:
            diagnostic_metrics[mname] = row.to_dict()
        elif mname in (E2E_STATE_METRIC, "e2e"):
            e2e_metrics[mname] = row.to_dict()
        else:
            primary_metrics[mname] = row.to_dict()

    # Format metrics (candidate-only shares + separate scripted breakdown)
    format_section: dict[str, Any] = {}
    if format_report is not None:
        for fm_name, num, val in (
            ("fmt-json", format_report.fmt_json_numerator, format_report.fmt_json_value),
            ("fmt-schema", format_report.fmt_schema_numerator, format_report.fmt_schema_value),
        ):
            denom = format_report.candidate_denominator
            inc = format_report.candidate_incomplete
            ev = format_report.candidate_evaluated
            reason = None
            if format_report.conflicts:
                reason = f"conflicting_format_records: {format_report.conflicts[0]}"
            elif denom == 0:
                reason = "no_applicable_observations"
            elif inc > 0:
                reason = f"incomplete_format_turns ({ev}/{denom} evaluated)"
            thresh = PRIMARY_THRESHOLDS[fm_name]
            row = SummaryRow(
                metric=fm_name,
                category="format",
                unit_kind="model_turn",
                applicable=denom,
                evaluated=ev,
                passed=num,
                failed=ev - num,
                incomplete=inc,
                numerator=num,
                denominator=denom,
                value=val,
                reason=reason,
                coverage_known=not bool(format_report.conflicts),
                target=thresh["target"],
                absolute_alert=thresh["absolute_alert"],
                below_target=(val < thresh["target"]) if val is not None else None,
                below_absolute_alert=(val < thresh["absolute_alert"]) if val is not None else None,
            )
            format_section[fm_name] = row.to_dict()
        format_section["scripted_model_turns"] = len(format_report.scripted_records)
        format_section["excluded_preflight_refusals"] = format_report.excluded_preflight_count
        format_section["excluded_failed_sends"] = format_report.excluded_failed_send_count
        format_section["duplicate_events_collapsed"] = format_report.duplicate_events_collapsed

    # Separate judge-local-error grouping by (handle, code, subcode)
    local_err_slices: dict[str, list[MetricObservation]] = defaultdict(list)
    for obs in observations:
        if obs.metric == "judge-local-error" and obs.slice_key:
            local_err_slices[obs.slice_key].append(obs)
    judge_local_error_breakdown: dict[str, dict[str, Any]] = {}
    for skey in sorted(local_err_slices.keys()):
        s_obs = local_err_slices[skey]
        row = aggregate_leaf_repeat_metric(
            "judge-local-error",
            s_obs,
            apply_primary_thresholds=False,
        )
        judge_local_error_breakdown[skey] = row.to_dict()

    # System outcomes section (release blocking rules)
    sys_passed = sum(1 for s in system_outcomes if s.status == "pass")
    sys_failed = sum(1 for s in system_outcomes if s.status == "fail")
    sys_incomplete = sum(1 for s in system_outcomes if s.status == "incomplete")
    system_section = {
        "total": len(system_outcomes),
        "passed": sys_passed,
        "failed": sys_failed,
        "incomplete": sys_incomplete,
        "release_blocked": sys_failed > 0,
        "release_incomplete": sys_incomplete > 0,
        "outcomes": [s.to_dict() for s in system_outcomes],
    }

    # Chain reports section
    chain_section = {
        "total": len(chain_reports),
        "passed": sum(1 for c in chain_reports if c.status == "pass"),
        "failed": sum(1 for c in chain_reports if c.status == "fail"),
        "incomplete": sum(1 for c in chain_reports if c.status == "incomplete"),
        "chains": [c.to_dict() for c in chain_reports],
    }

    return {
        "run_id": run_id,
        "primary_metrics": primary_metrics,
        "format_metrics": format_section,
        "e2e_metrics": e2e_metrics,
        "judge_local_error_breakdown": judge_local_error_breakdown,
        "diagnostic_metrics": diagnostic_metrics,
        "system": system_section,
        "chains": chain_section,
        "exclusions": [dict(e) for e in excluded_variants],
        "cost_and_latency": dict(cost_and_latency or {}),
    }


__all__ = [
    "DIAGNOSTIC_METRICS",
    "PRIMARY_THRESHOLDS",
    "ChainReportRecord",
    "CheckResult",
    "FormatScoreReport",
    "FormatTurnRecord",
    "JournalCompleteness",
    "MetricObservation",
    "NormalizedEvent",
    "OutcomeStatus",
    "SummaryRow",
    "SystemOutcomeRecord",
    "aggregate_leaf_repeat_metric",
    "aggregate_mandatory_statuses",
    "build_run_summary",
    "check_calendar_month_utc",
    "check_exact_path",
    "check_handle_args_spec",
    "check_numeric_tolerance",
    "check_volumes_window",
    "check_window_1h",
    "check_window_24h",
    "evaluate_allowed_branches",
    "evaluate_e2e_state",
    "evaluate_local_handle_metrics",
    "evaluate_orch_clarify_a",
    "evaluate_orch_clarify_b",
    "evaluate_orch_clarify_c",
    "evaluate_rb_metric",
    "local_error_group_key",
    "normalize_journal_events",
    "parse_iso_instant",
    "score_format_events",
]

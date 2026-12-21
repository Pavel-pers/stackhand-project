"""O-01..O-07 shared observability contracts, IDs, enums, and value objects (client-safe).

This module uses the Python standard library exclusively so importing it in ``env="client"``
never pulls ``openinference``, ``phoenix``, or OpenTelemetry exporters into ``sys.modules``.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4

OBSERVABILITY_SCHEMA_VERSION: int = 2
DEFAULT_PHOENIX_PROJECT: str = "default"

# ---------------------------------------------------------------------------
# Canonical Enums & Frozenset Constants (OD-002)
# ---------------------------------------------------------------------------

TraceMode = Literal["otel_eval", "local_client", "eval_untraced"]
TRACE_MODES: frozenset[str] = frozenset({"otel_eval", "local_client", "eval_untraced"})

ClockSource = Literal["wall_utc", "explicit_utc", "scenario_clock", "legacy_unknown"]
CLOCK_SOURCES: frozenset[str] = frozenset({"wall_utc", "explicit_utc", "scenario_clock", "legacy_unknown"})

DurationReason = Literal[
    "boundary_lost",
    "wait_boundary_lost",
    "process_changed",
    "unterminated",
    "not_applicable",
    "not_measured",
]
DURATION_REASONS: frozenset[str] = frozenset(
    {
        "boundary_lost",
        "wait_boundary_lost",
        "process_changed",
        "unterminated",
        "not_applicable",
        "not_measured",
    }
)

CorrelationStatus = Literal["correlated", "legacy_uncorrelated", "unbound", "incomplete"]
CORRELATION_STATUSES: frozenset[str] = frozenset(
    {"correlated", "legacy_uncorrelated", "unbound", "incomplete"}
)

RequestKind = Literal[
    "work_prompt",
    "add_session",
    "preflight",
    "delete",
    "eval_node_isolate",
    "eval_system",
    "replay",
]
REQUEST_KINDS: frozenset[str] = frozenset(
    {
        "work_prompt",
        "add_session",
        "preflight",
        "delete",
        "eval_node_isolate",
        "eval_system",
        "replay",
    }
)

NormalizedRole = Literal["orchestrator", "local", "inspector", "curator"]
NORMALIZED_ROLES: frozenset[str] = frozenset({"orchestrator", "local", "inspector", "curator"})

ToolClass = Literal["role_action", "delegate", "handle_a", "handle_b", "handle_insp"]
TOOL_CLASSES: frozenset[str] = frozenset({"role_action", "delegate", "handle_a", "handle_b", "handle_insp"})

AgentOutcomeKind = Literal["answer", "escalate", "closed"]
AGENT_OUTCOME_KINDS: frozenset[str] = frozenset({"answer", "escalate", "closed"})

SshAttemptOutcome = Literal[
    "ok",
    "auth_rejected",
    "host_key_rejected",
    "timeout",
    "unreachable",
    "key_parse_error",
    "cancelled",
]
SSH_ATTEMPT_OUTCOMES: frozenset[str] = frozenset(
    {
        "ok",
        "auth_rejected",
        "host_key_rejected",
        "timeout",
        "unreachable",
        "key_parse_error",
        "cancelled",
    }
)

TtftMissingReason = Literal[
    # Canonical Group O (OD-002 / stackhand.observability.ttft) codes
    "attempt_id_missing",
    "attempt_id_mismatch",
    "clock_missing",
    "clock_incompatible",
    "measurer_missing",
    "measurer_unrecognized",
    "start_mark_missing",
    "first_token_mark_missing",
    "both_marks_missing",
    "invalid_timestamp_format",
    "non_monotonic_order",
    "not_supported_fixture",
    "transport_error_no_response",
    # Closed Group I (stackhand.inference.types / turn / scripted) codes
    "missing_headers",
    "missing_attempt_id",
    "missing_clock",
    "incompatible_clock",
    "missing_measurer",
    "unrecognized_measurer",
    "missing_start_mark",
    "malformed_start_mark",
    "missing_first_token_mark",
    "malformed_first_token_mark",
    "attempt_cancelled",
    "fixture_or_no_http",
    "scripted_attempt",
    "attempt_failed_network",
    "attempt_failed_timeout",
    "attempt_failed_http",
    "attempt_failed_protocol",
]
TTFT_MISSING_REASONS: frozenset[str] = frozenset(
    {
        # Canonical Group O (OD-002 / stackhand.observability.ttft) codes
        "attempt_id_missing",
        "attempt_id_mismatch",
        "clock_missing",
        "clock_incompatible",
        "measurer_missing",
        "measurer_unrecognized",
        "start_mark_missing",
        "first_token_mark_missing",
        "both_marks_missing",
        "invalid_timestamp_format",
        "non_monotonic_order",
        "not_supported_fixture",
        "transport_error_no_response",
        # Closed Group I (stackhand.inference.types / turn / scripted) codes
        "missing_headers",
        "missing_attempt_id",
        "missing_clock",
        "incompatible_clock",
        "missing_measurer",
        "unrecognized_measurer",
        "missing_start_mark",
        "malformed_start_mark",
        "missing_first_token_mark",
        "malformed_first_token_mark",
        "attempt_cancelled",
        "fixture_or_no_http",
        "scripted_attempt",
        "attempt_failed_network",
        "attempt_failed_timeout",
        "attempt_failed_http",
        "attempt_failed_protocol",
    }
)

# ---------------------------------------------------------------------------
# TTFT HTTP Header & Canonical Measurement Constants (02.6 / 02e)
# ---------------------------------------------------------------------------

TTFT_HEADER_ATTEMPT_ID: str = "X-Stackhand-Attempt-Id"
TTFT_HEADER_START_MONOTONIC_NS: str = "X-Stackhand-Ttft-Start-Monotonic-Ns"
TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS: str = "X-Stackhand-Ttft-First-Token-Monotonic-Ns"
TTFT_HEADER_CLOCK: str = "X-Stackhand-Ttft-Clock"
TTFT_HEADER_MEASURER: str = "X-Stackhand-Ttft-Measurer"
TTFT_CANONICAL_CLOCK: str = "linux_clock_monotonic"
TTFT_CANONICAL_MEASURER: str = "ollama_0.40.21_llamacpp_b12973_v1"
TTFT_CANONICAL_MEASURER_PREFIX: str = "ollama_"

# ---------------------------------------------------------------------------
# Validation Helpers & ID Factories
# ---------------------------------------------------------------------------

_OTEL_TRACE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_OTEL_SPAN_ID_RE = re.compile(r"^[0-9a-f]{16}$")
_LOCAL_TRACE_ID_RE = re.compile(r"^local-([0-9a-f]{32})$")
_SAFE_TECH_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_EMBEDDED_IPV4_RE = re.compile(
    r"(?<![0-9.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![0-9.])"
)
_ZERO_TRACE_HEX = "0" * 32
_ZERO_SPAN_HEX = "0" * 16


def normalize_role_name(role: str) -> NormalizedRole:
    """Normalize Stackhand role names to the canonical 4-role vocabulary."""
    if not isinstance(role, str):
        raise TypeError(f"Role must be a string, got {type(role).__name__}.")
    if role == "local_agent" or role == "local":
        return "local"
    if role == "orchestrator":
        return "orchestrator"
    if role == "inspector":
        return "inspector"
    if role == "curator":
        return "curator"
    raise ValueError(f"Unsupported role {role!r}; expected one of {sorted(NORMALIZED_ROLES)}.")


def make_local_trace_id() -> str:
    """Generate a non-OTel local correlation trace ID (``local-<32 lowercase hex>``)."""
    return f"local-{uuid4().hex}"


def is_otel_trace_id(val: str) -> bool:
    """Return True iff ``val`` is a valid non-zero 32-char lowercase hex W3C/OTel trace ID."""
    return isinstance(val, str) and bool(_OTEL_TRACE_ID_RE.fullmatch(val)) and val != _ZERO_TRACE_HEX


def is_otel_span_id(val: str) -> bool:
    """Return True iff ``val`` is a valid non-zero 16-char lowercase hex W3C/OTel span ID."""
    return isinstance(val, str) and bool(_OTEL_SPAN_ID_RE.fullmatch(val)) and val != _ZERO_SPAN_HEX


def is_local_trace_id(val: str) -> bool:
    """Return True iff ``val`` is a valid ``local-<32hex>`` non-zero local correlation ID."""
    if not isinstance(val, str):
        return False
    m = _LOCAL_TRACE_ID_RE.fullmatch(val)
    return m is not None and m.group(1) != _ZERO_TRACE_HEX


def is_valid_trace_id(val: str, mode: TraceMode | None = None) -> bool:
    """Validate ``val`` against ``mode`` (or accept either OTel or local format when ``mode=None``)."""
    if not isinstance(val, str):
        return False
    if mode is None:
        return is_otel_trace_id(val) or is_local_trace_id(val)
    if mode == "otel_eval":
        return is_otel_trace_id(val)
    if mode in ("local_client", "eval_untraced"):
        return is_local_trace_id(val)
    return False


def _looks_like_ip_literal(val: str) -> bool:
    if _EMBEDDED_IPV4_RE.search(val):
        return True
    try:
        ipaddress.ip_address(val)
        return True
    except ValueError:
        return False


def is_safe_technical_id(val: str) -> bool:
    """Return True iff ``val`` is a bounded ASCII technical ID free of IP literals and whitespace."""
    if not isinstance(val, str) or not _SAFE_TECH_ID_RE.fullmatch(val):
        return False
    if _looks_like_ip_literal(val):
        return False
    lowered = val.lower()
    return not any(
        marker in lowered
        for marker in ("private_key", "private-key", "ssh_key", "ssh-key", "api_key", "api-key", "bearer")
    )


# ---------------------------------------------------------------------------
# Immutable Correlation & Verification Value Objects
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TelemetryParentContext:
    """Explicit parent correlation context passed across async & LangGraph boundaries."""

    request_id: str
    trace_id: str
    trace_mode: TraceMode
    root_span_id: str | None = None
    parent_span_id: str | None = None
    parent_span: Any | None = None

    def __post_init__(self) -> None:
        if not is_safe_technical_id(self.request_id):
            raise ValueError("TelemetryParentContext.request_id must be a safe technical ID.")
        if self.trace_mode not in TRACE_MODES:
            raise ValueError(f"Unsupported trace_mode {self.trace_mode!r}.")
        if not is_valid_trace_id(self.trace_id, self.trace_mode):
            raise ValueError(f"trace_id does not match trace_mode {self.trace_mode!r}.")
        if self.trace_mode != "otel_eval":
            if (
                self.root_span_id is not None
                or self.parent_span_id is not None
                or self.parent_span is not None
            ):
                raise ValueError(
                    f"Span identifiers and handles are forbidden for trace_mode={self.trace_mode!r}."
                )
        else:
            if self.root_span_id is not None and not is_otel_span_id(self.root_span_id):
                raise ValueError("root_span_id must be a valid 16-hex non-zero OTel span ID.")
            if self.parent_span_id is not None and not is_otel_span_id(self.parent_span_id):
                raise ValueError("parent_span_id must be a valid 16-hex non-zero OTel span ID.")


@dataclass(frozen=True)
class SshAttemptRecord:
    """Single SSH connect attempt observation (safe technical fields only; zero IPs/keys)."""

    attempt_no: int
    duration_ns: int
    outcome: SshAttemptOutcome
    terminates_retry: bool = False
    error_code: str | None = None

    def __post_init__(self) -> None:
        if type(self.attempt_no) is not int or self.attempt_no < 1:
            raise ValueError("SshAttemptRecord.attempt_no must be an int >= 1.")
        if type(self.duration_ns) is not int or self.duration_ns < 0:
            raise ValueError("SshAttemptRecord.duration_ns must be an int >= 0.")
        if self.outcome not in SSH_ATTEMPT_OUTCOMES:
            raise ValueError(f"Unsupported SshAttemptRecord.outcome {self.outcome!r}.")
        if type(self.terminates_retry) is not bool:
            raise TypeError("SshAttemptRecord.terminates_retry must be a bool.")
        if self.error_code is not None and not is_safe_technical_id(self.error_code):
            raise ValueError("SshAttemptRecord.error_code must be a safe technical code or None.")


@dataclass(frozen=True)
class ReplaySentinelCredentials:
    """In-memory non-secret sentinel proving offline replay never accesses real SSH credentials."""

    is_replay_sentinel: Literal[True] = True
    label: str = "replay_in_memory_only"

    def __post_init__(self) -> None:
        if self.is_replay_sentinel is not True:
            raise ValueError("ReplaySentinelCredentials.is_replay_sentinel must be strictly True.")
        if not is_safe_technical_id(self.label):
            raise ValueError("ReplaySentinelCredentials.label must be a safe technical label.")

    def __repr__(self) -> str:
        return f"<ReplaySentinelCredentials({self.label})>"

    def __str__(self) -> str:
        return f"<ReplaySentinelCredentials({self.label})>"


def is_replay_sentinel_credentials(obj: Any) -> bool:
    """Return True iff ``obj`` is a genuine ``ReplaySentinelCredentials`` sentinel."""
    return isinstance(obj, ReplaySentinelCredentials) and obj.is_replay_sentinel is True


@dataclass(frozen=True)
class SpanTriple:
    """Canonical ``(trace_id, span_id, parent_span_id)`` identity for cross-backend tree parity."""

    trace_id: str
    span_id: str
    parent_span_id: str | None


@dataclass(frozen=True)
class TraceGap:
    """Structured missing-evidence or correlation gap discovered during trace reconstruction."""

    code: str
    detail_code: str | None = None
    event_id: str | None = None
    span_id: str | None = None
    seq: int | None = None


@dataclass(frozen=True)
class SpanTreeVerificationResult:
    """Exact graph-parity verdict comparing expected SQLite spans against observed Phoenix spans."""

    trace_id: str
    ok: bool
    complete: bool
    incomplete_reason: str | None
    expected_count: int
    observed_count: int
    root_span_ids: tuple[str, ...]
    missing_span_ids: tuple[str, ...]
    extra_span_ids: tuple[str, ...]
    parent_mismatches: tuple[tuple[str, str | None, str | None], ...]
    duplicate_span_ids: tuple[str, ...]
    cycle_span_ids: tuple[str, ...]
    unreachable_span_ids: tuple[str, ...]
    truncated_fetch: bool = False
    fetch_mode: str | None = None


@dataclass(frozen=True)
class TraceLookupReport:
    """Consolidated lookup report combining SQLite, JSON logs, fallback logs, and Phoenix checks."""

    trace_id: str
    trace_mode: TraceMode | None
    env: Literal["client", "eval"] | None
    correlation_status: CorrelationStatus
    complete: bool
    incomplete: bool
    request_id: str | None = None
    scope_kind: Literal["session", "operation", "process"] | None = None
    scope_id: str | None = None
    sqlite_event_ids: tuple[str, ...] = ()
    json_log_event_ids: tuple[str, ...] = ()
    fallback_log_count: int = 0
    phoenix_verification: SpanTreeVerificationResult | None = None
    gaps: tuple[TraceGap, ...] = ()
    incomplete_reasons: tuple[str, ...] = ()


__all__ = [
    "AGENT_OUTCOME_KINDS",
    "CLOCK_SOURCES",
    "CORRELATION_STATUSES",
    "DEFAULT_PHOENIX_PROJECT",
    "DURATION_REASONS",
    "NORMALIZED_ROLES",
    "OBSERVABILITY_SCHEMA_VERSION",
    "REQUEST_KINDS",
    "SSH_ATTEMPT_OUTCOMES",
    "TOOL_CLASSES",
    "TRACE_MODES",
    "TTFT_CANONICAL_CLOCK",
    "TTFT_CANONICAL_MEASURER",
    "TTFT_CANONICAL_MEASURER_PREFIX",
    "TTFT_HEADER_ATTEMPT_ID",
    "TTFT_HEADER_CLOCK",
    "TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS",
    "TTFT_HEADER_MEASURER",
    "TTFT_HEADER_START_MONOTONIC_NS",
    "TTFT_MISSING_REASONS",
    "AgentOutcomeKind",
    "ClockSource",
    "CorrelationStatus",
    "DurationReason",
    "NormalizedRole",
    "ReplaySentinelCredentials",
    "RequestKind",
    "SpanTreeVerificationResult",
    "SpanTriple",
    "SshAttemptOutcome",
    "SshAttemptRecord",
    "TelemetryParentContext",
    "ToolClass",
    "TraceGap",
    "TraceLookupReport",
    "TraceMode",
    "TtftMissingReason",
    "is_local_trace_id",
    "is_otel_span_id",
    "is_otel_trace_id",
    "is_replay_sentinel_credentials",
    "is_safe_technical_id",
    "is_valid_trace_id",
    "make_local_trace_id",
    "normalize_role_name",
]

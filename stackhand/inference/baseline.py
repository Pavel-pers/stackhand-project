"""Phase I-6 deterministic baseline metrics (I11), comparability validator & ADR 008 analyzer (I12).

Implements ``docs/plans/I/I-6-baseline.md``, ``docs/canon/design/ollama-baseline.md``,
``docs/canon/contracts/eval-results.md``, ``docs/canon/contracts/inference-client.md``,
and root decisions ``RD-003`` ($0.50/h L40 default GPU tariff) and ``RD-006`` (single canonical
compatible candidate + flagged non-canonical diagnostic series when stock ``RENDERER qwen3.5``
fails §4.4 / ADR 009).

Design invariants:
- Pure stdlib + local Group I dependencies only (zero top-level imports of ``stackhand.eval`` or
  ``stackhand.app`` to avoid circular imports).
- Exact R-7 linear-interpolation percentiles aligned with ``stackhand.app.metrics.compute_percentile``.
- Strict Invariant 5 fixture boundary: ``is_fixture=True`` scripted model calls are excluded from
  candidate metrics while real-model turns paired with stubbed handles retain candidate status.
- Strict Invariant 6 GPU honesty: canonical ``gpu_seconds`` and ``total_cost_usd`` use ONLY one
  uniform measured GPU-occupancy source across compared builds — NEVER substituting client HTTP
  ``elapsed_ns``, Ollama engine durations, or §3 estimates (Ollama engine compute/load/total
  durations are reported as explicitly separate non-substitute fields).
- Strict §7.3 signal policy: regression signals (``> 5 pp`` drop or ``< §3.1`` alert) produce
  ``signal_action="signal_for_team_review"`` with ``auto_rollback=False`` (NEVER automatic rollback).
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, TypeGuard

# ---------------------------------------------------------------------------
# Constants (RD-003, §3.1, §3.2, §7.2, §7.3, I-6 Invariants 1-6)
# ---------------------------------------------------------------------------

DEFAULT_GPU_HOURLY_RATE_USD: float = 0.50
DEFAULT_GPU_RATE_CURRENCY: str = "USD"
DEFAULT_GPU_RATE_SOURCE: str = "RD-003 (L40 48 GiB)"

MINIMAL_PATH_P95_BUDGET_S: float = 120.0
ATTEMPT_TIMEOUT_S: float = 120.0
MINIMAL_PATH_LOGICAL_CALLS: int = 4
TYPICAL_PATH_MIN_CALLS: int = 5
TYPICAL_PATH_MAX_CALLS: int = 7

PERCENTILE_METHOD: str = "linear_interpolation"
PERCENTILE_METHOD_DESCRIPTION: str = (
    "R-7 linear interpolation (aligned with stackhand.app.metrics.compute_percentile)"
)

REGRESSION_DROP_PP_THRESHOLD: float = 5.0
ADR008_INTERFACE_AUTHOR: str = "группа I"
ADR008_COAUTHOR_SLOT: str = "группа E"

# Exact §3.1 target & absolute alert thresholds (docs/canon/contracts/eval-results.md:142-150).
PRIMARY_METRIC_THRESHOLDS: dict[str, dict[str, float]] = {
    "orch-agent-choice": {"target": 0.95, "absolute_alert": 0.90},
    "local-handle-choice": {"target": 0.90, "absolute_alert": 0.85},
    "fmt-json": {"target": 0.99, "absolute_alert": 0.97},
    "fmt-schema": {"target": 0.99, "absolute_alert": 0.97},
    "tool-call-validity": {"target": 0.99, "absolute_alert": 0.97},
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

DIAGNOSTIC_METRIC_NAMES: frozenset[str] = frozenset(
    {
        "insp-checklist",
        "cur-deny",
        "cur-fields",
        "judge-readability",
        "judge-orch-refusal",
        "judge-cur-summary",
        "judge-cur-deny",
    }
)

_QUOTA_REJECTION_REASONS: frozenset[str] = frozenset(
    {"quota_exceeded", "question_limit", "last_card", "model_limit"}
)
_FORMAT_JSON_FAILURE_REASONS: frozenset[str] = frozenset(
    {
        "no_tool_call",
        "text_instead_of_tool",
        "multiple_tool_calls",
        "extra_text",
        "malformed_call",
        "malformed_arguments",
    }
)
_FORMAT_SCHEMA_FAILURE_REASONS: frozenset[str] = frozenset(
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

_GPU_FIELD_UNITS: tuple[tuple[str, float, str], ...] = (
    ("gpu_time_ns", 1e-9, "measured:gpu_time_ns"),
    ("gpu_ns", 1e-9, "measured:gpu_ns"),
    ("gpu_ms", 1e-3, "measured:gpu_ms"),
    ("gpu_time_s", 1.0, "measured:gpu_time_s"),
    ("gpu_seconds", 1.0, "measured:gpu_seconds"),
)

_BUILD_PARAM_KEYS: tuple[str, ...] = (
    "num_ctx",
    "num_predict",
    "temperature",
    "top_p",
    "top_k",
    "think",
    "truncate",
)

DecisionStatus = Literal[
    "recommended",
    "recommended_with_tradeoff",
    "recommended_single_compatible",
    "deferred",
]


# ---------------------------------------------------------------------------
# Internal Numeric, Timestamp & Flag Helpers
# ---------------------------------------------------------------------------


def _is_non_neg_number(value: Any) -> TypeGuard[int | float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value)) and float(value) >= 0.0


def _is_non_neg_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _parse_utc_datetime(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(f"Timestamp must be timezone-aware, got naive datetime {value!r}")
        return value.astimezone(UTC)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Timestamp must be a non-empty ISO-8601 string, got {value!r}")
    raw = value.strip()
    if raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"Timestamp must include explicit timezone offset or 'Z': {value!r}")
    return dt.astimezone(UTC)


def _normalize_utc_str(value: datetime | str) -> str:
    return _parse_utc_datetime(value).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _optional_str(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def compute_percentile(values: Sequence[float], q: float) -> float | None:
    """Compute quantile ``q`` in ``[0.0, 1.0]`` via deterministic R-7 linear interpolation.

    Exact parity with ``stackhand.app.metrics.compute_percentile``.
    """
    if isinstance(q, bool) or not isinstance(q, (int, float)) or not (0.0 <= float(q) <= 1.0):
        raise ValueError(f"Quantile q must be in [0.0, 1.0], got {q!r}.")
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    n = len(ordered)
    if n == 1:
        return ordered[0]
    pos = (n - 1) * float(q)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    frac = pos - lo
    return ordered[lo] + frac * (ordered[hi] - ordered[lo])


def normalize_judge_flags(flags: Sequence[str]) -> tuple[str, ...]:
    """Order-insensitive CLI flag normalization aligned with ``stackhand.eval.judge``."""
    paired_options = {
        "-s": "--sandbox",
        "--sandbox": "--sandbox",
        "-m": "--model",
        "--model": "--model",
        "-c": "--config",
        "--config": "--config",
        "-p": "--profile",
        "--profile": "--profile",
    }
    tokens: list[str] = []
    raw = [str(f) for f in flags]
    i = 0
    while i < len(raw):
        tok = raw[i]
        if tok in paired_options and i + 1 < len(raw):
            tokens.append(f"{paired_options[tok]}={raw[i + 1]}")
            i += 2
            continue
        if "=" in tok:
            k, v = tok.split("=", 1)
            k = paired_options.get(k, k)
            tokens.append(f"{k}={v}")
            i += 1
            continue
        tokens.append(tok)
        i += 1
    return tuple(sorted(tokens))


# ---------------------------------------------------------------------------
# Subsystem A: Event Normalization, Deduplication & Model-Call/Format Accounting
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BaselineEvent:
    """Normalized journal/eval event record used across I11 and I12 analyses."""

    event_id: str
    scope_kind: str
    scope_id: str
    seq: int
    kind: str
    ts: str | None = None
    env: str | None = None
    series_id: str | None = None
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
    test_id: str | None = None
    test_hash: str | None = None
    variant: str | None = None
    repeat: int | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_baseline_event(raw: Any, *, default_index: int = 0) -> BaselineEvent:
    """Convert a dict, SQLite row, ``StoredJournalEvent``, ``NormalizedEvent``, or ``TurnEvent``."""
    if isinstance(raw, BaselineEvent):
        return raw

    if isinstance(raw, Mapping):
        raw_payload = raw.get("payload")
        if isinstance(raw_payload, str):
            payload = dict(json.loads(raw_payload))
        elif isinstance(raw_payload, Mapping):
            payload = dict(raw_payload)
        else:
            payload = {}

        # Allow flat dicts carrying model.finished / gpu fields directly on top level.
        for flat_key in (
            "status",
            "elapsed_ns",
            "expected_tool",
            "format_valid",
            "fmt_json",
            "fmt_schema",
            "executed",
            "output",
            "thinking",
            "model",
            "model_hash",
            "runtime_tag_digest",
            "prompt_hash",
            "input_tokens",
            "prompt_eval_count",
            "eval_count",
            "total_duration",
            "load_duration",
            "prompt_eval_duration",
            "eval_duration",
            "gpu_time_ns",
            "gpu_ns",
            "gpu_ms",
            "gpu_time_s",
            "gpu_seconds",
            "gpu_source",
            "gpu_measurement_source",
            "gpu_time_source",
            "sent",
            "reason",
            "name",
            "speaker",
            "public_kind",
            "mode",
        ):
            if flat_key in raw and flat_key not in payload:
                payload[flat_key] = raw[flat_key]

        attempt_raw = raw.get("attempt_no", payload.get("attempt_no"))
        attempt_no = int(attempt_raw) if _is_non_neg_int(attempt_raw) else None
        seq_raw = raw.get("seq", default_index + 1)
        seq = int(seq_raw) if isinstance(seq_raw, int) and not isinstance(seq_raw, bool) else default_index + 1
        repeat_raw = raw.get("repeat")
        repeat = int(repeat_raw) if _is_non_neg_int(repeat_raw) else None

        return BaselineEvent(
            event_id=str(raw.get("event_id") or f"ev-{default_index + 1}"),
            scope_kind=str(raw.get("scope_kind") or "session"),
            scope_id=str(raw.get("scope_id") or raw.get("session_id") or "default"),
            seq=seq,
            kind=str(raw.get("kind") or ""),
            ts=_optional_str(raw.get("ts")),
            env=_optional_str(raw.get("env")),
            series_id=_optional_str(raw.get("series_id")),
            role=_optional_str(raw.get("role")),
            turn_id=_optional_str(raw.get("turn_id")),
            run_id=_optional_str(raw.get("run_id")),
            call_id=_optional_str(raw.get("call_id")),
            parent_call_id=_optional_str(raw.get("parent_call_id")),
            model_call_id=_optional_str(raw.get("model_call_id")),
            attempt_no=attempt_no,
            server_id=_optional_str(raw.get("server_id")),
            is_fixture=bool(raw.get("is_fixture", payload.get("is_fixture", False))),
            fixture_ref=_optional_str(raw.get("fixture_ref") or payload.get("fixture_ref")),
            test_id=_optional_str(raw.get("test_id")),
            test_hash=_optional_str(raw.get("test_hash")),
            variant=_optional_str(raw.get("variant")),
            repeat=repeat,
            payload=payload,
        )

    # Duck-type StoredJournalEvent / NormalizedEvent / Model*Record objects
    kind = getattr(raw, "kind", None)
    if isinstance(kind, str):
        raw_payload = getattr(raw, "payload", None)
        if isinstance(raw_payload, Mapping):
            payload = dict(raw_payload)
        else:
            # Handle Group I TurnEvent dataclasses (ModelPreflightRecord/ModelStartedRecord/ModelFinishedRecord)
            payload = {}
            for attr in (
                "sent",
                "reason",
                "input_tokens",
                "attempts_sent",
                "status",
                "elapsed_ns",
                "expected_tool",
                "format_valid",
                "fmt_json",
                "fmt_schema",
                "executed",
                "output",
                "thinking",
                "model",
                "model_hash",
                "prompt_hash",
                "prompt_eval_count",
                "eval_count",
                "total_duration",
                "load_duration",
                "prompt_eval_duration",
                "eval_duration",
                "gpu_ns",
                "gpu_time_source",
                "http_status",
                "error_detail",
            ):
                if hasattr(raw, attr):
                    payload[attr] = getattr(raw, attr)

        attempt_raw = getattr(raw, "attempt_no", payload.get("attempt_no"))
        attempt_no = int(attempt_raw) if _is_non_neg_int(attempt_raw) else None
        seq_raw = getattr(raw, "seq", default_index + 1)
        seq = int(seq_raw) if isinstance(seq_raw, int) and not isinstance(seq_raw, bool) else default_index + 1
        event_id = getattr(raw, "event_id", None) or f"{kind}-{getattr(raw, 'model_call_id', default_index)}-{attempt_no or 0}-{default_index}"

        return BaselineEvent(
            event_id=str(event_id),
            scope_kind=str(getattr(raw, "scope_kind", "session") or "session"),
            scope_id=str(getattr(raw, "scope_id", None) or getattr(raw, "session_id", None) or "default"),
            seq=seq,
            kind=kind,
            ts=_optional_str(getattr(raw, "ts", None)),
            env=_optional_str(getattr(raw, "env", None)),
            series_id=_optional_str(getattr(raw, "series_id", None)),
            role=_optional_str(getattr(raw, "role", None)),
            turn_id=_optional_str(getattr(raw, "turn_id", None)),
            run_id=_optional_str(getattr(raw, "run_id", None)),
            call_id=_optional_str(getattr(raw, "call_id", None)),
            parent_call_id=_optional_str(getattr(raw, "parent_call_id", None)),
            model_call_id=_optional_str(getattr(raw, "model_call_id", None)),
            attempt_no=attempt_no,
            server_id=_optional_str(getattr(raw, "server_id", None)),
            is_fixture=bool(getattr(raw, "is_fixture", False)),
            fixture_ref=_optional_str(getattr(raw, "fixture_ref", None)),
            payload=payload,
        )

    raise TypeError(f"Unsupported baseline event record type: {type(raw).__name__}")


_SQLITE_JOURNAL_QUERY = """
SELECT
    je.event_id,
    je.env,
    je.series_id,
    je.scope_kind,
    je.scope_id,
    je.seq,
    je.ts,
    je.kind,
    je.role,
    je.turn_id,
    je.run_id,
    je.call_id,
    je.parent_call_id,
    je.model_call_id,
    je.attempt_no,
    je.server_id,
    je.is_fixture,
    je.fixture_ref,
    je.payload,
    mdv.format_valid AS mdv_format_valid,
    mdv.fmt_json AS mdv_fmt_json,
    mdv.fmt_schema AS mdv_fmt_schema,
    mdv.executed AS mdv_executed
FROM journal_events AS je
LEFT JOIN model_dispatch_validations AS mdv
    ON je.kind = 'model.finished'
   AND je.scope_kind = mdv.scope_kind
   AND je.scope_id = mdv.scope_id
   AND je.model_call_id = mdv.model_call_id
   AND json_extract(je.payload, '$.status') = 'ok'
ORDER BY je.scope_kind ASC, je.scope_id ASC, je.seq ASC, je.event_id ASC
"""


def _row_mapping_to_event(row: Mapping[str, Any], idx: int) -> BaselineEvent:
    payload = json.loads(str(row["payload"])) if isinstance(row["payload"], str) else dict(row["payload"] or {})
    if row["kind"] == "model.finished":
        if payload.get("format_valid") is None and row.get("mdv_format_valid") is not None:
            payload["format_valid"] = bool(row["mdv_format_valid"])
        if payload.get("fmt_json") is None and row.get("mdv_fmt_json") is not None:
            payload["fmt_json"] = bool(row["mdv_fmt_json"])
        if payload.get("fmt_schema") is None and row.get("mdv_fmt_schema") is not None:
            payload["fmt_schema"] = bool(row["mdv_fmt_schema"])
        if payload.get("executed") is None and row.get("mdv_executed") is not None:
            payload["executed"] = bool(row["mdv_executed"])

    return BaselineEvent(
        event_id=str(row["event_id"]),
        scope_kind=str(row["scope_kind"]),
        scope_id=str(row["scope_id"]),
        seq=int(row["seq"]),
        kind=str(row["kind"]),
        ts=_optional_str(row["ts"]),
        env=_optional_str(row["env"]),
        series_id=_optional_str(row["series_id"]),
        role=_optional_str(row["role"]),
        turn_id=_optional_str(row["turn_id"]),
        run_id=_optional_str(row["run_id"]),
        call_id=_optional_str(row["call_id"]),
        parent_call_id=_optional_str(row["parent_call_id"]),
        model_call_id=_optional_str(row["model_call_id"]),
        attempt_no=int(row["attempt_no"]) if row["attempt_no"] is not None else None,
        server_id=_optional_str(row["server_id"]),
        is_fixture=bool(row["is_fixture"]),
        fixture_ref=_optional_str(row["fixture_ref"]),
        payload=payload,
    )


def load_journal_events(
    source: Any,
    *,
    env: str | None = None,
    series_id: str | None = None,
    from_utc: datetime | str | None = None,
    to_utc: datetime | str | None = None,
) -> list[BaselineEvent]:
    """Load normalized events from SQLite file path, SQLAlchemy ``Engine``, ``JournalStore``, or sequence."""
    from_norm = _normalize_utc_str(from_utc) if from_utc is not None else None
    to_norm = _normalize_utc_str(to_utc) if to_utc is not None else None
    if from_norm is not None and to_norm is not None and from_norm >= to_norm:
        raise ValueError(f"from_utc ({from_norm}) must be strictly earlier than to_utc ({to_norm}).")

    events: list[BaselineEvent] = []
    if isinstance(source, (Path, str)):
        db_path = Path(source)
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        try:
            cur = conn.execute(_SQLITE_JOURNAL_QUERY)
            for idx, r in enumerate(cur.fetchall()):
                events.append(_row_mapping_to_event(dict(r), idx))
        finally:
            conn.close()
    elif hasattr(source, "engine") and hasattr(source.engine, "connect"):
        from sqlalchemy import text as sa_text

        with source.engine.connect() as sa_conn:
            rows = sa_conn.execute(sa_text(_SQLITE_JOURNAL_QUERY)).mappings().all()
            for idx, r in enumerate(rows):
                events.append(_row_mapping_to_event(dict(r), idx))
    elif hasattr(source, "connect"):
        from sqlalchemy import text as sa_text

        with source.connect() as sa_conn:
            rows = sa_conn.execute(sa_text(_SQLITE_JOURNAL_QUERY)).mappings().all()
            for idx, r in enumerate(rows):
                events.append(_row_mapping_to_event(dict(r), idx))
    elif isinstance(source, Sequence) and not isinstance(source, (bytes, bytearray)):
        events = [normalize_baseline_event(item, default_index=idx) for idx, item in enumerate(source)]
    else:
        raise TypeError(f"Unsupported journal event source: {type(source).__name__}")

    filtered: list[BaselineEvent] = []
    for ev in events:
        if env is not None and ev.env is not None and ev.env != env:
            continue
        if series_id is not None and ev.series_id != series_id:
            continue
        if ev.ts is not None and (from_norm is not None or to_norm is not None):
            ev_ts_norm = _normalize_utc_str(ev.ts)
            if from_norm is not None and ev_ts_norm < from_norm:
                continue
            if to_norm is not None and ev_ts_norm >= to_norm:
                continue
        filtered.append(ev)

    filtered.sort(key=lambda e: (e.scope_kind, e.scope_id, e.seq, e.event_id))
    return filtered


@dataclass(frozen=True)
class DeduplicationResult:
    """Result of ``event_id`` deduplication with conflict detection."""

    events: tuple[BaselineEvent, ...]
    duplicate_events_collapsed: int
    event_conflicts: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "unique_event_count": len(self.events),
            "duplicate_events_collapsed": self.duplicate_events_collapsed,
            "event_conflicts": list(self.event_conflicts),
        }


def _event_content_signature(ev: BaselineEvent) -> str:
    return _canonical_json(
        {
            "scope_kind": ev.scope_kind,
            "scope_id": ev.scope_id,
            "seq": ev.seq,
            "kind": ev.kind,
            "role": ev.role,
            "turn_id": ev.turn_id,
            "model_call_id": ev.model_call_id,
            "attempt_no": ev.attempt_no,
            "is_fixture": ev.is_fixture,
            "fixture_ref": ev.fixture_ref,
            "payload": ev.payload,
        }
    )


def deduplicate_events(events: Sequence[Any]) -> DeduplicationResult:
    """Collapse exact duplicate ``event_id`` records and flag conflicting payloads."""
    normalized = [normalize_baseline_event(ev, default_index=i) for i, ev in enumerate(events)]
    seen: dict[str, str] = {}
    unique: list[BaselineEvent] = []
    collapsed = 0
    conflicts: list[str] = []

    for ev in normalized:
        sig = _event_content_signature(ev)
        prev = seen.get(ev.event_id)
        if prev is not None:
            if prev == sig:
                collapsed += 1
                continue
            conflicts.append(
                f"Conflicting duplicate event_id={ev.event_id!r} in ({ev.scope_kind}, {ev.scope_id})"
            )
            continue
        seen[ev.event_id] = sig
        unique.append(ev)

    return DeduplicationResult(
        events=tuple(unique),
        duplicate_events_collapsed=collapsed,
        event_conflicts=tuple(conflicts),
    )


@dataclass(frozen=True)
class LogicalTurnFormatRecord:
    """Deduplicated format verdict for one logical model turn ``(scope_kind, scope_id, model_call_id)``."""

    scope_kind: str
    scope_id: str
    model_call_id: str
    role: str | None
    is_fixture: bool
    physical_attempts: int
    fmt_json: int | None
    fmt_schema: int | None
    tool_call_valid: int | None
    executed: int
    status: Literal["pass", "fail", "incomplete"]
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class FormatValiditySummary:
    """Separate ``fmt-json``, ``fmt-schema``, and combined tool-call validity shares vs §3.1 ``>= 99%``."""

    denominator: int
    evaluated: int
    incomplete: int
    fmt_json_numerator: int
    fmt_json_value: float | None
    fmt_schema_numerator: int
    fmt_schema_value: float | None
    tool_call_valid_numerator: int
    tool_call_valid_value: float | None
    invalid_replies: int
    target: float = 0.99
    absolute_alert: float = 0.97
    conflicts: tuple[str, ...] = ()

    @property
    def meets_target(self) -> bool | None:
        if self.fmt_json_value is None or self.fmt_schema_value is None or self.tool_call_valid_value is None:
            return None
        return (
            round(self.fmt_json_value, 12) >= self.target
            and round(self.fmt_schema_value, 12) >= self.target
            and round(self.tool_call_valid_value, 12) >= self.target
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "denominator": self.denominator,
            "evaluated": self.evaluated,
            "incomplete": self.incomplete,
            "fmt_json": {
                "numerator": self.fmt_json_numerator,
                "denominator": self.denominator,
                "value": self.fmt_json_value,
                "target": self.target,
                "absolute_alert": self.absolute_alert,
            },
            "fmt_schema": {
                "numerator": self.fmt_schema_numerator,
                "denominator": self.denominator,
                "value": self.fmt_schema_value,
                "target": self.target,
                "absolute_alert": self.absolute_alert,
            },
            "tool_call_validity": {
                "numerator": self.tool_call_valid_numerator,
                "denominator": self.denominator,
                "value": self.tool_call_valid_value,
                "target": self.target,
                "absolute_alert": self.absolute_alert,
            },
            "invalid_replies": self.invalid_replies,
            "meets_target": self.meets_target,
            "conflicts": list(self.conflicts),
        }


@dataclass(frozen=True)
class TokenUsageSummary:
    """Actual token usage sums across candidate physical attempts with explicit coverage."""

    total_physical_attempts: int
    prompt_tokens_covered_attempts: int
    eval_tokens_covered_attempts: int
    known_prompt_eval_tokens: int
    known_eval_tokens: int
    total_prompt_eval_tokens: int | None
    total_eval_tokens: int | None
    usage_complete: bool
    missing_usage_attempts: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ModelCallAccounting:
    """Complete logical-turn vs physical-attempt accounting, format shares & fixture separation."""

    logical_turns: int
    logical_turns_with_reply: int
    physical_sends: int
    completed_physical_attempts: int
    unterminated_physical_attempts: int
    failed_physical_attempts: int
    preflight_not_sent_count: int
    duplicate_events_collapsed: int
    event_conflicts: tuple[str, ...]
    candidate_format: FormatValiditySummary
    candidate_turns: tuple[LogicalTurnFormatRecord, ...]
    scripted_model_logical_turns: int
    scripted_model_physical_sends: int
    scripted_format: FormatValiditySummary
    scripted_turns: tuple[LogicalTurnFormatRecord, ...]
    handle_fixture_calls_count: int
    token_usage: TokenUsageSummary

    def to_dict(self) -> dict[str, Any]:
        return {
            "logical_turns": self.logical_turns,
            "logical_turns_with_reply": self.logical_turns_with_reply,
            "physical_sends": self.physical_sends,
            "completed_physical_attempts": self.completed_physical_attempts,
            "unterminated_physical_attempts": self.unterminated_physical_attempts,
            "failed_physical_attempts": self.failed_physical_attempts,
            "preflight_not_sent_count": self.preflight_not_sent_count,
            "duplicate_events_collapsed": self.duplicate_events_collapsed,
            "event_conflicts": list(self.event_conflicts),
            "candidate_format": self.candidate_format.to_dict(),
            "scripted_model_logical_turns": self.scripted_model_logical_turns,
            "scripted_model_physical_sends": self.scripted_model_physical_sends,
            "scripted_format": self.scripted_format.to_dict(),
            "handle_fixture_calls_count": self.handle_fixture_calls_count,
            "token_usage": self.token_usage.to_dict(),
        }


def _infer_format_from_output(output: Mapping[str, Any] | None) -> tuple[int, int] | None:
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
        fn: Mapping[str, Any] = raw_fn if isinstance(raw_fn, Mapping) else call0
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


def _classify_rejected_payload(payload: Mapping[str, Any]) -> tuple[int, int]:
    if (
        "fmt_json" in payload
        and "fmt_schema" in payload
        and payload["fmt_json"] is not None
        and payload["fmt_schema"] is not None
    ):
        return (1 if bool(payload["fmt_json"]) else 0, 1 if bool(payload["fmt_schema"]) else 0)
    reason = str(payload.get("reason") or "").strip().lower()
    if reason in _QUOTA_REJECTION_REASONS:
        return (1, 1)
    if reason in _FORMAT_JSON_FAILURE_REASONS:
        return (0, 0)
    if reason in _FORMAT_SCHEMA_FAILURE_REASONS:
        return (1, 0)
    if payload.get("format_valid") is True:
        return (1, 1)
    if payload.get("name"):
        return (1, 0)
    return (0, 0)


def _build_format_summary(
    records: Sequence[LogicalTurnFormatRecord],
    conflicts: Sequence[str],
) -> FormatValiditySummary:
    denom = len(records)
    incomplete = sum(1 for r in records if r.status == "incomplete")
    evaluated = denom - incomplete
    fmt_json_num = sum(1 for r in records if r.fmt_json == 1)
    fmt_schema_num = sum(1 for r in records if r.fmt_schema == 1)
    valid_num = sum(1 for r in records if r.tool_call_valid == 1)
    invalid_replies = sum(1 for r in records if r.status == "fail")

    complete_valid = denom > 0 and incomplete == 0 and not conflicts
    return FormatValiditySummary(
        denominator=denom,
        evaluated=evaluated,
        incomplete=incomplete,
        fmt_json_numerator=fmt_json_num,
        fmt_json_value=(fmt_json_num / denom) if complete_valid else None,
        fmt_schema_numerator=fmt_schema_num,
        fmt_schema_value=(fmt_schema_num / denom) if complete_valid else None,
        tool_call_valid_numerator=valid_num,
        tool_call_valid_value=(valid_num / denom) if complete_valid else None,
        invalid_replies=invalid_replies,
        conflicts=tuple(conflicts),
    )


def summarize_model_calls(events: Sequence[Any]) -> ModelCallAccounting:
    """Compute deduplicated logical turns, physical attempts, format validity & token usage.

    Rules (``eval-results.md``, ``inference-client.md``, ``I-6-baseline.md``):
    - Exact duplicate ``event_id`` deliveries are collapsed once.
    - Logical turns are keyed by ``(scope_kind, scope_id, model_call_id)``.
    - Physical attempts are keyed by ``(scope_kind, scope_id, model_call_id, attempt_no)``.
    - ``model.preflight(sent=False)`` produces 0 physical sends and 0 format observations.
    - Non-``ok`` failed physical sends (e.g., ``network``) count as physical sends, NOT format turns.
    - ``is_fixture=True`` scripted model calls are segregated from candidate metrics; real model
      calls paired with stubbed handles (``tool.finished.is_fixture=True``) remain candidate calls.
    """
    dedup = deduplicate_events(events)
    unique_events = dedup.events
    collapsed = dedup.duplicate_events_collapsed

    preflight_not_sent = 0
    handle_fixture_calls = 0

    # Group model/tool events by logical call key
    grouped: dict[tuple[str, str, str], list[BaselineEvent]] = defaultdict(list)

    for ev in unique_events:
        if ev.kind == "tool.finished" and ev.is_fixture:
            name = ev.payload.get("name")
            if isinstance(name, str) and "." in name:
                handle_fixture_calls += 1
        if ev.kind == "model.preflight":
            if ev.payload.get("sent") is False:
                preflight_not_sent += 1
            continue
        if ev.kind in ("model.started", "model.finished", "tool.rejected", "tool.finished"):
            mc_id = ev.model_call_id
            if mc_id is None:
                if ev.kind == "model.finished":
                    mc_id = ev.event_id
                else:
                    continue
            grouped[(ev.scope_kind, ev.scope_id, mc_id)].append(ev)

    candidate_logical_keys: set[tuple[str, str, str]] = set()
    candidate_logical_with_reply: set[tuple[str, str, str]] = set()
    candidate_physical_started: set[tuple[str, str, str, int]] = set()
    candidate_physical_finished: dict[tuple[str, str, str, int], BaselineEvent] = {}

    scripted_logical_keys: set[tuple[str, str, str]] = set()
    scripted_physical_keys: set[tuple[str, str, str, int]] = set()

    candidate_format_records: list[LogicalTurnFormatRecord] = []
    scripted_format_records: list[LogicalTurnFormatRecord] = []
    candidate_conflicts: list[str] = list(dedup.event_conflicts)
    scripted_conflicts: list[str] = []

    for key in sorted(grouped.keys()):
        scope_kind, scope_id, mc_id = key
        evs = grouped[key]
        started = [e for e in evs if e.kind == "model.started"]
        finished = [e for e in evs if e.kind == "model.finished"]
        rejected = [e for e in evs if e.kind == "tool.rejected"]
        tool_fin = [e for e in evs if e.kind == "tool.finished"]

        # Invariant 5: ONLY model-side is_fixture marks a scripted model turn.
        # A real model invoking a fixture handle has model.*.is_fixture=False and tool.finished.is_fixture=True.
        model_evs = finished or started
        is_scripted = any(e.is_fixture for e in model_evs) if model_evs else False

        # Track physical attempt keys
        local_started_attempts: set[int] = set()
        local_finished_attempts: dict[int, BaselineEvent] = {}
        for idx_s, se in enumerate(started, start=1):
            att = se.attempt_no if se.attempt_no is not None else idx_s
            local_started_attempts.add(att)
        for idx_f, fe in enumerate(finished, start=1):
            att = fe.attempt_no if fe.attempt_no is not None else idx_f
            if att in local_finished_attempts:
                collapsed += 1
            else:
                local_finished_attempts[att] = fe

        all_attempts = local_started_attempts | set(local_finished_attempts.keys())
        if is_scripted:
            if all_attempts:
                scripted_logical_keys.add(key)
                for att in all_attempts:
                    scripted_physical_keys.add((scope_kind, scope_id, mc_id, att))
        else:
            if all_attempts:
                candidate_logical_keys.add(key)
                for att in local_started_attempts:
                    candidate_physical_started.add((scope_kind, scope_id, mc_id, att))
                for att, fe in local_finished_attempts.items():
                    candidate_physical_finished[(scope_kind, scope_id, mc_id, att)] = fe

        # Determine format verdict for logical turns that received an ok reply (expected_tool != False)
        ok_finished = [fe for fe in local_finished_attempts.values() if fe.payload.get("status") == "ok"]
        if finished:
            if not ok_finished:
                continue
            if not is_scripted:
                candidate_logical_with_reply.add(key)
            if all(fe.payload.get("expected_tool") is False for fe in ok_finished):
                continue
        elif not rejected and not tool_fin:
            continue

        role = next((e.role for e in evs if e.role), None)
        verdicts: list[tuple[int, int, int]] = []  # (fmt_json, fmt_schema, executed)

        for rej in rejected:
            fj, fs = _classify_rejected_payload(rej.payload)
            verdicts.append((fj, fs, 0))
        for _tf in tool_fin:
            verdicts.append((1, 1, 1))

        if not verdicts and ok_finished:
            for fe in ok_finished:
                p = fe.payload
                if p.get("fmt_json") is not None and p.get("fmt_schema") is not None:
                    fj = 1 if bool(p["fmt_json"]) else 0
                    fs = 1 if bool(p["fmt_schema"]) else 0
                    ex = 1 if bool(p.get("executed")) else 0
                    verdicts.append((fj, fs, ex))
                elif p.get("format_valid") is not None:
                    fv = 1 if bool(p["format_valid"]) else 0
                    ex = 1 if bool(p.get("executed")) else 0
                    verdicts.append((fv, fv, ex))
                else:
                    inferred = _infer_format_from_output(p.get("output"))
                    if inferred is not None:
                        verdicts.append((inferred[0], inferred[1], 0))

        unique_verdicts = set(verdicts)
        if len(verdicts) > len(unique_verdicts):
            collapsed += len(verdicts) - len(unique_verdicts)

        if len(unique_verdicts) == 0:
            rec = LogicalTurnFormatRecord(
                scope_kind=scope_kind,
                scope_id=scope_id,
                model_call_id=mc_id,
                role=role,
                is_fixture=is_scripted,
                physical_attempts=len(all_attempts),
                fmt_json=None,
                fmt_schema=None,
                tool_call_valid=None,
                executed=0,
                status="incomplete",
                reason="missing_format_validation",
            )
        elif len(unique_verdicts) > 1:
            msg = f"Conflicting format verdicts for {key}: {sorted(unique_verdicts)}"
            if is_scripted:
                scripted_conflicts.append(msg)
            else:
                candidate_conflicts.append(msg)
            rec = LogicalTurnFormatRecord(
                scope_kind=scope_kind,
                scope_id=scope_id,
                model_call_id=mc_id,
                role=role,
                is_fixture=is_scripted,
                physical_attempts=len(all_attempts),
                fmt_json=None,
                fmt_schema=None,
                tool_call_valid=None,
                executed=0,
                status="incomplete",
                reason="conflicting_format_records",
            )
        else:
            fj, fs, ex = next(iter(unique_verdicts))
            valid_flag = 1 if (fj == 1 and fs == 1) else 0
            rec = LogicalTurnFormatRecord(
                scope_kind=scope_kind,
                scope_id=scope_id,
                model_call_id=mc_id,
                role=role,
                is_fixture=is_scripted,
                physical_attempts=len(all_attempts),
                fmt_json=fj,
                fmt_schema=fs,
                tool_call_valid=valid_flag,
                executed=ex,
                status="pass" if valid_flag == 1 else "fail",
                reason=None if valid_flag == 1 else ("fmt_json_invalid" if fj == 0 else "fmt_schema_invalid"),
            )

        if is_scripted:
            scripted_format_records.append(rec)
        else:
            candidate_format_records.append(rec)

    all_cand_physical = candidate_physical_started | set(candidate_physical_finished.keys())
    unterminated = len(candidate_physical_started - set(candidate_physical_finished.keys()))
    failed_attempts = sum(
        1 for fe in candidate_physical_finished.values() if fe.payload.get("status") != "ok"
    )

    # Actual token usage across completed candidate physical attempts
    completed_ok_or_any = list(candidate_physical_finished.values())
    prompt_covered = 0
    eval_covered = 0
    known_prompt = 0
    known_eval = 0
    for fe in completed_ok_or_any:
        pe = fe.payload.get("prompt_eval_count")
        evc = fe.payload.get("eval_count")
        if _is_non_neg_int(pe):
            prompt_covered += 1
            known_prompt += int(pe)
        if _is_non_neg_int(evc):
            eval_covered += 1
            known_eval += int(evc)

    total_phys = len(all_cand_physical)
    ok_finished_total = sum(
        1 for fe in candidate_physical_finished.values() if fe.payload.get("status") == "ok"
    )
    usage_missing = max(0, ok_finished_total - min(prompt_covered, eval_covered))
    usage_complete = (
        ok_finished_total > 0
        and prompt_covered >= ok_finished_total
        and eval_covered >= ok_finished_total
        and unterminated == 0
    )

    token_usage = TokenUsageSummary(
        total_physical_attempts=total_phys,
        prompt_tokens_covered_attempts=prompt_covered,
        eval_tokens_covered_attempts=eval_covered,
        known_prompt_eval_tokens=known_prompt,
        known_eval_tokens=known_eval,
        total_prompt_eval_tokens=known_prompt if usage_complete else None,
        total_eval_tokens=known_eval if usage_complete else None,
        usage_complete=usage_complete,
        missing_usage_attempts=usage_missing,
    )

    return ModelCallAccounting(
        logical_turns=len(candidate_logical_keys),
        logical_turns_with_reply=len(candidate_logical_with_reply),
        physical_sends=total_phys,
        completed_physical_attempts=len(candidate_physical_finished),
        unterminated_physical_attempts=unterminated,
        failed_physical_attempts=failed_attempts,
        preflight_not_sent_count=preflight_not_sent,
        duplicate_events_collapsed=collapsed,
        event_conflicts=tuple(dedup.event_conflicts),
        candidate_format=_build_format_summary(candidate_format_records, candidate_conflicts),
        candidate_turns=tuple(candidate_format_records),
        scripted_model_logical_turns=len(scripted_logical_keys),
        scripted_model_physical_sends=len(scripted_physical_keys),
        scripted_format=_build_format_summary(scripted_format_records, scripted_conflicts),
        scripted_turns=tuple(scripted_format_records),
        handle_fixture_calls_count=handle_fixture_calls,
        token_usage=token_usage,
    )


# ---------------------------------------------------------------------------
# Subsystem B: I11 Latency & Path Metrics (Aligned with U13)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LatencyInterval:
    """Explicit latency interval (start/end UTC timestamps or direct duration_s) with provenance."""

    key: str
    start_ts: str | None = None
    end_ts: str | None = None
    duration_s: float | None = None
    user_wait_s: float = 0.0
    is_fixture: bool = False
    missing_reason: str | None = None
    provenance: dict[str, Any] = field(default_factory=dict)

    def resolve_duration_s(self) -> tuple[float | None, str | None]:
        """Return ``(duration_s, missing_reason)`` without fabricating missing ends."""
        if self.duration_s is not None:
            if _is_non_neg_number(self.duration_s):
                return float(self.duration_s), None
            return None, self.missing_reason or "invalid_negative_or_nonfinite_duration"
        if self.start_ts is None:
            return None, self.missing_reason or "missing_start_timestamp"
        if self.end_ts is None:
            return None, self.missing_reason or "missing_end_timestamp"
        try:
            delta = (_parse_utc_datetime(self.end_ts) - _parse_utc_datetime(self.start_ts)).total_seconds()
        except ValueError:
            return None, self.missing_reason or "invalid_timestamp_format"
        if delta < 0.0:
            return None, self.missing_reason or "negative_interval_duration"
        return delta, None


@dataclass(frozen=True)
class IncompleteInterval:
    """Recorded incomplete/missing-end interval explicitly surfaced in I11 reports."""

    key: str
    reason: str
    start_ts: str | None = None
    end_ts: str | None = None
    provenance: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class LatencySeriesSummary:
    """Reproducible P50/P95 latency statistics over complete intervals with explicit incompletes."""

    name: str
    unit: str
    method: str
    method_description: str
    observation_unit: str
    retry_handling: str
    sample_size: int
    complete_count: int
    incomplete_count: int
    excluded_fixture_count: int
    total_observed: int
    min_s: float | None
    p50_s: float | None
    p95_s: float | None
    max_s: float | None
    mean_s: float | None
    budget_p95_s: float | None
    within_budget: bool | None
    coverage_complete: bool
    values_s: tuple[float, ...]
    incomplete_intervals: tuple[IncompleteInterval, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "unit": self.unit,
            "method": self.method,
            "method_description": self.method_description,
            "observation_unit": self.observation_unit,
            "retry_handling": self.retry_handling,
            "sample_size": self.sample_size,
            "complete_count": self.complete_count,
            "incomplete_count": self.incomplete_count,
            "excluded_fixture_count": self.excluded_fixture_count,
            "total_observed": self.total_observed,
            "min_s": self.min_s,
            "p50_s": self.p50_s,
            "p95_s": self.p95_s,
            "max_s": self.max_s,
            "mean_s": self.mean_s,
            "budget_p95_s": self.budget_p95_s,
            "within_budget": self.within_budget,
            "coverage_complete": self.coverage_complete,
            "values_s": list(self.values_s),
            "incomplete_intervals": [inc.to_dict() for inc in self.incomplete_intervals],
        }


@dataclass(frozen=True)
class SessionTimingRecord:
    """Per-session total duration and explicit multi-turn user wait breakdown."""

    session_id: str
    open_ts: str | None
    close_ts: str | None
    total_duration_s: float | None
    user_wait_seconds: float
    active_processing_seconds: float | None
    user_wait_segments: int
    complete: bool
    missing_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BaselineLatencyReport:
    """Complete I11 latency report separating attempts, logical calls, minimal/typical paths & sessions."""

    model_attempts: LatencySeriesSummary
    model_logical_calls: LatencySeriesSummary
    minimal_path: LatencySeriesSummary
    typical_path: LatencySeriesSummary
    sessions: LatencySeriesSummary
    user_wait: LatencySeriesSummary
    session_timings: tuple[SessionTimingRecord, ...]
    minimal_path_p95_budget_s: float = MINIMAL_PATH_P95_BUDGET_S
    attempt_timeout_s: float = ATTEMPT_TIMEOUT_S
    percentile_method: str = PERCENTILE_METHOD
    unit: str = "seconds"

    def to_dict(self) -> dict[str, Any]:
        return {
            "unit": self.unit,
            "percentile_method": self.percentile_method,
            "minimal_path_p95_budget_s": self.minimal_path_p95_budget_s,
            "attempt_timeout_s": self.attempt_timeout_s,
            "model_attempts": self.model_attempts.to_dict(),
            "model_logical_calls": self.model_logical_calls.to_dict(),
            "minimal_path": self.minimal_path.to_dict(),
            "typical_path": self.typical_path.to_dict(),
            "sessions": self.sessions.to_dict(),
            "user_wait": self.user_wait.to_dict(),
            "session_timings": [s.to_dict() for s in self.session_timings],
        }


def summarize_latency_series(
    intervals: Sequence[LatencyInterval],
    *,
    name: str,
    observation_unit: str,
    retry_handling: str,
    budget_p95_s: float | None = None,
    excluded_fixture_count: int = 0,
) -> LatencySeriesSummary:
    """Compute reproducible P50/P95 statistics over complete intervals while listing incompletes."""
    complete_vals: list[float] = []
    incompletes: list[IncompleteInterval] = []
    fixture_excluded = excluded_fixture_count

    for iv in intervals:
        if iv.is_fixture:
            fixture_excluded += 1
            continue
        dur, reason = iv.resolve_duration_s()
        if dur is None:
            incompletes.append(
                IncompleteInterval(
                    key=iv.key,
                    reason=reason or "incomplete_interval",
                    start_ts=iv.start_ts,
                    end_ts=iv.end_ts,
                    provenance=dict(iv.provenance),
                )
            )
        else:
            complete_vals.append(dur)

    ordered = tuple(sorted(complete_vals))
    p50 = compute_percentile(ordered, 0.50)
    p95 = compute_percentile(ordered, 0.95)
    mean_s = (sum(ordered) / len(ordered)) if ordered else None
    within: bool | None = None
    if budget_p95_s is not None and p95 is not None:
        within = round(p95, 12) <= round(float(budget_p95_s), 12)

    return LatencySeriesSummary(
        name=name,
        unit="seconds",
        method=PERCENTILE_METHOD,
        method_description=PERCENTILE_METHOD_DESCRIPTION,
        observation_unit=observation_unit,
        retry_handling=retry_handling,
        sample_size=len(ordered),
        complete_count=len(ordered),
        incomplete_count=len(incompletes),
        excluded_fixture_count=fixture_excluded,
        total_observed=len(ordered) + len(incompletes),
        min_s=ordered[0] if ordered else None,
        p50_s=p50,
        p95_s=p95,
        max_s=ordered[-1] if ordered else None,
        mean_s=mean_s,
        budget_p95_s=float(budget_p95_s) if budget_p95_s is not None else None,
        within_budget=within,
        coverage_complete=(len(incompletes) == 0 and len(ordered) > 0),
        values_s=ordered,
        incomplete_intervals=tuple(incompletes),
    )


def _extract_journal_latency_intervals(
    events: Sequence[BaselineEvent],
) -> tuple[
    list[LatencyInterval],
    list[LatencyInterval],
    list[LatencyInterval],
    list[LatencyInterval],
    list[LatencyInterval],
    list[LatencyInterval],
    list[SessionTimingRecord],
]:
    """Extract attempt, logical-call, minimal-path, typical-path, session, and user-wait intervals."""
    dedup = deduplicate_events(events)
    unique_events = dedup.events

    # 1. Physical attempts and logical calls
    started_by_attempt: dict[tuple[str, str, str, int], BaselineEvent] = {}
    finished_by_attempt: dict[tuple[str, str, str, int], BaselineEvent] = {}

    for ev in unique_events:
        if ev.kind == "model.started":
            mc = ev.model_call_id or ev.event_id
            att = ev.attempt_no if ev.attempt_no is not None else 1
            started_by_attempt[(ev.scope_kind, ev.scope_id, mc, att)] = ev
        elif ev.kind == "model.finished":
            mc = ev.model_call_id or ev.event_id
            att = ev.attempt_no if ev.attempt_no is not None else 1
            finished_by_attempt[(ev.scope_kind, ev.scope_id, mc, att)] = ev

    all_attempt_keys = sorted(set(started_by_attempt.keys()) | set(finished_by_attempt.keys()))
    attempt_intervals: list[LatencyInterval] = []
    logical_groups: dict[tuple[str, str, str], list[tuple[float | None, bool, str | None, dict[str, Any]]]] = defaultdict(list)

    for akey in all_attempt_keys:
        scope_kind, scope_id, mc_id, att_no = akey
        se = started_by_attempt.get(akey)
        fe = finished_by_attempt.get(akey)
        is_fix = bool((fe.is_fixture if fe is not None else False) or (se.is_fixture if se is not None else False))
        ref_ev = fe if fe is not None else se
        prov = {
            "scope_kind": scope_kind,
            "scope_id": scope_id,
            "model_call_id": mc_id,
            "attempt_no": att_no,
            "event_id": ref_ev.event_id if ref_ev is not None else None,
            "test_id": ref_ev.test_id if ref_ev is not None else None,
            "variant": ref_ev.variant if ref_ev is not None else None,
            "repeat": ref_ev.repeat if ref_ev is not None else None,
        }
        if fe is None:
            attempt_intervals.append(
                LatencyInterval(
                    key=f"{scope_kind}:{scope_id}:{mc_id}:a{att_no}",
                    start_ts=se.ts if se is not None else None,
                    end_ts=None,
                    duration_s=None,
                    is_fixture=is_fix,
                    missing_reason="missing_model_finished",
                    provenance=prov,
                )
            )
            logical_groups[(scope_kind, scope_id, mc_id)].append((None, is_fix, "missing_model_finished", prov))
        else:
            elapsed_raw = fe.payload.get("elapsed_ns")
            if _is_non_neg_number(elapsed_raw):
                sec = float(elapsed_raw) / 1e9
                attempt_intervals.append(
                    LatencyInterval(
                        key=f"{scope_kind}:{scope_id}:{mc_id}:a{att_no}",
                        start_ts=se.ts if se is not None else None,
                        end_ts=fe.ts,
                        duration_s=sec,
                        is_fixture=is_fix,
                        provenance=prov,
                    )
                )
                logical_groups[(scope_kind, scope_id, mc_id)].append((sec, is_fix, None, prov))
            else:
                attempt_intervals.append(
                    LatencyInterval(
                        key=f"{scope_kind}:{scope_id}:{mc_id}:a{att_no}",
                        start_ts=se.ts if se is not None else None,
                        end_ts=fe.ts,
                        duration_s=None,
                        is_fixture=is_fix,
                        missing_reason="missing_elapsed_ns",
                        provenance=prov,
                    )
                )
                logical_groups[(scope_kind, scope_id, mc_id)].append((None, is_fix, "missing_elapsed_ns", prov))

    logical_intervals: list[LatencyInterval] = []
    for lkey in sorted(logical_groups.keys()):
        parts = logical_groups[lkey]
        is_fix = any(p[1] for p in parts)
        if any(p[0] is None for p in parts):
            reason = next((p[2] for p in parts if p[2] is not None), "incomplete_logical_call")
            logical_intervals.append(
                LatencyInterval(
                    key=f"{lkey[0]}:{lkey[1]}:{lkey[2]}",
                    duration_s=None,
                    is_fixture=is_fix,
                    missing_reason=reason,
                    provenance=parts[0][3],
                )
            )
        else:
            logical_intervals.append(
                LatencyInterval(
                    key=f"{lkey[0]}:{lkey[1]}:{lkey[2]}",
                    duration_s=sum(float(p[0]) for p in parts if p[0] is not None),
                    is_fixture=is_fix,
                    provenance=parts[0][3],
                )
            )

    # 2. Group events by session scope for sessions, user_wait, minimal_path & typical_path
    by_session: dict[str, list[BaselineEvent]] = defaultdict(list)
    for ev in unique_events:
        if ev.scope_kind == "session":
            by_session[ev.scope_id].append(ev)

    session_intervals: list[LatencyInterval] = []
    user_wait_intervals: list[LatencyInterval] = []
    session_timings: list[SessionTimingRecord] = []
    minimal_intervals: list[LatencyInterval] = []
    typical_intervals: list[LatencyInterval] = []

    for sid in sorted(by_session.keys()):
        sevs = sorted(by_session[sid], key=lambda e: (e.seq, e.event_id))
        model_evs_in_session = [e for e in sevs if e.kind in ("model.started", "model.finished")]
        session_is_scripted = bool(model_evs_in_session) and all(e.is_fixture for e in model_evs_in_session)

        opened_ev = next((e for e in sevs if e.kind == "session.opened"), None)
        closed_ev = next((e for e in sevs if e.kind == "session.closed"), None)
        session_mode = opened_ev.payload.get("mode") if opened_ev is not None else None

        # Multi-turn user wait segments: time between assistant message/question/card and next user message
        wait_total_s = 0.0
        wait_segments = 0
        last_system_wait_ts: str | None = None
        for ev in sevs:
            if ev.kind == "message":
                pub_kind = ev.payload.get("public_kind", "message")
                speaker = ev.payload.get("speaker")
                if pub_kind in ("question", "card") or (pub_kind == "message" and speaker == "assistant"):
                    if ev.ts is not None:
                        last_system_wait_ts = ev.ts
                elif pub_kind == "message" and speaker == "user":
                    if last_system_wait_ts is not None and ev.ts is not None:
                        try:
                            gap = (_parse_utc_datetime(ev.ts) - _parse_utc_datetime(last_system_wait_ts)).total_seconds()
                        except ValueError:
                            gap = -1.0
                        if gap >= 0.0:
                            wait_total_s += gap
                            wait_segments += 1
                            user_wait_intervals.append(
                                LatencyInterval(
                                    key=f"session:{sid}:wait:{wait_segments}",
                                    start_ts=last_system_wait_ts,
                                    end_ts=ev.ts,
                                    duration_s=gap,
                                    is_fixture=session_is_scripted,
                                    provenance={"scope_id": sid, "segment": wait_segments},
                                )
                            )
                    last_system_wait_ts = None

        if opened_ev is not None or closed_ev is not None:
            open_ts = opened_ev.ts if opened_ev is not None else None
            close_ts = closed_ev.ts if closed_ev is not None else None
            missing_reason: str | None = None
            total_s: float | None = None
            if opened_ev is None:
                missing_reason = "missing_session_opened"
            elif closed_ev is None:
                missing_reason = "missing_session_closed"
            elif open_ts is None or close_ts is None:
                missing_reason = "missing_session_timestamp"
            else:
                try:
                    delta = (_parse_utc_datetime(close_ts) - _parse_utc_datetime(open_ts)).total_seconds()
                    if delta < 0.0:
                        missing_reason = "negative_session_duration"
                    else:
                        total_s = delta
                except ValueError:
                    missing_reason = "invalid_session_timestamp"

            session_intervals.append(
                LatencyInterval(
                    key=f"session:{sid}",
                    start_ts=open_ts,
                    end_ts=close_ts,
                    duration_s=total_s,
                    user_wait_s=wait_total_s,
                    is_fixture=session_is_scripted,
                    missing_reason=missing_reason,
                    provenance={"scope_id": sid, "mode": session_mode},
                )
            )
            if not session_is_scripted:
                active_s = max(0.0, total_s - wait_total_s) if total_s is not None else None
                session_timings.append(
                    SessionTimingRecord(
                        session_id=sid,
                        open_ts=open_ts,
                        close_ts=close_ts,
                        total_duration_s=total_s,
                        user_wait_seconds=wait_total_s,
                        active_processing_seconds=active_s,
                        user_wait_segments=wait_segments,
                        complete=(total_s is not None),
                        missing_reason=missing_reason,
                    )
                )

        # Work-path segmentation (user prompt -> assistant answer)
        if session_mode not in (None, "work"):
            continue
        user_indices = [
            idx
            for idx, ev in enumerate(sevs)
            if ev.kind == "message"
            and ev.payload.get("public_kind", "message") == "message"
            and ev.payload.get("speaker") == "user"
        ]
        for pos, start_idx in enumerate(user_indices):
            end_idx = user_indices[pos + 1] if pos + 1 < len(user_indices) else len(sevs)
            segment = sevs[start_idx:end_idx]
            prompt_ev = segment[0]
            answer_idx: int | None = None
            for seg_i in range(1, len(segment)):
                cand_ev = segment[seg_i]
                if (
                    cand_ev.kind == "message"
                    and cand_ev.payload.get("public_kind", "message") == "message"
                    and cand_ev.payload.get("speaker") == "assistant"
                ):
                    answer_idx = seg_i
                    break

            turn_events = segment[: answer_idx + 1] if answer_idx is not None else segment
            model_finished = [e for e in turn_events if e.kind == "model.finished"]
            turn_is_scripted = bool(model_finished) and any(e.is_fixture for e in model_finished)

            question_count = sum(
                1 for e in turn_events if e.kind == "message" and e.payload.get("public_kind") == "question"
            )
            agent_runs = sum(1 for e in turn_events if e.kind == "agent.started")
            handle_reads = sum(
                1
                for e in turn_events
                if e.kind == "tool.finished"
                and isinstance(e.payload.get("name"), str)
                and "." in str(e.payload["name"])
            )
            logical_ids = {e.model_call_id or e.event_id for e in model_finished}
            ok_logical_ids = {
                e.model_call_id or e.event_id
                for e in model_finished
                if e.payload.get("status") == "ok"
            }

            is_minimal = (
                question_count == 0
                and agent_runs == 1
                and handle_reads == 1
                and len(logical_ids) == MINIMAL_PATH_LOGICAL_CALLS
                and len(ok_logical_ids) == MINIMAL_PATH_LOGICAL_CALLS
            )
            is_typical = (
                question_count == 0
                and not is_minimal
                and TYPICAL_PATH_MIN_CALLS <= len(logical_ids) <= TYPICAL_PATH_MAX_CALLS
                and len(ok_logical_ids) == len(logical_ids)
            )
            # Also detect explicit path_kind hints on prompt payload when testing incomplete paths
            path_hint = prompt_ev.payload.get("path_kind")
            if not is_minimal and path_hint == "minimal":
                is_minimal = True
            elif not is_typical and path_hint == "typical":
                is_typical = True

            if not is_minimal and not is_typical:
                continue

            answer_ev = segment[answer_idx] if answer_idx is not None else None
            iv = LatencyInterval(
                key=f"session:{sid}:turn:{pos + 1}",
                start_ts=prompt_ev.ts,
                end_ts=answer_ev.ts if answer_ev is not None else None,
                is_fixture=turn_is_scripted,
                missing_reason=None if answer_ev is not None else "missing_assistant_reply",
                provenance={
                    "scope_id": sid,
                    "turn_index": pos + 1,
                    "agent_runs": agent_runs,
                    "handle_reads": handle_reads,
                    "logical_model_calls": len(logical_ids),
                    "question_count": question_count,
                },
            )
            if is_minimal:
                minimal_intervals.append(iv)
            else:
                typical_intervals.append(iv)

    return (
        attempt_intervals,
        logical_intervals,
        minimal_intervals,
        typical_intervals,
        session_intervals,
        user_wait_intervals,
        session_timings,
    )


def compute_baseline_latency(
    events: Sequence[Any] = (),
    *,
    attempt_intervals: Sequence[LatencyInterval] | None = None,
    logical_call_intervals: Sequence[LatencyInterval] | None = None,
    minimal_intervals: Sequence[LatencyInterval] | None = None,
    typical_intervals: Sequence[LatencyInterval] | None = None,
    session_intervals: Sequence[LatencyInterval] | None = None,
    user_wait_intervals: Sequence[LatencyInterval] | None = None,
    minimal_path_p95_budget_s: float = MINIMAL_PATH_P95_BUDGET_S,
    attempt_timeout_s: float = ATTEMPT_TIMEOUT_S,
) -> BaselineLatencyReport:
    """Compute I11 P50/P95 latency series across attempts, minimal/typical paths, sessions & user wait."""
    if (
        isinstance(minimal_path_p95_budget_s, bool)
        or not math.isfinite(float(minimal_path_p95_budget_s))
        or float(minimal_path_p95_budget_s) <= 0.0
    ):
        raise ValueError("minimal_path_p95_budget_s must be a positive finite number.")
    if (
        isinstance(attempt_timeout_s, bool)
        or not math.isfinite(float(attempt_timeout_s))
        or float(attempt_timeout_s) <= 0.0
    ):
        raise ValueError("attempt_timeout_s must be a positive finite number.")

    norm_events = [normalize_baseline_event(ev, default_index=i) for i, ev in enumerate(events)]
    (
        ev_attempts,
        ev_logical,
        ev_minimal,
        ev_typical,
        ev_sessions,
        ev_user_wait,
        ev_session_timings,
    ) = _extract_journal_latency_intervals(norm_events)

    eff_attempts = list(attempt_intervals) if attempt_intervals is not None else ev_attempts
    eff_logical = list(logical_call_intervals) if logical_call_intervals is not None else ev_logical
    eff_minimal = list(minimal_intervals) if minimal_intervals is not None else ev_minimal
    eff_typical = list(typical_intervals) if typical_intervals is not None else ev_typical
    eff_sessions = list(session_intervals) if session_intervals is not None else ev_sessions
    eff_user_wait = list(user_wait_intervals) if user_wait_intervals is not None else ev_user_wait

    # Build session_timings from explicit session_intervals if caller passed them directly
    timings = list(ev_session_timings)
    if session_intervals is not None:
        timings = []
        for iv in session_intervals:
            if iv.is_fixture:
                continue
            dur, reason = iv.resolve_duration_s()
            active = max(0.0, dur - iv.user_wait_s) if dur is not None else None
            timings.append(
                SessionTimingRecord(
                    session_id=iv.key,
                    open_ts=iv.start_ts,
                    close_ts=iv.end_ts,
                    total_duration_s=dur,
                    user_wait_seconds=iv.user_wait_s,
                    active_processing_seconds=active,
                    user_wait_segments=1 if iv.user_wait_s > 0.0 else 0,
                    complete=(dur is not None),
                    missing_reason=reason,
                )
            )
            if user_wait_intervals is None and iv.user_wait_s > 0.0:
                eff_user_wait.append(
                    LatencyInterval(
                        key=f"{iv.key}:user_wait",
                        duration_s=iv.user_wait_s,
                        is_fixture=iv.is_fixture,
                        provenance={"session": iv.key},
                    )
                )

    return BaselineLatencyReport(
        model_attempts=summarize_latency_series(
            eff_attempts,
            name="model_attempts",
            observation_unit="physical_attempt_elapsed_ns",
            retry_handling="each_physical_attempt_separate",
            budget_p95_s=None,
        ),
        model_logical_calls=summarize_latency_series(
            eff_logical,
            name="model_logical_calls",
            observation_unit="logical_model_call",
            retry_handling="sum_attempts_per_model_call_id",
            budget_p95_s=None,
        ),
        minimal_path=summarize_latency_series(
            eff_minimal,
            name="minimal_path",
            observation_unit="minimal_work_turn_prompt_to_reply_4_calls",
            retry_handling="included_within_prompt_to_reply_wall_time",
            budget_p95_s=float(minimal_path_p95_budget_s),
        ),
        typical_path=summarize_latency_series(
            eff_typical,
            name="typical_path",
            observation_unit="typical_work_turn_prompt_to_reply_5_to_7_calls",
            retry_handling="included_within_prompt_to_reply_wall_time",
            budget_p95_s=None,
        ),
        sessions=summarize_latency_series(
            eff_sessions,
            name="sessions",
            observation_unit="session_open_to_close",
            retry_handling="includes_user_wait_tracked_separately",
            budget_p95_s=None,
        ),
        user_wait=summarize_latency_series(
            eff_user_wait,
            name="user_wait",
            observation_unit="multi_turn_user_wait_segment",
            retry_handling="not_applicable",
            budget_p95_s=None,
        ),
        session_timings=tuple(timings),
        minimal_path_p95_budget_s=float(minimal_path_p95_budget_s),
        attempt_timeout_s=float(attempt_timeout_s),
    )


# ---------------------------------------------------------------------------
# Subsystem C: I11/I12 GPU Occupancy & Cost Calculator (Invariant 6 + RD-003)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GpuMeasurementObservation:
    """Single attempt's measured GPU occupancy + separate Ollama engine durations."""

    key: str
    gpu_seconds: float | None = None
    gpu_measurement_source: str | None = None
    gpu_missing_reason: str | None = None
    elapsed_ns: int | None = None
    prompt_eval_duration_ns: int | None = None
    eval_duration_ns: int | None = None
    load_duration_ns: int | None = None
    total_duration_ns: int | None = None
    is_fixture: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class EngineDurationSummary:
    """Separately reported Ollama engine durations — strictly NOT a GPU occupancy substitute."""

    total_attempts: int
    compute_covered_attempts: int
    load_covered_attempts: int
    total_duration_covered_attempts: int
    engine_compute_seconds: float | None
    known_engine_compute_seconds: float
    engine_load_seconds: float | None
    known_engine_load_seconds: float
    engine_total_seconds: float | None
    known_engine_total_seconds: float
    is_gpu_occupancy_substitute: Literal[False] = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class GpuCostReport:
    """Measured GPU occupancy and cost report enforcing Invariant 6 honesty & RD-003 tariffing."""

    total_attempts: int
    measured_count: int
    missing_count: int
    excluded_fixture_count: int
    coverage_complete: bool
    coverage_label: str
    gpu_measurement_source: str | None
    observed_gpu_sources: tuple[str, ...]
    gpu_source_uniform: bool
    known_gpu_seconds: float
    total_gpu_seconds: float | None
    total_gpu_hours: float | None
    hourly_rate_usd: float | None
    currency: str
    rate_source: str | None
    known_cost_usd: float | None
    total_cost_usd: float | None
    cost_status: Literal[
        "complete",
        "missing_tariff",
        "incomplete_gpu_measurements",
        "mixed_gpu_sources",
        "no_observations",
    ]
    missing_reasons: tuple[str, ...]
    engine_durations: EngineDurationSummary

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_attempts": self.total_attempts,
            "measured_count": self.measured_count,
            "missing_count": self.missing_count,
            "excluded_fixture_count": self.excluded_fixture_count,
            "coverage_complete": self.coverage_complete,
            "coverage_label": self.coverage_label,
            "gpu_measurement_source": self.gpu_measurement_source,
            "observed_gpu_sources": list(self.observed_gpu_sources),
            "gpu_source_uniform": self.gpu_source_uniform,
            "known_gpu_seconds": self.known_gpu_seconds,
            "total_gpu_seconds": self.total_gpu_seconds,
            "total_gpu_hours": self.total_gpu_hours,
            "hourly_rate_usd": self.hourly_rate_usd,
            "currency": self.currency,
            "rate_source": self.rate_source,
            "known_cost_usd": self.known_cost_usd,
            "total_cost_usd": self.total_cost_usd,
            "cost_status": self.cost_status,
            "missing_reasons": list(self.missing_reasons),
            "engine_durations": self.engine_durations.to_dict(),
        }


def _extract_gpu_obs_from_mapping(
    raw: Mapping[str, Any],
    *,
    key: str,
    is_fixture: bool = False,
) -> GpuMeasurementObservation:
    """Extract strictly measured GPU occupancy and separate Ollama engine durations from a mapping.

    NEVER substitutes ``elapsed_ns`` or Ollama ``total_duration`` / ``prompt_eval_duration`` /
    ``eval_duration`` / ``load_duration`` into ``gpu_seconds``.
    """
    gpu_s: float | None = None
    inferred_source: str | None = None
    for field_name, scale, default_src in _GPU_FIELD_UNITS:
        val = raw.get(field_name)
        if _is_non_neg_number(val):
            gpu_s = float(val) * scale
            inferred_source = default_src
            break

    explicit_source = _optional_str(
        raw.get("gpu_measurement_source") or raw.get("gpu_source") or raw.get("gpu_time_source")
    )
    source = explicit_source if explicit_source is not None else (inferred_source if gpu_s is not None else None)
    missing_reason: str | None = None
    if gpu_s is None:
        missing_reason = _optional_str(raw.get("gpu_missing_reason")) or "missing_measured_gpu_time"

    elapsed_ns = int(raw["elapsed_ns"]) if _is_non_neg_int(raw.get("elapsed_ns")) else None
    pe_dur = int(raw["prompt_eval_duration"]) if _is_non_neg_int(raw.get("prompt_eval_duration")) else None
    ev_dur = int(raw["eval_duration"]) if _is_non_neg_int(raw.get("eval_duration")) else None
    ld_dur = int(raw["load_duration"]) if _is_non_neg_int(raw.get("load_duration")) else None
    tot_dur = int(raw["total_duration"]) if _is_non_neg_int(raw.get("total_duration")) else None

    return GpuMeasurementObservation(
        key=key,
        gpu_seconds=gpu_s,
        gpu_measurement_source=source,
        gpu_missing_reason=missing_reason,
        elapsed_ns=elapsed_ns,
        prompt_eval_duration_ns=pe_dur,
        eval_duration_ns=ev_dur,
        load_duration_ns=ld_dur,
        total_duration_ns=tot_dur,
        is_fixture=is_fixture,
    )


def _normalize_gpu_observations(
    observations: Sequence[GpuMeasurementObservation | BaselineEvent | Mapping[str, Any]],
) -> list[GpuMeasurementObservation]:
    """Normalize heterogeneous GPU records or journal events into ``GpuMeasurementObservation`` list."""
    out: list[GpuMeasurementObservation] = []
    # If inputs look like journal events, deduplicate and filter to model.finished records!
    looks_like_events = any(
        isinstance(item, BaselineEvent) or (isinstance(item, Mapping) and "kind" in item)
        for item in observations
    )
    if looks_like_events:
        dedup = deduplicate_events(observations)
        for ev in dedup.events:
            if ev.kind != "model.finished":
                continue
            key = f"{ev.scope_kind}:{ev.scope_id}:{ev.model_call_id or ev.event_id}:a{ev.attempt_no or 1}"
            out.append(_extract_gpu_obs_from_mapping(ev.payload, key=key, is_fixture=ev.is_fixture))
        return out

    for idx, item in enumerate(observations):
        if isinstance(item, GpuMeasurementObservation):
            out.append(item)
        elif isinstance(item, Mapping):
            key = str(item.get("key") or item.get("model_call_id") or f"obs-{idx + 1}")
            out.append(
                _extract_gpu_obs_from_mapping(
                    item,
                    key=key,
                    is_fixture=bool(item.get("is_fixture", False)),
                )
            )
        else:
            raise TypeError(f"Unsupported GPU observation type: {type(item).__name__}")
    return out


def compute_gpu_cost(
    observations: Sequence[GpuMeasurementObservation | BaselineEvent | Mapping[str, Any]],
    *,
    hourly_rate_usd: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    currency: str = DEFAULT_GPU_RATE_CURRENCY,
    rate_source: str | None = DEFAULT_GPU_RATE_SOURCE,
) -> GpuCostReport:
    """Calculate measured GPU occupancy & USD cost (``gpu_seconds * hourly_rate_usd / 3600.0``).

    Enforces Invariant 6:
    - Strictly uses measured GPU occupancy only; NEVER substitutes client ``elapsed_ns`` or
      Ollama engine durations.
    - Separately aggregates Ollama ``engine_compute_seconds`` (``prompt_eval_duration + eval_duration``),
      ``engine_load_seconds``, and ``engine_total_seconds``.
    - Missing tariff (``hourly_rate_usd=None``): reports ``total_gpu_seconds`` & ``total_gpu_hours``,
      sets ``total_cost_usd=None`` with reason ``"missing_tariff"``.
    - Missing GPU measurement on any attempt: reports ``known_gpu_seconds``, ``missing_count``,
      ``missing_reasons``, ``coverage_complete=False``, ``total_gpu_seconds=None``, ``total_cost_usd=None``.
    """
    if hourly_rate_usd is not None:
        if (
            isinstance(hourly_rate_usd, bool)
            or not isinstance(hourly_rate_usd, (int, float))
            or not math.isfinite(float(hourly_rate_usd))
            or float(hourly_rate_usd) < 0.0
        ):
            raise ValueError("hourly_rate_usd must be a non-negative finite number or None.")
        rate: float | None = float(hourly_rate_usd)
    else:
        rate = None

    normalized = _normalize_gpu_observations(observations)
    excluded_fixtures = 0
    candidate_obs: list[GpuMeasurementObservation] = []
    for obs in normalized:
        if obs.is_fixture:
            excluded_fixtures += 1
        else:
            candidate_obs.append(obs)

    total_attempts = len(candidate_obs)
    measured_count = 0
    missing_count = 0
    known_gpu_s = 0.0
    sources: set[str] = set()
    missing_reasons: list[str] = []

    compute_covered = 0
    load_covered = 0
    total_dur_covered = 0
    known_compute_s = 0.0
    known_load_s = 0.0
    known_total_dur_s = 0.0

    for obs in candidate_obs:
        if obs.gpu_seconds is not None and _is_non_neg_number(obs.gpu_seconds):
            measured_count += 1
            known_gpu_s += float(obs.gpu_seconds)
            sources.add(obs.gpu_measurement_source or "measured_gpu_seconds")
        else:
            missing_count += 1
            missing_reasons.append(obs.gpu_missing_reason or "missing_measured_gpu_time")

        if obs.prompt_eval_duration_ns is not None and obs.eval_duration_ns is not None:
            compute_covered += 1
            known_compute_s += (obs.prompt_eval_duration_ns + obs.eval_duration_ns) / 1e9
        if obs.load_duration_ns is not None:
            load_covered += 1
            known_load_s += obs.load_duration_ns / 1e9
        if obs.total_duration_ns is not None:
            total_dur_covered += 1
            known_total_dur_s += obs.total_duration_ns / 1e9

    engine_durations = EngineDurationSummary(
        total_attempts=total_attempts,
        compute_covered_attempts=compute_covered,
        load_covered_attempts=load_covered,
        total_duration_covered_attempts=total_dur_covered,
        engine_compute_seconds=known_compute_s if (total_attempts > 0 and compute_covered == total_attempts) else None,
        known_engine_compute_seconds=known_compute_s,
        engine_load_seconds=known_load_s if (total_attempts > 0 and load_covered == total_attempts) else None,
        known_engine_load_seconds=known_load_s,
        engine_total_seconds=known_total_dur_s if (total_attempts > 0 and total_dur_covered == total_attempts) else None,
        known_engine_total_seconds=known_total_dur_s,
    )

    sorted_sources = tuple(sorted(sources))
    source_uniform = len(sorted_sources) <= 1
    single_source = sorted_sources[0] if len(sorted_sources) == 1 else None
    coverage_complete = total_attempts > 0 and missing_count == 0 and source_uniform

    if total_attempts == 0:
        cost_status: Literal[
            "complete",
            "missing_tariff",
            "incomplete_gpu_measurements",
            "mixed_gpu_sources",
            "no_observations",
        ] = "no_observations"
        total_gpu_s: float | None = None
        total_gpu_h: float | None = None
        known_cost: float | None = None
        total_cost: float | None = None
        uniq_reasons: tuple[str, ...] = ("no_candidate_observations",)
    elif not source_uniform:
        cost_status = "mixed_gpu_sources"
        total_gpu_s = None
        total_gpu_h = None
        known_cost = None
        total_cost = None
        uniq_reasons = tuple(sorted(set(missing_reasons) | {"mixed_gpu_measurement_sources"}))
    elif missing_count > 0:
        cost_status = "incomplete_gpu_measurements"
        total_gpu_s = None
        total_gpu_h = None
        known_cost = (known_gpu_s * rate / 3600.0) if (measured_count > 0 and rate is not None) else None
        total_cost = None
        reasons_set = set(missing_reasons)
        if rate is None:
            reasons_set.add("missing_tariff")
        uniq_reasons = tuple(sorted(reasons_set))
    elif rate is None:
        cost_status = "missing_tariff"
        total_gpu_s = known_gpu_s
        total_gpu_h = known_gpu_s / 3600.0
        known_cost = None
        total_cost = None
        uniq_reasons = ("missing_tariff",)
    else:
        cost_status = "complete"
        total_gpu_s = known_gpu_s
        total_gpu_h = known_gpu_s / 3600.0
        known_cost = known_gpu_s * rate / 3600.0
        total_cost = known_cost
        uniq_reasons = ()

    return GpuCostReport(
        total_attempts=total_attempts,
        measured_count=measured_count,
        missing_count=missing_count,
        excluded_fixture_count=excluded_fixtures,
        coverage_complete=coverage_complete,
        coverage_label=f"{measured_count}/{total_attempts}",
        gpu_measurement_source=single_source,
        observed_gpu_sources=sorted_sources,
        gpu_source_uniform=source_uniform,
        known_gpu_seconds=known_gpu_s,
        total_gpu_seconds=total_gpu_s,
        total_gpu_hours=total_gpu_h,
        hourly_rate_usd=rate,
        currency=currency,
        rate_source=rate_source if rate is not None else None,
        known_cost_usd=known_cost,
        total_cost_usd=total_cost,
        cost_status=cost_status,
        missing_reasons=uniq_reasons,
        engine_durations=engine_durations,
    )


# ---------------------------------------------------------------------------
# Subsystem D: I-5 Stand Provenance, Series Integrity & Two-Cycle Comparability
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StandProvenanceSummary:
    """Structured I-5 stand verification provenance loaded from ``models/inference/stand_reports/``."""

    candidate_id: str
    display_name: str
    model_tag: str
    run_id: str | None
    compatible: bool
    incompatibility_reasons: tuple[str, ...]
    ollama_version: str | None
    runtime_tag_digest: str | None
    build_hash: str | None
    gguf_sha256: str | None
    gguf_sha256_verified: bool
    modelfile_path: str | None
    modelfile_sha256: str | None
    renderer_name: str | None
    parser_name: str | None
    serving_context_length: int | None
    thinking_values: tuple[Any, ...]
    named_think_low_supported: bool
    orchestrator_thinking_retention_passed: bool
    vram_used_gib: float | None
    vram_total_gib: float | None
    full_vram_fit: bool | None
    gpu_name: str | None
    short_elapsed_s: float | None
    boundary_57344_elapsed_s: float | None
    calibration_closed: bool
    calibration_diagnostic_only: bool
    i10_executed: bool
    i10_passed: bool | None
    source_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_stand_provenance(
    source: Path | str | Mapping[str, Any],
    *,
    candidate_id: str | None = None,
) -> StandProvenanceSummary:
    """Load persisted I-5 stand verification provenance from JSON path or parsed mapping."""
    source_path: str | None = None
    if isinstance(source, (Path, str)):
        p = Path(source)
        source_path = str(p)
        raw_doc: Mapping[str, Any] = json.loads(p.read_text(encoding="utf-8"))
    elif isinstance(source, Mapping):
        raw_doc = source
    else:
        raise TypeError(f"Unsupported stand provenance source: {type(source).__name__}")

    # Support combined stand_verification_report.json with top-level "candidates" dict
    if "candidates" in raw_doc and isinstance(raw_doc["candidates"], Mapping):
        cands = raw_doc["candidates"]
        if candidate_id is None:
            raise ValueError("candidate_id is required when loading a multi-candidate stand report.")
        if candidate_id not in cands:
            raise KeyError(f"Candidate {candidate_id!r} not found in stand report.")
        doc: Mapping[str, Any] = cands[candidate_id]
    else:
        doc = raw_doc

    ident = _as_mapping(doc.get("identity"))
    named_low = _as_mapping(doc.get("named_think_low"))
    orch_ret = _as_mapping(doc.get("orchestrator_thinking_retention"))
    i10 = _as_mapping(doc.get("i10"))

    # Calibration may live under top-level "calibration" (compatible) or "diagnostic_probes" (diagnostic-only)
    raw_cal = doc.get("calibration")
    cal: Mapping[str, Any] | None = raw_cal if isinstance(raw_cal, Mapping) else None
    cal_diag_only = False
    if cal is None:
        dp = _as_mapping(doc.get("diagnostic_probes"))
        cand_cal = dp.get("calibration_and_vram_think_true") or dp.get("calibration")
        if isinstance(cand_cal, Mapping):
            cal = cand_cal
            cal_diag_only = True

    cal_cases = _as_mapping(cal.get("cases")) if cal is not None else {}
    short_case = _as_mapping(cal_cases.get("short"))
    b57_case = _as_mapping(cal_cases.get("boundary_ok_57344"))

    def _case_elapsed_s(case: Mapping[str, Any]) -> float | None:
        gm = case.get("generation_measurement")
        if isinstance(gm, Mapping) and _is_non_neg_number(gm.get("client_elapsed_ns")):
            return float(gm["client_elapsed_ns"]) / 1e9
        return None

    # Extract VRAM from ollama_ps (prefers boundary_ok_57344 or short)
    ps_block: Mapping[str, Any] = {}
    for case in (b57_case, short_case):
        if isinstance(case.get("ollama_ps"), Mapping) and case["ollama_ps"].get("size_vram_bytes"):
            ps_block = case["ollama_ps"]
            break
    gpu_probe: Mapping[str, Any] = {}
    for case in (b57_case, short_case):
        if isinstance(case.get("gpu_probe"), Mapping) and case["gpu_probe"].get("gpu_name"):
            gpu_probe = case["gpu_probe"]
            break
    if not gpu_probe and isinstance(ident.get("host_probe"), Mapping):
        gpu_probe = ident["host_probe"]

    vram_used_gib: float | None = None
    if _is_non_neg_number(ps_block.get("size_vram_bytes")):
        vram_used_gib = round(float(ps_block["size_vram_bytes"]) / (1024**3), 2)
    vram_total_gib: float | None = None
    if _is_non_neg_number(gpu_probe.get("gpu_memory_total_mib")):
        vram_total_gib = round(float(gpu_probe["gpu_memory_total_mib"]) / 1024.0, 2)
    elif _is_non_neg_number(ps_block.get("size_bytes")):
        vram_total_gib = round(float(ps_block["size_bytes"]) / (1024**3), 2)

    thinking_show = _as_mapping(ident.get("thinking_show"))
    thinking_vals = tuple(thinking_show.get("values") or named_low.get("show_thinking_values") or ())

    return StandProvenanceSummary(
        candidate_id=str(doc.get("candidate_id") or ident.get("candidate_id") or "unknown"),
        display_name=str(ident.get("display_name") or doc.get("candidate_id") or "unknown"),
        model_tag=str(doc.get("model_tag") or ident.get("model_tag") or "unknown"),
        run_id=_optional_str(doc.get("run_id")),
        compatible=bool(doc.get("compatible", False)),
        incompatibility_reasons=tuple(str(r) for r in (doc.get("incompatibility_reasons") or ())),
        ollama_version=_optional_str(ident.get("ollama_version")),
        runtime_tag_digest=_optional_str(ident.get("runtime_tag_digest")),
        build_hash=_optional_str(ident.get("build_hash") or ident.get("model_hash")),
        gguf_sha256=_optional_str(ident.get("observed_ssh_gguf_sha256") or ident.get("expected_gguf_sha256")),
        gguf_sha256_verified=bool(ident.get("gguf_identity_ok", False)),
        modelfile_path=_optional_str(ident.get("modelfile_path")),
        modelfile_sha256=_optional_str(ident.get("modelfile_sha256")),
        renderer_name=_optional_str(ident.get("actual_renderer") or ident.get("expected_renderer")),
        parser_name=_optional_str(ident.get("actual_parser")),
        serving_context_length=(
            int(ident["serving_context_length"])
            if _is_non_neg_int(ident.get("serving_context_length"))
            else None
        ),
        thinking_values=thinking_vals,
        named_think_low_supported=bool(named_low.get("supported", False)),
        orchestrator_thinking_retention_passed=bool(orch_ret.get("all_cases_passed", False)),
        vram_used_gib=vram_used_gib,
        vram_total_gib=vram_total_gib,
        full_vram_fit=bool(ps_block["full_vram_fit"]) if "full_vram_fit" in ps_block else None,
        gpu_name=_optional_str(gpu_probe.get("gpu_name")),
        short_elapsed_s=_case_elapsed_s(short_case),
        boundary_57344_elapsed_s=_case_elapsed_s(b57_case),
        calibration_closed=bool(cal.get("calibration_closed", False)) if isinstance(cal, Mapping) else False,
        calibration_diagnostic_only=bool(
            cal_diag_only or (isinstance(cal, Mapping) and cal.get("diagnostic_only", False))
        ),
        i10_executed=bool(i10.get("executed", False)),
        i10_passed=bool(i10["passed"]) if "passed" in i10 and i10["passed"] is not None else None,
        source_path=source_path,
    )


@dataclass(frozen=True)
class EvalCycleData:
    """In-memory representation of one ``runs/<id>/`` evaluation cycle."""

    run_id: str
    manifest: dict[str, Any]
    observations: tuple[dict[str, Any], ...]
    summary: dict[str, Any]
    run_dir: str | None = None
    stand_provenance: StandProvenanceSummary | None = None
    is_diagnostic_only: bool = False
    diagnostic_reason: str | None = None


def load_eval_cycle(
    run_dir: Path | str,
    *,
    stand_report: Path | str | Mapping[str, Any] | StandProvenanceSummary | None = None,
    is_diagnostic_only: bool | None = None,
    diagnostic_reason: str | None = None,
) -> EvalCycleData:
    """Load ``manifest.json``, ``observations.jsonl``, and ``summary.json`` from ``runs/<id>/``."""
    root = Path(run_dir)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    obs_path = root / "observations.jsonl"
    observations: list[dict[str, Any]] = []
    if obs_path.is_file():
        for line in obs_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                observations.append(json.loads(line))
    summary_path = root / "summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else {}
    run_id = str(manifest.get("run_id") or root.name)

    prov: StandProvenanceSummary | None = None
    if isinstance(stand_report, StandProvenanceSummary):
        prov = stand_report
    elif stand_report is not None:
        model_meta = manifest.get("model") if isinstance(manifest.get("model"), Mapping) else {}
        cand_id = _optional_str(model_meta.get("candidate_id"))
        prov = load_stand_provenance(stand_report, candidate_id=cand_id)

    inferred_diag = bool(is_diagnostic_only) if is_diagnostic_only is not None else (
        (prov is not None and not prov.compatible)
        or bool(manifest.get("diagnostic_only", False))
    )
    eff_diag_reason = diagnostic_reason
    if inferred_diag and eff_diag_reason is None:
        if prov is not None and prov.incompatibility_reasons:
            eff_diag_reason = "; ".join(prov.incompatibility_reasons)
        else:
            eff_diag_reason = _optional_str(manifest.get("diagnostic_reason")) or "non_canonical_diagnostic_series"

    return EvalCycleData(
        run_id=run_id,
        manifest=dict(manifest),
        observations=tuple(observations),
        summary=dict(summary),
        run_dir=str(root),
        stand_provenance=prov,
        is_diagnostic_only=inferred_diag,
        diagnostic_reason=eff_diag_reason,
    )


@dataclass(frozen=True)
class SeriesIntegrityViolation:
    """Concrete build/configuration drift detected inside a single evaluation series."""

    field: str
    expected: Any
    observed: Any
    location: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SeriesIntegrityReport:
    """Validation result proving whether a single series has one uniform build configuration."""

    run_id: str
    series_valid: bool
    fit_for_comparison: bool
    canonical_compatible: bool
    is_diagnostic_only: bool
    diagnostic_reason: str | None
    expected_build_fingerprint: dict[str, Any]
    violations: tuple[SeriesIntegrityViolation, ...]
    scripted_model_observations_excluded: int
    handle_fixture_observations_retained: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "series_valid": self.series_valid,
            "fit_for_comparison": self.fit_for_comparison,
            "canonical_compatible": self.canonical_compatible,
            "is_diagnostic_only": self.is_diagnostic_only,
            "diagnostic_reason": self.diagnostic_reason,
            "expected_build_fingerprint": dict(self.expected_build_fingerprint),
            "violations": [v.to_dict() for v in self.violations],
            "scripted_model_observations_excluded": self.scripted_model_observations_excluded,
            "handle_fixture_observations_retained": self.handle_fixture_observations_retained,
        }


def _extract_model_fingerprint(model_block: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(model_block, Mapping):
        return {}
    params_raw = _as_mapping(model_block.get("parameters"))
    params = {k: params_raw[k] for k in _BUILD_PARAM_KEYS if k in params_raw and params_raw[k] is not None}
    fp: dict[str, Any] = {}
    for key, aliases in (
        ("model_tag", ("model_tag", "model")),
        ("runtime_tag_digest", ("runtime_tag_digest", "digest")),
        ("model_hash", ("model_hash", "build_hash")),
        ("gguf_sha256", ("gguf_sha256", "expected_gguf_sha256")),
        ("modelfile_sha256", ("modelfile_sha256",)),
        ("ollama_version", ("ollama_version",)),
        ("renderer_name", ("renderer_name",)),
    ):
        for alias in aliases:
            val = _optional_str(model_block.get(alias))
            if val is not None:
                fp[key] = val
                break
    if params:
        fp["parameters"] = params
    return fp


def _iter_cycle_events(cycle: EvalCycleData) -> list[BaselineEvent]:
    events: list[BaselineEvent] = []
    idx = 0
    for rec in cycle.observations:
        raw_evs = rec.get("new_events")
        if raw_evs is None:
            raw_evs = rec.get("events") or ()
        for ev_raw in raw_evs:
            if not isinstance(ev_raw, Mapping):
                continue
            enriched = dict(ev_raw)
            if "scope_id" not in enriched and "session_id" not in enriched and rec.get("session_id"):
                enriched["session_id"] = rec["session_id"]
            for meta_key in ("test_id", "test_hash", "variant", "repeat"):
                if meta_key not in enriched and meta_key in rec:
                    enriched[meta_key] = rec[meta_key]
            events.append(normalize_baseline_event(enriched, default_index=idx))
            idx += 1
    return events


def validate_series_integrity(cycle: EvalCycleData) -> SeriesIntegrityReport:
    """Detect mid-series digest/hash/weights/Modelfile/Ollama/parameter drift (I-6 Row 4)."""
    manifest_model = cycle.manifest.get("model") if isinstance(cycle.manifest.get("model"), Mapping) else {}
    baseline_fp = _extract_model_fingerprint(manifest_model)
    violations: list[SeriesIntegrityViolation] = []

    scripted_excluded = 0
    handle_fixtures_retained = 0

    def _check_field(field_name: str, observed: Any, location: str) -> None:
        if observed is None:
            return
        if field_name not in baseline_fp:
            baseline_fp[field_name] = observed
            return
        expected = baseline_fp[field_name]
        if expected != observed:
            violations.append(
                SeriesIntegrityViolation(
                    field=field_name,
                    expected=expected,
                    observed=observed,
                    location=location,
                )
            )

    def _check_params(obs_params: Mapping[str, Any], location: str) -> None:
        if not obs_params:
            return
        base_params = baseline_fp.setdefault("parameters", {})
        for k in _BUILD_PARAM_KEYS:
            if k not in obs_params or obs_params[k] is None:
                continue
            val = obs_params[k]
            if k not in base_params:
                base_params[k] = val
            elif base_params[k] != val:
                violations.append(
                    SeriesIntegrityViolation(
                        field=f"parameters.{k}",
                        expected=base_params[k],
                        observed=val,
                        location=location,
                    )
                )

    for idx, rec in enumerate(cycle.observations):
        loc = f"observation[{idx}]:{rec.get('test_id')}:{rec.get('variant')}#r{rec.get('repeat')}"
        obs_model = rec.get("model") if isinstance(rec.get("model"), Mapping) else None
        if obs_model is not None and not bool(rec.get("is_scripted_model", False)):
            obs_fp = _extract_model_fingerprint(obs_model)
            for k, v in obs_fp.items():
                if k == "parameters" and isinstance(v, Mapping):
                    _check_params(v, loc)
                else:
                    _check_field(k, v, loc)
        for direct_field, aliases in (
            ("runtime_tag_digest", ("runtime_tag_digest", "digest")),
            ("model_hash", ("model_hash", "build_hash")),
            ("gguf_sha256", ("gguf_sha256",)),
            ("modelfile_sha256", ("modelfile_sha256",)),
            ("ollama_version", ("ollama_version",)),
        ):
            for alias in aliases:
                if rec.get(alias) is not None and not bool(rec.get("is_scripted_model", False)):
                    _check_field(direct_field, _optional_str(rec[alias]), loc)
                    break

        raw_evs = rec.get("new_events")
        if raw_evs is None:
            raw_evs = rec.get("events") or ()
        for ev_i, raw_ev in enumerate(raw_evs):
            if not isinstance(raw_ev, Mapping):
                continue
            ev = normalize_baseline_event(raw_ev, default_index=ev_i)
            ev_loc = f"{loc}:event[{ev.event_id}]"
            if ev.kind == "tool.finished" and ev.is_fixture:
                if isinstance(ev.payload.get("name"), str) and "." in str(ev.payload["name"]):
                    handle_fixtures_retained += 1
                continue
            if ev.kind not in ("model.started", "model.finished"):
                continue
            if ev.is_fixture:
                scripted_excluded += 1
                continue
            p = ev.payload
            _check_field("model_tag", _optional_str(p.get("model_tag") or p.get("model")), ev_loc)
            _check_field("runtime_tag_digest", _optional_str(p.get("runtime_tag_digest") or p.get("digest")), ev_loc)
            _check_field("model_hash", _optional_str(p.get("model_hash") or p.get("build_hash")), ev_loc)
            _check_field("gguf_sha256", _optional_str(p.get("gguf_sha256")), ev_loc)
            _check_field("modelfile_sha256", _optional_str(p.get("modelfile_sha256")), ev_loc)
            _check_field("ollama_version", _optional_str(p.get("ollama_version")), ev_loc)
            if isinstance(p.get("parameters"), Mapping):
                _check_params(p["parameters"], ev_loc)

    series_valid = len(violations) == 0
    canonical_compatible = not cycle.is_diagnostic_only
    if cycle.stand_provenance is not None and not cycle.stand_provenance.compatible:
        canonical_compatible = False

    return SeriesIntegrityReport(
        run_id=cycle.run_id,
        series_valid=series_valid,
        fit_for_comparison=series_valid,
        canonical_compatible=canonical_compatible,
        is_diagnostic_only=cycle.is_diagnostic_only or (not canonical_compatible),
        diagnostic_reason=cycle.diagnostic_reason
        or (
            "; ".join(cycle.stand_provenance.incompatibility_reasons)
            if cycle.stand_provenance is not None and cycle.stand_provenance.incompatibility_reasons
            else None
        ),
        expected_build_fingerprint=baseline_fp,
        violations=tuple(violations),
        scripted_model_observations_excluded=scripted_excluded,
        handle_fixture_observations_retained=handle_fixtures_retained,
    )


@dataclass(frozen=True)
class ComparableKey:
    """Common ``(test_id, test_hash, variant, repeat, seed)`` unit present in both cycles."""

    test_id: str
    test_hash: str
    variant: str
    repeat: int
    seed: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ComparisonExclusion:
    """Explicit exclusion entry for an uncomparable observation key or metric."""

    scope: Literal["observation_key", "metric", "series"]
    key: str
    metric: str | None
    reason: str
    cycle_a_value: Any = None
    cycle_b_value: Any = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RegressionSignal:
    """§7.3 regression signal — ALWAYS team review only, NEVER automatic rollback."""

    metric: str
    drop_gt_5pp: bool
    below_31_alert: bool
    value_a: float | None
    value_b: float | None
    delta_pp: float | None
    absolute_alert_threshold: float | None
    signal_action: Literal["signal_for_team_review"] = "signal_for_team_review"
    auto_rollback: Literal[False] = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MetricComparisonRow:
    """Per-metric comparable intersection share, full-portion share, delta & §3.1/§7.3 status."""

    metric: str
    category: Literal["primary_rb", "primary_judge", "format", "e2e", "diagnostic"]
    comparable: bool
    exclusion_reason: str | None
    numerator_a: int
    denominator_a: int
    value_a: float | None
    numerator_b: int
    denominator_b: int
    value_b: float | None
    full_value_a: float | None
    full_value_b: float | None
    delta_pp: float | None
    target: float | None
    absolute_alert: float | None
    meets_target_a: bool | None
    meets_target_b: bool | None
    drop_gt_5pp: bool
    below_31_alert_b: bool
    regression_signal: bool
    signal_action: Literal["none", "signal_for_team_review"]
    auto_rollback: Literal[False] = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CandidateBaselineSummary:
    """Complete single-cycle baseline report (I11 latencies, GPU cost, format, metrics & integrity)."""

    run_id: str
    candidate_id: str
    display_name: str
    model_tag: str
    canonical_compatible: bool
    is_diagnostic_only: bool
    diagnostic_reason: str | None
    integrity: SeriesIntegrityReport
    call_accounting: ModelCallAccounting
    latency: BaselineLatencyReport
    gpu_cost: GpuCostReport
    primary_metrics: dict[str, dict[str, Any]]
    format_metrics: dict[str, dict[str, Any]]
    e2e_metrics: dict[str, dict[str, Any]]
    diagnostic_metrics: dict[str, dict[str, Any]]
    system_outcomes: dict[str, Any]
    role_prompt_hashes: dict[str, str]
    stand_provenance: StandProvenanceSummary | None = None
    run_dir: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "run_dir": self.run_dir,
            "candidate_id": self.candidate_id,
            "display_name": self.display_name,
            "model_tag": self.model_tag,
            "canonical_compatible": self.canonical_compatible,
            "is_diagnostic_only": self.is_diagnostic_only,
            "diagnostic_reason": self.diagnostic_reason,
            "integrity": self.integrity.to_dict(),
            "call_accounting": self.call_accounting.to_dict(),
            "latency": self.latency.to_dict(),
            "gpu_cost": self.gpu_cost.to_dict(),
            "primary_metrics": dict(self.primary_metrics),
            "format_metrics": dict(self.format_metrics),
            "e2e_metrics": dict(self.e2e_metrics),
            "diagnostic_metrics": dict(self.diagnostic_metrics),
            "system_outcomes": dict(self.system_outcomes),
            "role_prompt_hashes": dict(self.role_prompt_hashes),
            "stand_provenance": self.stand_provenance.to_dict() if self.stand_provenance else None,
        }


def analyze_eval_cycle(
    cycle: EvalCycleData,
    *,
    hourly_rate_usd: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    currency: str = DEFAULT_GPU_RATE_CURRENCY,
    rate_source: str | None = DEFAULT_GPU_RATE_SOURCE,
) -> CandidateBaselineSummary:
    """Produce a complete I11/I12 single-cycle summary from ``EvalCycleData``."""
    integrity = validate_series_integrity(cycle)
    events = _iter_cycle_events(cycle)
    accounting = summarize_model_calls(events)
    latency = compute_baseline_latency(events)
    gpu_cost = compute_gpu_cost(
        events,
        hourly_rate_usd=hourly_rate_usd,
        currency=currency,
        rate_source=rate_source,
    )

    model_block = _as_mapping(cycle.manifest.get("model"))
    prov = cycle.stand_provenance
    candidate_id = str(
        model_block.get("candidate_id")
        or (prov.candidate_id if prov is not None else None)
        or cycle.run_id
    )
    display_name = str(
        model_block.get("display_name")
        or (prov.display_name if prov is not None else None)
        or candidate_id
    )
    model_tag = str(
        model_block.get("model_tag")
        or model_block.get("model")
        or (prov.model_tag if prov is not None else None)
        or candidate_id
    )

    summary = cycle.summary
    primary_metrics = dict(summary.get("primary_metrics") or {})
    e2e_metrics = dict(summary.get("e2e_metrics") or {})
    diagnostic_metrics = dict(summary.get("diagnostic_metrics") or {})
    system_outcomes = dict(
        summary.get("system")
        or {
            "total": 0,
            "passed": 0,
            "failed": 0,
            "incomplete": 0,
            "release_blocked": False,
            "release_incomplete": False,
            "outcomes": [],
        }
    )

    # Prefer summary format_metrics when provided, supplemented by event-level call accounting
    raw_fmt = dict(summary.get("format_metrics") or {})
    if not raw_fmt and accounting.candidate_format.denominator > 0:
        cf = accounting.candidate_format
        raw_fmt = {
            "fmt-json": {
                "numerator": cf.fmt_json_numerator,
                "denominator": cf.denominator,
                "value": cf.fmt_json_value,
                "evaluated": cf.evaluated,
                "incomplete": cf.incomplete,
                "target": 0.99,
                "absolute_alert": 0.97,
            },
            "fmt-schema": {
                "numerator": cf.fmt_schema_numerator,
                "denominator": cf.denominator,
                "value": cf.fmt_schema_value,
                "evaluated": cf.evaluated,
                "incomplete": cf.incomplete,
                "target": 0.99,
                "absolute_alert": 0.97,
            },
            "tool-call-validity": {
                "numerator": cf.tool_call_valid_numerator,
                "denominator": cf.denominator,
                "value": cf.tool_call_valid_value,
                "evaluated": cf.evaluated,
                "incomplete": cf.incomplete,
                "target": 0.99,
                "absolute_alert": 0.97,
            },
        }
    elif "tool-call-validity" not in raw_fmt and accounting.candidate_format.denominator > 0:
        cf = accounting.candidate_format
        raw_fmt["tool-call-validity"] = {
            "numerator": cf.tool_call_valid_numerator,
            "denominator": cf.denominator,
            "value": cf.tool_call_valid_value,
            "evaluated": cf.evaluated,
            "incomplete": cf.incomplete,
            "target": 0.99,
            "absolute_alert": 0.97,
        }

    prompt_hashes = dict(cycle.manifest.get("role_prompt_hashes") or {})

    return CandidateBaselineSummary(
        run_id=cycle.run_id,
        run_dir=cycle.run_dir,
        candidate_id=candidate_id,
        display_name=display_name,
        model_tag=model_tag,
        canonical_compatible=integrity.canonical_compatible,
        is_diagnostic_only=integrity.is_diagnostic_only,
        diagnostic_reason=integrity.diagnostic_reason,
        integrity=integrity,
        call_accounting=accounting,
        latency=latency,
        gpu_cost=gpu_cost,
        primary_metrics=primary_metrics,
        format_metrics=raw_fmt,
        e2e_metrics=e2e_metrics,
        diagnostic_metrics=diagnostic_metrics,
        system_outcomes=system_outcomes,
        role_prompt_hashes=prompt_hashes,
        stand_provenance=prov,
    )


@dataclass(frozen=True)
class CycleComparisonReport:
    """Two-cycle comparability validation, intersection shares, exclusions & §7.3 signals."""

    cycle_a_id: str
    cycle_b_id: str
    comparable: bool
    canonical_pair: bool
    incompatibility_reasons: tuple[str, ...]
    series_a: SeriesIntegrityReport
    series_b: SeriesIntegrityReport
    summary_a: CandidateBaselineSummary
    summary_b: CandidateBaselineSummary
    prompt_hashes_match: bool
    differing_prompt_roles: tuple[str, ...]
    gpu_source_compatible: bool
    gpu_source_a: str | None
    gpu_source_b: str | None
    judge_config_compatible: bool
    judge_mismatch_reasons: tuple[str, ...]
    comparable_keys: tuple[ComparableKey, ...]
    excluded_items: tuple[ComparisonExclusion, ...]
    metric_comparisons: dict[str, MetricComparisonRow]
    regression_signals: tuple[RegressionSignal, ...]
    auto_rollback: Literal[False] = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "cycle_a_id": self.cycle_a_id,
            "cycle_b_id": self.cycle_b_id,
            "comparable": self.comparable,
            "canonical_pair": self.canonical_pair,
            "incompatibility_reasons": list(self.incompatibility_reasons),
            "series_a": self.series_a.to_dict(),
            "series_b": self.series_b.to_dict(),
            "prompt_hashes_match": self.prompt_hashes_match,
            "differing_prompt_roles": list(self.differing_prompt_roles),
            "gpu_source_compatible": self.gpu_source_compatible,
            "gpu_source_a": self.gpu_source_a,
            "gpu_source_b": self.gpu_source_b,
            "judge_config_compatible": self.judge_config_compatible,
            "judge_mismatch_reasons": list(self.judge_mismatch_reasons),
            "comparable_count": len(self.comparable_keys),
            "comparable_keys": [k.to_dict() for k in self.comparable_keys],
            "excluded_count": len(self.excluded_items),
            "excluded_items": [e.to_dict() for e in self.excluded_items],
            "metric_comparisons": {k: v.to_dict() for k, v in self.metric_comparisons.items()},
            "regression_signals": [s.to_dict() for s in self.regression_signals],
            "auto_rollback": False,
        }


def _extract_judge_cfg(manifest: Mapping[str, Any]) -> dict[str, Any]:
    raw = manifest.get("judge")
    if not isinstance(raw, Mapping):
        return {}
    flags_raw = raw.get("normalized_flags") or raw.get("execution_flags") or raw.get("flags") or ()
    return {
        "provider": raw.get("provider"),
        "codex_cli_version": raw.get("codex_cli_version"),
        "model": raw.get("model"),
        "model_reasoning_effort": raw.get("model_reasoning_effort"),
        "normalized_flags": normalize_judge_flags(flags_raw) if isinstance(flags_raw, Sequence) and not isinstance(flags_raw, str) else (),
        "instruction_sha256": raw.get("instruction_sha256") or raw.get("judge_instruction_hash"),
        "rubric_hashes": dict(raw.get("rubric_hashes") or {}),
    }


def _aggregate_statuses_mandatory(statuses: Sequence[str]) -> Literal["pass", "fail", "incomplete"]:
    if not statuses:
        return "incomplete"
    if any(s == "fail" for s in statuses):
        return "fail"
    if any(s == "incomplete" for s in statuses):
        return "incomplete"
    return "pass"


def _compute_metric_share_from_records(
    records: Sequence[Mapping[str, Any]],
    metric: str,
) -> tuple[int, int, float | None, int]:
    """Recompute ``(numerator, denominator, value, incomplete)`` per ``(test_id, repeat)`` unit."""
    by_unit: dict[tuple[str, int], dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for rec in records:
        tid = str(rec.get("test_id") or "")
        var = str(rec.get("variant") or "default")
        rep = int(rec.get("repeat") or 1)
        for mo in rec.get("metric_observations") or ():
            if not isinstance(mo, Mapping):
                continue
            if mo.get("is_e2e_diagnostic_link"):
                continue
            if str(mo.get("metric")) == metric:
                by_unit[(tid, rep)][var].append(str(mo.get("status") or "incomplete"))

    if not by_unit:
        return (0, 0, None, 0)

    passed = 0
    incomplete = 0
    for unit_vars in by_unit.values():
        var_outcomes = [_aggregate_statuses_mandatory(st) for st in unit_vars.values()]
        overall = _aggregate_statuses_mandatory(var_outcomes)
        if overall == "pass":
            passed += 1
        elif overall == "incomplete":
            incomplete += 1

    denom = len(by_unit)
    val = (passed / denom) if (denom > 0 and incomplete == 0) else None
    return (passed, denom, val, incomplete)


def _metric_category_for_comparison(metric: str) -> Literal["primary_rb", "primary_judge", "format", "e2e", "diagnostic"]:
    if metric in DIAGNOSTIC_METRIC_NAMES:
        return "diagnostic"
    if metric in ("fmt-json", "fmt-schema", "tool-call-validity"):
        return "format"
    if metric in ("e2e", "e2e-expected-state"):
        return "e2e"
    if metric.startswith("judge-"):
        return "primary_judge"
    return "primary_rb"


def _extract_summary_metric_value(summary: Mapping[str, Any], metric: str) -> float | None:
    for section in ("primary_metrics", "format_metrics", "e2e_metrics", "diagnostic_metrics"):
        sec = summary.get(section)
        if isinstance(sec, Mapping) and metric in sec and isinstance(sec[metric], Mapping):
            val = sec[metric].get("value")
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                return float(val)
    return None


def _compute_regression_flags(
    metric: str,
    category: str,
    value_a: float | None,
    value_b: float | None,
) -> tuple[float | None, bool, bool, bool]:
    """Apply §7.3 strict >5 pp drop and §3.1 strict <alert threshold rules (diagnostic exempt)."""
    delta_pp: float | None = None
    if category == "diagnostic":
        if value_a is not None and value_b is not None:
            delta_pp = (value_b - value_a) * 100.0
        return (delta_pp, False, False, False)

    thresh = PRIMARY_METRIC_THRESHOLDS.get(metric)
    abs_alert = thresh["absolute_alert"] if thresh else None
    drop_gt_5pp = False
    if value_a is not None and value_b is not None:
        delta_pp = (value_b - value_a) * 100.0
        drop_pp = round((value_a - value_b) * 100.0, 9)
        drop_gt_5pp = drop_pp > REGRESSION_DROP_PP_THRESHOLD

    below_31 = False
    if value_b is not None and abs_alert is not None:
        below_31 = round(value_b, 12) < round(abs_alert, 12)

    return (delta_pp, drop_gt_5pp, below_31, drop_gt_5pp or below_31)


def compare_eval_cycles(
    cycle_a: EvalCycleData,
    cycle_b: EvalCycleData,
    *,
    hourly_rate_usd: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    currency: str = DEFAULT_GPU_RATE_CURRENCY,
    rate_source: str | None = DEFAULT_GPU_RATE_SOURCE,
) -> CycleComparisonReport:
    """Validate comparability of two ``runs/<id>/`` cycles and compute intersection metrics & signals."""
    summary_a = analyze_eval_cycle(
        cycle_a,
        hourly_rate_usd=hourly_rate_usd,
        currency=currency,
        rate_source=rate_source,
    )
    summary_b = analyze_eval_cycle(
        cycle_b,
        hourly_rate_usd=hourly_rate_usd,
        currency=currency,
        rate_source=rate_source,
    )
    series_a = summary_a.integrity
    series_b = summary_b.integrity

    incompat_reasons: list[str] = []
    exclusions: list[ComparisonExclusion] = []

    if not series_a.series_valid:
        incompat_reasons.append(f"mixed_configuration_series_a:{cycle_a.run_id}")
        exclusions.append(
            ComparisonExclusion(
                scope="series",
                key=cycle_a.run_id,
                metric=None,
                reason="mixed_configuration_series",
                cycle_a_value=[v.to_dict() for v in series_a.violations],
            )
        )
    if not series_b.series_valid:
        incompat_reasons.append(f"mixed_configuration_series_b:{cycle_b.run_id}")
        exclusions.append(
            ComparisonExclusion(
                scope="series",
                key=cycle_b.run_id,
                metric=None,
                reason="mixed_configuration_series",
                cycle_b_value=[v.to_dict() for v in series_b.violations],
            )
        )

    # Role prompt hashes parity
    prompts_a = dict(cycle_a.manifest.get("role_prompt_hashes") or {})
    prompts_b = dict(cycle_b.manifest.get("role_prompt_hashes") or {})
    all_roles = sorted(set(prompts_a.keys()) | set(prompts_b.keys()))
    differing_roles = tuple(r for r in all_roles if prompts_a.get(r) != prompts_b.get(r))
    prompt_hashes_match = len(differing_roles) == 0
    if not prompt_hashes_match:
        incompat_reasons.append(f"prompt_hash_mismatch:{','.join(differing_roles)}")

    # Invariant 6: GPU measurement source uniformity across compared builds
    gpu_src_a = summary_a.gpu_cost.gpu_measurement_source
    gpu_src_b = summary_b.gpu_cost.gpu_measurement_source
    gpu_source_compat = True
    if not summary_a.gpu_cost.gpu_source_uniform or not summary_b.gpu_cost.gpu_source_uniform:
        gpu_source_compat = False
        incompat_reasons.append("mixed_gpu_measurement_sources")
    elif gpu_src_a is not None and gpu_src_b is not None and gpu_src_a != gpu_src_b:
        gpu_source_compat = False
        incompat_reasons.append(f"incompatible_gpu_measurement_source:{gpu_src_a}!={gpu_src_b}")

    # Judge configuration comparability (5-part RD-001 + instruction_sha256 + per-rubric hash)
    judge_a = _extract_judge_cfg(cycle_a.manifest)
    judge_b = _extract_judge_cfg(cycle_b.manifest)
    judge_mismatches: list[str] = []
    for jkey in (
        "provider",
        "codex_cli_version",
        "model",
        "model_reasoning_effort",
        "normalized_flags",
        "instruction_sha256",
    ):
        if judge_a.get(jkey) != judge_b.get(jkey):
            judge_mismatches.append(f"judge_{jkey}_mismatch")
    judge_config_compat = len(judge_mismatches) == 0

    # Index observation records by (test_id, variant, repeat)
    obs_a_map: dict[tuple[str, str, int], dict[str, Any]] = {}
    obs_b_map: dict[tuple[str, str, int], dict[str, Any]] = {}
    for rec in cycle_a.observations:
        if rec.get("kind") == "system":
            continue
        obs_a_map[(str(rec.get("test_id") or ""), str(rec.get("variant") or "default"), int(rec.get("repeat") or 1))] = rec
    for rec in cycle_b.observations:
        if rec.get("kind") == "system":
            continue
        obs_b_map[(str(rec.get("test_id") or ""), str(rec.get("variant") or "default"), int(rec.get("repeat") or 1))] = rec

    manifest_seeds_a = _as_mapping(cycle_a.manifest.get("seeds"))
    manifest_seeds_b = _as_mapping(cycle_b.manifest.get("seeds"))

    def _resolve_seed(rec: Mapping[str, Any], manifest_seeds: Mapping[str, Any]) -> int | None:
        raw_s = rec.get("seed")
        if _is_non_neg_int(raw_s):
            return int(raw_s)
        tid = str(rec.get("test_id") or "")
        rep = str(rec.get("repeat") or "")
        tmap = manifest_seeds.get(tid)
        if isinstance(tmap, Mapping) and _is_non_neg_int(tmap.get(rep)):
            return int(tmap[rep])
        return None

    comparable_keys: list[ComparableKey] = []
    matched_records_a: list[dict[str, Any]] = []
    matched_records_b: list[dict[str, Any]] = []

    for okey in sorted(set(obs_a_map.keys()) | set(obs_b_map.keys())):
        tid, var, rep = okey
        key_str = f"{tid}:{var}#r{rep}"
        rec_a = obs_a_map.get(okey)
        rec_b = obs_b_map.get(okey)
        if rec_a is None:
            exclusions.append(ComparisonExclusion("observation_key", key_str, None, "only_in_cycle_b"))
            continue
        if rec_b is None:
            exclusions.append(ComparisonExclusion("observation_key", key_str, None, "only_in_cycle_a"))
            continue

        hash_a = _optional_str(rec_a.get("test_hash"))
        hash_b = _optional_str(rec_b.get("test_hash"))
        if hash_a is None or hash_b is None:
            exclusions.append(
                ComparisonExclusion("observation_key", key_str, None, "missing_test_hash", hash_a, hash_b)
            )
            continue
        if hash_a != hash_b:
            exclusions.append(
                ComparisonExclusion("observation_key", key_str, None, "test_hash_mismatch", hash_a, hash_b)
            )
            continue

        seed_a = _resolve_seed(rec_a, manifest_seeds_a)
        seed_b = _resolve_seed(rec_b, manifest_seeds_b)
        if seed_a is None or seed_b is None:
            exclusions.append(
                ComparisonExclusion("observation_key", key_str, None, "missing_seed", seed_a, seed_b)
            )
            continue
        if seed_a != seed_b:
            exclusions.append(
                ComparisonExclusion("observation_key", key_str, None, "seed_mismatch", seed_a, seed_b)
            )
            continue

        comparable_keys.append(ComparableKey(test_id=tid, test_hash=hash_a, variant=var, repeat=rep, seed=seed_a))
        matched_records_a.append(rec_a)
        matched_records_b.append(rec_b)

    # Collect all metric names observed across matched records + format metrics
    observed_metrics: set[str] = set()
    for rec in matched_records_a + matched_records_b:
        for mo in rec.get("metric_observations") or ():
            if isinstance(mo, Mapping) and not mo.get("is_e2e_diagnostic_link") and mo.get("metric"):
                observed_metrics.add(str(mo["metric"]))

    # Also gather per-observation rubric hashes if overridden on observations
    obs_rubric_a: dict[str, set[str]] = defaultdict(set)
    obs_rubric_b: dict[str, set[str]] = defaultdict(set)
    for rec in matched_records_a:
        for mo in rec.get("metric_observations") or ():
            if isinstance(mo, Mapping) and mo.get("metric") and _optional_str(mo.get("rubric_hash")):
                obs_rubric_a[str(mo["metric"])].add(str(mo["rubric_hash"]))
    for rec in matched_records_b:
        for mo in rec.get("metric_observations") or ():
            if isinstance(mo, Mapping) and mo.get("metric") and _optional_str(mo.get("rubric_hash")):
                obs_rubric_b[str(mo["metric"])].add(str(mo["rubric_hash"]))

    rubrics_a = judge_a.get("rubric_hashes") or {}
    rubrics_b = judge_b.get("rubric_hashes") or {}

    metric_comparisons: dict[str, MetricComparisonRow] = {}
    regression_signals: list[RegressionSignal] = []

    def _check_judge_metric_compat(mname: str) -> str | None:
        if not judge_config_compat:
            return ",".join(judge_mismatches)
        if mname.startswith("judge-"):
            rh_a = rubrics_a.get(mname) or (next(iter(obs_rubric_a[mname])) if len(obs_rubric_a[mname]) == 1 else None)
            rh_b = rubrics_b.get(mname) or (next(iter(obs_rubric_b[mname])) if len(obs_rubric_b[mname]) == 1 else None)
            if len(obs_rubric_a[mname]) > 1 or len(obs_rubric_b[mname]) > 1:
                return "mixed_rubric_hash_within_series"
            if rh_a != rh_b:
                return "rubric_hash_mismatch"
        return None

    for mname in sorted(observed_metrics):
        cat = _metric_category_for_comparison(mname)
        excl_reason: str | None = None
        if mname.startswith("judge-") or mname == "e2e":
            excl_reason = _check_judge_metric_compat(mname)

        full_a = _extract_summary_metric_value(cycle_a.summary, mname)
        full_b = _extract_summary_metric_value(cycle_b.summary, mname)
        thresh = PRIMARY_METRIC_THRESHOLDS.get(mname) if cat != "diagnostic" else None
        target = thresh["target"] if thresh else None
        abs_alert = thresh["absolute_alert"] if thresh else None

        if excl_reason is not None:
            exclusions.append(
                ComparisonExclusion(
                    scope="metric",
                    key=mname,
                    metric=mname,
                    reason=excl_reason,
                    cycle_a_value=rubrics_a.get(mname) if "rubric" in excl_reason else judge_a,
                    cycle_b_value=rubrics_b.get(mname) if "rubric" in excl_reason else judge_b,
                )
            )
            metric_comparisons[mname] = MetricComparisonRow(
                metric=mname,
                category=cat,
                comparable=False,
                exclusion_reason=excl_reason,
                numerator_a=0,
                denominator_a=0,
                value_a=None,
                numerator_b=0,
                denominator_b=0,
                value_b=None,
                full_value_a=full_a,
                full_value_b=full_b,
                delta_pp=None,
                target=target,
                absolute_alert=abs_alert,
                meets_target_a=(round(full_a, 12) >= target) if (full_a is not None and target is not None) else None,
                meets_target_b=(round(full_b, 12) >= target) if (full_b is not None and target is not None) else None,
                drop_gt_5pp=False,
                below_31_alert_b=False,
                regression_signal=False,
                signal_action="none",
            )
            continue

        num_a, den_a, val_a, _inc_a = _compute_metric_share_from_records(matched_records_a, mname)
        num_b, den_b, val_b, _inc_b = _compute_metric_share_from_records(matched_records_b, mname)
        delta_pp, drop_gt_5pp, below_31, has_sig = _compute_regression_flags(mname, cat, val_a, val_b)

        metric_comparisons[mname] = MetricComparisonRow(
            metric=mname,
            category=cat,
            comparable=(den_a > 0 and den_b > 0),
            exclusion_reason=None if (den_a > 0 and den_b > 0) else "no_comparable_observations",
            numerator_a=num_a,
            denominator_a=den_a,
            value_a=val_a,
            numerator_b=num_b,
            denominator_b=den_b,
            value_b=val_b,
            full_value_a=full_a if full_a is not None else val_a,
            full_value_b=full_b if full_b is not None else val_b,
            delta_pp=delta_pp,
            target=target,
            absolute_alert=abs_alert,
            meets_target_a=(round(val_a, 12) >= target) if (val_a is not None and target is not None) else None,
            meets_target_b=(round(val_b, 12) >= target) if (val_b is not None and target is not None) else None,
            drop_gt_5pp=drop_gt_5pp,
            below_31_alert_b=below_31,
            regression_signal=has_sig,
            signal_action="signal_for_team_review" if has_sig else "none",
        )
        if has_sig:
            regression_signals.append(
                RegressionSignal(
                    metric=mname,
                    drop_gt_5pp=drop_gt_5pp,
                    below_31_alert=below_31,
                    value_a=val_a,
                    value_b=val_b,
                    delta_pp=delta_pp,
                    absolute_alert_threshold=abs_alert,
                )
            )

    # Recompute format metrics (fmt-json, fmt-schema, tool-call-validity) strictly over matched observations!
    events_matched_a: list[BaselineEvent] = []
    events_matched_b: list[BaselineEvent] = []
    for idx_r, rec in enumerate(matched_records_a):
        for ev_raw in rec.get("new_events") or rec.get("events") or ():
            if isinstance(ev_raw, Mapping):
                events_matched_a.append(normalize_baseline_event(ev_raw, default_index=idx_r))
    for idx_r, rec in enumerate(matched_records_b):
        for ev_raw in rec.get("new_events") or rec.get("events") or ():
            if isinstance(ev_raw, Mapping):
                events_matched_b.append(normalize_baseline_event(ev_raw, default_index=idx_r))

    fmt_acc_a = summarize_model_calls(events_matched_a).candidate_format
    fmt_acc_b = summarize_model_calls(events_matched_b).candidate_format

    for fm_name, na, va, nb, vb in (
        ("fmt-json", fmt_acc_a.fmt_json_numerator, fmt_acc_a.fmt_json_value, fmt_acc_b.fmt_json_numerator, fmt_acc_b.fmt_json_value),
        ("fmt-schema", fmt_acc_a.fmt_schema_numerator, fmt_acc_a.fmt_schema_value, fmt_acc_b.fmt_schema_numerator, fmt_acc_b.fmt_schema_value),
        ("tool-call-validity", fmt_acc_a.tool_call_valid_numerator, fmt_acc_a.tool_call_valid_value, fmt_acc_b.tool_call_valid_numerator, fmt_acc_b.tool_call_valid_value),
    ):
        # Fallback to summary rows when matched_records have no embedded events (synthetic summary-only fixtures)
        da = fmt_acc_a.denominator
        db = fmt_acc_b.denominator
        if da == 0 and db == 0:
            row_a = summary_a.format_metrics.get(fm_name) if isinstance(summary_a.format_metrics.get(fm_name), Mapping) else None
            row_b = summary_b.format_metrics.get(fm_name) if isinstance(summary_b.format_metrics.get(fm_name), Mapping) else None
            if row_a is not None and row_b is not None:
                na = int(row_a.get("numerator", 0))
                da = int(row_a.get("denominator", 0))
                va = float(row_a["value"]) if isinstance(row_a.get("value"), (int, float)) else None
                nb = int(row_b.get("numerator", 0))
                db = int(row_b.get("denominator", 0))
                vb = float(row_b["value"]) if isinstance(row_b.get("value"), (int, float)) else None
        if da == 0 and db == 0:
            continue

        thresh = PRIMARY_METRIC_THRESHOLDS[fm_name]
        delta_pp, drop_gt_5pp, below_31, has_sig = _compute_regression_flags(fm_name, "format", va, vb)
        metric_comparisons[fm_name] = MetricComparisonRow(
            metric=fm_name,
            category="format",
            comparable=(da > 0 and db > 0),
            exclusion_reason=None if (da > 0 and db > 0) else "no_comparable_observations",
            numerator_a=na,
            denominator_a=da,
            value_a=va,
            numerator_b=nb,
            denominator_b=db,
            value_b=vb,
            full_value_a=_extract_summary_metric_value(cycle_a.summary, fm_name) or va,
            full_value_b=_extract_summary_metric_value(cycle_b.summary, fm_name) or vb,
            delta_pp=delta_pp,
            target=thresh["target"],
            absolute_alert=thresh["absolute_alert"],
            meets_target_a=(round(va, 12) >= thresh["target"]) if va is not None else None,
            meets_target_b=(round(vb, 12) >= thresh["target"]) if vb is not None else None,
            drop_gt_5pp=drop_gt_5pp,
            below_31_alert_b=below_31,
            regression_signal=has_sig,
            signal_action="signal_for_team_review" if has_sig else "none",
        )
        if has_sig:
            regression_signals.append(
                RegressionSignal(
                    metric=fm_name,
                    drop_gt_5pp=drop_gt_5pp,
                    below_31_alert=below_31,
                    value_a=va,
                    value_b=vb,
                    delta_pp=delta_pp,
                    absolute_alert_threshold=thresh["absolute_alert"],
                )
            )

    # Check if also evaluating summary-only primary metrics when observations had no metric_observations
    if not observed_metrics and (summary_a.primary_metrics or summary_b.primary_metrics):
        all_sum_metrics = sorted(
            set(summary_a.primary_metrics.keys())
            | set(summary_b.primary_metrics.keys())
            | set(summary_a.e2e_metrics.keys())
            | set(summary_b.e2e_metrics.keys())
        )
        for mname in all_sum_metrics:
            if mname in metric_comparisons:
                continue
            cat = _metric_category_for_comparison(mname)
            excl_reason = _check_judge_metric_compat(mname) if (mname.startswith("judge-") or mname == "e2e") else None
            ra = summary_a.primary_metrics.get(mname) or summary_a.e2e_metrics.get(mname) or {}
            rb = summary_b.primary_metrics.get(mname) or summary_b.e2e_metrics.get(mname) or {}
            va = float(ra["value"]) if isinstance(ra.get("value"), (int, float)) else None
            vb = float(rb["value"]) if isinstance(rb.get("value"), (int, float)) else None
            thresh = PRIMARY_METRIC_THRESHOLDS.get(mname) if cat != "diagnostic" else None
            target = thresh["target"] if thresh else None
            abs_alert = thresh["absolute_alert"] if thresh else None
            if excl_reason is not None:
                exclusions.append(ComparisonExclusion("metric", mname, mname, excl_reason))
                metric_comparisons[mname] = MetricComparisonRow(
                    metric=mname,
                    category=cat,
                    comparable=False,
                    exclusion_reason=excl_reason,
                    numerator_a=0,
                    denominator_a=0,
                    value_a=None,
                    numerator_b=0,
                    denominator_b=0,
                    value_b=None,
                    full_value_a=va,
                    full_value_b=vb,
                    delta_pp=None,
                    target=target,
                    absolute_alert=abs_alert,
                    meets_target_a=(round(va, 12) >= target) if (va is not None and target is not None) else None,
                    meets_target_b=(round(vb, 12) >= target) if (vb is not None and target is not None) else None,
                    drop_gt_5pp=False,
                    below_31_alert_b=False,
                    regression_signal=False,
                    signal_action="none",
                )
                continue
            delta_pp, drop_gt_5pp, below_31, has_sig = _compute_regression_flags(mname, cat, va, vb)
            metric_comparisons[mname] = MetricComparisonRow(
                metric=mname,
                category=cat,
                comparable=(va is not None and vb is not None),
                exclusion_reason=None if (va is not None and vb is not None) else "incomplete_metric_in_summary",
                numerator_a=int(ra.get("numerator", 0)),
                denominator_a=int(ra.get("denominator", 0)),
                value_a=va,
                numerator_b=int(rb.get("numerator", 0)),
                denominator_b=int(rb.get("denominator", 0)),
                value_b=vb,
                full_value_a=va,
                full_value_b=vb,
                delta_pp=delta_pp,
                target=target,
                absolute_alert=abs_alert,
                meets_target_a=(round(va, 12) >= target) if (va is not None and target is not None) else None,
                meets_target_b=(round(vb, 12) >= target) if (vb is not None and target is not None) else None,
                drop_gt_5pp=drop_gt_5pp,
                below_31_alert_b=below_31,
                regression_signal=has_sig,
                signal_action="signal_for_team_review" if has_sig else "none",
            )
            if has_sig:
                regression_signals.append(
                    RegressionSignal(
                        metric=mname,
                        drop_gt_5pp=drop_gt_5pp,
                        below_31_alert=below_31,
                        value_a=va,
                        value_b=vb,
                        delta_pp=delta_pp,
                        absolute_alert_threshold=abs_alert,
                    )
                )

    if len(comparable_keys) == 0 and (obs_a_map or obs_b_map):
        incompat_reasons.append("empty_comparable_intersection")

    canonical_pair = summary_a.canonical_compatible and summary_b.canonical_compatible
    comparable = (
        series_a.series_valid
        and series_b.series_valid
        and prompt_hashes_match
        and gpu_source_compat
        and (len(comparable_keys) > 0 or (not obs_a_map and not obs_b_map))
    )

    return CycleComparisonReport(
        cycle_a_id=cycle_a.run_id,
        cycle_b_id=cycle_b.run_id,
        comparable=comparable,
        canonical_pair=canonical_pair,
        incompatibility_reasons=tuple(incompat_reasons),
        series_a=series_a,
        series_b=series_b,
        summary_a=summary_a,
        summary_b=summary_b,
        prompt_hashes_match=prompt_hashes_match,
        differing_prompt_roles=differing_roles,
        gpu_source_compatible=gpu_source_compat,
        gpu_source_a=gpu_src_a,
        gpu_source_b=gpu_src_b,
        judge_config_compatible=judge_config_compat,
        judge_mismatch_reasons=tuple(judge_mismatches),
        comparable_keys=tuple(comparable_keys),
        excluded_items=tuple(exclusions),
        metric_comparisons=metric_comparisons,
        regression_signals=tuple(regression_signals),
    )


# ---------------------------------------------------------------------------
# Subsystem E: I12 ADR 008 Structured Decision Evaluator & Russian Markdown Renderer
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RollbackBuildSpec:
    """Previous accepted build metadata retained for §8 rollback readiness."""

    model_tag: str
    runtime_tag_digest: str | None
    gguf_sha256: str
    modelfile_path: str
    modelfile_sha256: str
    ollama_version: str
    role_prompt_hashes: dict[str, str] = field(default_factory=dict)
    run_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Adr008DecisionReport:
    """Structured ADR 008 baseline model selection decision (I12 + RD-006)."""

    decision_status: DecisionStatus
    recommended_candidate: str | None
    recommended_model_tag: str | None
    recommended_run_id: str | None
    candidates: tuple[CandidateBaselineSummary, ...]
    canonical_candidates: tuple[str, ...]
    diagnostic_only_candidates: tuple[str, ...]
    comparison: CycleComparisonReport | None
    rationale: str
    tradeoff_rationale: str | None
    missing_evidence: tuple[str, ...]
    regression_signals: tuple[RegressionSignal, ...]
    regression_signal_detected: bool
    signal_policy: Literal["signal_for_team_review"] = "signal_for_team_review"
    auto_rollback: Literal[False] = False
    section_82_complications: tuple[str, ...] = ()
    previous_accepted_build: RollbackBuildSpec | None = None
    author_interface: str = ADR008_INTERFACE_AUTHOR
    coauthor_slot: str = ADR008_COAUTHOR_SLOT

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision_status": self.decision_status,
            "recommended_candidate": self.recommended_candidate,
            "recommended_model_tag": self.recommended_model_tag,
            "recommended_run_id": self.recommended_run_id,
            "canonical_candidates": list(self.canonical_candidates),
            "diagnostic_only_candidates": list(self.diagnostic_only_candidates),
            "candidates": [c.to_dict() for c in self.candidates],
            "comparison": self.comparison.to_dict() if self.comparison else None,
            "rationale": self.rationale,
            "tradeoff_rationale": self.tradeoff_rationale,
            "missing_evidence": list(self.missing_evidence),
            "regression_signals": [s.to_dict() for s in self.regression_signals],
            "regression_signal_detected": self.regression_signal_detected,
            "signal_policy": self.signal_policy,
            "auto_rollback": False,
            "section_82_complications": list(self.section_82_complications),
            "previous_accepted_build": (
                self.previous_accepted_build.to_dict() if self.previous_accepted_build else None
            ),
            "author_interface": self.author_interface,
            "coauthor_slot": self.coauthor_slot,
        }


def _collect_candidate_missing_evidence(cand: CandidateBaselineSummary) -> list[str]:
    missing: list[str] = []
    cid = cand.candidate_id

    if not cand.integrity.series_valid:
        missing.append(f"{cid}:mixed_configuration_series")

    # Check primary & e2e metrics completeness
    all_primary = {**cand.primary_metrics, **cand.e2e_metrics}
    if not all_primary:
        missing.append(f"{cid}:missing_primary_eval_metrics")
    else:
        for mname, row in sorted(all_primary.items()):
            if not isinstance(row, Mapping):
                continue
            if row.get("value") is None or int(row.get("incomplete", 0)) > 0:
                reason = row.get("reason") or "incomplete_metric"
                missing.append(f"{cid}:incomplete_metric:{mname}({reason})")

    # Check format metrics completeness (fmt-json & fmt-schema separately)
    for fm in ("fmt-json", "fmt-schema"):
        frow = cand.format_metrics.get(fm)
        if not isinstance(frow, Mapping) or frow.get("value") is None:
            missing.append(f"{cid}:missing_or_incomplete_format_metric:{fm}")

    # System outcomes incomplete/blocking check
    sys_sec = cand.system_outcomes
    if bool(sys_sec.get("release_incomplete", False)) or int(sys_sec.get("incomplete", 0)) > 0:
        missing.append(f"{cid}:incomplete_system_tests")
    if bool(sys_sec.get("release_blocked", False)) or int(sys_sec.get("failed", 0)) > 0:
        missing.append(f"{cid}:failed_blocking_system_tests")

    # I11 minimal-path latency check
    if cand.latency.minimal_path.sample_size == 0:
        missing.append(f"{cid}:missing_minimal_path_latency")
    elif not cand.latency.minimal_path.coverage_complete:
        missing.append(f"{cid}:incomplete_minimal_path_intervals({cand.latency.minimal_path.incomplete_count})")

    # I11 measured GPU occupancy check (Invariant 6)
    if not cand.gpu_cost.coverage_complete or cand.gpu_cost.total_gpu_seconds is None:
        missing.append(f"{cid}:incomplete_measured_gpu_occupancy({cand.gpu_cost.cost_status})")

    return missing


def _suggest_section_82_complications(cand: CandidateBaselineSummary) -> tuple[str, ...]:
    suggestions: list[str] = []
    for fm in ("fmt-json", "fmt-schema", "tool-call-validity"):
        frow = cand.format_metrics.get(fm)
        if isinstance(frow, Mapping) and isinstance(frow.get("value"), (int, float)) and float(frow["value"]) < 0.99:
            suggestions.append(
                "§8.2 #2: Ограничение формата вызова (constrained decoding) — валидность вызовов ниже 99%"
            )
            break
    hc = cand.primary_metrics.get("local-handle-choice")
    if isinstance(hc, Mapping) and isinstance(hc.get("value"), (int, float)) and float(hc["value"]) < 0.90:
        suggestions.append(
            "§8.2 #1: Двухступенчатая подача каталога ручек — local-handle-choice ниже цели 90%"
        )
    all_primary = {**cand.primary_metrics, **cand.e2e_metrics}
    below_targets = [
        m
        for m, r in sorted(all_primary.items())
        if isinstance(r, Mapping)
        and isinstance(r.get("value"), (int, float))
        and m in PRIMARY_METRIC_THRESHOLDS
        and float(r["value"]) < PRIMARY_METRIC_THRESHOLDS[m]["target"]
    ]
    if len(below_targets) >= 2:
        suggestions.append(
            "§8.2 #3: Проверить английские инструкции промптов с сохранением русских ответов "
            f"(ниже §3.1: {', '.join(below_targets[:5])})"
        )
    return tuple(suggestions)


def _candidate_quality_score(cand: CandidateBaselineSummary) -> tuple[int, float]:
    """Return ``(targets_met_count, mean_primary_value)`` across §7.2 primary + e2e + format shares."""
    vals: list[float] = []
    targets_met = 0
    combined: dict[str, Any] = {**cand.primary_metrics, **cand.e2e_metrics}
    for fm in ("fmt-json", "fmt-schema"):
        if fm in cand.format_metrics:
            combined[fm] = cand.format_metrics[fm]
    for mname, row in combined.items():
        if not isinstance(row, Mapping):
            continue
        val = row.get("value")
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            fval = float(val)
            vals.append(fval)
            thresh = PRIMARY_METRIC_THRESHOLDS.get(mname)
            if thresh is not None and round(fval, 12) >= thresh["target"]:
                targets_met += 1
    mean_val = (sum(vals) / len(vals)) if vals else 0.0
    return (targets_met, mean_val)


def evaluate_adr008_decision(
    cycle_a: EvalCycleData,
    cycle_b: EvalCycleData | None = None,
    *,
    hourly_rate_usd: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    currency: str = DEFAULT_GPU_RATE_CURRENCY,
    rate_source: str | None = DEFAULT_GPU_RATE_SOURCE,
    previous_accepted_build: RollbackBuildSpec | None = None,
    prefer_criterion: Literal["quality", "latency"] = "quality",
) -> Adr008DecisionReport:
    """Evaluate ADR 008 recommendation across all 4 regimes (recommended, tradeoff, single_compatible, deferred)."""
    if cycle_b is None:
        cand_a = analyze_eval_cycle(
            cycle_a,
            hourly_rate_usd=hourly_rate_usd,
            currency=currency,
            rate_source=rate_source,
        )
        missing = _collect_candidate_missing_evidence(cand_a)
        if not cand_a.canonical_compatible:
            missing.append(f"{cand_a.candidate_id}:not_canonically_compatible({cand_a.diagnostic_reason})")
        if missing:
            return Adr008DecisionReport(
                decision_status="deferred",
                recommended_candidate=None,
                recommended_model_tag=None,
                recommended_run_id=None,
                candidates=(cand_a,),
                canonical_candidates=(cand_a.candidate_id,) if cand_a.canonical_compatible else (),
                diagnostic_only_candidates=(cand_a.candidate_id,) if cand_a.is_diagnostic_only else (),
                comparison=None,
                rationale="Выбор сборки отложен: отсутствуют обязательные свидетельства для канонического кандидата.",
                tradeoff_rationale=None,
                missing_evidence=tuple(missing),
                regression_signals=(),
                regression_signal_detected=False,
                section_82_complications=_suggest_section_82_complications(cand_a),
                previous_accepted_build=previous_accepted_build,
            )
        return Adr008DecisionReport(
            decision_status="recommended_single_compatible",
            recommended_candidate=cand_a.candidate_id,
            recommended_model_tag=cand_a.model_tag,
            recommended_run_id=cand_a.run_id,
            candidates=(cand_a,),
            canonical_candidates=(cand_a.candidate_id,),
            diagnostic_only_candidates=(),
            comparison=None,
            rationale=(
                f"Рекомендована единственная канонически совместимая сборка {cand_a.display_name} "
                f"({cand_a.model_tag}, цикл {cand_a.run_id}) с полным комплектом замеров I-5/I-6."
            ),
            tradeoff_rationale=None,
            missing_evidence=(),
            regression_signals=(),
            regression_signal_detected=False,
            section_82_complications=_suggest_section_82_complications(cand_a),
            previous_accepted_build=previous_accepted_build,
        )

    comparison = compare_eval_cycles(
        cycle_a,
        cycle_b,
        hourly_rate_usd=hourly_rate_usd,
        currency=currency,
        rate_source=rate_source,
    )
    cand_a = comparison.summary_a
    cand_b = comparison.summary_b
    canonical_list = tuple(c.candidate_id for c in (cand_a, cand_b) if c.canonical_compatible)
    diagnostic_list = tuple(c.candidate_id for c in (cand_a, cand_b) if c.is_diagnostic_only)
    reg_signals = comparison.regression_signals

    # Regime 3 (RD-006): Exactly one canonical compatible candidate + one flagged diagnostic-only candidate!
    if len(canonical_list) == 1 and len(diagnostic_list) == 1:
        canon = cand_a if cand_a.canonical_compatible else cand_b
        diag = cand_b if cand_a.canonical_compatible else cand_a
        missing = _collect_candidate_missing_evidence(canon)
        if missing:
            return Adr008DecisionReport(
                decision_status="deferred",
                recommended_candidate=None,
                recommended_model_tag=None,
                recommended_run_id=None,
                candidates=(cand_a, cand_b),
                canonical_candidates=canonical_list,
                diagnostic_only_candidates=diagnostic_list,
                comparison=comparison,
                rationale=(
                    f"Выбор отложен: единственный канонически совместимый кандидат {canon.display_name} "
                    f"имеет неполные обязательные данные; серия {diag.display_name} помечена как "
                    "неканоническая диагностическая и не может его заменить."
                ),
                tradeoff_rationale=None,
                missing_evidence=tuple(missing),
                regression_signals=reg_signals,
                regression_signal_detected=bool(reg_signals),
                section_82_complications=_suggest_section_82_complications(canon),
                previous_accepted_build=previous_accepted_build,
            )

        diag_note = diag.diagnostic_reason or "несовместимость профиля I-5 (§4.4 / ADR 009)"
        return Adr008DecisionReport(
            decision_status="recommended_single_compatible",
            recommended_candidate=canon.candidate_id,
            recommended_model_tag=canon.model_tag,
            recommended_run_id=canon.run_id,
            candidates=(cand_a, cand_b),
            canonical_candidates=canonical_list,
            diagnostic_only_candidates=diagnostic_list,
            comparison=comparison,
            rationale=(
                f"По стратегии RD-006 рекомендована единственная канонически совместимая сборка "
                f"{canon.display_name} ({canon.model_tag}, прогон {canon.run_id}). "
                f"Серия {diag.display_name} ({diag.model_tag}, прогон {diag.run_id}) зафиксирована "
                f"строго как неканоническая диагностическая из-за несовместимости I-5 ({diag_note}) "
                "и не приравнивается к каноническому сопоставлению."
            ),
            tradeoff_rationale=(
                f"Диагностическая серия {diag.display_name} сохранена для инженерной видимости "
                "(VRAM и скорость), однако выбор в baseline ограничен канонически совместимой "
                f"сборкой {canon.display_name} до отдельного контролируемого цикла §8."
            ),
            missing_evidence=(),
            regression_signals=reg_signals,
            regression_signal_detected=bool(reg_signals),
            section_82_complications=_suggest_section_82_complications(canon),
            previous_accepted_build=previous_accepted_build,
        )

    # Both candidates diagnostic/incompatible -> deferred!
    if len(canonical_list) == 0:
        missing = [
            f"{cand_a.candidate_id}:not_canonically_compatible({cand_a.diagnostic_reason})",
            f"{cand_b.candidate_id}:not_canonically_compatible({cand_b.diagnostic_reason})",
        ]
        return Adr008DecisionReport(
            decision_status="deferred",
            recommended_candidate=None,
            recommended_model_tag=None,
            recommended_run_id=None,
            candidates=(cand_a, cand_b),
            canonical_candidates=(),
            diagnostic_only_candidates=diagnostic_list,
            comparison=comparison,
            rationale="Выбор отложен: ни одна из представленных сборок не прошла проверку канонической совместимости I-5.",
            tradeoff_rationale=None,
            missing_evidence=tuple(missing),
            regression_signals=reg_signals,
            regression_signal_detected=bool(reg_signals),
            section_82_complications=(),
            previous_accepted_build=previous_accepted_build,
        )

    # Two canonical candidates: verify full comparability & evidence completeness
    missing_all: list[str] = []
    if not comparison.comparable:
        missing_all.extend(f"comparison:{r}" for r in comparison.incompatibility_reasons)
    missing_all.extend(_collect_candidate_missing_evidence(cand_a))
    missing_all.extend(_collect_candidate_missing_evidence(cand_b))

    if missing_all:
        return Adr008DecisionReport(
            decision_status="deferred",
            recommended_candidate=None,
            recommended_model_tag=None,
            recommended_run_id=None,
            candidates=(cand_a, cand_b),
            canonical_candidates=canonical_list,
            diagnostic_only_candidates=diagnostic_list,
            comparison=comparison,
            rationale=(
                "Выбор модели отложен: для сопоставимого решения ADR 008 не хватает обязательных "
                "данных или нарушена однородность/сопоставимость циклов."
            ),
            tradeoff_rationale=None,
            missing_evidence=tuple(missing_all),
            regression_signals=reg_signals,
            regression_signal_detected=bool(reg_signals),
            section_82_complications=_suggest_section_82_complications(cand_a),
            previous_accepted_build=previous_accepted_build,
        )

    # Compare the two complete canonical candidates across §8.1 criteria:
    # 1. Quality (§7.2 primary + e2e + format targets & mean score)
    # 2. Format validity (>= 99%)
    # 3. Minimal-path P95 latency (<= 120s, lower is faster)
    q_met_a, q_mean_a = _candidate_quality_score(cand_a)
    q_met_b, q_mean_b = _candidate_quality_score(cand_b)
    p95_a = cand_a.latency.minimal_path.p95_s
    p95_b = cand_b.latency.minimal_path.p95_s
    assert p95_a is not None and p95_b is not None

    quality_better_a = (q_met_a, round(q_mean_a, 6)) > (q_met_b, round(q_mean_b, 6))
    quality_better_b = (q_met_b, round(q_mean_b, 6)) > (q_met_a, round(q_mean_a, 6))
    latency_better_a = round(p95_a, 6) < round(p95_b, 6)
    latency_better_b = round(p95_b, 6) < round(p95_a, 6)

    # Diverging criteria: one is higher quality while the other is faster!
    diverging = (quality_better_a and latency_better_b) or (quality_better_b and latency_better_a)

    if diverging:
        higher_q = cand_a if quality_better_a else cand_b
        faster = cand_b if quality_better_a else cand_a
        hq_mean = q_mean_a if quality_better_a else q_mean_b
        fq_mean = q_mean_b if quality_better_a else q_mean_a
        hq_p95 = p95_a if quality_better_a else p95_b
        fq_p95 = p95_b if quality_better_a else p95_a

        # If higher-quality candidate violates minimal-path P95 <= 120s while faster one meets it -> respect preference
        if prefer_criterion == "latency" or (hq_p95 > MINIMAL_PATH_P95_BUDGET_S >= fq_p95):
            winner = faster
            runner_up = higher_q
            reason_choice = (
                f"Выбрана более быстрая сборка {winner.display_name} (минимальный путь P95={fq_p95:.2f} с "
                f"против {hq_p95:.2f} с у {runner_up.display_name}), приняв компромисс по средней доле "
                f"качества ({fq_mean * 100:.1f}% против {hq_mean * 100:.1f}%)."
            )
        else:
            winner = higher_q
            runner_up = faster
            reason_choice = (
                f"Выбрана сборка {winner.display_name} с более высоким качеством "
                f"(средняя доля §7.2 {hq_mean * 100:.1f}% против {fq_mean * 100:.1f}% у {runner_up.display_name}), "
                f"приняв компромисс по задержке минимального пути (P95={hq_p95:.2f} с против {fq_p95:.2f} с, "
                f"в пределах бюджета ≤ {MINIMAL_PATH_P95_BUDGET_S:.0f} с)."
            )

        return Adr008DecisionReport(
            decision_status="recommended_with_tradeoff",
            recommended_candidate=winner.candidate_id,
            recommended_model_tag=winner.model_tag,
            recommended_run_id=winner.run_id,
            candidates=(cand_a, cand_b),
            canonical_candidates=canonical_list,
            diagnostic_only_candidates=diagnostic_list,
            comparison=comparison,
            rationale=reason_choice,
            tradeoff_rationale=(
                f"Расхождение критериев §8.1: {higher_q.display_name} лидирует по качеству "
                f"({hq_mean * 100:.1f}%), тогда как {faster.display_name} лидирует по времени ожидания "
                f"(P95={fq_p95:.2f} с). Компромисс зафиксирован явно для согласования с авторами."
            ),
            missing_evidence=(),
            regression_signals=reg_signals,
            regression_signal_detected=bool(reg_signals),
            section_82_complications=_suggest_section_82_complications(winner),
            previous_accepted_build=previous_accepted_build,
        )

    # Clear dominant winner (or equal on one axis and strictly better on the other)
    if quality_better_a or (not quality_better_b and latency_better_a):
        winner = cand_a
        other = cand_b
    elif quality_better_b or latency_better_b:
        winner = cand_b
        other = cand_a
    else:
        # Exact tie on quality and latency -> lower GPU seconds wins, else cand_a
        g_a = cand_a.gpu_cost.total_gpu_seconds or float("inf")
        g_b = cand_b.gpu_cost.total_gpu_seconds or float("inf")
        winner = cand_a if g_a <= g_b else cand_b
        other = cand_b if winner is cand_a else cand_a

    w_p95 = winner.latency.minimal_path.p95_s or 0.0
    o_p95 = other.latency.minimal_path.p95_s or 0.0
    _, w_mean = _candidate_quality_score(winner)
    _, o_mean = _candidate_quality_score(other)

    return Adr008DecisionReport(
        decision_status="recommended",
        recommended_candidate=winner.candidate_id,
        recommended_model_tag=winner.model_tag,
        recommended_run_id=winner.run_id,
        candidates=(cand_a, cand_b),
        canonical_candidates=canonical_list,
        diagnostic_only_candidates=diagnostic_list,
        comparison=comparison,
        rationale=(
            f"Рекомендована сборка {winner.display_name} ({winner.model_tag}, прогон {winner.run_id}): "
            f"доминирует без расхождения критериев над {other.display_name} "
            f"(средняя доля §7.2 {w_mean * 100:.1f}% против {o_mean * 100:.1f}%, "
            f"минимальный путь P95={w_p95:.2f} с против {o_p95:.2f} с)."
        ),
        tradeoff_rationale=None,
        missing_evidence=(),
        regression_signals=reg_signals,
        regression_signal_detected=bool(reg_signals),
        section_82_complications=_suggest_section_82_complications(winner),
        previous_accepted_build=previous_accepted_build,
    )


def _fmt_pct_ratio(row: Mapping[str, Any] | None) -> str:
    if not isinstance(row, Mapping):
        return "н/д"
    num = row.get("numerator")
    den = row.get("denominator")
    val = row.get("value")
    if val is None:
        reason = row.get("reason") or "неполные данные"
        if num is not None and den is not None:
            return f"н/д ({num}/{den}; {reason})"
        return f"н/д ({reason})"
    return f"{float(val) * 100.0:.1f}% ({num}/{den})"


def _fmt_latency_pair(series: LatencySeriesSummary) -> str:
    if series.p50_s is None or series.p95_s is None:
        return f"н/д (n={series.sample_size}, пропусков={series.incomplete_count})"
    inc_note = f", пропусков={series.incomplete_count}" if series.incomplete_count > 0 else ""
    return f"P50={series.p50_s:.2f} с / P95={series.p95_s:.2f} с (n={series.sample_size}{inc_note})"


def _fmt_gpu_cost_line(gpu: GpuCostReport) -> str:
    eng = gpu.engine_durations
    eng_part = (
        f"engine_compute={eng.engine_compute_seconds:.2f} с "
        f"(охват {eng.compute_covered_attempts}/{eng.total_attempts}, не замена GPU-занятости)"
        if eng.engine_compute_seconds is not None
        else f"engine_compute≈{eng.known_engine_compute_seconds:.2f} с (охват {eng.compute_covered_attempts}/{eng.total_attempts})"
    )
    if gpu.total_gpu_seconds is None:
        reasons = ", ".join(gpu.missing_reasons) or gpu.cost_status
        return (
            f"GPU-время: н/д (известно {gpu.known_gpu_seconds:.2f} с, охват {gpu.coverage_label}; "
            f"причина: {reasons}); {eng_part}"
        )
    if gpu.total_cost_usd is None:
        return (
            f"GPU-время: {gpu.total_gpu_seconds:.2f} с ({gpu.total_gpu_hours:.4f} ч, "
            f"источник={gpu.gpu_measurement_source}); стоимость: н/д (нет тарифа); {eng_part}"
        )
    return (
        f"GPU-время: {gpu.total_gpu_seconds:.2f} с ({gpu.total_gpu_hours:.4f} ч, "
        f"источник={gpu.gpu_measurement_source}); стоимость: {gpu.total_cost_usd:.4f} {gpu.currency} "
        f"(тариф {gpu.hourly_rate_usd:.2f} {gpu.currency}/ч, {gpu.rate_source}); {eng_part}"
    )


def render_baseline_table_markdown(report: Adr008DecisionReport) -> str:
    """Render Russian Markdown baseline comparison table matching §8.1 & ``ollama-baseline.md``."""
    lines: list[str] = []
    lines.append("## Сводная таблица baseline (§8.1)")
    lines.append("")

    headers = ["Критерий"] + [
        f"{c.display_name} (`{c.model_tag}`)"
        + (" [ДИАГНОСТИЧЕСКАЯ НЕКАНОНИЧЕСКАЯ СЕРИЯ]" if c.is_diagnostic_only else "")
        for c in report.candidates
    ]
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("| " + " | ".join("---" for _ in headers) + " |")

    def _add_row(label: str, cells: Sequence[str]) -> None:
        lines.append("| " + " | ".join([label, *cells]) + " |")

    _add_row(
        "Статус серии и прогон",
        [
            f"`{c.run_id}` · "
            + ("Каноническая совместимая" if c.canonical_compatible else f"НЕКАНОНИЧЕСКАЯ диагностическая ({c.diagnostic_reason})")
            + ("" if c.integrity.series_valid else " · СМЕШАННАЯ СЕРИЯ")
            for c in report.candidates
        ],
    )
    _add_row(
        "Хэши 4 промптов ролей",
        [
            ", ".join(f"{r}:`{h[:8]}`" for r, h in sorted(c.role_prompt_hashes.items())) or "н/д"
            for c in report.candidates
        ],
    )
    _add_row(
        "I-5 совместимость и VRAM @ 64k",
        [
            (
                f"renderer=`{c.stand_provenance.renderer_name}`, think=low:{c.stand_provenance.named_think_low_supported}, "
                f"VRAM={c.stand_provenance.vram_used_gib}/{c.stand_provenance.vram_total_gib} GiB"
                if c.stand_provenance is not None
                else "нет отчёта I-5"
            )
            for c in report.candidates
        ],
    )

    # All primary & e2e metrics with targets
    all_primary_keys = sorted(
        {k for c in report.candidates for k in (*c.primary_metrics.keys(), *c.e2e_metrics.keys())}
    )
    for mname in all_primary_keys:
        thresh = PRIMARY_METRIC_THRESHOLDS.get(mname)
        t_lbl = f" (цель §3.1 ≥ {thresh['target'] * 100:.0f}%)" if thresh else ""
        _add_row(
            f"Метрика `{mname}`{t_lbl}",
            [
                _fmt_pct_ratio(c.primary_metrics.get(mname) or c.e2e_metrics.get(mname))
                for c in report.candidates
            ],
        )

    # Separate format validity rows (fmt-json, fmt-schema, tool-call-validity vs >= 99%)
    for fm_name, label in (
        ("fmt-json", "Формат `fmt-json` (цель ≥ 99%)"),
        ("fmt-schema", "Формат `fmt-schema` (цель ≥ 99%)"),
        ("tool-call-validity", "Валидность вызовов тулз (цель ≥ 99%)"),
    ):
        _add_row(
            label,
            [_fmt_pct_ratio(c.format_metrics.get(fm_name)) for c in report.candidates],
        )

    # System outcomes separately
    _add_row(
        "Системные тесты (отдельно от долей)",
        [
            f"прошло {c.system_outcomes.get('passed', 0)}/{c.system_outcomes.get('total', 0)}, "
            f"упало {c.system_outcomes.get('failed', 0)}, не завершено {c.system_outcomes.get('incomplete', 0)}"
            for c in report.candidates
        ],
    )

    # I11 latencies
    _add_row(
        "Задержка попыток модели (`elapsed_ns`, таймаут 120 с)",
        [_fmt_latency_pair(c.latency.model_attempts) for c in report.candidates],
    )
    _add_row(
        "Минимальный путь (4 вызова, цель §3.2 P95 ≤ 120 с)",
        [_fmt_latency_pair(c.latency.minimal_path) for c in report.candidates],
    )
    _add_row(
        "Типичный путь (5–7 вызовов, отдельно)",
        [_fmt_latency_pair(c.latency.typical_path) for c in report.candidates],
    )
    _add_row(
        "Сессии (открытие → закрытие) и ожидание пользователя",
        [
            f"{_fmt_latency_pair(c.latency.sessions)}; ожидание пользователя: {_fmt_latency_pair(c.latency.user_wait)}"
            for c in report.candidates
        ],
    )

    # Measured GPU occupancy & cost + separate Ollama engine compute
    _add_row(
        "Занятость GPU и стоимость (инв. 6, RD-003)",
        [_fmt_gpu_cost_line(c.gpu_cost) for c in report.candidates],
    )

    return "\n".join(lines) + "\n"


_STATUS_TITLES_RU: dict[DecisionStatus, str] = {
    "recommended": "Рекомендована сборка (сопоставимый baseline)",
    "recommended_with_tradeoff": "Рекомендована сборка (с явным компромиссом)",
    "recommended_single_compatible": "Рекомендована единственная совместимая сборка (режим RD-006)",
    "deferred": "Решение отложено (недостающие свидетельства)",
}


def render_adr008_markdown(report: Adr008DecisionReport) -> str:
    """Render Russian ADR 008 draft ready for ``docs/canon/decisions.md`` & team review."""
    lines: list[str] = []
    lines.append("# ADR 008 · Выбор базовой локальной сборки модели (Ollama baseline)")
    lines.append("")
    lines.append(f"- **Статус:** {_STATUS_TITLES_RU[report.decision_status]} (`{report.decision_status}`)")
    lines.append(f"- **Автор стыка:** {report.author_interface}")
    lines.append(
        f"- **Соавтор (оценка и циклы E17):** {report.coauthor_slot} "
        "_(место для совместного утверждения)_"
    )
    if report.recommended_candidate:
        lines.append(
            f"- **Рекомендуемая сборка:** `{report.recommended_candidate}` "
            f"(`{report.recommended_model_tag}`, прогон `{report.recommended_run_id}`)"
        )
    else:
        lines.append("- **Рекомендуемая сборка:** не выбрана (отложено)")
    lines.append(
        f"- **Политика сигналов §7.3:** `{report.signal_policy}` · "
        f"**Автоматический откат:** `False` (решение всегда принимает команда)"
    )
    lines.append("")

    if report.diagnostic_only_candidates:
        lines.append(
            "> **Внимание (RD-006):** Серия(и) "
            + ", ".join(f"`{c}`" for c in report.diagnostic_only_candidates)
            + " помечены как **неканонические диагностические** и не приравниваются к каноническому сопоставлению."
        )
        lines.append("")

    lines.append("## Основание решения")
    lines.append("")
    lines.append(report.rationale)
    lines.append("")

    if report.tradeoff_rationale:
        lines.append("### Обоснование компромисса")
        lines.append("")
        lines.append(report.tradeoff_rationale)
        lines.append("")

    if report.missing_evidence:
        lines.append("### Недостающие свидетельства")
        lines.append("")
        for item in report.missing_evidence:
            lines.append(f"- `{item}`")
        lines.append("")

    lines.append(render_baseline_table_markdown(report).rstrip())
    lines.append("")

    if report.comparison is not None:
        comp = report.comparison
        lines.append("## Сопоставимость прогонов")
        lines.append("")
        lines.append(
            f"- **Сопоставимое пересечение:** {len(comp.comparable_keys)} общих единиц "
            "`(test_id, test_hash, variant, repeat, seed)`"
        )
        lines.append(f"- **Хэши 4 промптов совпадают:** `{comp.prompt_hashes_match}`")
        lines.append(
            f"- **Единый источник измерения GPU:** `{comp.gpu_source_compatible}` "
            f"(`{comp.gpu_source_a}` vs `{comp.gpu_source_b}`)"
        )
        lines.append(f"- **Конфигурация судьи RD-001 совпадает:** `{comp.judge_config_compatible}`")
        if comp.excluded_items:
            lines.append(f"- **Исключения из сравнения ({len(comp.excluded_items)}):**")
            for exc in comp.excluded_items[:20]:
                lines.append(f"  - [{exc.scope}] `{exc.key}` — `{exc.reason}`")
        lines.append("")

    if report.regression_signals:
        lines.append("## Сигналы деградации §7.3 (без автоматического отката)")
        lines.append("")
        for sig in report.regression_signals:
            tags: list[str] = []
            if sig.drop_gt_5pp:
                tags.append("падение > 5 п.п.")
            if sig.below_31_alert:
                tags.append("ниже уровня §3.1")
            lines.append(
                f"- `{sig.metric}`: {', '.join(tags)} "
                f"(auto_rollback=`{sig.auto_rollback}`, действие=`{sig.signal_action}`)"
            )
        lines.append("")

    if report.section_82_complications:
        lines.append("## Кандидаты на следующий эксперимент §8.2 (одна правка — один цикл)")
        lines.append("")
        for item in report.section_82_complications:
            lines.append(f"- {item}")
        lines.append("")

    lines.append("## Конфигурация отката (§8)")
    lines.append("")
    if report.previous_accepted_build is not None:
        prev = report.previous_accepted_build
        lines.append(f"- **Предыдущая принятая сборка:** `{prev.model_tag}` (Ollama `{prev.ollama_version}`)")
        lines.append(f"- **Digest:** `{prev.runtime_tag_digest}` · **GGUF SHA-256:** `{prev.gguf_sha256}`")
        lines.append(f"- **Modelfile:** `{prev.modelfile_path}` (SHA-256 `{prev.modelfile_sha256}`)")
    else:
        lines.append("- Предыдущая принятая сборка отсутствует (первичная фиксация baseline).")
    lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Subsystem F: CLI Entrypoint (`python -m stackhand.inference.baseline`)
# ---------------------------------------------------------------------------


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m stackhand.inference.baseline",
        description="Group I deterministic baseline latency (I11), GPU cost, comparability & ADR 008 analyzer (I12).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("analyze-run", help="Analyze a single runs/<id>/ evaluation cycle.")
    p_run.add_argument("run_dir", type=Path, help="Path to runs/<id>/ directory.")
    p_run.add_argument("--stand-report", type=Path, default=None, help="Optional I-5 stand report JSON.")
    p_run.add_argument("--rate-usd", type=float, default=DEFAULT_GPU_HOURLY_RATE_USD, help="GPU hourly rate in USD.")
    p_run.add_argument("--no-tariff", action="store_true", help="Omit GPU tariff (report GPU-seconds only).")
    p_run.add_argument("--diagnostic-only", action="store_true", help="Flag cycle as non-canonical diagnostic.")

    p_j = sub.add_parser("analyze-journal", help="Analyze a SQLite technical journal directly (I11).")
    p_j.add_argument("sqlite_path", type=Path, help="Path to SQLite journal database.")
    p_j.add_argument("--env", default=None, help="Optional env filter (client|eval).")
    p_j.add_argument("--series-id", default=None, help="Optional series_id filter.")
    p_j.add_argument("--rate-usd", type=float, default=DEFAULT_GPU_HOURLY_RATE_USD, help="GPU hourly rate in USD.")
    p_j.add_argument("--no-tariff", action="store_true", help="Omit GPU tariff.")

    p_cmp = sub.add_parser("compare", help="Compare two runs/<id>/ cycles and evaluate ADR 008.")
    p_cmp.add_argument("run_dir_a", type=Path, help="First runs/<id>/ directory.")
    p_cmp.add_argument("run_dir_b", type=Path, help="Second runs/<id>/ directory.")
    p_cmp.add_argument("--stand-report-a", type=Path, default=None, help="Optional I-5 stand report JSON for A.")
    p_cmp.add_argument("--stand-report-b", type=Path, default=None, help="Optional I-5 stand report JSON for B.")
    p_cmp.add_argument("--diagnostic-a", action="store_true", help="Mark cycle A as non-canonical diagnostic.")
    p_cmp.add_argument("--diagnostic-b", action="store_true", help="Mark cycle B as non-canonical diagnostic.")
    p_cmp.add_argument("--rate-usd", type=float, default=DEFAULT_GPU_HOURLY_RATE_USD, help="GPU hourly rate in USD.")
    p_cmp.add_argument("--no-tariff", action="store_true", help="Omit GPU tariff.")
    p_cmp.add_argument("--adr-md", type=Path, default=None, help="Optional output path for Russian ADR 008 Markdown.")
    p_cmp.add_argument("--prefer", choices=("quality", "latency"), default="quality", help="Tradeoff preference.")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_cli_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    rate: float | None = None if getattr(args, "no_tariff", False) else float(args.rate_usd)

    if args.command == "analyze-run":
        cycle = load_eval_cycle(
            args.run_dir,
            stand_report=args.stand_report,
            is_diagnostic_only=True if args.diagnostic_only else None,
        )
        res = analyze_eval_cycle(cycle, hourly_rate_usd=rate)
        print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
        return 0

    if args.command == "analyze-journal":
        events = load_journal_events(args.sqlite_path, env=args.env, series_id=args.series_id)
        out = {
            "event_count": len(events),
            "call_accounting": summarize_model_calls(events).to_dict(),
            "latency": compute_baseline_latency(events).to_dict(),
            "gpu_cost": compute_gpu_cost(events, hourly_rate_usd=rate).to_dict(),
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    if args.command == "compare":
        cycle_a = load_eval_cycle(
            args.run_dir_a,
            stand_report=args.stand_report_a,
            is_diagnostic_only=True if args.diagnostic_a else None,
        )
        cycle_b = load_eval_cycle(
            args.run_dir_b,
            stand_report=args.stand_report_b,
            is_diagnostic_only=True if args.diagnostic_b else None,
        )
        decision = evaluate_adr008_decision(
            cycle_a,
            cycle_b,
            hourly_rate_usd=rate,
            prefer_criterion=args.prefer,
        )
        if args.adr_md is not None:
            args.adr_md.parent.mkdir(parents=True, exist_ok=True)
            args.adr_md.write_text(render_adr008_markdown(decision), encoding="utf-8")
        print(json.dumps(decision.to_dict(), ensure_ascii=False, indent=2))
        return 0

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "ADR008_COAUTHOR_SLOT",
    "ADR008_INTERFACE_AUTHOR",
    "ATTEMPT_TIMEOUT_S",
    "DEFAULT_GPU_HOURLY_RATE_USD",
    "DEFAULT_GPU_RATE_CURRENCY",
    "DEFAULT_GPU_RATE_SOURCE",
    "DIAGNOSTIC_METRIC_NAMES",
    "MINIMAL_PATH_LOGICAL_CALLS",
    "MINIMAL_PATH_P95_BUDGET_S",
    "PERCENTILE_METHOD",
    "PERCENTILE_METHOD_DESCRIPTION",
    "PRIMARY_METRIC_THRESHOLDS",
    "REGRESSION_DROP_PP_THRESHOLD",
    "TYPICAL_PATH_MAX_CALLS",
    "TYPICAL_PATH_MIN_CALLS",
    "Adr008DecisionReport",
    "BaselineEvent",
    "BaselineLatencyReport",
    "CandidateBaselineSummary",
    "ComparableKey",
    "ComparisonExclusion",
    "CycleComparisonReport",
    "DecisionStatus",
    "DeduplicationResult",
    "EngineDurationSummary",
    "EvalCycleData",
    "FormatValiditySummary",
    "GpuCostReport",
    "GpuMeasurementObservation",
    "IncompleteInterval",
    "LatencyInterval",
    "LatencySeriesSummary",
    "LogicalTurnFormatRecord",
    "MetricComparisonRow",
    "ModelCallAccounting",
    "RegressionSignal",
    "RollbackBuildSpec",
    "SeriesIntegrityReport",
    "SeriesIntegrityViolation",
    "SessionTimingRecord",
    "StandProvenanceSummary",
    "TokenUsageSummary",
    "analyze_eval_cycle",
    "compare_eval_cycles",
    "compute_baseline_latency",
    "compute_gpu_cost",
    "compute_percentile",
    "deduplicate_events",
    "evaluate_adr008_decision",
    "load_eval_cycle",
    "load_journal_events",
    "load_stand_provenance",
    "main",
    "normalize_baseline_event",
    "normalize_judge_flags",
    "render_adr008_markdown",
    "render_baseline_table_markdown",
    "summarize_latency_series",
    "summarize_model_calls",
    "validate_series_integrity",
]

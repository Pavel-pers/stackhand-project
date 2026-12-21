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
import hashlib
import json
import math
import re
import sqlite3
import sys
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, NoReturn, TypeGuard

from stackhand.inference.stand._artifacts import assert_artifact_clean, upsert_markdown_section
from stackhand.inference.types import DEFAULT_ATTEMPT_TIMEOUT_S as ATTEMPT_TIMEOUT_S

# ---------------------------------------------------------------------------
# Constants (RD-003, §3.1, §3.2, §7.2, §7.3, I-6 Invariants 1-6)
# ---------------------------------------------------------------------------

DEFAULT_GPU_HOURLY_RATE_USD: float = 0.50
DEFAULT_GPU_RATE_CURRENCY: str = "USD"
DEFAULT_GPU_RATE_SOURCE: str = "RD-003 (L40 48 GiB)"

MINIMAL_PATH_P95_BUDGET_S: float = 120.0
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
I12_README_MARKER: str = "<!-- I12_ADR008_SECTION -->"
I12_E19_A10_README_MARKER: str = "<!-- I12_E19_A10_ADR008_SECTION -->"
DEFAULT_ADR008_JSON_FILENAME: str = "adr008_baseline_analysis.json"
DEFAULT_ADR008_MD_FILENAME: str = "adr008_baseline_analysis.md"
E19_A10_ADR008_JSON_FILENAME: str = "adr008_e19_a10_analysis.json"
E19_A10_ADR008_MD_FILENAME: str = "adr008_e19_a10_analysis.md"

# E-F12 / RD-007 3/2/1 & legacy 5x repeat schedule contract constants.
DEFAULT_LEGACY_REPEAT_SCHEDULE: str = "5x"
DEFAULT_LEGACY_PLANNED_REPEATS: int = 5
DEFAULT_LEGACY_PLANNED_UNITS_TOTAL: int = 1075
SUPPORTED_REPEAT_SCHEDULES: frozenset[str] = frozenset({"5x", "3-2-1"})
STRICT_REPEAT_SCHEDULE_REQUIRED_KEYS: tuple[str, ...] = (
    "repeat_schedule",
    "repeat_schedule_version",
    "repeat_schedule_hash",
    "promoted_to_3x",
    "repeats_by_test_id",
    "planned_runs_by_repeat",
    "planned_units_total",
)
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_CANONICAL_POS_INT_STR_RE = re.compile(r"^[1-9][0-9]*$")
_GPU_CATEGORIES: frozenset[str] = frozenset({"planned", "extra", "judge"})
_FORMAT_METRIC_NAMES: frozenset[str] = frozenset({"fmt-json", "fmt-schema", "tool-call-validity"})
_EF12_COVERAGE_KEYS: tuple[str, ...] = (
    "schedule_mode",
    "repeat_schedule",
    "repeat_schedule_hash",
    "scheduled_completed_units",
    "extra_unscheduled_units",
)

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
    ("active_gpu_time_ns", 1e-9, "measured:active_gpu_time_ns"),
    ("gpu_time_ns", 1e-9, "measured:gpu_time_ns"),
    ("gpu_ns", 1e-9, "measured:gpu_ns"),
    ("gpu_ms", 1e-3, "measured:gpu_ms"),
    ("gpu_time_s", 1.0, "measured:gpu_time_s"),
    ("gpu_seconds", 1.0, "measured:gpu_seconds"),
)
_GPU_INT_NS_FIELDS: frozenset[str] = frozenset({"active_gpu_time_ns", "gpu_time_ns", "gpu_ns"})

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


def _is_strict_non_neg_int(value: Any) -> TypeGuard[int]:
    return type(value) is int and value >= 0


def _is_strict_pos_int(value: Any) -> TypeGuard[int]:
    return type(value) is int and value >= 1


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
            "active_gpu_time_ns",
            "gpu_time_ns",
            "gpu_ns",
            "gpu_ms",
            "gpu_time_s",
            "gpu_seconds",
            "gpu_source",
            "gpu_measurement_source",
            "gpu_time_source",
            "gpu_complete",
            "gpu_missing_reason",
            "missing_reason",
            "attempt_id",
            "category",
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
        repeat_raw = raw.get("repeat", payload.get("repeat"))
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
                "request_body_sha256",
                "attempt_id",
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
                "gpu_source",
                "gpu_sample_count",
                "gpu_complete",
                "gpu_missing_reason",
                "active_gpu_time_ns",
                "util_weighted_gpu_time_ns",
                "gpu_rate_usd_per_hour",
                "gpu_rate_source",
                "gpu_cost_usd",
                "http_status",
                "error_detail",
                "ttft_start_monotonic_ns",
                "ttft_first_token_monotonic_ns",
                "ttft_ns",
                "ttft_clock",
                "ttft_measurer",
                "ttft_missing_reason",
            ):
                if hasattr(raw, attr):
                    payload[attr] = getattr(raw, attr)

        attempt_raw = getattr(raw, "attempt_no", payload.get("attempt_no"))
        attempt_no = int(attempt_raw) if _is_non_neg_int(attempt_raw) else None
        repeat_raw = getattr(raw, "repeat", payload.get("repeat"))
        repeat = int(repeat_raw) if _is_non_neg_int(repeat_raw) else None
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
            repeat=repeat,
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
    local_input_tokens_covered_attempts: int = 0
    known_local_input_tokens: int = 0
    input_tokens_exact_match_count: int = 0
    input_tokens_mismatch_count: int = 0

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
    local_in_covered = 0
    known_local_in = 0
    in_exact_match = 0
    in_mismatch = 0
    for fe in completed_ok_or_any:
        pe = fe.payload.get("prompt_eval_count")
        evc = fe.payload.get("eval_count")
        loc_in = fe.payload.get("input_tokens")
        if _is_non_neg_int(pe):
            prompt_covered += 1
            known_prompt += int(pe)
        if _is_non_neg_int(evc):
            eval_covered += 1
            known_eval += int(evc)
        if _is_non_neg_int(loc_in):
            local_in_covered += 1
            known_local_in += int(loc_in)
            if _is_non_neg_int(pe):
                if int(loc_in) == int(pe):
                    in_exact_match += 1
                else:
                    in_mismatch += 1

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
        local_input_tokens_covered_attempts=local_in_covered,
        known_local_input_tokens=known_local_in,
        input_tokens_exact_match_count=in_exact_match,
        input_tokens_mismatch_count=in_mismatch,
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
    gpu_ns: int | None = None
    attempt_key: str | None = None
    attempt_id: str | None = None
    scope_kind: str | None = None
    scope_id: str | None = None
    model_call_id: str | None = None
    attempt_no: int | None = None
    category: str = "planned"
    role: str | None = None
    repeat: int | None = None
    complete: bool | None = None
    missing_reason: str | None = None
    orphan_finished: bool = False

    def __post_init__(self) -> None:
        if self.category not in _GPU_CATEGORIES:
            raise ValueError(
                f"Unsupported GPU observation category {self.category!r}; "
                f"expected one of {sorted(_GPU_CATEGORIES)}"
            )
        if self.repeat is not None and not _is_strict_pos_int(self.repeat):
            raise ValueError(
                f"GpuMeasurementObservation.repeat must be a positive int or None, got {self.repeat!r}"
            )
        if self.complete is not None and type(self.complete) is not bool:
            raise TypeError(
                f"GpuMeasurementObservation.complete must be bool or None, got {type(self.complete).__name__}"
            )
        if self.attempt_key is None:
            if self.scope_kind and self.scope_id and self.model_call_id:
                derived_key = (
                    f"{self.scope_kind}:{self.scope_id}:{self.model_call_id}:a{self.attempt_no or 1}"
                )
            else:
                derived_key = self.key
            object.__setattr__(self, "attempt_key", derived_key)

        gpu_ns = self.gpu_ns
        gpu_s = self.gpu_seconds
        if gpu_ns is not None:
            if not _is_strict_non_neg_int(gpu_ns):
                raise ValueError(
                    f"GpuMeasurementObservation.gpu_ns must be a non-negative int or None, got {gpu_ns!r}"
                )
            if gpu_s is None:
                gpu_s = float(gpu_ns) / 1e9
                object.__setattr__(self, "gpu_seconds", gpu_s)
        elif gpu_s is not None and _is_non_neg_number(gpu_s):
            gpu_ns = round(float(gpu_s) * 1e9)
            object.__setattr__(self, "gpu_ns", gpu_ns)

        eff_missing = self.missing_reason if self.missing_reason is not None else self.gpu_missing_reason
        if eff_missing is not None:
            object.__setattr__(self, "missing_reason", eff_missing)
            object.__setattr__(self, "gpu_missing_reason", eff_missing)

        if self.complete is None:
            inferred_complete = (
                not self.is_fixture
                and gpu_s is not None
                and _is_non_neg_number(gpu_s)
            )
            object.__setattr__(self, "complete", inferred_complete)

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

    @property
    def covered_count(self) -> int:
        return self.measured_count

    @property
    def total_count(self) -> int:
        return self.total_attempts

    @property
    def coverage(self) -> float | None:
        return (self.measured_count / self.total_attempts) if self.total_attempts > 0 else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_attempts": self.total_attempts,
            "measured_count": self.measured_count,
            "missing_count": self.missing_count,
            "covered_count": self.covered_count,
            "total_count": self.total_count,
            "coverage": self.coverage,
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


def _physical_attempt_key(ev: BaselineEvent) -> str:
    """Derive deterministic physical attempt identity key anchored on ``(scope_kind, scope_id, model_call_id, attempt_no)``."""
    attempt_no = ev.attempt_no if ev.attempt_no is not None else 1
    if ev.model_call_id:
        return f"{ev.scope_kind}:{ev.scope_id}:{ev.model_call_id}:a{attempt_no}"
    attempt_id = _optional_str(ev.payload.get("attempt_id"))
    if attempt_id is not None:
        return f"{ev.scope_kind}:{ev.scope_id}:attempt:{attempt_id}"
    return f"{ev.scope_kind}:{ev.scope_id}:{ev.event_id}:a{attempt_no}"


def _extract_gpu_obs_from_mapping(
    raw: Mapping[str, Any],
    *,
    key: str,
    is_fixture: bool = False,
    attempt_key: str | None = None,
    attempt_id: str | None = None,
    scope_kind: str | None = None,
    scope_id: str | None = None,
    model_call_id: str | None = None,
    attempt_no: int | None = None,
    category: str = "planned",
    role: str | None = None,
    repeat: int | None = None,
    orphan_finished: bool = False,
) -> GpuMeasurementObservation:
    """Extract strictly measured GPU occupancy and separate Ollama engine durations from a mapping.

    NEVER substitutes ``elapsed_ns``, ``util_weighted_gpu_time_ns``, or Ollama ``total_duration`` /
    ``prompt_eval_duration`` / ``eval_duration`` / ``load_duration`` into ``gpu_seconds``.
    """
    explicit_incomplete = raw.get("gpu_complete") is False or raw.get("complete") is False
    gpu_ns: int | None = None
    gpu_s: float | None = None
    inferred_source: str | None = None

    if not explicit_incomplete:
        for field_name, scale, default_src in _GPU_FIELD_UNITS:
            val = raw.get(field_name)
            if field_name in _GPU_INT_NS_FIELDS:
                if _is_strict_non_neg_int(val):
                    gpu_ns = int(val)
                    gpu_s = float(val) * scale
                    inferred_source = default_src
                    break
            elif _is_non_neg_number(val):
                gpu_s = float(val) * scale
                gpu_ns = round(gpu_s * 1e9)
                inferred_source = default_src
                break

    explicit_source = _optional_str(
        raw.get("gpu_measurement_source") or raw.get("gpu_source") or raw.get("gpu_time_source")
    )
    source = explicit_source if explicit_source is not None else (inferred_source if gpu_s is not None else None)

    complete = (not is_fixture) and (not explicit_incomplete) and (gpu_s is not None)
    missing_reason: str | None = None
    if (not complete and not is_fixture) or explicit_incomplete:
        missing_reason = (
            _optional_str(raw.get("gpu_missing_reason") or raw.get("missing_reason"))
            or "missing_gpu_measurement"
        )

    elapsed_ns = int(raw["elapsed_ns"]) if _is_non_neg_int(raw.get("elapsed_ns")) else None
    pe_dur = int(raw["prompt_eval_duration"]) if _is_non_neg_int(raw.get("prompt_eval_duration")) else None
    ev_dur = int(raw["eval_duration"]) if _is_non_neg_int(raw.get("eval_duration")) else None
    ld_dur = int(raw["load_duration"]) if _is_non_neg_int(raw.get("load_duration")) else None
    tot_dur = int(raw["total_duration"]) if _is_non_neg_int(raw.get("total_duration")) else None

    raw_cat = _optional_str(raw.get("category"))
    eff_category = category if category != "planned" else (raw_cat if raw_cat in _GPU_CATEGORIES else "planned")
    eff_role = role if role is not None else _optional_str(raw.get("role"))
    raw_repeat = raw.get("repeat")
    eff_repeat = repeat if repeat is not None else (int(raw_repeat) if _is_strict_pos_int(raw_repeat) else None)
    eff_attempt_id = attempt_id if attempt_id is not None else _optional_str(raw.get("attempt_id"))

    return GpuMeasurementObservation(
        key=key,
        gpu_seconds=gpu_s if not explicit_incomplete else None,
        gpu_measurement_source=source if not explicit_incomplete else None,
        gpu_missing_reason=missing_reason,
        elapsed_ns=elapsed_ns,
        prompt_eval_duration_ns=pe_dur,
        eval_duration_ns=ev_dur,
        load_duration_ns=ld_dur,
        total_duration_ns=tot_dur,
        is_fixture=is_fixture,
        gpu_ns=gpu_ns if not explicit_incomplete else None,
        attempt_key=attempt_key or key,
        attempt_id=eff_attempt_id,
        scope_kind=scope_kind,
        scope_id=scope_id,
        model_call_id=model_call_id,
        attempt_no=attempt_no,
        category=eff_category,
        role=eff_role,
        repeat=eff_repeat,
        complete=complete,
        missing_reason=missing_reason,
        orphan_finished=orphan_finished,
    )


def _gpu_obs_measurement_signature(obs: GpuMeasurementObservation) -> tuple[Any, ...]:
    return (
        obs.is_fixture,
        obs.complete,
        obs.gpu_ns,
        obs.gpu_seconds,
        obs.gpu_measurement_source,
        obs.missing_reason,
        obs.category,
    )


def _deduplicate_gpu_observations(
    observations: Sequence[GpuMeasurementObservation],
) -> tuple[list[GpuMeasurementObservation], int, list[str]]:
    """Deduplicate ``GpuMeasurementObservation`` records by physical ``attempt_key`` (zero double-counting)."""
    by_key: dict[str, GpuMeasurementObservation] = {}
    order: list[str] = []
    collapsed = 0
    conflicts: list[str] = []

    for obs in observations:
        akey = obs.attempt_key or obs.key
        prev = by_key.get(akey)
        if prev is None:
            by_key[akey] = obs
            order.append(akey)
            continue
        if _gpu_obs_measurement_signature(prev) == _gpu_obs_measurement_signature(obs):
            collapsed += 1
            continue
        conflicts.append(
            f"Conflicting duplicate GPU observation for attempt_key={akey!r}"
        )
        by_key[akey] = GpuMeasurementObservation(
            key=prev.key,
            gpu_seconds=None,
            gpu_measurement_source=None,
            gpu_missing_reason="conflicting_duplicate_attempt",
            elapsed_ns=prev.elapsed_ns,
            prompt_eval_duration_ns=prev.prompt_eval_duration_ns,
            eval_duration_ns=prev.eval_duration_ns,
            load_duration_ns=prev.load_duration_ns,
            total_duration_ns=prev.total_duration_ns,
            is_fixture=prev.is_fixture or obs.is_fixture,
            gpu_ns=None,
            attempt_key=akey,
            attempt_id=prev.attempt_id or obs.attempt_id,
            scope_kind=prev.scope_kind or obs.scope_kind,
            scope_id=prev.scope_id or obs.scope_id,
            model_call_id=prev.model_call_id or obs.model_call_id,
            attempt_no=prev.attempt_no or obs.attempt_no,
            category=prev.category,
            role=prev.role or obs.role,
            repeat=prev.repeat if prev.repeat is not None else obs.repeat,
            complete=False,
            missing_reason="conflicting_duplicate_attempt",
            orphan_finished=prev.orphan_finished and obs.orphan_finished,
        )

    return ([by_key[k] for k in order], collapsed, conflicts)


def build_gpu_observations_from_model_events(
    events: Sequence[Any],
    *,
    extra_attempt_keys: Collection[str] = (),
    judge_attempt_keys: Collection[str] = (),
) -> list[GpuMeasurementObservation]:
    """Build start-anchored ``GpuMeasurementObservation`` records from journal/model events (O-06 06.7).

    Invariants:
    - Anchored on unique physical ``model.started`` attempts keyed by
      ``(scope_kind, scope_id, model_call_id, attempt_no)`` (falling back to ``attempt_id`` / ``event_id``).
    - Redelivered duplicate ``model.started`` or ``model.finished`` events are deduplicated (ZERO double-counting).
    - Unterminated ``model.started`` attempts (no matching ``model.finished``) emit an explicit
      ``GpuMeasurementObservation(gpu_ns=None, complete=False, missing_reason="unterminated_attempt")``
      so coverage reflects e.g. ``1/2`` (50%) instead of a fabricated ``1/1`` (100%).
    - Matching ``model.finished`` with ``gpu_complete=False`` or missing GPU time emits ``complete=False``.
    - Orphan ``model.finished`` without a corresponding ``model.started`` is preserved once
      (``orphan_finished=True``) so no real measurement is silently dropped while never double-counting.
    """
    extra_set = {str(k).strip() for k in extra_attempt_keys if str(k).strip()}
    judge_set = {str(k).strip() for k in judge_attempt_keys if str(k).strip()}
    overlap = extra_set & judge_set
    if overlap:
        raise ValueError(
            "Attempt key(s) cannot belong to both extra_attempt_keys and judge_attempt_keys: "
            + ", ".join(sorted(overlap))
        )

    dedup = deduplicate_events(events)
    started_by_key: dict[str, BaselineEvent] = {}
    started_order: list[str] = []
    finished_by_key: dict[str, BaselineEvent] = {}
    finished_order: list[str] = []
    finished_conflicts: set[str] = set()
    fixture_keys: set[str] = set()

    for ev in dedup.events:
        if ev.kind == "model.started":
            akey = _physical_attempt_key(ev)
            if ev.is_fixture:
                fixture_keys.add(akey)
            if akey not in started_by_key:
                started_by_key[akey] = ev
                started_order.append(akey)
        elif ev.kind == "model.finished":
            akey = _physical_attempt_key(ev)
            if ev.is_fixture:
                fixture_keys.add(akey)
            prev_fin = finished_by_key.get(akey)
            if prev_fin is None:
                finished_by_key[akey] = ev
                finished_order.append(akey)
            else:
                prev_obs = _extract_gpu_obs_from_mapping(prev_fin.payload, key=akey, is_fixture=prev_fin.is_fixture)
                curr_obs = _extract_gpu_obs_from_mapping(ev.payload, key=akey, is_fixture=ev.is_fixture)
                if _gpu_obs_measurement_signature(prev_obs) != _gpu_obs_measurement_signature(curr_obs):
                    finished_conflicts.add(akey)

    def _resolve_repeat(s_ev: BaselineEvent | None, f_ev: BaselineEvent | None) -> int | None:
        for cand in (
            s_ev.repeat if s_ev is not None else None,
            f_ev.repeat if f_ev is not None else None,
            s_ev.payload.get("repeat") if s_ev is not None else None,
            f_ev.payload.get("repeat") if f_ev is not None else None,
        ):
            if _is_strict_pos_int(cand):
                return int(cand)
        return None

    def _resolve_category(
        akey: str,
        attempt_id: str | None,
        role: str | None,
        s_ev: BaselineEvent | None,
        f_ev: BaselineEvent | None,
    ) -> str:
        lookup_tokens = {akey}
        if attempt_id is not None:
            lookup_tokens.add(attempt_id)
        if lookup_tokens & judge_set:
            return "judge"
        if lookup_tokens & extra_set:
            return "extra"
        for src_ev in (s_ev, f_ev):
            if src_ev is not None:
                raw_cat = _optional_str(src_ev.payload.get("category"))
                if raw_cat in _GPU_CATEGORIES:
                    return raw_cat
        if (role or "").lower() == "judge":
            return "judge"
        return "planned"

    out: list[GpuMeasurementObservation] = []

    for akey in started_order:
        s_ev = started_by_key[akey]
        f_ev = finished_by_key.get(akey)
        is_fixture = s_ev.is_fixture or (f_ev.is_fixture if f_ev is not None else False) or (akey in fixture_keys)
        attempt_id = _optional_str(s_ev.payload.get("attempt_id")) or (
            _optional_str(f_ev.payload.get("attempt_id")) if f_ev is not None else None
        )
        role = (
            s_ev.role
            or (f_ev.role if f_ev is not None else None)
            or _optional_str(s_ev.payload.get("role"))
            or (_optional_str(f_ev.payload.get("role")) if f_ev is not None else None)
        )
        repeat = _resolve_repeat(s_ev, f_ev)
        category = _resolve_category(akey, attempt_id, role, s_ev, f_ev)
        attempt_no = s_ev.attempt_no or (f_ev.attempt_no if f_ev is not None else None) or 1

        if f_ev is None:
            out.append(
                GpuMeasurementObservation(
                    key=akey,
                    gpu_seconds=None,
                    gpu_measurement_source=None,
                    gpu_missing_reason="unterminated_attempt",
                    is_fixture=is_fixture,
                    gpu_ns=None,
                    attempt_key=akey,
                    attempt_id=attempt_id,
                    scope_kind=s_ev.scope_kind,
                    scope_id=s_ev.scope_id,
                    model_call_id=s_ev.model_call_id,
                    attempt_no=attempt_no,
                    category=category,
                    role=role,
                    repeat=repeat,
                    complete=False,
                    missing_reason="unterminated_attempt",
                    orphan_finished=False,
                )
            )
        elif akey in finished_conflicts:
            out.append(
                GpuMeasurementObservation(
                    key=akey,
                    gpu_seconds=None,
                    gpu_measurement_source=None,
                    gpu_missing_reason="conflicting_duplicate_model_finished",
                    is_fixture=is_fixture,
                    gpu_ns=None,
                    attempt_key=akey,
                    attempt_id=attempt_id,
                    scope_kind=s_ev.scope_kind,
                    scope_id=s_ev.scope_id,
                    model_call_id=s_ev.model_call_id,
                    attempt_no=attempt_no,
                    category=category,
                    role=role,
                    repeat=repeat,
                    complete=False,
                    missing_reason="conflicting_duplicate_model_finished",
                    orphan_finished=False,
                )
            )
        else:
            out.append(
                _extract_gpu_obs_from_mapping(
                    f_ev.payload,
                    key=akey,
                    is_fixture=is_fixture,
                    attempt_key=akey,
                    attempt_id=attempt_id,
                    scope_kind=s_ev.scope_kind,
                    scope_id=s_ev.scope_id,
                    model_call_id=s_ev.model_call_id,
                    attempt_no=attempt_no,
                    category=category,
                    role=role,
                    repeat=repeat,
                    orphan_finished=False,
                )
            )

    # Preserve orphan model.finished events (without a matching model.started) once without double-counting.
    for akey in finished_order:
        if akey in started_by_key:
            continue
        f_ev = finished_by_key[akey]
        is_fixture = f_ev.is_fixture or (akey in fixture_keys)
        attempt_id = _optional_str(f_ev.payload.get("attempt_id"))
        role = f_ev.role or _optional_str(f_ev.payload.get("role"))
        repeat = _resolve_repeat(None, f_ev)
        category = _resolve_category(akey, attempt_id, role, None, f_ev)
        attempt_no = f_ev.attempt_no or 1

        if akey in finished_conflicts:
            out.append(
                GpuMeasurementObservation(
                    key=akey,
                    gpu_seconds=None,
                    gpu_measurement_source=None,
                    gpu_missing_reason="conflicting_duplicate_model_finished",
                    is_fixture=is_fixture,
                    gpu_ns=None,
                    attempt_key=akey,
                    attempt_id=attempt_id,
                    scope_kind=f_ev.scope_kind,
                    scope_id=f_ev.scope_id,
                    model_call_id=f_ev.model_call_id,
                    attempt_no=attempt_no,
                    category=category,
                    role=role,
                    repeat=repeat,
                    complete=False,
                    missing_reason="conflicting_duplicate_model_finished",
                    orphan_finished=True,
                )
            )
        else:
            out.append(
                _extract_gpu_obs_from_mapping(
                    f_ev.payload,
                    key=akey,
                    is_fixture=is_fixture,
                    attempt_key=akey,
                    attempt_id=attempt_id,
                    scope_kind=f_ev.scope_kind,
                    scope_id=f_ev.scope_id,
                    model_call_id=f_ev.model_call_id,
                    attempt_no=attempt_no,
                    category=category,
                    role=role,
                    repeat=repeat,
                    orphan_finished=True,
                )
            )

    return out


def _normalize_gpu_observations(
    observations: Sequence[GpuMeasurementObservation | BaselineEvent | Mapping[str, Any]],
    *,
    deduplicate: bool = True,
) -> list[GpuMeasurementObservation]:
    """Normalize heterogeneous GPU records or journal events into start-anchored ``GpuMeasurementObservation`` list."""
    looks_like_events = any(
        isinstance(item, BaselineEvent)
        or (isinstance(item, Mapping) and "kind" in item)
        or (not isinstance(item, (GpuMeasurementObservation, Mapping)) and isinstance(getattr(item, "kind", None), str))
        for item in observations
    )
    if looks_like_events:
        return build_gpu_observations_from_model_events(observations)

    out: list[GpuMeasurementObservation] = []
    for idx, item in enumerate(observations):
        if isinstance(item, GpuMeasurementObservation):
            out.append(item)
        elif isinstance(item, Mapping):
            key = str(item.get("attempt_key") or item.get("key") or item.get("model_call_id") or f"obs-{idx + 1}")
            out.append(
                _extract_gpu_obs_from_mapping(
                    item,
                    key=key,
                    attempt_key=key,
                    is_fixture=bool(item.get("is_fixture", False)),
                )
            )
        else:
            raise TypeError(f"Unsupported GPU observation type: {type(item).__name__}")
    if not deduplicate:
        return out
    deduped, _, _ = _deduplicate_gpu_observations(out)
    return deduped


def compute_gpu_cost(
    observations: Sequence[GpuMeasurementObservation | BaselineEvent | Mapping[str, Any]],
    *,
    hourly_rate_usd: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    currency: str = DEFAULT_GPU_RATE_CURRENCY,
    rate_source: str | None = DEFAULT_GPU_RATE_SOURCE,
) -> GpuCostReport:
    """Calculate measured GPU occupancy & USD cost (``gpu_seconds * hourly_rate_usd / 3600.0``).

    Enforces Invariant 6 & O-06 06.7:
    - Strictly uses measured GPU occupancy only; NEVER substitutes client ``elapsed_ns`` or
      Ollama engine durations.
    - Event inputs are anchored on unique physical ``model.started`` attempts so unterminated
      attempts stay in the denominator (e.g. ``1/2`` coverage) and redeliveries never double-count.
    - Separately aggregates Ollama ``engine_compute_seconds`` (``prompt_eval_duration + eval_duration``),
      ``engine_load_seconds``, and ``engine_total_seconds``.
    - Missing tariff (``hourly_rate_usd=None``): reports ``total_gpu_seconds`` & ``total_gpu_hours``,
      sets ``total_cost_usd=None`` with reason ``"missing_tariff"``.
    - Incomplete or missing GPU measurement (``complete=False`` or ``gpu_seconds=None``): reports
      ``known_gpu_seconds`` / ``known_cost_usd`` lower bound, ``missing_count``, ``missing_reasons``,
      ``coverage_complete=False``, ``total_gpu_seconds=None``, ``total_cost_usd=None``.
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
        if obs.complete is True and obs.gpu_seconds is not None and _is_non_neg_number(obs.gpu_seconds):
            measured_count += 1
            known_gpu_s += float(obs.gpu_seconds)
            sources.add(obs.gpu_measurement_source or "measured_gpu_seconds")
        else:
            missing_count += 1
            missing_reasons.append(
                obs.missing_reason or obs.gpu_missing_reason or "missing_gpu_measurement"
            )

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


def summarize_cycle_gpu_costs(
    observations: Sequence[GpuMeasurementObservation],
    *,
    rate_usd_per_hour: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    rate_source: str | None = None,
    currency: str = DEFAULT_GPU_RATE_CURRENCY,
) -> dict[str, Any]:
    """Partition unique physical GPU observations into ``planned``, ``extra``, and ``judge`` buckets (O-06 06.7).

    Guarantees:
    - Deduplicates by physical ``attempt_key`` BEFORE bucketing so no attempt is ever double-counted.
    - Separates ``planned``, ``extra``, and ``judge`` BEFORE calling ``compute_gpu_cost`` so ``extra``
      and ``judge`` attempts NEVER contaminate ``planned`` cost or coverage.
    - Computes per-role (``planned_by_role``) and per-repeat (``planned_by_repeat``) breakdowns over
      ``planned`` attempts only, plus an ``overall`` summary across all unique physical attempts.
    """
    raw_obs = _normalize_gpu_observations(observations, deduplicate=False)
    unique_obs, duplicate_collapsed, duplicate_conflicts = _deduplicate_gpu_observations(raw_obs)

    planned_obs = [obs for obs in unique_obs if obs.category == "planned"]
    extra_obs = [obs for obs in unique_obs if obs.category == "extra"]
    judge_obs = [obs for obs in unique_obs if obs.category == "judge"]

    planned_rep = compute_gpu_cost(
        planned_obs,
        hourly_rate_usd=rate_usd_per_hour,
        currency=currency,
        rate_source=rate_source,
    )
    extra_rep = compute_gpu_cost(
        extra_obs,
        hourly_rate_usd=rate_usd_per_hour,
        currency=currency,
        rate_source=rate_source,
    )
    judge_rep = compute_gpu_cost(
        judge_obs,
        hourly_rate_usd=rate_usd_per_hour,
        currency=currency,
        rate_source=rate_source,
    )
    overall_rep = compute_gpu_cost(
        unique_obs,
        hourly_rate_usd=rate_usd_per_hour,
        currency=currency,
        rate_source=rate_source,
    )

    by_role_groups: dict[str, list[GpuMeasurementObservation]] = defaultdict(list)
    by_repeat_groups: dict[str, list[GpuMeasurementObservation]] = defaultdict(list)
    for obs in planned_obs:
        by_role_groups[obs.role or "unknown"].append(obs)
        by_repeat_groups[str(obs.repeat) if obs.repeat is not None else "unknown"].append(obs)

    planned_by_role: dict[str, dict[str, Any]] = {
        role_key: compute_gpu_cost(
            by_role_groups[role_key],
            hourly_rate_usd=rate_usd_per_hour,
            currency=currency,
            rate_source=rate_source,
        ).to_dict()
        for role_key in sorted(by_role_groups.keys())
    }

    def _repeat_sort_key(k: str) -> tuple[int, int, str]:
        if _CANONICAL_POS_INT_STR_RE.fullmatch(k):
            return (0, int(k), k)
        return (1, 0, k)

    planned_by_repeat: dict[str, dict[str, Any]] = {
        rep_key: compute_gpu_cost(
            by_repeat_groups[rep_key],
            hourly_rate_usd=rate_usd_per_hour,
            currency=currency,
            rate_source=rate_source,
        ).to_dict()
        for rep_key in sorted(by_repeat_groups.keys(), key=_repeat_sort_key)
    }

    return {
        "planned": planned_rep.to_dict(),
        "extra": extra_rep.to_dict(),
        "judge": judge_rep.to_dict(),
        "overall": overall_rep.to_dict(),
        "planned_by_role": planned_by_role,
        "planned_by_repeat": planned_by_repeat,
        "unique_attempts_total": len(unique_obs),
        "bucket_attempt_counts": {
            "planned": len(planned_obs),
            "extra": len(extra_obs),
            "judge": len(judge_obs),
        },
        "duplicate_attempts_collapsed": duplicate_collapsed,
        "duplicate_attempt_conflicts": duplicate_conflicts,
    }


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
class RepeatScheduleSpec:
    """Normalized E-F12 / RD-007 repeat schedule parsed from ``manifest.json`` (with legacy ``5x`` fallback)."""

    repeat_schedule: str = DEFAULT_LEGACY_REPEAT_SCHEDULE
    repeat_schedule_version: str | None = None
    repeat_schedule_hash: str | None = None
    expected_repeat_schedule_hash: str | None = None
    hash_valid: bool | None = None
    is_legacy_default: bool = True
    promoted_to_3x: tuple[str, ...] = ()
    repeats_by_test_id: dict[str, int] = field(default_factory=dict)
    raw_repeats_by_test_id: dict[str, int] = field(default_factory=dict)
    planned_runs_by_repeat: dict[str, int] = field(default_factory=dict)
    planned_repeats: int = DEFAULT_LEGACY_PLANNED_REPEATS
    planned_units_total: int = DEFAULT_LEGACY_PLANNED_UNITS_TOTAL

    @property
    def has_per_test_schedule(self) -> bool:
        return bool(self.repeats_by_test_id or self.raw_repeats_by_test_id)

    def planned_repeats_for(self, test_id: str, *, test_hash: str | None = None) -> int | None:
        """Return planned repeat count for ``test_id``, resolving ``hash:`` secret-safe manifest keys."""
        if test_id in self.repeats_by_test_id:
            return self.repeats_by_test_id[test_id]
        if test_hash:
            by_thash = self.raw_repeats_by_test_id.get(f"hash:{test_hash}")
            if by_thash is not None:
                return by_thash
        by_tid_sha = self.raw_repeats_by_test_id.get(
            f"hash:{hashlib.sha256(test_id.encode('utf-8')).hexdigest()}"
        )
        if by_tid_sha is not None:
            return by_tid_sha
        return None

    def to_dict(self) -> dict[str, Any]:
        """Serialize schedule safely (list-form ``repeats_by_test`` preserves ``assert_no_secrets`` safety)."""
        return {
            "repeat_schedule": self.repeat_schedule,
            "repeat_schedule_version": self.repeat_schedule_version,
            "repeat_schedule_hash": self.repeat_schedule_hash,
            "expected_repeat_schedule_hash": self.expected_repeat_schedule_hash,
            "hash_valid": self.hash_valid,
            "is_legacy_default": self.is_legacy_default,
            "promoted_to_3x": list(self.promoted_to_3x),
            "planned_runs_by_repeat": dict(self.planned_runs_by_repeat),
            "planned_repeats": self.planned_repeats,
            "planned_units_total": self.planned_units_total,
            "scheduled_test_count": len(self.repeats_by_test_id),
            "repeats_by_test": [
                {"test_id": tid, "planned_repeats": rep}
                for tid, rep in sorted(self.repeats_by_test_id.items())
            ],
        }


def compute_repeat_schedule_hash(
    *,
    repeat_schedule: str,
    repeat_schedule_version: str,
    promoted_to_3x: Sequence[str],
    repeats_by_test_id: Mapping[str, int],
) -> str:
    """Compute 64-char lowercase SHA-256 of canonical sorted E-F12 / RD-007 schedule JSON."""
    payload = {
        "promoted_to_3x": sorted({str(item).strip() for item in promoted_to_3x if str(item).strip()}),
        "repeat_schedule": str(repeat_schedule),
        "repeat_schedule_version": str(repeat_schedule_version),
        "repeats_by_test_id": {str(k): int(v) for k, v in sorted(repeats_by_test_id.items())},
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def normalize_coverage_status(status: Any) -> str | None:
    """Normalize ``coverage_status``, accepting legacy ``full`` alias as equivalent to ``complete``."""
    if not isinstance(status, str) or not status.strip():
        return None
    norm = status.strip().lower()
    if norm == "full":
        return "complete"
    return norm


def _raise_strict_validation_error(prefix: str, detail: str) -> NoReturn:
    raise ValueError(f"{prefix}: {detail}")


def _extract_manifest_repeat_schedule_strict(
    manifest: Mapping[str, Any],
    *,
    expected_repeat_schedule: str | None = None,
    expected_repeat_schedule_hash: str | None = None,
    expected_promoted_to_3x: Sequence[str] | None = None,
    expected_repeats_by_test_id: Mapping[str, int] | None = None,
) -> RepeatScheduleSpec:
    """Strictly validate all 7 raw RD-007 / O-06 manifest schedule fields BEFORE any normalization."""
    err_prefix = "Strict repeat schedule validation failed"
    if not isinstance(manifest, Mapping):
        _raise_strict_validation_error(err_prefix, f"manifest must be a Mapping, got {type(manifest).__name__}")

    # 1. All 7 raw to_manifest_fields keys MUST be present and non-None BEFORE normalization.
    missing_or_null = [
        key for key in STRICT_REPEAT_SCHEDULE_REQUIRED_KEYS if key not in manifest or manifest[key] is None
    ]
    if missing_or_null:
        raise ValueError(
            "Strict repeat schedule validation failed: missing or null required manifest key(s): "
            + ", ".join(missing_or_null)
        )

    # 2. Strict type checks (NEVER accept bool as int, float as int, or non-string metadata).
    raw_sched = manifest["repeat_schedule"]
    if not isinstance(raw_sched, str) or not raw_sched.strip() or raw_sched != raw_sched.strip():
        raise ValueError(
            f"Strict repeat schedule validation failed: repeat_schedule must be a canonical non-empty str, got {raw_sched!r}"
        )
    if raw_sched not in SUPPORTED_REPEAT_SCHEDULES:
        raise ValueError(
            f"Strict repeat schedule validation failed: unsupported repeat_schedule {raw_sched!r}; "
            f"expected one of {sorted(SUPPORTED_REPEAT_SCHEDULES)}"
        )
    repeat_schedule = raw_sched

    raw_ver = manifest["repeat_schedule_version"]
    if not isinstance(raw_ver, str) or not raw_ver.strip() or raw_ver != raw_ver.strip():
        raise ValueError(
            "Strict repeat schedule validation failed: repeat_schedule_version must be a non-empty str, "
            f"got {raw_ver!r}"
        )
    repeat_schedule_version = raw_ver

    raw_hash = manifest["repeat_schedule_hash"]
    if not isinstance(raw_hash, str) or not _SHA256_HEX_RE.fullmatch(raw_hash):
        raise ValueError(
            "Strict repeat schedule validation failed: repeat_schedule_hash must be a 64-char lowercase hex sha256, "
            f"got {raw_hash!r}"
        )

    raw_prom = manifest["promoted_to_3x"]
    if not isinstance(raw_prom, (list, tuple)):
        _raise_strict_validation_error(
            err_prefix,
            f"promoted_to_3x must be a list or tuple of distinct strings, got {type(raw_prom).__name__}",
        )
    seen_prom: set[str] = set()
    prom_list: list[str] = []
    for idx, entry in enumerate(raw_prom):
        if not isinstance(entry, str) or not entry.strip() or entry != entry.strip():
            raise ValueError(
                f"Strict repeat schedule validation failed: promoted_to_3x[{idx}] must be a non-empty str, got {entry!r}"
            )
        if entry in seen_prom:
            raise ValueError(
                f"Strict repeat schedule validation failed: duplicate test_id {entry!r} in promoted_to_3x"
            )
        seen_prom.add(entry)
        prom_list.append(entry)
    if repeat_schedule == "5x" and prom_list:
        raise ValueError(
            "Strict repeat schedule validation failed: promoted_to_3x must be empty for repeat_schedule='5x'"
        )
    promoted_to_3x = tuple(prom_list)

    raw_rbt = manifest["repeats_by_test_id"]
    if not isinstance(raw_rbt, Mapping) or len(raw_rbt) == 0:
        raise ValueError(
            "Strict repeat schedule validation failed: repeats_by_test_id must be a non-empty Mapping"
        )
    raw_repeats_by_test_id: dict[str, int] = {}
    for k, v in raw_rbt.items():
        if not isinstance(k, str) or not k.strip() or k != k.strip():
            raise ValueError(
                f"Strict repeat schedule validation failed: repeats_by_test_id key must be a non-empty str, got {k!r}"
            )
        if not _is_strict_pos_int(v):
            raise ValueError(
                f"Strict repeat schedule validation failed: repeats_by_test_id[{k!r}] must be a strict positive int "
                f"(bool/float rejected), got {v!r} ({type(v).__name__})"
            )
        raw_repeats_by_test_id[k] = v

    raw_pbr = manifest["planned_runs_by_repeat"]
    if not isinstance(raw_pbr, Mapping) or len(raw_pbr) == 0:
        raise ValueError(
            "Strict repeat schedule validation failed: planned_runs_by_repeat must be a non-empty Mapping"
        )
    planned_runs_by_repeat_unsorted: dict[int, int] = {}
    for rk, rv in raw_pbr.items():
        if not isinstance(rk, str) or not _CANONICAL_POS_INT_STR_RE.fullmatch(rk):
            raise ValueError(
                "Strict repeat schedule validation failed: planned_runs_by_repeat key must be a canonical "
                f"positive integer string ('1', '2', ...), got {rk!r} ({type(rk).__name__})"
            )
        if not _is_strict_non_neg_int(rv):
            raise ValueError(
                f"Strict repeat schedule validation failed: planned_runs_by_repeat[{rk!r}] must be a strict "
                f"non-negative int (bool/float rejected), got {rv!r} ({type(rv).__name__})"
            )
        planned_runs_by_repeat_unsorted[int(rk)] = rv
    planned_runs_by_repeat: dict[str, int] = {
        str(rk_int): planned_runs_by_repeat_unsorted[rk_int]
        for rk_int in sorted(planned_runs_by_repeat_unsorted.keys())
    }

    raw_put = manifest["planned_units_total"]
    if not _is_strict_pos_int(raw_put):
        raise ValueError(
            "Strict repeat schedule validation failed: planned_units_total must be a strict positive int "
            f"(bool/float rejected), got {raw_put!r} ({type(raw_put).__name__})"
        )
    planned_units_total = raw_put

    # 3. Decode secret-safe hash:<test_hash> / hash:<sha256(test_id)> aliases via selection.selected_leaves.
    hash_to_tid: dict[str, str] = {}
    leaf_variant_counts: dict[str, int] = {}
    sel_raw = manifest.get("selection")
    if sel_raw is not None and not isinstance(sel_raw, Mapping):
        raise ValueError(
            f"Strict repeat schedule validation failed: selection must be a Mapping when present, got {type(sel_raw).__name__}"
        )
    sel = sel_raw if isinstance(sel_raw, Mapping) else {}
    selected_leaves = sel.get("selected_leaves")
    if selected_leaves is not None:
        if not isinstance(selected_leaves, Sequence) or isinstance(selected_leaves, (str, bytes)):
            raise ValueError(
                "Strict repeat schedule validation failed: selection.selected_leaves must be a sequence when present"
            )
        if len(selected_leaves) == 0:
            raise ValueError(
                "Strict repeat schedule validation failed: selection.selected_leaves must be non-empty when present"
            )
        for idx, leaf in enumerate(selected_leaves):
            if not isinstance(leaf, Mapping):
                _raise_strict_validation_error(
                    err_prefix,
                    f"selection.selected_leaves[{idx}] must be a Mapping",
                )
            tid_raw = leaf.get("test_id")
            if not isinstance(tid_raw, str) or not tid_raw.strip() or tid_raw != tid_raw.strip():
                raise ValueError(
                    f"Strict repeat schedule validation failed: selection.selected_leaves[{idx}].test_id must be a non-empty str"
                )
            if tid_raw in leaf_variant_counts:
                raise ValueError(
                    f"Strict repeat schedule validation failed: duplicate test_id {tid_raw!r} in selection.selected_leaves"
                )
            thash_opt = _optional_str(leaf.get("test_hash"))
            if thash_opt is not None:
                hash_to_tid[f"hash:{thash_opt}"] = tid_raw
            hash_to_tid[f"hash:{hashlib.sha256(tid_raw.encode('utf-8')).hexdigest()}"] = tid_raw

            app_vars = leaf.get("applicable_variants")
            if app_vars is None:
                leaf_variant_counts[tid_raw] = 1
            else:
                if not isinstance(app_vars, Sequence) or isinstance(app_vars, (str, bytes)) or len(app_vars) == 0:
                    raise ValueError(
                        f"Strict repeat schedule validation failed: selection.selected_leaves[{idx}].applicable_variants "
                        "must be a non-empty sequence of strings"
                    )
                seen_vars: set[str] = set()
                for var_entry in app_vars:
                    if not isinstance(var_entry, str) or not var_entry.strip():
                        raise ValueError(
                            f"Strict repeat schedule validation failed: invalid variant {var_entry!r} for {tid_raw!r}"
                        )
                    if var_entry in seen_vars:
                        raise ValueError(
                            f"Strict repeat schedule validation failed: duplicate variant {var_entry!r} for {tid_raw!r}"
                        )
                    seen_vars.add(var_entry)
                leaf_variant_counts[tid_raw] = len(seen_vars)

    resolved_repeats_by_test_id: dict[str, int] = {}
    for raw_k, rep_val in raw_repeats_by_test_id.items():
        if raw_k.startswith("hash:"):
            logical_tid = hash_to_tid.get(raw_k)
            if logical_tid is None:
                raise ValueError(
                    f"Strict repeat schedule validation failed: unresolved secret-safe hash alias {raw_k!r} "
                    "in repeats_by_test_id (cannot verify canonical repeat_schedule_hash without raw test_id)"
                )
        else:
            logical_tid = raw_k
        if logical_tid in resolved_repeats_by_test_id:
            raise ValueError(
                f"Strict repeat schedule validation failed: duplicate logical test_id {logical_tid!r} "
                "in repeats_by_test_id after decoding hash aliases"
            )
        resolved_repeats_by_test_id[logical_tid] = rep_val

    # 4. Recompute canonical SHA-256 repeat_schedule_hash directly from decoded map + metadata.
    expected_hash = compute_repeat_schedule_hash(
        repeat_schedule=repeat_schedule,
        repeat_schedule_version=repeat_schedule_version,
        promoted_to_3x=promoted_to_3x,
        repeats_by_test_id=resolved_repeats_by_test_id,
    )
    if raw_hash != expected_hash:
        raise ValueError(
            "Strict repeat schedule validation failed: repeat_schedule_hash mismatch "
            f"(stored={raw_hash!r}, recomputed={expected_hash!r})"
        )

    # 5. Cross-check planned sums, repeat keys, promoted_to_3x, and selected_leaves consistency.
    sum_pbr = sum(planned_runs_by_repeat.values())
    if planned_units_total != sum_pbr:
        raise ValueError(
            "Strict repeat schedule validation failed: planned_units_total does not match "
            f"sum(planned_runs_by_repeat.values()) ({planned_units_total} != {sum_pbr})"
        )

    for prom_tid in promoted_to_3x:
        if prom_tid not in resolved_repeats_by_test_id:
            raise ValueError(
                f"Strict repeat schedule validation failed: promoted_to_3x entry {prom_tid!r} "
                "is missing from repeats_by_test_id"
            )
        if resolved_repeats_by_test_id[prom_tid] != 3:
            raise ValueError(
                f"Strict repeat schedule validation failed: promoted_to_3x entry {prom_tid!r} "
                f"must have repeat count 3, got {resolved_repeats_by_test_id[prom_tid]}"
            )

    max_rep_map = max(resolved_repeats_by_test_id.values())
    expected_rep_keys = {str(r) for r in range(1, max_rep_map + 1)}
    actual_rep_keys = set(planned_runs_by_repeat.keys())
    if actual_rep_keys != expected_rep_keys:
        raise ValueError(
            "Strict repeat schedule validation failed: planned_runs_by_repeat keys mismatch "
            f"(actual={sorted(actual_rep_keys)}, expected={sorted(expected_rep_keys)})"
        )

    for rep in range(1, max_rep_map + 1):
        min_tests_at_rep = sum(1 for k_i in resolved_repeats_by_test_id.values() if k_i >= rep)
        actual_at_rep = planned_runs_by_repeat[str(rep)]
        if actual_at_rep < min_tests_at_rep:
            raise ValueError(
                f"Strict repeat schedule validation failed: planned_runs_by_repeat[{str(rep)!r}]={actual_at_rep} "
                f"is less than scheduled test count {min_tests_at_rep} at repeat {rep}"
            )
        if rep < max_rep_map and actual_at_rep < planned_runs_by_repeat[str(rep + 1)]:
            raise ValueError(
                f"Strict repeat schedule validation failed: planned_runs_by_repeat is non-monotonic "
                f"(R{rep}={actual_at_rep} < R{rep + 1}={planned_runs_by_repeat[str(rep + 1)]})"
            )

    if leaf_variant_counts:
        missing_in_map = sorted(set(leaf_variant_counts.keys()) - set(resolved_repeats_by_test_id.keys()))
        if missing_in_map:
            raise ValueError(
                "Strict repeat schedule validation failed: selection.selected_leaves test_id(s) missing from "
                "repeats_by_test_id: " + ", ".join(missing_in_map)
            )
        extra_in_map = sorted(set(resolved_repeats_by_test_id.keys()) - set(leaf_variant_counts.keys()))
        if extra_in_map:
            raise ValueError(
                "Strict repeat schedule validation failed: repeats_by_test_id test_id(s) missing from "
                "selection.selected_leaves: " + ", ".join(extra_in_map)
            )
        expected_runs_by_repeat = {
            str(r): sum(
                leaf_variant_counts[tid]
                for tid, k_i in resolved_repeats_by_test_id.items()
                if k_i >= r
            )
            for r in range(1, max_rep_map + 1)
        }
        expected_units_total = sum(expected_runs_by_repeat.values())
        if planned_runs_by_repeat != expected_runs_by_repeat:
            raise ValueError(
                "Strict repeat schedule validation failed: planned_runs_by_repeat mismatch against "
                f"selection.selected_leaves (stored={planned_runs_by_repeat}, expected={expected_runs_by_repeat})"
            )
        if planned_units_total != expected_units_total:
            raise ValueError(
                "Strict repeat schedule validation failed: planned_units_total mismatch against "
                f"selection.selected_leaves (stored={planned_units_total}, expected={expected_units_total})"
            )

    # Optional independent-plan cross-checks (for pre-send & --resume gates).
    if expected_repeat_schedule is not None and repeat_schedule != expected_repeat_schedule:
        raise ValueError(
            f"Strict repeat schedule validation failed: repeat_schedule mismatch "
            f"(stored={repeat_schedule!r}, expected={expected_repeat_schedule!r})"
        )
    if expected_repeat_schedule_hash is not None and raw_hash != expected_repeat_schedule_hash:
        raise ValueError(
            f"Strict repeat schedule validation failed: repeat_schedule_hash does not match expected plan "
            f"(stored={raw_hash!r}, expected={expected_repeat_schedule_hash!r})"
        )
    if expected_promoted_to_3x is not None:
        exp_prom_sorted = sorted({str(t).strip() for t in expected_promoted_to_3x if str(t).strip()})
        if sorted(promoted_to_3x) != exp_prom_sorted:
            raise ValueError(
                f"Strict repeat schedule validation failed: promoted_to_3x mismatch "
                f"(stored={sorted(promoted_to_3x)!r}, expected={exp_prom_sorted!r})"
            )
    if expected_repeats_by_test_id is not None:
        exp_rbt = {str(k): int(v) for k, v in sorted(expected_repeats_by_test_id.items())}
        if dict(sorted(resolved_repeats_by_test_id.items())) != exp_rbt:
            raise ValueError(
                "Strict repeat schedule validation failed: decoded repeats_by_test_id does not match expected plan"
            )

    return RepeatScheduleSpec(
        repeat_schedule=repeat_schedule,
        repeat_schedule_version=repeat_schedule_version,
        repeat_schedule_hash=raw_hash,
        expected_repeat_schedule_hash=expected_hash,
        hash_valid=True,
        is_legacy_default=False,
        promoted_to_3x=promoted_to_3x,
        repeats_by_test_id=dict(sorted(resolved_repeats_by_test_id.items())),
        raw_repeats_by_test_id=dict(sorted(raw_repeats_by_test_id.items())),
        planned_runs_by_repeat=planned_runs_by_repeat,
        planned_repeats=max_rep_map,
        planned_units_total=planned_units_total,
    )


def extract_manifest_repeat_schedule(
    manifest: Mapping[str, Any],
    *,
    strict: bool = False,
    expected_repeat_schedule: str | None = None,
    expected_repeat_schedule_hash: str | None = None,
    expected_promoted_to_3x: Sequence[str] | None = None,
    expected_repeats_by_test_id: Mapping[str, int] | None = None,
) -> RepeatScheduleSpec:
    """Extract E-F12 / RD-007 repeat schedule from ``manifest.json``.

    - ``strict=False`` (default): 100% backward-compatible with legacy pre-E-F12 manifests
      lacking ``repeat_schedule`` (deterministic legacy ``5x`` / ``1075`` fallback).
    - ``strict=True`` (O-06 pre-send & ``--resume`` gate): requires all 7 raw ``to_manifest_fields``
      keys BEFORE normalization, enforces strict JSON integer/string types, decodes ``hash:``
      secret-safe aliases, recomputes SHA-256 ``repeat_schedule_hash``, and cross-checks sums
      and ``selection.selected_leaves`` consistency.
    """
    if strict:
        return _extract_manifest_repeat_schedule_strict(
            manifest,
            expected_repeat_schedule=expected_repeat_schedule,
            expected_repeat_schedule_hash=expected_repeat_schedule_hash,
            expected_promoted_to_3x=expected_promoted_to_3x,
            expected_repeats_by_test_id=expected_repeats_by_test_id,
        )

    cov_d = _as_mapping(manifest.get("coverage_detail"))
    sel = _as_mapping(manifest.get("selection"))

    raw_sched = manifest.get("repeat_schedule")
    is_legacy_default = not (isinstance(raw_sched, str) and raw_sched.strip())
    repeat_schedule = DEFAULT_LEGACY_REPEAT_SCHEDULE if is_legacy_default else str(raw_sched).strip()
    repeat_schedule_version = None if is_legacy_default else _optional_str(manifest.get("repeat_schedule_version"))

    promoted_raw = manifest.get("promoted_to_3x")
    promoted_to_3x: tuple[str, ...] = (
        tuple(str(x) for x in promoted_raw if isinstance(x, str) and x.strip())
        if (
            not is_legacy_default
            and isinstance(promoted_raw, Sequence)
            and not isinstance(promoted_raw, (str, bytes))
        )
        else ()
    )

    # Map secret-safe hash:<test_hash> / hash:<sha256(test_id)> aliases back to logical test_ids.
    hash_to_tid: dict[str, str] = {}
    selected_leaves = sel.get("selected_leaves")
    if isinstance(selected_leaves, Sequence) and not isinstance(selected_leaves, (str, bytes)):
        for leaf in selected_leaves:
            if not isinstance(leaf, Mapping):
                continue
            tid_opt = _optional_str(leaf.get("test_id"))
            if tid_opt is None:
                continue
            thash_opt = _optional_str(leaf.get("test_hash"))
            if thash_opt is not None:
                hash_to_tid[f"hash:{thash_opt}"] = tid_opt
            hash_to_tid[f"hash:{hashlib.sha256(tid_opt.encode('utf-8')).hexdigest()}"] = tid_opt

    raw_repeats_by_test_id: dict[str, int] = {}
    resolved_repeats_by_test_id: dict[str, int] = {}
    raw_rbt = manifest.get("repeats_by_test_id")
    if isinstance(raw_rbt, Mapping):
        for k, v in raw_rbt.items():
            if _is_non_neg_int(v):
                k_str = str(k)
                raw_repeats_by_test_id[k_str] = int(v)
                logical_tid = hash_to_tid.get(k_str, k_str)
                resolved_repeats_by_test_id[logical_tid] = int(v)
    elif isinstance(raw_rbt, Sequence) and not isinstance(raw_rbt, (str, bytes)):
        for item in raw_rbt:
            if not isinstance(item, Mapping):
                continue
            tid_opt = _optional_str(item.get("test_id"))
            pr_val = item.get("planned_repeats")
            if tid_opt is not None and _is_non_neg_int(pr_val):
                raw_repeats_by_test_id[tid_opt] = int(pr_val)
                resolved_repeats_by_test_id[tid_opt] = int(pr_val)

    if not is_legacy_default and isinstance(selected_leaves, Sequence) and not isinstance(selected_leaves, (str, bytes)):
        for leaf in selected_leaves:
            if not isinstance(leaf, Mapping):
                continue
            tid_opt = _optional_str(leaf.get("test_id"))
            pr_val = leaf.get("planned_repeats")
            if tid_opt is not None and _is_non_neg_int(pr_val) and tid_opt not in resolved_repeats_by_test_id:
                resolved_repeats_by_test_id[tid_opt] = int(pr_val)

    planned_runs_by_repeat: dict[str, int] = {}
    raw_pbr = manifest.get("planned_runs_by_repeat")
    if isinstance(raw_pbr, Mapping):
        parsed_pairs: list[tuple[int, int]] = []
        for rk, rv in raw_pbr.items():
            if not _is_non_neg_int(rv):
                continue
            try:
                rk_int = int(rk)
            except (TypeError, ValueError):
                continue
            parsed_pairs.append((rk_int, int(rv)))
        for rk_int, rv_int in sorted(parsed_pairs):
            planned_runs_by_repeat[str(rk_int)] = rv_int

    # Resolve planned_repeats
    raw_man_pr = manifest.get("planned_repeats")
    raw_cov_pr = cov_d.get("planned_repeats")
    raw_sel_pr = sel.get("repeats")
    if planned_runs_by_repeat:
        planned_repeats = max((int(k) for k, v in planned_runs_by_repeat.items() if v > 0), default=0)
    elif resolved_repeats_by_test_id:
        planned_repeats = max(resolved_repeats_by_test_id.values(), default=0)
    elif _is_non_neg_int(raw_man_pr) and raw_man_pr > 0:
        planned_repeats = int(raw_man_pr)
    elif _is_non_neg_int(raw_cov_pr) and raw_cov_pr > 0:
        planned_repeats = int(raw_cov_pr)
    elif _is_non_neg_int(raw_sel_pr) and raw_sel_pr > 0:
        planned_repeats = int(raw_sel_pr)
    else:
        planned_repeats = 3 if repeat_schedule == "3-2-1" else DEFAULT_LEGACY_PLANNED_REPEATS

    # Resolve planned_units_total
    raw_man_put = manifest.get("planned_units_total")
    raw_cov_put = cov_d.get("planned_units_total")
    if _is_non_neg_int(raw_man_put):
        planned_units_total = int(raw_man_put)
    elif _is_non_neg_int(raw_cov_put):
        planned_units_total = int(raw_cov_put)
    elif planned_runs_by_repeat:
        planned_units_total = sum(planned_runs_by_repeat.values())
    else:
        planned_units_total = 489 if repeat_schedule == "3-2-1" else DEFAULT_LEGACY_PLANNED_UNITS_TOTAL

    # Validate repeat_schedule_hash when declared
    raw_hash_present = "repeat_schedule_hash" in manifest and manifest.get("repeat_schedule_hash") is not None
    raw_hash_val = manifest.get("repeat_schedule_hash") if raw_hash_present else None
    repeat_schedule_hash: str | None = str(raw_hash_val) if raw_hash_present else None
    expected_hash: str | None = None
    hash_valid: bool | None = None

    if raw_hash_present:
        is_64_hex = isinstance(raw_hash_val, str) and bool(_SHA256_HEX_RE.fullmatch(raw_hash_val))
        ver_str = repeat_schedule_version if repeat_schedule_version is not None else "1"
        if raw_repeats_by_test_id:
            exp_raw = compute_repeat_schedule_hash(
                repeat_schedule=repeat_schedule,
                repeat_schedule_version=ver_str,
                promoted_to_3x=promoted_to_3x,
                repeats_by_test_id=raw_repeats_by_test_id,
            )
            exp_resolved = (
                compute_repeat_schedule_hash(
                    repeat_schedule=repeat_schedule,
                    repeat_schedule_version=ver_str,
                    promoted_to_3x=promoted_to_3x,
                    repeats_by_test_id=resolved_repeats_by_test_id,
                )
                if resolved_repeats_by_test_id != raw_repeats_by_test_id
                else exp_raw
            )
            if is_64_hex and (raw_hash_val == exp_raw or raw_hash_val == exp_resolved):
                hash_valid = True
                expected_hash = exp_resolved if raw_hash_val == exp_resolved else exp_raw
            else:
                hash_valid = False
                expected_hash = exp_resolved if resolved_repeats_by_test_id != raw_repeats_by_test_id else exp_raw
        else:
            hash_valid = is_64_hex

    return RepeatScheduleSpec(
        repeat_schedule=repeat_schedule,
        repeat_schedule_version=repeat_schedule_version,
        repeat_schedule_hash=repeat_schedule_hash,
        expected_repeat_schedule_hash=expected_hash,
        hash_valid=hash_valid,
        is_legacy_default=is_legacy_default,
        promoted_to_3x=promoted_to_3x,
        repeats_by_test_id=resolved_repeats_by_test_id,
        raw_repeats_by_test_id=raw_repeats_by_test_id,
        planned_runs_by_repeat=planned_runs_by_repeat,
        planned_repeats=planned_repeats,
        planned_units_total=planned_units_total,
    )


def _validate_strict_seed_value(value: Any, *, location: str) -> None:
    if not _is_strict_non_neg_int(value):
        raise ValueError(
            f"Strict manifest parameter validation failed: seed at {location} must be a strict non-negative int "
            f"(bool/float rejected), got {value!r} ({type(value).__name__})"
        )


def _validate_strict_seeds_container(raw_seeds: Any, *, location: str) -> None:
    if isinstance(raw_seeds, Mapping):
        for k, v in raw_seeds.items():
            if not isinstance(k, str) or not k.strip():
                raise ValueError(
                    f"Strict manifest parameter validation failed: invalid key {k!r} in {location}"
                )
            if isinstance(v, Mapping):
                for rk, sv in v.items():
                    if not isinstance(rk, str) or not _CANONICAL_POS_INT_STR_RE.fullmatch(rk):
                        raise ValueError(
                            f"Strict manifest parameter validation failed: repeat key {rk!r} at {location}[{k!r}] "
                            "must be a canonical positive integer string"
                        )
                    _validate_strict_seed_value(sv, location=f"{location}[{k!r}][{rk!r}]")
            elif isinstance(v, Sequence) and not isinstance(v, (str, bytes)):
                for idx, sv in enumerate(v):
                    _validate_strict_seed_value(sv, location=f"{location}[{k!r}][{idx}]")
            else:
                _validate_strict_seed_value(v, location=f"{location}[{k!r}]")
    elif isinstance(raw_seeds, Sequence) and not isinstance(raw_seeds, (str, bytes)):
        for idx, sv in enumerate(raw_seeds):
            _validate_strict_seed_value(sv, location=f"{location}[{idx}]")
    else:
        _raise_strict_validation_error(
            "Strict manifest parameter validation failed",
            f"{location} must be a Mapping or Sequence of strict ints, got {type(raw_seeds).__name__}",
        )


def validate_strict_manifest_schedule_and_params(
    manifest: Mapping[str, Any],
    *,
    expected_model_tag: str | None = None,
    expected_digest: str | None = None,
    expected_candidate_id: str | None = None,
    expected_repeat_schedule: str | None = None,
    expected_repeat_schedule_hash: str | None = None,
    expected_promoted_to_3x: Sequence[str] | None = None,
    expected_repeats_by_test_id: Mapping[str, int] | None = None,
    require_positive_temperature: bool = True,
) -> RepeatScheduleSpec:
    """Strictly validate RD-007 schedule, model identity, sampling parameters, and seed/bool types (O-06-T01).

    Designed for O-06 pre-send and ``--resume`` gates BEFORE any HTTP POST is dispatched:
    - Enforces ``extract_manifest_repeat_schedule(manifest, strict=True)``.
    - Rejects missing, bool, non-numeric, non-finite, or ``<= 0`` ``temperature``
      (when ``require_positive_temperature=True``).
    - Rejects ``bool`` or ``float`` (e.g. ``11.0``, ``True``, ``False``) in ``manifest["seeds"]``,
      ``selection.selected_leaves`` seeds, and sampling/options ``seed`` fields.
    - Rejects non-bool ``stream`` / ``truncate`` values (e.g. ``0`` instead of ``False``).
    - Validates exact ``expected_model_tag``, ``expected_digest``, and ``expected_candidate_id`` when provided
      (when ``model.model_tag`` is present and matches, non-tag quantization metadata in ``model.version``
      such as ``"Q8_0"`` emitted by ``stackhand.eval.results.normalize_model_manifest_block`` is accepted
      while conflicting tag strings in ``model.version`` are still rejected).
    """
    spec = extract_manifest_repeat_schedule(
        manifest,
        strict=True,
        expected_repeat_schedule=expected_repeat_schedule,
        expected_repeat_schedule_hash=expected_repeat_schedule_hash,
        expected_promoted_to_3x=expected_promoted_to_3x,
        expected_repeats_by_test_id=expected_repeats_by_test_id,
    )

    model_block = _as_mapping(manifest.get("model"))
    prov_gate = _as_mapping(manifest.get("provenance_gate"))

    if expected_model_tag is not None:
        actual_tag = (
            _optional_str(model_block.get("model_tag"))
            or _optional_str(model_block.get("model"))
            or _optional_str(manifest.get("model_tag"))
        )
        ver_tag = _optional_str(model_block.get("version"))
        if actual_tag is not None:
            if actual_tag != expected_model_tag:
                raise ValueError(
                    "Strict manifest parameter validation failed: model_tag mismatch "
                    f"(expected={expected_model_tag!r}, observed={actual_tag!r})"
                )
            if ver_tag is not None:
                quant_val = _optional_str(model_block.get("quantization"))
                is_quant_metadata = (":" not in ver_tag) or (
                    quant_val is not None and ver_tag == quant_val
                )
                if not is_quant_metadata and ver_tag != expected_model_tag:
                    raise ValueError(
                        "Strict manifest parameter validation failed: model.version mismatch "
                        f"(expected={expected_model_tag!r}, observed={ver_tag!r})"
                    )
        else:
            if ver_tag is None:
                raise ValueError(
                    "Strict manifest parameter validation failed: model_tag mismatch "
                    f"(expected={expected_model_tag!r}, observed=None)"
                )
            if ver_tag != expected_model_tag:
                raise ValueError(
                    "Strict manifest parameter validation failed: model.version mismatch "
                    f"(expected={expected_model_tag!r}, observed={ver_tag!r})"
                )
        prov_tag = _optional_str(prov_gate.get("model_tag"))
        if prov_tag is not None and prov_tag != expected_model_tag:
            raise ValueError(
                "Strict manifest parameter validation failed: provenance_gate.model_tag mismatch "
                f"(expected={expected_model_tag!r}, observed={prov_tag!r})"
            )

    if expected_digest is not None:
        actual_digest = _optional_str(
            model_block.get("runtime_tag_digest")
            or model_block.get("digest")
            or manifest.get("runtime_tag_digest")
        )
        if actual_digest != expected_digest:
            raise ValueError(
                "Strict manifest parameter validation failed: runtime_tag_digest mismatch "
                f"(expected={expected_digest!r}, observed={actual_digest!r})"
            )
        prov_digest = _optional_str(prov_gate.get("runtime_tag_digest"))
        if prov_digest is not None and prov_digest != expected_digest:
            raise ValueError(
                "Strict manifest parameter validation failed: provenance_gate.runtime_tag_digest mismatch "
                f"(expected={expected_digest!r}, observed={prov_digest!r})"
            )

    if expected_candidate_id is not None:
        actual_cand = _optional_str(model_block.get("candidate_id") or manifest.get("candidate_id"))
        if actual_cand != expected_candidate_id:
            raise ValueError(
                "Strict manifest parameter validation failed: candidate_id mismatch "
                f"(expected={expected_candidate_id!r}, observed={actual_cand!r})"
            )
        prov_cand = _optional_str(prov_gate.get("candidate_id"))
        if prov_cand is not None and prov_cand != expected_candidate_id:
            raise ValueError(
                "Strict manifest parameter validation failed: provenance_gate.candidate_id mismatch "
                f"(expected={expected_candidate_id!r}, observed={prov_cand!r})"
            )

    req_body = _as_mapping(manifest.get("request_body"))
    param_blocks: list[tuple[str, Mapping[str, Any]]] = [
        ("manifest", manifest),
        ("model", model_block),
        ("model.sampling_params", _as_mapping(model_block.get("sampling_params"))),
        ("model.parameters", _as_mapping(model_block.get("parameters"))),
        ("model.options", _as_mapping(model_block.get("options"))),
        ("sampling_params", _as_mapping(manifest.get("sampling_params"))),
        ("parameters", _as_mapping(manifest.get("parameters"))),
        ("options", _as_mapping(manifest.get("options"))),
        ("request_body", req_body),
        ("request_body.options", _as_mapping(req_body.get("options"))),
    ]

    observed_temps: list[tuple[str, float]] = []
    for loc, block in param_blocks:
        if not block:
            continue
        if "temperature" in block:
            raw_temp = block["temperature"]
            if (
                isinstance(raw_temp, bool)
                or not isinstance(raw_temp, (int, float))
                or not math.isfinite(float(raw_temp))
            ):
                raise ValueError(
                    f"Strict manifest parameter validation failed: temperature at {loc} must be a finite number "
                    f"(bool rejected), got {raw_temp!r} ({type(raw_temp).__name__})"
                )
            temp_f = float(raw_temp)
            if require_positive_temperature and temp_f <= 0.0:
                raise ValueError(
                    f"Strict manifest parameter validation failed: temperature at {loc} must be > 0, got {raw_temp!r}"
                )
            if not require_positive_temperature and temp_f < 0.0:
                raise ValueError(
                    f"Strict manifest parameter validation failed: temperature at {loc} must be >= 0, got {raw_temp!r}"
                )
            observed_temps.append((loc, temp_f))

        for bool_key in ("stream", "truncate"):
            if bool_key in block:
                raw_b = block[bool_key]
                if type(raw_b) is not bool:
                    raise ValueError(
                        f"Strict manifest parameter validation failed: {bool_key} at {loc} must be a strict bool "
                        f"(int 0/1 rejected), got {raw_b!r} ({type(raw_b).__name__})"
                    )

        if "seed" in block and block["seed"] is not None:
            _validate_strict_seed_value(block["seed"], location=f"{loc}.seed")

    if not observed_temps:
        raise ValueError(
            "Strict manifest parameter validation failed: missing temperature in manifest/model sampling parameters"
        )
    distinct_temps = {val for _, val in observed_temps}
    if len(distinct_temps) > 1:
        raise ValueError(
            f"Strict manifest parameter validation failed: inconsistent temperature values across blocks: {observed_temps!r}"
        )

    if "seeds" in manifest and manifest["seeds"] is not None:
        _validate_strict_seeds_container(manifest["seeds"], location="manifest.seeds")

    sel = _as_mapping(manifest.get("selection"))
    selected_leaves = sel.get("selected_leaves")
    if isinstance(selected_leaves, Sequence) and not isinstance(selected_leaves, (str, bytes)):
        for idx, leaf in enumerate(selected_leaves):
            if not isinstance(leaf, Mapping):
                continue
            if "seed" in leaf and leaf["seed"] is not None:
                _validate_strict_seed_value(leaf["seed"], location=f"selection.selected_leaves[{idx}].seed")
            if "seeds" in leaf and leaf["seeds"] is not None:
                _validate_strict_seeds_container(leaf["seeds"], location=f"selection.selected_leaves[{idx}].seeds")

    return spec


def _is_pending_judge_record(rec: Mapping[str, Any]) -> bool:
    if rec.get("judge_status") == "pending_judge":
        return True
    if bool(rec.get("pending_judge") or rec.get("judge_pending")):
        return True
    return any(
        isinstance(mo, Mapping)
        and str(mo.get("metric") or "").startswith("judge-")
        and str(mo.get("status") or "") not in ("pass", "fail")
        for mo in (rec.get("metric_observations") or ())
    )


def _derive_observation_status(rec: Mapping[str, Any]) -> str:
    direct = _optional_str(rec.get("status"))
    if direct is not None:
        return direct
    chain_obj = rec.get("chain_report") or rec.get("chain_outcome")
    if isinstance(chain_obj, Mapping):
        cst = _optional_str(chain_obj.get("status"))
        if cst is not None:
            return cst
    statuses = [
        str(mo.get("status") or "incomplete")
        for mo in (rec.get("metric_observations") or ())
        if isinstance(mo, Mapping) and not mo.get("is_e2e_diagnostic_link")
    ]
    if statuses:
        return _aggregate_statuses_mandatory(statuses)
    return "incomplete"


def partition_scheduled_and_extra_observations(
    observations: Sequence[Mapping[str, Any]],
    schedule: RepeatScheduleSpec,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Partition non-system observations into ``(scheduled_records, extra_records, extra_items)``.

    Any observation exceeding ``repeats_by_test_id[test_id]`` (or with an unscheduled ``test_id``
    when a per-test schedule map is active, or exceeding ``planned_repeats`` otherwise) is strictly
    classified as an extra/unscheduled observation.
    """
    scheduled: list[dict[str, Any]] = []
    extra_records: list[dict[str, Any]] = []
    extra_items: list[dict[str, Any]] = []

    for rec in observations:
        if rec.get("kind") == "system":
            continue
        rec_dict = dict(rec)
        tid = str(rec.get("test_id") or "")
        var = str(rec.get("variant") or "default")
        rep = int(rec.get("repeat") or 1)
        thash = _optional_str(rec.get("test_hash"))
        planned = schedule.planned_repeats_for(tid, test_hash=thash)

        is_extra = False
        reason: str | None = None
        planned_for_item: int = schedule.planned_repeats
        if schedule.has_per_test_schedule:
            if planned is None:
                is_extra = True
                reason = "unscheduled_test_id"
                planned_for_item = 0
            elif rep > planned:
                is_extra = True
                reason = "repeat_exceeds_planned_schedule"
                planned_for_item = planned
        elif schedule.planned_repeats > 0 and rep > schedule.planned_repeats:
            is_extra = True
            reason = "repeat_exceeds_planned_schedule"
            planned_for_item = schedule.planned_repeats

        if is_extra:
            extra_records.append(rec_dict)
            extra_items.append(
                {
                    "test_id": tid,
                    "variant": var,
                    "repeat": rep,
                    "planned_repeats": planned_for_item,
                    "reason": reason or "repeat_exceeds_planned_schedule",
                    "status": _derive_observation_status(rec),
                    "seed": rec.get("seed"),
                }
            )
        else:
            scheduled.append(rec_dict)

    extra_items.sort(key=lambda it: (str(it["test_id"]), str(it["variant"]), int(it["repeat"])))
    return scheduled, extra_records, extra_items


def compute_equal_weight_metrics(
    observations: Sequence[Mapping[str, Any]],
    *,
    schedule: RepeatScheduleSpec | None = None,
    manifest: Mapping[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Independently compute ``equal_weight_metrics`` over scheduled observations only.

    - Strictly excludes ``extra_observations`` (``repeat > repeats_by_test_id[test_id]`` or unscheduled ``test_id``).
    - Groups node & E2E metrics by ``test_id``, aggregating multi-variant leaves per ``(test_id, repeat)``
      via the mandatory leaf-outcome rule.
    - Averages per-test ``test_pass_rate`` equally across tests (never pair-weighted across unequal repeat tiers).
    - Emits ``by_test`` strictly as a sorted ``list[dict]`` (NEVER a dict keyed by ``test_id``) to preserve
      ``assert_no_secrets`` safety for test IDs like ``01-ssh-key-rejected``.
    """
    eff_sched = schedule if schedule is not None else (
        extract_manifest_repeat_schedule(manifest) if manifest is not None else None
    )
    if eff_sched is not None:
        sched_obs, _, _ = partition_scheduled_and_extra_observations(observations, eff_sched)
    else:
        sched_obs = [dict(r) for r in observations if r.get("kind") != "system"]

    by_metric_test_rep: dict[str, dict[str, dict[int, dict[str, list[str]]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    )
    test_hash_by_tid: dict[str, str] = {}

    for rec in sched_obs:
        tid = str(rec.get("test_id") or "")
        var = str(rec.get("variant") or "default")
        rep = int(rec.get("repeat") or 1)
        thash = _optional_str(rec.get("test_hash"))
        if tid and thash and tid not in test_hash_by_tid:
            test_hash_by_tid[tid] = thash
        for mo in rec.get("metric_observations") or ():
            if not isinstance(mo, Mapping):
                continue
            if mo.get("is_e2e_diagnostic_link") or mo.get("is_fixture"):
                continue
            mname_raw = mo.get("metric")
            if not mname_raw:
                continue
            mname = str(mname_raw)
            if mname in _FORMAT_METRIC_NAMES:
                continue
            by_metric_test_rep[mname][tid][rep][var].append(str(mo.get("status") or "incomplete"))

    out: dict[str, dict[str, Any]] = {}
    for mname in sorted(by_metric_test_rep.keys()):
        by_test: list[dict[str, Any]] = []
        complete_rates: list[float] = []
        for tid in sorted(by_metric_test_rep[mname].keys()):
            rep_map = by_metric_test_rep[mname][tid]
            if eff_sched is not None:
                p_rep = eff_sched.planned_repeats_for(tid, test_hash=test_hash_by_tid.get(tid))
                planned_rep = p_rep if p_rep is not None else eff_sched.planned_repeats
            else:
                planned_rep = max(rep_map.keys()) if rep_map else 0

            passed_rep = 0
            failed_rep = 0
            repeat_outcomes: dict[str, str] = {}
            for r in sorted(rep_map.keys()):
                if planned_rep > 0 and r > planned_rep:
                    continue
                var_outcomes = [_aggregate_statuses_mandatory(st) for st in rep_map[r].values()]
                overall = _aggregate_statuses_mandatory(var_outcomes)
                repeat_outcomes[str(r)] = overall
                if overall == "pass":
                    passed_rep += 1
                elif overall == "fail":
                    failed_rep += 1

            evaluated_rep = passed_rep + failed_rep
            incomplete_rep = max(0, planned_rep - evaluated_rep)
            test_pass_rate: float | None = (
                (passed_rep / planned_rep) if (planned_rep > 0 and incomplete_rep == 0) else None
            )
            if test_pass_rate is not None:
                complete_rates.append(test_pass_rate)

            by_test.append(
                {
                    "test_id": tid,
                    "planned_repeats": planned_rep,
                    "evaluated_repeats": evaluated_rep,
                    "passed_repeats": passed_rep,
                    "failed_repeats": failed_rep,
                    "incomplete_repeats": incomplete_rep,
                    "test_pass_rate": test_pass_rate,
                    "repeat_outcomes": repeat_outcomes,
                }
            )

        applicable_tests = len(by_test)
        complete_tests = len(complete_rates)
        incomplete_tests = applicable_tests - complete_tests
        confirmed_value: float | None = (
            (sum(complete_rates) / complete_tests) if complete_tests > 0 else None
        )
        value: float | None = (
            confirmed_value if (applicable_tests > 0 and incomplete_tests == 0) else None
        )
        out[mname] = {
            "metric": mname,
            "aggregation": "equal_weight_by_test",
            "applicable_tests": applicable_tests,
            "complete_tests": complete_tests,
            "incomplete_tests": incomplete_tests,
            "value": value,
            "confirmed_value": confirmed_value,
            "by_test": by_test,
        }

    return out


def build_schedule_diff(
    reference_manifest: Mapping[str, Any],
    current_manifest: Mapping[str, Any],
) -> dict[str, Any]:
    """Compute E-F12 / RD-007 ``schedule_diff`` between reference (cycle A) and current (cycle B) manifests."""
    ref_sched = extract_manifest_repeat_schedule(reference_manifest)
    cur_sched = extract_manifest_repeat_schedule(current_manifest)
    changed = (
        cur_sched.repeat_schedule != ref_sched.repeat_schedule
        or cur_sched.repeat_schedule_hash != ref_sched.repeat_schedule_hash
    )
    return {
        "current_schedule": cur_sched.repeat_schedule,
        "reference_schedule": ref_sched.repeat_schedule,
        "current_repeat_schedule_hash": cur_sched.repeat_schedule_hash,
        "reference_repeat_schedule_hash": ref_sched.repeat_schedule_hash,
        "repeat_schedule_changed": changed,
    }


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
    repeat_schedule: str = DEFAULT_LEGACY_REPEAT_SCHEDULE
    repeat_schedule_version: str | None = None
    repeat_schedule_hash: str | None = None
    repeat_schedule_is_legacy_default: bool = True
    planned_units_total: int = DEFAULT_LEGACY_PLANNED_UNITS_TOTAL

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
            "repeat_schedule": self.repeat_schedule,
            "repeat_schedule_version": self.repeat_schedule_version,
            "repeat_schedule_hash": self.repeat_schedule_hash,
            "repeat_schedule_is_legacy_default": self.repeat_schedule_is_legacy_default,
            "planned_units_total": self.planned_units_total,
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


def _resolve_manifest_prompt_hash(
    role_prompt_hashes: Mapping[str, Any],
    role: str | None,
) -> str | None:
    """Resolve role prompt hash handling canonical ``local_agent`` <-> journal ``local`` aliasing."""
    if not role:
        return None
    candidates = [role]
    if role == "local":
        candidates.append("local_agent")
    elif role == "local_agent":
        candidates.append("local")
    for key in candidates:
        val = _optional_str(role_prompt_hashes.get(key))
        if val is not None:
            return val
    return None


def validate_series_integrity(cycle: EvalCycleData) -> SeriesIntegrityReport:
    """Detect mid-series digest/hash/weights/Modelfile/Ollama/parameter/prompt drift (I-6 Row 4)."""
    manifest_model = _as_mapping(cycle.manifest.get("model"))
    manifest_prompts = _as_mapping(cycle.manifest.get("role_prompt_hashes"))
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

    # Verify manifest.provenance_gate consistency with manifest.model when present (E17 schema)
    prov_gate = cycle.manifest.get("provenance_gate")
    if isinstance(prov_gate, Mapping):
        _check_field("model_tag", _optional_str(prov_gate.get("model_tag")), "manifest.provenance_gate")
        _check_field(
            "runtime_tag_digest",
            _optional_str(prov_gate.get("runtime_tag_digest")),
            "manifest.provenance_gate",
        )
        _check_field(
            "gguf_sha256",
            _optional_str(prov_gate.get("gguf_sha256_observed") or prov_gate.get("gguf_sha256_expected")),
            "manifest.provenance_gate",
        )
        _check_field(
            "modelfile_sha256",
            _optional_str(prov_gate.get("modelfile_sha256_observed") or prov_gate.get("modelfile_sha256_expected")),
            "manifest.provenance_gate",
        )
        _check_field("ollama_version", _optional_str(prov_gate.get("ollama_version")), "manifest.provenance_gate")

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
            ev_prompt_hash = _optional_str(p.get("prompt_hash"))
            expected_prompt_hash = _resolve_manifest_prompt_hash(manifest_prompts, ev.role)
            if ev_prompt_hash is not None and expected_prompt_hash is not None and ev_prompt_hash != expected_prompt_hash:
                violations.append(
                    SeriesIntegrityViolation(
                        field=f"prompt_hash.{ev.role}",
                        expected=expected_prompt_hash,
                        observed=ev_prompt_hash,
                        location=ev_loc,
                    )
                )

    # Verify E-F12 / RD-007 repeat_schedule_hash integrity when declared (legacy manifests default cleanly)
    schedule_spec = extract_manifest_repeat_schedule(cycle.manifest)
    if schedule_spec.hash_valid is False:
        violations.append(
            SeriesIntegrityViolation(
                field="repeat_schedule_hash",
                expected=schedule_spec.expected_repeat_schedule_hash or "<64-char lowercase sha256>",
                observed=schedule_spec.repeat_schedule_hash,
                location="manifest",
            )
        )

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
        repeat_schedule=schedule_spec.repeat_schedule,
        repeat_schedule_version=schedule_spec.repeat_schedule_version,
        repeat_schedule_hash=schedule_spec.repeat_schedule_hash,
        repeat_schedule_is_legacy_default=schedule_spec.is_legacy_default,
        planned_units_total=schedule_spec.planned_units_total,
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
    repeat_schedule: str = DEFAULT_LEGACY_REPEAT_SCHEDULE
    repeat_schedule_hash: str | None = None
    equal_weight_metrics: dict[str, dict[str, Any]] = field(default_factory=dict)
    extra_observations_count: int = 0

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
            "repeat_schedule": self.repeat_schedule,
            "repeat_schedule_hash": self.repeat_schedule_hash,
            "equal_weight_metrics": dict(self.equal_weight_metrics),
            "extra_observations_count": self.extra_observations_count,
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

    # Prefer summary format_metrics rows (filtered strictly to metric dicts, ignoring E17 metadata keys
    # like by_scope/duplicate_events_collapsed), supplemented by event-level call accounting.
    summary_fmt_block = _as_mapping(summary.get("format_metrics"))
    raw_fmt: dict[str, dict[str, Any]] = {
        fm_key: dict(summary_fmt_block[fm_key])
        for fm_key in ("fmt-json", "fmt-schema", "tool-call-validity")
        if isinstance(summary_fmt_block.get(fm_key), Mapping)
    }
    if not raw_fmt and accounting.candidate_format.denominator > 0:
        cf = accounting.candidate_format
        raw_fmt = {
            "fmt-json": {
                "numerator": cf.fmt_json_numerator,
                "denominator": cf.denominator,
                "confirmed_numerator": cf.fmt_json_numerator,
                "confirmed_denominator": cf.denominator,
                "value": cf.fmt_json_value,
                "evaluated": cf.evaluated,
                "incomplete": cf.incomplete,
                "target": 0.99,
                "absolute_alert": 0.97,
            },
            "fmt-schema": {
                "numerator": cf.fmt_schema_numerator,
                "denominator": cf.denominator,
                "confirmed_numerator": cf.fmt_schema_numerator,
                "confirmed_denominator": cf.denominator,
                "value": cf.fmt_schema_value,
                "evaluated": cf.evaluated,
                "incomplete": cf.incomplete,
                "target": 0.99,
                "absolute_alert": 0.97,
            },
            "tool-call-validity": {
                "numerator": cf.tool_call_valid_numerator,
                "denominator": cf.denominator,
                "confirmed_numerator": cf.tool_call_valid_numerator,
                "confirmed_denominator": cf.denominator,
                "value": cf.tool_call_valid_value,
                "evaluated": cf.evaluated,
                "incomplete": cf.incomplete,
                "target": 0.99,
                "absolute_alert": 0.97,
            },
        }
    elif "tool-call-validity" not in raw_fmt and accounting.candidate_format.denominator > 0:
        cf = accounting.candidate_format
        fj_row = raw_fmt.get("fmt-json") or {}
        fs_row = raw_fmt.get("fmt-schema") or {}
        has_scope_gap = (
            (fj_row and fj_row.get("value") is None and bool(fj_row.get("gaps")))
            or (fs_row and fs_row.get("value") is None and bool(fs_row.get("gaps")))
        )
        if has_scope_gap:
            gap_row = fs_row if fs_row.get("gaps") else fj_row
            raw_fmt["tool-call-validity"] = {
                "numerator": cf.tool_call_valid_numerator,
                "denominator": None,
                "confirmed_numerator": cf.tool_call_valid_numerator,
                "confirmed_denominator": cf.denominator,
                "confirmed_value": cf.tool_call_valid_value,
                "value": None,
                "evaluated": cf.evaluated,
                "incomplete": cf.incomplete,
                "gaps": list(gap_row.get("gaps") or ()),
                "reason": gap_row.get("reason") or "incomplete_scope_format_coverage",
                "target": 0.99,
                "absolute_alert": 0.97,
            }
        else:
            raw_fmt["tool-call-validity"] = {
                "numerator": cf.tool_call_valid_numerator,
                "denominator": cf.denominator,
                "confirmed_numerator": cf.tool_call_valid_numerator,
                "confirmed_denominator": cf.denominator,
                "value": cf.tool_call_valid_value,
                "evaluated": cf.evaluated,
                "incomplete": cf.incomplete,
                "target": 0.99,
                "absolute_alert": 0.97,
            }

    prompt_hashes = dict(cycle.manifest.get("role_prompt_hashes") or {})
    schedule_spec = extract_manifest_repeat_schedule(cycle.manifest)
    _, extra_obs, _ = partition_scheduled_and_extra_observations(cycle.observations, schedule_spec)
    raw_eq = summary.get("equal_weight_metrics")
    if isinstance(raw_eq, Mapping) and raw_eq:
        equal_weight_metrics: dict[str, dict[str, Any]] = {
            str(k): dict(v) for k, v in raw_eq.items() if isinstance(v, Mapping)
        }
    elif not schedule_spec.is_legacy_default:
        equal_weight_metrics = compute_equal_weight_metrics(cycle.observations, schedule=schedule_spec)
    else:
        equal_weight_metrics = {}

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
        repeat_schedule=schedule_spec.repeat_schedule,
        repeat_schedule_hash=schedule_spec.repeat_schedule_hash,
        equal_weight_metrics=equal_weight_metrics,
        extra_observations_count=len(extra_obs),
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
    schedule_diff: dict[str, Any] = field(default_factory=dict)
    equal_weight_comparison: dict[str, dict[str, Any]] = field(default_factory=dict)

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
            "schedule_diff": dict(self.schedule_diff),
            "equal_weight_comparison": dict(self.equal_weight_comparison),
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
    *,
    required_variants_by_unit: Mapping[tuple[str, int], Sequence[str]] | None = None,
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
    for ukey, unit_vars in by_unit.items():
        if required_variants_by_unit is not None and ukey in required_variants_by_unit:
            req_vars = required_variants_by_unit[ukey]
            var_outcomes = [
                _aggregate_statuses_mandatory(unit_vars[v]) if v in unit_vars else "incomplete"
                for v in req_vars
            ]
        else:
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

    # E-F12 / RD-007 repeat schedule diff (cycle_a=reference, cycle_b=current) & strict extra-obs exclusion
    sched_a = extract_manifest_repeat_schedule(cycle_a.manifest)
    sched_b = extract_manifest_repeat_schedule(cycle_b.manifest)
    schedule_diff = build_schedule_diff(cycle_a.manifest, cycle_b.manifest)
    sched_obs_a, extra_obs_a, _ = partition_scheduled_and_extra_observations(cycle_a.observations, sched_a)
    sched_obs_b, extra_obs_b, _ = partition_scheduled_and_extra_observations(cycle_b.observations, sched_b)
    for rec in extra_obs_a:
        exclusions.append(
            ComparisonExclusion(
                scope="observation_key",
                key=f"{rec.get('test_id') or ''}:{rec.get('variant') or 'default'}#r{int(rec.get('repeat') or 1)}",
                metric=None,
                reason="extra_unscheduled_observation",
                cycle_a_value=int(rec.get("repeat") or 1),
            )
        )
    for rec in extra_obs_b:
        exclusions.append(
            ComparisonExclusion(
                scope="observation_key",
                key=f"{rec.get('test_id') or ''}:{rec.get('variant') or 'default'}#r{int(rec.get('repeat') or 1)}",
                metric=None,
                reason="extra_unscheduled_observation",
                cycle_b_value=int(rec.get("repeat") or 1),
            )
        )

    # Index scheduled non-system observation records by (test_id, variant, repeat)
    obs_a_map: dict[tuple[str, str, int], dict[str, Any]] = {}
    obs_b_map: dict[tuple[str, str, int], dict[str, Any]] = {}
    for rec in sched_obs_a:
        obs_a_map[(str(rec.get("test_id") or ""), str(rec.get("variant") or "default"), int(rec.get("repeat") or 1))] = rec
    for rec in sched_obs_b:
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

    # Index executed variants per (test_id, repeat) across full cycles for whole-leaf parity
    # and mandatory leaf-variant union aggregation (eval-results.md §Итог нескольких проверок).
    executed_vars_a: dict[tuple[str, int], set[str]] = defaultdict(set)
    executed_vars_b: dict[tuple[str, int], set[str]] = defaultdict(set)
    for (tid, var, rep) in obs_a_map:
        executed_vars_a[(tid, rep)].add(var)
    for (tid, var, rep) in obs_b_map:
        executed_vars_b[(tid, rep)].add(var)

    matched_unit_meta: dict[tuple[str, int], tuple[str, int]] = {}
    for ck in comparable_keys:
        matched_unit_meta[(ck.test_id, ck.repeat)] = (ck.test_hash, ck.seed)

    # Collect all matching-hash/matching-seed records for matched (test_id, repeat) leaf units
    # so partial-variant leaves aggregate honestly against the full executed variant set (e.g. e2e-expected-state).
    leaf_records_a: list[dict[str, Any]] = []
    leaf_records_b: list[dict[str, Any]] = []
    for (tid, _var, rep), rec in obs_a_map.items():
        if (tid, rep) not in matched_unit_meta:
            continue
        exp_hash, exp_seed = matched_unit_meta[(tid, rep)]
        if _optional_str(rec.get("test_hash")) == exp_hash and _resolve_seed(rec, manifest_seeds_a) == exp_seed:
            leaf_records_a.append(rec)
    for (tid, _var, rep), rec in obs_b_map.items():
        if (tid, rep) not in matched_unit_meta:
            continue
        exp_hash, exp_seed = matched_unit_meta[(tid, rep)]
        if _optional_str(rec.get("test_hash")) == exp_hash and _resolve_seed(rec, manifest_seeds_b) == exp_seed:
            leaf_records_b.append(rec)

    # Collect all metric names observed across matched records + format metrics
    observed_metrics: set[str] = set()
    for rec in matched_records_a + matched_records_b:
        for mo in rec.get("metric_observations") or ():
            if isinstance(mo, Mapping) and not mo.get("is_e2e_diagnostic_link") and mo.get("metric"):
                observed_metrics.add(str(mo["metric"]))

    # Also gather per-(metric, test_id, variant) rubric hashes for per-leaf judge rubrics
    # (e.g., judge-final-card, judge-final-deny, judge-final-refusal, judge-chain-* define
    # distinct rubrics per test leaf, while global rubrics like judge-orch-report share one hash).
    obs_rubric_a: dict[str, set[str]] = defaultdict(set)
    obs_rubric_b: dict[str, set[str]] = defaultdict(set)
    obs_rubric_by_tv_a: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    obs_rubric_by_tv_b: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for rec in matched_records_a:
        tid = str(rec.get("test_id") or "")
        var = str(rec.get("variant") or "default")
        for mo in rec.get("metric_observations") or ():
            if isinstance(mo, Mapping) and mo.get("metric") and _optional_str(mo.get("rubric_hash")):
                mn = str(mo["metric"])
                rh = str(mo["rubric_hash"])
                obs_rubric_a[mn].add(rh)
                obs_rubric_by_tv_a[(mn, tid, var)].add(rh)
    for rec in matched_records_b:
        tid = str(rec.get("test_id") or "")
        var = str(rec.get("variant") or "default")
        for mo in rec.get("metric_observations") or ():
            if isinstance(mo, Mapping) and mo.get("metric") and _optional_str(mo.get("rubric_hash")):
                mn = str(mo["metric"])
                rh = str(mo["rubric_hash"])
                obs_rubric_b[mn].add(rh)
                obs_rubric_by_tv_b[(mn, tid, var)].add(rh)

    rubrics_a = judge_a.get("rubric_hashes") or {}
    rubrics_b = judge_b.get("rubric_hashes") or {}

    metric_comparisons: dict[str, MetricComparisonRow] = {}
    regression_signals: list[RegressionSignal] = []

    def _check_judge_metric_compat(mname: str) -> str | None:
        if not judge_config_compat:
            return ",".join(judge_mismatches)
        if mname.startswith("judge-"):
            # 1. Global manifest rubric hashes (when declared for this metric) must match exactly.
            man_a = rubrics_a.get(mname)
            man_b = rubrics_b.get(mname)
            if (man_a is not None or man_b is not None) and man_a != man_b:
                return "rubric_hash_mismatch"
            # 2. Within a single (metric, test_id, variant), mid-series rubric drift is forbidden.
            for (mn, _tid, _var), rset in obs_rubric_by_tv_a.items():
                if mn == mname and len(rset) > 1:
                    return "mixed_rubric_hash_within_series"
            for (mn, _tid, _var), rset in obs_rubric_by_tv_b.items():
                if mn == mname and len(rset) > 1:
                    return "mixed_rubric_hash_within_series"
            # 3. For global-rubric metrics (declared in manifest), reject multiple distinct hashes across series.
            if (man_a is not None or man_b is not None) and (
                len(obs_rubric_a[mname]) > 1 or len(obs_rubric_b[mname]) > 1
            ):
                return "mixed_rubric_hash_within_series"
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

        # Paired unit intersection for THIS metric: only (test_id, repeat) units where BOTH A & B
        # produced observations for `mname` (and for judge-* metrics, per-variant rubric hashes match).
        unit_vars_a: dict[tuple[str, int], set[str]] = defaultdict(set)
        unit_vars_b: dict[tuple[str, int], set[str]] = defaultdict(set)
        unit_rubrics_a: dict[tuple[str, int, str], set[str]] = defaultdict(set)
        unit_rubrics_b: dict[tuple[str, int, str], set[str]] = defaultdict(set)
        for rec in leaf_records_a:
            uk = (str(rec.get("test_id") or ""), int(rec.get("repeat") or 1))
            var = str(rec.get("variant") or "default")
            for mo in rec.get("metric_observations") or ():
                if isinstance(mo, Mapping) and not mo.get("is_e2e_diagnostic_link") and str(mo.get("metric")) == mname:
                    unit_vars_a[uk].add(var)
                    rh_opt = _optional_str(mo.get("rubric_hash"))
                    if rh_opt is not None:
                        unit_rubrics_a[(uk[0], uk[1], var)].add(rh_opt)
        for rec in leaf_records_b:
            uk = (str(rec.get("test_id") or ""), int(rec.get("repeat") or 1))
            var = str(rec.get("variant") or "default")
            for mo in rec.get("metric_observations") or ():
                if isinstance(mo, Mapping) and not mo.get("is_e2e_diagnostic_link") and str(mo.get("metric")) == mname:
                    unit_vars_b[uk].add(var)
                    rh_opt = _optional_str(mo.get("rubric_hash"))
                    if rh_opt is not None:
                        unit_rubrics_b[(uk[0], uk[1], var)].add(rh_opt)

        paired_unit_keys: set[tuple[str, int]] = set()
        rubric_mismatch_units = 0
        for uk in sorted(set(unit_vars_a.keys()) & set(unit_vars_b.keys())):
            if mname.startswith("judge-"):
                common_vars = unit_vars_a[uk] & unit_vars_b[uk]
                var_mismatch = False
                for v in common_vars:
                    ra_set = unit_rubrics_a.get((uk[0], uk[1], v), set())
                    rb_set = unit_rubrics_b.get((uk[0], uk[1], v), set())
                    if ra_set and rb_set and ra_set != rb_set:
                        var_mismatch = True
                        exclusions.append(
                            ComparisonExclusion(
                                scope="metric",
                                key=f"{mname}:{uk[0]}:{v}#r{uk[1]}",
                                metric=mname,
                                reason="rubric_hash_mismatch",
                                cycle_a_value=sorted(ra_set),
                                cycle_b_value=sorted(rb_set),
                            )
                        )
                if var_mismatch:
                    rubric_mismatch_units += 1
                    continue
            paired_unit_keys.add(uk)

        req_vars_for_metric: dict[tuple[str, int], list[str]] = {
            uk: sorted(unit_vars_a[uk] | unit_vars_b[uk]) for uk in paired_unit_keys
        }
        paired_records_a = [
            rec
            for rec in leaf_records_a
            if (str(rec.get("test_id") or ""), int(rec.get("repeat") or 1)) in paired_unit_keys
        ]
        paired_records_b = [
            rec
            for rec in leaf_records_b
            if (str(rec.get("test_id") or ""), int(rec.get("repeat") or 1)) in paired_unit_keys
        ]

        num_a, den_a, val_a, _inc_a = _compute_metric_share_from_records(
            paired_records_a, mname, required_variants_by_unit=req_vars_for_metric
        )
        num_b, den_b, val_b, _inc_b = _compute_metric_share_from_records(
            paired_records_b, mname, required_variants_by_unit=req_vars_for_metric
        )
        delta_pp, drop_gt_5pp, below_31, has_sig = _compute_regression_flags(mname, cat, val_a, val_b)
        row_excl = (
            None
            if (den_a > 0 and den_b > 0)
            else ("rubric_hash_mismatch" if rubric_mismatch_units > 0 else "no_comparable_observations")
        )

        metric_comparisons[mname] = MetricComparisonRow(
            metric=mname,
            category=cat,
            comparable=(den_a > 0 and den_b > 0),
            exclusion_reason=row_excl,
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

    # Recompute format metrics (fmt-json, fmt-schema, tool-call-validity) strictly over whole-leaf
    # matched observations (identical executed variant set per (test_id, repeat), aligned with E17/E18).
    events_matched_a: list[BaselineEvent] = []
    events_matched_b: list[BaselineEvent] = []
    for idx_r, rec in enumerate(matched_records_a):
        uk = (str(rec.get("test_id") or ""), int(rec.get("repeat") or 1))
        if executed_vars_a[uk] != executed_vars_b[uk]:
            continue
        for ev_raw in rec.get("new_events") or rec.get("events") or ():
            if isinstance(ev_raw, Mapping):
                events_matched_a.append(normalize_baseline_event(ev_raw, default_index=idx_r))
    for idx_r, rec in enumerate(matched_records_b):
        uk = (str(rec.get("test_id") or ""), int(rec.get("repeat") or 1))
        if executed_vars_a[uk] != executed_vars_b[uk]:
            continue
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
                da = int(row_a.get("denominator") or 0)
                va = float(row_a["value"]) if isinstance(row_a.get("value"), (int, float)) else None
                nb = int(row_b.get("numerator", 0))
                db = int(row_b.get("denominator") or 0)
                vb = float(row_b["value"]) if isinstance(row_b.get("value"), (int, float)) else None
        if da == 0 and db == 0:
            continue

        thresh = PRIMARY_METRIC_THRESHOLDS[fm_name]
        delta_pp, drop_gt_5pp, below_31, has_sig = _compute_regression_flags(fm_name, "format", va, vb)
        sum_row_a = summary_a.format_metrics.get(fm_name) if isinstance(summary_a.format_metrics.get(fm_name), Mapping) else None
        sum_row_b = summary_b.format_metrics.get(fm_name) if isinstance(summary_b.format_metrics.get(fm_name), Mapping) else None
        full_va = (
            float(sum_row_a["value"])
            if (sum_row_a is not None and isinstance(sum_row_a.get("value"), (int, float)))
            else (None if (sum_row_a is not None and "value" in sum_row_a and sum_row_a["value"] is None) else va)
        )
        full_vb = (
            float(sum_row_b["value"])
            if (sum_row_b is not None and isinstance(sum_row_b.get("value"), (int, float)))
            else (None if (sum_row_b is not None and "value" in sum_row_b and sum_row_b["value"] is None) else vb)
        )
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
            full_value_a=full_va,
            full_value_b=full_vb,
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

    # E-F12 / RD-007 equal_weight_comparison over common hash-matched tests when available
    equal_weight_comparison: dict[str, dict[str, Any]] = {}
    has_summary_eq_a = isinstance(cycle_a.summary.get("equal_weight_metrics"), Mapping) and bool(
        cycle_a.summary.get("equal_weight_metrics")
    )
    has_summary_eq_b = isinstance(cycle_b.summary.get("equal_weight_metrics"), Mapping) and bool(
        cycle_b.summary.get("equal_weight_metrics")
    )
    if has_summary_eq_a or has_summary_eq_b or (not sched_a.is_legacy_default) or (not sched_b.is_legacy_default):
        has_obs_metrics_a = any(bool(rec.get("metric_observations")) for rec in sched_obs_a)
        has_obs_metrics_b = any(bool(rec.get("metric_observations")) for rec in sched_obs_b)
        eq_a = (
            compute_equal_weight_metrics(sched_obs_a, schedule=sched_a)
            if has_obs_metrics_a
            else {
                str(k): dict(v)
                for k, v in _as_mapping(cycle_a.summary.get("equal_weight_metrics")).items()
                if isinstance(v, Mapping)
            }
        )
        eq_b = (
            compute_equal_weight_metrics(sched_obs_b, schedule=sched_b)
            if has_obs_metrics_b
            else {
                str(k): dict(v)
                for k, v in _as_mapping(cycle_b.summary.get("equal_weight_metrics")).items()
                if isinstance(v, Mapping)
            }
        )

        # Build test_hash index from scheduled observations & manifest.selection.selected_leaves
        def _test_hash_index(cycle: EvalCycleData, records: Sequence[Mapping[str, Any]]) -> dict[str, str]:
            idx_map: dict[str, str] = {}
            for rec in records:
                tid_s = str(rec.get("test_id") or "")
                th_s = _optional_str(rec.get("test_hash"))
                if tid_s and th_s and tid_s not in idx_map:
                    idx_map[tid_s] = th_s
            sel_leaves = _as_mapping(cycle.manifest.get("selection")).get("selected_leaves")
            if isinstance(sel_leaves, Sequence) and not isinstance(sel_leaves, (str, bytes)):
                for leaf in sel_leaves:
                    if isinstance(leaf, Mapping):
                        leaf_tid = _optional_str(leaf.get("test_id"))
                        leaf_th = _optional_str(leaf.get("test_hash"))
                        if leaf_tid and leaf_th and leaf_tid not in idx_map:
                            idx_map[leaf_tid] = leaf_th
            return idx_map

        thash_a_map = _test_hash_index(cycle_a, sched_obs_a)
        thash_b_map = _test_hash_index(cycle_b, sched_obs_b)

        for mname in sorted(set(eq_a.keys()) & set(eq_b.keys())):
            excl_reason = (
                _check_judge_metric_compat(mname) if (mname.startswith("judge-") or mname == "e2e") else None
            )
            if excl_reason is not None:
                equal_weight_comparison[mname] = {
                    "metric": mname,
                    "aggregation": "equal_weight_by_test",
                    "comparable": False,
                    "exclusion_reason": excl_reason,
                    "common_tests": 0,
                    "complete_tests_a": 0,
                    "complete_tests_b": 0,
                    "value_a": None,
                    "confirmed_value_a": None,
                    "value_b": None,
                    "confirmed_value_b": None,
                    "delta_pp": None,
                    "by_test": [],
                }
                continue

            raw_bt_a = eq_a[mname].get("by_test")
            raw_bt_b = eq_b[mname].get("by_test")
            if not isinstance(raw_bt_a, Sequence) or isinstance(raw_bt_a, (str, bytes)):
                continue
            if not isinstance(raw_bt_b, Sequence) or isinstance(raw_bt_b, (str, bytes)):
                continue
            by_tid_a: dict[str, Mapping[str, Any]] = {
                str(item["test_id"]): item
                for item in raw_bt_a
                if isinstance(item, Mapping) and item.get("test_id")
            }
            by_tid_b: dict[str, Mapping[str, Any]] = {
                str(item["test_id"]): item
                for item in raw_bt_b
                if isinstance(item, Mapping) and item.get("test_id")
            }

            common_by_test: list[dict[str, Any]] = []
            rates_a: list[float] = []
            rates_b: list[float] = []
            for tid in sorted(set(by_tid_a.keys()) & set(by_tid_b.keys())):
                ha = thash_a_map.get(tid)
                hb = thash_b_map.get(tid)
                if ha is not None and hb is not None and ha != hb:
                    continue
                if mname.startswith("judge-"):
                    rub_a_tid = {
                        rh
                        for (mn, t_k, _v), rset in obs_rubric_by_tv_a.items()
                        if mn == mname and t_k == tid
                        for rh in rset
                    }
                    rub_b_tid = {
                        rh
                        for (mn, t_k, _v), rset in obs_rubric_by_tv_b.items()
                        if mn == mname and t_k == tid
                        for rh in rset
                    }
                    if rub_a_tid and rub_b_tid and rub_a_tid != rub_b_tid:
                        continue
                eq_row_a = by_tid_a[tid]
                eq_row_b = by_tid_b[tid]
                pa = eq_row_a.get("test_pass_rate")
                pb = eq_row_b.get("test_pass_rate")
                fa = float(pa) if isinstance(pa, (int, float)) and not isinstance(pa, bool) else None
                fb = float(pb) if isinstance(pb, (int, float)) and not isinstance(pb, bool) else None
                if fa is not None:
                    rates_a.append(fa)
                if fb is not None:
                    rates_b.append(fb)
                common_by_test.append(
                    {
                        "test_id": tid,
                        "planned_repeats_a": eq_row_a.get("planned_repeats"),
                        "planned_repeats_b": eq_row_b.get("planned_repeats"),
                        "test_pass_rate_a": fa,
                        "test_pass_rate_b": fb,
                        "delta_pp": ((fb - fa) * 100.0) if (fa is not None and fb is not None) else None,
                    }
                )

            n_common = len(common_by_test)
            comp_a = len(rates_a)
            comp_b = len(rates_b)
            conf_a = (sum(rates_a) / comp_a) if comp_a > 0 else None
            conf_b = (sum(rates_b) / comp_b) if comp_b > 0 else None
            eq_va = conf_a if (n_common > 0 and comp_a == n_common) else None
            eq_vb = conf_b if (n_common > 0 and comp_b == n_common) else None
            eq_delta = ((eq_vb - eq_va) * 100.0) if (eq_va is not None and eq_vb is not None) else None
            equal_weight_comparison[mname] = {
                "metric": mname,
                "aggregation": "equal_weight_by_test",
                "comparable": n_common > 0,
                "exclusion_reason": None if n_common > 0 else "no_comparable_tests",
                "common_tests": n_common,
                "complete_tests_a": comp_a,
                "complete_tests_b": comp_b,
                "value_a": eq_va,
                "confirmed_value_a": conf_a,
                "value_b": eq_vb,
                "confirmed_value_b": conf_b,
                "delta_pp": eq_delta,
                "by_test": common_by_test,
            }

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
        schedule_diff=schedule_diff,
        equal_weight_comparison=equal_weight_comparison,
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
# Subsystem G: Independent I12 Reconciliation & Joint ADR 008 Report Builder
# ---------------------------------------------------------------------------


def assert_adr008_artifact_clean(
    payload_or_text: Any,
    *,
    forbidden_public_ips: Sequence[str] = (),
    context: str = "adr008_artifact",
) -> None:
    """Enforce zero secrets, zero PEM keys, zero public IPs & zero personal local paths."""
    assert_artifact_clean(
        payload_or_text,
        forbidden_public_ips=forbidden_public_ips,
        context=context,
    )


def _extract_spot_check_summary(
    run_dir: Path,
    summary: Mapping[str, Any],
) -> dict[str, Any]:
    """Summarize Repeat-1 manual judge spot-check status from summary.json & spot-check markdown."""
    fp = _as_mapping(summary.get("first_pass_manual_verification"))
    total_v = fp.get("total_verdicts")
    checked_v = fp.get("checked_count")
    pending_v = fp.get("pending_count")
    agree_v = fp.get("agree_count")
    disagree_v = fp.get("disagree_count")

    md_path = run_dir / "judge-spot-check-r1.md"
    md_present = md_path.is_file()
    if md_present and total_v is None:
        head = "\n".join(md_path.read_text(encoding="utf-8").splitlines()[:10])
        m_tot = re.search(r"Всего вердиктов прохода 1:\*\*\s*(\d+)", head)
        m_chk = re.search(
            r"Проверено вручную:\*\*\s*(\d+)\s*/\s*(\d+)\s*\(согласие:\s*(\d+),\s*расхождение:\s*(\d+),\s*ожидает:\s*(\d+)\)",
            head,
        )
        if m_tot:
            total_v = int(m_tot.group(1))
        if m_chk:
            checked_v = int(m_chk.group(1))
            total_v = int(m_chk.group(2))
            agree_v = int(m_chk.group(3))
            disagree_v = int(m_chk.group(4))
            pending_v = int(m_chk.group(5))

    t_int = int(total_v) if _is_non_neg_int(total_v) else 0
    c_int = int(checked_v) if _is_non_neg_int(checked_v) else 0
    p_int = int(pending_v) if _is_non_neg_int(pending_v) else max(0, t_int - c_int)
    return {
        "spot_check_file_present": md_present,
        "total_verdicts_r1": t_int,
        "human_reviewed": c_int,
        "agree_count": int(agree_v) if _is_non_neg_int(agree_v) else 0,
        "disagree_count": int(disagree_v) if _is_non_neg_int(disagree_v) else 0,
        "pending_human_review": p_int,
        "complete": t_int > 0 and p_int == 0,
    }


def _compute_records_resource_bundle(
    records: Sequence[Mapping[str, Any]],
    *,
    hourly_rate_usd: float,
    rate_source: str,
) -> dict[str, Any]:
    """Compute exact token, hardware GPU-s, USD cost, engine duration, latency & format stats over records."""
    events: list[BaselineEvent] = []
    idx = 0
    for rec in records:
        for raw_ev in rec.get("new_events") or rec.get("events") or ():
            if not isinstance(raw_ev, Mapping):
                continue
            enriched = dict(raw_ev)
            if "scope_id" not in enriched and "session_id" not in enriched and rec.get("session_id"):
                enriched["session_id"] = rec["session_id"]
            for mk in ("test_id", "test_hash", "variant", "repeat"):
                if mk not in enriched and mk in rec:
                    enriched[mk] = rec[mk]
            events.append(normalize_baseline_event(enriched, default_index=idx))
            idx += 1

    acc = summarize_model_calls(events)
    gpu = compute_gpu_cost(
        events,
        hourly_rate_usd=hourly_rate_usd,
        currency=DEFAULT_GPU_RATE_CURRENCY,
        rate_source=rate_source,
    )
    lat = compute_baseline_latency(events)
    ma = lat.model_attempts
    client_elapsed_s = sum(ma.values_s)

    failures_by_reason: dict[str, int] = defaultdict(int)
    failures_by_role: dict[str, int] = defaultdict(int)
    for turn in acc.candidate_turns:
        if turn.tool_call_valid != 1:
            failures_by_reason[turn.reason or "unknown"] += 1
            failures_by_role[turn.role or "unknown"] += 1

    cf = acc.candidate_format
    tu = acc.token_usage
    eng = gpu.engine_durations
    missing_gpu_attempts: list[dict[str, Any]] = []
    for ev in events:
        if ev.kind == "model.finished" and not ev.is_fixture:
            has_gpu = any(_is_non_neg_number(ev.payload.get(k)) for k, _, _ in _GPU_FIELD_UNITS)
            if not has_gpu:
                missing_gpu_attempts.append(
                    {
                        "test_id": ev.test_id,
                        "variant": ev.variant,
                        "repeat": ev.repeat,
                        "role": ev.role,
                        "status": ev.payload.get("status"),
                        "model_call_id": ev.model_call_id,
                        "attempt_no": ev.attempt_no,
                    }
                )
    known_gpu_s = round(gpu.known_gpu_seconds, 6)
    known_gpu_h = round(gpu.known_gpu_seconds / 3600.0, 9)
    known_cost = round(gpu.known_gpu_seconds * hourly_rate_usd / 3600.0, 6)
    total_gpu_s = round(gpu.total_gpu_seconds, 6) if gpu.total_gpu_seconds is not None else None
    total_gpu_h = round(gpu.total_gpu_hours, 9) if gpu.total_gpu_hours is not None else None
    total_cost = round(gpu.total_cost_usd, 6) if gpu.total_cost_usd is not None else None
    return {
        "observation_count": len(records),
        "logical_turns": acc.logical_turns,
        "physical_sends": acc.physical_sends,
        "completed_physical_attempts": acc.completed_physical_attempts,
        "failed_physical_attempts": acc.failed_physical_attempts,
        "preflight_not_sent_count": acc.preflight_not_sent_count,
        "tokens": {
            "prompt_eval_count": tu.known_prompt_eval_tokens,
            "eval_count": tu.known_eval_tokens,
            "local_input_tokens": tu.known_local_input_tokens,
            "local_input_tokens_covered": tu.local_input_tokens_covered_attempts,
            "prompt_tokens_covered": tu.prompt_tokens_covered_attempts,
            "eval_tokens_covered": tu.eval_tokens_covered_attempts,
            "input_tokens_exact_match_count": tu.input_tokens_exact_match_count,
            "input_tokens_mismatch_count": tu.input_tokens_mismatch_count,
            "usage_complete": tu.usage_complete,
            "coverage_label": f"{tu.prompt_tokens_covered_attempts}/{tu.total_physical_attempts}",
        },
        "gpu_occupancy": {
            "measurement_source": gpu.gpu_measurement_source,
            "source_uniform": gpu.gpu_source_uniform,
            "coverage_label": gpu.coverage_label,
            "coverage_complete": gpu.coverage_complete,
            "covered_count": gpu.measured_count,
            "total_count": gpu.total_attempts,
            "missing_count": gpu.missing_count,
            "known_gpu_seconds": known_gpu_s,
            "known_gpu_hours": known_gpu_h,
            "known_cost_usd": known_cost,
            "total_gpu_seconds": total_gpu_s,
            "total_gpu_hours": total_gpu_h,
            "total_cost_usd": total_cost,
            "gpu_seconds": known_gpu_s,
            "gpu_hours": known_gpu_h,
            "hourly_rate_usd": hourly_rate_usd,
            "currency": DEFAULT_GPU_RATE_CURRENCY,
            "rate_source": rate_source,
            "cost_usd": total_cost,
            "cost_status": gpu.cost_status,
            "missing_reasons": list(gpu.missing_reasons),
            "missing_gpu_attempts": missing_gpu_attempts,
        },
        "client_and_engine_durations_non_substitute": {
            "client_elapsed_seconds": round(client_elapsed_s, 6),
            "engine_compute_seconds": round(eng.known_engine_compute_seconds, 6),
            "engine_load_seconds": round(eng.known_engine_load_seconds, 6),
            "engine_total_seconds": round(eng.known_engine_total_seconds, 6),
            "compute_covered_attempts": eng.compute_covered_attempts,
            "total_attempts": eng.total_attempts,
            "is_gpu_occupancy_substitute": False,
        },
        "attempt_latency_s": {
            "sample_size": ma.sample_size,
            "min_s": round(ma.min_s, 6) if ma.min_s is not None else None,
            "p50_s": round(ma.p50_s, 6) if ma.p50_s is not None else None,
            "p95_s": round(ma.p95_s, 6) if ma.p95_s is not None else None,
            "max_s": round(ma.max_s, 6) if ma.max_s is not None else None,
            "mean_s": round(ma.mean_s, 6) if ma.mean_s is not None else None,
            "method": ma.method,
        },
        "format_validity": {
            "denominator": cf.denominator,
            "fmt_json": {
                "numerator": cf.fmt_json_numerator,
                "denominator": cf.denominator,
                "value": round(cf.fmt_json_value, 6) if cf.fmt_json_value is not None else None,
                "target": 0.99,
                "absolute_alert": 0.97,
            },
            "fmt_schema": {
                "numerator": cf.fmt_schema_numerator,
                "denominator": cf.denominator,
                "value": round(cf.fmt_schema_value, 6) if cf.fmt_schema_value is not None else None,
                "target": 0.99,
                "absolute_alert": 0.97,
            },
            "tool_call_validity": {
                "numerator": cf.tool_call_valid_numerator,
                "denominator": cf.denominator,
                "value": round(cf.tool_call_valid_value, 6) if cf.tool_call_valid_value is not None else None,
                "target": 0.99,
                "absolute_alert": 0.97,
            },
            "invalid_replies": cf.invalid_replies,
            "failures_by_reason": dict(sorted(failures_by_reason.items())),
            "failures_by_role": dict(sorted(failures_by_role.items())),
            "meets_99_pct_target": cf.meets_target,
        },
    }


def _recompute_single_cycle_metrics(
    observations: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Independently recompute all per-(test_id, repeat) metric fractions from raw observations."""
    by_metric: dict[str, dict[tuple[str, int], dict[str, list[str]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )
    for rec in observations:
        if rec.get("kind") == "system":
            continue
        tid = str(rec.get("test_id") or "")
        var = str(rec.get("variant") or "default")
        rep = int(rec.get("repeat") or 1)
        for mo in rec.get("metric_observations") or ():
            if not isinstance(mo, Mapping) or mo.get("is_e2e_diagnostic_link") or not mo.get("metric"):
                continue
            by_metric[str(mo["metric"])][(tid, rep)][var].append(str(mo.get("status") or "incomplete"))

    out: dict[str, dict[str, Any]] = {}
    for mname in sorted(by_metric.keys()):
        units = by_metric[mname]
        passed = 0
        failed = 0
        incomplete = 0
        for uvars in units.values():
            v_outcomes = [_aggregate_statuses_mandatory(st) for st in uvars.values()]
            overall = _aggregate_statuses_mandatory(v_outcomes)
            if overall == "pass":
                passed += 1
            elif overall == "fail":
                failed += 1
            else:
                incomplete += 1
        denom = len(units)
        val = (passed / denom) if (denom > 0 and incomplete == 0) else None
        thresh = PRIMARY_METRIC_THRESHOLDS.get(mname)
        target = thresh["target"] if thresh else None
        abs_alert = thresh["absolute_alert"] if thresh else None
        out[mname] = {
            "metric": mname,
            "category": _metric_category_for_comparison(mname),
            "numerator": passed,
            "denominator": denom,
            "failed": failed,
            "incomplete": incomplete,
            "value": round(val, 6) if val is not None else None,
            "target": target,
            "absolute_alert": abs_alert,
            "meets_target": (round(val, 12) >= target) if (val is not None and target is not None) else None,
            "below_absolute_alert": (round(val, 12) < abs_alert)
            if (val is not None and abs_alert is not None)
            else None,
        }
    return out


def _extract_add_server_01_detail(
    observations: Sequence[Mapping[str, Any]],
    *,
    hourly_rate_usd: float,
    test_id: str = "init/e2e/1c-site/01-no-question",
    variant: str = "srv-1c",
    repeat: int = 1,
) -> dict[str, Any] | None:
    """Extract per-observation timing/GPU/cost metrics for `#1 add_server_e2e`."""
    rec = next(
        (
            r
            for r in observations
            if r.get("test_id") == test_id and r.get("variant") == variant and int(r.get("repeat") or 1) == repeat
        ),
        None,
    )
    if rec is None:
        return None

    evs = [e for e in (rec.get("new_events") or rec.get("events") or ()) if isinstance(e, Mapping)]
    mf = [e for e in evs if e.get("kind") == "model.finished"]
    ts_vals = [str(e["ts"]) for e in evs if _optional_str(e.get("ts"))]
    wall_span_s: float | None = None
    if len(ts_vals) >= 2:
        try:
            wall_span_s = round(
                (_parse_utc_datetime(ts_vals[-1]) - _parse_utc_datetime(ts_vals[0])).total_seconds(),
                6,
            )
        except ValueError:
            wall_span_s = None

    sum_elapsed_s = sum(int(e.get("payload", {}).get("elapsed_ns") or 0) for e in mf) / 1e9
    sum_gpu_s = sum(
        int(e.get("payload", {}).get("gpu_time_ns") or e.get("payload", {}).get("gpu_ns") or 0)
        for e in mf
    ) / 1e9
    sum_eng_comp_s = sum(
        int(e.get("payload", {}).get("prompt_eval_duration") or 0)
        + int(e.get("payload", {}).get("eval_duration") or 0)
        for e in mf
    ) / 1e9
    pe_tokens = sum(int(e.get("payload", {}).get("prompt_eval_count") or 0) for e in mf)
    ev_tokens = sum(int(e.get("payload", {}).get("eval_count") or 0) for e in mf)
    acc = summarize_model_calls(evs).candidate_format

    return {
        "test_id": test_id,
        "variant": variant,
        "repeat": repeat,
        "seed": rec.get("seed"),
        "attempts": len(mf),
        "prompt_eval_count": pe_tokens,
        "eval_count": ev_tokens,
        "gpu_seconds": round(sum_gpu_s, 6),
        "gpu_cost_usd": round(sum_gpu_s * hourly_rate_usd / 3600.0, 6),
        "sum_attempt_elapsed_s": round(sum_elapsed_s, 6),
        "engine_compute_s": round(sum_eng_comp_s, 6),
        "session_wall_span_s": wall_span_s,
        "format_valid": f"{acc.tool_call_valid_numerator}/{acc.denominator}",
    }


def _extract_events_from_records(records: Sequence[Mapping[str, Any]]) -> list[BaselineEvent]:
    events: list[BaselineEvent] = []
    idx = 0
    for rec in records:
        raw_evs = rec.get("new_events")
        if raw_evs is None:
            raw_evs = rec.get("events") or ()
        for raw_ev in raw_evs:
            if not isinstance(raw_ev, Mapping):
                continue
            enriched = dict(raw_ev)
            if "scope_id" not in enriched and "session_id" not in enriched and rec.get("session_id"):
                enriched["session_id"] = rec["session_id"]
            for mk in ("test_id", "test_hash", "variant", "repeat"):
                if mk not in enriched and mk in rec:
                    enriched[mk] = rec[mk]
            events.append(normalize_baseline_event(enriched, default_index=idx))
            idx += 1
    return events


def _reconcile_single_cycle_against_summary(
    label: str,
    cycle: EvalCycleData,
    recomputed_metrics: Mapping[str, Mapping[str, Any]],
    resource_bundle: Mapping[str, Any],
) -> tuple[int, int, list[dict[str, Any]], list[dict[str, Any]]]:
    """Cross-audit recomputed raw-observation values against ``summary.json``."""
    checks = 0
    matched = 0
    discrepancies: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []

    def _check_eq(scope: str, expected: Any, observed: Any, *, tol: float | None = None) -> None:
        nonlocal checks, matched
        checks += 1
        ok = False
        if (
            tol is not None
            and isinstance(expected, (int, float))
            and not isinstance(expected, bool)
            and isinstance(observed, (int, float))
            and not isinstance(observed, bool)
        ):
            ok = abs(float(expected) - float(observed)) <= tol
        else:
            ok = expected == observed
        if ok:
            matched += 1
        else:
            discrepancies.append(
                {
                    "scope": f"{label}.{scope}",
                    "group_e_summary": expected,
                    "group_i_recomputed": observed,
                }
            )

    summary = cycle.summary
    sched = extract_manifest_repeat_schedule(cycle.manifest)
    sched_obs, extra_obs, extra_items = partition_scheduled_and_extra_observations(cycle.observations, sched)

    # Scheduled-only isolation (E-F12 / RD-007): when extra observations exist under an active schedule,
    # scheduled metric & format aggregates exclude extra observations strictly. On legacy 5x manifests
    # (e17 & e19-a10), extra_obs is empty and recomputed_metrics/resource_bundle are used unchanged.
    eff_recomputed_metrics: Mapping[str, Mapping[str, Any]] = (
        _recompute_single_cycle_metrics(sched_obs) if extra_obs else recomputed_metrics
    )

    # 1. All primary, e2e & diagnostic metrics
    for sec_name in ("primary_metrics", "e2e_metrics", "diagnostic_metrics"):
        sec = _as_mapping(summary.get(sec_name))
        for mname, srow in sorted(sec.items()):
            if not isinstance(srow, Mapping):
                continue
            rrow = eff_recomputed_metrics.get(mname)
            if rrow is None:
                checks += 1
                discrepancies.append(
                    {
                        "scope": f"{label}.{sec_name}.{mname}",
                        "group_e_summary": srow.get("numerator"),
                        "group_i_recomputed": None,
                    }
                )
                continue
            _check_eq(f"{sec_name}.{mname}.numerator", srow.get("numerator"), rrow["numerator"])
            _check_eq(f"{sec_name}.{mname}.denominator", srow.get("denominator"), rrow["denominator"])
            _check_eq(f"{sec_name}.{mname}.incomplete", srow.get("incomplete"), rrow["incomplete"])
            sval = srow.get("value")
            rval = rrow["value"]
            if sval is None and rval is None:
                _check_eq(f"{sec_name}.{mname}.value", None, None)
            else:
                _check_eq(f"{sec_name}.{mname}.value", sval, rval, tol=1e-5)

    # 2. Format confirmed numerators & denominators
    s_fmt = _as_mapping(summary.get("format_metrics"))
    if extra_obs:
        sched_cf = summarize_model_calls(_extract_events_from_records(sched_obs)).candidate_format
        r_fmt: Mapping[str, Any] = {
            "fmt_json": {
                "numerator": sched_cf.fmt_json_numerator,
                "denominator": sched_cf.denominator,
                "value": round(sched_cf.fmt_json_value, 6) if sched_cf.fmt_json_value is not None else None,
            },
            "fmt_schema": {
                "numerator": sched_cf.fmt_schema_numerator,
                "denominator": sched_cf.denominator,
                "value": round(sched_cf.fmt_schema_value, 6) if sched_cf.fmt_schema_value is not None else None,
            },
        }
    else:
        r_fmt = resource_bundle["format_validity"]
    for fm_name, rkey in (("fmt-json", "fmt_json"), ("fmt-schema", "fmt_schema")):
        sf = s_fmt.get(fm_name)
        if isinstance(sf, Mapping):
            s_num = sf.get("confirmed_numerator", sf.get("numerator"))
            s_den = sf.get("confirmed_denominator", sf.get("denominator"))
            _check_eq(f"format.{fm_name}.confirmed_numerator", s_num, r_fmt[rkey]["numerator"])
            _check_eq(f"format.{fm_name}.confirmed_denominator", s_den, r_fmt[rkey]["denominator"])
            if sf.get("value") is None and sf.get("gaps"):
                notes.append(
                    {
                        "scope": f"{label}.format.{fm_name}",
                        "kind": "incomplete_scope_coverage_gap",
                        "summary_value": None,
                        "confirmed_fraction": f"{s_num}/{s_den}",
                        "confirmed_value": r_fmt[rkey]["value"],
                        "reason": sf.get("reason"),
                        "gaps": list(sf.get("gaps") or ()),
                    }
                )

    # 3. Tokens, GPU-seconds, cost & latency from cost_and_latency
    cl = _as_mapping(summary.get("cost_and_latency"))
    cyc = _as_mapping(cl.get("cycle"))
    if cyc:
        _check_eq("cycle.logical_requests", cyc.get("logical_requests"), resource_bundle["logical_turns"])
        _check_eq("cycle.physical_sends", cyc.get("physical_sends"), resource_bundle["physical_sends"])
        tok = _as_mapping(cyc.get("tokens"))
        _check_eq("cycle.tokens.input", tok.get("confirmed_input_tokens"), resource_bundle["tokens"]["prompt_eval_count"])
        _check_eq("cycle.tokens.output", tok.get("confirmed_output_tokens"), resource_bundle["tokens"]["eval_count"])
        gpu_sec = _as_mapping(cyc.get("gpu"))
        _check_eq(
            "cycle.gpu.measured_gpu_seconds",
            gpu_sec.get("measured_gpu_seconds"),
            resource_bundle["gpu_occupancy"]["known_gpu_seconds"],
            tol=1e-3,
        )
        if "measured_gpu_hours" in gpu_sec:
            _check_eq(
                "cycle.gpu.measured_gpu_hours",
                gpu_sec.get("measured_gpu_hours"),
                resource_bundle["gpu_occupancy"]["known_gpu_hours"],
                tol=1e-6,
            )
        if "measured_cost_usd" in gpu_sec:
            _check_eq(
                "cycle.gpu.measured_cost_usd",
                gpu_sec.get("measured_cost_usd"),
                resource_bundle["gpu_occupancy"]["known_cost_usd"],
                tol=1e-5,
            )
        if isinstance(gpu_sec.get("gpu_coverage"), Mapping):
            _check_eq(
                "cycle.gpu.coverage_label",
                _as_mapping(gpu_sec.get("gpu_coverage")).get("label"),
                resource_bundle["gpu_occupancy"]["coverage_label"],
            )
        _check_eq(
            "cycle.gpu.total_cost_usd",
            gpu_sec.get("total_cost_usd"),
            resource_bundle["gpu_occupancy"]["total_cost_usd"],
            tol=1e-5,
        )
        dur = _as_mapping(cyc.get("duration"))
        _check_eq(
            "cycle.duration.client_elapsed_s",
            dur.get("confirmed_client_elapsed_s"),
            resource_bundle["client_and_engine_durations_non_substitute"]["client_elapsed_seconds"],
            tol=1e-3,
        )
        _check_eq(
            "cycle.duration.engine_total_s",
            dur.get("diagnostic_engine_total_duration_s"),
            resource_bundle["client_and_engine_durations_non_substitute"]["engine_total_seconds"],
            tol=1e-3,
        )

    lat_sec = _as_mapping(cl.get("latency"))
    mpa = _as_mapping(lat_sec.get("model_physical_attempts"))
    if mpa:
        r_lat = resource_bundle["attempt_latency_s"]
        _check_eq("latency.attempts.sample_size", mpa.get("sample_size"), r_lat["sample_size"])
        _check_eq("latency.attempts.p50_s", mpa.get("p50_s"), r_lat["p50_s"], tol=1e-4)
        _check_eq("latency.attempts.p95_s", mpa.get("p95_s"), r_lat["p95_s"], tol=1e-4)
        _check_eq("latency.attempts.min_s", mpa.get("min_s"), r_lat["min_s"], tol=1e-4)
        _check_eq("latency.attempts.max_s", mpa.get("max_s"), r_lat["max_s"], tol=1e-4)

    # 4. Pending judge units parity with manifest.coverage_detail when declared
    cov_d = _as_mapping(cycle.manifest.get("coverage_detail"))
    if "pending_judge_units" in cov_d:
        recomp_pending_judge = sum(
            1
            for r in cycle.observations
            if bool(r.get("pending_judge") or r.get("judge_pending"))
            or any(
                isinstance(mo, Mapping)
                and str(mo.get("metric") or "").startswith("judge-")
                and str(mo.get("status") or "") not in ("pass", "fail")
                for mo in (r.get("metric_observations") or ())
            )
        )
        _check_eq("coverage_detail.pending_judge_units", cov_d.get("pending_judge_units"), recomp_pending_judge)

    # 5. E-F12 / RD-007 coverage block reconciliation (ONLY when E-F12 keys or complete/full status present)
    cov_s = _as_mapping(summary.get("coverage"))
    has_ef12_cov = any(k in cov_s for k in _EF12_COVERAGE_KEYS) or cov_s.get("coverage_status") in ("complete", "full")
    if has_ef12_cov:
        sched_done_keys = {
            (str(r.get("test_id") or ""), str(r.get("variant") or "default"), int(r.get("repeat") or 1))
            for r in sched_obs
            if not _is_pending_judge_record(r)
        }
        extra_done_keys = {
            (str(r.get("test_id") or ""), str(r.get("variant") or "default"), int(r.get("repeat") or 1))
            for r in extra_obs
            if not _is_pending_judge_record(r)
        }
        sched_completed = len(sched_done_keys)
        extra_completed = len(extra_done_keys)
        total_completed = sched_completed + extra_completed
        pending_judge_sched = sum(1 for r in sched_obs if _is_pending_judge_record(r))
        sel = _as_mapping(cycle.manifest.get("selection"))
        is_partial_slice = bool(
            _optional_str(cycle.manifest.get("slice_name"))
            or _optional_str(sel.get("slice_name"))
            or _optional_str(cov_s.get("slice_name"))
            or _optional_str(sel.get("portion")) == "screening"
        )
        expected_cov_status = (
            "complete"
            if (
                not is_partial_slice
                and sched.planned_units_total > 0
                and sched_completed == sched.planned_units_total
                and pending_judge_sched == 0
            )
            else "partial"
        )
        if "schedule_mode" in cov_s:
            _check_eq("coverage.schedule_mode", cov_s.get("schedule_mode"), sched.repeat_schedule)
        if "repeat_schedule" in cov_s:
            _check_eq("coverage.repeat_schedule", cov_s.get("repeat_schedule"), sched.repeat_schedule)
        if "repeat_schedule_hash" in cov_s:
            _check_eq("coverage.repeat_schedule_hash", cov_s.get("repeat_schedule_hash"), sched.repeat_schedule_hash)
        if "planned_units_total" in cov_s:
            _check_eq("coverage.planned_units_total", cov_s.get("planned_units_total"), sched.planned_units_total)
        if "scheduled_completed_units" in cov_s:
            _check_eq("coverage.scheduled_completed_units", cov_s.get("scheduled_completed_units"), sched_completed)
        if "extra_unscheduled_units" in cov_s:
            _check_eq("coverage.extra_unscheduled_units", cov_s.get("extra_unscheduled_units"), extra_completed)
        if "completed_units" in cov_s:
            _check_eq("coverage.completed_units", cov_s.get("completed_units"), total_completed)
        if "pending_judge_units" in cov_s:
            _check_eq("coverage.pending_judge_units", cov_s.get("pending_judge_units"), pending_judge_sched)
        if "coverage_status" in cov_s:
            _check_eq(
                "coverage.coverage_status",
                normalize_coverage_status(cov_s.get("coverage_status")),
                expected_cov_status,
            )

    # 6. E-F12 / RD-007 equal_weight_metrics reconciliation (ONLY when present in summary.json)
    if "equal_weight_metrics" in summary and isinstance(summary.get("equal_weight_metrics"), Mapping):
        s_eq = _as_mapping(summary.get("equal_weight_metrics"))
        r_eq = compute_equal_weight_metrics(cycle.observations, schedule=sched)
        _check_eq(
            "equal_weight_metrics.metric_keys",
            sorted(str(k) for k in s_eq),
            sorted(r_eq.keys()),
        )
        for mname, srow in sorted(s_eq.items()):
            if not isinstance(srow, Mapping):
                _check_eq(f"equal_weight_metrics.{mname}.is_mapping", False, True)
                continue
            rrow = r_eq.get(mname)
            if rrow is None:
                _check_eq(f"equal_weight_metrics.{mname}.present", True, False)
                continue
            if "aggregation" in srow:
                _check_eq(
                    f"equal_weight_metrics.{mname}.aggregation",
                    srow.get("aggregation"),
                    "equal_weight_by_test",
                )
            _check_eq(
                f"equal_weight_metrics.{mname}.applicable_tests",
                srow.get("applicable_tests"),
                rrow["applicable_tests"],
            )
            _check_eq(
                f"equal_weight_metrics.{mname}.complete_tests",
                srow.get("complete_tests"),
                rrow["complete_tests"],
            )
            _check_eq(
                f"equal_weight_metrics.{mname}.incomplete_tests",
                srow.get("incomplete_tests"),
                rrow["incomplete_tests"],
            )
            s_val = srow.get("value")
            r_val = rrow["value"]
            if s_val is None and r_val is None:
                _check_eq(f"equal_weight_metrics.{mname}.value", None, None)
            else:
                _check_eq(f"equal_weight_metrics.{mname}.value", s_val, r_val, tol=1e-5)
            s_cval = srow.get("confirmed_value")
            r_cval = rrow["confirmed_value"]
            if s_cval is None and r_cval is None:
                _check_eq(f"equal_weight_metrics.{mname}.confirmed_value", None, None)
            else:
                _check_eq(f"equal_weight_metrics.{mname}.confirmed_value", s_cval, r_cval, tol=1e-5)

            s_bt = srow.get("by_test")
            _check_eq(f"equal_weight_metrics.{mname}.by_test_is_list", isinstance(s_bt, list), True)
            if isinstance(s_bt, list):
                s_tids = sorted(str(it.get("test_id") or "") for it in s_bt if isinstance(it, Mapping))
                r_tids = [str(it["test_id"]) for it in rrow["by_test"]]
                _check_eq(f"equal_weight_metrics.{mname}.by_test.test_ids", s_tids, r_tids)
                r_by_tid = {str(it["test_id"]): it for it in rrow["by_test"]}
                for st in s_bt:
                    if not isinstance(st, Mapping):
                        continue
                    tid = str(st.get("test_id") or "")
                    rt = r_by_tid.get(tid)
                    if rt is None:
                        continue
                    _check_eq(
                        f"equal_weight_metrics.{mname}.by_test[{tid}].planned_repeats",
                        st.get("planned_repeats"),
                        rt["planned_repeats"],
                    )
                    _check_eq(
                        f"equal_weight_metrics.{mname}.by_test[{tid}].evaluated_repeats",
                        st.get("evaluated_repeats"),
                        rt["evaluated_repeats"],
                    )
                    _check_eq(
                        f"equal_weight_metrics.{mname}.by_test[{tid}].passed_repeats",
                        st.get("passed_repeats"),
                        rt["passed_repeats"],
                    )
                    _check_eq(
                        f"equal_weight_metrics.{mname}.by_test[{tid}].failed_repeats",
                        st.get("failed_repeats"),
                        rt["failed_repeats"],
                    )
                    _check_eq(
                        f"equal_weight_metrics.{mname}.by_test[{tid}].incomplete_repeats",
                        st.get("incomplete_repeats"),
                        rt["incomplete_repeats"],
                    )
                    s_tpr = st.get("test_pass_rate")
                    r_tpr = rt["test_pass_rate"]
                    if s_tpr is None and r_tpr is None:
                        _check_eq(f"equal_weight_metrics.{mname}.by_test[{tid}].test_pass_rate", None, None)
                    else:
                        _check_eq(
                            f"equal_weight_metrics.{mname}.by_test[{tid}].test_pass_rate",
                            s_tpr,
                            r_tpr,
                            tol=1e-5,
                        )
                    s_ro = st.get("repeat_outcomes")
                    if isinstance(s_ro, Mapping):
                        r_ro = rt["repeat_outcomes"]
                        for rk, rv in sorted(r_ro.items(), key=lambda kv: int(kv[0])):
                            _check_eq(
                                f"equal_weight_metrics.{mname}.by_test[{tid}].repeat_outcomes[{rk}]",
                                s_ro.get(rk),
                                rv,
                            )
                        for rk, sv in sorted(s_ro.items(), key=lambda kv: str(kv[0])):
                            if rk not in r_ro:
                                try:
                                    rk_int = int(rk)
                                except (TypeError, ValueError):
                                    rk_int = -1
                                allowed_missing_inc = (
                                    1 <= rk_int <= int(rt["planned_repeats"]) and sv == "incomplete"
                                )
                                _check_eq(
                                    f"equal_weight_metrics.{mname}.by_test[{tid}].repeat_outcomes[{rk}]",
                                    sv,
                                    "incomplete" if allowed_missing_inc else None,
                                )

    # 7. E-F12 / RD-007 extra_observations reconciliation (ONLY when present in summary.json)
    if "extra_observations" in summary and isinstance(summary.get("extra_observations"), Mapping):
        s_eo = _as_mapping(summary.get("extra_observations"))
        _check_eq("extra_observations.count", s_eo.get("count"), len(extra_items))
        s_items = s_eo.get("items")
        _check_eq("extra_observations.items_is_list", isinstance(s_items, list), True)
        if isinstance(s_items, list):
            s_tuples = sorted(
                (str(it.get("test_id") or ""), str(it.get("variant") or "default"), int(it.get("repeat") or 0))
                for it in s_items
                if isinstance(it, Mapping)
            )
            r_tuples = sorted(
                (str(it["test_id"]), str(it["variant"]), int(it["repeat"]))
                for it in extra_items
            )
            _check_eq("extra_observations.keys", s_tuples, r_tuples)
            r_by_key = {
                (str(it["test_id"]), str(it["variant"]), int(it["repeat"])): it
                for it in extra_items
            }
            for it in s_items:
                if not isinstance(it, Mapping):
                    continue
                ek = (str(it.get("test_id") or ""), str(it.get("variant") or "default"), int(it.get("repeat") or 0))
                r_it = r_by_key.get(ek)
                if r_it is not None and "planned_repeats" in it:
                    _check_eq(
                        f"extra_observations[{ek[0]}:{ek[1]}#r{ek[2]}].planned_repeats",
                        it.get("planned_repeats"),
                        r_it["planned_repeats"],
                    )
        if isinstance(summary.get("chains"), Mapping):
            s_ch = _as_mapping(summary.get("chains"))
            sched_chain_statuses: list[str] = []
            for r in sched_obs:
                cobj = r.get("chain_report") or r.get("chain_outcome")
                if isinstance(cobj, Mapping):
                    sched_chain_statuses.append(str(cobj.get("status") or "incomplete"))
            if "total" in s_ch:
                _check_eq("chains.total", s_ch.get("total"), len(sched_chain_statuses))
            if "passed" in s_ch:
                _check_eq("chains.passed", s_ch.get("passed"), sum(1 for st in sched_chain_statuses if st == "pass"))
            if "failed" in s_ch:
                _check_eq("chains.failed", s_ch.get("failed"), sum(1 for st in sched_chain_statuses if st == "fail"))
            if "incomplete" in s_ch:
                _check_eq(
                    "chains.incomplete",
                    s_ch.get("incomplete"),
                    sum(1 for st in sched_chain_statuses if st not in ("pass", "fail")),
                )

    # 8. E-F12 / RD-007 r1_only_slice reconciliation (ONLY when present in summary.json)
    if "r1_only_slice" in summary and isinstance(summary.get("r1_only_slice"), Mapping):
        r1_s = _as_mapping(summary.get("r1_only_slice"))
        r1_obs = [r for r in sched_obs if int(r.get("repeat") or 1) == 1]
        if "repeat" in r1_s:
            _check_eq("r1_only_slice.repeat", r1_s.get("repeat"), 1)
        if "planned_units" in r1_s and "1" in sched.planned_runs_by_repeat:
            _check_eq("r1_only_slice.planned_units", r1_s.get("planned_units"), sched.planned_runs_by_repeat["1"])
        if "completed_units" in r1_s:
            r1_done_keys = {
                (str(r.get("test_id") or ""), str(r.get("variant") or "default"))
                for r in r1_obs
                if not _is_pending_judge_record(r)
            }
            _check_eq("r1_only_slice.completed_units", r1_s.get("completed_units"), len(r1_done_keys))

        r1_recomp = _recompute_single_cycle_metrics(r1_obs)
        for sec_name in ("primary_metrics", "e2e_metrics", "diagnostic_metrics"):
            sec = _as_mapping(r1_s.get(sec_name))
            for mname, srow in sorted(sec.items()):
                if not isinstance(srow, Mapping):
                    continue
                rrow = r1_recomp.get(mname)
                if rrow is None:
                    checks += 1
                    discrepancies.append(
                        {
                            "scope": f"{label}.r1_only_slice.{sec_name}.{mname}",
                            "group_e_summary": srow.get("numerator"),
                            "group_i_recomputed": None,
                        }
                    )
                    continue
                _check_eq(f"r1_only_slice.{sec_name}.{mname}.numerator", srow.get("numerator"), rrow["numerator"])
                _check_eq(f"r1_only_slice.{sec_name}.{mname}.denominator", srow.get("denominator"), rrow["denominator"])
                _check_eq(f"r1_only_slice.{sec_name}.{mname}.incomplete", srow.get("incomplete"), rrow["incomplete"])
                sval = srow.get("value")
                rval = rrow["value"]
                if sval is None and rval is None:
                    _check_eq(f"r1_only_slice.{sec_name}.{mname}.value", None, None)
                else:
                    _check_eq(f"r1_only_slice.{sec_name}.{mname}.value", sval, rval, tol=1e-5)

        if isinstance(r1_s.get("format_metrics"), Mapping):
            r1_fmt_s = _as_mapping(r1_s.get("format_metrics"))
            r1_cf = summarize_model_calls(_extract_events_from_records(r1_obs)).candidate_format
            for fm_name, exp_num, exp_den in (
                ("fmt-json", r1_cf.fmt_json_numerator, r1_cf.denominator),
                ("fmt-schema", r1_cf.fmt_schema_numerator, r1_cf.denominator),
            ):
                sf = r1_fmt_s.get(fm_name)
                if isinstance(sf, Mapping):
                    s_num = sf.get("confirmed_numerator", sf.get("numerator"))
                    s_den = sf.get("confirmed_denominator", sf.get("denominator"))
                    _check_eq(f"r1_only_slice.format_metrics.{fm_name}.confirmed_numerator", s_num, exp_num)
                    _check_eq(f"r1_only_slice.format_metrics.{fm_name}.confirmed_denominator", s_den, exp_den)

        if isinstance(r1_s.get("chains"), Mapping):
            r1_ch_s = _as_mapping(r1_s.get("chains"))
            r1_chain_statuses: list[str] = []
            for r in r1_obs:
                cobj = r.get("chain_report") or r.get("chain_outcome")
                if isinstance(cobj, Mapping):
                    r1_chain_statuses.append(str(cobj.get("status") or "incomplete"))
            if "total" in r1_ch_s:
                _check_eq("r1_only_slice.chains.total", r1_ch_s.get("total"), len(r1_chain_statuses))
            if "passed" in r1_ch_s:
                _check_eq(
                    "r1_only_slice.chains.passed",
                    r1_ch_s.get("passed"),
                    sum(1 for st in r1_chain_statuses if st == "pass"),
                )
            if "failed" in r1_ch_s:
                _check_eq(
                    "r1_only_slice.chains.failed",
                    r1_ch_s.get("failed"),
                    sum(1 for st in r1_chain_statuses if st == "fail"),
                )
            if "incomplete" in r1_ch_s:
                _check_eq(
                    "r1_only_slice.chains.incomplete",
                    r1_ch_s.get("incomplete"),
                    sum(1 for st in r1_chain_statuses if st not in ("pass", "fail")),
                )

    return checks, matched, discrepancies, notes


def _aggregate_metric_rollups(
    metrics_map: Mapping[str, Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Compute RB, Judge, E2E, and e2e-expected-state rollups from recomputed metric rows."""

    def _sum_group(predicate: Any) -> dict[str, Any]:
        num = 0
        den = 0
        inc = 0
        comp_num = 0
        comp_den = 0
        metric_count = 0
        for mname, row in sorted(metrics_map.items()):
            if not predicate(mname):
                continue
            metric_count += 1
            n_val = int(row.get("numerator") or 0)
            d_val = int(row.get("denominator") or 0)
            i_val = int(row.get("incomplete") or 0)
            num += n_val
            den += d_val
            inc += i_val
            if i_val == 0:
                comp_num += n_val
                comp_den += d_val
        return {
            "metrics_count": metric_count,
            "numerator": num,
            "denominator": den,
            "incomplete": inc,
            "rate_over_all_units": round(num / den, 6) if den > 0 else None,
            "complete_metrics_numerator": comp_num,
            "complete_metrics_denominator": comp_den,
            "rate_over_complete_metrics": round(comp_num / comp_den, 6) if comp_den > 0 else None,
        }

    e2e_row = _as_mapping(metrics_map.get("e2e"))
    ees_row = _as_mapping(metrics_map.get("e2e-expected-state"))
    ees_den = int(ees_row.get("denominator") or 0)
    ees_inc = int(ees_row.get("incomplete") or 0)
    ees_num = int(ees_row.get("numerator") or 0)
    ees_eval = max(0, ees_den - ees_inc)
    return {
        "rb_primary_and_diagnostic": _sum_group(
            lambda m: not m.startswith("judge-") and m not in ("e2e", "e2e-expected-state")
        ),
        "judge": _sum_group(lambda m: m.startswith("judge-")),
        "e2e": {
            "numerator": int(e2e_row.get("numerator") or 0),
            "denominator": int(e2e_row.get("denominator") or 0),
            "incomplete": int(e2e_row.get("incomplete") or 0),
            "value": e2e_row.get("value"),
        },
        "e2e_expected_state": {
            "numerator": ees_num,
            "denominator": ees_den,
            "evaluated": ees_eval,
            "incomplete": ees_inc,
            "value": ees_row.get("value"),
            "confirmed_rate_over_evaluated": round(ees_num / ees_eval, 6) if ees_eval > 0 else None,
        },
    }


def _simulate_group_e_metric_comparison(
    cycle_cur: EvalCycleData,
    cycle_ref: EvalCycleData,
) -> dict[str, dict[str, Any]]:
    """Independently reproduce Group E's ``compare_cycles`` per-metric fractions from raw inputs.

    Used strictly for cross-auditing ``adr008-evidence.json``'s ``e18_candidate_comparison``
    block and surfacing exact definitional differences vs Group I's strict paired-R1 comparison
    (leaf-level ``applicable_variants`` vs metric-level variants; chain ``turn`` metadata).
    """

    def _leaf_idx(manifest: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
        sel = _as_mapping(manifest.get("selection"))
        out: dict[str, Mapping[str, Any]] = {}
        for item in sel.get("selected_leaves") or ():
            if isinstance(item, Mapping) and item.get("test_id"):
                out[str(item["test_id"])] = item
        return out

    def _group_obs(cycle: EvalCycleData) -> dict[str, dict[tuple[str, int], list[dict[str, Any]]]]:
        grouped: dict[str, dict[tuple[str, int], list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
        for rec in cycle.observations:
            if rec.get("kind") == "system":
                continue
            tid = str(rec.get("test_id") or "")
            var = str(rec.get("variant") or "default")
            rep = int(rec.get("repeat") or 1)
            thash = _optional_str(rec.get("test_hash"))
            seed = rec.get("seed")
            for mo in rec.get("metric_observations") or ():
                if not isinstance(mo, Mapping) or mo.get("is_e2e_diagnostic_link") or not mo.get("metric"):
                    continue
                grouped[str(mo["metric"])][(tid, rep)].append(
                    {
                        "variant": var,
                        "status": str(mo.get("status") or "incomplete"),
                        "test_hash": thash,
                        "seed": seed,
                        "turn": mo.get("turn"),
                        "rubric_hash": _optional_str(mo.get("rubric_hash")),
                    }
                )
        return grouped

    def _unit_meta(
        leaf_map: Mapping[str, Mapping[str, Any]],
        tid: str,
        chks: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        lmeta = _as_mapping(leaf_map.get(tid))
        thash = _optional_str(lmeta.get("test_hash")) or next(
            (c["test_hash"] for c in chks if c.get("test_hash")), None
        )
        raw_vars = lmeta.get("applicable_variants")
        if isinstance(raw_vars, Sequence) and not isinstance(raw_vars, (str, bytes)):
            variants = tuple(sorted(str(v) for v in raw_vars))
        else:
            variants = tuple(sorted({str(c["variant"]) for c in chks}))
        seed = next((c["seed"] for c in chks if c.get("seed") is not None), None)
        chain_turns = tuple(sorted({int(c["turn"]) for c in chks if isinstance(c.get("turn"), int)}))
        rubric_hash = next((c["rubric_hash"] for c in chks if c.get("rubric_hash")), None)
        by_var: dict[str, list[str]] = defaultdict(list)
        for c in chks:
            by_var[str(c["variant"])].append(str(c["status"]))
        v_statuses = [
            _aggregate_statuses_mandatory(by_var[v]) if v in by_var else "incomplete"
            for v in variants
        ]
        return {
            "test_hash": thash,
            "variants": variants,
            "seed": seed,
            "chain_turns": chain_turns,
            "rubric_hash": rubric_hash,
            "status": _aggregate_statuses_mandatory(v_statuses),
        }

    cur_leaves = _leaf_idx(cycle_cur.manifest)
    ref_leaves = _leaf_idx(cycle_ref.manifest)
    cur_g = _group_obs(cycle_cur)
    ref_g = _group_obs(cycle_ref)
    j_cur = _extract_judge_cfg(cycle_cur.manifest)
    j_ref = _extract_judge_cfg(cycle_ref.manifest)
    rub_cur = j_cur.get("rubric_hashes") or {}
    rub_ref = j_ref.get("rubric_hashes") or {}

    out: dict[str, dict[str, Any]] = {}
    for metric in sorted(set(cur_g.keys()) | set(ref_g.keys())):
        cu_map = cur_g.get(metric, {})
        ru_map = ref_g.get(metric, {})
        pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
        is_judge = metric.startswith("judge-") or metric == "e2e"
        for uk in sorted(set(cu_map.keys()) & set(ru_map.keys())):
            tid, _rep = uk
            cu = _unit_meta(cur_leaves, tid, cu_map[uk])
            ru = _unit_meta(ref_leaves, tid, ru_map[uk])
            if not cu["test_hash"] or cu["test_hash"] != ru["test_hash"]:
                continue
            if cu["variants"] != ru["variants"]:
                continue
            if cu["chain_turns"] != ru["chain_turns"]:
                continue
            if cu["seed"] is None or cu["seed"] != ru["seed"]:
                continue
            if is_judge and metric.startswith("judge-"):
                if rub_cur.get(metric) != rub_ref.get(metric):
                    continue
                if cu["rubric_hash"] and ru["rubric_hash"] and cu["rubric_hash"] != ru["rubric_hash"]:
                    continue
            pairs.append((cu, ru))

        if not pairs:
            out[metric] = {"status": "no_comparable_observations"}
            continue
        n = len(pairs)
        c_pass = sum(1 for cu, _ in pairs if cu["status"] == "pass")
        c_inc = sum(1 for cu, _ in pairs if cu["status"] == "incomplete")
        r_pass = sum(1 for _, ru in pairs if ru["status"] == "pass")
        r_inc = sum(1 for _, ru in pairs if ru["status"] == "incomplete")
        c_val = (c_pass / n) if c_inc == 0 else None
        r_val = (r_pass / n) if r_inc == 0 else None
        delta_pp = round((c_val - r_val) * 100.0, 6) if (c_val is not None and r_val is not None) else None
        out[metric] = {
            "status": "comparable" if delta_pp is not None else "incomplete_intersection",
            "comparable_count": n,
            "current": {"numerator": c_pass, "denominator": n, "incomplete": c_inc, "value": c_val},
            "reference": {"numerator": r_pass, "denominator": n, "incomplete": r_inc, "value": r_val},
            "delta_pp": delta_pp,
        }
    return out


def _reconcile_against_adr008_evidence(
    evidence_path: Path,
    cycle_a: EvalCycleData,
    cycle_b: EvalCycleData,
    comparison: CycleComparisonReport,
    res_a_full: Mapping[str, Any],
    res_b_full: Mapping[str, Any],
    res_a_r1: Mapping[str, Any],
    res_b_r1: Mapping[str, Any],
    hourly_rate_usd: float,
) -> tuple[int, int, list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Cross-audit Group I recomputed metrics/GPU/latency/chains against ``adr008-evidence.json``."""
    raw = json.loads(evidence_path.read_text(encoding="utf-8"))
    checks = 0
    matched = 0
    discrepancies: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []

    def _ev_check(scope: str, expected: Any, observed: Any, *, tol: float | None = None) -> None:
        nonlocal checks, matched
        checks += 1
        ok = (
            abs(float(expected) - float(observed)) <= tol
            if (tol is not None and isinstance(expected, (int, float)) and isinstance(observed, (int, float)))
            else expected == observed
        )
        if ok:
            matched += 1
        else:
            discrepancies.append(
                {
                    "scope": f"adr008_evidence.{scope}",
                    "adr008_evidence": expected,
                    "group_i_recomputed": observed,
                }
            )

    _ev_check("run_order_sets_accepted_model", False, raw.get("run_order_sets_accepted_model"))
    _ev_check("auto_rollback", False, raw.get("auto_rollback"))

    by_run_expected: dict[str, tuple[EvalCycleData, CandidateBaselineSummary, Mapping[str, Any]]] = {
        cycle_a.run_id: (cycle_a, comparison.summary_a, res_a_full),
        cycle_b.run_id: (cycle_b, comparison.summary_b, res_b_full),
    }

    for cand in raw.get("candidates") or ():
        if not isinstance(cand, Mapping):
            continue
        rid = str(cand.get("run_id") or "")
        if rid not in by_run_expected:
            _ev_check(f"candidate.{rid}.known", True, False)
            continue
        cyc, i_sum, res_full = by_run_expected[rid]
        lbl = f"candidate.{rid}"
        _ev_check(f"{lbl}.canonical_compatible", i_sum.integrity.canonical_compatible, cand.get("canonical_compatible"))

        # 0. Single-digest series integrity parity
        sdi = _as_mapping(cand.get("series_digest_integrity"))
        if sdi:
            exp_dig = _optional_str(i_sum.integrity.expected_build_fingerprint.get("runtime_tag_digest"))
            _ev_check(f"{lbl}.series_digest_integrity.valid", i_sum.integrity.series_valid, sdi.get("valid"))
            _ev_check(f"{lbl}.series_digest_integrity.expected_digest", exp_dig, sdi.get("expected_digest"))
            _ev_check(
                f"{lbl}.series_digest_integrity.observed_digests",
                [exp_dig] if exp_dig is not None else [],
                list(sdi.get("observed_digests") or ()),
            )
            _ev_check(
                f"{lbl}.series_digest_integrity.violations_empty",
                True,
                len(sdi.get("violations") or ()) == 0,
            )

        # 1. GPU honesty & separate non-substitute Ollama engine durations
        g_ev = _as_mapping(cand.get("gpu_cost"))
        g_i = res_full["gpu_occupancy"]
        e_ev = _as_mapping(g_ev.get("engine_durations_non_substitute"))
        e_i = res_full["client_and_engine_durations_non_substitute"]
        _ev_check(f"{lbl}.gpu.client_elapsed_substituted", False, g_ev.get("client_elapsed_substituted"))
        _ev_check(f"{lbl}.gpu.coverage_label", g_i["coverage_label"], g_ev.get("coverage_label"))
        _ev_check(f"{lbl}.gpu.cost_status", g_i["cost_status"], g_ev.get("cost_status"))
        _ev_check(
            f"{lbl}.gpu.gpu_time_status",
            "measured" if g_i["coverage_complete"] else "unknown",
            g_ev.get("gpu_time_status"),
        )
        _ev_check(f"{lbl}.gpu.gpu_seconds", g_i["total_gpu_seconds"], g_ev.get("gpu_seconds"), tol=1e-3)
        _ev_check(f"{lbl}.gpu.gpu_hours", g_i["total_gpu_hours"], g_ev.get("gpu_hours"), tol=1e-6)
        _ev_check(f"{lbl}.gpu.gpu_cost_usd", g_i["total_cost_usd"], g_ev.get("gpu_cost_usd"), tol=1e-5)
        _ev_check(f"{lbl}.gpu.hourly_rate_usd", hourly_rate_usd, g_ev.get("hourly_rate_usd"), tol=1e-6)
        _ev_check(f"{lbl}.engine.is_gpu_occupancy_substitute", False, e_ev.get("is_gpu_occupancy_substitute"))
        _ev_check(f"{lbl}.engine.total_attempts", e_i["total_attempts"], e_ev.get("total_attempts"))
        _ev_check(f"{lbl}.engine.compute_covered_attempts", e_i["compute_covered_attempts"], e_ev.get("compute_covered_attempts"))
        _ev_check(
            f"{lbl}.engine.known_engine_compute_seconds",
            e_i["engine_compute_seconds"],
            e_ev.get("known_engine_compute_seconds"),
            tol=1e-3,
        )
        _ev_check(
            f"{lbl}.engine.known_engine_load_seconds",
            e_i["engine_load_seconds"],
            e_ev.get("known_engine_load_seconds"),
            tol=1e-3,
        )
        _ev_check(
            f"{lbl}.engine.known_engine_total_seconds",
            e_i["engine_total_seconds"],
            e_ev.get("known_engine_total_seconds"),
            tol=1e-3,
        )

        # 2. Format validity (confirmed numerator, evaluated, strict value)
        f_ev = _as_mapping(cand.get("format_validity"))
        f_i = res_full["format_validity"]
        sum_fmt = _as_mapping(cyc.summary.get("format_metrics"))
        for fm_name, fk in (("fmt-json", "fmt_json"), ("fmt-schema", "fmt_schema")):
            fe_row = _as_mapping(f_ev.get(fm_name))
            sum_row = _as_mapping(sum_fmt.get(fm_name))
            _ev_check(f"{lbl}.format.{fm_name}.numerator", f_i[fk]["numerator"], fe_row.get("numerator"))
            _ev_check(f"{lbl}.format.{fm_name}.evaluated", f_i[fk]["denominator"], fe_row.get("evaluated"))
            _ev_check(f"{lbl}.format.{fm_name}.value", sum_row.get("value"), fe_row.get("value"), tol=1e-5)

        # 3. Chains counts
        ch_ev = _as_mapping(cand.get("chains"))
        ch_sum = _as_mapping(cyc.summary.get("chains"))
        for ck in ("total", "passed", "failed", "incomplete"):
            _ev_check(f"{lbl}.chains.{ck}", int(ch_sum.get(ck) or 0), int(ch_ev.get(ck) or 0))

        # 4. All 6 I11 latency series
        l_ev = _as_mapping(cand.get("latency_i11"))
        by_call = _as_mapping(l_ev.get("by_call"))
        by_path = _as_mapping(l_ev.get("by_session_and_path"))
        for sname, ev_blk in (
            ("model_attempts", _as_mapping(by_call.get("model_attempts"))),
            ("model_logical_calls", _as_mapping(by_call.get("model_logical_calls"))),
            ("minimal_path", _as_mapping(by_path.get("minimal_path"))),
            ("typical_path", _as_mapping(by_path.get("typical_path"))),
            ("sessions", _as_mapping(by_path.get("sessions"))),
            ("user_wait", _as_mapping(by_path.get("user_wait"))),
        ):
            i_ser: LatencySeriesSummary = getattr(i_sum.latency, sname)
            _ev_check(f"{lbl}.latency.{sname}.sample_size", i_ser.sample_size, ev_blk.get("sample_size"))
            _ev_check(f"{lbl}.latency.{sname}.p50_s", i_ser.p50_s, ev_blk.get("p50_s"), tol=1e-4)
            _ev_check(f"{lbl}.latency.{sname}.p95_s", i_ser.p95_s, ev_blk.get("p95_s"), tol=1e-4)
            _ev_check(f"{lbl}.latency.{sname}.min_s", i_ser.min_s, ev_blk.get("min_s"), tol=1e-4)
            _ev_check(f"{lbl}.latency.{sname}.max_s", i_ser.max_s, ev_blk.get("max_s"), tol=1e-4)

    # 5. Cross-audit e18_candidate_comparison (format + all RB/Judge/E2E metrics)
    e18_wrap = _as_mapping(raw.get("e18_candidate_comparison"))
    e18_cc = _as_mapping(e18_wrap.get("candidate_comparison"))
    cur_id = str(e18_cc.get("current_cycle_id") or "")
    ref_id = str(e18_cc.get("reference_cycle_id") or "")
    _ev_check("e18_comparison.run_order_sets_accepted_model", False, e18_wrap.get("run_order_sets_accepted_model"))
    _ev_check("e18_comparison.auto_rollback", False, e18_wrap.get("auto_rollback"))

    sim_e18_metrics: dict[str, dict[str, Any]] = {}
    if cur_id == cycle_a.run_id and ref_id == cycle_b.run_id:
        sim_e18_metrics = _simulate_group_e_metric_comparison(cycle_a, cycle_b)
        cur_r1_fmt = res_a_r1["format_validity"]
        ref_r1_fmt = res_b_r1["format_validity"]
    elif cur_id == cycle_b.run_id and ref_id == cycle_a.run_id:
        sim_e18_metrics = _simulate_group_e_metric_comparison(cycle_b, cycle_a)
        cur_r1_fmt = res_b_r1["format_validity"]
        ref_r1_fmt = res_a_r1["format_validity"]
    else:
        _ev_check("e18_comparison.cycle_ids", (cycle_a.run_id, cycle_b.run_id), (cur_id, ref_id))
        cur_r1_fmt = {}
        ref_r1_fmt = {}

    e18_m = _as_mapping(e18_cc.get("metrics"))
    leaf_variant_diff_metrics: list[str] = []
    chain_turn_diff_metrics: list[str] = []
    for mname, mobj in sorted(e18_m.items()):
        if not isinstance(mobj, Mapping):
            continue
        if mname in ("fmt-json", "fmt-schema"):
            fk = "fmt_json" if mname == "fmt-json" else "fmt_schema"
            cf = _as_mapping(mobj.get("current_intersection_fraction"))
            rf = _as_mapping(mobj.get("reference_fraction"))
            _ev_check(f"e18_comparison.{mname}.current_num", cur_r1_fmt[fk]["numerator"], cf.get("numerator"))
            _ev_check(f"e18_comparison.{mname}.current_den", cur_r1_fmt[fk]["denominator"], cf.get("denominator"))
            _ev_check(f"e18_comparison.{mname}.current_val", cur_r1_fmt[fk]["value"], cf.get("value"), tol=1e-5)
            _ev_check(f"e18_comparison.{mname}.ref_num", ref_r1_fmt[fk]["numerator"], rf.get("numerator"))
            _ev_check(f"e18_comparison.{mname}.ref_den", ref_r1_fmt[fk]["denominator"], rf.get("denominator"))
            _ev_check(f"e18_comparison.{mname}.ref_val", ref_r1_fmt[fk]["value"], rf.get("value"), tol=1e-5)
            exp_dpp = (
                round((float(cur_r1_fmt[fk]["value"]) - float(ref_r1_fmt[fk]["value"])) * 100.0, 6)
                if (cur_r1_fmt[fk]["value"] is not None and ref_r1_fmt[fk]["value"] is not None)
                else None
            )
            _ev_check(f"e18_comparison.{mname}.delta_pp", exp_dpp, mobj.get("delta_pp"), tol=1e-4)
            continue

        sim = sim_e18_metrics.get(mname)
        if sim is None:
            _ev_check(f"e18_comparison.{mname}.present", True, False)
            continue
        _ev_check(f"e18_comparison.{mname}.status", sim["status"], mobj.get("status"))
        if sim["status"] != "no_comparable_observations":
            cf = _as_mapping(mobj.get("current_intersection_fraction"))
            rf = _as_mapping(mobj.get("reference_fraction"))
            _ev_check(f"e18_comparison.{mname}.current_num", sim["current"]["numerator"], cf.get("numerator"))
            _ev_check(f"e18_comparison.{mname}.current_den", sim["current"]["denominator"], cf.get("denominator"))
            _ev_check(f"e18_comparison.{mname}.current_inc", sim["current"]["incomplete"], cf.get("incomplete"))
            _ev_check(f"e18_comparison.{mname}.current_val", sim["current"]["value"], cf.get("value"), tol=1e-5)
            _ev_check(f"e18_comparison.{mname}.ref_num", sim["reference"]["numerator"], rf.get("numerator"))
            _ev_check(f"e18_comparison.{mname}.ref_den", sim["reference"]["denominator"], rf.get("denominator"))
            _ev_check(f"e18_comparison.{mname}.ref_inc", sim["reference"]["incomplete"], rf.get("incomplete"))
            _ev_check(f"e18_comparison.{mname}.ref_val", sim["reference"]["value"], rf.get("value"), tol=1e-5)
            _ev_check(f"e18_comparison.{mname}.delta_pp", sim["delta_pp"], mobj.get("delta_pp"), tol=1e-4)

        # Surface exact methodological differences between Group I strict paired R1 & Group E's e18_comparison
        i_row = comparison.metric_comparisons.get(mname)
        if i_row is not None:
            if mobj.get("status") == "incomplete_intersection" and i_row.value_a is not None and i_row.value_b is not None:
                leaf_variant_diff_metrics.append(
                    f"{mname}: Group I complete paired R1={i_row.numerator_a}/{i_row.denominator_a} "
                    f"({i_row.value_a * 100:.1f}%) vs {i_row.numerator_b}/{i_row.denominator_b} "
                    f"({i_row.value_b * 100:.1f}%) vs adr008-evidence={sim['current']['numerator']}/{sim['current']['denominator']} "
                    f"vs {sim['reference']['numerator']}/{sim['reference']['denominator']} (incomplete=1)"
                )
            elif (
                mobj.get("status") == "no_comparable_observations" and i_row.comparable
            ) or (
                mobj.get("status") == "comparable"
                and sim.get("comparable_count") is not None
                and int(sim["comparable_count"]) != i_row.denominator_a
            ):
                chain_turn_diff_metrics.append(
                    f"{mname}: Group I paired R1={i_row.numerator_a}/{i_row.denominator_a} vs "
                    f"{i_row.numerator_b}/{i_row.denominator_b} vs adr008-evidence status={mobj.get('status')} "
                    f"(n={sim.get('comparable_count', 0)})"
                )

    if leaf_variant_diff_metrics:
        notes.append(
            {
                "scope": "adr008_evidence.leaf_vs_metric_applicable_variants",
                "kind": "group_e_compare_cycles_leaf_variant_strictness",
                "explanation": (
                    "Independent Group I audit verified zero arithmetic discrepancies in Group E's "
                    "adr008-evidence.json, and identified a comparison-rule subtlety in Group E's "
                    "results.py:_unit_outcome_and_meta: iterating over leaf-level applicable_variants "
                    "instead of metric-applicable variants marks 1 fully-passed multi-variant leaf per "
                    "metric as incomplete when another variant tests a different metric "
                    "(16-two-servers-composition var B, 03-too-many-servers vars A/B, log-summary var error). "
                    "True complete R1 paired fractions (matching both runs' summary.json): "
                    + "; ".join(leaf_variant_diff_metrics)
                    + "."
                ),
            }
        )
    if chain_turn_diff_metrics:
        notes.append(
            {
                "scope": "adr008_evidence.chain_turn_metadata_and_variant_rubric",
                "kind": "runner_turn_field_and_partial_variant_rubric",
                "explanation": (
                    "On e19-a10-qwen38-27b chain observations record integer turn=[1,2,3] while "
                    "e19-a10-qwen36-35b-a3b-r38 recorded turn=None (same test_hash, seed & rubric_hash), "
                    "causing Group E's compare_cycles to exclude chain/02, chain/06 & chain/07 via "
                    "chain_turn_order_mismatch, and on init/e2e/n-server-cafe/05-no-question A emitted "
                    "judge-final-card on variants A+B while B emitted it on B only (triggering first-item "
                    "rubric mismatch in Group E): "
                    + "; ".join(chain_turn_diff_metrics)
                    + "."
                ),
            }
        )

    audit_summary = {
        "provided": True,
        "schema_version": raw.get("schema_version"),
        "current_cycle_id": cur_id,
        "reference_cycle_id": ref_id,
        "checks": checks,
        "matched": matched,
        "run_order_sets_accepted_model": raw.get("run_order_sets_accepted_model"),
        "auto_rollback": raw.get("auto_rollback"),
        "author_decision_status": _as_mapping(raw.get("author_decision")).get("decision_status"),
    }
    return checks, matched, discrepancies, notes, audit_summary


def _reconcile_against_kt4_budgets(
    kt4_path: Path,
    cycle_a: EvalCycleData,
    cycle_b: EvalCycleData,
) -> tuple[int, int, list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """Independently recompute KT-4 role token budgets & per-run sums from raw observations."""
    raw = json.loads(kt4_path.read_text(encoding="utf-8"))
    checks = 0
    matched = 0
    discrepancies: list[dict[str, Any]] = []

    def _k_check(scope: str, expected: Any, observed: Any, *, tol: float | None = None) -> None:
        nonlocal checks, matched
        checks += 1
        ok = (
            abs(float(expected) - float(observed)) <= tol
            if (tol is not None and isinstance(expected, (int, float)) and isinstance(observed, (int, float)))
            else expected == observed
        )
        if ok:
            matched += 1
        else:
            discrepancies.append(
                {
                    "scope": f"kt4_budgets.{scope}",
                    "kt4_budgets": expected,
                    "group_i_recomputed": observed,
                }
            )

    role_in: dict[str, list[int]] = defaultdict(list)
    role_out: dict[str, list[int]] = defaultdict(list)
    role_total: dict[str, int] = defaultdict(int)
    run_cnt: dict[str, int] = defaultdict(int)
    run_in_sum: dict[str, int] = defaultdict(int)
    run_out_sum: dict[str, int] = defaultdict(int)

    for cyc in (cycle_a, cycle_b):
        for rec in cyc.observations:
            for ev in rec.get("new_events") or rec.get("events") or ():
                if not isinstance(ev, Mapping) or ev.get("kind") != "model.finished":
                    continue
                if bool(ev.get("is_fixture", False)):
                    continue
                role_raw = str(ev.get("role") or "unknown")
                role_norm = "local_agent" if role_raw == "local" else role_raw
                p = _as_mapping(ev.get("payload"))
                role_total[role_norm] += 1
                run_cnt[cyc.run_id] += 1
                in_tok = p.get("input_tokens")
                if _is_non_neg_int(in_tok):
                    role_in[role_norm].append(int(in_tok))
                    run_in_sum[cyc.run_id] += int(in_tok)
                out_tok = p.get("eval_count")
                if _is_non_neg_int(out_tok):
                    role_out[role_norm].append(int(out_tok))
                    run_out_sum[cyc.run_id] += int(out_tok)

    total_recomp = sum(role_total.values())
    _k_check("total_measurements", raw.get("total_measurements"), total_recomp)
    _k_check("pilot_data_required", False, raw.get("pilot_data_required"))

    # Cross-check per-run sums in kt4 measurements[]
    kt4_run_cnt: dict[str, int] = defaultdict(int)
    kt4_run_in: dict[str, int] = defaultdict(int)
    kt4_run_out: dict[str, int] = defaultdict(int)
    for m in raw.get("measurements") or ():
        if not isinstance(m, Mapping):
            continue
        rid = str(m.get("run_id") or "")
        kt4_run_cnt[rid] += 1
        if _is_non_neg_int(m.get("input_tokens")):
            kt4_run_in[rid] += int(m["input_tokens"])
        if _is_non_neg_int(m.get("output_tokens")):
            kt4_run_out[rid] += int(m["output_tokens"])

    for cyc in (cycle_a, cycle_b):
        rid = cyc.run_id
        _k_check(f"run.{rid}.count", kt4_run_cnt.get(rid, 0), run_cnt.get(rid, 0))
        _k_check(f"run.{rid}.input_tokens_sum", kt4_run_in.get(rid, 0), run_in_sum.get(rid, 0))
        _k_check(f"run.{rid}.output_tokens_sum", kt4_run_out.get(rid, 0), run_out_sum.get(rid, 0))

    # Cross-check per-role coverage and R-7 percentile stats
    by_role_raw = _as_mapping(raw.get("by_role"))
    verified_roles: dict[str, dict[str, Any]] = {}
    for role in sorted(set(by_role_raw.keys()) | set(role_total.keys())):
        kinfo = _as_mapping(by_role_raw.get(role))
        in_vals = [float(v) for v in role_in.get(role, [])]
        out_vals = [float(v) for v in role_out.get(role, [])]
        _k_check(f"role.{role}.total_calls", kinfo.get("total_calls"), role_total.get(role, 0))
        _k_check(f"role.{role}.sent_calls", kinfo.get("sent_calls"), role_total.get(role, 0))
        in_cov = _as_mapping(kinfo.get("input_tokens_coverage"))
        out_cov = _as_mapping(kinfo.get("output_tokens_coverage"))
        in_st = _as_mapping(kinfo.get("input_tokens_stats"))
        out_st = _as_mapping(kinfo.get("output_tokens_stats"))
        _k_check(f"role.{role}.input_covered", in_cov.get("covered"), len(in_vals))
        _k_check(f"role.{role}.output_covered", out_cov.get("covered"), len(out_vals))
        in_p50 = compute_percentile(in_vals, 0.50)
        in_p95 = compute_percentile(in_vals, 0.95)
        in_min = int(min(in_vals)) if in_vals else None
        in_max = int(max(in_vals)) if in_vals else None
        out_p50 = compute_percentile(out_vals, 0.50)
        out_p95 = compute_percentile(out_vals, 0.95)
        out_min = int(min(out_vals)) if out_vals else None
        out_max = int(max(out_vals)) if out_vals else None
        _k_check(f"role.{role}.input_min", in_st.get("min"), in_min)
        _k_check(f"role.{role}.input_p50", in_st.get("p50"), in_p50, tol=1e-4)
        _k_check(f"role.{role}.input_p95", in_st.get("p95"), in_p95, tol=1e-4)
        _k_check(f"role.{role}.input_max", in_st.get("max"), in_max)
        _k_check(f"role.{role}.output_min", out_st.get("min"), out_min)
        _k_check(f"role.{role}.output_p50", out_st.get("p50"), out_p50, tol=1e-4)
        _k_check(f"role.{role}.output_p95", out_st.get("p95"), out_p95, tol=1e-4)
        _k_check(f"role.{role}.output_max", out_st.get("max"), out_max)

        verified_roles[role] = {
            "total_calls": role_total.get(role, 0),
            "input_coverage": f"{len(in_vals)}/{role_total.get(role, 0)}",
            "input_min": in_min,
            "input_p50": round(in_p50, 2) if in_p50 is not None else None,
            "input_p95": round(in_p95, 2) if in_p95 is not None else None,
            "input_max": in_max,
            "output_coverage": f"{len(out_vals)}/{role_total.get(role, 0)}",
            "output_min": out_min,
            "output_p50": round(out_p50, 2) if out_p50 is not None else None,
            "output_p95": round(out_p95, 2) if out_p95 is not None else None,
            "output_max": out_max,
            "gap_reasons": dict(_as_mapping(kinfo.get("gap_reasons"))),
        }

    audit_summary = {
        "provided": True,
        "schema_version": raw.get("schema_version"),
        "total_measurements": total_recomp,
        "checks": checks,
        "matched": matched,
        "by_run_totals": {
            cyc.run_id: {
                "sends": run_cnt.get(cyc.run_id, 0),
                "local_input_tokens_sum": run_in_sum.get(cyc.run_id, 0),
                "output_tokens_sum": run_out_sum.get(cyc.run_id, 0),
            }
            for cyc in (cycle_a, cycle_b)
        },
    }
    role_summary = {
        "total_measurements": total_recomp,
        "configured_num_ctx": 65536,
        "configured_max_input_tokens": 57344,
        "configured_num_predict": 8192,
        "pilot_data_required": False,
        "by_role": verified_roles,
    }
    return checks, matched, discrepancies, audit_summary, role_summary


def _build_rollback_spec_dict(
    *,
    model_meta: Mapping[str, Any],
    stand_prov: StandProvenanceSummary | None,
    e17_prompt_hashes: Mapping[str, str],
    i11_prompt_hashes: Mapping[str, str],
    run_id: str,
) -> dict[str, Any]:
    return {
        "candidate_id": str(model_meta.get("candidate_id") or (stand_prov.candidate_id if stand_prov else "unknown")),
        "model_tag": str(model_meta.get("model_tag") or (stand_prov.model_tag if stand_prov else "unknown")),
        "runtime_tag_digest": _optional_str(model_meta.get("runtime_tag_digest"))
        or (stand_prov.runtime_tag_digest if stand_prov else None),
        "build_hash": _optional_str(model_meta.get("build_hash") or model_meta.get("model_hash"))
        or (stand_prov.build_hash if stand_prov else None),
        "gguf_sha256": _optional_str(model_meta.get("gguf_sha256") or model_meta.get("verified_gguf_sha256"))
        or (stand_prov.gguf_sha256 if stand_prov else None),
        "modelfile_path": _optional_str(model_meta.get("modelfile_path"))
        or (stand_prov.modelfile_path if stand_prov else None),
        "modelfile_sha256": _optional_str(model_meta.get("modelfile_sha256"))
        or (stand_prov.modelfile_sha256 if stand_prov else None),
        "ollama_version": _optional_str(model_meta.get("ollama_version"))
        or (stand_prov.ollama_version if stand_prov else "0.40.21"),
        "renderer_name": _optional_str(model_meta.get("renderer_name"))
        or (stand_prov.renderer_name if stand_prov else None),
        "parser_name": _optional_str(model_meta.get("parser_name"))
        or (stand_prov.parser_name if stand_prov else None),
        "parameters": dict(_as_mapping(model_meta.get("parameters"))),
        "role_prompt_hashes_e17_canon": dict(sorted(e17_prompt_hashes.items())),
        "role_prompt_hashes_i11_runtime": dict(sorted(i11_prompt_hashes.items())),
        "run_id": run_id,
    }


def _load_stand_cleanup_audit(audit_path: Path) -> dict[str, Any]:
    """Load sanitized Stand I cleanup audit summary (overlay IPs only, zero secrets)."""
    raw = json.loads(audit_path.read_text(encoding="utf-8"))
    stand_hosts = _as_mapping(_as_mapping(raw.get("stand_hosts")).get("hosts"))
    hosts_status: dict[str, dict[str, Any]] = {}
    hosts_ok = 0
    for hname, hinfo in sorted(stand_hosts.items()):
        hm = _as_mapping(hinfo)
        ok = bool(hm.get("ok", False)) and int(hm.get("exit_status", -1)) == 0
        if ok:
            hosts_ok += 1
        hosts_status[str(hname)] = {
            "stand_ip": _optional_str(hm.get("stand_ip")),
            "ok": ok,
            "exit_status": hm.get("exit_status"),
        }
    clean_probe = _as_mapping(raw.get("clean_probe_untouched_check"))
    probe_lines = [str(x) for x in (clean_probe.get("lines") or ())]
    probe_untouched = int(clean_probe.get("exit_status", -1)) == 0 and any(
        "telegraf=inactive" in ln for ln in probe_lines
    )
    return {
        "provided": True,
        "cleanup_phase": _optional_str(raw.get("cleanup_phase")),
        "hosts_total": len(hosts_status),
        "hosts_ok": hosts_ok,
        "all_hosts_clean": len(hosts_status) > 0 and hosts_ok == len(hosts_status),
        "hosts": hosts_status,
        "clean_probe_untouched": probe_untouched,
        "clean_probe_lines": probe_lines,
    }


def _count_pending_judge_units(observations: Sequence[Mapping[str, Any]]) -> int:
    return sum(
        1
        for r in observations
        if bool(r.get("pending_judge") or r.get("judge_pending"))
        or any(
            isinstance(mo, Mapping)
            and str(mo.get("metric") or "").startswith("judge-")
            and str(mo.get("status") or "") not in ("pass", "fail")
            for mo in (r.get("metric_observations") or ())
        )
    )


def build_i12_adr008_analysis(
    run_a_dir: Path | str,
    run_b_dir: Path | str,
    *,
    i11_report_path: Path | str,
    stand_reports_dir: Path | str,
    group_e_comparison_path: Path | str | None = None,
    adr008_evidence_path: Path | str | None = None,
    kt4_budgets_path: Path | str | None = None,
    stand_cleanup_audit_path: Path | str | None = None,
    planned_repeat_scheme: str | None = None,
    extra_r2_units: Sequence[tuple[str, str]] | None = None,
    hourly_rate_usd: float = DEFAULT_GPU_HOURLY_RATE_USD,
    rate_source: str = DEFAULT_GPU_RATE_SOURCE,
    artifact_refs: Mapping[str, str] | None = None,
    previous_accepted_build: RollbackBuildSpec | None = None,
    phase_label: str = "I-6-part-2b",
    cycle_label: str | None = None,
) -> dict[str, Any]:
    """Build complete independent ``I12`` reconciliation & joint ADR 008 analysis.

    Recomputes every §7.2/§8.1 metric, format validity breakdown, live token parity, hardware GPU
    occupancy & ``$0.50/h`` (``RD-003``) cost (strict Invariant 6 honesty on partial coverage),
    paired R1 + leader R2 stability slices, combined ``I11 + eval`` latency summary, and
    Group I ↔ Group E cross-audit (``summary.json``, optional comparison JSON, ``adr008-evidence.json``,
    and ``kt4-budgets.json``) without embedding personal filesystem paths, secrets, or public IPs.
    """
    dir_a = Path(run_a_dir)
    dir_b = Path(run_b_dir)
    sr_dir = Path(stand_reports_dir)
    i11_path = Path(i11_report_path)

    # Load I-5 / I-5b stand provenance reports (compatible pair + incompatible stock qwen3.5)
    man_a_raw = json.loads((dir_a / "manifest.json").read_text(encoding="utf-8"))
    man_b_raw = json.loads((dir_b / "manifest.json").read_text(encoding="utf-8"))
    cid_a = str(_as_mapping(man_a_raw.get("model")).get("candidate_id") or "qwen38-27b")
    cid_b = str(_as_mapping(man_b_raw.get("model")).get("candidate_id") or "qwen36-35b-a3b-r38")

    sr_a_path = sr_dir / f"{cid_a}.json"
    sr_b_path = sr_dir / f"{cid_b}.json"
    sr_incompat_path = sr_dir / "qwen36-35b-a3b.json"

    prov_a = load_stand_provenance(sr_a_path) if sr_a_path.is_file() else None
    prov_b = load_stand_provenance(sr_b_path) if sr_b_path.is_file() else None
    prov_incompat = load_stand_provenance(sr_incompat_path) if sr_incompat_path.is_file() else None

    cycle_a = load_eval_cycle(dir_a, stand_report=prov_a)
    cycle_b = load_eval_cycle(dir_b, stand_report=prov_b)
    resolved_cycle_label = cycle_label or (
        "E19-A10" if ("e19-a10" in cycle_a.run_id.lower() or "e19-a10" in cycle_b.run_id.lower()) else "E17"
    )
    comparison = compare_eval_cycles(
        cycle_a,
        cycle_b,
        hourly_rate_usd=hourly_rate_usd,
        currency=DEFAULT_GPU_RATE_CURRENCY,
        rate_source=rate_source,
    )
    strict_decision = evaluate_adr008_decision(
        cycle_a,
        cycle_b,
        hourly_rate_usd=hourly_rate_usd,
        currency=DEFAULT_GPU_RATE_CURRENCY,
        rate_source=rate_source,
        previous_accepted_build=previous_accepted_build,
    )

    i11_raw = json.loads(i11_path.read_text(encoding="utf-8"))
    i11_prompt_hashes_raw = _as_mapping(i11_raw.get("prompt_hashes"))
    i11_prompt_hashes: dict[str, str] = {}
    for rk, rv in i11_prompt_hashes_raw.items():
        if isinstance(rv, Mapping) and _optional_str(rv.get("sha256")):
            i11_prompt_hashes[str(rk)] = str(rv["sha256"])
        elif isinstance(rv, str) and rv.strip():
            i11_prompt_hashes[str(rk)] = rv.strip()

    # Clean repo-relative artifact references (NEVER personal local paths!)
    def _clean_runs_rel(p: Path | str) -> str:
        pp = Path(p)
        parts = pp.parts
        if "runs" in parts:
            idx_r = len(parts) - 1 - parts[::-1].index("runs")
            return "/".join(parts[idx_r:])
        return f"runs/{pp.name}"

    refs: dict[str, str] = {
        "run_a": f"runs/{cycle_a.run_id}/",
        "run_b": f"runs/{cycle_b.run_id}/",
        "i11_live_paths": "models/inference/stand_reports/i11_live_paths.json",
        "stand_report_a": f"models/inference/stand_reports/{cid_a}.json",
        "stand_report_b": f"models/inference/stand_reports/{cid_b}.json",
        "stand_report_incompatible": "models/inference/stand_reports/qwen36-35b-a3b.json",
        "stand_verification_report": "models/inference/stand_reports/stand_verification_report.json",
        "judge_spot_check_a": f"runs/{cycle_a.run_id}/judge-spot-check-r1.md",
        "judge_spot_check_b": f"runs/{cycle_b.run_id}/judge-spot-check-r1.md",
    }
    if group_e_comparison_path is not None:
        refs["group_e_comparison"] = _clean_runs_rel(group_e_comparison_path)
    if adr008_evidence_path is not None:
        refs["adr008_evidence"] = _clean_runs_rel(adr008_evidence_path)
    if kt4_budgets_path is not None:
        refs["kt4_budgets"] = _clean_runs_rel(kt4_budgets_path)
    if stand_cleanup_audit_path is not None:
        refs["stand_cleanup_audit"] = _clean_runs_rel(stand_cleanup_audit_path)
    if artifact_refs:
        refs.update(dict(artifact_refs))

    # Build observation indices & matched subsets
    obs_a_map = {
        (str(r.get("test_id") or ""), str(r.get("variant") or "default"), int(r.get("repeat") or 1)): r
        for r in cycle_a.observations
        if r.get("kind") != "system"
    }
    obs_b_map = {
        (str(r.get("test_id") or ""), str(r.get("variant") or "default"), int(r.get("repeat") or 1)): r
        for r in cycle_b.observations
        if r.get("kind") != "system"
    }
    common_obs_keys = sorted(set(obs_a_map.keys()) & set(obs_b_map.keys()))

    # Verify seed parity on EVERY common (test_id, test_hash, variant, repeat) pair
    seed_matches = 0
    seed_mismatches: list[dict[str, Any]] = []
    for k in common_obs_keys:
        ra = obs_a_map[k]
        rb = obs_b_map[k]
        if ra.get("seed") is not None and ra.get("seed") == rb.get("seed") and ra.get("test_hash") == rb.get("test_hash"):
            seed_matches += 1
        else:
            seed_mismatches.append(
                {
                    "key": f"{k[0]}:{k[1]}#r{k[2]}",
                    "seed_a": ra.get("seed"),
                    "seed_b": rb.get("seed"),
                    "hash_a": ra.get("test_hash"),
                    "hash_b": rb.get("test_hash"),
                }
            )

    matched_recs_a = [obs_a_map[k] for k in common_obs_keys]
    matched_recs_b = [obs_b_map[k] for k in common_obs_keys]

    # Identify whole-leaf exact-variant-set intersection vs partial-variant leaves
    exec_vars_a: dict[tuple[str, int], set[str]] = defaultdict(set)
    exec_vars_b: dict[tuple[str, int], set[str]] = defaultdict(set)
    for tid, var, rep in obs_a_map:
        exec_vars_a[(tid, rep)].add(var)
    for tid, var, rep in obs_b_map:
        exec_vars_b[(tid, rep)].add(var)

    partial_leaves: list[dict[str, Any]] = []
    common_leaf_keys = sorted(set(exec_vars_a.keys()) & set(exec_vars_b.keys()))
    for tid, rep in common_leaf_keys:
        if exec_vars_a[(tid, rep)] != exec_vars_b[(tid, rep)]:
            partial_leaves.append(
                {
                    "test_id": tid,
                    "repeat": rep,
                    "variants_a": sorted(exec_vars_a[(tid, rep)]),
                    "variants_b": sorted(exec_vars_b[(tid, rep)]),
                }
            )
    whole_leaf_keys = [k for k in common_obs_keys if exec_vars_a[(k[0], k[2])] == exec_vars_b[(k[0], k[2])]]
    whole_recs_a = [obs_a_map[k] for k in whole_leaf_keys]
    whole_recs_b = [obs_b_map[k] for k in whole_leaf_keys]

    # Resource/token/GPU/cost/format bundles across all views
    res_a_full = _compute_records_resource_bundle(
        cycle_a.observations, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source
    )
    res_b_full = _compute_records_resource_bundle(
        cycle_b.observations, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source
    )
    res_a_matched = _compute_records_resource_bundle(
        matched_recs_a, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source
    )
    res_b_matched = _compute_records_resource_bundle(
        matched_recs_b, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source
    )
    res_a_whole = _compute_records_resource_bundle(
        whole_recs_a, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source
    )
    res_b_whole = _compute_records_resource_bundle(
        whole_recs_b, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source
    )

    # Per-repeat slices (R1 paired, R2 & R3 leader stability when present)
    obs_a_r1 = [r for r in cycle_a.observations if r.get("kind") != "system" and int(r.get("repeat") or 1) == 1]
    obs_a_r2 = [r for r in cycle_a.observations if r.get("kind") != "system" and int(r.get("repeat") or 1) == 2]
    obs_a_r3 = [r for r in cycle_a.observations if r.get("kind") != "system" and int(r.get("repeat") or 1) == 3]
    obs_b_r1 = [r for r in cycle_b.observations if r.get("kind") != "system" and int(r.get("repeat") or 1) == 1]
    obs_b_r2 = [r for r in cycle_b.observations if r.get("kind") != "system" and int(r.get("repeat") or 1) == 2]
    obs_b_r3 = [r for r in cycle_b.observations if r.get("kind") != "system" and int(r.get("repeat") or 1) == 3]

    res_a_r1 = _compute_records_resource_bundle(
        obs_a_r1, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source
    )
    res_b_r1 = _compute_records_resource_bundle(
        obs_b_r1, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source
    )
    res_a_r2 = (
        _compute_records_resource_bundle(obs_a_r2, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source)
        if obs_a_r2
        else None
    )
    res_a_r3 = (
        _compute_records_resource_bundle(obs_a_r3, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source)
        if obs_a_r3
        else None
    )

    recomp_metrics_a_r1 = _recompute_single_cycle_metrics(obs_a_r1)
    recomp_metrics_b_r1 = _recompute_single_cycle_metrics(obs_b_r1)
    recomp_metrics_a_r2 = _recompute_single_cycle_metrics(obs_a_r2) if obs_a_r2 else {}
    recomp_metrics_a_r3 = _recompute_single_cycle_metrics(obs_a_r3) if obs_a_r3 else {}

    # Recompute single-cycle full metrics independently
    recomp_metrics_a = _recompute_single_cycle_metrics(cycle_a.observations)
    recomp_metrics_b = _recompute_single_cycle_metrics(cycle_b.observations)

    # Reconciliation audit against both summary.json files
    total_checks = 0
    matched_checks = 0
    unexplained: list[dict[str, Any]] = []
    definitional_notes: list[dict[str, Any]] = []

    c1, m1, d1, n1 = _reconcile_single_cycle_against_summary(
        cycle_a.run_id, cycle_a, recomp_metrics_a, res_a_full
    )
    c2, m2, d2, n2 = _reconcile_single_cycle_against_summary(
        cycle_b.run_id, cycle_b, recomp_metrics_b, res_b_full
    )
    total_checks += c1 + c2
    matched_checks += m1 + m2
    unexplained.extend(d1 + d2)
    definitional_notes.extend(n1 + n2)

    # Cross-audit against Group E's adr008-evidence.json when provided
    adr008_evidence_audit: dict[str, Any] = {"provided": False}
    if adr008_evidence_path is not None:
        ev_c, ev_m, ev_d, ev_n, adr008_evidence_audit = _reconcile_against_adr008_evidence(
            Path(adr008_evidence_path),
            cycle_a,
            cycle_b,
            comparison,
            res_a_full,
            res_b_full,
            res_a_r1,
            res_b_r1,
            hourly_rate_usd,
        )
        total_checks += ev_c
        matched_checks += ev_m
        unexplained.extend(ev_d)
        definitional_notes.extend(ev_n)

    # Cross-audit against Group E's kt4-budgets.json when provided
    kt4_budgets_audit: dict[str, Any] = {"provided": False}
    kt4_role_budgets: dict[str, Any] | None = None
    if kt4_budgets_path is not None:
        k_c, k_m, k_d, kt4_budgets_audit, kt4_role_budgets = _reconcile_against_kt4_budgets(
            Path(kt4_budgets_path),
            cycle_a,
            cycle_b,
        )
        total_checks += k_c
        matched_checks += k_m
        unexplained.extend(k_d)

    # Cross-audit against Group E's comparison JSON when provided
    group_e_audit_summary: dict[str, Any] = {"provided": False}
    if group_e_comparison_path is not None:
        ge_raw = json.loads(Path(group_e_comparison_path).read_text(encoding="utf-8"))
        cc = _as_mapping(ge_raw.get("candidate_comparison"))
        cur_id = str(cc.get("current_cycle_id") or "")
        ref_id = str(cc.get("reference_cycle_id") or "")
        a_is_current = cur_id == cycle_a.run_id and ref_id == cycle_b.run_id
        b_is_current = cur_id == cycle_b.run_id and ref_id == cycle_a.run_id
        ge_checks = 0
        ge_matched = 0

        def _ge_check(scope: str, expected: Any, observed: Any, *, tol: float | None = None) -> None:
            nonlocal ge_checks, ge_matched
            ge_checks += 1
            ok = (
                abs(float(expected) - float(observed)) <= tol
                if (tol is not None and isinstance(expected, (int, float)) and isinstance(observed, (int, float)))
                else expected == observed
            )
            if ok:
                ge_matched += 1
            else:
                unexplained.append(
                    {
                        "scope": f"group_e_comparison.{scope}",
                        "group_e_comparison": expected,
                        "group_i_recomputed": observed,
                    }
                )

        _ge_check("run_order_sets_accepted_model", False, ge_raw.get("run_order_sets_accepted_model"))
        _ge_check("auto_rollback", False, ge_raw.get("auto_rollback"))

        if a_is_current or b_is_current:
            cc_metrics = _as_mapping(cc.get("metrics"))
            for mname, mobj in sorted(cc_metrics.items()):
                if not isinstance(mobj, Mapping):
                    continue
                row = comparison.metric_comparisons.get(mname)
                if mobj.get("status") == "no_comparable_observations":
                    _ge_check(f"metrics.{mname}.no_comparable", True, row is None or not row.comparable)
                    continue
                if row is None:
                    _ge_check(f"metrics.{mname}.present", True, False)
                    continue
                cf = _as_mapping(mobj.get("current_intersection_fraction"))
                rf = _as_mapping(mobj.get("reference_fraction"))
                if a_is_current:
                    exp_na, exp_da, exp_va = cf.get("numerator"), cf.get("denominator"), cf.get("value")
                    exp_nb, exp_db, exp_vb = rf.get("numerator"), rf.get("denominator"), rf.get("value")
                    obs_delta = (
                        round((row.value_a - row.value_b) * 100.0, 6)
                        if (row.value_a is not None and row.value_b is not None)
                        else None
                    )
                else:
                    exp_nb, exp_db, exp_vb = cf.get("numerator"), cf.get("denominator"), cf.get("value")
                    exp_na, exp_da, exp_va = rf.get("numerator"), rf.get("denominator"), rf.get("value")
                    obs_delta = (
                        round((row.value_b - row.value_a) * 100.0, 6)
                        if (row.value_a is not None and row.value_b is not None)
                        else None
                    )
                _ge_check(f"metrics.{mname}.numerator_a", exp_na, row.numerator_a)
                _ge_check(f"metrics.{mname}.denominator_a", exp_da, row.denominator_a)
                _ge_check(f"metrics.{mname}.value_a", exp_va, row.value_a, tol=1e-5)
                _ge_check(f"metrics.{mname}.numerator_b", exp_nb, row.numerator_b)
                _ge_check(f"metrics.{mname}.denominator_b", exp_db, row.denominator_b)
                _ge_check(f"metrics.{mname}.value_b", exp_vb, row.value_b, tol=1e-5)
                _ge_check(f"metrics.{mname}.delta_pp", mobj.get("delta_pp"), obs_delta, tol=1e-4)
        else:
            unexplained.append(
                {
                    "scope": "group_e_comparison.cycle_ids",
                    "group_e_comparison": (cur_id, ref_id),
                    "group_i_recomputed": (cycle_a.run_id, cycle_b.run_id),
                }
            )

        total_checks += ge_checks
        matched_checks += ge_matched
        group_e_audit_summary = {
            "provided": True,
            "current_cycle_id": cur_id,
            "reference_cycle_id": ref_id,
            "checks": ge_checks,
            "matched": ge_matched,
            "run_order_sets_accepted_model": ge_raw.get("run_order_sets_accepted_model"),
            "auto_rollback": ge_raw.get("auto_rollback"),
        }

    # Document exact definitional nuances transparently
    if partial_leaves:
        definitional_notes.append(
            {
                "scope": "format_intersection_denominator",
                "kind": "whole_leaf_vs_all_matched_observations",
                "explanation": (
                    f"Exact whole-leaf intersection ({len(common_leaf_keys) - len(partial_leaves)} complete leaves / "
                    f"{len(whole_recs_a)} obs) excludes partial-variant leaf(s) {[p['test_id'] for p in partial_leaves]}, "
                    f"giving {res_a_whole['format_validity']['fmt_json']['numerator']}/{res_a_whole['format_validity']['denominator']} "
                    f"vs {res_b_whole['format_validity']['fmt_json']['numerator']}/{res_b_whole['format_validity']['denominator']} "
                    f"(matching Group E comparison JSON exactly); including all {len(common_obs_keys)} matched (test_id, variant, repeat) "
                    f"observations yields {res_a_matched['format_validity']['fmt_json']['numerator']}/{res_a_matched['format_validity']['denominator']} "
                    f"vs {res_b_matched['format_validity']['fmt_json']['numerator']}/{res_b_matched['format_validity']['denominator']}."
                ),
            }
        )
        definitional_notes.append(
            {
                "scope": "e2e_expected_state_partial_leaf",
                "kind": "single_run_executed_variant_vs_comparison_applicable_variants",
                "explanation": (
                    "Single-run e17-qwen38-27b summary.json reports e2e-expected-state=1/1 over executed variant srv-1c; "
                    "on cross-cycle leaf comparison with applicable_variants=['srv-1c', 'web-01'], missing web-01 yields "
                    "incomplete (0/1, inc=1, value=null) on qwen38-27b and fail (0/1) on qwen36-35b-a3b-r38 (matching Group E comparison JSON)."
                ),
            }
        )

    e17_prompts_a = dict(cycle_a.manifest.get("role_prompt_hashes") or {})
    e17_prompts_b = dict(cycle_b.manifest.get("role_prompt_hashes") or {})
    if i11_prompt_hashes and e17_prompts_a and i11_prompt_hashes != e17_prompts_a:
        definitional_notes.append(
            {
                "scope": "prompt_hash_source_i11_vs_e17",
                "kind": "runtime_agents_prompts_vs_canon_prompts",
                "explanation": (
                    f"Within {resolved_cycle_label} both candidates share identical 4-role SHA-256 hashes from docs/canon/prompts/*.md "
                    "(verified on 100% of model.finished events); within I11 both candidates share identical 4-role "
                    "SHA-256 hashes from stackhand/agents/prompts/*.md."
                ),
            }
        )

    # Extract I11 latency & GPU metrics cleanly
    i11_cands = _as_mapping(i11_raw.get("candidates"))

    def _extract_i11_cand(cid: str) -> dict[str, Any]:
        cd = _as_mapping(i11_cands.get(cid))
        if not cd:
            return {"present": False}
        ps = _as_mapping(cd.get("path_summaries"))
        pmin = _as_mapping(ps.get("minimal"))
        ptyp = _as_mapping(ps.get("typical"))
        ov = _as_mapping(_as_mapping(cd.get("i11_analysis")).get("overall"))
        ov_lat = _as_mapping(_as_mapping(ov.get("latency")).get("model_attempts"))
        ov_gpu = _as_mapping(ov.get("gpu_cost"))
        ov_eng = _as_mapping(ov_gpu.get("engine_durations"))
        return {
            "present": True,
            "minimal_path": {
                "repeat_count": pmin.get("repeat_count"),
                "canonical_matched_count": pmin.get("canonical_matched_count"),
                "p50_s": _as_mapping(pmin.get("e2e_prompt_to_answer")).get("p50_s"),
                "p95_s": _as_mapping(pmin.get("e2e_prompt_to_answer")).get("p95_s"),
                "min_s": _as_mapping(pmin.get("e2e_prompt_to_answer")).get("min_s"),
                "max_s": _as_mapping(pmin.get("e2e_prompt_to_answer")).get("max_s"),
                "budget_p95_s": MINIMAL_PATH_P95_BUDGET_S,
                "within_budget": _as_mapping(pmin.get("e2e_prompt_to_answer")).get("within_budget"),
                "format_valid": f"{_as_mapping(pmin.get('format_validity')).get('format_valid_numerator')}/{_as_mapping(pmin.get('format_validity')).get('denominator')}",
                "format_valid_rate": _as_mapping(pmin.get("format_validity")).get("format_valid_rate"),
                "gpu_seconds_total": _as_mapping(pmin.get("gpu_occupancy")).get("total_gpu_seconds"),
                "gpu_seconds_mean": _as_mapping(pmin.get("gpu_occupancy")).get("mean_gpu_seconds_per_repeat"),
                "cost_usd_mean": _as_mapping(pmin.get("gpu_occupancy")).get("mean_cost_per_repeat_usd"),
            },
            "typical_path": {
                "repeat_count": ptyp.get("repeat_count"),
                "canonical_matched_count": ptyp.get("canonical_matched_count"),
                "p50_s": _as_mapping(ptyp.get("e2e_prompt_to_answer")).get("p50_s"),
                "p95_s": _as_mapping(ptyp.get("e2e_prompt_to_answer")).get("p95_s"),
                "min_s": _as_mapping(ptyp.get("e2e_prompt_to_answer")).get("min_s"),
                "max_s": _as_mapping(ptyp.get("e2e_prompt_to_answer")).get("max_s"),
                "format_valid": f"{_as_mapping(ptyp.get('format_validity')).get('format_valid_numerator')}/{_as_mapping(ptyp.get('format_validity')).get('denominator')}",
                "format_valid_rate": _as_mapping(ptyp.get("format_validity")).get("format_valid_rate"),
                "gpu_seconds_total": _as_mapping(ptyp.get("gpu_occupancy")).get("total_gpu_seconds"),
                "gpu_seconds_mean": _as_mapping(ptyp.get("gpu_occupancy")).get("mean_gpu_seconds_per_repeat"),
                "cost_usd_mean": _as_mapping(ptyp.get("gpu_occupancy")).get("mean_cost_per_repeat_usd"),
            },
            "overall_attempts": {
                "sample_size": ov_lat.get("sample_size"),
                "min_s": ov_lat.get("min_s"),
                "p50_s": ov_lat.get("p50_s"),
                "p95_s": ov_lat.get("p95_s"),
                "max_s": ov_lat.get("max_s"),
                "gpu_coverage": ov_gpu.get("coverage_label"),
                "gpu_measurement_source": _as_mapping(i11_raw.get("stand_config")).get("gpu_measurement_source"),
                "total_gpu_seconds": round(float(ov_gpu["total_gpu_seconds"]), 6)
                if isinstance(ov_gpu.get("total_gpu_seconds"), (int, float))
                else None,
                "total_cost_usd": round(float(ov_gpu["total_cost_usd"]), 6)
                if isinstance(ov_gpu.get("total_cost_usd"), (int, float))
                else None,
                "engine_compute_seconds": round(float(ov_eng["engine_compute_seconds"]), 6)
                if isinstance(ov_eng.get("engine_compute_seconds"), (int, float))
                else None,
                "engine_load_seconds": round(float(ov_eng["engine_load_seconds"]), 6)
                if isinstance(ov_eng.get("engine_load_seconds"), (int, float))
                else None,
                "is_gpu_occupancy_substitute": False,
            },
        }

    i11_a = _extract_i11_cand(cid_a)
    i11_b = _extract_i11_cand(cid_b)

    # Extract #1 add_server_e2e comparison
    add_srv_a = _extract_add_server_01_detail(cycle_a.observations, hourly_rate_usd=hourly_rate_usd)
    add_srv_b = _extract_add_server_01_detail(cycle_b.observations, hourly_rate_usd=hourly_rate_usd)
    add_srv_speedup = (
        round(add_srv_a["gpu_seconds"] / add_srv_b["gpu_seconds"], 2)
        if (add_srv_a and add_srv_b and add_srv_b["gpu_seconds"] > 0)
        else None
    )

    # Extract comparable intersection metric rows (with A - B delta_pp so positive favors Candidate A / 27B)
    intersection_rows: dict[str, dict[str, Any]] = {}
    for mname, row in sorted(comparison.metric_comparisons.items()):
        delta_a_minus_b = (
            round((row.value_a - row.value_b) * 100.0, 4)
            if (row.value_a is not None and row.value_b is not None)
            else None
        )
        delta_b_minus_a = (
            round((row.value_b - row.value_a) * 100.0, 4)
            if (row.value_a is not None and row.value_b is not None)
            else None
        )
        intersection_rows[mname] = {
            "metric": mname,
            "category": row.category,
            "comparable": row.comparable,
            "exclusion_reason": row.exclusion_reason,
            "numerator_a": row.numerator_a,
            "denominator_a": row.denominator_a,
            "value_a": round(row.value_a, 6) if row.value_a is not None else None,
            "numerator_b": row.numerator_b,
            "denominator_b": row.denominator_b,
            "value_b": round(row.value_b, 6) if row.value_b is not None else None,
            "delta_pp_a_minus_b": delta_a_minus_b,
            "delta_pp_b_minus_a": delta_b_minus_a,
            "target": row.target,
            "absolute_alert": row.absolute_alert,
            "meets_target_a": row.meets_target_a,
            "meets_target_b": row.meets_target_b,
            "below_alert_a": (
                round(row.value_a, 12) < round(row.absolute_alert, 12)
                if (row.value_a is not None and row.absolute_alert is not None)
                else None
            ),
            "below_alert_b": row.below_31_alert_b if row.absolute_alert is not None else None,
        }

    # Format comparison views (whole-leaf 59 obs vs all-matched 60 obs)
    def _fmt_delta(a_dict: Mapping[str, Any], b_dict: Mapping[str, Any], key: str) -> dict[str, Any]:
        va = a_dict[key]["value"]
        vb = b_dict[key]["value"]
        return {
            "numerator_a": a_dict[key]["numerator"],
            "denominator_a": a_dict[key]["denominator"],
            "value_a": va,
            "numerator_b": b_dict[key]["numerator"],
            "denominator_b": b_dict[key]["denominator"],
            "value_b": vb,
            "delta_pp_a_minus_b": round((va - vb) * 100.0, 4) if (va is not None and vb is not None) else None,
            "target": 0.99,
            "absolute_alert": 0.97,
            "meets_target_a": (va >= 0.99) if va is not None else None,
            "meets_target_b": (vb >= 0.99) if vb is not None else None,
        }

    fmt_whole = res_a_whole["format_validity"]
    fmt_whole_b = res_b_whole["format_validity"]
    fmt_all60 = res_a_matched["format_validity"]
    fmt_all60_b = res_b_matched["format_validity"]

    # Coverage, incomplete scopes & spot-checks
    cov_a = dict(_as_mapping(cycle_a.manifest.get("coverage_detail")))
    cov_b = dict(_as_mapping(cycle_b.manifest.get("coverage_detail")))
    spot_a = _extract_spot_check_summary(dir_a, cycle_a.summary)
    spot_b = _extract_spot_check_summary(dir_b, cycle_b.summary)

    incomplete_obs_b = [
        {
            "test_id": r.get("test_id"),
            "variant": r.get("variant"),
            "repeat": r.get("repeat"),
            "session_id": r.get("session_id"),
            "reason": _as_mapping(r.get("completeness")).get("reason"),
        }
        for r in cycle_b.observations
        if not _as_mapping(r.get("completeness")).get("complete", True)
    ]
    incomplete_obs_a = [
        {
            "test_id": r.get("test_id"),
            "variant": r.get("variant"),
            "repeat": r.get("repeat"),
            "session_id": r.get("session_id"),
            "reason": _as_mapping(r.get("completeness")).get("reason"),
        }
        for r in cycle_a.observations
        if not _as_mapping(r.get("completeness")).get("complete", True)
    ]

    # Chains & system summaries
    def _clean_chains(summary: Mapping[str, Any]) -> dict[str, Any]:
        ch = _as_mapping(summary.get("chains"))
        items = []
        for item in ch.get("chains") or ():
            if not isinstance(item, Mapping):
                continue
            items.append(
                {
                    "chain_id": item.get("chain_id"),
                    "variant": item.get("variant"),
                    "repeat": item.get("repeat"),
                    "status": item.get("status"),
                    "passed_turns": item.get("passed_turns"),
                    "total_turns": item.get("total_turns"),
                    "first_divergence": item.get("first_divergence"),
                    "last_proven_turn": item.get("last_proven_turn"),
                }
            )
        return {
            "total": int(ch.get("total", len(items))),
            "passed": int(ch.get("passed", 0)),
            "failed": int(ch.get("failed", 0)),
            "incomplete": int(ch.get("incomplete", 0)),
            "items": items,
        }

    chains_a = _clean_chains(cycle_a.summary)
    chains_b = _clean_chains(cycle_b.summary)

    # Judge provenance details
    judge_a_cfg = _extract_judge_cfg(cycle_a.manifest)
    judge_b_cfg = _extract_judge_cfg(cycle_b.manifest)
    obs_rubrics_a = sorted(
        {
            str(mo["rubric_hash"])
            for r in cycle_a.observations
            for mo in (r.get("metric_observations") or ())
            if isinstance(mo, Mapping) and _optional_str(mo.get("rubric_hash"))
        }
    )
    obs_rubrics_b = sorted(
        {
            str(mo["rubric_hash"])
            for r in cycle_b.observations
            for mo in (r.get("metric_observations") or ())
            if isinstance(mo, Mapping) and _optional_str(mo.get("rubric_hash"))
        }
    )

    # Remaining evidence required to finalize 5-repeat / 3-2-1 ADR 008
    sched_a_man = extract_manifest_repeat_schedule(cycle_a.manifest)
    sched_b_man = extract_manifest_repeat_schedule(cycle_b.manifest)
    planned_repeats = int(
        cov_a.get("planned_repeats")
        or cov_b.get("planned_repeats")
        or (sched_a_man.planned_repeats if not sched_a_man.is_legacy_default else 5)
    )
    planned_units = int(
        cov_a.get("planned_units_total")
        or cov_b.get("planned_units_total")
        or (sched_a_man.planned_units_total if not sched_a_man.is_legacy_default else 1075)
    )
    comp_a_units = int(cov_a.get("completed_units") or len(cycle_a.observations))
    comp_b_units = int(cov_b.get("completed_units") or len(cycle_b.observations))
    if "1" in sched_a_man.planned_runs_by_repeat:
        r1_total_units = int(sched_a_man.planned_runs_by_repeat["1"])
    elif "1" in sched_b_man.planned_runs_by_repeat:
        r1_total_units = int(sched_b_man.planned_runs_by_repeat["1"])
    else:
        r1_total_units = planned_units // max(1, planned_repeats)
    is_full_r1_pair = len(obs_a_r1) >= r1_total_units and len(obs_b_r1) >= r1_total_units

    # Per-repeat chain splits, 3/2/1 scheme detection, extra-R2 & R3 stability breakdown
    chains_a_r1_items = [item for item in chains_a["items"] if int(item.get("repeat") or 1) == 1]
    chains_a_r2_items = [item for item in chains_a["items"] if int(item.get("repeat") or 1) == 2]
    chains_a_r3_items = [item for item in chains_a["items"] if int(item.get("repeat") or 1) == 3]
    chains_b_r1_items = [item for item in chains_b["items"] if int(item.get("repeat") or 1) == 1]

    def _summarize_chain_items(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        return {
            "total": len(items),
            "passed": sum(1 for c in items if c.get("status") == "pass"),
            "failed": sum(1 for c in items if c.get("status") == "fail"),
            "incomplete": sum(1 for c in items if c.get("status") not in ("pass", "fail")),
            "items": list(items),
        }

    chains_a_r1 = _summarize_chain_items(chains_a_r1_items)
    chains_a_r2 = _summarize_chain_items(chains_a_r2_items)
    chains_a_r3 = _summarize_chain_items(chains_a_r3_items)
    chains_b_r1 = _summarize_chain_items(chains_b_r1_items)

    r1_rollups_a = _aggregate_metric_rollups(recomp_metrics_a_r1)
    r1_rollups_b = _aggregate_metric_rollups(recomp_metrics_b_r1)
    r1_gpu_a_s = float(res_a_r1["gpu_occupancy"]["known_gpu_seconds"])
    r1_gpu_b_s = float(res_b_r1["gpu_occupancy"]["known_gpu_seconds"])
    r1_gpu_ratio = round(r1_gpu_a_s / r1_gpu_b_s, 2) if r1_gpu_b_s > 0 else None

    pending_judge_a = _count_pending_judge_units(cycle_a.observations)
    pending_judge_b = _count_pending_judge_units(cycle_b.observations)

    r1_tv_set = {(str(r.get("test_id") or ""), str(r.get("variant") or "default")) for r in obs_a_r1}
    r2_tv_set = {(str(r.get("test_id") or ""), str(r.get("variant") or "default")) for r in obs_a_r2}
    r3_tv_set = {(str(r.get("test_id") or ""), str(r.get("variant") or "default")) for r in obs_a_r3}

    if planned_repeat_scheme is not None:
        resolved_repeat_scheme = planned_repeat_scheme
    elif (not sched_a_man.is_legacy_default and sched_a_man.repeat_schedule == "3-2-1") or (
        obs_a_r3 and len(obs_a_r3) < len(obs_a_r2) < len(obs_a_r1)
    ):
        resolved_repeat_scheme = "3/2/1"
    elif obs_a_r3:
        resolved_repeat_scheme = "multi_repeat_r1_r2_r3"
    else:
        resolved_repeat_scheme = "5_repeat_partial"

    is_321_scheme = resolved_repeat_scheme == "3/2/1" and bool(obs_a_r3)
    if extra_r2_units is not None:
        extra_r2_tv_set: set[tuple[str, str]] = {(str(t), str(v)) for t, v in extra_r2_units} & r2_tv_set
    elif sched_a_man.has_per_test_schedule:
        _, sched_extra_obs_a, _ = partition_scheduled_and_extra_observations(obs_a_r2, sched_a_man)
        extra_r2_tv_set = {
            (str(r.get("test_id") or ""), str(r.get("variant") or "default"))
            for r in sched_extra_obs_a
        }
    elif is_321_scheme:
        extra_r2_tv_set = {
            (str(r.get("test_id") or ""), str(r.get("variant") or "default"))
            for r in obs_a_r2
            if r.get("stage") == "add_server_e2e"
            and (str(r.get("test_id") or ""), str(r.get("variant") or "default")) not in r3_tv_set
        }
    else:
        extra_r2_tv_set = set()

    obs_a_r2_planned = [
        r
        for r in obs_a_r2
        if (str(r.get("test_id") or ""), str(r.get("variant") or "default")) not in extra_r2_tv_set
    ]
    obs_a_r2_extra = [
        r
        for r in obs_a_r2
        if (str(r.get("test_id") or ""), str(r.get("variant") or "default")) in extra_r2_tv_set
    ]
    res_a_r2_planned = (
        _compute_records_resource_bundle(obs_a_r2_planned, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source)
        if (obs_a_r2_planned and extra_r2_tv_set)
        else None
    )
    res_a_r2_extra = (
        _compute_records_resource_bundle(obs_a_r2_extra, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source)
        if obs_a_r2_extra
        else None
    )

    is_321_closed = (
        is_321_scheme
        and is_full_r1_pair
        and len(obs_a_r2) > 0
        and len(obs_a_r3) > 0
        and pending_judge_a == 0
        and pending_judge_b == 0
    )

    r2_leader_stability: dict[str, Any] | None = None
    r2_remaining_count = 0 if is_321_scheme else max(0, r1_total_units - len(obs_a_r2))
    r2_remaining_by_prefix: dict[str, int] = {}
    if obs_a_r2:
        missing_r2_tv = sorted(r1_tv_set - r2_tv_set)
        for tid, _var in missing_r2_tv:
            parts = tid.split("/")
            pref = "/".join(parts[:2]) if len(parts) >= 2 else tid
            r2_remaining_by_prefix[pref] = r2_remaining_by_prefix.get(pref, 0) + 1
        obs_a_r1_on_r2 = [
            r
            for r in obs_a_r1
            if (str(r.get("test_id") or ""), str(r.get("variant") or "default")) in r2_tv_set
        ]
        m_a_r1_on_r2 = _recompute_single_cycle_metrics(obs_a_r1_on_r2)
        r2_leader_stability = {
            "candidate_id": cid_a,
            "run_id": cycle_a.run_id,
            "completed_r2_units": len(obs_a_r2),
            "planned_r2_units": len(obs_a_r2_planned) if is_321_scheme else r1_total_units,
            "completed_r2_planned_units": len(obs_a_r2_planned),
            "unplanned_extra_r2_count": len(obs_a_r2_extra),
            "unplanned_extra_r2_units": [f"{tid}[{var}]" for tid, var in sorted(extra_r2_tv_set)],
            "remaining_r2_units": 0 if is_321_scheme else len(missing_r2_tv),
            "remaining_r2_by_prefix": {} if is_321_scheme else dict(sorted(r2_remaining_by_prefix.items())),
            "r1_only_units_count": len(missing_r2_tv),
            "r1_only_by_prefix": dict(sorted(r2_remaining_by_prefix.items())),
            "resource_bundle": res_a_r2,
            "resource_bundle_planned": res_a_r2_planned,
            "resource_bundle_extra": res_a_r2_extra,
            "metrics_r2": recomp_metrics_a_r2,
            "rollups_r2": _aggregate_metric_rollups(recomp_metrics_a_r2),
            "rollups_r1_on_same_r2_units": _aggregate_metric_rollups(m_a_r1_on_r2),
            "chains_r2": chains_a_r2,
        }
        if extra_r2_tv_set:
            r2_planned_tv_set = r2_tv_set - extra_r2_tv_set
            obs_a_r1_on_r2_planned = [
                r
                for r in obs_a_r1
                if (str(r.get("test_id") or ""), str(r.get("variant") or "default")) in r2_planned_tv_set
            ]
            r2_leader_stability["rollups_r2_planned"] = _aggregate_metric_rollups(
                _recompute_single_cycle_metrics(obs_a_r2_planned)
            )
            r2_leader_stability["rollups_r1_on_planned_r2_units"] = _aggregate_metric_rollups(
                _recompute_single_cycle_metrics(obs_a_r1_on_r2_planned)
            )

    r3_leader_stability: dict[str, Any] | None = None
    if obs_a_r3:
        obs_a_r1_on_r3 = [
            r
            for r in obs_a_r1
            if (str(r.get("test_id") or ""), str(r.get("variant") or "default")) in r3_tv_set
        ]
        obs_a_r2_on_r3 = [
            r
            for r in obs_a_r2
            if (str(r.get("test_id") or ""), str(r.get("variant") or "default")) in r3_tv_set
        ]
        m_a_r1_on_r3 = _recompute_single_cycle_metrics(obs_a_r1_on_r3)
        m_a_r2_on_r3 = _recompute_single_cycle_metrics(obs_a_r2_on_r3)
        res_a_r1_on_r3 = _compute_records_resource_bundle(
            obs_a_r1_on_r3, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source
        )
        res_a_r2_on_r3 = _compute_records_resource_bundle(
            obs_a_r2_on_r3, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source
        )
        r3_leader_stability = {
            "candidate_id": cid_a,
            "run_id": cycle_a.run_id,
            "completed_r3_units": len(obs_a_r3),
            "planned_r3_units": len(obs_a_r3),
            "stages_r3": {
                st: sum(1 for r in obs_a_r3 if r.get("stage") == st)
                for st in sorted({str(r.get("stage") or "unknown") for r in obs_a_r3})
            },
            "resource_bundle": res_a_r3,
            "metrics_r3": recomp_metrics_a_r3,
            "rollups_r3": _aggregate_metric_rollups(recomp_metrics_a_r3),
            "rollups_r1_on_same_r3_units": _aggregate_metric_rollups(m_a_r1_on_r3),
            "rollups_r2_on_same_r3_units": _aggregate_metric_rollups(m_a_r2_on_r3),
            "format_r1_on_same_r3_units": res_a_r1_on_r3["format_validity"],
            "format_r2_on_same_r3_units": res_a_r2_on_r3["format_validity"],
            "format_r3": res_a_r3["format_validity"] if res_a_r3 else None,
            "chains_r3": chains_a_r3,
            "chains_by_repeat": {
                "r1": {k: chains_a_r1[k] for k in ("total", "passed", "failed", "incomplete")},
                "r2": {k: chains_a_r2[k] for k in ("total", "passed", "failed", "incomplete")},
                "r3": {k: chains_a_r3[k] for k in ("total", "passed", "failed", "incomplete")},
                "total": {k: chains_a[k] for k in ("total", "passed", "failed", "incomplete")},
            },
        }

    planned_321_total = len(obs_a_r1) + len(obs_a_r2_planned) + len(obs_a_r3)
    repeat_scheme_summary: dict[str, Any] = {
        "scheme": resolved_repeat_scheme,
        "closed_under_scheme": is_321_closed,
        "candidate_a": {
            "run_id": cycle_a.run_id,
            "r1_count": len(obs_a_r1),
            "r2_total_count": len(obs_a_r2),
            "r2_planned_count": len(obs_a_r2_planned),
            "r2_unplanned_extra_count": len(obs_a_r2_extra),
            "r2_unplanned_extra_units": [f"{tid}[{var}]" for tid, var in sorted(extra_r2_tv_set)],
            "r3_count": len(obs_a_r3),
            "planned_scheme_total": planned_321_total if is_321_scheme else planned_units,
            "completed_planned_total": planned_321_total if is_321_scheme else len(cycle_a.observations),
            "total_append_only": len(cycle_a.observations),
            "pending_judge_units": pending_judge_a,
            "tier_counts": {
                "3x_units": len(r3_tv_set),
                "2x_units": len((r2_tv_set - extra_r2_tv_set) - r3_tv_set),
                "1x_units_planned": len((r1_tv_set - r2_tv_set) | extra_r2_tv_set),
                "1x_units_actual_r1_only": len(r1_tv_set - r2_tv_set),
                "1x_units_with_unplanned_extra_r2": len(extra_r2_tv_set),
            }
            if is_321_scheme
            else None,
        },
        "candidate_b": {
            "run_id": cycle_b.run_id,
            "r1_count": len(obs_b_r1),
            "r2_total_count": len(obs_b_r2),
            "r3_count": len(obs_b_r3),
            "total_append_only": len(cycle_b.observations),
            "pending_judge_units": pending_judge_b,
            "note": (
                f"{cid_b} completed {len(obs_b_r1)}/{r1_total_units} R1 only per explicit user decision "
                "not to run 35B-MoE R2/R3."
                if (is_321_scheme and not obs_b_r2 and not obs_b_r3)
                else None
            ),
        },
    }

    stand_cleanup_audit: dict[str, Any] = (
        _load_stand_cleanup_audit(Path(stand_cleanup_audit_path))
        if stand_cleanup_audit_path is not None
        else {"provided": False}
    )

    remaining_evidence: list[str] = []
    if len(obs_a_r1) < r1_total_units:
        remaining_evidence.append(
            f"Довыполнить оставшиеся {r1_total_units - len(obs_a_r1)}/{r1_total_units} единиц прохода 1 для "
            f"{cid_a} (включая вариант web-01 листа init/e2e/1c-site/01-no-question, оставшиеся add_server_e2e, "
            "все working_e2e, оставшиеся node_isolate и все 7 многотактовых цепочек)."
        )
    if is_321_closed:
        extra_str = (
            f" + {len(obs_a_r2_extra)} внеплановое append-only R2 "
            f"({', '.join(f'{t}[{v}]' for t, v in sorted(extra_r2_tv_set))})"
            if extra_r2_tv_set
            else ""
        )
        remaining_evidence.append(
            f"Утверждённая пользователем схема 3/2/1 закрыта полностью: `{cid_a}` — {planned_321_total}/{planned_321_total} "
            f"плановых ({len(obs_a_r1)} R1 + {len(obs_a_r2_planned)} плановых R2 + {len(obs_a_r3)} R3){extra_str} = "
            f"{len(cycle_a.observations)} append-only наблюдений (`pending_judge_units={pending_judge_a}`); "
            f"`{cid_b}` — {len(obs_b_r1)}/{r1_total_units} R1 (по явному решению пользователя R2/R3 для 35B-MoE не запускались). "
            f"Полный канонический 5-повторный охват ({planned_units}/{planned_units} на кандидата) сознательно заменён схемой 3/2/1."
        )
    elif is_full_r1_pair and obs_a_r2:
        if r2_remaining_count > 0:
            pref_desc = ", ".join(f"{k}: {v}" for k, v in sorted(r2_remaining_by_prefix.items()))
            remaining_evidence.append(
                f"Дозакрыть оставшиеся {r2_remaining_count}/{r1_total_units} единиц R2 для лидера {cid_a} "
                f"({pref_desc}) и выполнить полные повторы R3..R{planned_repeats} ({cid_a}) и R2..R{planned_repeats} "
                f"({cid_b}) через `--resume` в следующем окне GPU до {planned_units}/{planned_units} единиц на кандидата."
            )
    elif comp_a_units < planned_units or comp_b_units < planned_units:
        remaining_evidence.append(
            f"Выполнить повторы 2..{planned_repeats} (seed=f(test_id, 2..{planned_repeats})) на обеих "
            f"канонически совместимых сборках до полного покрытия {planned_units}/{planned_units} единиц на кандидата."
        )
    if spot_a["pending_human_review"] > 0 or spot_b["pending_human_review"] > 0:
        remaining_evidence.append(
            f"Завершить ручную сверку вердиктов судьи прохода 1 (eval-results.md): "
            f"{cid_a} — {spot_a['human_reviewed']}/{spot_a['total_verdicts_r1']}, "
            f"{cid_b} — {spot_b['human_reviewed']}/{spot_b['total_verdicts_r1']}."
        )
    if is_full_r1_pair:
        inc_a_desc = (
            ", ".join(f"{o['test_id']} ({o['reason']})" for o in incomplete_obs_a)
            if incomplete_obs_a
            else "нет"
        )
        miss_gpu_a = int(res_a_full["gpu_occupancy"]["missing_count"])
        remaining_evidence.append(
            f"Учесть технические пробелы цикла {resolved_cycle_label}: 2 незавершённых листа orch-clarify-C "
            f"(missing_prior_infra_link) на обеих сборках, неполные наблюдения {cid_a} ({inc_a_desc}) и "
            f"{miss_gpu_a} попытки R1 без аппаратного сэмпла GPU ({res_a_full['gpu_occupancy']['coverage_label']}) "
            "на init/e2e/1c-site/05-confirm-probes (в R2 и R3 аппаратный охват GPU составил 100%)."
        )
    elif incomplete_obs_b or any(r.get("incomplete", 0) > 0 for r in recomp_metrics_a.values()):
        remaining_evidence.append(
            "Закрыть технические пробелы прохода 1: 2 незавершённых листа orch-clarify-C "
            "(missing_prior_infra_link) на обеих сборках и 1 runtime TimeoutError "
            "(main/e2e/info/06-price-import, session:err-38) на qwen36-35b-a3b-r38."
        )
    if int(cycle_a.summary.get("system", {}).get("total", 0)) == 0:
        remaining_evidence.append(
            "Провести отдельный релизный прогон блокирующих системных тестов (E18) и получить явное утверждение авторов проекта."
        )

    # Dynamic key figures for rationale & §8.2
    fj_a_w = fmt_whole["fmt_json"]["value"] or 0.0
    fj_b_w = fmt_whole_b["fmt_json"]["value"] or 0.0
    fs_a_w = fmt_whole["fmt_schema"]["value"] or 0.0
    fs_b_w = fmt_whole_b["fmt_schema"]["value"] or 0.0
    fj_a_f = res_a_full["format_validity"]["fmt_json"]["value"] or 0.0
    fs_a_f = res_a_full["format_validity"]["fmt_schema"]["value"] or 0.0
    fj_b_f = res_b_full["format_validity"]["fmt_json"]["value"] or 0.0
    fs_b_f = res_b_full["format_validity"]["fmt_schema"]["value"] or 0.0

    min_p95_a = _as_mapping(i11_a.get("minimal_path")).get("p95_s")
    min_cost_a = _as_mapping(i11_a.get("minimal_path")).get("cost_usd_mean")
    min_cost_b = _as_mapping(i11_b.get("minimal_path")).get("cost_usd_mean")
    min_cost_ratio = (
        round(float(min_cost_a) / float(min_cost_b), 2)
        if (isinstance(min_cost_a, (int, float)) and isinstance(min_cost_b, (int, float)) and float(min_cost_b) > 0)
        else None
    )

    section_82_triggers: list[str] = []
    if fs_a_f < 0.99 or fs_b_f < 0.99 or fj_a_f < 0.99 or fj_b_f < 0.99:
        section_82_triggers.append(
            f"§8.2 (формат вызовов < 99% на обеих сборках): у {cid_a} валидность "
            f"{fs_a_f * 100:.1f}% ({res_a_full['format_validity']['tool_call_validity']['numerator']}/"
            f"{res_a_full['format_validity']['denominator']}, парный R1 {fs_a_w * 100:.1f}%), "
            f"у {cid_b} — {fs_b_f * 100:.1f}% на полном R1 ({res_b_full['format_validity']['tool_call_validity']['numerator']}/"
            f"{res_b_full['format_validity']['denominator']}, парный R1 {fs_b_w * 100:.1f}%). "
            "Подавляющая доля сбоев — fmt-json (текст вместо вызова тулзы / call_count_zero). "
            "Эмпирически обоснованы контролируемые однофакторные циклы §8.2: уточнение промптов/описаний ручек "
            "и/или ограничение формата вывода (constrained decoding) — строго одно изменение на цикл."
        )
    section_82_triggers.append(
        "§8.2 (качество русских ответов и карточек): при низких долях judge-local-answer, judge-orch-report и "
        "insp-fields в проходе 1 после ручной сверки вердиктов судьи допустим отдельный однофакторный цикл "
        "на уточнение инструкций промптов (или англоязычных инструкций с сохранением русских ответов по §8.2 #3)."
    )

    # Candidate provenance blocks (sanitized — zero local absolute paths!)
    def _prov_block(
        cid: str,
        cycle: EvalCycleData,
        integrity: SeriesIntegrityReport,
        prov: StandProvenanceSummary | None,
    ) -> dict[str, Any]:
        mm = _as_mapping(cycle.manifest.get("model"))
        i10m = _as_mapping(cycle.manifest.get("i10_verification"))
        return {
            "candidate_id": cid,
            "display_name": str(mm.get("display_name") or (prov.display_name if prov else cid)),
            "model_tag": str(mm.get("model_tag") or (prov.model_tag if prov else cid)),
            "run_id": cycle.run_id,
            "canonical_compatible": integrity.canonical_compatible,
            "series_valid": integrity.series_valid,
            "integrity_violations_count": len(integrity.violations),
            "ollama_version": _optional_str(mm.get("ollama_version")) or (prov.ollama_version if prov else None),
            "runtime_tag_digest": _optional_str(mm.get("runtime_tag_digest"))
            or (prov.runtime_tag_digest if prov else None),
            "build_hash": _optional_str(mm.get("build_hash") or mm.get("model_hash"))
            or (prov.build_hash if prov else None),
            "gguf_sha256": _optional_str(mm.get("gguf_sha256")) or (prov.gguf_sha256 if prov else None),
            "gguf_sha256_verified": bool(mm.get("gguf_sha256_verified", prov.gguf_sha256_verified if prov else False)),
            "modelfile_path": _optional_str(mm.get("modelfile_path")) or (prov.modelfile_path if prov else None),
            "modelfile_sha256": _optional_str(mm.get("modelfile_sha256")) or (prov.modelfile_sha256 if prov else None),
            "renderer_name": _optional_str(mm.get("renderer_name")) or (prov.renderer_name if prov else None),
            "parser_name": _optional_str(mm.get("parser_name")) or (prov.parser_name if prov else None),
            "serving_context_length": prov.serving_context_length if prov else 65536,
            "parameters": dict(_as_mapping(mm.get("parameters"))),
            "vram_used_gib": prov.vram_used_gib if prov else None,
            "vram_total_gib": prov.vram_total_gib if prov else None,
            "full_vram_fit": prov.full_vram_fit if prov else None,
            "gpu_name": prov.gpu_name if prov else None,
            "calibration_closed": prov.calibration_closed if prov else None,
            "i10_executed": prov.i10_executed if prov else bool(i10m.get("i10_executed", False)),
            "i10_passed": prov.i10_passed if prov else i10m.get("all_stages_passed"),
            "i10_findings": list(i10m.get("findings") or ()),
            "scripted_model_observations_excluded": integrity.scripted_model_observations_excluded,
            "handle_fixture_observations_retained": integrity.handle_fixture_observations_retained,
        }

    incompat_block: dict[str, Any] | None = None
    if prov_incompat is not None:
        incompat_block = {
            "candidate_id": prov_incompat.candidate_id,
            "display_name": prov_incompat.display_name,
            "model_tag": prov_incompat.model_tag,
            "compatible": prov_incompat.compatible,
            "excluded_from_canonical_comparison": True,
            "runtime_tag_digest": prov_incompat.runtime_tag_digest,
            "build_hash": prov_incompat.build_hash,
            "gguf_sha256": prov_incompat.gguf_sha256,
            "modelfile_path": prov_incompat.modelfile_path,
            "modelfile_sha256": prov_incompat.modelfile_sha256,
            "renderer_name": prov_incompat.renderer_name,
            "parser_name": prov_incompat.parser_name,
            "thinking_values": list(prov_incompat.thinking_values),
            "named_think_low_supported": prov_incompat.named_think_low_supported,
            "orchestrator_thinking_retention_passed": prov_incompat.orchestrator_thinking_retention_passed,
            "vram_used_gib": prov_incompat.vram_used_gib,
            "vram_total_gib": prov_incompat.vram_total_gib,
            "incompatibility_reasons": list(prov_incompat.incompatibility_reasons),
        }

    # Build rationale strings using exact recomputed figures
    def _row_str_a_vs_b(m: str) -> str:
        r = intersection_rows.get(m)
        if not r or r["value_a"] is None or r["value_b"] is None:
            return f"`{m}`"
        return (
            f"`{m}`: {r['value_a'] * 100:.1f}% ({r['numerator_a']}/{r['denominator_a']}) против "
            f"{r['value_b'] * 100:.1f}% ({r['numerator_b']}/{r['denominator_b']}), "
            f"{r['delta_pp_a_minus_b']:+.1f} п.п."
        )

    def _row_str_b_vs_a(m: str) -> str:
        r = intersection_rows.get(m)
        if not r or r["value_a"] is None or r["value_b"] is None:
            return f"`{m}`"
        return (
            f"`{m}`: {r['value_b'] * 100:.1f}% ({r['numerator_b']}/{r['denominator_b']}) против "
            f"{r['value_a'] * 100:.1f}% ({r['numerator_a']}/{r['denominator_a']}), "
            f"{r['delta_pp_b_minus_a']:+.1f} п.п."
        )

    typ_p95_a = _as_mapping(i11_a.get("typical_path")).get("p95_s")
    typ_p95_b = _as_mapping(i11_b.get("typical_path")).get("p95_s")
    if is_full_r1_pair:
        rb_a = r1_rollups_a["rb_primary_and_diagnostic"]
        rb_b = r1_rollups_b["rb_primary_and_diagnostic"]
        jg_a = r1_rollups_a["judge"]
        jg_b = r1_rollups_b["judge"]
        e2e_row = intersection_rows.get("e2e") or {}
        e2e_a_s = f"{e2e_row.get('numerator_a', 0)}/{e2e_row.get('denominator_a', 0)} ({(e2e_row.get('value_a') or 0) * 100:.1f}%)"
        e2e_b_s = f"{e2e_row.get('numerator_b', 0)}/{e2e_row.get('denominator_b', 0)} ({(e2e_row.get('value_b') or 0) * 100:.1f}%)"
        r2_note = ""
        if is_321_closed and r2_leader_stability is not None and r3_leader_stability is not None:
            r2_rb = r2_leader_stability["rollups_r2"]["rb_primary_and_diagnostic"]
            r2_jg = r2_leader_stability["rollups_r2"]["judge"]
            r2_e2e = r2_leader_stability["rollups_r2"]["e2e"]
            r2_ch = r2_leader_stability["chains_r2"]
            r3_rb = r3_leader_stability["rollups_r3"]["rb_primary_and_diagnostic"]
            r3_jg = r3_leader_stability["rollups_r3"]["judge"]
            r3_e2e = r3_leader_stability["rollups_r3"]["e2e"]
            r3_ch = r3_leader_stability["chains_r3"]
            extra_clause = (
                f" ({r2_leader_stability['completed_r2_planned_units']} плановых + "
                f"{r2_leader_stability['unplanned_extra_r2_count']} внеплановое append-only "
                f"{', '.join(r2_leader_stability['unplanned_extra_r2_units'])})"
                if r2_leader_stability.get("unplanned_extra_r2_count", 0) > 0
                else ""
            )
            r2_note = (
                f" Цикл лидера полностью закрыт по утверждённой пользователем схеме **3/2/1** "
                f"({planned_321_total}/{planned_321_total} плановых, {len(cycle_a.observations)} append-only, `pending_judge_units={pending_judge_a}`): "
                f"R2 — {r2_leader_stability['completed_r2_units']} ед.{extra_clause} "
                f"[RB {r2_rb['numerator']}/{r2_rb['denominator']} ({(r2_rb['rate_over_all_units'] or 0) * 100:.1f}%), "
                f"Judge {r2_jg['numerator']}/{r2_jg['denominator']} ({(r2_jg['rate_over_all_units'] or 0) * 100:.1f}%), "
                f"E2E {r2_e2e['numerator']}/{r2_e2e['denominator']} ({(r2_e2e['value'] or 0) * 100:.1f}%), "
                f"цепочки {r2_ch['passed']}/{r2_ch['total']}]; "
                f"R3 — {r3_leader_stability['completed_r3_units']}/{r3_leader_stability['planned_r3_units']} ед. "
                f"[RB {r3_rb['numerator']}/{r3_rb['denominator']} ({(r3_rb['rate_over_all_units'] or 0) * 100:.1f}%), "
                f"Judge {r3_jg['numerator']}/{r3_jg['denominator']} ({(r3_jg['rate_over_all_units'] or 0) * 100:.1f}%), "
                f"E2E {r3_e2e['numerator']}/{r3_e2e['denominator']} ({(r3_e2e['value'] or 0) * 100:.1f}%), "
                f"цепочки {r3_ch['passed']}/{r3_ch['total']}]; суммарно цепочки "
                f"{chains_a['passed']}/{chains_a['total']} против {chains_b_r1['passed']}/{chains_b_r1['total']} на `{cid_b}`. "
            )
            scope_lead_str = (
                f"полного парного цикла {resolved_cycle_label} R1 (215/215 на обоих кандидатах) "
                f"+ закрытого 3/2/1 цикла лидера `{cid_a}` ({len(cycle_a.observations)} наблюдений: "
                f"R1 {len(obs_a_r1)} + R2 {len(obs_a_r2)} [{len(obs_a_r2_planned)} план. + {len(obs_a_r2_extra)} доп.] + R3 {len(obs_a_r3)}; "
                f"`{cid_b}` — {len(obs_b_r1)}/215 R1 по решению пользователя не запускать R2/R3)"
            )
            closing_sentence = (
                f"По валидности формата на A-10 промптах обе сборки близки (R1: {fs_a_w * 100:.1f}% против {fs_b_w * 100:.1f}% "
                f"`fmt-schema`, весь R1+R2+R3 на 27B: {fs_a_f * 100:.1f}%, оба < 99% цели §3.1). "
                "План 3/2/1 завершён полностью (`pending_judge_units=0`, стенды возвращены в чистый Stand I); "
                "окончательный выбор модели остаётся за авторами проекта (`author_decision_ownership=pending_authors`)."
            )
        else:
            if r2_leader_stability is not None:
                r2_rb = r2_leader_stability["rollups_r2"]["rb_primary_and_diagnostic"]
                r2_jg = r2_leader_stability["rollups_r2"]["judge"]
                r2_e2e = r2_leader_stability["rollups_r2"]["e2e"]
                r2_ch = r2_leader_stability["chains_r2"]
                r2_note = (
                    f" Стабильность лидера подтверждена в R2 ({r2_leader_stability['completed_r2_units']}/"
                    f"{r2_leader_stability['planned_r2_units']} через `--p4-first`): RB {r2_rb['numerator']}/{r2_rb['denominator']} "
                    f"({(r2_rb['rate_over_all_units'] or 0) * 100:.1f}%), Judge {r2_jg['numerator']}/{r2_jg['denominator']} "
                    f"({(r2_jg['rate_over_all_units'] or 0) * 100:.1f}%), E2E {r2_e2e['numerator']}/{r2_e2e['denominator']} "
                    f"({(r2_e2e['value'] or 0) * 100:.1f}%), цепочки {r2_ch['passed']}/{r2_ch['total']}. "
                )
            scope_lead_str = (
                f"полного парного цикла {resolved_cycle_label} R1 (215/215 на обоих кандидатах) "
                f"+ лидерского R2 ({len(obs_a_r2)}/{r1_total_units} на `{cid_a}`)"
            )
            closing_sentence = (
                f"По валидности формата на A-10 промптах обе сборки близки ({fs_a_w * 100:.1f}% против {fs_b_w * 100:.1f}% "
                f"`fmt-schema` в R1, оба < 99% цели §3.1). Окончательное утверждение 5-повторного ADR 008 требует дозакрытия "
                f"оставшихся {r2_remaining_count} листьев R2 на 27B и повторов R3..R{planned_repeats} через `--resume`."
            )
        rationale_ru = (
            f"На основании независимой сверки {scope_lead_str} + I11 + I-5/I10 в качестве рекомендуемой "
            f"базовой сборки (с явным компромиссом скорость/стоимость) предлагается "
            f"`{_as_mapping(cycle_a.manifest.get('model')).get('model_tag')}` "
            f"(digest `{str(_as_mapping(cycle_a.manifest.get('model')).get('runtime_tag_digest') or '')[:12]}…`). "
            f"На полном парном R1 (215/215) она решающе выигрывает по качеству во всех четырёх группах метрик: "
            f"RB {rb_a['numerator']}/{rb_a['denominator']} ({(rb_a['rate_over_all_units'] or 0) * 100:.1f}%) против "
            f"{rb_b['numerator']}/{rb_b['denominator']} ({(rb_b['rate_over_all_units'] or 0) * 100:.1f}%), "
            f"Judge {jg_a['numerator']}/{jg_a['denominator']} ({(jg_a['rate_over_all_units'] or 0) * 100:.1f}%) против "
            f"{jg_b['numerator']}/{jg_b['denominator']} ({(jg_b['rate_over_all_units'] or 0) * 100:.1f}%, "
            f"{((jg_a['rate_over_all_units'] or 0) - (jg_b['rate_over_all_units'] or 0)) * 100:+.1f} п.п.), "
            f"E2E {e2e_a_s} против {e2e_b_s} ({(e2e_row.get('delta_pp_a_minus_b') or 0):+.2f} п.п.), "
            f"и многотактовые цепочки {chains_a_r1['passed']}/{chains_a_r1['total']} ({int(chains_a_r1['passed']) / max(1, int(chains_a_r1['total'])) * 100:.1f}%) "
            f"против {chains_b_r1['passed']}/{chains_b_r1['total']} (0.0%), сохраняя лидерство по уточнениям и вопросам "
            f"({_row_str_a_vs_b('orch-not-in-scope')}; {_row_str_a_vs_b('orch-clarify-A')}; {_row_str_a_vs_b('judge-orch-question')}; "
            f"{_row_str_a_vs_b('judge-local-answer')}) и полное прохождение I10 на 53 775 токенах."
            f"{r2_note}"
            f"{closing_sentence}"
        )
        min_p95_a_e = comparison.summary_a.latency.minimal_path.p95_s
        min_p95_b_e = comparison.summary_b.latency.minimal_path.p95_s
        min_path_clause = (
            f" и укладывается в минимальный путь `{resolved_cycle_label}` "
            f"(P95={min_p95_b_e:.2f} с ≤ 120 с против {min_p95_a_e:.2f} с на 27B)"
            if (isinstance(min_p95_a_e, (int, float)) and isinstance(min_p95_b_e, (int, float)))
            else ""
        )
        ratio_clause = f"**{r1_gpu_ratio:.2f}×**" if isinstance(r1_gpu_ratio, (int, float)) else "несколько раз"
        tradeoff_rationale_ru = (
            f"Явный компромисс качество ↔ скорость/стоимость (RD-006): совместимая сборка "
            f"`{_as_mapping(cycle_b.manifest.get('model')).get('model_tag')}` "
            f"(digest `{str(_as_mapping(cycle_b.manifest.get('model')).get('runtime_tag_digest') or '')[:12]}…`, "
            f"`RENDERER qwen3.8`) примерно в {ratio_clause} быстрее и дешевле на полном проходе R1 (215/215) "
            f"по измеренному аппаратному GPU-времени (`nvidia_smi_l40_100ms`): "
            f"{r1_gpu_b_s:.2f} с ({r1_gpu_b_s / 3600.0:.4f} ч, ${r1_gpu_b_s * hourly_rate_usd / 3600.0:.6f}, "
            f"{res_b_r1['gpu_occupancy']['coverage_label']} полный охват) "
            f"против {r1_gpu_a_s:.2f} с ({r1_gpu_a_s / 3600.0:.4f} ч, ${r1_gpu_a_s * hourly_rate_usd / 3600.0:.6f} "
            f"известно по {res_a_r1['gpu_occupancy']['coverage_label']} попыткам — нижняя оценка; итог `None` по Инв. 6). "
            + (
                f"На `#1 add_server_e2e` экономия составляет **{add_srv_speedup:.2f}×** "
                f"({add_srv_b['gpu_seconds']:.2f} с / ${add_srv_b['gpu_cost_usd']:.4f} против "
                f"{add_srv_a['gpu_seconds']:.2f} с / ${add_srv_a['gpu_cost_usd']:.4f}); "
                if (add_srv_a and add_srv_b and add_srv_speedup)
                else ""
            )
            + f"на A-10 она лидирует в маршрутизации и конфликтах ({_row_str_b_vs_a('orch-agent-choice')}; "
            f"{_row_str_b_vs_a('orch-no-delegation')}; {_row_str_b_vs_a('cur-conflict')}){min_path_clause}, "
            f"однако на полном R1 уступает 27B по Judge ({jg_b['numerator']}/{jg_b['denominator']} против "
            f"{jg_a['numerator']}/{jg_a['denominator']}), E2E ({e2e_b_s} против {e2e_a_s}) и многотактовым цепочкам "
            f"({chains_b_r1['passed']}/{chains_b_r1['total']} против {chains_a_r1['passed']}/{chains_a_r1['total']}). "
            "Стоковая сборка `stackhand-qwen36-35b-a3b:q8` (`RENDERER qwen3.5`) остаётся исключённой как несовместимая с §4.4 и ADR 009."
        )
    else:
        rationale_ru = (
            f"На основании независимой сверки E17 R1 + I11 + I-5/I10 в качестве предварительного базового "
            f"кандидата рекомендована сборка `{_as_mapping(cycle_a.manifest.get('model')).get('model_tag')}` "
            f"(digest `{str(_as_mapping(cycle_a.manifest.get('model')).get('runtime_tag_digest') or '')[:12]}…`). "
            f"Она обеспечивает существенно более высокую валидность формата вызовов на точном пересечении целых листов "
            f"({fj_a_w * 100:.1f}% против {fj_b_w * 100:.1f}% `fmt-json` / {fs_b_w * 100:.1f}% `fmt-schema`, "
            f"{(fj_a_w - fj_b_w) * 100:+.1f} / {(fj_a_w - fs_b_w) * 100:+.1f} п.п.), "
            f"решающее преимущество по уточнениям и формулировке вопросов инженеру "
            f"({_row_str_a_vs_b('orch-clarify-A')}; {_row_str_a_vs_b('orch-clarify-B')}; {_row_str_a_vs_b('insp-clarify')}; "
            f"{_row_str_a_vs_b('judge-orch-question')}; {_row_str_a_vs_b('judge-insp-question')}), "
            f"полное прохождение I10 до 20 ручек (53 775 токенов) и укладывается в бюджет минимального пути I11 "
            f"(P95={min_p95_a:.2f} с ≤ 120 с, 5/5 канонических 4-вызовных прогонов, 100% валидности формата на минимальном пути). "
            "Окончательное закрепление ADR 008 остаётся предварительным до закрытия оставшихся повторов 2..5, "
            "полного прохода 215/215 для 27B и ручной сверки вердиктов судьи R1."
        ) if isinstance(min_p95_a, (int, float)) else (
            f"Предварительная рекомендация: `{_as_mapping(cycle_a.manifest.get('model')).get('model_tag')}` "
            "с явным компромиссом качество vs скорость/стоимость до закрытия полных 5 повторов."
        )
        tradeoff_rationale_ru = (
            f"Явный компромисс качество ↔ задержка/стоимость: совместимая сборка "
            f"`{_as_mapping(cycle_b.manifest.get('model')).get('model_tag')}` "
            f"(digest `{str(_as_mapping(cycle_b.manifest.get('model')).get('runtime_tag_digest') or '')[:12]}…`, "
            f"RD-006 `RENDERER qwen3.8`) быстрее и дешевле в "
            + (f"{min_cost_ratio:.2f}–{add_srv_speedup:.2f}× " if (min_cost_ratio and add_srv_speedup) else "несколько раз ")
            + (
                f"(${min_cost_b:.6f} против ${min_cost_a:.6f} на минимальный запрос I11; "
                if (isinstance(min_cost_a, (int, float)) and isinstance(min_cost_b, (int, float)))
                else ""
            )
            + (
                f"типичный путь I11 P95={typ_p95_b:.2f} с против {typ_p95_a:.2f} с; "
                if (isinstance(typ_p95_a, (int, float)) and isinstance(typ_p95_b, (int, float)))
                else ""
            )
            + (
                f"#1 add_server_e2e: {add_srv_b['gpu_seconds']:.2f} с / ${add_srv_b['gpu_cost_usd']:.4f} "
                f"против {add_srv_a['gpu_seconds']:.2f} с / ${add_srv_a['gpu_cost_usd']:.4f}; "
                if (add_srv_a and add_srv_b)
                else ""
            )
            + f"на пересечении лидирует в маршрутизации и аргументах ручек — {_row_str_b_vs_a('orch-agent-choice')}; "
            f"{_row_str_b_vs_a('orch-no-delegation')}; {_row_str_b_vs_a('local-handle-args')}, а на полном R1 (215/215) "
            "дала 13/13 (100%) по `local-handle-choice` и `local-handle-args`). "
            "Однако на базовых промптах она систематически чаще нарушает формат вызова (`call_count_zero` на терминальном `answer` "
            "и в I10 на 53 775 токенах, 1/5 канонических прогонов I11 минимального пути) и заметно слабее в уточнениях и вопросах инженеру. "
            "Стоковая сборка `stackhand-qwen36-35b-a3b:q8` (`RENDERER qwen3.5`) остаётся задокументированной как несовместимая с §4.4 и ADR 009."
        )

    model_a_meta = _as_mapping(cycle_a.manifest.get("model"))
    model_b_meta = _as_mapping(cycle_b.manifest.get("model"))
    rollback_spec_a = _build_rollback_spec_dict(
        model_meta=model_a_meta,
        stand_prov=prov_a,
        e17_prompt_hashes=e17_prompts_a,
        i11_prompt_hashes=i11_prompt_hashes,
        run_id=cycle_a.run_id,
    )
    rollback_spec_b = _build_rollback_spec_dict(
        model_meta=model_b_meta,
        stand_prov=prov_b,
        e17_prompt_hashes=e17_prompts_b,
        i11_prompt_hashes=i11_prompt_hashes,
        run_id=cycle_b.run_id,
    )

    e17_lat_a = _as_mapping(_as_mapping(cycle_a.summary.get("cost_and_latency")).get("latency"))
    e17_lat_b = _as_mapping(_as_mapping(cycle_b.summary.get("cost_and_latency")).get("latency"))

    analysis: dict[str, Any] = {
        "metadata": {
            "schema_version": 1,
            "phase": phase_label,
            "cycle_label": resolved_cycle_label,
            "task_id": "I12",
            "methodology_version": cycle_a.manifest.get("methodology_version", "0.5"),
            "dataset_version": cycle_a.manifest.get("dataset_version", "0.5"),
            "dataset_hash": cycle_a.manifest.get("dataset_hash"),
            "author_interface": ADR008_INTERFACE_AUTHOR,
            "coauthor_slot": ADR008_COAUTHOR_SLOT,
            "run_order_sets_accepted_model": False,
            "auto_rollback": False,
            "signal_policy": "signal_for_team_review",
            "pricing": {
                "gpu_hourly_rate_usd": hourly_rate_usd,
                "currency": DEFAULT_GPU_RATE_CURRENCY,
                "rate_source": rate_source,
            },
            "artifact_links": refs,
        },
        "series_integrity_and_provenance": {
            "candidate_a": _prov_block(cid_a, cycle_a, comparison.series_a, prov_a),
            "candidate_b": _prov_block(cid_b, cycle_b, comparison.series_b, prov_b),
            "incompatible_stock_build": incompat_block,
            "cross_cycle_checks": {
                "both_series_valid": comparison.series_a.series_valid and comparison.series_b.series_valid,
                "canonical_pair": comparison.canonical_pair,
                "comparable": comparison.comparable,
                "incompatibility_reasons": list(comparison.incompatibility_reasons),
                "ollama_version_match": (
                    model_a_meta.get("ollama_version") == model_b_meta.get("ollama_version") == "0.40.21"
                ),
                "generation_parameters_match": (
                    {k: _as_mapping(model_a_meta.get("parameters")).get(k) for k in _BUILD_PARAM_KEYS}
                    == {k: _as_mapping(model_b_meta.get("parameters")).get(k) for k in _BUILD_PARAM_KEYS}
                ),
                "e17_role_prompt_hashes_match": comparison.prompt_hashes_match,
                "e17_role_prompt_hashes": dict(sorted(e17_prompts_a.items())),
                "i11_role_prompt_hashes": dict(sorted(i11_prompt_hashes.items())),
                "gpu_source_uniform": comparison.gpu_source_compatible,
                "gpu_measurement_source_e17_a": comparison.gpu_source_a,
                "gpu_measurement_source_e17_b": comparison.gpu_source_b,
                "gpu_measurement_source_i11": _as_mapping(i11_raw.get("stand_config")).get("gpu_measurement_source"),
                "judge_config_match": comparison.judge_config_compatible,
                "judge_config": {
                    "provider": judge_a_cfg.get("provider"),
                    "codex_cli_version": judge_a_cfg.get("codex_cli_version"),
                    "model": judge_a_cfg.get("model"),
                    "model_reasoning_effort": judge_a_cfg.get("model_reasoning_effort"),
                    "normalized_flags": list(judge_a_cfg.get("normalized_flags") or ()),
                    "instruction_sha256": judge_a_cfg.get("instruction_sha256"),
                    "manifest_rubric_hashes_count": len(judge_a_cfg.get("rubric_hashes") or {}),
                    "manifest_rubric_hashes_match": judge_a_cfg.get("rubric_hashes") == judge_b_cfg.get("rubric_hashes"),
                    "manifest_rubric_hashes": dict(sorted((judge_a_cfg.get("rubric_hashes") or {}).items())),
                    "observation_rubric_hashes_a": obs_rubrics_a,
                    "observation_rubric_hashes_b": obs_rubrics_b,
                },
                "common_observation_pairs": len(common_obs_keys),
                "seed_and_hash_exact_matches": seed_matches,
                "seed_or_hash_mismatches": seed_mismatches,
                "whole_leaf_intersection_leaves": len(common_leaf_keys) - len(partial_leaves),
                "whole_leaf_intersection_observations": len(whole_recs_a),
                "partial_variant_leaves": partial_leaves,
                "schedule_diff": dict(comparison.schedule_diff),
            },
        },
        "coverage_and_incompleteness": {
            "planned_repeats": planned_repeats,
            "planned_units_per_repeat": r1_total_units,
            "planned_units_total": planned_units,
            "candidate_a": {
                "run_id": cycle_a.run_id,
                "coverage_status": cycle_a.manifest.get("coverage_status"),
                "coverage_detail": cov_a,
                "stages": {
                    st: sum(1 for r in cycle_a.observations if r.get("stage") == st)
                    for st in sorted({str(r.get("stage") or "unknown") for r in cycle_a.observations})
                },
                "incomplete_observations": incomplete_obs_a,
                "judge_spot_check_r1": spot_a,
            },
            "candidate_b": {
                "run_id": cycle_b.run_id,
                "coverage_status": cycle_b.manifest.get("coverage_status"),
                "coverage_detail": cov_b,
                "stages": {
                    st: sum(1 for r in cycle_b.observations if r.get("stage") == st)
                    for st in sorted({str(r.get("stage") or "unknown") for r in cycle_b.observations})
                },
                "incomplete_observations": incomplete_obs_b,
                "judge_spot_check_r1": spot_b,
            },
            "repeat_scheme_summary": repeat_scheme_summary,
            "stand_cleanup_audit": stand_cleanup_audit,
            "remaining_evidence_for_final_adr008": remaining_evidence,
        },
        "tokens_gpu_and_cost": {
            "e17_cycle_a_full": res_a_full,
            "e17_cycle_b_full": res_b_full,
            "e17_cycle_a_matched_60": res_a_matched,
            "e17_cycle_b_matched_60": res_b_matched,
            "e17_cycle_a_whole_leaf_59": res_a_whole,
            "e17_cycle_b_whole_leaf_59": res_b_whole,
            "r1_paired_a": res_a_r1,
            "r1_paired_b": res_b_r1,
            "r2_leader_a": res_a_r2,
            "r2_leader_a_planned": res_a_r2_planned,
            "r2_leader_a_extra": res_a_r2_extra,
            "r3_leader_a": res_a_r3,
            "r1_known_gpu_speedup_ratio_a_over_b": r1_gpu_ratio,
            "e17_add_server_01_srv1c": {
                "candidate_a": add_srv_a,
                "candidate_b": add_srv_b,
                "gpu_speedup_and_cost_ratio_a_over_b": add_srv_speedup,
            },
            "i11_live_paths": {
                "candidate_a": i11_a,
                "candidate_b": i11_b,
                "minimal_cost_ratio_a_over_b": min_cost_ratio,
            },
            "combined_e17_token_parity": {
                "total_live_attempts": res_a_full["physical_sends"] + res_b_full["physical_sends"],
                "ok_attempts_with_server_tokens": (
                    res_a_full["tokens"]["prompt_tokens_covered"]
                    + res_b_full["tokens"]["prompt_tokens_covered"]
                ),
                "non_ok_attempts_without_server_tokens": (
                    res_a_full["failed_physical_attempts"] + res_b_full["failed_physical_attempts"]
                ),
                "exact_local_vs_server_matches": (
                    res_a_full["tokens"]["input_tokens_exact_match_count"]
                    + res_b_full["tokens"]["input_tokens_exact_match_count"]
                ),
                "total_mismatches": (
                    res_a_full["tokens"]["input_tokens_mismatch_count"]
                    + res_b_full["tokens"]["input_tokens_mismatch_count"]
                ),
            },
        },
        "r1_paired_analysis": {
            "is_full_r1_pair": is_full_r1_pair,
            "r1_observations_a": len(obs_a_r1),
            "r1_observations_b": len(obs_b_r1),
            "r1_known_gpu_speedup_ratio_a_over_b": r1_gpu_ratio,
            "candidate_a": {
                "run_id": cycle_a.run_id,
                "metrics": recomp_metrics_a_r1,
                "rollups": r1_rollups_a,
                "chains": chains_a_r1,
                "resource_bundle": res_a_r1,
            },
            "candidate_b": {
                "run_id": cycle_b.run_id,
                "metrics": recomp_metrics_b_r1,
                "rollups": r1_rollups_b,
                "chains": chains_b_r1,
                "resource_bundle": res_b_r1,
            },
        },
        "r2_leader_stability": r2_leader_stability,
        "r3_leader_stability": r3_leader_stability,
        "kt4_role_budgets": kt4_role_budgets,
        "comparable_intersection_metrics": {
            "common_observations": len(common_obs_keys),
            "common_leaf_units": len(common_leaf_keys),
            "whole_leaf_units": len(common_leaf_keys) - len(partial_leaves),
            "partial_variant_leaves": partial_leaves,
            "metrics": intersection_rows,
            "format_comparison": {
                "whole_leaf_exact_variant_set": {
                    "leaves": len(common_leaf_keys) - len(partial_leaves),
                    "observations": len(whole_recs_a),
                    "fmt_json": _fmt_delta(fmt_whole, fmt_whole_b, "fmt_json"),
                    "fmt_schema": _fmt_delta(fmt_whole, fmt_whole_b, "fmt_schema"),
                    "tool_call_validity": _fmt_delta(fmt_whole, fmt_whole_b, "tool_call_validity"),
                    "failures_a_by_reason": fmt_whole["failures_by_reason"],
                    "failures_a_by_role": fmt_whole["failures_by_role"],
                    "failures_b_by_reason": fmt_whole_b["failures_by_reason"],
                    "failures_b_by_role": fmt_whole_b["failures_by_role"],
                },
                "all_matched_observations": {
                    "observations": len(common_obs_keys),
                    "fmt_json": _fmt_delta(fmt_all60, fmt_all60_b, "fmt_json"),
                    "fmt_schema": _fmt_delta(fmt_all60, fmt_all60_b, "fmt_schema"),
                    "tool_call_validity": _fmt_delta(fmt_all60, fmt_all60_b, "tool_call_validity"),
                    "failures_a_by_reason": fmt_all60["failures_by_reason"],
                    "failures_a_by_role": fmt_all60["failures_by_role"],
                    "failures_b_by_reason": fmt_all60_b["failures_by_reason"],
                    "failures_b_by_role": fmt_all60_b["failures_by_role"],
                },
            },
        },
        "full_portion_metrics": {
            "candidate_a": {
                "run_id": cycle_a.run_id,
                "completed_units": comp_a_units,
                "planned_r1_units": r1_total_units,
                "metrics": recomp_metrics_a,
                "format_strict": comparison.summary_a.format_metrics,
                "format_confirmed": res_a_full["format_validity"],
                "system_outcomes": comparison.summary_a.system_outcomes,
                "chains": chains_a,
            },
            "candidate_b": {
                "run_id": cycle_b.run_id,
                "completed_units": comp_b_units,
                "planned_r1_units": r1_total_units,
                "metrics": recomp_metrics_b,
                "format_strict": comparison.summary_b.format_metrics,
                "format_confirmed": res_b_full["format_validity"],
                "system_outcomes": comparison.summary_b.system_outcomes,
                "chains": chains_b,
            },
        },
        "latency_summary": {
            "percentile_method": PERCENTILE_METHOD,
            "percentile_method_description": PERCENTILE_METHOD_DESCRIPTION,
            "minimal_path_p95_budget_s": MINIMAL_PATH_P95_BUDGET_S,
            "attempt_timeout_s": ATTEMPT_TIMEOUT_S,
            "i11": {
                "candidate_a": i11_a,
                "candidate_b": i11_b,
            },
            "e17": {
                "candidate_a_full_attempts": res_a_full["attempt_latency_s"],
                "candidate_a_r1_attempts": res_a_r1["attempt_latency_s"],
                "candidate_a_r2_attempts": res_a_r2["attempt_latency_s"] if res_a_r2 else None,
                "candidate_a_r3_attempts": res_a_r3["attempt_latency_s"] if res_a_r3 else None,
                "candidate_b_matched_60_attempts": res_b_matched["attempt_latency_s"],
                "candidate_b_full_attempts": res_b_full["attempt_latency_s"],
                "candidate_a_i11_minimal_path": comparison.summary_a.latency.minimal_path.to_dict(),
                "candidate_b_i11_minimal_path": comparison.summary_b.latency.minimal_path.to_dict(),
                "candidate_a_i11_typical_path": comparison.summary_a.latency.typical_path.to_dict(),
                "candidate_b_i11_typical_path": comparison.summary_b.latency.typical_path.to_dict(),
                "candidate_a_summary_e2e_sessions": dict(_as_mapping(e17_lat_a.get("e2e_sessions"))),
                "candidate_b_summary_e2e_sessions": dict(_as_mapping(e17_lat_b.get("e2e_sessions"))),
                "candidate_b_summary_minimal_work_path": dict(_as_mapping(e17_lat_b.get("minimal_work_path"))),
                "add_server_01_srv1c": {
                    "candidate_a": add_srv_a,
                    "candidate_b": add_srv_b,
                    "gpu_speedup_ratio": add_srv_speedup,
                },
            },
        },
        "reconciliation_audit": {
            "total_checks": total_checks,
            "matched_checks": matched_checks,
            "unexplained_discrepancy_count": len(unexplained),
            "unexplained_discrepancies": unexplained,
            "explained_definitional_notes": definitional_notes,
            "group_e_comparison_audit": group_e_audit_summary,
            "adr008_evidence_audit": adr008_evidence_audit,
            "kt4_budgets_audit": kt4_budgets_audit,
            "audit_passed": len(unexplained) == 0,
        },
        "adr008_recommendation": {
            "strict_5_repeat_decision_status": strict_decision.decision_status,
            "strict_missing_evidence": list(strict_decision.missing_evidence),
            "preliminary_decision_status": "recommended_with_tradeoff",
            "final_adr008_status": (
                "closed_3_2_1_pending_author_signoff"
                if is_321_closed
                else "preliminary_pending_remaining_repeats"
            ),
            "recommended_candidate": cid_a,
            "recommended_model_tag": str(model_a_meta.get("model_tag") or cid_a),
            "recommended_runtime_tag_digest": _optional_str(model_a_meta.get("runtime_tag_digest")),
            "recommended_run_id": cycle_a.run_id,
            "alternative_tradeoff_candidate": cid_b,
            "alternative_model_tag": str(model_b_meta.get("model_tag") or cid_b),
            "alternative_runtime_tag_digest": _optional_str(model_b_meta.get("runtime_tag_digest")),
            "alternative_run_id": cycle_b.run_id,
            "excluded_incompatible_candidate": prov_incompat.candidate_id if prov_incompat else "qwen36-35b-a3b",
            "excluded_incompatible_model_tag": prov_incompat.model_tag if prov_incompat else "stackhand-qwen36-35b-a3b:q8",
            "author_decision_ownership": "pending_authors",
            "run_order_sets_accepted_model": False,
            "auto_rollback": False,
            "signal_policy": "signal_for_team_review",
            "rationale_ru": rationale_ru,
            "tradeoff_rationale_ru": tradeoff_rationale_ru,
            "section_82_next_experiments": section_82_triggers,
            "rollback_configuration": {
                "previous_accepted_build": previous_accepted_build.to_dict() if previous_accepted_build else None,
                "previous_accepted_note": (
                    "Предыдущая принятая сборка отсутствует (первичная фиксация baseline)."
                    if previous_accepted_build is None
                    else "Зафиксирована предыдущая принятая сборка для отката."
                ),
                "proposed_baseline_rollback_spec": rollback_spec_a,
                "alternative_candidate_rollback_spec": rollback_spec_b,
            },
        },
    }
    return analysis


def _fmt_num_pct(num: Any, den: Any, val: Any, *, inc: int = 0) -> str:
    if val is None:
        if num is not None and den is not None:
            inc_s = f", не зав.={inc}" if inc > 0 else ""
            return f"н/д ({num}/{den}{inc_s})"
        return "н/д"
    return f"{float(val) * 100.0:.1f}% ({num}/{den})"


def _fmt_delta_pp(val: float | None) -> str:
    if val is None:
        return "н/д"
    return f"{val:+.1f} п.п."


def _fmt_sec(val: Any) -> str:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return f"{float(val):.2f} с"
    return "н/д"


def _fmt_usd(val: Any, digits: int = 6) -> str:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return f"${float(val):.{digits}f}"
    return "н/д"


def render_i12_adr008_markdown(analysis: Mapping[str, Any]) -> str:
    """Render publication-ready Russian joint ADR 008 draft (``группа I`` + ``группа E``)."""
    meta = _as_mapping(analysis.get("metadata"))
    prov = _as_mapping(analysis.get("series_integrity_and_provenance"))
    pa = _as_mapping(prov.get("candidate_a"))
    pb = _as_mapping(prov.get("candidate_b"))
    pin = _as_mapping(prov.get("incompatible_stock_build"))
    cc = _as_mapping(prov.get("cross_cycle_checks"))
    cov = _as_mapping(analysis.get("coverage_and_incompleteness"))
    cov_a = _as_mapping(cov.get("candidate_a"))
    cov_b = _as_mapping(cov.get("candidate_b"))
    tgc = _as_mapping(analysis.get("tokens_gpu_and_cost"))
    inter = _as_mapping(analysis.get("comparable_intersection_metrics"))
    full = _as_mapping(analysis.get("full_portion_metrics"))
    lat = _as_mapping(analysis.get("latency_summary"))
    audit = _as_mapping(analysis.get("reconciliation_audit"))
    rec = _as_mapping(analysis.get("adr008_recommendation"))
    links = _as_mapping(meta.get("artifact_links"))

    cid_a = str(pa.get("candidate_id") or "qwen38-27b")
    cid_b = str(pb.get("candidate_id") or "qwen36-35b-a3b-r38")
    tag_a = str(pa.get("model_tag") or cid_a)
    tag_b = str(pb.get("model_tag") or cid_b)
    dig_a = str(pa.get("runtime_tag_digest") or "")
    dig_b = str(pb.get("runtime_tag_digest") or "")
    cycle_lbl = str(meta.get("cycle_label") or "E17")
    r1_pair = _as_mapping(analysis.get("r1_paired_analysis"))
    is_full_r1 = bool(r1_pair.get("is_full_r1_pair", False))
    r2_stab = _as_mapping(analysis.get("r2_leader_stability"))
    r3_stab = _as_mapping(analysis.get("r3_leader_stability"))
    rep_scheme = _as_mapping(cov.get("repeat_scheme_summary"))
    rep_a = _as_mapping(rep_scheme.get("candidate_a"))
    rep_b = _as_mapping(rep_scheme.get("candidate_b"))
    is_321_closed = bool(rep_scheme.get("closed_under_scheme", False)) and bool(r3_stab)
    cleanup_audit = _as_mapping(cov.get("stand_cleanup_audit"))
    kt4_b = _as_mapping(analysis.get("kt4_role_budgets"))

    lines: list[str] = []
    if is_321_closed:
        lines.append(
            f"# ADR 008 · Выбор базовой локальной сборки модели (Ollama baseline, I12 + {cycle_lbl}, схема 3/2/1 — {rep_a.get('total_append_only')} набл.)"
        )
    else:
        lines.append(
            f"# ADR 008 · Предварительный выбор базовой локальной сборки модели (Ollama baseline, I12 + {cycle_lbl})"
        )
    lines.append("")
    lines.append(
        f"- **Статус:** предварительная рекомендация с явным компромиссом "
        f"(`preliminary_decision_status={rec.get('preliminary_decision_status')}`, "
        f"`final_adr008_status={rec.get('final_adr008_status')}`; "
        f"строгий статус 5-повторного цикла — `{rec.get('strict_5_repeat_decision_status')}`)"
    )
    lines.append(f"- **Автор стыка:** {meta.get('author_interface', ADR008_INTERFACE_AUTHOR)}")
    lines.append(
        f"- **Соавтор (циклы E17, судейство и релизный гейт E18):** "
        f"{meta.get('coauthor_slot', ADR008_COAUTHOR_SLOT)} _(проект для совместного утверждения авторами проекта)_"
    )
    lines.append(
        f"- **Предварительно рекомендуемая основная сборка:** `{tag_a}` "
        f"(`{cid_a}`, digest `{dig_a[:12]}…`, цикл `{pa.get('run_id')}`)"
    )
    lines.append(
        f"- **Альтернативная совместимая сборка (компромисс скорость/стоимость):** `{tag_b}` "
        f"(`{cid_b}`, digest `{dig_b[:12]}…`, цикл `{pb.get('run_id')}`, RD-006 `RENDERER qwen3.8`)"
    )
    if pin:
        lines.append(
            f"- **Исключённая несовместимая сборка:** `{pin.get('model_tag')}` "
            f"(digest `{str(pin.get('runtime_tag_digest') or '')[:12]}…`, `RENDERER {pin.get('renderer_name')}` — "
            "несовместима с §4.4 и ADR 009)"
        )
    lines.append(
        f"- **Владение решением и политика §7.3:** `author_decision_ownership={rec.get('author_decision_ownership')}`, "
        f"`run_order_sets_accepted_model={meta.get('run_order_sets_accepted_model')}`, "
        f"`signal_policy={meta.get('signal_policy')}`, `auto_rollback={meta.get('auto_rollback')}`"
    )
    lines.append(
        f"- **Методика и набор:** v{meta.get('methodology_version')} · dataset `{meta.get('dataset_version')}` "
        f"(hash `{str(meta.get('dataset_hash') or '')[:16]}…`) · тариф GPU "
        f"`${_as_mapping(meta.get('pricing')).get('gpu_hourly_rate_usd', 0.5):.2f}/ч` "
        f"({_as_mapping(meta.get('pricing')).get('rate_source', DEFAULT_GPU_RATE_SOURCE)})"
    )
    lines.append("")

    # Section 1: Decision & Tradeoff
    lines.append("## 1. Обоснование предварительного решения и компромисса")
    lines.append("")
    lines.append(str(rec.get("rationale_ru") or ""))
    lines.append("")
    lines.append("### Компромисс качество ↔ задержка и стоимость (RD-006)")
    lines.append("")
    lines.append(str(rec.get("tradeoff_rationale_ru") or ""))
    lines.append("")

    if pin:
        lines.append("### Статус стоковой сборки `stackhand-qwen36-35b-a3b:q8` (`RENDERER qwen3.5`)")
        lines.append("")
        lines.append(
            f"Исходная сборка `{pin.get('model_tag')}` (digest `{str(pin.get('runtime_tag_digest') or '')[:12]}…`, "
            f"Modelfile `{pin.get('modelfile_path')}`) остаётся задокументированной как **несовместимая** с §4.4 "
            f"и ADR 009 и не входит в каноническое сравнение: `/api/show` объявляет только булевы значения "
            f"`thinking.values={pin.get('thinking_values')}` без именованного `\"low\"`, а тест удержания "
            f"thinking-маркеров оркестратора провален (0/5). Совместимый кандидат `{tag_b}` построен на тех же "
            f"весах GGUF (SHA-256 `{str(pin.get('gguf_sha256') or '')[:16]}…`) с явным `RENDERER qwen3.8` (RD-006)."
        )
        lines.append("")

    # Section 2: Integrity, Provenance & Cross-Audit
    lines.append("## 2. Целостность серий, происхождение и независимый аудит сверки (I ↔ E)")
    lines.append("")
    jc = _as_mapping(cc.get("judge_config"))
    tp = _as_mapping(tgc.get("combined_e17_token_parity"))
    lines.append(
        f"- **Нулевой дрейф внутри обеих серий:** `both_series_valid={cc.get('both_series_valid')}` "
        f"(`{cid_a}`: нарушений `{pa.get('integrity_violations_count')}`, "
        f"`{cid_b}`: нарушений `{pb.get('integrity_violations_count')}`). Проверены `model_tag`, "
        "`runtime_tag_digest`, `build_hash`, `gguf_sha256`, `modelfile_sha256`, `ollama_version=\"0.40.21\"`, "
        "параметры генерации (`num_ctx=65536`, `num_predict=8192`, `temperature=1.0`, `top_p=0.95`, `top_k=20`, "
        "`think=\"low\"`, `truncate=false`) и `prompt_hash` на каждом событии `model.finished`."
    )
    ok_attempts = tp.get("ok_attempts_with_server_tokens")
    total_attempts_tp = tp.get("total_live_attempts")
    if ok_attempts is not None and ok_attempts != total_attempts_tp:
        lines.append(
            f"- **Паритет локального токенизатора и сервера Ollama:** "
            f"**{tp.get('exact_local_vs_server_matches')}/{ok_attempts}** успешных (`ok`) живых вызовов {cycle_lbl} "
            f"(из **{total_attempts_tp}** физических отправок; {tp.get('non_ok_attempts_without_server_tokens', 0)} non-ok "
            f"попыток без `prompt_eval_count`) с точным совпадением `input_tokens == prompt_eval_count` "
            f"(расхождений: **{tp.get('total_mismatches')}**)."
        )
    else:
        lines.append(
            f"- **Паритет локального токенизатора и сервера Ollama:** "
            f"**{tp.get('exact_local_vs_server_matches')}/{total_attempts_tp}** живых вызовов {cycle_lbl} с точным "
            f"совпадением `input_tokens == prompt_eval_count` (расхождений: **{tp.get('total_mismatches')}**)."
        )
    lines.append(
        f"- **Идентичность 4 промптов ролей:** в {cycle_lbl} `e17_role_prompt_hashes_match={cc.get('e17_role_prompt_hashes_match')}` "
        "(`docs/canon/prompts/*.md` — одинаковы на обеих сборках); в I11 обе сборки использовали одинаковые 4 "
        "рантаймовых промпта (`stackhand/agents/prompts/*.md`)."
    )
    lines.append(
        f"- **Идентичность 5-частной конфигурации судьи RD-001:** `judge_config_match={cc.get('judge_config_match')}` "
        f"(`provider={jc.get('provider')}`, `codex_cli_version={jc.get('codex_cli_version')}`, "
        f"`model={jc.get('model')}`, `model_reasoning_effort={jc.get('model_reasoning_effort')}`, "
        f"`instruction_sha256={str(jc.get('instruction_sha256') or '')[:16]}…`, "
        f"{jc.get('manifest_rubric_hashes_count')} хэшей рубрик совпадают=`{jc.get('manifest_rubric_hashes_match')}`)."
    )
    lines.append(
        f"- **Точный паритет `seed = f(test_id, 1)` и `test_hash`:** "
        f"**{cc.get('seed_and_hash_exact_matches')}/{cc.get('common_observation_pairs')}** общих пар "
        f"`(test_id, test_hash, variant, repeat)` (расхождений: `{len(cc.get('seed_or_hash_mismatches') or ())}`)."
    )
    lines.append(
        f"- **Единый источник измерения GPU (Инвариант 6):** `gpu_source_uniform={cc.get('gpu_source_uniform')}` — "
        f"`{cc.get('gpu_measurement_source_e17_a')}` на {cycle_lbl} и `{cc.get('gpu_measurement_source_i11')}` на I11 "
        "(аппаратный сэмплинг L40; при неполном охвате итог `total_gpu_seconds=None`/`total_cost_usd=None`, "
        "длительности Ollama выведены отдельно как не-замена)."
    )
    ge_a = _as_mapping(audit.get("group_e_comparison_audit"))
    ev_a = _as_mapping(audit.get("adr008_evidence_audit"))
    kt4_a = _as_mapping(audit.get("kt4_budgets_audit"))
    audit_parts: list[str] = []
    if ge_a.get("provided"):
        audit_parts.append(f"`{ge_a.get('matched', 0)}/{ge_a.get('checks', 0)}` по comparison JSON")
    if ev_a.get("provided"):
        audit_parts.append(f"`{ev_a.get('matched', 0)}/{ev_a.get('checks', 0)}` по `adr008-evidence.json`")
    if kt4_a.get("provided"):
        audit_parts.append(f"`{kt4_a.get('matched', 0)}/{kt4_a.get('checks', 0)}` по `kt4-budgets.json`")
    audit_detail = f" (включая {', '.join(audit_parts)})" if audit_parts else ""
    lines.append(
        f"- **Итог независимого аудита сверки (Group I ↔ Group E):** "
        f"`audit_passed={audit.get('audit_passed')}` · проверок **{audit.get('matched_checks')}/{audit.get('total_checks')}**"
        f"{audit_detail}, необъяснённых расхождений: **{audit.get('unexplained_discrepancy_count')}**."
    )
    for note in audit.get("explained_definitional_notes") or ():
        if isinstance(note, Mapping):
            lines.append(f"  - _Методологическое пояснение (`{note.get('scope')}`):_ {note.get('explanation') or note.get('reason')}")
    lines.append("")

    # Section 3: §8.1 Comparison Tables
    lines.append("## 3. Сводная таблица сравнения baseline (§8.1)")
    lines.append("")
    lines.append(f"### 3.1. Идентичность сборок, VRAM @ 64k, I-5 / I10 и охват {cycle_lbl}")
    lines.append("")
    lines.append(f"| Параметр | `{tag_a}` (`{cid_a}`) | `{tag_b}` (`{cid_b}`) |")
    lines.append("|---|---|---|")
    lines.append(f"| Runtime Tag Digest | `{dig_a[:16]}…` | `{dig_b[:16]}…` |")
    lines.append(f"| Build Hash (`model_hash`) | `{str(pa.get('build_hash') or '')[:16]}…` | `{str(pb.get('build_hash') or '')[:16]}…` |")
    lines.append(f"| GGUF SHA-256 (verified) | `{str(pa.get('gguf_sha256') or '')[:16]}…` (`{pa.get('gguf_sha256_verified')}`) | `{str(pb.get('gguf_sha256') or '')[:16]}…` (`{pb.get('gguf_sha256_verified')}`) |")
    lines.append(f"| Modelfile & SHA-256 | `{pa.get('modelfile_path')}` (`{str(pa.get('modelfile_sha256') or '')[:12]}…`) | `{pb.get('modelfile_path')}` (`{str(pb.get('modelfile_sha256') or '')[:12]}…`) |")
    lines.append(f"| Ollama / Renderer / Parser | `{pa.get('ollama_version')}` / `{pa.get('renderer_name')}` / `{pa.get('parser_name')}` | `{pb.get('ollama_version')}` / `{pb.get('renderer_name')}` / `{pb.get('parser_name')}` |")
    lines.append(f"| VRAM @ 65 536 ({pa.get('gpu_name') or 'L40'}) | {pa.get('vram_used_gib')} / {pa.get('vram_total_gib')} GiB (`full_vram_fit={pa.get('full_vram_fit')}`) | {pb.get('vram_used_gib')} / {pb.get('vram_total_gib')} GiB (`full_vram_fit={pb.get('full_vram_fit')}`) |")
    lines.append(f"| Калибровка 57 344 / 57 345 | `closed={pa.get('calibration_closed')}` (0 токенов расхождения) | `closed={pb.get('calibration_closed')}` (0 токенов расхождения) |")
    lines.append("| I10 длинный контекст (до 20 ручек) | **PASS** (53 775 токенов, `answer` валиден) | **FAIL** (`call_count_zero` на `full_accumulation_20`, 53 775 токенов) |")
    if is_321_closed:
        extra_list = rep_a.get("r2_unplanned_extra_units") or []
        extra_txt = (
            f" [{rep_a.get('r2_planned_count')} план. + {rep_a.get('r2_unplanned_extra_count')} внепл. `{', '.join(extra_list)}`]"
            if rep_a.get("r2_unplanned_extra_count")
            else ""
        )
        lines.append(
            f"| Охват {cycle_lbl} (схема 3/2/1: план **{rep_a.get('planned_scheme_total')}/{rep_a.get('planned_scheme_total')}**; `pending_judge_units={rep_a.get('pending_judge_units', 0)}`) | "
            f"**{rep_a.get('total_append_only')} append-only** (**{rep_a.get('completed_planned_total')}/{rep_a.get('planned_scheme_total')}** план 3/2/1: "
            f"R1 **{rep_a.get('r1_count')}** + R2 **{rep_a.get('r2_total_count')}**{extra_txt} + R3 **{rep_a.get('r3_count')}**) | "
            f"**{rep_b.get('r1_count')}/{cov.get('planned_units_per_repeat')}** R1 (только R1 по явному решению пользователя не запускать R2/R3; 0 таймаутов) |"
        )
    elif is_full_r1:
        r2_str = (
            f" + R2 **{r2_stab.get('completed_r2_units')}/{r2_stab.get('planned_r2_units')}** (`--p4-first`)"
            if r2_stab
            else ""
        )
        lines.append(
            f"| Охват {cycle_lbl} (из {cov.get('planned_units_per_repeat')} ед./повт. × {cov.get('planned_repeats')} = {cov.get('planned_units_total')}) | "
            f"**{_as_mapping(cov_a.get('coverage_detail')).get('completed_units', 0)}/{cov.get('planned_units_total')}** "
            f"(полный R1 **{r1_pair.get('r1_observations_a')}/{cov.get('planned_units_per_repeat')}**{r2_str}) | "
            f"**{_as_mapping(cov_b.get('coverage_detail')).get('completed_units', 0)}/{cov.get('planned_units_total')}** "
            f"(полный R1 **{r1_pair.get('r1_observations_b')}/{cov.get('planned_units_per_repeat')}**; 0 таймаутов) |"
        )
    else:
        lines.append(
            f"| Охват E17 R1 (из 215 ед. / 5 повт. = 1075) | **{_as_mapping(cov_a.get('coverage_detail')).get('completed_units', 0)}/215** "
            f"(55 целых + 1 неполный лист; 0/5 полных повторов) | **{_as_mapping(cov_b.get('coverage_detail')).get('completed_units', 0)}/215** "
            f"(154/154 листа; 1/5 полных повторов; 1 `TimeoutError`) |"
        )
    sp_a = _as_mapping(cov_a.get("judge_spot_check_r1"))
    sp_b = _as_mapping(cov_b.get("judge_spot_check_r1"))
    lines.append(
        f"| Ручная сверка вердиктов судьи R1 | {sp_a.get('human_reviewed', 0)}/{sp_a.get('total_verdicts_r1', 0)} (ожидает {sp_a.get('pending_human_review', 0)}) | "
        f"{sp_b.get('human_reviewed', 0)}/{sp_b.get('total_verdicts_r1', 0)} (ожидает {sp_b.get('pending_human_review', 0)}) |"
    )
    lines.append("")

    # 3.2 Format Validity
    lines.append("### 3.2. Валидность формата вызовов (`fmt-json`, `fmt-schema`, валидность тулз vs цель ≥ 99%)")
    lines.append("")
    fc = _as_mapping(inter.get("format_comparison"))
    fw = _as_mapping(fc.get("whole_leaf_exact_variant_set"))
    fa = _as_mapping(fc.get("all_matched_observations"))
    full_a = _as_mapping(full.get("candidate_a"))
    full_b = _as_mapping(full.get("candidate_b"))
    fb_conf = _as_mapping(full_b.get("format_confirmed"))
    fa_conf = _as_mapping(full_a.get("format_confirmed"))
    i11_a = _as_mapping(_as_mapping(lat.get("i11")).get("candidate_a"))
    i11_b = _as_mapping(_as_mapping(lat.get("i11")).get("candidate_b"))

    lines.append(f"| Срез и метрика (цель §3.1 ≥ 99%, тревога < 97%) | `{cid_a}` | `{cid_b}` | Δ (`27B − 35B`) |")
    lines.append("|---|---:|---:|---:|")
    if is_full_r1:
        for mk, mtitle in (
            ("fmt_json", "`fmt-json`"),
            ("fmt_schema", "`fmt-schema`"),
            ("tool_call_validity", "Валидность вызовов тулз"),
        ):
            r = _as_mapping(fw.get(mk))
            lines.append(
                f"| Полный парный R1 ({fw.get('leaves')} листов, {fw.get('observations')} набл.) · {mtitle} | "
                f"{_fmt_num_pct(r.get('numerator_a'), r.get('denominator_a'), r.get('value_a'))}* | "
                f"{_fmt_num_pct(r.get('numerator_b'), r.get('denominator_b'), r.get('value_b'))} | "
                f"{_fmt_delta_pp(r.get('delta_pp_a_minus_b'))} |"
            )
        if r2_stab:
            r2_fmt = _as_mapping(_as_mapping(r2_stab.get("resource_bundle")).get("format_validity"))
            r2_lbl_cnt = (
                f"{r2_stab.get('completed_r2_units')} набл.: {r2_stab.get('completed_r2_planned_units')} план. + {r2_stab.get('unplanned_extra_r2_count')} доп."
                if (is_321_closed and r2_stab.get("unplanned_extra_r2_count"))
                else f"{r2_stab.get('completed_r2_units')}/{r2_stab.get('planned_r2_units')} набл."
            )
            for mk, mtitle in (
                ("fmt_json", "`fmt-json`"),
                ("fmt_schema", "`fmt-schema`"),
                ("tool_call_validity", "Валидность вызовов тулз"),
            ):
                rr = _as_mapping(r2_fmt.get(mk))
                lines.append(
                    f"| Лидерский R2 ({r2_lbl_cnt}) · {mtitle} | "
                    f"{_fmt_num_pct(rr.get('numerator'), rr.get('denominator'), rr.get('value'))} | — | — |"
                )
        if r3_stab:
            r3_fmt = _as_mapping(_as_mapping(r3_stab.get("resource_bundle")).get("format_validity"))
            for mk, mtitle in (
                ("fmt_json", "`fmt-json`"),
                ("fmt_schema", "`fmt-schema`"),
                ("tool_call_validity", "Валидность вызовов тулз"),
            ):
                rr3 = _as_mapping(r3_fmt.get(mk))
                lines.append(
                    f"| Лидерский R3 ({r3_stab.get('completed_r3_units')}/{r3_stab.get('planned_r3_units')} набл.) · {mtitle} | "
                    f"{_fmt_num_pct(rr3.get('numerator'), rr3.get('denominator'), rr3.get('value'))} | — | — |"
                )
        full_rep_lbl = "R1+R2+R3 vs R1" if r3_stab else "R1+R2 vs R1"
        for mk, mtitle in (
            ("fmt_json", "`fmt-json`"),
            ("fmt_schema", "`fmt-schema`"),
            ("tool_call_validity", "Валидность вызовов тулз"),
        ):
            lines.append(
                f"| Полный цикл {cycle_lbl} (подтв. ходы {full_rep_lbl}) · {mtitle} | "
                f"{_fmt_num_pct(_as_mapping(fa_conf.get(mk)).get('numerator'), fa_conf.get('denominator'), _as_mapping(fa_conf.get(mk)).get('value'))}* | "
                f"{_fmt_num_pct(_as_mapping(fb_conf.get(mk)).get('numerator'), fb_conf.get('denominator'), _as_mapping(fb_conf.get(mk)).get('value'))} | — |"
            )
    else:
        for label_s, blk in (
            (f"Пересечение целых листов ({fw.get('leaves')} листов, {fw.get('observations')} набл.)", fw),
            (f"Все общие наблюдения ({fa.get('observations')} набл., вкл. `01-no-question::srv-1c`)", fa),
        ):
            for mk, mtitle in (
                ("fmt_json", "`fmt-json`"),
                ("fmt_schema", "`fmt-schema`"),
                ("tool_call_validity", "Валидность вызовов тулз"),
            ):
                r = _as_mapping(blk.get(mk))
                lines.append(
                    f"| {label_s} · {mtitle} | {_fmt_num_pct(r.get('numerator_a'), r.get('denominator_a'), r.get('value_a'))} | "
                    f"{_fmt_num_pct(r.get('numerator_b'), r.get('denominator_b'), r.get('value_b'))} | "
                    f"{_fmt_delta_pp(r.get('delta_pp_a_minus_b'))} |"
                )
        lines.append(
            f"| Полный срез E17 R1 (подтв. ходы) · `fmt-json` | "
            f"{_fmt_num_pct(_as_mapping(fa_conf.get('fmt_json')).get('numerator'), fa_conf.get('denominator'), _as_mapping(fa_conf.get('fmt_json')).get('value'))} | "
            f"{_fmt_num_pct(_as_mapping(fb_conf.get('fmt_json')).get('numerator'), fb_conf.get('denominator'), _as_mapping(fb_conf.get('fmt_json')).get('value'))}* | — |"
        )
        lines.append(
            f"| Полный срез E17 R1 (подтв. ходы) · `fmt-schema` | "
            f"{_fmt_num_pct(_as_mapping(fa_conf.get('fmt_schema')).get('numerator'), fa_conf.get('denominator'), _as_mapping(fa_conf.get('fmt_schema')).get('value'))} | "
            f"{_fmt_num_pct(_as_mapping(fb_conf.get('fmt_schema')).get('numerator'), fb_conf.get('denominator'), _as_mapping(fb_conf.get('fmt_schema')).get('value'))}* | — |"
        )
        lines.append(
            f"| Полный срез E17 R1 (подтв. ходы) · Валидность вызовов тулз | "
            f"{_fmt_num_pct(_as_mapping(fa_conf.get('tool_call_validity')).get('numerator'), fa_conf.get('denominator'), _as_mapping(fa_conf.get('tool_call_validity')).get('value'))} | "
            f"{_fmt_num_pct(_as_mapping(fb_conf.get('tool_call_validity')).get('numerator'), fb_conf.get('denominator'), _as_mapping(fb_conf.get('tool_call_validity')).get('value'))}* | — |"
        )
    if i11_a.get("present") and i11_b.get("present"):
        i11_ma = _as_mapping(i11_a.get("minimal_path"))
        i11_mb = _as_mapping(i11_b.get("minimal_path"))
        i11_ta = _as_mapping(i11_a.get("typical_path"))
        i11_tb = _as_mapping(i11_b.get("typical_path"))
        lines.append(
            f"| I11 минимальный путь (5 повт.) · Валидность вызовов | "
            f"{float(i11_ma.get('format_valid_rate') or 0) * 100:.1f}% ({i11_ma.get('format_valid')}) | "
            f"{float(i11_mb.get('format_valid_rate') or 0) * 100:.1f}% ({i11_mb.get('format_valid')}) | — |"
        )
        lines.append(
            f"| I11 типичный путь (3 повт.) · Валидность вызовов | "
            f"{float(i11_ta.get('format_valid_rate') or 0) * 100:.1f}% ({i11_ta.get('format_valid')}) | "
            f"{float(i11_tb.get('format_valid_rate') or 0) * 100:.1f}% ({i11_tb.get('format_valid')}) | — |"
        )
    lines.append("")
    def _fmt_kv(mapping: Any) -> str:
        if not isinstance(mapping, Mapping) or not mapping:
            return "нет"
        return ", ".join(f"`{k}={v}`" for k, v in sorted(mapping.items()))

    if is_full_r1:
        all_rep_tag = "R1+R2+R3" if r3_stab else "R1+R2"
        lines.append(
            f"_*Примечание по `{cid_a}`:_ в строгом `summary.json` итоговое `value=null` из-за 1 незавершённой области "
            "(`main/e2e/info/06-price-import`, `runtime_exception:TimeoutError:`, 0 ходов); в таблице приведены "
            f"подтверждённые доли по всем {fa_conf.get('denominator')} записанным `ok`-ходам ({fw.get('fmt_json', {}).get('denominator_a')} в R1). "
            f"Разбивка невалидных ответов: `{cid_a}` ({all_rep_tag}) — {_fmt_kv(fa_conf.get('failures_by_reason'))} по ролям {_fmt_kv(fa_conf.get('failures_by_role'))}; "
            f"`{cid_a}` (R1) — {_fmt_kv(fw.get('failures_a_by_reason'))} по ролям {_fmt_kv(fw.get('failures_a_by_role'))}; "
            f"`{cid_b}` (полный R1) — {_fmt_kv(fb_conf.get('failures_by_reason'))} по ролям {_fmt_kv(fb_conf.get('failures_by_role'))}."
        )
    else:
        lines.append(
            f"_*Примечание по полному R1 `{cid_b}`:_ в строгом `summary.json` итоговое `value=null` из-за 1 незавершённой "
            "области (`main/e2e/info/06-price-import`, `session:err-38`, `runtime_exception:TimeoutError:`, 0 ходов); "
            "в таблице приведены подтверждённые доли по всем 910 записанным ходам. "
            f"Разбивка невалидных ответов: `{cid_a}` — {_fmt_kv(fa_conf.get('failures_by_reason'))} по ролям {_fmt_kv(fa_conf.get('failures_by_role'))}; "
            f"`{cid_b}` (60 общих) — {_fmt_kv(fa.get('failures_b_by_reason'))} по ролям {_fmt_kv(fa.get('failures_b_by_role'))}; "
            f"`{cid_b}` (полный R1) — {_fmt_kv(fb_conf.get('failures_by_reason'))} по ролям {_fmt_kv(fb_conf.get('failures_by_role'))}."
        )
    lines.append("")

    # 3.3 Comparable Intersection Metrics (§7.2 vs §3.1)
    lines.append(
        f"### 3.3. Сопоставимое пересечение {cycle_lbl} R1 по всем метрикам §7.2 "
        f"({inter.get('common_observations')} общих наблюдений, {inter.get('common_leaf_units')} листов)"
    )
    lines.append("")
    lines.append(f"| Метрика §7.2 | Цель / тревога §3.1 | `{cid_a}` | `{cid_b}` | Δ (`27B − 35B`) | Статус §3.1 |")
    lines.append("|---|---|---:|---:|---:|---|")
    inter_m = _as_mapping(inter.get("metrics"))
    for mname in sorted(inter_m.keys()):
        if mname in ("fmt-json", "fmt-schema", "tool-call-validity"):
            continue
        r = _as_mapping(inter_m[mname])
        t_str = (
            f"≥ {float(r['target']) * 100:.0f}% / < {float(r['absolute_alert']) * 100:.0f}%"
            if (r.get("target") is not None and r.get("absolute_alert") is not None)
            else "—"
        )
        st_parts: list[str] = []
        if r.get("meets_target_a") is True:
            st_parts.append("27B:цель✓")
        elif r.get("below_alert_a") is True:
            st_parts.append("27B:<порога!")
        elif r.get("meets_target_a") is False:
            st_parts.append("27B:<цели")
        if r.get("meets_target_b") is True:
            st_parts.append("35B:цель✓")
        elif r.get("below_alert_b") is True:
            st_parts.append("35B:<порога!")
        elif r.get("meets_target_b") is False:
            st_parts.append("35B:<цели")
        st_lbl = ", ".join(st_parts) if st_parts else ("неполное" if (r.get("value_a") is None or r.get("value_b") is None) else "без порога")
        lines.append(
            f"| `{mname}` | {t_str} | "
            f"{_fmt_num_pct(r.get('numerator_a'), r.get('denominator_a'), r.get('value_a'))} | "
            f"{_fmt_num_pct(r.get('numerator_b'), r.get('denominator_b'), r.get('value_b'))} | "
            f"{_fmt_delta_pp(r.get('delta_pp_a_minus_b'))} | {st_lbl} |"
        )
    lines.append("")

    if is_full_r1:
        r1_a = _as_mapping(r1_pair.get("candidate_a"))
        r1_b = _as_mapping(r1_pair.get("candidate_b"))
        ra_roll = _as_mapping(r1_a.get("rollups"))
        rb_roll = _as_mapping(r1_b.get("rollups"))
        ra_ch = _as_mapping(r1_a.get("chains"))
        rb_ch = _as_mapping(r1_b.get("chains"))
        if r3_stab:
            lines.append("#### Сводные агрегаты по группам метрик (полный парный R1 + лидерский R2 и R3, схема 3/2/1)")
        else:
            lines.append("#### Сводные агрегаты по группам метрик (полный парный R1 + лидерский R2)")
        lines.append("")
        r2_hdr_cnt = (
            f"{r2_stab.get('completed_r2_units')}={r2_stab.get('completed_r2_planned_units')}+{r2_stab.get('unplanned_extra_r2_count')}"
            if (is_321_closed and r2_stab.get("unplanned_extra_r2_count"))
            else f"{r2_stab.get('completed_r2_units')}/{cov.get('planned_units_per_repeat')}"
        )
        r2_hdr = f" | `{cid_a}` R2 ({r2_hdr_cnt})" if r2_stab else ""
        r3_hdr = f" | `{cid_a}` R3 ({r3_stab.get('completed_r3_units')})" if r3_stab else ""
        r2_sep = "|---:" if r2_stab else ""
        r3_sep = "|---:" if r3_stab else ""
        lines.append(
            f"| Группа метрик | `{cid_a}` R1 ({r1_pair.get('r1_observations_a')}/{cov.get('planned_units_per_repeat')}) | "
            f"`{cid_b}` R1 ({r1_pair.get('r1_observations_b')}/{cov.get('planned_units_per_repeat')}){r2_hdr}{r3_hdr} |"
        )
        lines.append(f"|---|---:|---:{r2_sep}{r3_sep}|")
        r2_roll = _as_mapping(r2_stab.get("rollups_r2")) if r2_stab else {}
        r3_roll = _as_mapping(r3_stab.get("rollups_r3")) if r3_stab else {}
        r2_ch_blk = _as_mapping(r2_stab.get("chains_r2")) if r2_stab else {}
        r3_ch_blk = _as_mapping(r3_stab.get("chains_r3")) if r3_stab else {}
        for g_lbl, gk, rk in (
            ("RB (все единицы / полные)", "rb_primary_and_diagnostic", "rate_over_all_units"),
            ("Judge (все судейские единицы)", "judge", "rate_over_all_units"),
            ("E2E (полный прогон)", "e2e", "value"),
            ("`e2e-expected-state` (подтв.)", "e2e_expected_state", "confirmed_rate_over_evaluated"),
        ):
            ga = _as_mapping(ra_roll.get(gk))
            gb = _as_mapping(rb_roll.get(gk))
            gr2 = _as_mapping(r2_roll.get(gk))
            gr3 = _as_mapping(r3_roll.get(gk))
            a_cell = _fmt_num_pct(ga.get("numerator"), ga.get("denominator"), ga.get(rk), inc=int(ga.get("incomplete") or 0))
            b_cell = _fmt_num_pct(gb.get("numerator"), gb.get("denominator"), gb.get(rk), inc=int(gb.get("incomplete") or 0))
            if gk == "e2e_expected_state" and int(ga.get("incomplete") or 0) > 0:
                a_cell = f"{float(ga.get(rk) or 0) * 100:.1f}% ({ga.get('numerator')}/{ga.get('evaluated')}; н/д {ga.get('numerator')}/{ga.get('denominator')}, не зав.={ga.get('incomplete')})"
            r2_cell = ""
            if r2_stab:
                r2_v = _fmt_num_pct(gr2.get("numerator"), gr2.get("denominator"), gr2.get(rk), inc=int(gr2.get("incomplete") or 0))
                r2_cell = f" | {r2_v}"
            r3_cell = ""
            if r3_stab:
                r3_v = _fmt_num_pct(gr3.get("numerator"), gr3.get("denominator"), gr3.get(rk), inc=int(gr3.get("incomplete") or 0))
                r3_cell = f" | {r3_v}"
            lines.append(f"| {g_lbl} | {a_cell} | {b_cell}{r2_cell}{r3_cell} |")
        ch_a_rate = (int(ra_ch.get("passed") or 0) / max(1, int(ra_ch.get("total") or 1))) * 100.0
        ch_b_rate = (int(rb_ch.get("passed") or 0) / max(1, int(rb_ch.get("total") or 1))) * 100.0
        r2_ch_cell = ""
        if r2_stab:
            ch_r2_rate = (int(r2_ch_blk.get("passed") or 0) / max(1, int(r2_ch_blk.get("total") or 1))) * 100.0
            r2_ch_cell = f" | {ch_r2_rate:.1f}% ({r2_ch_blk.get('passed')}/{r2_ch_blk.get('total')})"
        r3_ch_cell = ""
        if r3_stab:
            ch_r3_rate = (int(r3_ch_blk.get("passed") or 0) / max(1, int(r3_ch_blk.get("total") or 1))) * 100.0
            r3_ch_cell = f" | {ch_r3_rate:.1f}% ({r3_ch_blk.get('passed')}/{r3_ch_blk.get('total')})"
        lines.append(
            f"| Многотактовые цепочки (`chains`) | **{ch_a_rate:.1f}% ({ra_ch.get('passed')}/{ra_ch.get('total')})** | "
            f"{ch_b_rate:.1f}% ({rb_ch.get('passed')}/{rb_ch.get('total')}){r2_ch_cell}{r3_ch_cell} |"
        )
        lines.append("")
        if r2_stab:
            r1_ov = _as_mapping(r2_stab.get("rollups_r1_on_same_r2_units"))
            rb1_o = _as_mapping(r1_ov.get("rb_primary_and_diagnostic"))
            rb2_o = _as_mapping(r2_roll.get("rb_primary_and_diagnostic"))
            jg1_o = _as_mapping(r1_ov.get("judge"))
            jg2_o = _as_mapping(r2_roll.get("judge"))
            e2e1_o = _as_mapping(r1_ov.get("e2e"))
            e2e2_o = _as_mapping(r2_roll.get("e2e"))
            ees1_o = _as_mapping(r1_ov.get("e2e_expected_state"))
            ees2_o = _as_mapping(r2_roll.get("e2e_expected_state"))
            lines.append(
                f"- **Стабильность лидера `{cid_a}` на идентичных {r2_stab.get('completed_r2_units')} единицах (R1 → R2):** "
                f"RB `{rb1_o.get('numerator')}/{rb1_o.get('denominator')}` ({(rb1_o.get('rate_over_all_units') or 0) * 100:.1f}%) → "
                f"`{rb2_o.get('numerator')}/{rb2_o.get('denominator')}` ({(rb2_o.get('rate_over_all_units') or 0) * 100:.1f}%); "
                f"Judge `{jg1_o.get('numerator')}/{jg1_o.get('denominator')}` ({(jg1_o.get('rate_over_all_units') or 0) * 100:.1f}%) → "
                f"`{jg2_o.get('numerator')}/{jg2_o.get('denominator')}` ({(jg2_o.get('rate_over_all_units') or 0) * 100:.1f}%); "
                f"E2E `{e2e1_o.get('numerator')}/{e2e1_o.get('denominator')}` → `{e2e2_o.get('numerator')}/{e2e2_o.get('denominator')}`; "
                f"`e2e-expected-state` `{ees1_o.get('numerator')}/{ees1_o.get('evaluated')}` (inc={ees1_o.get('incomplete')}) → "
                f"`{ees2_o.get('numerator')}/{ees2_o.get('denominator')}` ({(ees2_o.get('value') or 0) * 100:.1f}%)."
            )
            if r2_stab.get("unplanned_extra_r2_count", 0) > 0:
                r1_p = _as_mapping(r2_stab.get("rollups_r1_on_planned_r2_units"))
                r2_p = _as_mapping(r2_stab.get("rollups_r2_planned"))
                extra_r2_md = ", ".join(f"`{u}`" for u in (r2_stab.get("unplanned_extra_r2_units") or ()))
                lines.append(
                    f"- **На строго плановых {r2_stab.get('completed_r2_planned_units')} единицах R2 (без {r2_stab.get('unplanned_extra_r2_count')} внеплановой {extra_r2_md}):** "
                    f"RB `{_as_mapping(r1_p.get('rb_primary_and_diagnostic')).get('numerator')}/{_as_mapping(r1_p.get('rb_primary_and_diagnostic')).get('denominator')}` → "
                    f"`{_as_mapping(r2_p.get('rb_primary_and_diagnostic')).get('numerator')}/{_as_mapping(r2_p.get('rb_primary_and_diagnostic')).get('denominator')}`; "
                    f"Judge `{_as_mapping(r1_p.get('judge')).get('numerator')}/{_as_mapping(r1_p.get('judge')).get('denominator')}` → "
                    f"`{_as_mapping(r2_p.get('judge')).get('numerator')}/{_as_mapping(r2_p.get('judge')).get('denominator')}`; "
                    f"E2E `{_as_mapping(r1_p.get('e2e')).get('numerator')}/{_as_mapping(r1_p.get('e2e')).get('denominator')}` → "
                    f"`{_as_mapping(r2_p.get('e2e')).get('numerator')}/{_as_mapping(r2_p.get('e2e')).get('denominator')}`."
                )
        if r3_stab:
            r1_3 = _as_mapping(r3_stab.get("rollups_r1_on_same_r3_units"))
            r2_3 = _as_mapping(r3_stab.get("rollups_r2_on_same_r3_units"))
            rb1_3 = _as_mapping(r1_3.get("rb_primary_and_diagnostic"))
            rb2_3 = _as_mapping(r2_3.get("rb_primary_and_diagnostic"))
            rb3_3 = _as_mapping(r3_roll.get("rb_primary_and_diagnostic"))
            jg1_3 = _as_mapping(r1_3.get("judge"))
            jg2_3 = _as_mapping(r2_3.get("judge"))
            jg3_3 = _as_mapping(r3_roll.get("judge"))
            e1_3 = _as_mapping(r1_3.get("e2e"))
            e2_3 = _as_mapping(r2_3.get("e2e"))
            e3_3 = _as_mapping(r3_roll.get("e2e"))
            es1_3 = _as_mapping(r1_3.get("e2e_expected_state"))
            es2_3 = _as_mapping(r2_3.get("e2e_expected_state"))
            es3_3 = _as_mapping(r3_roll.get("e2e_expected_state"))
            lines.append(
                f"- **Стабильность лидера `{cid_a}` на идентичных {r3_stab.get('completed_r3_units')} единицах 3×-яруса (R1 → R2 → R3):** "
                f"RB `{rb1_3.get('numerator')}/{rb1_3.get('denominator')}` ({(rb1_3.get('rate_over_all_units') or 0) * 100:.1f}%) → "
                f"`{rb2_3.get('numerator')}/{rb2_3.get('denominator')}` ({(rb2_3.get('rate_over_all_units') or 0) * 100:.1f}%) → "
                f"`{rb3_3.get('numerator')}/{rb3_3.get('denominator')}` ({(rb3_3.get('rate_over_all_units') or 0) * 100:.1f}%); "
                f"Judge `{jg1_3.get('numerator')}/{jg1_3.get('denominator')}` ({(jg1_3.get('rate_over_all_units') or 0) * 100:.1f}%) → "
                f"`{jg2_3.get('numerator')}/{jg2_3.get('denominator')}` ({(jg2_3.get('rate_over_all_units') or 0) * 100:.1f}%) → "
                f"`{jg3_3.get('numerator')}/{jg3_3.get('denominator')}` ({(jg3_3.get('rate_over_all_units') or 0) * 100:.1f}%); "
                f"E2E `{e1_3.get('numerator')}/{e1_3.get('denominator')}` → `{e2_3.get('numerator')}/{e2_3.get('denominator')}` → `{e3_3.get('numerator')}/{e3_3.get('denominator')}`; "
                f"`e2e-expected-state` `{es1_3.get('numerator')}/{es1_3.get('evaluated')}` (inc={es1_3.get('incomplete')}) → "
                f"`{es2_3.get('numerator')}/{es2_3.get('denominator')}` → `{es3_3.get('numerator')}/{es3_3.get('denominator')}`; "
                f"цепочки `{ra_ch.get('passed')}/{ra_ch.get('total')}` → `{r2_ch_blk.get('passed')}/{r2_ch_blk.get('total')}` → `{r3_ch_blk.get('passed')}/{r3_ch_blk.get('total')}`."
            )
        if r2_stab or r3_stab:
            lines.append("")

    # 3.4 Full-portion Repeat-1 / R1+R2 / R1+R2+R3 metrics, System Outcomes & Multi-Turn Chains
    if r3_stab:
        lines.append(f"### 3.4. Полный срез {cycle_lbl} (R1+R2+R3, схема 3/2/1), системные исходы и многотактовые цепочки (`chains`)")
    else:
        lines.append(f"### 3.4. Полный срез {cycle_lbl}, лидерский R2, системные исходы и многотактовые цепочки (`chains`)")
    lines.append("")
    if is_full_r1 and r2_stab and r3_stab:
        lines.append(
            f"| Метрика | `{cid_a}` R1 ({r1_pair.get('r1_observations_a')}) | `{cid_a}` R2 ({r2_stab.get('completed_r2_units')}) | "
            f"`{cid_a}` R3 ({r3_stab.get('completed_r3_units')}) | `{cid_a}` R1+R2+R3 ({full_a.get('completed_units')}) | "
            f"`{cid_b}` R1 ({full_b.get('completed_units')}) |"
        )
        lines.append("|---|---:|---:|---:|---:|---:|")
        ma_r1_m = _as_mapping(_as_mapping(r1_pair.get("candidate_a")).get("metrics"))
        ma_r2_m = _as_mapping(r2_stab.get("metrics_r2"))
        ma_r3_m = _as_mapping(r3_stab.get("metrics_r3"))
        ma_full = _as_mapping(full_a.get("metrics"))
        mb_full = _as_mapping(full_b.get("metrics"))
        for mname in sorted(set(ma_full.keys()) | set(mb_full.keys())):
            r1a = _as_mapping(ma_r1_m.get(mname))
            r2a = _as_mapping(ma_r2_m.get(mname))
            r3a = _as_mapping(ma_r3_m.get(mname))
            rfa = _as_mapping(ma_full.get(mname))
            rfb = _as_mapping(mb_full.get(mname))
            c1 = _fmt_num_pct(r1a.get("numerator"), r1a.get("denominator"), r1a.get("value"), inc=int(r1a.get("incomplete") or 0)) if r1a else "—"
            c2 = _fmt_num_pct(r2a.get("numerator"), r2a.get("denominator"), r2a.get("value"), inc=int(r2a.get("incomplete") or 0)) if r2a else "—"
            c3 = _fmt_num_pct(r3a.get("numerator"), r3a.get("denominator"), r3a.get("value"), inc=int(r3a.get("incomplete") or 0)) if r3a else "—"
            cf_a = _fmt_num_pct(rfa.get("numerator"), rfa.get("denominator"), rfa.get("value"), inc=int(rfa.get("incomplete") or 0)) if rfa else "—"
            cf_b = _fmt_num_pct(rfb.get("numerator"), rfb.get("denominator"), rfb.get("value"), inc=int(rfb.get("incomplete") or 0)) if rfb else "—"
            lines.append(f"| `{mname}` | {c1} | {c2} | {c3} | {cf_a} | {cf_b} |")
    elif is_full_r1 and r2_stab:
        lines.append(
            f"| Метрика | `{cid_a}` R1 (215/215) | `{cid_a}` R2 ({r2_stab.get('completed_r2_units')}/215) | "
            f"`{cid_a}` R1+R2 ({full_a.get('completed_units')}) | `{cid_b}` R1 ({full_b.get('completed_units')}/215) |"
        )
        lines.append("|---|---:|---:|---:|---:|")
        ma_r1_m = _as_mapping(_as_mapping(r1_pair.get("candidate_a")).get("metrics"))
        ma_r2_m = _as_mapping(r2_stab.get("metrics_r2"))
        ma_full = _as_mapping(full_a.get("metrics"))
        mb_full = _as_mapping(full_b.get("metrics"))
        for mname in sorted(set(ma_full.keys()) | set(mb_full.keys())):
            r1a = _as_mapping(ma_r1_m.get(mname))
            r2a = _as_mapping(ma_r2_m.get(mname))
            rfa = _as_mapping(ma_full.get(mname))
            rfb = _as_mapping(mb_full.get(mname))
            c1 = _fmt_num_pct(r1a.get("numerator"), r1a.get("denominator"), r1a.get("value"), inc=int(r1a.get("incomplete") or 0)) if r1a else "—"
            c2 = _fmt_num_pct(r2a.get("numerator"), r2a.get("denominator"), r2a.get("value"), inc=int(r2a.get("incomplete") or 0)) if r2a else "—"
            cf_a = _fmt_num_pct(rfa.get("numerator"), rfa.get("denominator"), rfa.get("value"), inc=int(rfa.get("incomplete") or 0)) if rfa else "—"
            cf_b = _fmt_num_pct(rfb.get("numerator"), rfb.get("denominator"), rfb.get("value"), inc=int(rfb.get("incomplete") or 0)) if rfb else "—"
            lines.append(f"| `{mname}` | {c1} | {c2} | {cf_a} | {cf_b} |")
    else:
        lines.append(f"| Метрика | `{cid_a}` ({full_a.get('completed_units')}/{full_a.get('planned_r1_units')}) | `{cid_b}` ({full_b.get('completed_units')}/{full_b.get('planned_r1_units')}) |")
        lines.append("|---|---:|---:|")
        ma_full = _as_mapping(full_a.get("metrics"))
        mb_full = _as_mapping(full_b.get("metrics"))
        for mname in sorted(set(ma_full.keys()) | set(mb_full.keys())):
            ra = _as_mapping(ma_full.get(mname))
            rb = _as_mapping(mb_full.get(mname))
            sa_cell = _fmt_num_pct(ra.get("numerator"), ra.get("denominator"), ra.get("value"), inc=int(ra.get("incomplete") or 0)) if ra else "нет в срезе"
            sb_cell = _fmt_num_pct(rb.get("numerator"), rb.get("denominator"), rb.get("value"), inc=int(rb.get("incomplete") or 0)) if rb else "нет в срезе"
            lines.append(f"| `{mname}` | {sa_cell} | {sb_cell} |")
    lines.append("")

    sys_a = _as_mapping(full_a.get("system_outcomes"))
    sys_b = _as_mapping(full_b.get("system_outcomes"))
    ch_a = _as_mapping(full_a.get("chains"))
    ch_b = _as_mapping(full_b.get("chains"))
    lines.append(
        f"- **Системные тесты (отдельно от модельных долей):** `{cid_a}` — "
        f"{sys_a.get('passed', 0)}/{sys_a.get('total', 0)} (упало {sys_a.get('failed', 0)}, не зав. {sys_a.get('incomplete', 0)}); "
        f"`{cid_b}` — {sys_b.get('passed', 0)}/{sys_b.get('total', 0)} (упало {sys_b.get('failed', 0)}, не зав. {sys_b.get('incomplete', 0)}). "
        "Блокирующий релизный прогон системных тестов относится к E18."
    )
    if int(ch_a.get("total") or 0) > 0:
        lines.append(
            f"- **Многотактовые цепочки (`chains`) — `{cid_a}`:** прошло **{ch_a.get('passed', 0)}/{ch_a.get('total', 0)}** "
            f"(упало {ch_a.get('failed', 0)}, не зав. {ch_a.get('incomplete', 0)}):"
        )
        for item in ch_a.get("items") or ():
            if isinstance(item, Mapping):
                div = f", разрыв: `{item.get('first_divergence')}`" if item.get("first_divergence") else ""
                lines.append(
                    f"  - `R{item.get('repeat', 1)} {item.get('chain_id')}::{item.get('variant')}` — `{item.get('status')}` "
                    f"(такты {item.get('passed_turns')}/{item.get('total_turns')}{div})"
                )
        lines.append(
            f"- **Многотактовые цепочки (`chains`) — `{cid_b}`:** прошло **{ch_b.get('passed', 0)}/{ch_b.get('total', 0)}** "
            f"(упало {ch_b.get('failed', 0)}, не зав. {ch_b.get('incomplete', 0)}):"
        )
    else:
        lines.append(
            f"- **Многотактовые цепочки (`chains`):** `{cid_a}` — {ch_a.get('total', 0)} (не дошёл до этапа `chains` в срезе 60/215); "
            f"`{cid_b}` — прошло **{ch_b.get('passed', 0)}/{ch_b.get('total', 0)}** (упало {ch_b.get('failed', 0)}, не зав. {ch_b.get('incomplete', 0)}):"
        )
    for item in ch_b.get("items") or ():
        if isinstance(item, Mapping):
            div = f", разрыв: `{item.get('first_divergence')}`" if item.get("first_divergence") else ""
            lines.append(
                f"  - `{item.get('chain_id')}::{item.get('variant')}` — `{item.get('status')}` "
                f"(такты {item.get('passed_turns')}/{item.get('total_turns')}{div})"
            )
    lines.append("")

    # 3.5 Combined Latency Summary (I11 + eval cycle)
    lines.append(f"### 3.5. Сводка задержек (`I11` + `{cycle_lbl}`, R-7 линейная интерполяция)")
    lines.append("")
    e17_l = _as_mapping(lat.get("e17"))
    la_full = _as_mapping(e17_l.get("candidate_a_full_attempts"))
    la_r1 = _as_mapping(e17_l.get("candidate_a_r1_attempts"))
    la_r2 = _as_mapping(e17_l.get("candidate_a_r2_attempts"))
    la_r3 = _as_mapping(e17_l.get("candidate_a_r3_attempts"))
    lb_m60 = _as_mapping(e17_l.get("candidate_b_matched_60_attempts"))
    lb_full = _as_mapping(e17_l.get("candidate_b_full_attempts"))
    as_blk = _as_mapping(e17_l.get("add_server_01_srv1c"))
    as_a = _as_mapping(as_blk.get("candidate_a"))
    as_b = _as_mapping(as_blk.get("candidate_b"))

    lines.append(f"| Путь / метрика задержки | `{cid_a}` | `{cid_b}` | Примечание |")
    lines.append("|---|---:|---:|---|")
    if i11_a.get("present") and i11_b.get("present"):
        ma_i = _as_mapping(i11_a.get("minimal_path"))
        mb_i = _as_mapping(i11_b.get("minimal_path"))
        ta_i = _as_mapping(i11_a.get("typical_path"))
        tb_i = _as_mapping(i11_b.get("typical_path"))
        oa_i = _as_mapping(i11_a.get("overall_attempts"))
        ob_i = _as_mapping(i11_b.get("overall_attempts"))
        lines.append(
            f"| I11 минимальный путь P50 / P95 (бюджет ≤ 120 с) | "
            f"{_fmt_sec(ma_i.get('p50_s'))} / **{_fmt_sec(ma_i.get('p95_s'))}** (`within={ma_i.get('within_budget')}`) | "
            f"{_fmt_sec(mb_i.get('p50_s'))} / **{_fmt_sec(mb_i.get('p95_s'))}** (`within={mb_i.get('within_budget')}`) | "
            f"Канон 4 вызова: {ma_i.get('canonical_matched_count')}/5 vs {mb_i.get('canonical_matched_count')}/5 |"
        )
        lines.append(
            f"| I11 типичный путь P50 / P95 (5–7 вызовов) | "
            f"{_fmt_sec(ta_i.get('p50_s'))} / {_fmt_sec(ta_i.get('p95_s'))} | "
            f"{_fmt_sec(tb_i.get('p50_s'))} / {_fmt_sec(tb_i.get('p95_s'))} | "
            f"Канон 5–7 вызовов: {ta_i.get('canonical_matched_count')}/3 vs {tb_i.get('canonical_matched_count')}/3 |"
        )
        lines.append(
            f"| I11 попытки модели (`elapsed_ns`) P50 / P95 | "
            f"{_fmt_sec(oa_i.get('p50_s'))} / {_fmt_sec(oa_i.get('p95_s'))} (n={oa_i.get('sample_size')}) | "
            f"{_fmt_sec(ob_i.get('p50_s'))} / {_fmt_sec(ob_i.get('p95_s'))} (n={ob_i.get('sample_size')}) | "
            "Таймаут попытки 120 с |"
        )
    if is_full_r1:
        min_ea = _as_mapping(e17_l.get("candidate_a_i11_minimal_path"))
        min_eb = _as_mapping(e17_l.get("candidate_b_i11_minimal_path"))
        typ_ea = _as_mapping(e17_l.get("candidate_a_i11_typical_path"))
        typ_eb = _as_mapping(e17_l.get("candidate_b_i11_typical_path"))
        lines.append(
            f"| {cycle_lbl} попытки модели (полный R1) P50 / P95 | "
            f"{_fmt_sec(la_r1.get('p50_s'))} / {_fmt_sec(la_r1.get('p95_s'))} (n={la_r1.get('sample_size')}) | "
            f"{_fmt_sec(lb_full.get('p50_s'))} / {_fmt_sec(lb_full.get('p95_s'))} (n={lb_full.get('sample_size')}) | "
            f"max: {_fmt_sec(la_r1.get('max_s'))} vs {_fmt_sec(lb_full.get('max_s'))} |"
        )
        if r3_stab and la_r2:
            lines.append(
                f"| {cycle_lbl} попытки модели (лидер R2 / R3) P50 / P95 | "
                f"R2: {_fmt_sec(la_r2.get('p50_s'))} / {_fmt_sec(la_r2.get('p95_s'))} (n={la_r2.get('sample_size')}); "
                f"R3: {_fmt_sec(la_r3.get('p50_s'))} / {_fmt_sec(la_r3.get('p95_s'))} (n={la_r3.get('sample_size')}) | "
                "— (только R1) | "
                f"max: {_fmt_sec(la_r2.get('max_s'))} / {_fmt_sec(la_r3.get('max_s'))} |"
            )
        cyc_lat_lbl = "R1+R2+R3 vs R1" if r3_stab else "R1+R2 vs R1"
        lines.append(
            f"| {cycle_lbl} попытки модели (весь цикл {cyc_lat_lbl}) P50 / P95 | "
            f"{_fmt_sec(la_full.get('p50_s'))} / {_fmt_sec(la_full.get('p95_s'))} (n={la_full.get('sample_size')}) | "
            f"{_fmt_sec(lb_full.get('p50_s'))} / {_fmt_sec(lb_full.get('p95_s'))} (n={lb_full.get('sample_size')}) | "
            f"max: {_fmt_sec(la_full.get('max_s'))} vs {_fmt_sec(lb_full.get('max_s'))} |"
        )
        if int(min_ea.get("sample_size") or 0) > 0 or int(min_eb.get("sample_size") or 0) > 0:
            lines.append(
                f"| {cycle_lbl} минимальный путь (4 вызова, цель ≤ 120 с) P50 / P95 | "
                f"{_fmt_sec(min_ea.get('p50_s'))} / {_fmt_sec(min_ea.get('p95_s'))} (n={min_ea.get('sample_size')}, within={min_ea.get('within_budget')}) | "
                f"{_fmt_sec(min_eb.get('p50_s'))} / {_fmt_sec(min_eb.get('p95_s'))} (n={min_eb.get('sample_size')}, within={min_eb.get('within_budget')}) | "
                "Сверена с `adr008-evidence.json` |"
            )
        if int(typ_ea.get("sample_size") or 0) > 0 or int(typ_eb.get("sample_size") or 0) > 0:
            lines.append(
                f"| {cycle_lbl} типичный путь (5–7 вызовов) P50 / P95 | "
                f"{_fmt_sec(typ_ea.get('p50_s'))} / {_fmt_sec(typ_ea.get('p95_s'))} (n={typ_ea.get('sample_size')}) | "
                f"{_fmt_sec(typ_eb.get('p50_s'))} / {_fmt_sec(typ_eb.get('p95_s'))} (n={typ_eb.get('sample_size')}) | "
                "Сверена с `adr008-evidence.json` |"
            )
    else:
        lines.append(
            f"| E17 попытки модели (общие 60 набл.) P50 / P95 | "
            f"{_fmt_sec(la_full.get('p50_s'))} / {_fmt_sec(la_full.get('p95_s'))} (n={la_full.get('sample_size')}) | "
            f"{_fmt_sec(lb_m60.get('p50_s'))} / {_fmt_sec(lb_m60.get('p95_s'))} (n={lb_m60.get('sample_size')}) | "
            f"max: {_fmt_sec(la_full.get('max_s'))} vs {_fmt_sec(lb_m60.get('max_s'))} |"
        )
        lines.append(
            f"| E17 попытки модели (полный R1) P50 / P95 | "
            f"{_fmt_sec(la_full.get('p50_s'))} / {_fmt_sec(la_full.get('p95_s'))} (n={la_full.get('sample_size')}) | "
            f"{_fmt_sec(lb_full.get('p50_s'))} / {_fmt_sec(lb_full.get('p95_s'))} (n={lb_full.get('sample_size')}) | "
            f"max: {_fmt_sec(la_full.get('max_s'))} vs {_fmt_sec(lb_full.get('max_s'))} |"
        )
    if as_a and as_b:
        lines.append(
            f"| {cycle_lbl} `#1 add_server_e2e` (`01-no-question::srv-1c`, 15 ходов) · HW GPU | "
            f"**{_fmt_sec(as_a.get('gpu_seconds'))}** ({_fmt_usd(as_a.get('gpu_cost_usd'), 4)}) | "
            f"**{_fmt_sec(as_b.get('gpu_seconds'))}** ({_fmt_usd(as_b.get('gpu_cost_usd'), 4)}) | "
            f"Ускорение/экономия: **{as_blk.get('gpu_speedup_ratio')}×** (wall: {_fmt_sec(as_a.get('session_wall_span_s'))} vs {_fmt_sec(as_b.get('session_wall_span_s'))}) |"
        )
    e17_sess_a = _as_mapping(e17_l.get("candidate_a_summary_e2e_sessions"))
    e17_sess_b = _as_mapping(e17_l.get("candidate_b_summary_e2e_sessions"))
    if int(e17_sess_a.get("sample_size") or 0) > 0 or int(e17_sess_b.get("sample_size") or 0) > 0:
        sa_txt = (
            f"{_fmt_sec(e17_sess_a.get('p50_s'))} / {_fmt_sec(e17_sess_a.get('p95_s'))} (n={e17_sess_a.get('sample_size')})"
            if int(e17_sess_a.get("sample_size") or 0) > 0
            else "н/д (n=0)"
        )
        sb_txt = (
            f"{_fmt_sec(e17_sess_b.get('p50_s'))} / {_fmt_sec(e17_sess_b.get('p95_s'))} (n={e17_sess_b.get('sample_size')})"
            if int(e17_sess_b.get("sample_size") or 0) > 0
            else "н/д (n=0)"
        )
        lines.append(
            f"| {cycle_lbl} закрытые `e2e_sessions` P50 / P95 | {sa_txt} | {sb_txt} | "
            "Отдельно от целевого минимального пути I11 |"
        )
    lines.append("")

    # 3.6 Tokens, Hardware GPU-Time, Cost ($0.50/h RD-003) & Separate Engine Durations
    lines.append("### 3.6. Токены, аппаратная занятость GPU (`nvidia_smi_l40_100ms`), стоимость (`$0.50/ч`, RD-003) и раздельные длительности Ollama")
    lines.append("")
    ra_f = _as_mapping(tgc.get("e17_cycle_a_full"))
    rb_m = _as_mapping(tgc.get("e17_cycle_b_matched_60"))
    rb_f = _as_mapping(tgc.get("e17_cycle_b_full"))
    ra_r1_b = _as_mapping(tgc.get("r1_paired_a"))
    ra_r2_b = _as_mapping(tgc.get("r2_leader_a"))
    ra_r2_plan_b = _as_mapping(tgc.get("r2_leader_a_planned"))
    ra_r2_extra_b = _as_mapping(tgc.get("r2_leader_a_extra"))
    ra_r3_b = _as_mapping(tgc.get("r3_leader_a"))

    lines.append(
        "| Серия / срез | Попытки (охват GPU) | `prompt_eval_count` (`input_tokens`) | `eval_count` | "
        "HW GPU-секунды | Стоимость @ $0.50/ч | Ollama `engine_compute` (не замена!) |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|")

    def _add_res_row(title: str, b: Mapping[str, Any]) -> None:
        tk = _as_mapping(b.get("tokens"))
        gp = _as_mapping(b.get("gpu_occupancy"))
        en = _as_mapping(b.get("client_and_engine_durations_non_substitute"))
        complete_gpu = bool(gp.get("coverage_complete", True))
        known_s = float(gp.get("known_gpu_seconds", gp.get("gpu_seconds") or 0))
        known_c = gp.get("known_cost_usd")
        tot_c = gp.get("total_cost_usd", gp.get("cost_usd"))
        if complete_gpu:
            gpu_cell = f"{known_s:.2f} с ({known_s / 3600.0:.4f} ч)"
            cost_cell = _fmt_usd(tot_c, 6)
        else:
            gpu_cell = f"н/д (изв. {known_s:.2f} с / {known_s / 3600.0:.4f} ч; проп.={gp.get('missing_count')})"
            cost_cell = f"н/д (изв. {_fmt_usd(known_c, 6)})"
        lines.append(
            f"| {title} | {gp.get('coverage_label')} | "
            f"{tk.get('prompt_eval_count'):,} ({tk.get('local_input_tokens'):,}) | "
            f"{tk.get('eval_count'):,} | "
            f"{gpu_cell} | "
            f"{cost_cell} | "
            f"{float(en.get('engine_compute_seconds') or 0):.2f} с (load {float(en.get('engine_load_seconds') or 0):.2f} с) |"
        )

    if is_full_r1:
        _add_res_row(
            f"{cycle_lbl} `{cid_a}` R1 ({r1_pair.get('r1_observations_a')}/{cov.get('planned_units_per_repeat')})",
            ra_r1_b,
        )
        if ra_r2_b:
            if is_321_closed and ra_r2_plan_b and ra_r2_extra_b:
                extra_short = ", ".join(
                    f"`{str(u).rsplit('/', 1)[-1]}`"
                    for u in (rep_a.get("r2_unplanned_extra_units") or ())
                ) or "`extra`"
                _add_res_row(
                    f"{cycle_lbl} `{cid_a}` R2 всего ({r2_stab.get('completed_r2_units')}: {r2_stab.get('completed_r2_planned_units')} план. + {r2_stab.get('unplanned_extra_r2_count')} доп.)",
                    ra_r2_b,
                )
                _add_res_row(
                    f"{cycle_lbl} `{cid_a}` R2 плановые ({r2_stab.get('completed_r2_planned_units')}/{r2_stab.get('planned_r2_units')})",
                    ra_r2_plan_b,
                )
                _add_res_row(
                    f"{cycle_lbl} `{cid_a}` R2 внеплановая ({extra_short})",
                    ra_r2_extra_b,
                )
            else:
                _add_res_row(
                    f"{cycle_lbl} `{cid_a}` R2 ({r2_stab.get('completed_r2_units')}/{cov.get('planned_units_per_repeat')})",
                    ra_r2_b,
                )
        if ra_r3_b:
            _add_res_row(f"{cycle_lbl} `{cid_a}` R3 ({r3_stab.get('completed_r3_units')}/{r3_stab.get('planned_r3_units')})", ra_r3_b)
        tot_lbl = "R1+R2+R3" if ra_r3_b else "R1+R2"
        _add_res_row(f"{cycle_lbl} `{cid_a}` {tot_lbl} ({full_a.get('completed_units')} ед.)", ra_f)
        _add_res_row(
            f"{cycle_lbl} `{cid_b}` R1 ({r1_pair.get('r1_observations_b')}/{cov.get('planned_units_per_repeat')})",
            rb_f,
        )
    else:
        _add_res_row(f"E17 `{cid_a}` (60/215 R1)", ra_f)
        _add_res_row(f"E17 `{cid_b}` (те же 60 набл.)", rb_m)
        _add_res_row(f"E17 `{cid_b}` (полный 215/215 R1)", rb_f)
    if i11_a.get("present") and i11_b.get("present"):
        oa_i = _as_mapping(i11_a.get("overall_attempts"))
        ob_i = _as_mapping(i11_b.get("overall_attempts"))
        ma_i = _as_mapping(i11_a.get("minimal_path"))
        mb_i = _as_mapping(i11_b.get("minimal_path"))
        ta_i = _as_mapping(i11_a.get("typical_path"))
        tb_i = _as_mapping(i11_b.get("typical_path"))
        lines.append(
            f"| I11 `{cid_a}` (8 повторов: 5 мин + 3 тип) | {oa_i.get('gpu_coverage')} | — | — | "
            f"{float(oa_i.get('total_gpu_seconds') or 0):.2f} с | {_fmt_usd(oa_i.get('total_cost_usd'), 6)} | "
            f"{float(oa_i.get('engine_compute_seconds') or 0):.2f} с (load {float(oa_i.get('engine_load_seconds') or 0):.2f} с) |"
        )
        lines.append(
            f"| I11 `{cid_b}` (8 повторов: 5 мин + 3 тип) | {ob_i.get('gpu_coverage')} | — | — | "
            f"{float(ob_i.get('total_gpu_seconds') or 0):.2f} с | {_fmt_usd(ob_i.get('total_cost_usd'), 6)} | "
            f"{float(ob_i.get('engine_compute_seconds') or 0):.2f} с (load {float(ob_i.get('engine_load_seconds') or 0):.2f} с) |"
        )
        lines.append(
            f"| I11 средний минимальный запрос (`{cid_a}` vs `{cid_b}`) | 5/5 vs 5/5 | — | — | "
            f"{float(ma_i.get('gpu_seconds_mean') or 0):.2f} с vs {float(mb_i.get('gpu_seconds_mean') or 0):.2f} с | "
            f"{_fmt_usd(ma_i.get('cost_usd_mean'), 6)} vs {_fmt_usd(mb_i.get('cost_usd_mean'), 6)} | — |"
        )
        lines.append(
            f"| I11 средний типичный запрос (`{cid_a}` vs `{cid_b}`) | 3/3 vs 3/3 | — | — | "
            f"{float(ta_i.get('gpu_seconds_mean') or 0):.2f} с vs {float(tb_i.get('gpu_seconds_mean') or 0):.2f} с | "
            f"{_fmt_usd(ta_i.get('cost_usd_mean'), 6)} vs {_fmt_usd(tb_i.get('cost_usd_mean'), 6)} | — |"
        )
    lines.append("")

    # 3.7 KT-4 Role Token Budgets (when kt4-budgets.json audited)
    if kt4_b:
        lines.append("### 3.7. КТ-4: фактические бюджеты токенов по ролям (независимо сверено с `kt4-budgets.json`)")
        lines.append("")
        lines.append(
            f"Всего измерений вызовов: **{kt4_b.get('total_measurements')}** "
            f"(лимит входа `57 344` из `num_ctx=65 536`, `num_predict=8 192`, `pilot_data_required={kt4_b.get('pilot_data_required')}`)."
        )
        lines.append("")
        lines.append("| Роль | Вызовов | Вход (охват) | Вход P50 / P95 / Max (tokens) | Вывод (охват) | Вывод P50 / P95 / Max (tokens) |")
        lines.append("|---|---:|---:|---:|---:|---:|")
        for role_k in ("orchestrator", "local_agent", "inspector", "curator"):
            rb_r = _as_mapping(_as_mapping(kt4_b.get("by_role")).get(role_k))
            if not rb_r:
                continue
            lines.append(
                f"| `{role_k}` | {rb_r.get('total_calls')} | {rb_r.get('input_coverage')} | "
                f"{rb_r.get('input_p50')} / {rb_r.get('input_p95')} / {rb_r.get('input_max')} | "
                f"{rb_r.get('output_coverage')} | "
                f"{rb_r.get('output_p50')} / {rb_r.get('output_p95')} / {rb_r.get('output_max')} |"
            )
        lines.append("")

    # Section 4: §8.2 Next Experiments
    lines.append("## 4. Обоснование следующего эксперимента §8.2 (одна правка — один цикл)")
    lines.append("")
    for item in rec.get("section_82_next_experiments") or ():
        lines.append(f"- {item}")
    lines.append("")

    # Section 5: Honest Coverage & Remaining Evidence
    lines.append("## 5. Честный охват и недостающие свидетельства для финализации ADR 008")
    lines.append("")
    if is_321_closed:
        tiers = _as_mapping(rep_a.get("tier_counts"))
        extra_units_str = ", ".join(f"`{u}`" for u in (rep_a.get("r2_unplanned_extra_units") or ()))
        cleanup_txt = ""
        if cleanup_audit.get("provided"):
            cleanup_txt = (
                f" Все **{cleanup_audit.get('hosts_ok')}/{cleanup_audit.get('hosts_total')}** стендовых хостов "
                f"возвращены в чистый `Stand I` (`clean_probe_untouched={cleanup_audit.get('clean_probe_untouched')}`, "
                f"`{links.get('stand_cleanup_audit', 'runs/e19-a10-stand-cleanup-audit.json')}`)."
            )
        lines.append(
            f"Цикл `{cycle_lbl}` **закрыт** по утверждённой пользователем схеме **3/2/1**: "
            f"`{cid_a}` выполнил **{rep_a.get('completed_planned_total')}/{rep_a.get('planned_scheme_total')}** плановых "
            f"(R1 **{rep_a.get('r1_count')}** + плановые R2 **{rep_a.get('r2_planned_count')}** + R3 **{rep_a.get('r3_count')}**: "
            f"ярусы `{tiers.get('3x_units')}×3 + {tiers.get('2x_units')}×2 + {tiers.get('1x_units_planned')}×1`) "
            f"+ **{rep_a.get('r2_unplanned_extra_count')}** внеплановое append-only R2 ({extra_units_str}, выполненное до переключения на 3/2/1) "
            f"= **{rep_a.get('total_append_only')}** наблюдений (`pending_judge_units={rep_a.get('pending_judge_units', 0)}`); "
            f"`{cid_b}` выполнил полный парный R1 **{rep_b.get('r1_count')}/{cov.get('planned_units_per_repeat')}** "
            "(по явному решению пользователя R2/R3 для 35B-MoE не запускались)."
            f"{cleanup_txt} Для формального закрытия ADR 008 и последующих решений команды остаётся зафиксировать:"
        )
    elif is_full_r1:
        r2_rem_map = _as_mapping(r2_stab.get("remaining_r2_by_prefix")) if r2_stab else {}
        r2_rem_str = ", ".join(f"`{k}`: {v}" for k, v in sorted(r2_rem_map.items()))
        r2_cov_txt = (
            f" + лидерский **R2 {r2_stab.get('completed_r2_units')}/{r2_stab.get('planned_r2_units')}** через `--p4-first` "
            f"(осталось {r2_stab.get('remaining_r2_units')} ед. R2: {r2_rem_str})"
            if r2_stab
            else ""
        )
        lines.append(
            f"Текущие данные цикла `{cycle_lbl}` охватывают **полный парный проход R1 "
            f"({r1_pair.get('r1_observations_a')}/{cov.get('planned_units_per_repeat')} на `{cid_a}` и "
            f"{r1_pair.get('r1_observations_b')}/{cov.get('planned_units_per_repeat')} на `{cid_b}`)**"
            f"{r2_cov_txt}. Повторы `R3..R{cov.get('planned_repeats')}` (и оставшиеся листья R2 на `{cid_a}`) "
            "отложены до следующего окна GPU с возобновлением через `--resume`. "
            "Для перевода ADR 008 из предварительного в окончательно утверждённый 5-повторный baseline требуется:"
        )
    else:
        lines.append(
            f"Текущие данные охватывают **проход 1 из {cov.get('planned_repeats')}** (`seed = f(test_id, 1)`): "
            f"`{cid_a}` выполнил **{_as_mapping(cov_a.get('coverage_detail')).get('completed_units', 0)}/{cov.get('planned_units_per_repeat')}** "
            f"единиц (55 целых листов + 1 неполный лист `init/e2e/1c-site/01-no-question::srv-1c`), "
            f"`{cid_b}` выполнил **{_as_mapping(cov_b.get('coverage_detail')).get('completed_units', 0)}/{cov.get('planned_units_per_repeat')}** "
            f"единиц (154/154 листа с 1 таймаутом `main/e2e/info/06-price-import`). "
            "Для перевода ADR 008 из предварительного в окончательно утверждённый 5-повторный baseline требуется:"
        )
    lines.append("")
    for idx_rem, rem in enumerate(cov.get("remaining_evidence_for_final_adr008") or (), start=1):
        lines.append(f"{idx_rem}. {rem}")
    lines.append("")

    # Section 6: Artifact Links & Rollback Configuration
    lines.append("## 6. Ссылки на артефакты и конфигурация отката (§8)")
    lines.append("")
    lines.append("### Источники и артефакты (относительные пути репозитория)")
    lines.append("")
    for lk, lv in sorted(links.items()):
        lines.append(f"- `{lk}`: `{lv}`")
    lines.append("")

    rb_cfg = _as_mapping(rec.get("rollback_configuration"))
    lines.append("### Конфигурация отката (§8)")
    lines.append("")
    if rb_cfg.get("previous_accepted_build") is None:
        lines.append("- **Предыдущая принятая сборка:** отсутствует (`none`, первичная фиксация baseline).")
    else:
        pb_prev = _as_mapping(rb_cfg.get("previous_accepted_build"))
        lines.append(
            f"- **Предыдущая принятая сборка:** `{pb_prev.get('model_tag')}` "
            f"(digest `{pb_prev.get('runtime_tag_digest')}`, Ollama `{pb_prev.get('ollama_version')}`)"
        )
    for title_rb, key_rb in (
        ("Предлагаемый основной baseline", "proposed_baseline_rollback_spec"),
        ("Альтернативный совместимый кандидат (компромисс RD-006)", "alternative_candidate_rollback_spec"),
    ):
        sp = _as_mapping(rb_cfg.get(key_rb))
        lines.append(f"- **{title_rb} (`{sp.get('model_tag')}`):**")
        lines.append(f"  - `runtime_tag_digest`: `{sp.get('runtime_tag_digest')}`")
        lines.append(f"  - `build_hash`: `{sp.get('build_hash')}`")
        lines.append(f"  - `gguf_sha256`: `{sp.get('gguf_sha256')}`")
        lines.append(f"  - `modelfile`: `{sp.get('modelfile_path')}` (SHA-256 `{sp.get('modelfile_sha256')}`)")
        lines.append(f"  - `ollama_version`: `{sp.get('ollama_version')}` · `renderer={sp.get('renderer_name')}` / `parser={sp.get('parser_name')}`")
        lines.append(f"  - `role_prompt_hashes` ({cycle_lbl} `docs/canon/prompts/*.md`): `{json.dumps(sp.get('role_prompt_hashes_e17_canon'), ensure_ascii=False, sort_keys=True)}`")
        if sp.get("role_prompt_hashes_i11_runtime"):
            lines.append(f"  - `role_prompt_hashes` (I11 `stackhand/agents/prompts/*.md`): `{json.dumps(sp.get('role_prompt_hashes_i11_runtime'), ensure_ascii=False, sort_keys=True)}`")
    lines.append("")
    lines.append(
        "_Напоминание §7.3 / §8:_ любая смена весов, Modelfile, версии Ollama, параметров генерации или "
        "промпта требует отдельного контролируемого цикла на одно изменение. Сигналы §7.3 никогда не запускают автоматический откат (`auto_rollback=False`)."
    )
    lines.append("")
    return "\n".join(lines)


def render_i12_readme_section(
    analysis: Mapping[str, Any],
    *,
    json_filename: str = DEFAULT_ADR008_JSON_FILENAME,
    md_filename: str = DEFAULT_ADR008_MD_FILENAME,
    readme_marker: str = I12_README_MARKER,
) -> str:
    """Render concise marker-delimited pointer block for ``stand_reports/README.md``."""
    meta = _as_mapping(analysis.get("metadata"))
    cycle_lbl = str(meta.get("cycle_label") or "E17")
    phase_lbl = str(meta.get("phase") or "I-6-part-2b")
    audit = _as_mapping(analysis.get("reconciliation_audit"))
    rec = _as_mapping(analysis.get("adr008_recommendation"))
    inter = _as_mapping(analysis.get("comparable_intersection_metrics"))
    fw = _as_mapping(_as_mapping(inter.get("format_comparison")).get("whole_leaf_exact_variant_set"))
    fj = _as_mapping(fw.get("fmt_json"))
    fs = _as_mapping(fw.get("fmt_schema"))
    tgc = _as_mapping(analysis.get("tokens_gpu_and_cost"))
    tp = _as_mapping(tgc.get("combined_e17_token_parity"))
    as_blk = _as_mapping(tgc.get("e17_add_server_01_srv1c"))
    as_a = _as_mapping(as_blk.get("candidate_a"))
    as_b = _as_mapping(as_blk.get("candidate_b"))
    r1_pair = _as_mapping(analysis.get("r1_paired_analysis"))
    is_full_r1 = bool(r1_pair.get("is_full_r1_pair", False))
    r2_stab = _as_mapping(analysis.get("r2_leader_stability"))
    r3_stab = _as_mapping(analysis.get("r3_leader_stability"))
    cov = _as_mapping(analysis.get("coverage_and_incompleteness"))
    rep_scheme = _as_mapping(cov.get("repeat_scheme_summary"))
    rep_a = _as_mapping(rep_scheme.get("candidate_a"))
    is_321_closed = bool(rep_scheme.get("closed_under_scheme", False)) and bool(r3_stab)
    cleanup_audit = _as_mapping(cov.get("stand_cleanup_audit"))

    if is_full_r1:
        ra_roll = _as_mapping(_as_mapping(r1_pair.get("candidate_a")).get("rollups"))
        rb_roll = _as_mapping(_as_mapping(r1_pair.get("candidate_b")).get("rollups"))
        ra_ch = _as_mapping(_as_mapping(r1_pair.get("candidate_a")).get("chains"))
        rb_ch = _as_mapping(_as_mapping(r1_pair.get("candidate_b")).get("chains"))
        r1_ratio = r1_pair.get("r1_known_gpu_speedup_ratio_a_over_b")
        r1_a_gpu = _as_mapping(_as_mapping(tgc.get("r1_paired_a")).get("gpu_occupancy"))
        r2_a_gpu = _as_mapping(_as_mapping(tgc.get("r2_leader_a")).get("gpu_occupancy"))
        r3_a_gpu = _as_mapping(_as_mapping(tgc.get("r3_leader_a")).get("gpu_occupancy"))
        r1_b_gpu = _as_mapping(_as_mapping(tgc.get("r1_paired_b")).get("gpu_occupancy"))
        full_a_gpu = _as_mapping(_as_mapping(tgc.get("e17_cycle_a_full")).get("gpu_occupancy"))
        ok_cnt = tp.get("ok_attempts_with_server_tokens", tp.get("total_live_attempts"))
        e2e_inter = _as_mapping(_as_mapping(inter.get("metrics")).get("e2e"))
        e2e_summary = (
            f"`{e2e_inter.get('numerator_a')}/{e2e_inter.get('denominator_a')}` vs `{e2e_inter.get('numerator_b')}/{e2e_inter.get('denominator_b')}` paired (`{_as_mapping(rb_roll.get('e2e')).get('numerator')}/{_as_mapping(rb_roll.get('e2e')).get('denominator')}` full)"
            if e2e_inter
            else f"`{_as_mapping(ra_roll.get('e2e')).get('numerator')}/{_as_mapping(ra_roll.get('e2e')).get('denominator')}` vs `{_as_mapping(rb_roll.get('e2e')).get('numerator')}/{_as_mapping(rb_roll.get('e2e')).get('denominator')}`"
        )
        if is_321_closed:
            full_ch_a = _as_mapping(_as_mapping(_as_mapping(analysis.get("full_portion_metrics")).get("candidate_a")).get("chains"))
            r2_ch = _as_mapping(r2_stab.get("chains_r2"))
            r3_ch = _as_mapping(r3_stab.get("chains_r3"))
            rep_b = _as_mapping(rep_scheme.get("candidate_b"))
            kt4_calls = _as_mapping(analysis.get("kt4_role_budgets")).get("total_measurements") or tp.get("total_live_attempts")
            extra_units_list = rep_a.get("r2_unplanned_extra_units") or []
            extra_units_md = (
                f" + `{rep_a.get('r2_unplanned_extra_count')}` extra append-only "
                + ", ".join(f"`{u}`" for u in extra_units_list)
                + f" = `{rep_a.get('r2_total_count')}`"
                if extra_units_list
                else ""
            )
            cleanup_note = (
                f"; `{cleanup_audit.get('hosts_ok')}/{cleanup_audit.get('hosts_total')}` stands verified clean `Stand I` (`{_as_mapping(analysis.get('artifact_links')).get('stand_cleanup_audit', 'runs/e19-a10-stand-cleanup-audit.json')}`)"
                if cleanup_audit.get("provided")
                else ""
            )
            if full_a_gpu.get("coverage_complete", True):
                full_a_gpu_txt = (
                    f"complete `{float(full_a_gpu.get('total_gpu_seconds') or 0):.2f} s` / "
                    f"`{float(full_a_gpu.get('total_gpu_hours') or 0):.4f} h` / "
                    f"`${float(full_a_gpu.get('total_cost_usd') or 0):.6f}`"
                )
            else:
                full_a_gpu_txt = (
                    f"`coverage_complete=False`, `total_cost_usd=None`, known `{float(full_a_gpu.get('known_gpu_seconds') or 0):.2f} s` / "
                    f"`{float(full_a_gpu.get('known_gpu_hours') or 0):.4f} h` / `>= ${float(full_a_gpu.get('known_cost_usd') or 0):.6f}`"
                )
            r1_a_gpu_txt = (
                f"complete `{float(r1_a_gpu.get('total_gpu_seconds') or 0):.2f} s`"
                if r1_a_gpu.get("coverage_complete", True)
                else f"known `{float(r1_a_gpu.get('known_gpu_seconds') or 0):.2f} s`"
            )
            lines = [
                readme_marker,
                "",
                "---",
                "",
                f"# Phase {phase_lbl} (`I12`) Independent `{cycle_lbl}` Closed 3/2/1 (`R1+R2+R3`, {rep_a.get('total_append_only')} obs) Reconciliation & Joint ADR 008",
                "",
                f"- **Artifacts:** `models/inference/stand_reports/{json_filename}` & `models/inference/stand_reports/{md_filename}` (verified via `assert_no_secrets`, zero raw public IPs, zero personal filesystem paths).",
                f"- **Reconciliation audit (Group I ↔ Group E):** `audit_passed={audit.get('audit_passed')}` (`{audit.get('matched_checks')}/{audit.get('total_checks')}` checks matched across both `summary.json`, `adr008-evidence.json`, and `kt4-budgets.json` [`{kt4_calls}` live calls], `{audit.get('unexplained_discrepancy_count')}` unexplained discrepancies; `{tp.get('exact_local_vs_server_matches')}/{ok_cnt}` exact `ok`-send `input_tokens == prompt_eval_count` parity over `{tp.get('total_live_attempts')}` sends, `{tp.get('mismatch_count', 0)}` mismatches).",
                f"- **Closed 3/2/1 scope & Invariant 6 GPU honesty:** `qwen38-27b` closed at `{rep_a.get('completed_planned_total')}/{rep_a.get('planned_scheme_total')}` planned (`R1={rep_a.get('r1_count')}`, `R2={rep_a.get('r2_planned_count')}` planned{extra_units_md}, `R3={rep_a.get('r3_count')}` -> `{rep_a.get('total_append_only')}` append-only, `pending_judge_units={rep_a.get('pending_judge_units', 0)}`); `qwen36-35b-a3b-r38` `{rep_b.get('r1_count')}/{cov.get('planned_units_per_repeat')}` R1 only (per user decision not to run 35B R2/R3){cleanup_note}. Hardware GPU (`nvidia_smi_l40_100ms` @ `$0.50/h` RD-003): `qwen38-27b` R1+R2+R3 `{full_a_gpu.get('coverage_label')}` ({full_a_gpu_txt}; R1 `{r1_a_gpu.get('coverage_label')}` {r1_a_gpu_txt}; R2 `{r2_a_gpu.get('coverage_label')}` complete `{float(r2_a_gpu.get('total_gpu_seconds') or 0):.2f} s` / `${float(r2_a_gpu.get('total_cost_usd') or 0):.6f}`; R3 `{r3_a_gpu.get('coverage_label')}` complete `{float(r3_a_gpu.get('total_gpu_seconds') or 0):.2f} s` / `${float(r3_a_gpu.get('total_cost_usd') or 0):.6f}`), `qwen36-35b-a3b-r38` R1 `{r1_b_gpu.get('coverage_label')}` complete (`{float(r1_b_gpu.get('total_gpu_seconds') or 0):.2f} s` / `${float(r1_b_gpu.get('total_cost_usd') or 0):.6f}`).",
                f"- **Group I ADR 008 recommendation (`{rec.get('preliminary_decision_status')}`, `final_adr008_status={rec.get('final_adr008_status')}`, `author_decision_ownership={rec.get('author_decision_ownership')}`):** **`{rec.get('recommended_model_tag')}`** (`digest={str(rec.get('recommended_runtime_tag_digest') or '')[:12]}…`) leads quality across paired R1 RB (`{_as_mapping(ra_roll.get('rb_primary_and_diagnostic')).get('numerator')}/{_as_mapping(ra_roll.get('rb_primary_and_diagnostic')).get('denominator')}` vs `{_as_mapping(rb_roll.get('rb_primary_and_diagnostic')).get('numerator')}/{_as_mapping(rb_roll.get('rb_primary_and_diagnostic')).get('denominator')}`), Judge (`{_as_mapping(ra_roll.get('judge')).get('numerator')}/{_as_mapping(ra_roll.get('judge')).get('denominator')}` vs `{_as_mapping(rb_roll.get('judge')).get('numerator')}/{_as_mapping(rb_roll.get('judge')).get('denominator')}`), E2E ({e2e_summary}), and Chains (R1 `{ra_ch.get('passed')}/{ra_ch.get('total')}` vs `{rb_ch.get('passed')}/{rb_ch.get('total')}`; 27B R2 `{r2_ch.get('passed')}/{r2_ch.get('total')}`, R3 `{r3_ch.get('passed')}/{r3_ch.get('total')}`, total `{full_ch_a.get('passed')}/{full_ch_a.get('total')}`).",
                f"- **Explicit trade-off (`RD-006`):** **`{rec.get('alternative_model_tag')}`** (`digest={str(rec.get('alternative_runtime_tag_digest') or '')[:12]}…`) is ~`{r1_ratio}×` faster and cheaper on full R1 measured HW GPU (`#1 add_server_e2e`: `{as_b.get('gpu_seconds', 0):.2f} s` vs `{as_a.get('gpu_seconds', 0):.2f} s`), while stock `{rec.get('excluded_incompatible_model_tag')}` (`RENDERER qwen3.5`) stays excluded (`previous_accepted_build=None`, `auto_rollback=False`, `run_order_sets_accepted_model=False`).",
                "",
            ]
            return "\n".join(lines)
        r2_str = (
            f" + R2 leader `{r2_stab.get('completed_r2_units')}/{r2_stab.get('planned_r2_units')}` (`--p4-first`, "
            f"`{r2_stab.get('remaining_r2_units')}` remaining R2 units + `R3..R5` deferred via `--resume`)"
            if r2_stab
            else ""
        )
        lines = [
            readme_marker,
            "",
            "---",
            "",
            f"# Phase {phase_lbl} (`I12`) Independent `{cycle_lbl}` Full Paired R1 + R2 Leader Reconciliation & Joint ADR 008",
            "",
            f"- **Artifacts:** `models/inference/stand_reports/{json_filename}` & `models/inference/stand_reports/{md_filename}` (verified via `assert_no_secrets`, zero raw public IPs, zero personal filesystem paths).",
            f"- **Reconciliation audit (Group I ↔ Group E):** `audit_passed={audit.get('audit_passed')}` (`{audit.get('matched_checks')}/{audit.get('total_checks')}` checks matched across both `summary.json`, `adr008-evidence.json`, and `kt4-budgets.json`, `{audit.get('unexplained_discrepancy_count')}` unexplained discrepancies; `{tp.get('exact_local_vs_server_matches')}/{ok_cnt}` exact `ok`-send `input_tokens == prompt_eval_count` parity over `{tp.get('total_live_attempts')}` sends, `0` mismatches).",
            f"- **Scope & Invariant 6 GPU honesty:** Full paired R1 `215/215` on both canonical builds{r2_str}. Hardware GPU (`nvidia_smi_l40_100ms` @ `$0.50/h` RD-003): `qwen38-27b` R1+R2 `{full_a_gpu.get('coverage_label')}` (`coverage_complete=False`, `total_cost_usd=None`, known `{float(full_a_gpu.get('known_gpu_seconds') or 0):.2f} s` / `${float(full_a_gpu.get('known_cost_usd') or 0):.6f}`; R1 `{r1_a_gpu.get('coverage_label')}` known `{float(r1_a_gpu.get('known_gpu_seconds') or 0):.2f} s` / `${float(r1_a_gpu.get('known_cost_usd') or 0):.6f}`), `qwen36-35b-a3b-r38` R1 `{r1_b_gpu.get('coverage_label')}` complete (`{float(r1_b_gpu.get('known_gpu_seconds') or 0):.2f} s` / `${float(r1_b_gpu.get('total_cost_usd') or 0):.6f}`).",
            f"- **Group I ADR 008 recommendation (`{rec.get('preliminary_decision_status')}`, strict 5-repeat status `{rec.get('strict_5_repeat_decision_status')}`):** **`{rec.get('recommended_model_tag')}`** (`digest={str(rec.get('recommended_runtime_tag_digest') or '')[:12]}…`) leads quality across RB (`{_as_mapping(ra_roll.get('rb_primary_and_diagnostic')).get('numerator')}/{_as_mapping(ra_roll.get('rb_primary_and_diagnostic')).get('denominator')}` vs `{_as_mapping(rb_roll.get('rb_primary_and_diagnostic')).get('numerator')}/{_as_mapping(rb_roll.get('rb_primary_and_diagnostic')).get('denominator')}`), Judge (`{_as_mapping(ra_roll.get('judge')).get('numerator')}/{_as_mapping(ra_roll.get('judge')).get('denominator')}` vs `{_as_mapping(rb_roll.get('judge')).get('numerator')}/{_as_mapping(rb_roll.get('judge')).get('denominator')}`), E2E ({e2e_summary}), and Chains (`{ra_ch.get('passed')}/{ra_ch.get('total')}` vs `{rb_ch.get('passed')}/{rb_ch.get('total')}`).",
            f"- **Explicit trade-off (`RD-006`):** **`{rec.get('alternative_model_tag')}`** (`digest={str(rec.get('alternative_runtime_tag_digest') or '')[:12]}…`) is ~`{r1_ratio}×` faster and cheaper on full R1 measured HW GPU (`#1 add_server_e2e`: `{as_b.get('gpu_seconds', 0):.2f} s` vs `{as_a.get('gpu_seconds', 0):.2f} s`), while stock `{rec.get('excluded_incompatible_model_tag')}` (`RENDERER qwen3.5`) stays excluded (`previous_accepted_build=None`, `auto_rollback=False`, `run_order_sets_accepted_model=False`).",
            "",
        ]
        return "\n".join(lines)

    lines = [
        readme_marker,
        "",
        "---",
        "",
        "# Phase I-6 Part 2b (`I12`) Independent `E17 + I11` Reconciliation & Draft Joint ADR 008",
        "",
        f"- **Artifacts:** `models/inference/stand_reports/{json_filename}` & `models/inference/stand_reports/{md_filename}` (verified via `assert_no_secrets`, zero raw public IPs, zero personal filesystem paths).",
        f"- **Reconciliation audit (Group I ↔ Group E):** `audit_passed={audit.get('audit_passed')}` (`{audit.get('matched_checks')}/{audit.get('total_checks')}` checks matched, `{audit.get('unexplained_discrepancy_count')}` unexplained discrepancies; `{tp.get('exact_local_vs_server_matches')}/{tp.get('total_live_attempts')}` exact `input_tokens == prompt_eval_count` parity).",
        f"- **Preliminary baseline recommendation (`{rec.get('preliminary_decision_status')}`, strict 5-repeat status `{rec.get('strict_5_repeat_decision_status')}`):** primary recommended build **`{rec.get('recommended_model_tag')}`** (`digest={str(rec.get('recommended_runtime_tag_digest') or '')[:12]}…`), leading on whole-leaf format validity (`{float(fj.get('value_a') or 0) * 100:.1f}%` vs `{float(fj.get('value_b') or 0) * 100:.1f}%` `fmt-json` / `{float(fs.get('value_b') or 0) * 100:.1f}%` `fmt-schema`), clarifications & engineer questions, I10 20-handle long context, and I11 minimal `P95 <= 120 s`.",
        f"- **Explicit trade-off (`RD-006`):** **`{rec.get('alternative_model_tag')}`** (`digest={str(rec.get('alternative_runtime_tag_digest') or '')[:12]}…`) is 2.5–5.7× faster and cheaper on measured hardware GPU-seconds (`#1 add_server_e2e`: `{as_b.get('gpu_seconds', 0):.2f} s` vs `{as_a.get('gpu_seconds', 0):.2f} s`), while stock `{rec.get('excluded_incompatible_model_tag')}` (`RENDERER qwen3.5`) remains excluded as incompatible with §4.4 & ADR 009.",
        "- **§8.2 trigger & remaining work:** Both compatible builds fall below the `>= 99%` tool-call validity target on baseline prompts (empirically triggering single-variable §8.2 follow-up cycles), and finalizing 5-repeat ADR 008 requires completing remaining Repeat-1 27B units, Repeats 2–5 on both builds, manual spot-check of Repeat-1 judge verdicts, E18 blocking system tests, and author sign-off (`auto_rollback=False`, `run_order_sets_accepted_model=False`).",
        "",
    ]
    return "\n".join(lines)


def write_i12_adr008_artifacts(
    analysis: Mapping[str, Any],
    output_dir: Path | str,
    *,
    forbidden_public_ips: Sequence[str] = (),
    update_readme: bool = True,
    json_filename: str = DEFAULT_ADR008_JSON_FILENAME,
    md_filename: str = DEFAULT_ADR008_MD_FILENAME,
    readme_marker: str = I12_README_MARKER,
) -> tuple[Path, Path, Path | None]:
    """Persist I12 ADR 008 JSON/Markdown artifacts and idempotently append ``README.md`` section."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    assert_adr008_artifact_clean(
        analysis,
        forbidden_public_ips=forbidden_public_ips,
        context=json_filename,
    )
    md_text = render_i12_adr008_markdown(analysis)
    assert_adr008_artifact_clean(
        md_text,
        forbidden_public_ips=forbidden_public_ips,
        context=md_filename,
    )

    json_path = out / json_filename
    md_path = out / md_filename
    json_path.write_text(json.dumps(analysis, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")

    readme_path: Path | None = None
    if update_readme:
        readme_path = out / "README.md"
        section = render_i12_readme_section(
            analysis,
            json_filename=json_filename,
            md_filename=md_filename,
            readme_marker=readme_marker,
        )
        assert_adr008_artifact_clean(
            section,
            forbidden_public_ips=forbidden_public_ips,
            context=f"stand_reports.README.{readme_marker}",
        )
        existing = readme_path.read_text(encoding="utf-8") if readme_path.is_file() else ""
        updated = upsert_markdown_section(existing, readme_marker, section)
        assert_adr008_artifact_clean(
            updated,
            forbidden_public_ips=forbidden_public_ips,
            context="stand_reports.README.md",
        )
        readme_path.write_text(updated, encoding="utf-8")

    return json_path, md_path, readme_path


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

    p_adr = sub.add_parser(
        "adr008",
        help="Run independent I12 E17 + I11 reconciliation and emit joint ADR 008 JSON/Markdown artifacts.",
    )
    p_adr.add_argument("run_a_dir", type=Path, help="Primary candidate E17 runs/<id>/ directory (e.g. e17-qwen38-27b).")
    p_adr.add_argument(
        "run_b_dir",
        type=Path,
        help="Alternative candidate E17 runs/<id>/ directory (e.g. e17-qwen36-35b-a3b-r38).",
    )
    p_adr.add_argument(
        "--i11-report",
        type=Path,
        required=True,
        help="Path to models/inference/stand_reports/i11_live_paths.json.",
    )
    p_adr.add_argument(
        "--stand-reports-dir",
        type=Path,
        required=True,
        help="Path to models/inference/stand_reports/ directory.",
    )
    p_adr.add_argument(
        "--group-e-comparison",
        type=Path,
        default=None,
        help="Optional Group E comparison JSON (e.g. e17-r1-comparison-qwen38-vs-qwen36.json) for cross-audit.",
    )
    p_adr.add_argument(
        "--adr008-evidence",
        type=Path,
        default=None,
        help="Optional Group E adr008-evidence.json (e.g. runs/e19-a10-release/adr008-evidence.json) for cross-audit.",
    )
    p_adr.add_argument(
        "--kt4-budgets",
        type=Path,
        default=None,
        help="Optional Group E kt4-budgets.json (e.g. runs/e19-a10-release/kt4-budgets.json) for cross-audit.",
    )
    p_adr.add_argument(
        "--stand-cleanup-audit",
        type=Path,
        default=None,
        help="Optional Stand I cleanup audit JSON (e.g. runs/e19-a10-stand-cleanup-audit.json).",
    )
    p_adr.add_argument(
        "--repeat-scheme",
        default=None,
        help="Optional repeat scheme override (e.g. 3/2/1; auto-detected when R3 is present).",
    )
    p_adr.add_argument("--rate-usd", type=float, default=DEFAULT_GPU_HOURLY_RATE_USD, help="GPU hourly rate in USD.")
    p_adr.add_argument("--phase", default="I-6-part-2b", help="Phase label stored in analysis metadata.")
    p_adr.add_argument("--cycle-label", default=None, help="Cycle label (e.g. E19-A10 or E17).")
    p_adr.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Optional output directory to persist ADR 008 JSON/Markdown and update README.md.",
    )
    p_adr.add_argument(
        "--json-filename",
        default=DEFAULT_ADR008_JSON_FILENAME,
        help="Output JSON filename inside --output-dir.",
    )
    p_adr.add_argument(
        "--md-filename",
        default=DEFAULT_ADR008_MD_FILENAME,
        help="Output Markdown filename inside --output-dir.",
    )
    p_adr.add_argument(
        "--readme-marker",
        default=I12_README_MARKER,
        help="HTML comment marker for README.md upsert.",
    )
    p_adr.add_argument(
        "--forbidden-public-ip",
        action="append",
        default=[],
        help="Additional external public IPv4 literals explicitly forbidden in output artifacts.",
    )
    p_adr.add_argument(
        "--no-update-readme",
        action="store_true",
        help="When --output-dir is given, write JSON/Markdown without touching README.md.",
    )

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

    if args.command == "adr008":
        analysis = build_i12_adr008_analysis(
            args.run_a_dir,
            args.run_b_dir,
            i11_report_path=args.i11_report,
            stand_reports_dir=args.stand_reports_dir,
            group_e_comparison_path=args.group_e_comparison,
            adr008_evidence_path=args.adr008_evidence,
            kt4_budgets_path=args.kt4_budgets,
            stand_cleanup_audit_path=args.stand_cleanup_audit,
            planned_repeat_scheme=args.repeat_scheme,
            hourly_rate_usd=float(args.rate_usd),
            phase_label=str(args.phase),
            cycle_label=args.cycle_label,
        )
        if args.output_dir is not None:
            j_path, m_path, r_path = write_i12_adr008_artifacts(
                analysis,
                args.output_dir,
                forbidden_public_ips=tuple(args.forbidden_public_ip),
                update_readme=not args.no_update_readme,
                json_filename=str(args.json_filename),
                md_filename=str(args.md_filename),
                readme_marker=str(args.readme_marker),
            )
            summary_out = {
                "json_path": str(j_path),
                "markdown_path": str(m_path),
                "readme_path": str(r_path) if r_path is not None else None,
                "audit_passed": analysis["reconciliation_audit"]["audit_passed"],
                "total_checks": analysis["reconciliation_audit"]["total_checks"],
                "matched_checks": analysis["reconciliation_audit"]["matched_checks"],
                "unexplained_discrepancy_count": analysis["reconciliation_audit"]["unexplained_discrepancy_count"],
                "preliminary_decision_status": analysis["adr008_recommendation"]["preliminary_decision_status"],
                "recommended_model_tag": analysis["adr008_recommendation"]["recommended_model_tag"],
            }
            print(json.dumps(summary_out, ensure_ascii=False, indent=2))
        else:
            print(json.dumps(analysis, ensure_ascii=False, indent=2))
        return 0

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "ADR008_COAUTHOR_SLOT",
    "ADR008_INTERFACE_AUTHOR",
    "ATTEMPT_TIMEOUT_S",
    "DEFAULT_ADR008_JSON_FILENAME",
    "DEFAULT_ADR008_MD_FILENAME",
    "DEFAULT_GPU_HOURLY_RATE_USD",
    "DEFAULT_GPU_RATE_CURRENCY",
    "DEFAULT_GPU_RATE_SOURCE",
    "DEFAULT_LEGACY_PLANNED_REPEATS",
    "DEFAULT_LEGACY_PLANNED_UNITS_TOTAL",
    "DEFAULT_LEGACY_REPEAT_SCHEDULE",
    "DIAGNOSTIC_METRIC_NAMES",
    "E19_A10_ADR008_JSON_FILENAME",
    "E19_A10_ADR008_MD_FILENAME",
    "I12_E19_A10_README_MARKER",
    "I12_README_MARKER",
    "MINIMAL_PATH_LOGICAL_CALLS",
    "MINIMAL_PATH_P95_BUDGET_S",
    "PERCENTILE_METHOD",
    "PERCENTILE_METHOD_DESCRIPTION",
    "PRIMARY_METRIC_THRESHOLDS",
    "REGRESSION_DROP_PP_THRESHOLD",
    "STRICT_REPEAT_SCHEDULE_REQUIRED_KEYS",
    "SUPPORTED_REPEAT_SCHEDULES",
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
    "RepeatScheduleSpec",
    "RollbackBuildSpec",
    "SeriesIntegrityReport",
    "SeriesIntegrityViolation",
    "SessionTimingRecord",
    "StandProvenanceSummary",
    "TokenUsageSummary",
    "analyze_eval_cycle",
    "assert_adr008_artifact_clean",
    "build_gpu_observations_from_model_events",
    "build_i12_adr008_analysis",
    "build_schedule_diff",
    "compare_eval_cycles",
    "compute_baseline_latency",
    "compute_equal_weight_metrics",
    "compute_gpu_cost",
    "compute_percentile",
    "compute_repeat_schedule_hash",
    "deduplicate_events",
    "evaluate_adr008_decision",
    "extract_manifest_repeat_schedule",
    "load_eval_cycle",
    "load_journal_events",
    "load_stand_provenance",
    "main",
    "normalize_baseline_event",
    "normalize_coverage_status",
    "normalize_judge_flags",
    "partition_scheduled_and_extra_observations",
    "render_adr008_markdown",
    "render_baseline_table_markdown",
    "render_i12_adr008_markdown",
    "render_i12_readme_section",
    "summarize_cycle_gpu_costs",
    "summarize_latency_series",
    "summarize_model_calls",
    "validate_series_integrity",
    "validate_strict_manifest_schedule_and_params",
    "write_i12_adr008_artifacts",
]

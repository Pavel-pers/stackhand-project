"""Event normalization, deduplication, and model-call/format accounting (Subsystem A)."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from ._common import (
    _FORMAT_JSON_FAILURE_REASONS,
    _FORMAT_SCHEMA_FAILURE_REASONS,
    _QUOTA_REJECTION_REASONS,
    _canonical_json,
    _is_non_neg_int,
    _normalize_utc_str,
    _optional_str,
)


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


def physical_attempt_key(ev: BaselineEvent) -> str:
    """Derive deterministic physical attempt identity key anchored on ``(scope_kind, scope_id, model_call_id, attempt_no)``."""
    attempt_no = ev.attempt_no if ev.attempt_no is not None else 1
    if ev.model_call_id:
        return f"{ev.scope_kind}:{ev.scope_id}:{ev.model_call_id}:a{attempt_no}"
    attempt_id = _optional_str(ev.payload.get("attempt_id"))
    if attempt_id is not None:
        return f"{ev.scope_kind}:{ev.scope_id}:attempt:{attempt_id}"
    return f"{ev.scope_kind}:{ev.scope_id}:{ev.event_id}:a{attempt_no}"


def is_pending_judge_record(rec: Mapping[str, Any]) -> bool:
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


def aggregate_statuses_mandatory(statuses: Sequence[str]) -> Literal["pass", "fail", "incomplete"]:
    if not statuses:
        return "incomplete"
    if any(s == "fail" for s in statuses):
        return "fail"
    if any(s == "incomplete" for s in statuses):
        return "incomplete"
    return "pass"


def extract_events_from_records(records: Sequence[Mapping[str, Any]]) -> list[BaselineEvent]:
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


__all__ = [
    "BaselineEvent",
    "DeduplicationResult",
    "FormatValiditySummary",
    "LogicalTurnFormatRecord",
    "ModelCallAccounting",
    "TokenUsageSummary",
    "aggregate_statuses_mandatory",
    "deduplicate_events",
    "extract_events_from_records",
    "is_pending_judge_record",
    "load_journal_events",
    "normalize_baseline_event",
    "physical_attempt_key",
    "summarize_model_calls",
]

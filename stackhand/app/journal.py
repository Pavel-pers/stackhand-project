"""U02 & U05: Append-only SQLite technical journal, replay extraction, and public chat history."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import uuid4

from pydantic import SecretStr
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Engine,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    literal_column,
    select,
    text,
)
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Mapped, Session, mapped_column

from stackhand.app.db import Base, immediate_transaction, normalize_utc_timestamp, utc_now_iso
from stackhand.app.servers import TransportCredentials, validate_card_draft
from stackhand.observability.contracts import (
    CLOCK_SOURCES as VALID_CLOCK_SOURCES,
)
from stackhand.observability.contracts import (
    CORRELATION_STATUSES as VALID_CORRELATION_STATUSES,  # noqa: F401
)
from stackhand.observability.contracts import (
    DURATION_REASONS as VALID_DURATION_REASONS,
)
from stackhand.observability.contracts import (
    OBSERVABILITY_SCHEMA_VERSION as SCHEMA_VERSION,
)
from stackhand.observability.contracts import (
    REQUEST_KINDS as VALID_REQUEST_KINDS,
)
from stackhand.observability.contracts import (
    SSH_ATTEMPT_OUTCOMES as VALID_SSH_ATTEMPT_OUTCOMES,
)
from stackhand.observability.contracts import (
    TRACE_MODES as VALID_TRACE_MODES,
)
from stackhand.observability.contracts import (
    ClockSource,  # noqa: F401
    CorrelationStatus,
    DurationReason,  # noqa: F401
    NormalizedRole,
    RequestKind,
    TelemetryParentContext,
    TraceMode,
    is_safe_technical_id,
    make_local_trace_id,
    normalize_role_name,
)
from stackhand.observability.safe_log import (
    SAFE_LOG_EXTRA_ATTR,
    SafeLogRecord,
    contains_secret_or_forbidden_material,
    is_forbidden_export_key,
)

if TYPE_CHECKING:
    from stackhand.app.telemetry import ActiveTelemetrySpan, TelemetryRecorder

# ---------------------------------------------------------------------------
# Constants (aligned with journal.md, session-api.md, handles.md, operations.md, OD-002)
# ---------------------------------------------------------------------------

SUPPORTED_SCHEMA_VERSIONS = frozenset({1, 2})

VALID_ENVS = frozenset({"client", "eval"})
VALID_SCOPE_KINDS = frozenset({"session", "operation"})
VALID_SESSION_MODES = frozenset({"work", "add"})
VALID_REQUEST_WAIT_KINDS = frozenset({"question", "card"})
VALID_STATE_WRITE_PHASES = frozenset({"proposed", "applied", "rejected"})

_SAFE_LOG_CODE_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_SAFE_TELEMETRY_META_KEYS = frozenset(
    {
        "source_kind",
        "observed_at",
        "window_start",
        "window_end",
        "gap_count",
        "has_warnings",
        "truncated",
        "code",
        "subcode",
    }
)


def _to_safe_log_code(raw: Any, *, fallback: str | None = None) -> str | None:
    if not isinstance(raw, str):
        return fallback
    cleaned = raw.strip().lower().replace("-", "_").replace(" ", "_")
    cleaned = re.sub(r"[^a-z0-9_.-]", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned).strip("._")
    if (
        cleaned
        and _SAFE_LOG_CODE_RE.fullmatch(cleaned)
        and not contains_secret_or_forbidden_material(cleaned)
    ):
        return cleaned
    return fallback


def _to_safe_log_id(raw: Any) -> str | None:
    if isinstance(raw, str) and is_safe_technical_id(raw) and not contains_secret_or_forbidden_material(raw):
        return raw
    return None


def _to_safe_log_role(raw: Any) -> NormalizedRole | None:
    if not isinstance(raw, str):
        return None
    try:
        return normalize_role_name(raw)
    except ValueError:
        return None


def _emit_validated_safe_log(
    logger: logging.Logger,
    level: int,
    entry: SafeLogRecord,
) -> None:
    """Emit a pre-validated ``SafeLogRecord`` compatible with both ``SafeJsonLoggingFilter`` and bare handlers."""
    logger.log(
        level,
        entry.model_dump_json(exclude_none=True),
        extra={SAFE_LOG_EXTRA_ATTR: entry},
    )


def _extract_safe_telemetry_meta_projection(meta: Any) -> dict[str, Any] | None:
    """Keep ONLY allowlisted safe summary fields from ``telemetry_meta`` for OTel spans."""
    if not isinstance(meta, Mapping):
        return None
    projected: dict[str, Any] = {}
    for k, v in meta.items():
        if k not in _SAFE_TELEMETRY_META_KEYS or v is None:
            continue
        if is_forbidden_export_key(k) or contains_secret_or_forbidden_material(v):
            continue
        if isinstance(v, (bool, int, float, str)):
            projected[k] = v
    return projected or None

VALID_CLOSE_REASONS = frozenset(
    {
        "added",
        "deny",
        "last_card",
        "install_failed",
        "inspection_access_lost",
        "answer_limit",
        "question_limit",
        "tool_limit",
        "model_limit",
        "stopped",
        "new_chat",
        "internal_error",
    }
)

VALID_EVENT_KINDS = frozenset(
    {
        "session.opened",
        "session.closed",
        "message",
        "status",
        "feedback",
        "model.preflight",
        "model.started",
        "model.finished",
        "tool.started",
        "tool.rejected",
        "tool.finished",
        "agent.started",
        "agent.finished",
        "add.step",
        "server.deleted",
        "system.error",
        # O-01 / O-02 / O-03 (OD-002)
        "request.started",
        "request.finished",
        "turn.started",
        "turn.finished",
        "state.read",
        "state.write",
        "ssh.attempt",
    }
)

PROCESS_INSTANCE_ID = f"proc-{uuid4().hex}"


def make_request_id() -> str:
    """Issue a server-side request identifier."""
    return f"req-{uuid4().hex}"

VALID_SPEAKERS = frozenset({"user", "assistant", "system"})
VALID_PUBLIC_MESSAGE_KINDS = frozenset({"message", "question", "card"})
VALID_RATINGS = frozenset({"up", "down"})
VALID_ROLES = frozenset({"orchestrator", "local", "inspector", "curator", "baseline"})
VALID_HANDLE_ERROR_CODES = frozenset({"infra", "invalid-param", "no-data-for-period"})
VALID_INFRA_SUBCODES = frozenset(
    {
        "unreachable",
        "auth-rejected",
        "permission-denied",
        "source-missing",
        "timeout",
        "command-failed",
    }
)
VALID_MODEL_FINISHED_STATUSES = frozenset(
    {"ok", "network", "timeout", "http", "protocol", "cancelled", "transport_error"}
)

INTERNAL_ERROR_USER_MESSAGE = "Внутренняя ошибка, попробуйте снова"
WORK_DEFAULT_TITLE = "Новый чат"
ADD_DEFAULT_TITLE = "Добавление сервера"

# Exact SLI SQL query from docs/canon/design/operations.md
SLI_SQL_QUERY = """
WITH sample AS (
  SELECT kind, payload FROM ev
  WHERE env = :env AND ts >= :from_utc AND ts < :to_utc
), models AS (
  SELECT json_extract(payload, '$.status') AS status,
         json_extract(payload, '$.expected_tool') AS expected,
         json_extract(payload, '$.format_valid') AS valid
  FROM sample WHERE kind = 'model.finished'
), closures AS (
  SELECT json_extract(payload, '$.reason') AS reason
  FROM sample WHERE kind = 'session.closed'
), feedback AS (
  SELECT json_extract(payload, '$.rating') AS rating
  FROM sample WHERE kind = 'feedback'
)
SELECT
  CASE WHEN NOT EXISTS (
    SELECT 1 FROM models WHERE status IS NULL OR
      (status = 'ok' AND (expected IS NULL OR expected NOT IN (0, 1) OR
       (expected = 1 AND (valid IS NULL OR valid NOT IN (0, 1)))))
  ) THEN (SELECT 100.0 * avg(valid) FROM models
          WHERE status = 'ok' AND expected = 1) END AS valid_pct,
  CASE WHEN NOT EXISTS (
    SELECT 1 FROM closures WHERE reason IS NULL OR reason NOT IN
      (SELECT value FROM json_each(:close_reasons))
  ) THEN (SELECT 100.0 * avg(reason <> 'internal_error') FROM closures)
  END AS completed_pct,
  CASE WHEN NOT EXISTS (
    SELECT 1 FROM feedback WHERE rating IS NULL OR rating NOT IN ('up', 'down')
  ) THEN (SELECT count(*) FROM feedback WHERE rating = 'down') END AS dislikes
"""

_FORBIDDEN_SECRET_KEYS = frozenset(
    {
        "ssh_key",
        "ssh-key",
        "conn_ssh_key",
        "conn-ssh-key",
        "private_key",
        "private-key",
        "phoenix_api_key",
        "phoenix-api-key",
    }
)
_FORBIDDEN_SECRET_KEY_SUBSTRINGS = (
    "ssh_key",
    "ssh-key",
    "ssh.key",
    "private_key",
    "private-key",
    "private.key",
    "phoenix_api_key",
    "phoenix-api-key",
)
_PEM_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)"
)
_PUBLIC_STREAM_KINDS = frozenset({"message", "status", "session.closed"})


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class JournalError(Exception):
    """Base error for U02/U05 journal operations."""


class JournalValidationError(JournalError, ValueError):
    """Raised when a journal event envelope or payload violates U02/U05 schema rules."""


class SecretLeakageError(JournalValidationError):
    """Raised when an SSH private key or secret field is passed to the technical journal."""


class JournalConflictError(JournalError):
    """Base conflict error for journal uniqueness/idempotency invariants."""


class EventConflictError(JournalConflictError):
    """Raised when an existing ``event_id`` is re-submitted with modified content."""


class DuplicateToolOutcomeError(JournalConflictError):
    """Raised when a second terminal outcome (tool.finished/tool.rejected) is recorded for a call."""


class DuplicateSessionEventError(JournalConflictError):
    """Raised when a second session.opened or session.closed is recorded for a session."""


class FeedbackConflictError(JournalConflictError):
    """Raised when a feedback command_id is reused in the same session with different content."""


class JournalNotFoundError(JournalError, LookupError):
    """Raised when a requested session or journal record does not exist."""


class ReplayNotFoundError(JournalError, LookupError):
    """Raised when no terminal tool.finished record matches (session_id, run_id, call_id)."""


class ReplayMismatchError(JournalError, ValueError):
    """Raised when a replay tool record exists but tool name or arguments (e.g. window) differ."""


class JournalStorageError(JournalError):
    """Raised when SQLite storage is unavailable during journal read/write."""


# ---------------------------------------------------------------------------
# Secret Defense & Schema Validators
# ---------------------------------------------------------------------------


def _is_forbidden_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    lowered = key.strip().lower()
    if lowered in _FORBIDDEN_SECRET_KEYS:
        return True
    return any(sub in lowered for sub in _FORBIDDEN_SECRET_KEY_SUBSTRINGS)


def assert_no_secrets(value: Any, *, path: str = "$") -> None:
    """Reject any SecretStr, TransportCredentials, SSH-key dict keys, or PEM private keys."""
    if isinstance(value, (SecretStr, TransportCredentials)):
        raise SecretLeakageError(f"Secret object is forbidden in journal payload at {path}.")
    if isinstance(value, str):
        if _PEM_PRIVATE_KEY_RE.search(value):
            raise SecretLeakageError(f"PEM private key material is forbidden in journal payload at {path}.")
        return
    if isinstance(value, Mapping):
        for k, v in value.items():
            if _is_forbidden_key(k):
                raise SecretLeakageError(f"Secret field {k!r} is forbidden in journal payload at {path}.")
            assert_no_secrets(v, path=f"{path}.{k}")
        return
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        for idx, item in enumerate(value):
            assert_no_secrets(item, path=f"{path}[{idx}]")


def redact_secrets(value: Any) -> Any:
    """Recursively strip SSH-key fields, SecretStr objects, and PEM blocks before serialization.

    Guarantees ``assert_no_secrets(redact_secrets(x))`` always succeeds.
    """
    if isinstance(value, (SecretStr, TransportCredentials)):
        return "[REDACTED]"
    if isinstance(value, str):
        return _PEM_PRIVATE_KEY_RE.sub("[REDACTED_PRIVATE_KEY]", value)
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if _is_forbidden_key(key_str):
                continue
            cleaned[key_str] = redact_secrets(v)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [redact_secrets(item) for item in value]
    return value


def scrub_secret_text(text: str, *, raw_secret: str | None = None) -> str:
    """Scrub PEM private-key blocks and any full or line-level fragments of ``raw_secret``."""
    cleaned = str(redact_secrets(text))
    if raw_secret:
        cleaned = cleaned.replace(raw_secret, "[REDACTED]")
        stripped_secret = raw_secret.strip()
        if stripped_secret and stripped_secret != raw_secret:
            cleaned = cleaned.replace(stripped_secret, "[REDACTED]")
        for line in raw_secret.splitlines():
            stripped = line.strip()
            if len(stripped) >= 8:
                cleaned = cleaned.replace(stripped, "[REDACTED]")
    return cleaned


def _strict_json_equal(left: Any, right: Any) -> bool:
    """Deep JSON equality treating booleans as strictly distinct from ints (True != 1)."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        if left.keys() != right.keys():
            return False
        return all(_strict_json_equal(left[k], right[k]) for k in left)
    if isinstance(left, list):
        if len(left) != len(right):
            return False
        return all(_strict_json_equal(a, b) for a, b in zip(left, right, strict=True))
    return bool(left == right)


def _canonical_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _require_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise JournalValidationError(f"{name} must be a non-empty string.")
    return value


def _require_strict_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise JournalValidationError(f"{name} must be a boolean.")
    return value


def _require_strict_int(value: Any, name: str, *, minimum: int | None = None) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise JournalValidationError(f"{name} must be an integer.")
    if minimum is not None and value < minimum:
        raise JournalValidationError(f"{name} must be >= {minimum}.")
    return value


def validate_observation_wire(obs: Mapping[str, Any]) -> dict[str, Any]:
    """Validate ``Observation.wire()`` per docs/canon/contracts/handles.md."""
    if not isinstance(obs, Mapping):
        raise JournalValidationError("Observation.wire() must be a JSON object.")

    keys = set(obs.keys())
    has_period = "period" in keys
    has_observed_at = "observed_at" in keys
    if has_period == has_observed_at:
        raise JournalValidationError(
            "Observation.wire() must include exactly one of 'period' or 'observed_at'."
        )
    expected_keys = {"data", "warnings", "truncated", "period" if has_period else "observed_at"}
    if keys != expected_keys:
        raise JournalValidationError(
            f"Observation.wire() keys must equal {sorted(expected_keys)}, got {sorted(keys)}."
        )

    data = obs["data"]
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise JournalValidationError("Observation.wire().data must be a list of JSON objects.")

    warnings = obs["warnings"]
    if not isinstance(warnings, list) or not all(isinstance(w, str) for w in warnings):
        raise JournalValidationError("Observation.wire().warnings must be a list of strings.")

    truncated = _require_strict_bool(obs["truncated"], "Observation.wire().truncated")

    result: dict[str, Any] = {
        "data": data,
        "warnings": list(warnings),
        "truncated": truncated,
    }
    if has_period:
        period = obs["period"]
        if not isinstance(period, Mapping) or set(period.keys()) != {"start", "end"}:
            raise JournalValidationError("Observation.wire().period must have exact keys {'start', 'end'}.")
        normalize_utc_timestamp(period["start"])
        normalize_utc_timestamp(period["end"])
        result["period"] = {"start": period["start"], "end": period["end"]}
    else:
        observed_at = obs["observed_at"]
        normalize_utc_timestamp(observed_at)
        result["observed_at"] = observed_at
    return result


def validate_handle_error(err: Mapping[str, Any]) -> dict[str, Any]:
    """Validate ``HandleError`` per docs/canon/contracts/handles.md."""
    if not isinstance(err, Mapping):
        raise JournalValidationError("HandleError must be a JSON object.")
    code = err.get("code")
    if code not in VALID_HANDLE_ERROR_CODES:
        raise JournalValidationError(f"Unsupported HandleError.code {code!r}.")
    comment = _require_non_empty_str(err.get("comment"), "HandleError.comment")
    example = _require_non_empty_str(err.get("example"), "HandleError.example")

    if code == "infra":
        if set(err.keys()) != {"code", "subcode", "comment", "example"}:
            raise JournalValidationError(
                "HandleError with code='infra' must have exact keys {'code', 'subcode', 'comment', 'example'}."
            )
        subcode = err.get("subcode")
        if subcode not in VALID_INFRA_SUBCODES:
            raise JournalValidationError(f"Unsupported HandleError.subcode {subcode!r}.")
        return {"code": code, "subcode": subcode, "comment": comment, "example": example}

    if set(err.keys()) != {"code", "comment", "example"}:
        raise JournalValidationError(
            "Non-infra HandleError must have exact keys {'code', 'comment', 'example'} (no 'subcode')."
        )
    return {"code": code, "comment": comment, "example": example}


# ---------------------------------------------------------------------------
# ORM Tables (U02 & U05)
# ---------------------------------------------------------------------------


class JournalEventRow(Base):
    """Append-only technical journal event table for session and operation scopes."""

    __tablename__ = "journal_events"

    event_id: Mapped[str] = mapped_column(String, primary_key=True)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False, default=SCHEMA_VERSION)
    env: Mapped[str] = mapped_column(String(16), nullable=False)
    series_id: Mapped[str | None] = mapped_column(String, nullable=True)
    scope_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    scope_id: Mapped[str] = mapped_column(String, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    public_seq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ts: Mapped[str] = mapped_column(String(32), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    operation_id: Mapped[str | None] = mapped_column(String, nullable=True)
    server_id: Mapped[str | None] = mapped_column(String, nullable=True)
    role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    turn_id: Mapped[str | None] = mapped_column(String, nullable=True)
    run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    call_id: Mapped[str | None] = mapped_column(String, nullable=True)
    parent_call_id: Mapped[str | None] = mapped_column(String, nullable=True)
    model_call_id: Mapped[str | None] = mapped_column(String, nullable=True)
    attempt_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    is_fixture: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    fixture_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    trace_id: Mapped[str | None] = mapped_column(String, nullable=True)
    span_id: Mapped[str | None] = mapped_column(String, nullable=True)
    request_id: Mapped[str | None] = mapped_column(String, nullable=True)
    parent_span_id: Mapped[str | None] = mapped_column(String, nullable=True)
    trace_mode: Mapped[str | None] = mapped_column(String(32), nullable=True)
    observed_at_utc: Mapped[str | None] = mapped_column(String(32), nullable=True)
    clock_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    duration_ns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    content_hash_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    sli_excluded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        CheckConstraint("json_valid(payload)", name="ck_journal_payload_json"),
        CheckConstraint("seq >= 1", name="ck_journal_seq_pos"),
        CheckConstraint("public_seq IS NULL OR public_seq >= 1", name="ck_journal_public_seq_pos"),
        UniqueConstraint("scope_kind", "scope_id", "seq", name="uq_journal_scope_seq"),
        Index(
            "uq_journal_public_seq",
            "scope_kind",
            "scope_id",
            "public_seq",
            unique=True,
            sqlite_where=text("public_seq IS NOT NULL"),
        ),
        Index(
            "uq_journal_single_tool_terminal",
            "scope_kind",
            "scope_id",
            text("COALESCE(run_id, '')"),
            "call_id",
            unique=True,
            sqlite_where=text("kind IN ('tool.finished', 'tool.rejected') AND call_id IS NOT NULL"),
        ),
        Index(
            "uq_journal_single_session_open",
            "scope_kind",
            "scope_id",
            unique=True,
            sqlite_where=text("kind = 'session.opened'"),
        ),
        Index(
            "uq_journal_single_session_close",
            "scope_kind",
            "scope_id",
            unique=True,
            sqlite_where=text("kind = 'session.closed'"),
        ),
        Index(
            "uq_journal_model_attempt",
            "scope_kind",
            "scope_id",
            "model_call_id",
            "attempt_no",
            "kind",
            unique=True,
            sqlite_where=text("kind IN ('model.started', 'model.finished')"),
        ),
        Index("ix_journal_replay", "scope_kind", "scope_id", "run_id", "call_id", "kind"),
        Index("ix_journal_env_ts_kind", "env", "ts", "kind"),
        Index("ix_journal_env_series_ts", "env", "series_id", "ts"),
        Index("ix_journal_model_call", "scope_kind", "scope_id", "model_call_id"),
        Index("ix_journal_session_public", "scope_kind", "scope_id", "public_seq"),
        Index("ix_journal_request_id", "request_id"),
        Index("ix_journal_trace_id", "trace_id"),
        Index("ix_journal_observed_at", "env", "observed_at_utc"),
    )


class RequestRecordRow(Base):
    """Per-request correlation root, monotonic timing summary, and eval metadata (OD-002)."""

    __tablename__ = "request_records"

    request_id: Mapped[str] = mapped_column(String, primary_key=True)
    env: Mapped[str] = mapped_column(String(16), nullable=False)
    scope_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    scope_id: Mapped[str] = mapped_column(String, nullable=False)
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    operation_id: Mapped[str | None] = mapped_column(String, nullable=True)
    preflight_operation_id: Mapped[str | None] = mapped_column(String, nullable=True)
    request_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    trace_id: Mapped[str] = mapped_column(String, nullable=False)
    root_span_id: Mapped[str | None] = mapped_column(String, nullable=True)
    trace_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    process_instance_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    started_at_utc: Mapped[str] = mapped_column(String(32), nullable=False)
    started_mono_ns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ended_at_utc: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ended_mono_ns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(64), nullable=True)
    close_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    response_message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    duration_ns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    wait_ns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    wait_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    minimal_e2e_ns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    minimal_e2e_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    minimal_e2e_method: Mapped[str | None] = mapped_column(String(64), nullable=True)
    eval_unit_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    repeat_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sli_excluded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    __table_args__ = (
        Index("ix_request_records_trace_id", "trace_id"),
        Index("ix_request_records_session_id", "session_id"),
        Index("ix_request_records_operation_id", "operation_id"),
        Index("ix_request_records_scope", "scope_kind", "scope_id"),
    )


class RequestWaitRow(Base):
    """Per-request user wait interval boundaries (``question`` / ``card`` only; excludes inter-prompt idle)."""

    __tablename__ = "request_waits"

    request_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("request_records.request_id", ondelete="CASCADE"),
        primary_key=True,
    )
    wait_id: Mapped[str] = mapped_column(String, primary_key=True)
    wait_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    presented_mono_ns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    resolved_mono_ns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    close_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    process_instance_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    __table_args__ = (
        CheckConstraint("wait_kind IN ('question', 'card')", name="ck_request_wait_kind"),
    )


class ModelDispatchValidationRow(Base):
    """Post-reply dispatcher format validation linked to ``model_call_id`` without mutating events."""

    __tablename__ = "model_dispatch_validations"

    scope_kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    scope_id: Mapped[str] = mapped_column(String, primary_key=True)
    model_call_id: Mapped[str] = mapped_column(String, primary_key=True)
    format_valid: Mapped[int] = mapped_column(Integer, nullable=False)
    fmt_json: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fmt_schema: Mapped[int | None] = mapped_column(Integer, nullable=True)
    executed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    first_problem: Mapped[str | None] = mapped_column(Text, nullable=True)
    linked_event_id: Mapped[str | None] = mapped_column(
        String,
        ForeignKey("journal_events.event_id"),
        nullable=True,
    )
    ts: Mapped[str] = mapped_column(String(32), nullable=False)

    __table_args__ = (
        CheckConstraint("format_valid IN (0, 1)", name="ck_mdv_format_valid"),
        CheckConstraint("fmt_json IS NULL OR fmt_json IN (0, 1)", name="ck_mdv_fmt_json"),
        CheckConstraint("fmt_schema IS NULL OR fmt_schema IN (0, 1)", name="ck_mdv_fmt_schema"),
        CheckConstraint("executed IS NULL OR executed IN (0, 1)", name="ck_mdv_executed"),
    )


class FeedbackRecordRow(Base):
    """Separate idempotent feedback table linked to an assistant message_id and journal event."""

    __tablename__ = "feedback_records"

    session_id: Mapped[str] = mapped_column(String, primary_key=True)
    command_id: Mapped[str] = mapped_column(String, primary_key=True)
    event_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("journal_events.event_id"),
        unique=True,
        nullable=False,
    )
    message_id: Mapped[str] = mapped_column(String, nullable=False)
    rating: Mapped[str] = mapped_column(String(8), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    ts: Mapped[str] = mapped_column(String(32), nullable=False)

    __table_args__ = (CheckConstraint("rating IN ('up', 'down')", name="ck_feedback_rating"),)


# ---------------------------------------------------------------------------
# Public Value Objects
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class JournalEventInput:
    """Input envelope for appending an event to ``JournalStore``."""

    scope_kind: str
    scope_id: str
    kind: str
    payload: Mapping[str, Any]
    event_id: str = field(default_factory=lambda: f"evt-{uuid4().hex}")
    ts: datetime | str | None = None
    env: str | None = None
    series_id: str | None = None
    schema_version: int = SCHEMA_VERSION
    session_id: str | None = None
    operation_id: str | None = None
    server_id: str | None = None
    role: str | None = None
    turn_id: str | None = None
    run_id: str | None = None
    call_id: str | None = None
    parent_call_id: str | None = None
    model_call_id: str | None = None
    attempt_no: int | None = None
    message_id: str | None = None
    is_fixture: bool = False
    fixture_ref: str | None = None
    trace_id: str | None = None
    span_id: str | None = None
    request_id: str | None = None
    parent_span_id: str | None = None
    trace_mode: str | None = None
    clock_source: str | None = None
    duration_ns: int | None = None
    duration_reason: str | None = None
    sli_excluded: bool | None = None
    parent_context: Any | None = None


@dataclass(frozen=True)
class JournalPosition:
    """Returned position ``(scope_kind, scope_id, seq)`` plus correlation & observation metadata."""

    event_id: str
    scope_kind: str
    scope_id: str
    seq: int
    public_seq: int | None = None
    observed_at_utc: str | None = None
    request_id: str | None = None
    trace_id: str | None = None
    span_id: str | None = None
    parent_span_id: str | None = None
    deduplicated: bool = field(default=False, compare=False)

    def as_tuple(self) -> tuple[str, str, int]:
        """Return canonical ``(scope_kind, scope_id, seq)`` tuple."""
        return (self.scope_kind, self.scope_id, self.seq)


@dataclass(frozen=True)
class StoredJournalEvent:
    """Deserialized journal event read back from SQLite."""

    event_id: str
    schema_version: int
    env: str
    scope_kind: str
    scope_id: str
    seq: int
    public_seq: int | None
    ts: str
    kind: str
    payload: dict[str, Any]
    series_id: str | None = None
    session_id: str | None = None
    operation_id: str | None = None
    server_id: str | None = None
    role: str | None = None
    turn_id: str | None = None
    run_id: str | None = None
    call_id: str | None = None
    parent_call_id: str | None = None
    model_call_id: str | None = None
    attempt_no: int | None = None
    message_id: str | None = None
    is_fixture: bool = False
    fixture_ref: str | None = None
    trace_id: str | None = None
    span_id: str | None = None
    request_id: str | None = None
    parent_span_id: str | None = None
    trace_mode: str | None = None
    observed_at_utc: str | None = None
    clock_source: str | None = None
    duration_ns: int | None = None
    duration_reason: str | None = None
    sli_excluded: bool = False
    correlation_status: str = "unbound"


@dataclass(frozen=True)
class RequestWait:
    """Stored user wait interval (``question`` / ``card``) for one request."""

    request_id: str
    wait_id: str
    wait_kind: str
    presented_mono_ns: int | None
    resolved_mono_ns: int | None
    close_kind: str | None = None
    process_instance_id: str | None = None


@dataclass(frozen=True)
class RequestRecord:
    """Stored per-request trace root, lifecycle outcome, and monotonic timing summary."""

    request_id: str
    env: str
    scope_kind: str
    scope_id: str
    session_id: str | None
    operation_id: str | None
    preflight_operation_id: str | None
    request_kind: str
    trace_id: str
    root_span_id: str | None
    trace_mode: str
    process_instance_id: str | None
    started_at_utc: str
    started_mono_ns: int | None
    ended_at_utc: str | None
    ended_mono_ns: int | None
    outcome: str | None
    close_reason: str | None
    response_message_id: str | None
    duration_ns: int | None
    duration_reason: str | None
    wait_ns: int | None
    wait_reason: str | None
    minimal_e2e_ns: int | None
    minimal_e2e_reason: str | None
    minimal_e2e_method: str | None
    eval_unit_ref: str | None
    repeat_no: int | None
    sli_excluded: bool
    waits: tuple[RequestWait, ...] = ()


@dataclass(frozen=True)
class ActiveRequestHandle:
    """Live in-process handle for an active request root and its OTel parent context."""

    request_id: str
    trace_id: str
    trace_mode: TraceMode
    scope_kind: str
    scope_id: str
    request_kind: RequestKind
    telemetry_parent: TelemetryParentContext
    root_span_id: str | None = None
    started_mono_ns: int | None = None
    process_instance_id: str | None = None
    sli_excluded: bool = False
    preflight_operation_id: str | None = None
    eval_unit_ref: str | None = None
    repeat_no: int | None = None


@dataclass(frozen=True)
class ReplayToolRecord:
    """Exact tool call observation or HandleError extracted for Group E replay."""

    event_id: str
    session_id: str
    seq: int
    ts: str
    run_id: str | None
    call_id: str
    parent_call_id: str | None
    model_call_id: str | None
    server_id: str | None
    name: str
    args: dict[str, Any]
    outcome: Literal["ok", "error"]
    observation: dict[str, Any] | None
    error: dict[str, Any] | None
    is_fixture: bool
    fixture_ref: str | None
    trace_id: str | None
    span_id: str | None
    wire_str: str | None = None

    def wire_content(self) -> str:
        """Return exact recorded ``wire_str`` when present, else legacy canonical wire JSON."""
        if self.wire_str is not None:
            return self.wire_str
        body = self.observation if self.outcome == "ok" else self.error
        return json.dumps(body, ensure_ascii=False)


@dataclass(frozen=True)
class PublicStreamEvent:
    """Public event in U03 SSE/snapshot format ``{seq, data}``."""

    seq: int
    event_type: str
    data: dict[str, Any]

    def to_public_dict(self) -> dict[str, Any]:
        return {"seq": self.seq, "data": dict(self.data)}


@dataclass(frozen=True)
class ChatRegistryEntry:
    """Single row in U03/U05 ``GET /sessions`` registry."""

    session_id: str
    mode: str
    title: str

    def to_public_dict(self) -> dict[str, str]:
        return {"session_id": self.session_id, "mode": self.mode, "title": self.title}


@dataclass(frozen=True)
class ChatRegistry:
    """Public chat registry ``{active_session_id, sessions}``."""

    active_session_id: str | None
    sessions: tuple[ChatRegistryEntry, ...]

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "active_session_id": self.active_session_id,
            "sessions": [entry.to_public_dict() for entry in self.sessions],
        }


@dataclass(frozen=True)
class SessionArchiveSnapshot:
    """Read-only U03/U05 session snapshot constructed from persisted public journal events."""

    session_id: str
    mode: str
    cursor: int
    pending: None
    can_stop: bool
    current_status: None
    events: tuple[PublicStreamEvent, ...]
    closed: dict[str, str] | None

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "mode": self.mode,
            "cursor": self.cursor,
            "pending": None,
            "can_stop": False,
            "current_status": None,
            "events": [ev.to_public_dict() for ev in self.events],
            "closed": dict(self.closed) if self.closed is not None else None,
        }


@dataclass(frozen=True)
class FeedbackRecord:
    """Stored feedback record separate from chat messages."""

    session_id: str
    command_id: str
    event_id: str
    message_id: str
    rating: str
    comment: str | None
    ts: str


@dataclass(frozen=True)
class FeedbackReceipt:
    """Receipt returned on feedback submission (idempotent on exact command_id retry)."""

    record: FeedbackRecord
    position: JournalPosition
    deduplicated: bool


@dataclass(frozen=True)
class SystemErrorOutcome:
    """Outcome of ``record_system_error_safe`` with graceful DB-unavailable fallback."""

    user_message: str
    close_reason: str
    persisted: bool
    logged_to_fallback: bool
    error_event_id: str | None
    message_id: str | None
    storage_error: str | None


# ---------------------------------------------------------------------------
# Internal Event Normalization & Validation
# ---------------------------------------------------------------------------


def _compute_correlation_status(row: JournalEventRow) -> CorrelationStatus:
    if (
        row.schema_version == 1
        and row.request_id is None
        and row.trace_mode is None
        and row.observed_at_utc is None
    ):
        return "legacy_uncorrelated"
    if row.request_id is not None and row.trace_id is not None:
        return "correlated"
    if row.request_id is not None or row.trace_id is not None:
        return "incomplete"
    return "unbound"


def _row_to_stored_event(row: JournalEventRow) -> StoredJournalEvent:
    return StoredJournalEvent(
        event_id=row.event_id,
        schema_version=row.schema_version,
        env=row.env,
        scope_kind=row.scope_kind,
        scope_id=row.scope_id,
        seq=row.seq,
        public_seq=row.public_seq,
        ts=row.ts,
        kind=row.kind,
        payload=json.loads(row.payload),
        series_id=row.series_id,
        session_id=row.session_id,
        operation_id=row.operation_id,
        server_id=row.server_id,
        role=row.role,
        turn_id=row.turn_id,
        run_id=row.run_id,
        call_id=row.call_id,
        parent_call_id=row.parent_call_id,
        model_call_id=row.model_call_id,
        attempt_no=row.attempt_no,
        message_id=row.message_id,
        is_fixture=bool(row.is_fixture),
        fixture_ref=row.fixture_ref,
        trace_id=row.trace_id,
        span_id=row.span_id,
        request_id=row.request_id,
        parent_span_id=row.parent_span_id,
        trace_mode=row.trace_mode,
        observed_at_utc=row.observed_at_utc,
        clock_source=row.clock_source,
        duration_ns=row.duration_ns,
        duration_reason=row.duration_reason,
        sli_excluded=bool(row.sli_excluded),
        correlation_status=_compute_correlation_status(row),
    )


def _merge_non_overlapping_intervals_ns(intervals: Sequence[tuple[int, int]]) -> int:
    """Compute exact non-overlapping union length in nanoseconds of ``[start, end]`` intervals."""
    if not intervals:
        return 0
    ordered = sorted(intervals, key=lambda pair: (pair[0], pair[1]))
    total = 0
    cur_start, cur_end = ordered[0]
    for start_ns, end_ns in ordered[1:]:
        if start_ns <= cur_end:
            cur_end = max(cur_end, end_ns)
        else:
            total += cur_end - cur_start
            cur_start, cur_end = start_ns, end_ns
    total += cur_end - cur_start
    return total


def _compute_wait_total_from_rows(
    wait_rows: Sequence[RequestWaitRow],
    *,
    expected_process_id: str | None,
    observed_wait_ids: set[str] | None = None,
) -> tuple[int | None, str | None]:
    """Compute non-overlapping ``wait_ns`` or ``(None, reason)`` if any wait boundary is missing/corrupt."""
    recorded_ids = {w.wait_id for w in wait_rows}
    if observed_wait_ids and not observed_wait_ids.issubset(recorded_ids):
        return None, "wait_boundary_lost"
    if not wait_rows:
        return 0, None

    intervals: list[tuple[int, int]] = []
    for row in wait_rows:
        if (
            expected_process_id is not None
            and row.process_instance_id is not None
            and row.process_instance_id != expected_process_id
        ):
            return None, "process_changed"
        if row.presented_mono_ns is None or row.resolved_mono_ns is None:
            return None, "wait_boundary_lost"
        if row.resolved_mono_ns < row.presented_mono_ns:
            return None, "wait_boundary_lost"
        intervals.append((int(row.presented_mono_ns), int(row.resolved_mono_ns)))
    return _merge_non_overlapping_intervals_ns(intervals), None


def _row_to_request_wait(row: RequestWaitRow) -> RequestWait:
    return RequestWait(
        request_id=row.request_id,
        wait_id=row.wait_id,
        wait_kind=row.wait_kind,
        presented_mono_ns=row.presented_mono_ns,
        resolved_mono_ns=row.resolved_mono_ns,
        close_kind=row.close_kind,
        process_instance_id=row.process_instance_id,
    )


def _build_verified_request_record(
    session: Session,
    req_row: RequestRecordRow,
) -> RequestRecord:
    """Build ``RequestRecord`` re-verifying monotonic duration and wait boundaries from SQLite."""
    wait_rows = session.scalars(
        select(RequestWaitRow)
        .where(RequestWaitRow.request_id == req_row.request_id)
        .order_by(RequestWaitRow.presented_mono_ns.asc(), RequestWaitRow.wait_id.asc())
    ).all()

    # Detect any question/card wait emitted in journal_events whose wait boundary row was deleted.
    observed_wait_ids: set[str] = set()
    msg_payloads = session.scalars(
        select(JournalEventRow.payload).where(
            JournalEventRow.request_id == req_row.request_id,
            JournalEventRow.kind == "message",
        )
    ).all()
    for raw_p in msg_payloads:
        parsed_p = json.loads(raw_p)
        if parsed_p.get("public_kind") in ("question", "card"):
            wid = parsed_p.get("wait_id")
            if isinstance(wid, str) and wid.strip():
                observed_wait_ids.add(wid)

    # Re-verify request duration independently from wait boundaries (losing a wait boundary NEVER nulls duration_ns!).
    duration_ns = req_row.duration_ns
    duration_reason = req_row.duration_reason
    if req_row.outcome is None and req_row.ended_at_utc is None:
        duration_ns = None
        duration_reason = req_row.duration_reason or "unterminated"
    elif req_row.started_mono_ns is None or req_row.ended_mono_ns is None:
        duration_ns = None
        duration_reason = req_row.duration_reason or "boundary_lost"
    elif req_row.ended_mono_ns < req_row.started_mono_ns:
        duration_ns = None
        duration_reason = "boundary_lost"
    elif duration_reason != "process_changed":
        duration_ns = int(req_row.ended_mono_ns) - int(req_row.started_mono_ns)
        duration_reason = None

    wait_ns, wait_reason = _compute_wait_total_from_rows(
        wait_rows,
        expected_process_id=req_row.process_instance_id,
        observed_wait_ids=observed_wait_ids,
    )
    if wait_reason is None and req_row.wait_reason in ("wait_boundary_lost", "process_changed"):
        wait_ns = None
        wait_reason = req_row.wait_reason

    return RequestRecord(
        request_id=req_row.request_id,
        env=req_row.env,
        scope_kind=req_row.scope_kind,
        scope_id=req_row.scope_id,
        session_id=req_row.session_id,
        operation_id=req_row.operation_id,
        preflight_operation_id=req_row.preflight_operation_id,
        request_kind=req_row.request_kind,
        trace_id=req_row.trace_id,
        root_span_id=req_row.root_span_id,
        trace_mode=req_row.trace_mode,
        process_instance_id=req_row.process_instance_id,
        started_at_utc=req_row.started_at_utc,
        started_mono_ns=req_row.started_mono_ns,
        ended_at_utc=req_row.ended_at_utc,
        ended_mono_ns=req_row.ended_mono_ns,
        outcome=req_row.outcome,
        close_reason=req_row.close_reason,
        response_message_id=req_row.response_message_id,
        duration_ns=duration_ns,
        duration_reason=duration_reason,
        wait_ns=wait_ns,
        wait_reason=wait_reason,
        minimal_e2e_ns=req_row.minimal_e2e_ns,
        minimal_e2e_reason=req_row.minimal_e2e_reason,
        minimal_e2e_method=req_row.minimal_e2e_method,
        eval_unit_ref=req_row.eval_unit_ref,
        repeat_no=req_row.repeat_no,
        sli_excluded=bool(req_row.sli_excluded),
        waits=tuple(_row_to_request_wait(w) for w in wait_rows),
    )


def _row_to_public_event(row: JournalEventRow) -> PublicStreamEvent:
    assert row.public_seq is not None
    payload = json.loads(row.payload)
    if row.kind == "status":
        data = {
            "kind": "status",
            "text": payload["text"],
            "can_stop": bool(payload["can_stop"]),
        }
        return PublicStreamEvent(seq=row.public_seq, event_type="status", data=data)

    if row.kind == "session.closed":
        data = {"kind": "closed", "reason": payload["reason"]}
        return PublicStreamEvent(seq=row.public_seq, event_type="closed", data=data)

    if row.kind == "message":
        pub_kind = payload.get("public_kind", "message")
        if pub_kind == "message":
            data = {
                "kind": "message",
                "message_id": payload["message_id"],
                "speaker": payload["speaker"],
                "text": payload["text"],
            }
            return PublicStreamEvent(seq=row.public_seq, event_type="message", data=data)
        if pub_kind == "question":
            data = {
                "kind": "question",
                "wait_id": payload["wait_id"],
                "text": payload["text"],
                "options": list(payload["options"]),
            }
            return PublicStreamEvent(seq=row.public_seq, event_type="question", data=data)
        if pub_kind == "card":
            data = {
                "kind": "card",
                "wait_id": payload["wait_id"],
                "revision": payload["revision"],
                "server_name": payload["server_name"],
                "short_desc": payload["short_desc"],
                "tags": list(payload["tags"]),
                "tags_short_desc": dict(payload["tags_short_desc"]),
                "consent_text": payload["consent_text"],
            }
            return PublicStreamEvent(seq=row.public_seq, event_type="card", data=data)

    raise JournalValidationError(f"Row kind {row.kind!r} cannot be projected as a public stream event.")


@dataclass(frozen=True)
class _NormalizedEvent:
    event_id: str
    schema_version: int
    env: str
    series_id: str | None
    scope_kind: str
    scope_id: str
    ts: str
    ts_explicit: bool
    clock_source: str
    kind: str
    is_public: bool
    session_id: str | None
    operation_id: str | None
    server_id: str | None
    role: str | None
    turn_id: str | None
    run_id: str | None
    call_id: str | None
    parent_call_id: str | None
    model_call_id: str | None
    attempt_no: int | None
    message_id: str | None
    is_fixture: bool
    fixture_ref: str | None
    trace_id: str | None
    span_id: str | None
    request_id: str | None
    parent_span_id: str | None
    trace_mode: str | None
    duration_ns: int | None
    duration_reason: str | None
    sli_excluded: bool
    payload: dict[str, Any]
    payload_json: str
    content_hash: str
    content_hash_version: int = 2
    explicit_trace_id: str | None = None
    explicit_span_id: str | None = None


def _compute_v1_compat_hash(norm: _NormalizedEvent, *, effective_ts: str) -> str:
    payload_copy = dict(norm.payload)
    if norm.kind == "tool.finished":
        if norm.explicit_trace_id is not None:
            payload_copy.setdefault("trace_id", norm.explicit_trace_id)
        if norm.explicit_span_id is not None:
            payload_copy.setdefault("span_id", norm.explicit_span_id)
    v1_obj = {
        "schema_version": norm.schema_version,
        "env": norm.env,
        "series_id": norm.series_id,
        "scope_kind": norm.scope_kind,
        "scope_id": norm.scope_id,
        "ts": effective_ts,
        "kind": norm.kind,
        "session_id": norm.session_id,
        "operation_id": norm.operation_id,
        "server_id": norm.server_id,
        "role": norm.role,
        "turn_id": norm.turn_id,
        "run_id": norm.run_id,
        "call_id": norm.call_id,
        "parent_call_id": norm.parent_call_id,
        "model_call_id": norm.model_call_id,
        "attempt_no": norm.attempt_no,
        "message_id": norm.message_id,
        "is_fixture": norm.is_fixture,
        "fixture_ref": norm.fixture_ref,
        "trace_id": norm.explicit_trace_id,
        "span_id": norm.explicit_span_id,
        "payload": payload_copy,
    }
    return hashlib.sha256(_canonical_json(v1_obj).encode("utf-8")).hexdigest()


def _validate_and_normalize_event(
    event: JournalEventInput,
    *,
    default_env: str,
    default_series_id: str | None = None,
) -> _NormalizedEvent:
    event_id = _require_non_empty_str(event.event_id, "event_id")
    if event.schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        raise JournalValidationError(f"Unsupported schema_version {event.schema_version!r}.")
    env = event.env if event.env is not None else default_env
    if env not in VALID_ENVS:
        raise JournalValidationError(f"Unsupported env {env!r}; expected one of {sorted(VALID_ENVS)}.")
    raw_series = event.series_id if event.series_id is not None else default_series_id
    series_id = _require_non_empty_str(raw_series, "series_id") if raw_series is not None else None
    if event.scope_kind not in VALID_SCOPE_KINDS:
        raise JournalValidationError(f"Unsupported scope_kind {event.scope_kind!r}.")
    scope_id = _require_non_empty_str(event.scope_id, "scope_id")
    if event.kind not in VALID_EVENT_KINDS:
        raise JournalValidationError(f"Unsupported event kind {event.kind!r}.")
    if not isinstance(event.payload, Mapping):
        raise JournalValidationError("payload must be a mapping.")
    if not isinstance(event.is_fixture, bool):
        raise JournalValidationError("is_fixture must be a boolean.")
    if event.role is not None and event.role not in VALID_ROLES:
        raise JournalValidationError(f"Unsupported role {event.role!r}.")
    if event.attempt_no is not None:
        min_attempt = 0 if event.kind == "ssh.attempt" else 1
        _require_strict_int(event.attempt_no, "attempt_no", minimum=min_attempt)
    if event.trace_mode is not None and event.trace_mode not in VALID_TRACE_MODES:
        raise JournalValidationError(f"Unsupported trace_mode {event.trace_mode!r}.")
    if event.clock_source is not None and event.clock_source not in VALID_CLOCK_SOURCES:
        raise JournalValidationError(f"Unsupported clock_source {event.clock_source!r}.")
    if event.duration_ns is not None:
        _require_strict_int(event.duration_ns, "duration_ns", minimum=0)
    if event.duration_reason is not None and event.duration_reason not in VALID_DURATION_REASONS:
        raise JournalValidationError(f"Unsupported duration_reason {event.duration_reason!r}.")
    if event.sli_excluded is not None and not isinstance(event.sli_excluded, bool):
        raise JournalValidationError("sli_excluded must be a boolean or None.")

    ts_explicit = event.ts is not None
    try:
        ts_utc = normalize_utc_timestamp(event.ts)
    except ValueError as exc:
        raise JournalValidationError(str(exc)) from exc

    clock_source: str = (
        event.clock_source
        if event.clock_source is not None
        else ("explicit_utc" if ts_explicit else "wall_utc")
    )

    # Deep copy payload via dict conversion & check for secrets BEFORE any JSON serialization.
    payload = dict(event.payload)
    if event.role == "baseline":
        payload["architecture"] = "baseline"
        if event.kind.startswith("model."):
            if event.turn_id and event.turn_id.startswith("tagging-"):
                payload["phase"] = "tagging"
            else:
                payload["phase"] = "analysis" if event.parent_call_id else "planning"
        elif event.kind.startswith("tool."):
            payload["phase"] = "planning"
    assert_no_secrets(payload)

    session_id = event.session_id
    operation_id = event.operation_id
    server_id = event.server_id
    role = event.role
    turn_id = event.turn_id
    run_id = event.run_id
    call_id = event.call_id
    parent_call_id = event.parent_call_id
    model_call_id = event.model_call_id
    attempt_no = event.attempt_no
    message_id = event.message_id
    is_fixture = event.is_fixture
    fixture_ref = event.fixture_ref
    trace_id = event.trace_id
    span_id = event.span_id
    request_id = event.request_id
    parent_span_id = event.parent_span_id
    trace_mode = event.trace_mode
    duration_ns = event.duration_ns
    duration_reason = event.duration_reason
    sli_excluded = bool(event.sli_excluded) if event.sli_excluded is not None else False

    if event.scope_kind == "session":
        if session_id is None:
            session_id = scope_id
        elif session_id != scope_id:
            raise JournalValidationError("session_id must equal scope_id for session scope.")
    else:
        if operation_id is None:
            operation_id = scope_id
        elif operation_id != scope_id:
            raise JournalValidationError("operation_id must equal scope_id for operation scope.")

    # Family-specific validation (NOTE: do NOT enrich tool.finished with auto trace/span before hashing!)
    kind = event.kind
    if kind == "session.opened":
        if event.scope_kind != "session":
            raise JournalValidationError("session.opened requires scope_kind='session'.")
        mode = payload.get("mode")
        if mode not in VALID_SESSION_MODES:
            raise JournalValidationError(f"session.opened mode must be in {sorted(VALID_SESSION_MODES)}.")
        payload_op_id = payload.get("operation_id")
        if payload_op_id is not None:
            _require_non_empty_str(payload_op_id, "payload.operation_id")
            if operation_id is not None and operation_id != payload_op_id:
                raise JournalValidationError("Envelope operation_id and payload.operation_id disagree.")
            operation_id = payload_op_id
        elif operation_id is not None:
            payload["operation_id"] = operation_id

    elif kind == "session.closed":
        if event.scope_kind != "session":
            raise JournalValidationError("session.closed requires scope_kind='session'.")
        reason = payload.get("reason")
        if reason not in VALID_CLOSE_REASONS:
            raise JournalValidationError(f"Unsupported session.closed reason {reason!r}.")
        if payload.get("session_duration_ns") is not None:
            sd_ns = _require_strict_int(payload["session_duration_ns"], "session.closed.session_duration_ns", minimum=0)
            if duration_ns is None:
                duration_ns = sd_ns
        if payload.get("session_duration_reason") is not None:
            sd_reason = _require_non_empty_str(
                payload["session_duration_reason"], "session.closed.session_duration_reason"
            )
            if sd_reason not in VALID_DURATION_REASONS:
                raise JournalValidationError(f"Unsupported session_duration_reason {sd_reason!r}.")
            if duration_reason is None:
                duration_reason = sd_reason

    elif kind == "message":
        if event.scope_kind != "session":
            raise JournalValidationError("message requires scope_kind='session'.")
        pub_kind = payload.get("public_kind", "message")
        if pub_kind not in VALID_PUBLIC_MESSAGE_KINDS:
            raise JournalValidationError(f"Unsupported message public_kind {pub_kind!r}.")
        payload["public_kind"] = pub_kind
        if pub_kind == "message":
            mid = _require_non_empty_str(payload.get("message_id") or message_id, "message_id")
            if message_id is not None and message_id != mid:
                raise JournalValidationError("Envelope message_id and payload.message_id disagree.")
            message_id = mid
            payload["message_id"] = mid
            if payload.get("speaker") not in VALID_SPEAKERS:
                raise JournalValidationError(f"Unsupported speaker {payload.get('speaker')!r}.")
            if not isinstance(payload.get("text"), str):
                raise JournalValidationError("message payload.text must be a string.")
        elif pub_kind == "question":
            _require_non_empty_str(payload.get("wait_id"), "question.wait_id")
            _require_non_empty_str(payload.get("text"), "question.text")
            options = payload.get("options", [])
            if not isinstance(options, list) or not all(isinstance(opt, str) for opt in options):
                raise JournalValidationError("question.options must be a list of strings.")
            payload["options"] = options
        elif pub_kind == "card":
            _require_non_empty_str(payload.get("wait_id"), "card.wait_id")
            _require_strict_int(payload.get("revision"), "card.revision", minimum=1)
            _require_non_empty_str(payload.get("consent_text"), "card.consent_text")
            card_draft = validate_card_draft(
                {
                    "server_name": payload.get("server_name"),
                    "short_desc": payload.get("short_desc"),
                    "tags": payload.get("tags"),
                    "tags_short_desc": payload.get("tags_short_desc"),
                }
            )
            payload.update(card_draft.to_public_dict())

    elif kind == "status":
        if event.scope_kind != "session":
            raise JournalValidationError("status requires scope_kind='session'.")
        _require_non_empty_str(payload.get("text"), "status.text")
        _require_strict_bool(payload.get("can_stop"), "status.can_stop")

    elif kind == "feedback":
        if event.scope_kind != "session":
            raise JournalValidationError("feedback requires scope_kind='session'.")
        mid = _require_non_empty_str(payload.get("message_id") or message_id, "feedback.message_id")
        if message_id is not None and message_id != mid:
            raise JournalValidationError("Envelope message_id and payload.message_id disagree.")
        message_id = mid
        payload["message_id"] = mid
        if payload.get("rating") not in VALID_RATINGS:
            raise JournalValidationError(f"feedback.rating must be in {sorted(VALID_RATINGS)}.")
        if payload.get("comment") is not None and not isinstance(payload["comment"], str):
            raise JournalValidationError("feedback.comment must be a string or None.")

    elif kind == "model.preflight":
        model_call_id = _require_non_empty_str(model_call_id, "model_call_id")
        if attempt_no is not None:
            raise JournalValidationError("model.preflight must not have attempt_no.")
        sent = _require_strict_bool(payload.get("sent"), "model.preflight.sent")
        if not sent:
            _require_non_empty_str(payload.get("reason"), "model.preflight.reason")
            attempts_sent = payload.get("attempts_sent", 0)
            _require_strict_int(attempts_sent, "model.preflight.attempts_sent", minimum=0)
            payload["attempts_sent"] = attempts_sent
        if payload.get("input_tokens") is not None:
            _require_strict_int(payload["input_tokens"], "model.preflight.input_tokens", minimum=0)

    elif kind == "model.started":
        model_call_id = _require_non_empty_str(model_call_id, "model_call_id")
        attempt_no = _require_strict_int(attempt_no, "attempt_no", minimum=1)
        if role is None:
            raise JournalValidationError("model.started requires role.")
        turn_id = _require_non_empty_str(turn_id, "turn_id")
        payload.setdefault("attempt_no", attempt_no)
        if payload["attempt_no"] != attempt_no:
            raise JournalValidationError("Envelope attempt_no and payload.attempt_no disagree.")
        payload.setdefault("is_fixture", is_fixture)
        if fixture_ref is not None:
            payload.setdefault("fixture_ref", fixture_ref)

    elif kind == "model.finished":
        model_call_id = _require_non_empty_str(model_call_id, "model_call_id")
        attempt_no = _require_strict_int(attempt_no, "attempt_no", minimum=1)
        if role is None:
            raise JournalValidationError("model.finished requires role.")
        turn_id = _require_non_empty_str(turn_id, "turn_id")
        status = _require_non_empty_str(payload.get("status"), "model.finished.status")
        if "elapsed_ns" in payload and payload["elapsed_ns"] is not None:
            elapsed = _require_strict_int(payload["elapsed_ns"], "model.finished.elapsed_ns", minimum=0)
            if duration_ns is None:
                duration_ns = elapsed
        payload.setdefault("attempt_no", attempt_no)
        if payload["attempt_no"] != attempt_no:
            raise JournalValidationError("Envelope attempt_no and payload.attempt_no disagree.")
        payload.setdefault("is_fixture", is_fixture)
        if fixture_ref is not None:
            payload.setdefault("fixture_ref", fixture_ref)
        if status == "ok":
            if "expected_tool" in payload and payload["expected_tool"] is not None:
                _require_strict_bool(payload["expected_tool"], "model.finished.expected_tool")
            if "format_valid" in payload and payload["format_valid"] is not None:
                _require_strict_bool(payload["format_valid"], "model.finished.format_valid")
        else:
            # Transport/protocol failure without model reply must not carry reply or format_valid.
            if payload.get("output") is not None:
                raise JournalValidationError("Non-ok model.finished must have output=None.")
            if payload.get("thinking") is not None:
                raise JournalValidationError("Non-ok model.finished must have thinking=None.")
            if payload.get("format_valid") is not None:
                raise JournalValidationError("Non-ok model.finished must have format_valid=None.")

    elif kind == "tool.started":
        call_id = _require_non_empty_str(call_id, "call_id")
        _require_non_empty_str(payload.get("name"), "tool.started.name")
        if not isinstance(payload.get("args"), Mapping):
            raise JournalValidationError("tool.started.args must be a JSON object.")

    elif kind == "tool.rejected":
        _require_non_empty_str(payload.get("reason"), "tool.rejected.reason")
        executed = _require_strict_bool(payload.get("executed", False), "tool.rejected.executed")
        if executed is not False:
            raise JournalValidationError("tool.rejected must have executed=False.")
        payload["executed"] = False
        _require_strict_bool(payload.get("format_valid"), "tool.rejected.format_valid")
        if payload.get("fmt_json") is not None:
            _require_strict_bool(payload["fmt_json"], "tool.rejected.fmt_json")
        if payload.get("fmt_schema") is not None:
            _require_strict_bool(payload["fmt_schema"], "tool.rejected.fmt_schema")

    elif kind == "tool.finished":
        call_id = _require_non_empty_str(call_id, "call_id")
        tool_name = _require_non_empty_str(payload.get("name"), "tool.finished.name")
        if not isinstance(payload.get("args"), Mapping):
            raise JournalValidationError("tool.finished.args must be a JSON object.")
        outcome = payload.get("outcome")
        if outcome not in ("ok", "error"):
            raise JournalValidationError("tool.finished.outcome must be 'ok' or 'error'.")
        executed = _require_strict_bool(payload.get("executed", True), "tool.finished.executed")
        if executed is not True:
            raise JournalValidationError("tool.finished must have executed=True.")
        payload["executed"] = True
        if outcome == "ok":
            if "result" not in payload or not isinstance(payload["result"], Mapping):
                raise JournalValidationError("tool.finished(outcome='ok') requires object payload.result.")
            if "." in tool_name:
                payload["result"] = validate_observation_wire(payload["result"])
        else:
            if "error" not in payload or not isinstance(payload["error"], Mapping):
                raise JournalValidationError("tool.finished(outcome='error') requires object payload.error.")
            payload["error"] = validate_handle_error(payload["error"])
        payload.setdefault("is_fixture", is_fixture)
        if fixture_ref is not None:
            payload.setdefault("fixture_ref", fixture_ref)
        if payload.get("duration_ns") is not None:
            td = _require_strict_int(payload["duration_ns"], "tool.finished.duration_ns", minimum=0)
            if duration_ns is None:
                duration_ns = td

    elif kind == "agent.started":
        if event.scope_kind != "session":
            raise JournalValidationError("agent.started requires scope_kind='session'.")
        run_id = _require_non_empty_str(run_id, "run_id")
        parent_call_id = _require_non_empty_str(parent_call_id, "parent_call_id")
        server_id = _require_non_empty_str(server_id or payload.get("server_id"), "server_id")
        payload["server_id"] = server_id
        _require_non_empty_str(payload.get("task"), "agent.started.task")
        if role is None:
            role = "local"

    elif kind == "agent.finished":
        if event.scope_kind != "session":
            raise JournalValidationError("agent.finished requires scope_kind='session'.")
        run_id = _require_non_empty_str(run_id, "run_id")
        parent_call_id = _require_non_empty_str(parent_call_id, "parent_call_id")
        if "result" not in payload and "outcome" not in payload:
            raise JournalValidationError("agent.finished requires payload.result or payload.outcome.")
        if role is None:
            role = "local"
        if payload.get("duration_ns") is not None:
            ad = _require_strict_int(payload["duration_ns"], "agent.finished.duration_ns", minimum=0)
            if duration_ns is None:
                duration_ns = ad

    elif kind == "add.step":
        _require_non_empty_str(payload.get("step"), "add.step.step")
        _require_non_empty_str(payload.get("outcome"), "add.step.outcome")

    elif kind == "server.deleted":
        if event.scope_kind != "operation":
            raise JournalValidationError("server.deleted requires scope_kind='operation'.")
        sid = _require_non_empty_str(server_id or payload.get("server_id"), "server.deleted.server_id")
        if server_id is not None and server_id != sid:
            raise JournalValidationError("Envelope server_id and payload.server_id disagree.")
        server_id = sid
        payload["server_id"] = sid
        _require_non_empty_str(payload.get("server_name"), "server.deleted.server_name")
        _require_strict_bool(payload.get("host_reachable"), "server.deleted.host_reachable")
        _require_non_empty_str(payload.get("cleanup_outcome"), "server.deleted.cleanup_outcome")
        residual = payload.get("residual", [])
        if not isinstance(residual, list) or not all(isinstance(r, str) for r in residual):
            raise JournalValidationError("server.deleted.residual must be a list of strings.")
        payload["residual"] = residual
        if payload.get("warning") is not None and not isinstance(payload["warning"], str):
            raise JournalValidationError("server.deleted.warning must be a string or None.")

    elif kind == "system.error":
        _require_non_empty_str(payload.get("step"), "system.error.step")
        detail = payload.get("detail") if payload.get("detail") is not None else payload.get("cause")
        _require_non_empty_str(detail, "system.error.detail")
        payload["detail"] = detail

    elif kind == "request.started":
        req_id = _require_non_empty_str(payload.get("request_id") or request_id, "request.started.request_id")
        if request_id is not None and request_id != req_id:
            raise JournalValidationError("Envelope request_id and payload.request_id disagree.")
        request_id = req_id
        payload["request_id"] = req_id
        req_kind = payload.get("request_kind")
        if req_kind not in VALID_REQUEST_KINDS:
            raise JournalValidationError(f"Unsupported request_kind {req_kind!r}.")
        p_tmode = payload.get("trace_mode") or trace_mode
        if p_tmode not in VALID_TRACE_MODES:
            raise JournalValidationError(f"Unsupported request.started.trace_mode {p_tmode!r}.")
        trace_mode = p_tmode
        payload["trace_mode"] = p_tmode
        if payload.get("repeat_no") is not None:
            _require_strict_int(payload["repeat_no"], "request.started.repeat_no", minimum=1)
        if payload.get("started_mono_ns") is not None:
            _require_strict_int(payload["started_mono_ns"], "request.started.started_mono_ns", minimum=0)
        if "sli_excluded" in payload and payload["sli_excluded"] is not None:
            sli_excluded = _require_strict_bool(payload["sli_excluded"], "request.started.sli_excluded")

    elif kind == "request.finished":
        req_id = _require_non_empty_str(payload.get("request_id") or request_id, "request.finished.request_id")
        if request_id is not None and request_id != req_id:
            raise JournalValidationError("Envelope request_id and payload.request_id disagree.")
        request_id = req_id
        payload["request_id"] = req_id
        _require_non_empty_str(payload.get("outcome"), "request.finished.outcome")
        if payload.get("close_reason") is not None and payload["close_reason"] not in VALID_CLOSE_REASONS:
            raise JournalValidationError(f"Unsupported request.finished.close_reason {payload['close_reason']!r}.")
        if payload.get("duration_ns") is not None:
            d_ns = _require_strict_int(payload["duration_ns"], "request.finished.duration_ns", minimum=0)
            if duration_ns is None:
                duration_ns = d_ns
        if payload.get("duration_reason") is not None:
            dr = _require_non_empty_str(payload["duration_reason"], "request.finished.duration_reason")
            if dr not in VALID_DURATION_REASONS:
                raise JournalValidationError(f"Unsupported duration_reason {dr!r}.")
            if duration_reason is None:
                duration_reason = dr
        if payload.get("wait_ns") is not None:
            _require_strict_int(payload["wait_ns"], "request.finished.wait_ns", minimum=0)
        if payload.get("wait_reason") is not None and payload["wait_reason"] not in VALID_DURATION_REASONS:
            raise JournalValidationError(f"Unsupported wait_reason {payload['wait_reason']!r}.")

    elif kind == "turn.started":
        t_role = role or payload.get("role")
        if t_role not in VALID_ROLES:
            raise JournalValidationError(f"turn.started requires valid role, got {t_role!r}.")
        role = str(t_role)
        payload["role"] = role
        t_id = _require_non_empty_str(turn_id or payload.get("turn_id"), "turn.started.turn_id")
        turn_id = t_id
        payload["turn_id"] = t_id
        if payload.get("run_id") is not None and run_id is None:
            run_id = _require_non_empty_str(payload["run_id"], "turn.started.run_id")
        if payload.get("parent_call_id") is not None and parent_call_id is None:
            parent_call_id = _require_non_empty_str(payload["parent_call_id"], "turn.started.parent_call_id")
        if payload.get("server_id") is not None and server_id is None:
            server_id = _require_non_empty_str(payload["server_id"], "turn.started.server_id")
        if payload.get("started_mono_ns") is not None:
            _require_strict_int(payload["started_mono_ns"], "turn.started.started_mono_ns", minimum=0)

    elif kind == "turn.finished":
        t_role = role or payload.get("role")
        if t_role not in VALID_ROLES:
            raise JournalValidationError(f"turn.finished requires valid role, got {t_role!r}.")
        role = str(t_role)
        payload["role"] = role
        t_id = _require_non_empty_str(turn_id or payload.get("turn_id"), "turn.finished.turn_id")
        turn_id = t_id
        payload["turn_id"] = t_id
        _require_non_empty_str(payload.get("outcome"), "turn.finished.outcome")
        if payload.get("run_id") is not None and run_id is None:
            run_id = _require_non_empty_str(payload["run_id"], "turn.finished.run_id")
        if payload.get("parent_call_id") is not None and parent_call_id is None:
            parent_call_id = _require_non_empty_str(payload["parent_call_id"], "turn.finished.parent_call_id")
        if payload.get("server_id") is not None and server_id is None:
            server_id = _require_non_empty_str(payload["server_id"], "turn.finished.server_id")
        if payload.get("model_call_id") is not None and model_call_id is None:
            model_call_id = _require_non_empty_str(payload["model_call_id"], "turn.finished.model_call_id")
        if payload.get("call_id") is not None and call_id is None:
            call_id = _require_non_empty_str(payload["call_id"], "turn.finished.call_id")
        if payload.get("duration_ns") is not None:
            td_ns = _require_strict_int(payload["duration_ns"], "turn.finished.duration_ns", minimum=0)
            if duration_ns is None:
                duration_ns = td_ns
        if payload.get("duration_reason") is not None:
            td_reason = _require_non_empty_str(payload["duration_reason"], "turn.finished.duration_reason")
            if td_reason not in VALID_DURATION_REASONS:
                raise JournalValidationError(f"Unsupported duration_reason {td_reason!r}.")
            if duration_reason is None:
                duration_reason = td_reason

    elif kind == "state.read":
        _require_non_empty_str(payload.get("scope"), "state.read.scope")
        s_role = role or payload.get("role")
        if s_role not in VALID_ROLES:
            raise JournalValidationError(f"state.read requires valid role, got {s_role!r}.")
        role = str(s_role)
        payload["role"] = role
        t_id = _require_non_empty_str(turn_id or payload.get("turn_id"), "state.read.turn_id")
        turn_id = t_id
        payload["turn_id"] = t_id
        _require_non_empty_str(payload.get("field_name"), "state.read.field_name")
        _require_non_empty_str(payload.get("source"), "state.read.source")
        if payload.get("run_id") is not None and run_id is None:
            run_id = _require_non_empty_str(payload["run_id"], "state.read.run_id")

    elif kind == "state.write":
        _require_non_empty_str(payload.get("scope"), "state.write.scope")
        s_role = role or payload.get("role")
        if s_role not in VALID_ROLES:
            raise JournalValidationError(f"state.write requires valid role, got {s_role!r}.")
        role = str(s_role)
        payload["role"] = role
        t_id = _require_non_empty_str(turn_id or payload.get("turn_id"), "state.write.turn_id")
        turn_id = t_id
        payload["turn_id"] = t_id
        if payload.get("phase") not in VALID_STATE_WRITE_PHASES:
            raise JournalValidationError(
                f"state.write.phase must be one of {sorted(VALID_STATE_WRITE_PHASES)}."
            )
        _require_non_empty_str(payload.get("field_name"), "state.write.field_name")
        if payload.get("run_id") is not None and run_id is None:
            run_id = _require_non_empty_str(payload["run_id"], "state.write.run_id")
        if payload.get("call_id") is not None and call_id is None:
            call_id = _require_non_empty_str(payload["call_id"], "state.write.call_id")

    elif kind == "ssh.attempt":
        a_no = attempt_no if attempt_no is not None else payload.get("attempt_no")
        attempt_no = _require_strict_int(a_no, "ssh.attempt.attempt_no", minimum=0)
        payload["attempt_no"] = attempt_no
        if payload.get("outcome") not in VALID_SSH_ATTEMPT_OUTCOMES:
            raise JournalValidationError(
                f"ssh.attempt.outcome must be one of {sorted(VALID_SSH_ATTEMPT_OUTCOMES)}."
            )
        if payload.get("duration_ns") is not None:
            sd = _require_strict_int(payload["duration_ns"], "ssh.attempt.duration_ns", minimum=0)
            if duration_ns is None:
                duration_ns = sd
        term = payload.get("terminates_retry", False)
        _require_strict_bool(term, "ssh.attempt.terminates_retry")
        payload["terminates_retry"] = term

    try:
        payload_json = _canonical_json(payload)
    except (TypeError, ValueError) as exc:
        raise JournalValidationError("Journal event payload must be JSON-serializable.") from exc

    # Idempotency v2 fingerprint (01.2):
    # Computed BEFORE telemetry span open and BEFORE tool.finished auto trace_id/span_id enrichment.
    # Excludes automatic IDs (request_id, auto trace_id/span_id/parent_span_id, trace_mode, observed_at_utc).
    # Explicitly distinguishes caller-provided normalized `ts` vs absent `ts`.
    payload_for_hash = dict(payload)
    if kind == "tool.finished" and event.trace_id is None and event.span_id is None:
        payload_for_hash.pop("trace_id", None)
        payload_for_hash.pop("span_id", None)

    fingerprint_v2_obj = {
        "fingerprint_version": 2,
        "schema_version": event.schema_version,
        "env": env,
        "series_id": series_id,
        "scope_kind": event.scope_kind,
        "scope_id": scope_id,
        "ts_explicit": ts_explicit,
        "ts": ts_utc if ts_explicit else None,
        "kind": kind,
        "session_id": session_id,
        "operation_id": operation_id,
        "server_id": server_id,
        "role": role,
        "turn_id": turn_id,
        "run_id": run_id,
        "call_id": call_id,
        "parent_call_id": parent_call_id,
        "model_call_id": model_call_id,
        "attempt_no": attempt_no,
        "message_id": message_id,
        "is_fixture": is_fixture,
        "fixture_ref": fixture_ref,
        "explicit_trace_id": event.trace_id,
        "explicit_span_id": event.span_id,
        "payload": payload_for_hash,
    }
    content_hash = hashlib.sha256(_canonical_json(fingerprint_v2_obj).encode("utf-8")).hexdigest()

    is_public = event.scope_kind == "session" and kind in _PUBLIC_STREAM_KINDS

    return _NormalizedEvent(
        event_id=event_id,
        schema_version=event.schema_version,
        env=env,
        series_id=series_id,
        scope_kind=event.scope_kind,
        scope_id=scope_id,
        ts=ts_utc,
        ts_explicit=ts_explicit,
        clock_source=clock_source,
        kind=kind,
        is_public=is_public,
        session_id=session_id,
        operation_id=operation_id,
        server_id=server_id,
        role=role,
        turn_id=turn_id,
        run_id=run_id,
        call_id=call_id,
        parent_call_id=parent_call_id,
        model_call_id=model_call_id,
        attempt_no=attempt_no,
        message_id=message_id,
        is_fixture=is_fixture,
        fixture_ref=fixture_ref,
        trace_id=trace_id,
        span_id=span_id,
        request_id=request_id,
        parent_span_id=parent_span_id,
        trace_mode=trace_mode,
        duration_ns=duration_ns,
        duration_reason=duration_reason,
        sli_excluded=sli_excluded,
        payload=payload,
        payload_json=payload_json,
        content_hash=content_hash,
        content_hash_version=2,
        explicit_trace_id=event.trace_id,
        explicit_span_id=event.span_id,
    )


# ---------------------------------------------------------------------------
# JournalStore (U02 & U05)
# ---------------------------------------------------------------------------


class JournalStore:
    """Append-only SQLite technical journal, request correlation store, and U05 public history."""

    def __init__(
        self,
        engine: Engine,
        *,
        env: str = "client",
        series_id: str | None = None,
        fallback_logger: logging.Logger | None = None,
        event_logger: logging.Logger | None = None,
        telemetry: TelemetryRecorder | None = None,
        monotonic_ns_fn: Any | None = None,
        process_instance_id: str | None = None,
    ) -> None:
        if env not in VALID_ENVS:
            raise JournalValidationError(f"Unsupported default env {env!r}.")
        if series_id is not None:
            _require_non_empty_str(series_id, "series_id")
        if env == "client" and telemetry is not None and (
            telemetry.is_enabled or telemetry.exporter_count > 0
        ):
            raise ValueError(
                "Client journal forbids an enabled TelemetryRecorder or external exporters."
            )
        self._engine = engine
        self._env = env
        self._series_id = series_id
        self._fallback_logger = fallback_logger or logging.getLogger("stackhand.app.fallback")
        self._event_logger = event_logger
        self._telemetry = telemetry
        self._monotonic_ns_fn = monotonic_ns_fn if callable(monotonic_ns_fn) else time.monotonic_ns
        self._process_instance_id = process_instance_id or PROCESS_INSTANCE_ID
        self._runtime_lock = threading.RLock()

        # Active OTel span registries keyed per frozen OD-002 tuples:
        self._active_request_spans: dict[tuple[str, str, str], ActiveTelemetrySpan] = {}
        self._active_turn_spans: dict[tuple[str, str, str, str, str, str], ActiveTelemetrySpan] = {}
        self._active_model_spans: dict[tuple[str, str, str, int], ActiveTelemetrySpan] = {}
        self._active_tool_spans: dict[tuple[str, str, str, str], ActiveTelemetrySpan] = {}
        self._active_agent_spans: dict[tuple[str, str, str], ActiveTelemetrySpan] = {}

        # Active request handles & single-process monotonic start checkpoints
        self._active_requests: dict[tuple[str, str], ActiveRequestHandle] = {}
        self._requests_by_id: dict[str, ActiveRequestHandle] = {}
        self._session_open_mono: dict[str, tuple[int, str]] = {}
        self._step_start_mono: dict[tuple[Any, ...], tuple[int, str]] = {}

    @property
    def telemetry(self) -> TelemetryRecorder | None:
        return self._telemetry

    @property
    def engine(self) -> Engine:
        return self._engine

    @property
    def env(self) -> str:
        return self._env

    @property
    def series_id(self) -> str | None:
        return self._series_id

    @property
    def fallback_logger(self) -> logging.Logger:
        return self._fallback_logger

    @property
    def event_logger(self) -> logging.Logger | None:
        return self._event_logger

    @property
    def process_instance_id(self) -> str:
        return self._process_instance_id

    def now_monotonic_ns(self) -> int:
        return int(self._monotonic_ns_fn())

    def reset_runtime_state(self) -> None:
        """End any dangling in-memory OTel spans and clear all active request/timing maps."""
        with self._runtime_lock:
            for reg in (
                self._active_model_spans,
                self._active_tool_spans,
                self._active_turn_spans,
                self._active_agent_spans,
                self._active_request_spans,
            ):
                for span in list(reg.values()):
                    span.end(error_code="runtime_reset")
                reg.clear()
            self._active_requests.clear()
            self._requests_by_id.clear()
            self._session_open_mono.clear()
            self._step_start_mono.clear()

    def get_active_request(
        self,
        scope_kind: str,
        scope_id: str,
    ) -> ActiveRequestHandle | None:
        with self._runtime_lock:
            return self._active_requests.get((scope_kind, scope_id))

    def _emit_primary_log(
        self,
        *,
        norm: _NormalizedEvent,
        pos: JournalPosition,
        trace_mode: str | None,
    ) -> None:
        """Emit one strictly allowlisted ``SafeLogRecord`` line AFTER SQLite commit."""
        if self._event_logger is None:
            return
        raw_step = norm.payload.get("step") if isinstance(norm.payload.get("step"), str) else norm.kind
        raw_outcome = (
            norm.payload.get("outcome")
            or norm.payload.get("status")
            or norm.payload.get("reason")
        )
        eff_env: Literal["client", "eval"] = "eval" if norm.env == "eval" else "client"
        eff_mode: TraceMode | None = (
            cast(TraceMode, trace_mode)
            if trace_mode in ("otel_eval", "local_client", "eval_untraced")
            else None
        )
        if eff_env == "client":
            eff_mode = "local_client" if pos.trace_id is not None else None
        allow_spans = eff_env == "eval" and eff_mode == "otel_eval"
        safe_event = _to_safe_log_code(norm.kind, fallback="journal.event") or "journal.event"
        safe_scope_kind: Literal["session", "operation", "process"] = (
            "operation" if norm.scope_kind == "operation" else "session"
        )
        safe_entry = SafeLogRecord(
            observed_at_utc=pos.observed_at_utc or utc_now_iso(),
            level="INFO",
            env=eff_env,
            logger=self._event_logger.name,
            event=safe_event,
            trace_id=pos.trace_id,
            trace_mode=eff_mode,
            request_id=_to_safe_log_id(pos.request_id),
            scope_kind=safe_scope_kind,
            scope_id=_to_safe_log_id(norm.scope_id),
            unbound=(pos.request_id is None and pos.trace_id is None),
            step=_to_safe_log_code(raw_step, fallback=safe_event),
            outcome=_to_safe_log_code(raw_outcome),
            event_id=_to_safe_log_id(pos.event_id),
            span_id=pos.span_id if allow_spans else None,
            parent_span_id=pos.parent_span_id if allow_spans else None,
            seq=pos.seq,
            fallback=False,
            role=_to_safe_log_role(norm.role),
            turn_id=_to_safe_log_id(norm.turn_id),
            run_id=_to_safe_log_id(norm.run_id),
            call_id=_to_safe_log_id(norm.call_id),
            model_call_id=_to_safe_log_id(norm.model_call_id),
            attempt_no=norm.attempt_no if (norm.attempt_no is not None and norm.attempt_no >= 1) else None,
            duration_ns=norm.duration_ns if (norm.duration_ns is not None and norm.duration_ns >= 0) else None,
            is_fixture=bool(norm.is_fixture),
        )
        _emit_validated_safe_log(self._event_logger, logging.INFO, safe_entry)

    def _emit_append_fallback_log(
        self,
        *,
        norm: _NormalizedEvent,
        request_id: str | None,
        trace_id: str | None,
        trace_mode: str | None,
        storage_error: Exception,
    ) -> None:
        """Emit a strict ``SafeLogRecord`` fallback line WITHOUT ``seq`` on SQLite failure."""
        _ = storage_error
        eff_env: Literal["client", "eval"] = "eval" if norm.env == "eval" else "client"
        eff_mode: TraceMode | None = (
            cast(TraceMode, trace_mode)
            if trace_mode in ("otel_eval", "local_client", "eval_untraced")
            else None
        )
        if eff_env == "client":
            eff_mode = "local_client" if trace_id is not None else None
        raw_step = norm.payload.get("step") if isinstance(norm.payload.get("step"), str) else norm.kind
        safe_scope_kind: Literal["session", "operation", "process"] = (
            "operation" if norm.scope_kind == "operation" else "session"
        )
        safe_entry = SafeLogRecord(
            observed_at_utc=utc_now_iso(),
            level="ERROR",
            env=eff_env,
            logger=self._fallback_logger.name,
            event="journal.write.fallback",
            trace_id=trace_id,
            trace_mode=eff_mode,
            request_id=_to_safe_log_id(request_id),
            scope_kind=safe_scope_kind,
            scope_id=_to_safe_log_id(norm.scope_id),
            unbound=(request_id is None and trace_id is None),
            step=_to_safe_log_code(raw_step, fallback="journal.write"),
            outcome="storage_unavailable",
            reason_code="storage_unavailable",
            event_id=_to_safe_log_id(norm.event_id),
            seq=None,
            fallback=True,
            role=_to_safe_log_role(norm.role),
            turn_id=_to_safe_log_id(norm.turn_id),
            run_id=_to_safe_log_id(norm.run_id),
            call_id=_to_safe_log_id(norm.call_id),
            model_call_id=_to_safe_log_id(norm.model_call_id),
            attempt_no=norm.attempt_no if (norm.attempt_no is not None and norm.attempt_no >= 1) else None,
        )
        _emit_validated_safe_log(self._fallback_logger, logging.ERROR, safe_entry)

    # ------------------------------------------------------------------
    # Request Lifecycle & Monotonic Wait Tracking (O-01 / OD-002)
    # ------------------------------------------------------------------

    def start_request(
        self,
        *,
        scope_kind: str,
        scope_id: str,
        request_kind: RequestKind,
        request_id: str | None = None,
        session_id: str | None = None,
        operation_id: str | None = None,
        preflight_operation_id: str | None = None,
        command_id: str | None = None,
        eval_unit_ref: str | None = None,
        repeat_no: int | None = None,
        sli_excluded: bool | None = None,
        ts: datetime | str | None = None,
        clock_source: str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        started_mono_ns: int | None = None,
        event_id: str | None = None,
    ) -> ActiveRequestHandle:
        """Open a server-side request correlation root (OTel root in ``eval`` or local ID in ``client``)."""
        if scope_kind not in VALID_SCOPE_KINDS:
            raise JournalValidationError(f"Unsupported scope_kind {scope_kind!r}.")
        _require_non_empty_str(scope_id, "scope_id")
        if request_kind not in VALID_REQUEST_KINDS:
            raise JournalValidationError(f"Unsupported request_kind {request_kind!r}.")
        eff_env = env if env is not None else self._env
        if eff_env not in VALID_ENVS:
            raise JournalValidationError(f"Unsupported env {eff_env!r}.")
        if repeat_no is not None:
            _require_strict_int(repeat_no, "repeat_no", minimum=1)

        req_id = _require_non_empty_str(request_id or make_request_id(), "request_id")
        eff_session_id = session_id if session_id is not None else (scope_id if scope_kind == "session" else None)
        eff_operation_id = (
            operation_id
            if operation_id is not None
            else (scope_id if scope_kind == "operation" else None)
        )
        eff_sli_excluded = (
            bool(sli_excluded)
            if sli_excluded is not None
            else request_kind in ("eval_node_isolate", "eval_system", "replay")
        )
        mono_start = int(started_mono_ns) if started_mono_ns is not None else self.now_monotonic_ns()
        observed_start = utc_now_iso()

        root_span: ActiveTelemetrySpan | None = None
        trace_mode: TraceMode
        trace_id: str
        root_span_id: str | None = None

        if eff_env == "eval" and self._telemetry is not None and self._telemetry.is_enabled:
            root_span = self._telemetry.start_request_root_span(
                request_id=req_id,
                request_kind=request_kind,
                scope_kind=scope_kind,
                scope_id=scope_id,
                session_id=eff_session_id,
                operation_id=eff_operation_id,
                preflight_operation_id=preflight_operation_id,
                eval_unit_ref=eval_unit_ref,
                repeat_no=repeat_no,
                sli_excluded=eff_sli_excluded,
            )
        if root_span is not None:
            trace_mode = "otel_eval"
            trace_id = root_span.trace_id
            root_span_id = root_span.span_id
        else:
            trace_mode = "local_client" if eff_env == "client" else "eval_untraced"
            trace_id = make_local_trace_id()

        telemetry_parent = TelemetryParentContext(
            request_id=req_id,
            trace_id=trace_id,
            trace_mode=trace_mode,
            root_span_id=root_span_id if trace_mode == "otel_eval" else None,
            parent_span_id=root_span_id if trace_mode == "otel_eval" else None,
            parent_span=root_span if trace_mode == "otel_eval" else None,
        )
        handle = ActiveRequestHandle(
            request_id=req_id,
            trace_id=trace_id,
            trace_mode=trace_mode,
            scope_kind=scope_kind,
            scope_id=scope_id,
            request_kind=request_kind,
            telemetry_parent=telemetry_parent,
            root_span_id=root_span_id,
            started_mono_ns=mono_start,
            process_instance_id=self._process_instance_id,
            sli_excluded=eff_sli_excluded,
            preflight_operation_id=preflight_operation_id,
            eval_unit_ref=eval_unit_ref,
            repeat_no=repeat_no,
        )

        payload: dict[str, Any] = {
            "request_id": req_id,
            "request_kind": request_kind,
            "trace_mode": trace_mode,
            "command_id": command_id,
            "preflight_operation_id": preflight_operation_id,
            "eval_unit_ref": eval_unit_ref,
            "repeat_no": repeat_no,
            "sli_excluded": eff_sli_excluded,
            "started_mono_ns": mono_start,
            "process_instance_id": self._process_instance_id,
        }
        start_event = JournalEventInput(
            event_id=event_id or f"evt-req-start-{req_id}",
            scope_kind=scope_kind,
            scope_id=scope_id,
            kind="request.started",
            payload=payload,
            session_id=eff_session_id,
            operation_id=eff_operation_id,
            request_id=req_id,
            trace_id=trace_id,
            span_id=root_span_id,
            parent_span_id=None,
            trace_mode=trace_mode,
            clock_source=clock_source,
            sli_excluded=eff_sli_excluded,
            ts=ts,
            env=eff_env,
            series_id=series_id,
            parent_context=telemetry_parent,
        )
        norm = _validate_and_normalize_event(
            start_event,
            default_env=self._env,
            default_series_id=self._series_id,
        )

        try:
            with immediate_transaction(self._engine) as db_session:
                req_row = db_session.get(RequestRecordRow, req_id)
                if req_row is None:
                    db_session.add(
                        RequestRecordRow(
                            request_id=req_id,
                            env=eff_env,
                            scope_kind=scope_kind,
                            scope_id=scope_id,
                            session_id=eff_session_id,
                            operation_id=eff_operation_id,
                            preflight_operation_id=preflight_operation_id,
                            request_kind=request_kind,
                            trace_id=trace_id,
                            root_span_id=root_span_id,
                            trace_mode=trace_mode,
                            process_instance_id=self._process_instance_id,
                            started_at_utc=observed_start,
                            started_mono_ns=mono_start,
                            ended_at_utc=None,
                            ended_mono_ns=None,
                            outcome=None,
                            close_reason=None,
                            response_message_id=None,
                            duration_ns=None,
                            duration_reason="unterminated",
                            wait_ns=0,
                            wait_reason=None,
                            minimal_e2e_ns=None,
                            minimal_e2e_reason="not_measured",
                            minimal_e2e_method=None,
                            eval_unit_ref=eval_unit_ref,
                            repeat_no=repeat_no,
                            sli_excluded=eff_sli_excluded,
                        )
                    )
                    db_session.flush()
                pos = self._append_in_session(
                    db_session,
                    norm,
                    resolved_request_id=req_id,
                    resolved_trace_id=trace_id,
                    resolved_span_id=root_span_id,
                    resolved_parent_span_id=None,
                    resolved_trace_mode=trace_mode,
                    resolved_sli_excluded=eff_sli_excluded,
                    observed_at_utc=observed_start,
                )
        except (SQLAlchemyError, OSError) as exc:
            if root_span is not None:
                root_span.end(error_code="journal_storage_error")
            self._emit_append_fallback_log(
                norm=norm,
                request_id=req_id,
                trace_id=trace_id,
                trace_mode=trace_mode,
                storage_error=exc,
            )
            raise JournalStorageError("Failed to start request record.") from exc
        except Exception:
            if root_span is not None:
                root_span.end(error_code="journal_validation_error")
            raise

        with self._runtime_lock:
            if root_span is not None:
                self._active_request_spans[(scope_kind, scope_id, req_id)] = root_span
            self._active_requests[(scope_kind, scope_id)] = handle
            self._requests_by_id[req_id] = handle

        if not pos.deduplicated:
            self._emit_primary_log(norm=norm, pos=pos, trace_mode=trace_mode)
        return handle

    def record_wait_started(
        self,
        request_id: str,
        *,
        wait_id: str,
        wait_kind: Literal["question", "card"],
        presented_mono_ns: int | None = None,
    ) -> None:
        """Record the monotonic start boundary of a ``question`` or ``card`` wait."""
        _require_non_empty_str(request_id, "request_id")
        _require_non_empty_str(wait_id, "wait_id")
        if wait_kind not in VALID_REQUEST_WAIT_KINDS:
            raise JournalValidationError(f"Unsupported request wait_kind {wait_kind!r}.")
        mono_ns = int(presented_mono_ns) if presented_mono_ns is not None else self.now_monotonic_ns()
        try:
            with immediate_transaction(self._engine) as db_session:
                existing = db_session.get(RequestWaitRow, (request_id, wait_id))
                if existing is not None:
                    return
                if db_session.get(RequestRecordRow, request_id) is None:
                    return
                db_session.add(
                    RequestWaitRow(
                        request_id=request_id,
                        wait_id=wait_id,
                        wait_kind=wait_kind,
                        presented_mono_ns=mono_ns,
                        resolved_mono_ns=None,
                        close_kind=None,
                        process_instance_id=self._process_instance_id,
                    )
                )
                db_session.flush()
        except (SQLAlchemyError, OSError) as exc:
            raise JournalStorageError("Failed to persist request wait start.") from exc

    def record_wait_resolved(
        self,
        request_id: str,
        *,
        wait_id: str | None = None,
        close_kind: str = "input_accepted",
        resolved_mono_ns: int | None = None,
    ) -> None:
        """Record the monotonic end boundary for an open wait (or all open waits of ``request_id``)."""
        _require_non_empty_str(request_id, "request_id")
        mono_ns = int(resolved_mono_ns) if resolved_mono_ns is not None else self.now_monotonic_ns()
        try:
            with immediate_transaction(self._engine) as db_session:
                if wait_id is not None:
                    row = db_session.get(RequestWaitRow, (request_id, wait_id))
                    if row is not None and row.resolved_mono_ns is None:
                        row.resolved_mono_ns = mono_ns
                        row.close_kind = close_kind
                        db_session.flush()
                    return
                open_rows = db_session.scalars(
                    select(RequestWaitRow).where(
                        RequestWaitRow.request_id == request_id,
                        RequestWaitRow.resolved_mono_ns.is_(None),
                    )
                ).all()
                for row in open_rows:
                    row.resolved_mono_ns = mono_ns
                    row.close_kind = close_kind
                db_session.flush()
        except (SQLAlchemyError, OSError) as exc:
            raise JournalStorageError("Failed to persist request wait end.") from exc

    def finish_request(
        self,
        request_id: str,
        *,
        outcome: str,
        close_reason: str | None = None,
        response_message_id: str | None = None,
        ended_mono_ns: int | None = None,
        ts: datetime | str | None = None,
        clock_source: str | None = None,
        event_id: str | None = None,
    ) -> RequestRecord | None:
        """Finalize a request root, persist monotonic ``duration_ns`` & ``wait_ns``, and end OTel root span."""
        _require_non_empty_str(request_id, "request_id")
        _require_non_empty_str(outcome, "outcome")
        if close_reason is not None and close_reason not in VALID_CLOSE_REASONS:
            raise JournalValidationError(f"Unsupported close_reason {close_reason!r}.")

        mono_end = int(ended_mono_ns) if ended_mono_ns is not None else self.now_monotonic_ns()
        observed_end = utc_now_iso()

        with self._runtime_lock:
            active_handle = self._requests_by_id.get(request_id)

        norm: _NormalizedEvent | None = None
        pos: JournalPosition | None = None
        verified: RequestRecord | None = None
        root_span: ActiveTelemetrySpan | None = None
        scope_key: tuple[str, str] | None = None

        try:
            with immediate_transaction(self._engine) as db_session:
                req_row = db_session.get(RequestRecordRow, request_id)
                if req_row is None:
                    return None

                scope_key = (req_row.scope_kind, req_row.scope_id)

                # Close any still-open wait intervals at request termination (e.g. stop / replace / error).
                open_waits = db_session.scalars(
                    select(RequestWaitRow).where(
                        RequestWaitRow.request_id == request_id,
                        RequestWaitRow.resolved_mono_ns.is_(None),
                    )
                ).all()
                for w_row in open_waits:
                    w_row.resolved_mono_ns = mono_end
                    w_row.close_kind = close_reason or outcome

                all_waits = db_session.scalars(
                    select(RequestWaitRow).where(RequestWaitRow.request_id == request_id)
                ).all()

                # Compute single-process monotonic request duration (NEVER subtract ts or UTC!).
                duration_ns: int | None = None
                duration_reason: str | None = None
                if (
                    req_row.process_instance_id is not None
                    and req_row.process_instance_id != self._process_instance_id
                ):
                    duration_ns = None
                    duration_reason = "process_changed"
                elif req_row.started_mono_ns is None or mono_end < req_row.started_mono_ns:
                    duration_ns = None
                    duration_reason = "boundary_lost"
                else:
                    duration_ns = int(mono_end) - int(req_row.started_mono_ns)
                    duration_reason = None

                # Compute non-overlapping wait_ns across question/card waits.
                msg_payloads = db_session.scalars(
                    select(JournalEventRow.payload).where(
                        JournalEventRow.request_id == request_id,
                        JournalEventRow.kind == "message",
                    )
                ).all()
                observed_wait_ids: set[str] = set()
                for raw_p in msg_payloads:
                    parsed_p = json.loads(raw_p)
                    if parsed_p.get("public_kind") in ("question", "card"):
                        wid = parsed_p.get("wait_id")
                        if isinstance(wid, str) and wid.strip():
                            observed_wait_ids.add(wid)

                wait_ns, wait_reason = _compute_wait_total_from_rows(
                    all_waits,
                    expected_process_id=req_row.process_instance_id,
                    observed_wait_ids=observed_wait_ids,
                )

                req_row.ended_at_utc = observed_end
                req_row.ended_mono_ns = mono_end
                req_row.outcome = outcome
                req_row.close_reason = close_reason
                if response_message_id is not None:
                    req_row.response_message_id = response_message_id
                req_row.duration_ns = duration_ns
                req_row.duration_reason = duration_reason
                req_row.wait_ns = wait_ns
                req_row.wait_reason = wait_reason
                db_session.flush()

                fin_payload: dict[str, Any] = {
                    "request_id": request_id,
                    "outcome": outcome,
                    "close_reason": close_reason,
                    "response_message_id": req_row.response_message_id,
                    "duration_ns": duration_ns,
                    "duration_reason": duration_reason,
                    "wait_ns": wait_ns,
                    "wait_reason": wait_reason,
                    "minimal_e2e_ns": req_row.minimal_e2e_ns,
                    "minimal_e2e_method": req_row.minimal_e2e_method,
                    "minimal_e2e_reason": req_row.minimal_e2e_reason,
                }
                fin_event = JournalEventInput(
                    event_id=event_id or f"evt-req-fin-{request_id}",
                    scope_kind=req_row.scope_kind,
                    scope_id=req_row.scope_id,
                    kind="request.finished",
                    payload=fin_payload,
                    session_id=req_row.session_id,
                    operation_id=req_row.operation_id,
                    message_id=req_row.response_message_id,
                    request_id=request_id,
                    trace_id=req_row.trace_id,
                    span_id=req_row.root_span_id,
                    parent_span_id=None,
                    trace_mode=req_row.trace_mode,
                    clock_source=clock_source,
                    duration_ns=duration_ns,
                    duration_reason=duration_reason,
                    sli_excluded=bool(req_row.sli_excluded),
                    ts=ts,
                    env=req_row.env,
                )
                norm = _validate_and_normalize_event(
                    fin_event,
                    default_env=self._env,
                    default_series_id=self._series_id,
                )
                pos = self._append_in_session(
                    db_session,
                    norm,
                    resolved_request_id=request_id,
                    resolved_trace_id=req_row.trace_id,
                    resolved_span_id=req_row.root_span_id,
                    resolved_parent_span_id=None,
                    resolved_trace_mode=req_row.trace_mode,
                    resolved_sli_excluded=bool(req_row.sli_excluded),
                    observed_at_utc=observed_end,
                )
                verified = _build_verified_request_record(db_session, req_row)
        except (SQLAlchemyError, OSError) as exc:
            self.release_request_spans(request_id, error_code="journal_storage_error")
            raise JournalStorageError("Failed to finish request record.") from exc

        with self._runtime_lock:
            self._requests_by_id.pop(request_id, None)
            if scope_key is not None:
                cur = self._active_requests.get(scope_key)
                if cur is not None and cur.request_id == request_id:
                    self._active_requests.pop(scope_key, None)
                root_span = self._active_request_spans.pop(
                    (scope_key[0], scope_key[1], request_id), None
                )
                # Close any lingering turn spans bound to this request.
                for tkey in [
                    k for k in self._active_turn_spans if k[0] == scope_key[0] and k[1] == scope_key[1] and k[2] == request_id
                ]:
                    self._active_turn_spans.pop(tkey).end(error_code=close_reason or outcome)
            elif active_handle is not None:
                root_span = self._active_request_spans.pop(
                    (active_handle.scope_kind, active_handle.scope_id, request_id), None
                )

        if root_span is not None:
            is_err = outcome in ("internal_error", "failed", "install_failed", "error") or close_reason == "internal_error"
            end_attrs: dict[str, Any] = {"stackhand.request.outcome": outcome}
            if pos is not None:
                end_attrs["stackhand.event_id"] = pos.event_id
            if close_reason is not None:
                end_attrs["stackhand.close_reason"] = close_reason
            if verified is not None and verified.duration_ns is not None:
                end_attrs["stackhand.duration_ns"] = verified.duration_ns
            if verified is not None and verified.wait_ns is not None:
                end_attrs["stackhand.wait_ns"] = verified.wait_ns
            root_span.end(
                error_code=(close_reason or outcome) if is_err else None,
                attributes=end_attrs,
            )

        if norm is not None and pos is not None and not pos.deduplicated:
            self._emit_primary_log(
                norm=norm,
                pos=pos,
                trace_mode=verified.trace_mode if verified is not None else norm.trace_mode,
            )
        return verified

    def release_request_spans(
        self,
        request_id: str,
        *,
        error_code: str | None = None,
    ) -> None:
        """Release in-memory spans and active bindings for a request without fabricating a SQLite finish."""
        with self._runtime_lock:
            handle = self._requests_by_id.pop(request_id, None)
            if handle is not None:
                skey = (handle.scope_kind, handle.scope_id)
                cur = self._active_requests.get(skey)
                if cur is not None and cur.request_id == request_id:
                    self._active_requests.pop(skey, None)
                for mkey in [k for k in self._active_model_spans if k[0] == skey[0] and k[1] == skey[1]]:
                    self._active_model_spans.pop(mkey).end(error_code=error_code)
                for tkey in [k for k in self._active_tool_spans if k[0] == skey[0] and k[1] == skey[1]]:
                    self._active_tool_spans.pop(tkey).end(error_code=error_code)
                for akey in [k for k in self._active_agent_spans if k[0] == skey[0] and k[1] == skey[1]]:
                    self._active_agent_spans.pop(akey).end(error_code=error_code)
                for turn_key in [
                    k for k in self._active_turn_spans if k[0] == skey[0] and k[1] == skey[1] and k[2] == request_id
                ]:
                    self._active_turn_spans.pop(turn_key).end(error_code=error_code)
                root_span = self._active_request_spans.pop((skey[0], skey[1], request_id), None)
                if root_span is not None:
                    root_span.end(error_code=error_code)

    def record_minimal_e2e_measurement(
        self,
        *,
        request_id: str,
        minimal_e2e_ns: int | None,
        method: str = "sender_monotonic_ns",
        reason: str | None = None,
        ts: datetime | str | None = None,
        clock_source: str | None = None,
        event_id: str | None = None,
    ) -> JournalPosition:
        """Persist sender-measured ``minimal_e2e_ns`` for ``request_id`` (01.4 / §3.2)."""
        _require_non_empty_str(request_id, "request_id")
        _require_non_empty_str(method, "method")
        if minimal_e2e_ns is not None:
            _require_strict_int(minimal_e2e_ns, "minimal_e2e_ns", minimum=0)
        if reason is not None and reason not in VALID_DURATION_REASONS:
            raise JournalValidationError(f"Unsupported minimal_e2e_reason {reason!r}.")

        try:
            with Session(self._engine, expire_on_commit=False) as db_session:
                req_row = db_session.get(RequestRecordRow, request_id)
                if req_row is None:
                    raise JournalNotFoundError(f"Request {request_id!r} not found.")
                scope_kind = req_row.scope_kind
                scope_id = req_row.scope_id
                req_env = req_row.env
                req_trace_id = req_row.trace_id
                req_trace_mode = req_row.trace_mode
                req_sli_excluded = bool(req_row.sli_excluded)
        except JournalNotFoundError:
            raise
        except (SQLAlchemyError, OSError) as exc:
            raise JournalStorageError("Failed to look up request for minimal_e2e_ns.") from exc

        pos = self.append(
            JournalEventInput(
                event_id=event_id or f"evt-min-e2e-{request_id}",
                scope_kind=scope_kind,
                scope_id=scope_id,
                kind="add.step",
                payload={
                    "step": "minimal_e2e_measurement",
                    "outcome": "measured" if minimal_e2e_ns is not None else (reason or "not_measured"),
                    "request_id": request_id,
                    "minimal_e2e_ns": minimal_e2e_ns,
                    "minimal_e2e_method": method,
                    "minimal_e2e_reason": reason,
                },
                request_id=request_id,
                trace_id=req_trace_id,
                trace_mode=req_trace_mode,
                duration_ns=minimal_e2e_ns,
                duration_reason=reason,
                clock_source=clock_source,
                sli_excluded=req_sli_excluded,
                ts=ts,
                env=req_env,
            )
        )
        return pos

    @contextmanager
    def open_technical_request(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        request_kind: RequestKind = "eval_node_isolate",
        eval_unit_ref: str,
        repeat_no: int,
        request_id: str | None = None,
        ts: datetime | str | None = None,
        clock_source: str | None = None,
        env: str | None = None,
        series_id: str | None = None,
    ) -> Iterator[ActiveRequestHandle]:
        """Context manager for direct non-REST eval runs (01.3 / O-01-T09), isolated from product SLIs."""
        handle = self.start_request(
            scope_kind=scope_kind,
            scope_id=scope_id,
            request_kind=request_kind,
            request_id=request_id,
            eval_unit_ref=eval_unit_ref,
            repeat_no=repeat_no,
            sli_excluded=True,
            ts=ts,
            clock_source=clock_source,
            env=env,
            series_id=series_id,
        )
        completed = False
        try:
            yield handle
            completed = True
        except BaseException:
            self.finish_request(
                handle.request_id,
                outcome="internal_error",
                close_reason="internal_error",
                clock_source=clock_source,
            )
            raise
        finally:
            if completed:
                existing = self.get_request_record(handle.request_id)
                if existing is not None and existing.outcome is None:
                    self.finish_request(
                        handle.request_id,
                        outcome="completed",
                        clock_source=clock_source,
                    )

    def close_interrupted_tool_span(
        self,
        scope_kind: str,
        scope_id: str,
        *,
        run_id: str | None = None,
        call_id: str,
        close_reason: str,
        closed_event_id: str | None = None,
    ) -> bool:
        """Close an active tool span interrupted by session closure, tagging interruption metadata."""
        tkey = (scope_kind, scope_id, run_id or "", call_id)
        with self._runtime_lock:
            span = self._active_tool_spans.pop(tkey, None)
        if span is None:
            return False
        attrs: dict[str, Any] = {
            "stackhand.interrupted": True,
            "stackhand.close_reason": close_reason,
        }
        if closed_event_id is not None:
            attrs["stackhand.closed_event_id"] = closed_event_id
        span.end(error_code=close_reason, attributes=attrs)
        return True

    # ------------------------------------------------------------------
    # Core Transactional Append (Idempotency v2 BEFORE Span Opening)
    # ------------------------------------------------------------------

    def _matches_existing_event(
        self,
        existing: JournalEventRow,
        norm: _NormalizedEvent,
    ) -> bool:
        if existing.content_hash_version >= 2:
            return existing.content_hash == norm.content_hash
        # Legacy v1 row fallback comparison
        effective_ts = norm.ts if norm.ts_explicit else existing.ts
        v1_hash = _compute_v1_compat_hash(norm, effective_ts=effective_ts)
        return existing.content_hash == v1_hash

    def _resolve_active_request_for_event(
        self,
        norm: _NormalizedEvent,
        parent_context: Any | None,
    ) -> TelemetryParentContext | None:
        if isinstance(parent_context, TelemetryParentContext):
            return parent_context
        with self._runtime_lock:
            if norm.request_id is not None:
                found = self._requests_by_id.get(norm.request_id)
                if found is not None:
                    return found.telemetry_parent
            if norm.kind not in ("session.opened", "feedback"):
                active = self._active_requests.get((norm.scope_kind, norm.scope_id))
                if active is not None:
                    return active.telemetry_parent
        return None

    def _lookup_active_tool_span_locked(
        self,
        scope_kind: str,
        scope_id: str,
        parent_call_id: str | None,
        run_id: str | None,
    ) -> ActiveTelemetrySpan | None:
        if not isinstance(parent_call_id, str) or not parent_call_id.strip():
            return None
        # Check outer orchestrator/delegate tool span (run_id="") first, then same run_id.
        span = self._active_tool_spans.get((scope_kind, scope_id, "", parent_call_id))
        if span is not None:
            return span
        if run_id:
            return self._active_tool_spans.get((scope_kind, scope_id, run_id, parent_call_id))
        return None

    def _resolve_parent_span_or_context_locked(
        self,
        norm: _NormalizedEvent,
        *,
        req_parent: TelemetryParentContext | None,
        explicit_parent_context: Any | None,
    ) -> tuple[ActiveTelemetrySpan | None, Any | None]:
        """Resolve explicit parent span/context without ever falling back to ambient global OTel context."""
        eff_req_id = norm.request_id or (req_parent.request_id if req_parent is not None else None)

        if norm.kind in ("model.started", "tool.started"):
            # Priority: active turn span -> active agent span -> active parent tool span -> request root
            if norm.role is not None and norm.turn_id is not None:
                turn_key = (
                    norm.scope_kind,
                    norm.scope_id,
                    eff_req_id or "",
                    norm.role,
                    norm.run_id or "",
                    norm.turn_id,
                )
                turn_span = self._active_turn_spans.get(turn_key)
                if turn_span is not None:
                    return turn_span, None
            if norm.run_id is not None:
                agent_span = self._active_agent_spans.get((norm.scope_kind, norm.scope_id, norm.run_id))
                if agent_span is not None:
                    return agent_span, None
            tool_parent = self._lookup_active_tool_span_locked(
                norm.scope_kind, norm.scope_id, norm.parent_call_id, norm.run_id
            )
            if tool_parent is not None:
                return tool_parent, None

        elif norm.kind == "turn.started":
            if norm.run_id is not None:
                agent_span = self._active_agent_spans.get((norm.scope_kind, norm.scope_id, norm.run_id))
                if agent_span is not None:
                    return agent_span, None
            tool_parent = self._lookup_active_tool_span_locked(
                norm.scope_kind, norm.scope_id, norm.parent_call_id, norm.run_id
            )
            if tool_parent is not None:
                return tool_parent, None

        elif norm.kind == "agent.started":
            tool_parent = self._lookup_active_tool_span_locked(
                norm.scope_kind, norm.scope_id, norm.parent_call_id, None
            )
            if tool_parent is not None:
                return tool_parent, None

        if eff_req_id is not None:
            req_span = self._active_request_spans.get((norm.scope_kind, norm.scope_id, eff_req_id))
            if req_span is not None:
                return req_span, None
        if req_parent is not None and req_parent.parent_span is not None:
            if hasattr(req_parent.parent_span, "as_parent_context"):
                return req_parent.parent_span, None
            return None, req_parent.parent_span
        if explicit_parent_context is not None:
            return None, explicit_parent_context
        return None, None

    def _prepare_telemetry_for_new_event(
        self,
        norm: _NormalizedEvent,
        *,
        req_parent: TelemetryParentContext | None,
        explicit_parent_context: Any | None,
    ) -> tuple[
        str | None,  # resolved_request_id
        str | None,  # resolved_trace_id
        str | None,  # resolved_span_id
        str | None,  # resolved_parent_span_id
        str | None,  # resolved_trace_mode
        bool,        # resolved_sli_excluded
        tuple[str, tuple[Any, ...]] | None,  # opened_span_ref (registry_name, key)
        tuple[str, ActiveTelemetrySpan] | None,  # closing_span_ref (kind, span)
    ]:
        """Open/match OTel span ONLY for genuinely NEW events inside the immediate write transaction."""
        eff_request_id = norm.request_id or (req_parent.request_id if req_parent is not None else None)
        with self._runtime_lock:
            req_handle = self._requests_by_id.get(eff_request_id) if eff_request_id is not None else None
        eff_sli_excluded = norm.sli_excluded or (
            req_handle.sli_excluded if req_handle is not None else False
        )
        eff_trace_mode = norm.trace_mode or (req_parent.trace_mode if req_parent is not None else None)
        eff_trace_id = norm.trace_id or (req_parent.trace_id if req_parent is not None else None)
        eff_span_id = norm.span_id
        eff_parent_span_id = norm.parent_span_id

        opened_ref: tuple[str, tuple[Any, ...]] | None = None
        closing_ref: tuple[str, ActiveTelemetrySpan] | None = None

        otel_active = (
            self._telemetry is not None
            and self._telemetry.is_enabled
            and norm.env == "eval"
        )
        if not otel_active or self._telemetry is None:
            # Local client or eval_untraced: NEVER open spans, NEVER populate span_id/parent_span_id.
            if eff_trace_mode in ("local_client", "eval_untraced"):
                eff_span_id = None
                eff_parent_span_id = None
            return (
                eff_request_id,
                eff_trace_id,
                eff_span_id,
                eff_parent_span_id,
                eff_trace_mode,
                eff_sli_excluded,
                None,
                None,
            )

        with self._runtime_lock:
            parent_span, parent_ctx = self._resolve_parent_span_or_context_locked(
                norm,
                req_parent=req_parent,
                explicit_parent_context=explicit_parent_context,
            )

            # Note: checking `eff_span_id is None` (NOT `eff_trace_id is None`) guarantees that
            # pre-populated request `trace_id` NEVER suppresses child span creation (01.1 / O-01 #2)!
            if (
                norm.kind == "model.started"
                and eff_span_id is None
                and norm.model_call_id is not None
                and norm.attempt_no is not None
                and norm.role is not None
                and norm.turn_id is not None
            ):
                extra_attrs: dict[str, Any] = {"stackhand.is_fixture": bool(norm.is_fixture)}
                for payload_key, attr_key in (
                    ("model_hash", "stackhand.model_hash"),
                    ("prompt_hash", "stackhand.prompt_hash"),
                    ("request_body_sha256", "stackhand.request_body_sha256"),
                    ("attempt_id", "stackhand.attempt_id"),
                    ("input_tokens", "stackhand.input_tokens"),
                ):
                    if norm.payload.get(payload_key) is not None:
                        extra_attrs[attr_key] = norm.payload[payload_key]
                raw_model = norm.payload.get("model")
                safe_in = norm.payload.get("safe_input") if isinstance(norm.payload.get("safe_input"), Mapping) else None
                span = self._telemetry.start_model_span(
                    session_id=norm.scope_id,
                    role=norm.role,
                    turn_id=norm.turn_id,
                    model_call_id=norm.model_call_id,
                    attempt_no=norm.attempt_no,
                    model=raw_model if isinstance(raw_model, str) else None,
                    request_id=eff_request_id,
                    run_id=norm.run_id,
                    server_id=norm.server_id,
                    safe_input=safe_in,
                    attributes=extra_attrs,
                    parent_span=parent_span,
                    parent_context=parent_ctx,
                )
                if span is not None:
                    mkey = (norm.scope_kind, norm.scope_id, norm.model_call_id, norm.attempt_no)
                    self._active_model_spans[mkey] = span
                    opened_ref = ("model", mkey)
                    eff_trace_id = span.trace_id
                    eff_span_id = span.span_id
                    eff_parent_span_id = span.parent_span_id
                    eff_trace_mode = "otel_eval"

            elif (
                norm.kind == "model.finished"
                and norm.model_call_id is not None
                and norm.attempt_no is not None
            ):
                mkey = (norm.scope_kind, norm.scope_id, norm.model_call_id, norm.attempt_no)
                existing_span = self._active_model_spans.get(mkey)
                if existing_span is not None:
                    closing_ref = ("model", existing_span)
                    if eff_span_id is None:
                        eff_trace_id = existing_span.trace_id
                        eff_span_id = existing_span.span_id
                        eff_parent_span_id = existing_span.parent_span_id
                        eff_trace_mode = "otel_eval"

            elif (
                norm.kind == "tool.started"
                and eff_span_id is None
                and norm.call_id is not None
                and isinstance(norm.payload.get("name"), str)
                and str(norm.payload["name"]).strip()
            ):
                extra_attrs = {"stackhand.is_fixture": bool(norm.is_fixture)}
                tool_class = norm.payload.get("tool_class")
                if isinstance(tool_class, str) and tool_class.strip():
                    extra_attrs["stackhand.tool_class"] = tool_class.strip()
                safe_in = (
                    norm.payload.get("safe_input")
                    if isinstance(norm.payload.get("safe_input"), Mapping)
                    else None
                )
                span = self._telemetry.start_tool_span(
                    session_id=norm.scope_id,
                    call_id=norm.call_id,
                    tool_name=str(norm.payload["name"]),
                    request_id=eff_request_id,
                    turn_id=norm.turn_id,
                    run_id=norm.run_id,
                    parent_call_id=norm.parent_call_id,
                    model_call_id=norm.model_call_id,
                    server_id=norm.server_id,
                    safe_input=safe_in,
                    attributes=extra_attrs,
                    parent_span=parent_span,
                    parent_context=parent_ctx,
                )
                if span is not None:
                    tkey = (norm.scope_kind, norm.scope_id, norm.run_id or "", norm.call_id)
                    self._active_tool_spans[tkey] = span
                    opened_ref = ("tool", tkey)
                    eff_trace_id = span.trace_id
                    eff_span_id = span.span_id
                    eff_parent_span_id = span.parent_span_id
                    eff_trace_mode = "otel_eval"

            elif norm.kind == "tool.finished" and norm.call_id is not None:
                tkey = (norm.scope_kind, norm.scope_id, norm.run_id or "", norm.call_id)
                existing_tool = self._active_tool_spans.get(tkey)
                if existing_tool is not None:
                    closing_ref = ("tool", existing_tool)
                    if eff_span_id is None:
                        eff_trace_id = existing_tool.trace_id
                        eff_span_id = existing_tool.span_id
                        eff_parent_span_id = existing_tool.parent_span_id
                        eff_trace_mode = "otel_eval"

            elif (
                norm.kind == "turn.started"
                and eff_span_id is None
                and norm.role is not None
                and norm.turn_id is not None
            ):
                node_name = norm.payload.get("node_name")
                span = self._telemetry.start_turn_span(
                    scope_kind=norm.scope_kind,
                    scope_id=norm.scope_id,
                    role=norm.role,
                    turn_id=norm.turn_id,
                    request_id=eff_request_id,
                    run_id=norm.run_id,
                    parent_call_id=norm.parent_call_id,
                    server_id=norm.server_id,
                    node_name=node_name if isinstance(node_name, str) else None,
                    parent_span=parent_span,
                    parent_context=parent_ctx,
                )
                if span is not None:
                    turn_key = (
                        norm.scope_kind,
                        norm.scope_id,
                        eff_request_id or "",
                        norm.role,
                        norm.run_id or "",
                        norm.turn_id,
                    )
                    self._active_turn_spans[turn_key] = span
                    opened_ref = ("turn", turn_key)
                    eff_trace_id = span.trace_id
                    eff_span_id = span.span_id
                    eff_parent_span_id = span.parent_span_id
                    eff_trace_mode = "otel_eval"

            elif (
                norm.kind == "turn.finished"
                and norm.role is not None
                and norm.turn_id is not None
            ):
                turn_key = (
                    norm.scope_kind,
                    norm.scope_id,
                    eff_request_id or "",
                    norm.role,
                    norm.run_id or "",
                    norm.turn_id,
                )
                existing_turn = self._active_turn_spans.get(turn_key)
                if existing_turn is not None:
                    closing_ref = ("turn", existing_turn)
                    if eff_span_id is None:
                        eff_trace_id = existing_turn.trace_id
                        eff_span_id = existing_turn.span_id
                        eff_parent_span_id = existing_turn.parent_span_id
                        eff_trace_mode = "otel_eval"

            elif (
                norm.kind == "agent.started"
                and eff_span_id is None
                and norm.run_id is not None
                and norm.parent_call_id is not None
            ):
                span = self._telemetry.start_agent_span(
                    session_id=norm.scope_id,
                    run_id=norm.run_id,
                    parent_call_id=norm.parent_call_id,
                    role=norm.role or "local",
                    request_id=eff_request_id,
                    server_id=norm.server_id,
                    parent_span=parent_span,
                    parent_context=parent_ctx,
                )
                if span is not None:
                    akey = (norm.scope_kind, norm.scope_id, norm.run_id)
                    self._active_agent_spans[akey] = span
                    opened_ref = ("agent", akey)
                    eff_trace_id = span.trace_id
                    eff_span_id = span.span_id
                    eff_parent_span_id = span.parent_span_id
                    eff_trace_mode = "otel_eval"

            elif norm.kind == "agent.finished" and norm.run_id is not None:
                akey = (norm.scope_kind, norm.scope_id, norm.run_id)
                existing_agent = self._active_agent_spans.get(akey)
                if existing_agent is not None:
                    closing_ref = ("agent", existing_agent)
                    if eff_span_id is None:
                        eff_trace_id = existing_agent.trace_id
                        eff_span_id = existing_agent.span_id
                        eff_parent_span_id = existing_agent.parent_span_id
                        eff_trace_mode = "otel_eval"

            elif eff_parent_span_id is None and eff_trace_id is not None:
                if parent_span is not None:
                    eff_parent_span_id = parent_span.span_id
                elif req_parent is not None and req_parent.parent_span_id is not None:
                    eff_parent_span_id = req_parent.parent_span_id

        return (
            eff_request_id,
            eff_trace_id,
            eff_span_id,
            eff_parent_span_id,
            eff_trace_mode,
            eff_sli_excluded,
            opened_ref,
            closing_ref,
        )

    def _rollback_opened_span(
        self,
        opened_ref: tuple[str, tuple[Any, ...]] | None,
        *,
        error_code: str,
    ) -> None:
        if opened_ref is None:
            return
        reg_name, key = opened_ref
        with self._runtime_lock:
            reg_map: dict[Any, ActiveTelemetrySpan] | None = None
            if reg_name == "model":
                reg_map = self._active_model_spans
            elif reg_name == "tool":
                reg_map = self._active_tool_spans
            elif reg_name == "turn":
                reg_map = self._active_turn_spans
            elif reg_name == "agent":
                reg_map = self._active_agent_spans
            span = reg_map.pop(key, None) if reg_map is not None else None
        if span is not None:
            span.end(error_code=error_code)

    def _finalize_telemetry_after_append(
        self,
        norm: _NormalizedEvent,
        *,
        resolved_request_id: str | None,
        closing_ref: tuple[str, ActiveTelemetrySpan] | None,
        event_id: str,
    ) -> None:
        with self._runtime_lock:
            if closing_ref is not None:
                reg_name, closing_span = closing_ref
                if reg_name == "model" and norm.model_call_id is not None and norm.attempt_no is not None:
                    self._active_model_spans.pop(
                        (norm.scope_kind, norm.scope_id, norm.model_call_id, norm.attempt_no),
                        None,
                    )
                    status = str(norm.payload.get("status") or "")
                    err_code = status if status and status != "ok" else None
                    end_attrs: dict[str, Any] = {
                        "stackhand.model.status": status,
                        "stackhand.event_id": event_id,
                    }
                    if norm.duration_ns is not None:
                        end_attrs["stackhand.duration_ns"] = norm.duration_ns
                    for payload_key, attr_key in (
                        ("elapsed_ns", "stackhand.elapsed_ns"),
                        ("model_hash", "stackhand.model_hash"),
                        ("prompt_hash", "stackhand.prompt_hash"),
                        ("request_body_sha256", "stackhand.request_body_sha256"),
                        ("attempt_id", "stackhand.attempt_id"),
                        ("input_tokens", "stackhand.input_tokens"),
                        ("ttft_ns", "stackhand.ttft_ns"),
                        ("ttft_missing_reason", "stackhand.ttft_missing_reason"),
                        ("gpu_ns", "stackhand.gpu_ns"),
                        ("http_status", "http.response.status_code"),
                        ("format_valid", "stackhand.format_valid"),
                        ("executed", "stackhand.executed"),
                    ):
                        val = norm.payload.get(payload_key)
                        if val is not None:
                            end_attrs[attr_key] = val
                    if norm.env == "eval" and self._telemetry is not None and self._telemetry.is_enabled:
                        from stackhand.observability.openinference import (
                            build_safe_io_attributes,
                            build_token_count_attributes,
                        )

                        p_cnt = norm.payload.get("prompt_eval_count")
                        e_cnt = norm.payload.get("eval_count")
                        try:
                            end_attrs.update(
                                build_token_count_attributes(
                                    p_cnt if type(p_cnt) is int else None,
                                    e_cnt if type(e_cnt) is int else None,
                                    env="eval",
                                )
                            )
                        except (ValueError, TypeError):
                            pass
                        safe_out = norm.payload.get("safe_output")
                        if isinstance(safe_out, Mapping):
                            try:
                                end_attrs.update(
                                    build_safe_io_attributes(env="eval", safe_output=safe_out)
                                )
                            except (ValueError, TypeError):
                                pass
                    closing_span.end(error_code=err_code, attributes=end_attrs)

                elif reg_name == "tool" and norm.call_id is not None:
                    self._active_tool_spans.pop(
                        (norm.scope_kind, norm.scope_id, norm.run_id or "", norm.call_id),
                        None,
                    )
                    outcome = str(norm.payload.get("outcome") or "")
                    err_obj = norm.payload.get("error")
                    # O-01 #8: NEVER put err_obj["comment"] in OTel span status — code only!
                    err_code = (
                        str(err_obj.get("code") or "tool_error")
                        if outcome == "error" and isinstance(err_obj, Mapping)
                        else ("tool_error" if outcome == "error" else None)
                    )
                    end_attrs = {
                        "stackhand.tool.outcome": outcome,
                        "stackhand.is_fixture": bool(norm.is_fixture),
                        "stackhand.executed": bool(norm.payload.get("executed", True)),
                        "stackhand.event_id": event_id,
                    }
                    if norm.duration_ns is not None:
                        end_attrs["stackhand.duration_ns"] = norm.duration_ns
                    if isinstance(err_obj, Mapping):
                        if isinstance(err_obj.get("code"), str):
                            end_attrs["stackhand.error_code"] = _to_safe_log_code(err_obj["code"])
                        if isinstance(err_obj.get("subcode"), str):
                            end_attrs["stackhand.error_subcode"] = _to_safe_log_code(err_obj["subcode"])
                    safe_meta = _extract_safe_telemetry_meta_projection(
                        norm.payload.get("telemetry_meta")
                    )
                    if safe_meta is not None and type(safe_meta.get("truncated")) is bool:
                        end_attrs["stackhand.truncated"] = safe_meta["truncated"]
                    if norm.env == "eval" and self._telemetry is not None and self._telemetry.is_enabled:
                        from stackhand.observability.openinference import (
                            build_safe_io_attributes,
                        )

                        safe_out_raw = norm.payload.get("safe_output")
                        combined_safe_out: dict[str, Any] = {}
                        if isinstance(safe_out_raw, Mapping):
                            combined_safe_out.update(safe_out_raw)
                        if safe_meta is not None:
                            for mk, mv in safe_meta.items():
                                combined_safe_out.setdefault(mk, mv)
                        if combined_safe_out:
                            try:
                                end_attrs.update(
                                    build_safe_io_attributes(env="eval", safe_output=combined_safe_out)
                                )
                            except (ValueError, TypeError):
                                pass
                    closing_span.end(error_code=err_code, attributes=end_attrs)

                elif reg_name == "turn" and norm.role is not None and norm.turn_id is not None:
                    self._active_turn_spans.pop(
                        (
                            norm.scope_kind,
                            norm.scope_id,
                            resolved_request_id or "",
                            norm.role,
                            norm.run_id or "",
                            norm.turn_id,
                        ),
                        None,
                    )
                    outcome = str(norm.payload.get("outcome") or "")
                    err_code = (
                        str(norm.payload.get("error_code") or outcome)
                        if outcome in ("error", "internal_error", "failed")
                        else None
                    )
                    end_attrs = {
                        "stackhand.turn.outcome": outcome,
                        "stackhand.event_id": event_id,
                    }
                    if norm.duration_ns is not None:
                        end_attrs["stackhand.duration_ns"] = norm.duration_ns
                    closing_span.end(error_code=err_code, attributes=end_attrs)

                elif reg_name == "agent" and norm.run_id is not None:
                    self._active_agent_spans.pop(
                        (norm.scope_kind, norm.scope_id, norm.run_id),
                        None,
                    )
                    outcome = str(norm.payload.get("outcome") or "answer")
                    close_reason = norm.payload.get("close_reason")
                    err_code = (
                        str(close_reason)
                        if close_reason == "internal_error"
                        else None
                    )
                    end_attrs = {
                        "stackhand.agent.outcome": outcome,
                        "stackhand.event_id": event_id,
                    }
                    if isinstance(close_reason, str) and close_reason:
                        end_attrs["stackhand.close_reason"] = close_reason
                    if norm.duration_ns is not None:
                        end_attrs["stackhand.duration_ns"] = norm.duration_ns
                    closing_span.end(error_code=err_code, attributes=end_attrs)

            if norm.kind == "ssh.attempt" and self._telemetry is not None and self._telemetry.is_enabled and norm.env == "eval":
                target_span: ActiveTelemetrySpan | None = None
                if norm.call_id is not None:
                    target_span = self._active_tool_spans.get(
                        (norm.scope_kind, norm.scope_id, norm.run_id or "", norm.call_id)
                    )
                if target_span is None and resolved_request_id is not None:
                    target_span = self._active_request_spans.get(
                        (norm.scope_kind, norm.scope_id, resolved_request_id)
                    )
                if target_span is not None:
                    ev_attrs: dict[str, Any] = {
                        "attempt_no": int(norm.payload["attempt_no"]),
                        "outcome": _to_safe_log_code(norm.payload["outcome"], fallback="unknown"),
                        "terminates_retry": bool(norm.payload.get("terminates_retry", False)),
                    }
                    if norm.duration_ns is not None and norm.duration_ns >= 0:
                        ev_attrs["duration_ns"] = norm.duration_ns
                    safe_err = _to_safe_log_code(norm.payload.get("error_code"))
                    if safe_err is not None:
                        ev_attrs["error_code"] = safe_err
                    target_span.add_event("ssh.attempt", ev_attrs)

            if norm.kind == "system.error" and norm.call_id is not None:
                errored_span = self._active_tool_spans.pop(
                    (norm.scope_kind, norm.scope_id, norm.run_id or "", norm.call_id),
                    None,
                )
                if errored_span is not None:
                    # O-01 #8: NEVER emit norm.payload["detail"] in OTel span status!
                    errored_span.end(error_code="system_error")

            if norm.kind == "session.closed":
                close_reason_str = str(norm.payload.get("reason") or "closed")
                for mkey in [
                    k for k in self._active_model_spans if k[0] == norm.scope_kind and k[1] == norm.scope_id
                ]:
                    self._active_model_spans.pop(mkey).end(error_code=close_reason_str)
                for tkey in [
                    k for k in self._active_tool_spans if k[0] == norm.scope_kind and k[1] == norm.scope_id
                ]:
                    self._active_tool_spans.pop(tkey).end(
                        error_code=close_reason_str,
                        attributes={
                            "stackhand.interrupted": True,
                            "stackhand.close_reason": close_reason_str,
                            "stackhand.closed_event_id": event_id,
                        },
                    )
                for akey in [
                    k for k in self._active_agent_spans if k[0] == norm.scope_kind and k[1] == norm.scope_id
                ]:
                    self._active_agent_spans.pop(akey).end(
                        error_code=close_reason_str,
                        attributes={
                            "stackhand.interrupted": True,
                            "stackhand.close_reason": close_reason_str,
                            "stackhand.closed_event_id": event_id,
                        },
                    )
                for turn_key in [
                    k for k in self._active_turn_spans if k[0] == norm.scope_kind and k[1] == norm.scope_id
                ]:
                    self._active_turn_spans.pop(turn_key).end(error_code=close_reason_str)

    def _track_monotonic_step_duration(
        self,
        norm: _NormalizedEvent,
    ) -> tuple[int | None, str | None]:
        """Compute single-process monotonic duration for step/session boundaries if not already supplied."""
        if norm.duration_ns is not None or norm.duration_reason is not None:
            return norm.duration_ns, norm.duration_reason

        now_mono = self.now_monotonic_ns()
        proc_id = self._process_instance_id

        with self._runtime_lock:
            if norm.kind == "session.opened":
                self._session_open_mono[norm.scope_id] = (now_mono, proc_id)
                return None, None
            if norm.kind == "session.closed":
                opened = self._session_open_mono.pop(norm.scope_id, None)
                if opened is None:
                    return None, "boundary_lost"
                start_mono, start_proc = opened
                if start_proc != proc_id:
                    return None, "process_changed"
                if now_mono < start_mono:
                    return None, "boundary_lost"
                return now_mono - start_mono, None

            if norm.kind == "tool.started" and norm.call_id is not None:
                self._step_start_mono[("tool", norm.scope_kind, norm.scope_id, norm.run_id or "", norm.call_id)] = (
                    now_mono,
                    proc_id,
                )
                return None, None
            if norm.kind == "tool.finished" and norm.call_id is not None:
                started = self._step_start_mono.pop(
                    ("tool", norm.scope_kind, norm.scope_id, norm.run_id or "", norm.call_id),
                    None,
                )
                if started is None:
                    return None, None
                start_mono, start_proc = started
                if start_proc != proc_id:
                    return None, "process_changed"
                return (now_mono - start_mono, None) if now_mono >= start_mono else (None, "boundary_lost")

            if norm.kind == "agent.started" and norm.run_id is not None:
                self._step_start_mono[("agent", norm.scope_kind, norm.scope_id, norm.run_id)] = (
                    now_mono,
                    proc_id,
                )
                return None, None
            if norm.kind == "agent.finished" and norm.run_id is not None:
                started = self._step_start_mono.pop(
                    ("agent", norm.scope_kind, norm.scope_id, norm.run_id),
                    None,
                )
                if started is None:
                    return None, None
                start_mono, start_proc = started
                if start_proc != proc_id:
                    return None, "process_changed"
                return (now_mono - start_mono, None) if now_mono >= start_mono else (None, "boundary_lost")

            if norm.kind == "turn.started" and norm.role is not None and norm.turn_id is not None:
                t_start = norm.payload.get("started_mono_ns")
                t_proc = norm.payload.get("process_instance_id") or proc_id
                self._step_start_mono[
                    ("turn", norm.scope_kind, norm.scope_id, norm.role, norm.run_id or "", norm.turn_id)
                ] = (int(t_start) if isinstance(t_start, int) else now_mono, str(t_proc))
                return None, None
            if norm.kind == "turn.finished" and norm.role is not None and norm.turn_id is not None:
                started = self._step_start_mono.pop(
                    ("turn", norm.scope_kind, norm.scope_id, norm.role, norm.run_id or "", norm.turn_id),
                    None,
                )
                if started is None:
                    return None, None
                start_mono, start_proc = started
                if start_proc != proc_id:
                    return None, "process_changed"
                return (now_mono - start_mono, None) if now_mono >= start_mono else (None, "boundary_lost")

        return None, None

    def _append_in_session(
        self,
        session: Session,
        norm: _NormalizedEvent,
        *,
        resolved_request_id: str | None = None,
        resolved_trace_id: str | None = None,
        resolved_span_id: str | None = None,
        resolved_parent_span_id: str | None = None,
        resolved_trace_mode: str | None = None,
        resolved_sli_excluded: bool | None = None,
        resolved_duration_ns: int | None = None,
        resolved_duration_reason: str | None = None,
        observed_at_utc: str | None = None,
    ) -> JournalPosition:
        existing = session.get(JournalEventRow, norm.event_id)
        if existing is not None:
            if self._matches_existing_event(existing, norm):
                return JournalPosition(
                    event_id=existing.event_id,
                    scope_kind=existing.scope_kind,
                    scope_id=existing.scope_id,
                    seq=existing.seq,
                    public_seq=existing.public_seq,
                    observed_at_utc=existing.observed_at_utc,
                    request_id=existing.request_id,
                    trace_id=existing.trace_id,
                    span_id=existing.span_id,
                    parent_span_id=existing.parent_span_id,
                    deduplicated=True,
                )
            raise EventConflictError(
                f"event_id {norm.event_id!r} already exists with different event content."
            )

        max_seq = session.execute(
            select(func.max(JournalEventRow.seq)).where(
                JournalEventRow.scope_kind == norm.scope_kind,
                JournalEventRow.scope_id == norm.scope_id,
            )
        ).scalar_one()
        next_seq = 1 if max_seq is None else int(max_seq) + 1

        next_public_seq: int | None = None
        if norm.is_public:
            max_pub = session.execute(
                select(func.max(JournalEventRow.public_seq)).where(
                    JournalEventRow.scope_kind == norm.scope_kind,
                    JournalEventRow.scope_id == norm.scope_id,
                    JournalEventRow.public_seq.is_not(None),
                )
            ).scalar_one()
            next_public_seq = 1 if max_pub is None else int(max_pub) + 1

        eff_request_id = resolved_request_id if resolved_request_id is not None else norm.request_id
        eff_trace_id = resolved_trace_id if resolved_trace_id is not None else norm.trace_id
        eff_span_id = resolved_span_id if resolved_span_id is not None else norm.span_id
        eff_parent_span_id = (
            resolved_parent_span_id if resolved_parent_span_id is not None else norm.parent_span_id
        )
        eff_trace_mode = resolved_trace_mode if resolved_trace_mode is not None else norm.trace_mode
        eff_sli_excluded = (
            bool(resolved_sli_excluded) if resolved_sli_excluded is not None else norm.sli_excluded
        )
        eff_duration_ns = resolved_duration_ns if resolved_duration_ns is not None else norm.duration_ns
        eff_duration_reason = (
            resolved_duration_reason if resolved_duration_reason is not None else norm.duration_reason
        )
        eff_observed = observed_at_utc or utc_now_iso()

        # Enrich tool.finished payload AFTER idempotency fingerprint was already computed (01.2)!
        payload_dict = dict(norm.payload)
        if norm.kind == "tool.finished":
            if eff_trace_id is not None:
                payload_dict.setdefault("trace_id", eff_trace_id)
            if eff_span_id is not None:
                payload_dict.setdefault("span_id", eff_span_id)
        if norm.kind == "session.closed":
            if eff_duration_ns is not None and payload_dict.get("session_duration_ns") is None:
                payload_dict["session_duration_ns"] = eff_duration_ns
            if eff_duration_reason is not None and payload_dict.get("session_duration_reason") is None:
                payload_dict["session_duration_reason"] = eff_duration_reason
        payload_json = _canonical_json(payload_dict)

        row = JournalEventRow(
            event_id=norm.event_id,
            schema_version=norm.schema_version,
            env=norm.env,
            series_id=norm.series_id,
            scope_kind=norm.scope_kind,
            scope_id=norm.scope_id,
            seq=next_seq,
            public_seq=next_public_seq,
            ts=norm.ts,
            kind=norm.kind,
            session_id=norm.session_id,
            operation_id=norm.operation_id,
            server_id=norm.server_id,
            role=norm.role,
            turn_id=norm.turn_id,
            run_id=norm.run_id,
            call_id=norm.call_id,
            parent_call_id=norm.parent_call_id,
            model_call_id=norm.model_call_id,
            attempt_no=norm.attempt_no,
            message_id=norm.message_id,
            is_fixture=norm.is_fixture,
            fixture_ref=norm.fixture_ref,
            trace_id=eff_trace_id,
            span_id=eff_span_id,
            request_id=eff_request_id,
            parent_span_id=eff_parent_span_id,
            trace_mode=eff_trace_mode,
            observed_at_utc=eff_observed,
            clock_source=norm.clock_source,
            duration_ns=eff_duration_ns,
            duration_reason=eff_duration_reason,
            content_hash_version=norm.content_hash_version,
            sli_excluded=eff_sli_excluded,
            payload=payload_json,
            content_hash=norm.content_hash,
        )
        session.add(row)
        try:
            session.flush()
        except IntegrityError as exc:
            err_text = str(exc).lower()
            if norm.kind in ("tool.finished", "tool.rejected") and (
                "single_tool_terminal" in err_text or "call_id" in err_text or "coalesce" in err_text
            ):
                raise DuplicateToolOutcomeError(
                    f"Tool call {norm.call_id!r} in scope ({norm.scope_kind}, {norm.scope_id}, "
                    f"run_id={norm.run_id!r}) already has a terminal outcome."
                ) from exc
            if norm.kind in ("session.opened", "session.closed") and (
                "single_session_open" in err_text
                or "single_session_close" in err_text
                or "journal_events.scope_kind, journal_events.scope_id" in err_text
            ):
                raise DuplicateSessionEventError(
                    f"Session {norm.scope_id!r} already has a recorded {norm.kind!r} event."
                ) from exc
            raise JournalConflictError(
                f"Journal uniqueness constraint violated while recording {norm.kind!r}."
            ) from exc

        # Sync minimal_e2e_measurement add.step onto request_records when linked to a request_id.
        if norm.kind == "add.step" and payload_dict.get("step") == "minimal_e2e_measurement":
            target_req_id = payload_dict.get("request_id") or eff_request_id
            if isinstance(target_req_id, str) and target_req_id.strip():
                req_row = session.get(RequestRecordRow, target_req_id)
                if req_row is not None:
                    raw_min_ns = payload_dict.get("minimal_e2e_ns")
                    if raw_min_ns is not None and isinstance(raw_min_ns, int) and not isinstance(raw_min_ns, bool):
                        req_row.minimal_e2e_ns = raw_min_ns
                        req_row.minimal_e2e_reason = None
                    else:
                        req_row.minimal_e2e_ns = None
                        raw_reason = payload_dict.get("minimal_e2e_reason")
                        req_row.minimal_e2e_reason = (
                            str(raw_reason) if isinstance(raw_reason, str) and raw_reason else "not_measured"
                        )
                    raw_method = payload_dict.get("minimal_e2e_method")
                    if isinstance(raw_method, str) and raw_method.strip():
                        req_row.minimal_e2e_method = raw_method.strip()
                    session.flush()

        # Link dispatcher format_valid automatically when tool.rejected or model.finished carries it.
        if norm.kind == "tool.rejected" and norm.model_call_id is not None:
            self._upsert_dispatch_validation_in_session(
                session,
                scope_kind=norm.scope_kind,
                scope_id=norm.scope_id,
                model_call_id=norm.model_call_id,
                format_valid=bool(norm.payload["format_valid"]),
                fmt_json=norm.payload.get("fmt_json"),
                fmt_schema=norm.payload.get("fmt_schema"),
                executed=False,
                first_problem=norm.payload.get("first_problem"),
                linked_event_id=norm.event_id,
                ts=norm.ts,
            )
        elif (
            norm.kind == "model.finished"
            and norm.model_call_id is not None
            and norm.payload.get("status") == "ok"
            and norm.payload.get("format_valid") is not None
        ):
            self._upsert_dispatch_validation_in_session(
                session,
                scope_kind=norm.scope_kind,
                scope_id=norm.scope_id,
                model_call_id=norm.model_call_id,
                format_valid=bool(norm.payload["format_valid"]),
                fmt_json=norm.payload.get("fmt_json"),
                fmt_schema=norm.payload.get("fmt_schema"),
                executed=norm.payload.get("executed"),
                first_problem=None,
                linked_event_id=norm.event_id,
                ts=norm.ts,
            )

        return JournalPosition(
            event_id=norm.event_id,
            scope_kind=norm.scope_kind,
            scope_id=norm.scope_id,
            seq=next_seq,
            public_seq=next_public_seq,
            observed_at_utc=eff_observed,
            request_id=eff_request_id,
            trace_id=eff_trace_id,
            span_id=eff_span_id,
            parent_span_id=eff_parent_span_id,
            deduplicated=False,
        )

    def _upsert_dispatch_validation_in_session(
        self,
        session: Session,
        *,
        scope_kind: str,
        scope_id: str,
        model_call_id: str,
        format_valid: bool,
        fmt_json: bool | None,
        fmt_schema: bool | None,
        executed: bool | None,
        first_problem: Mapping[str, Any] | None,
        linked_event_id: str | None,
        ts: str,
    ) -> None:
        fv_int = 1 if format_valid else 0
        fj_int = None if fmt_json is None else (1 if fmt_json else 0)
        fs_int = None if fmt_schema is None else (1 if fmt_schema else 0)
        ex_int = None if executed is None else (1 if executed else 0)
        problem_json = _canonical_json(dict(first_problem)) if first_problem is not None else None

        existing = session.get(ModelDispatchValidationRow, (scope_kind, scope_id, model_call_id))
        if existing is not None:
            if existing.format_valid != fv_int:
                raise JournalConflictError(
                    f"Conflicting format_valid for model_call_id={model_call_id!r}."
                )
            if existing.fmt_json is not None and fj_int is not None and existing.fmt_json != fj_int:
                raise JournalConflictError(
                    f"Conflicting fmt_json for model_call_id={model_call_id!r}."
                )
            if existing.fmt_schema is not None and fs_int is not None and existing.fmt_schema != fs_int:
                raise JournalConflictError(
                    f"Conflicting fmt_schema for model_call_id={model_call_id!r}."
                )
            if existing.executed is not None and ex_int is not None and existing.executed != ex_int:
                raise JournalConflictError(
                    f"Conflicting executed for model_call_id={model_call_id!r}."
                )
            updated = False
            if existing.fmt_json is None and fj_int is not None:
                existing.fmt_json = fj_int
                updated = True
            if existing.fmt_schema is None and fs_int is not None:
                existing.fmt_schema = fs_int
                updated = True
            if existing.executed is None and ex_int is not None:
                existing.executed = ex_int
                updated = True
            if updated:
                session.flush()
            return

        session.add(
            ModelDispatchValidationRow(
                scope_kind=scope_kind,
                scope_id=scope_id,
                model_call_id=model_call_id,
                format_valid=fv_int,
                fmt_json=fj_int,
                fmt_schema=fs_int,
                executed=ex_int,
                first_problem=problem_json,
                linked_event_id=linked_event_id,
                ts=ts,
            )
        )
        session.flush()

    def append(self, event: JournalEventInput) -> JournalPosition:
        """Append one validated event transactionally (idempotency check BEFORE span opening, 01.2)."""
        norm = _validate_and_normalize_event(
            event,
            default_env=self._env,
            default_series_id=self._series_id,
        )
        req_parent = self._resolve_active_request_for_event(norm, event.parent_context)
        opened_ref: tuple[str, tuple[Any, ...]] | None = None
        closing_ref: tuple[str, ActiveTelemetrySpan] | None = None
        eff_request_id: str | None = norm.request_id or (
            req_parent.request_id if req_parent is not None else None
        )
        eff_trace_id: str | None = norm.trace_id or (
            req_parent.trace_id if req_parent is not None else None
        )
        eff_trace_mode: str | None = norm.trace_mode or (
            req_parent.trace_mode if req_parent is not None else None
        )

        try:
            with immediate_transaction(self._engine) as session:
                # 1. Idempotency check FIRST inside BEGIN IMMEDIATE — BEFORE any OTel span or enrichment!
                existing = session.get(JournalEventRow, norm.event_id)
                if existing is not None:
                    if self._matches_existing_event(existing, norm):
                        return JournalPosition(
                            event_id=existing.event_id,
                            scope_kind=existing.scope_kind,
                            scope_id=existing.scope_id,
                            seq=existing.seq,
                            public_seq=existing.public_seq,
                            observed_at_utc=existing.observed_at_utc,
                            request_id=existing.request_id,
                            trace_id=existing.trace_id,
                            span_id=existing.span_id,
                            parent_span_id=existing.parent_span_id,
                            deduplicated=True,
                        )
                    raise EventConflictError(
                        f"event_id {norm.event_id!r} already exists with different event content."
                    )

                # 2. Genuinely new event -> open/lookup child span & monotonic step duration.
                (
                    eff_request_id,
                    eff_trace_id,
                    eff_span_id,
                    eff_parent_span_id,
                    eff_trace_mode,
                    eff_sli_excluded,
                    opened_ref,
                    closing_ref,
                ) = self._prepare_telemetry_for_new_event(
                    norm,
                    req_parent=req_parent,
                    explicit_parent_context=event.parent_context,
                )
                eff_duration_ns, eff_duration_reason = self._track_monotonic_step_duration(norm)
                observed_utc = utc_now_iso()

                pos = self._append_in_session(
                    session,
                    norm,
                    resolved_request_id=eff_request_id,
                    resolved_trace_id=eff_trace_id,
                    resolved_span_id=eff_span_id,
                    resolved_parent_span_id=eff_parent_span_id,
                    resolved_trace_mode=eff_trace_mode,
                    resolved_sli_excluded=eff_sli_excluded,
                    resolved_duration_ns=eff_duration_ns,
                    resolved_duration_reason=eff_duration_reason,
                    observed_at_utc=observed_utc,
                )
        except (JournalValidationError, JournalConflictError):
            self._rollback_opened_span(opened_ref, error_code="journal_conflict_error")
            raise
        except (SQLAlchemyError, OSError) as exc:
            self._rollback_opened_span(opened_ref, error_code="journal_storage_error")
            self._emit_append_fallback_log(
                norm=norm,
                request_id=eff_request_id,
                trace_id=eff_trace_id,
                trace_mode=eff_trace_mode,
                storage_error=exc,
            )
            raise JournalStorageError("Failed to persist journal event.") from exc

        # 3. Post-commit ONLY: finalize closing spans & emit ONE primary JSON log line.
        updated_norm = replace(
            norm,
            duration_ns=eff_duration_ns if norm.duration_ns is None else norm.duration_ns,
            duration_reason=eff_duration_reason if norm.duration_reason is None else norm.duration_reason,
        )
        self._finalize_telemetry_after_append(
            updated_norm,
            resolved_request_id=pos.request_id,
            closing_ref=closing_ref,
            event_id=pos.event_id,
        )
        if not pos.deduplicated:
            self._emit_primary_log(norm=updated_norm, pos=pos, trace_mode=eff_trace_mode)
        return pos

    def record_dispatch_validation(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        model_call_id: str,
        format_valid: bool,
        fmt_json: bool | None = None,
        fmt_schema: bool | None = None,
        executed: bool | None = None,
        first_problem: Mapping[str, Any] | None = None,
        linked_event_id: str | None = None,
        ts: datetime | str | None = None,
    ) -> None:
        """Attach dispatcher validation outcome to ``model_call_id`` without mutating journal rows."""
        if scope_kind not in VALID_SCOPE_KINDS:
            raise JournalValidationError(f"Unsupported scope_kind {scope_kind!r}.")
        _require_non_empty_str(scope_id, "scope_id")
        _require_non_empty_str(model_call_id, "model_call_id")
        _require_strict_bool(format_valid, "format_valid")
        if fmt_json is not None:
            _require_strict_bool(fmt_json, "fmt_json")
        if fmt_schema is not None:
            _require_strict_bool(fmt_schema, "fmt_schema")
        if executed is not None:
            _require_strict_bool(executed, "executed")
        if first_problem is not None:
            assert_no_secrets(first_problem)
        ts_utc = normalize_utc_timestamp(ts)

        try:
            with immediate_transaction(self._engine) as session:
                self._upsert_dispatch_validation_in_session(
                    session,
                    scope_kind=scope_kind,
                    scope_id=scope_id,
                    model_call_id=model_call_id,
                    format_valid=format_valid,
                    fmt_json=fmt_json,
                    fmt_schema=fmt_schema,
                    executed=executed,
                    first_problem=first_problem,
                    linked_event_id=linked_event_id,
                    ts=ts_utc,
                )
        except (JournalValidationError, JournalConflictError):
            raise
        except (SQLAlchemyError, OSError) as exc:
            raise JournalStorageError("Failed to record dispatch validation.") from exc

    # ------------------------------------------------------------------
    # Typed Event Emitters for All 16 Families
    # ------------------------------------------------------------------

    def open_session(
        self,
        session_id: str,
        *,
        mode: str,
        operation_id: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        parent_context: Any | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        payload: dict[str, Any] = {"mode": mode}
        if operation_id is not None:
            payload["operation_id"] = operation_id
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="session",
                scope_id=session_id,
                kind="session.opened",
                payload=payload,
                operation_id=operation_id,
                is_fixture=is_fixture,
                fixture_ref=fixture_ref,
                ts=ts,
                env=env,
                series_id=series_id,
                parent_context=parent_context,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
            )
        )

    def close_session(
        self,
        session_id: str,
        *,
        reason: str,
        session_duration_ns: int | None = None,
        session_duration_reason: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        parent_context: Any | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        payload: dict[str, Any] = {"reason": reason}
        if session_duration_ns is not None:
            payload["session_duration_ns"] = session_duration_ns
        if session_duration_reason is not None:
            payload["session_duration_reason"] = session_duration_reason
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="session",
                scope_id=session_id,
                kind="session.closed",
                payload=payload,
                is_fixture=is_fixture,
                fixture_ref=fixture_ref,
                ts=ts,
                env=env,
                series_id=series_id,
                duration_ns=session_duration_ns,
                duration_reason=session_duration_reason,
                parent_context=parent_context,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
            )
        )

    record_session_closed = close_session

    def record_message(
        self,
        session_id: str,
        *,
        speaker: str,
        text: str,
        message_id: str | None = None,
        role: str | None = None,
        turn_id: str | None = None,
        model_call_id: str | None = None,
        step: str | None = None,
        close_reason: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        parent_context: Any | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> tuple[str, JournalPosition]:
        mid = message_id or f"msg-{uuid4().hex}"
        payload: dict[str, Any] = {
            "public_kind": "message",
            "message_id": mid,
            "speaker": speaker,
            "text": text,
        }
        if step is not None:
            payload["step"] = step
        if close_reason is not None:
            payload["close_reason"] = close_reason
        pos = self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="session",
                scope_id=session_id,
                kind="message",
                payload=payload,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                message_id=mid,
                is_fixture=is_fixture,
                fixture_ref=fixture_ref,
                ts=ts,
                env=env,
                series_id=series_id,
                parent_context=parent_context,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
            )
        )
        return mid, pos

    def record_question(
        self,
        session_id: str,
        *,
        wait_id: str,
        text: str,
        options: Sequence[str] = (),
        role: str | None = None,
        turn_id: str | None = None,
        model_call_id: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        parent_context: Any | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="session",
                scope_id=session_id,
                kind="message",
                payload={
                    "public_kind": "question",
                    "wait_id": wait_id,
                    "text": text,
                    "options": list(options),
                },
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                is_fixture=is_fixture,
                fixture_ref=fixture_ref,
                ts=ts,
                env=env,
                series_id=series_id,
                parent_context=parent_context,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
            )
        )

    def record_card(
        self,
        session_id: str,
        *,
        wait_id: str,
        revision: int,
        card: Mapping[str, Any],
        consent_text: str,
        operation_id: str | None = None,
        role: str | None = "curator",
        turn_id: str | None = None,
        model_call_id: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        parent_context: Any | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        validated_card = validate_card_draft(card).to_public_dict()
        payload: dict[str, Any] = {
            "public_kind": "card",
            "wait_id": wait_id,
            "revision": revision,
            **validated_card,
            "consent_text": consent_text,
        }
        if operation_id is not None:
            payload["operation_id"] = operation_id
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="session",
                scope_id=session_id,
                kind="message",
                payload=payload,
                operation_id=operation_id,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                is_fixture=is_fixture,
                fixture_ref=fixture_ref,
                ts=ts,
                env=env,
                series_id=series_id,
                parent_context=parent_context,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
            )
        )

    def record_status(
        self,
        session_id: str,
        *,
        text: str,
        can_stop: bool = True,
        code: str | None = None,
        turn_id: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        parent_context: Any | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        payload: dict[str, Any] = {"text": text, "can_stop": can_stop}
        if code is not None:
            payload["code"] = code
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="session",
                scope_id=session_id,
                kind="status",
                payload=payload,
                turn_id=turn_id,
                ts=ts,
                env=env,
                series_id=series_id,
                parent_context=parent_context,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
            )
        )

    def record_feedback(
        self,
        session_id: str,
        *,
        command_id: str,
        message_id: str,
        rating: str,
        comment: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> FeedbackReceipt:
        """Persist idempotent feedback linked to an assistant message & its originating request (O-01)."""
        _require_non_empty_str(session_id, "session_id")
        _require_non_empty_str(command_id, "command_id")
        _require_non_empty_str(message_id, "message_id")
        if rating not in VALID_RATINGS:
            raise JournalValidationError(f"rating must be one of {sorted(VALID_RATINGS)}.")
        if comment is not None:
            if not isinstance(comment, str):
                raise JournalValidationError("comment must be a string or None.")
            assert_no_secrets(comment)

        ts_explicit = ts is not None
        ts_utc = normalize_utc_timestamp(ts)
        chosen_env = env if env is not None else self._env
        if chosen_env not in VALID_ENVS:
            raise JournalValidationError(f"Unsupported env {chosen_env!r}.")

        committed_norm: _NormalizedEvent | None = None
        committed_pos: JournalPosition | None = None
        committed_trace_mode: str | None = None
        receipt: FeedbackReceipt | None = None

        try:
            with immediate_transaction(self._engine) as session:
                existing = session.get(FeedbackRecordRow, (session_id, command_id))
                if existing is not None:
                    ts_ok = (event_id is None) or (not ts_explicit) or (existing.ts == ts_utc)
                    eid_ok = (event_id is None) or (existing.event_id == event_id)
                    same = (
                        existing.message_id == message_id
                        and existing.rating == rating
                        and existing.comment == comment
                        and ts_ok
                        and eid_ok
                    )
                    if not same:
                        raise FeedbackConflictError(
                            f"Feedback command_id {command_id!r} in session {session_id!r} "
                            f"already exists with different content."
                        )
                    ev_row = session.get(JournalEventRow, existing.event_id)
                    assert ev_row is not None
                    return FeedbackReceipt(
                        record=FeedbackRecord(
                            session_id=existing.session_id,
                            command_id=existing.command_id,
                            event_id=existing.event_id,
                            message_id=existing.message_id,
                            rating=existing.rating,
                            comment=existing.comment,
                            ts=existing.ts,
                        ),
                        position=JournalPosition(
                            event_id=ev_row.event_id,
                            scope_kind=ev_row.scope_kind,
                            scope_id=ev_row.scope_id,
                            seq=ev_row.seq,
                            public_seq=ev_row.public_seq,
                            observed_at_utc=ev_row.observed_at_utc,
                            request_id=ev_row.request_id,
                            trace_id=ev_row.trace_id,
                            span_id=ev_row.span_id,
                            parent_span_id=ev_row.parent_span_id,
                            deduplicated=True,
                        ),
                        deduplicated=True,
                    )

                opened = session.execute(
                    select(JournalEventRow.event_id).where(
                        JournalEventRow.scope_kind == "session",
                        JournalEventRow.scope_id == session_id,
                        JournalEventRow.kind == "session.opened",
                    )
                ).first()
                if opened is None:
                    raise JournalNotFoundError(f"Session {session_id!r} not found.")

                msg_row = session.execute(
                    select(JournalEventRow).where(
                        JournalEventRow.scope_kind == "session",
                        JournalEventRow.scope_id == session_id,
                        JournalEventRow.kind == "message",
                        JournalEventRow.message_id == message_id,
                    )
                ).scalar_one_or_none()
                if msg_row is None:
                    raise JournalNotFoundError(
                        f"Assistant message {message_id!r} not found in session {session_id!r}."
                    )
                msg_payload = json.loads(msg_row.payload)
                if msg_payload.get("public_kind", "message") != "message" or msg_payload.get("speaker") != "assistant":
                    raise JournalValidationError(
                        f"Message {message_id!r} in session {session_id!r} is not an assistant answer."
                    )

                # Late feedback links to originating request via message_id WITHOUT extending its duration!
                linked_request_id = msg_row.request_id
                linked_trace_id = msg_row.trace_id
                linked_trace_mode = msg_row.trace_mode
                linked_sli_excluded = (
                    bool(sli_excluded) if sli_excluded is not None else bool(msg_row.sli_excluded)
                )

                norm = _validate_and_normalize_event(
                    JournalEventInput(
                        event_id=event_id or f"evt-{uuid4().hex}",
                        scope_kind="session",
                        scope_id=session_id,
                        kind="feedback",
                        payload={
                            "command_id": command_id,
                            "message_id": message_id,
                            "rating": rating,
                            "comment": comment,
                        },
                        message_id=message_id,
                        is_fixture=is_fixture,
                        fixture_ref=fixture_ref,
                        ts=ts if ts_explicit else None,
                        env=chosen_env,
                        series_id=series_id,
                        clock_source=clock_source,
                        sli_excluded=linked_sli_excluded,
                    ),
                    default_env=self._env,
                    default_series_id=self._series_id,
                )
                observed_utc = utc_now_iso()
                pos = self._append_in_session(
                    session,
                    norm,
                    resolved_request_id=linked_request_id,
                    resolved_trace_id=linked_trace_id,
                    resolved_span_id=None,
                    resolved_parent_span_id=None,
                    resolved_trace_mode=linked_trace_mode,
                    resolved_sli_excluded=linked_sli_excluded,
                    observed_at_utc=observed_utc,
                )
                if not pos.deduplicated:
                    fb_row = FeedbackRecordRow(
                        session_id=session_id,
                        command_id=command_id,
                        event_id=pos.event_id,
                        message_id=message_id,
                        rating=rating,
                        comment=comment,
                        ts=norm.ts,
                    )
                    session.add(fb_row)
                    session.flush()
                committed_norm = norm
                committed_pos = pos
                committed_trace_mode = linked_trace_mode
                receipt = FeedbackReceipt(
                    record=FeedbackRecord(
                        session_id=session_id,
                        command_id=command_id,
                        event_id=pos.event_id,
                        message_id=message_id,
                        rating=rating,
                        comment=comment,
                        ts=norm.ts,
                    ),
                    position=pos,
                    deduplicated=pos.deduplicated,
                )
        except (JournalValidationError, JournalConflictError, JournalNotFoundError):
            raise
        except (SQLAlchemyError, OSError) as exc:
            raise JournalStorageError("Failed to record feedback.") from exc

        assert receipt is not None
        if committed_norm is not None and committed_pos is not None and not committed_pos.deduplicated:
            self._emit_primary_log(
                norm=committed_norm,
                pos=committed_pos,
                trace_mode=committed_trace_mode,
            )
        return receipt

    def record_model_preflight(
        self,
        session_id: str,
        *,
        model_call_id: str,
        sent: bool,
        reason: str | None = None,
        input_tokens: int | None = None,
        attempts_sent: int = 0,
        reserve: int | None = None,
        context_limit: int | None = None,
        role: str | None = None,
        turn_id: str | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        trace_id: str | None = None,
        span_id: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        parent_context: Any | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        payload: dict[str, Any] = {
            "sent": sent,
            "reason": reason,
            "input_tokens": input_tokens,
            "attempts_sent": attempts_sent,
        }
        if reserve is not None:
            payload["reserve"] = reserve
        if context_limit is not None:
            payload["context_limit"] = context_limit
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="session",
                scope_id=session_id,
                kind="model.preflight",
                payload=payload,
                role=role,
                turn_id=turn_id,
                run_id=run_id,
                parent_call_id=parent_call_id,
                model_call_id=model_call_id,
                is_fixture=is_fixture,
                fixture_ref=fixture_ref,
                trace_id=trace_id,
                span_id=span_id,
                ts=ts,
                env=env,
                series_id=series_id,
                parent_context=parent_context,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
            )
        )

    def record_model_started(
        self,
        session_id: str,
        *,
        role: str,
        turn_id: str,
        model_call_id: str,
        attempt_no: int,
        model_input: Mapping[str, Any],
        sent_http_json: Mapping[str, Any],
        model: str | None = None,
        model_hash: str | None = None,
        prompt_hash: str | None = None,
        input_tokens: int | None = None,
        input_length: int | None = None,
        attempt_id: str | None = None,
        request_body_sha256: str | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        trace_id: str | None = None,
        span_id: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        parent_context: Any | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        payload: dict[str, Any] = {
            "attempt_no": attempt_no,
            "input": dict(model_input),
            "sent_http_json": dict(sent_http_json),
            "model": model,
            "model_hash": model_hash,
            "prompt_hash": prompt_hash,
            "input_tokens": input_tokens,
            "input_length": input_length,
            "is_fixture": is_fixture,
            "fixture_ref": fixture_ref,
        }
        if attempt_id is not None:
            payload["attempt_id"] = attempt_id
        if request_body_sha256 is not None:
            payload["request_body_sha256"] = request_body_sha256
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="session",
                scope_id=session_id,
                kind="model.started",
                payload=payload,
                role=role,
                turn_id=turn_id,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                model_call_id=model_call_id,
                attempt_no=attempt_no,
                is_fixture=is_fixture,
                fixture_ref=fixture_ref,
                trace_id=trace_id,
                span_id=span_id,
                ts=ts,
                env=env,
                series_id=series_id,
                parent_context=parent_context,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
            )
        )

    def record_model_finished(
        self,
        session_id: str,
        *,
        role: str,
        turn_id: str,
        model_call_id: str,
        attempt_no: int,
        status: str,
        elapsed_ns: int,
        expected_tool: bool | None = None,
        format_valid: bool | None = None,
        fmt_json: bool | None = None,
        fmt_schema: bool | None = None,
        executed: bool | None = None,
        model_input: Mapping[str, Any] | None = None,
        sent_http_json: Mapping[str, Any] | None = None,
        output: Mapping[str, Any] | None = None,
        thinking: str | None = None,
        model: str | None = None,
        model_hash: str | None = None,
        prompt_hash: str | None = None,
        input_tokens: int | None = None,
        input_length: int | None = None,
        prompt_eval_count: int | None = None,
        eval_count: int | None = None,
        total_duration: int | None = None,
        load_duration: int | None = None,
        prompt_eval_duration: int | None = None,
        eval_duration: int | None = None,
        gpu_ns: int | None = None,
        gpu_time_ns: int | None = None,
        http_status: int | None = None,
        error_detail: str | None = None,
        attempt_id: str | None = None,
        request_body_sha256: str | None = None,
        extra_metrics: Mapping[str, Any] | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        trace_id: str | None = None,
        span_id: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        parent_context: Any | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        if gpu_ns is not None and gpu_time_ns is not None and gpu_ns != gpu_time_ns:
            raise JournalValidationError("gpu_ns and gpu_time_ns must agree when both are provided.")
        effective_gpu_ns = gpu_time_ns if gpu_time_ns is not None else gpu_ns
        if effective_gpu_ns is not None:
            _require_strict_int(effective_gpu_ns, "gpu_ns", minimum=0)
        payload: dict[str, Any] = {
            "attempt_no": attempt_no,
            "status": status,
            "elapsed_ns": elapsed_ns,
            "expected_tool": expected_tool,
            "format_valid": format_valid,
            "fmt_json": fmt_json,
            "fmt_schema": fmt_schema,
            "executed": executed,
            "input": dict(model_input) if model_input is not None else None,
            "sent_http_json": dict(sent_http_json) if sent_http_json is not None else None,
            "output": dict(output) if output is not None else None,
            "thinking": thinking,
            "model": model,
            "model_hash": model_hash,
            "prompt_hash": prompt_hash,
            "input_tokens": input_tokens,
            "input_length": input_length,
            "prompt_eval_count": prompt_eval_count,
            "eval_count": eval_count,
            "total_duration": total_duration,
            "load_duration": load_duration,
            "prompt_eval_duration": prompt_eval_duration,
            "eval_duration": eval_duration,
            "gpu_ns": effective_gpu_ns,
            "gpu_time_ns": effective_gpu_ns,
            "http_status": http_status,
            "error_detail": error_detail,
            "is_fixture": is_fixture,
            "fixture_ref": fixture_ref,
        }
        if attempt_id is not None:
            payload["attempt_id"] = attempt_id
        if request_body_sha256 is not None:
            payload["request_body_sha256"] = request_body_sha256
        if extra_metrics is not None:
            assert_no_secrets(extra_metrics)
            for mk, mv in extra_metrics.items():
                payload.setdefault(str(mk), mv)
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="session",
                scope_id=session_id,
                kind="model.finished",
                payload=payload,
                role=role,
                turn_id=turn_id,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                model_call_id=model_call_id,
                attempt_no=attempt_no,
                is_fixture=is_fixture,
                fixture_ref=fixture_ref,
                trace_id=trace_id,
                span_id=span_id,
                ts=ts,
                env=env,
                series_id=series_id,
                duration_ns=elapsed_ns,
                parent_context=parent_context,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
            )
        )

    def record_tool_started(
        self,
        session_id: str,
        *,
        call_id: str,
        name: str,
        args: Mapping[str, Any],
        role: str | None = None,
        turn_id: str | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        model_call_id: str | None = None,
        server_id: str | None = None,
        trace_id: str | None = None,
        span_id: str | None = None,
        tool_class: str | None = None,
        safe_input: Mapping[str, Any] | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        parent_context: Any | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        payload: dict[str, Any] = {"name": name, "args": dict(args)}
        if tool_class is not None:
            payload["tool_class"] = tool_class
        if safe_input is not None:
            assert_no_secrets(safe_input)
            payload["safe_input"] = dict(safe_input)
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="session",
                scope_id=session_id,
                kind="tool.started",
                payload=payload,
                role=role,
                turn_id=turn_id,
                run_id=run_id,
                call_id=call_id,
                parent_call_id=parent_call_id,
                model_call_id=model_call_id,
                server_id=server_id,
                trace_id=trace_id,
                span_id=span_id,
                ts=ts,
                env=env,
                series_id=series_id,
                parent_context=parent_context,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
            )
        )

    def record_tool_rejected(
        self,
        session_id: str,
        *,
        reason: str,
        format_valid: bool,
        fmt_json: bool | None = None,
        fmt_schema: bool | None = None,
        name: str | None = None,
        args: Any = None,
        first_problem: Mapping[str, Any] | None = None,
        schema: Mapping[str, Any] | None = None,
        used: int | None = None,
        limit: int | None = None,
        call_id: str | None = None,
        role: str | None = None,
        turn_id: str | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        model_call_id: str | None = None,
        server_id: str | None = None,
        trace_id: str | None = None,
        span_id: str | None = None,
        tool_class: str | None = None,
        safe_input: Mapping[str, Any] | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        parent_context: Any | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        payload: dict[str, Any] = {
            "name": name,
            "args": args,
            "reason": reason,
            "executed": False,
            "format_valid": format_valid,
            "fmt_json": fmt_json,
            "fmt_schema": fmt_schema,
            "first_problem": dict(first_problem) if first_problem is not None else None,
        }
        if schema is not None:
            payload["schema"] = dict(schema)
        if used is not None:
            payload["used"] = used
        if limit is not None:
            payload["limit"] = limit
        if tool_class is not None:
            payload["tool_class"] = tool_class
        if safe_input is not None:
            assert_no_secrets(safe_input)
            payload["safe_input"] = dict(safe_input)
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="session",
                scope_id=session_id,
                kind="tool.rejected",
                payload=payload,
                role=role,
                turn_id=turn_id,
                run_id=run_id,
                call_id=call_id,
                parent_call_id=parent_call_id,
                model_call_id=model_call_id,
                server_id=server_id,
                is_fixture=is_fixture,
                fixture_ref=fixture_ref,
                trace_id=trace_id,
                span_id=span_id,
                ts=ts,
                env=env,
                series_id=series_id,
                parent_context=parent_context,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
            )
        )

    def record_tool_finished(
        self,
        session_id: str,
        *,
        call_id: str,
        name: str,
        args: Mapping[str, Any],
        outcome: Literal["ok", "error"],
        result: Mapping[str, Any] | None = None,
        error: Mapping[str, Any] | None = None,
        role: str | None = None,
        turn_id: str | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        model_call_id: str | None = None,
        server_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        trace_id: str | None = None,
        span_id: str | None = None,
        tool_class: str | None = None,
        duration_ns: int | None = None,
        duration_reason: str | None = None,
        wire_str: str | None = None,
        telemetry_meta: Mapping[str, Any] | None = None,
        safe_output: Mapping[str, Any] | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        parent_context: Any | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        payload: dict[str, Any] = {
            "name": name,
            "args": dict(args),
            "outcome": outcome,
            "executed": True,
            "is_fixture": is_fixture,
            "fixture_ref": fixture_ref,
        }
        if outcome == "ok":
            payload["result"] = dict(result) if result is not None else None
        else:
            payload["error"] = dict(error) if error is not None else None
        if tool_class is not None:
            payload["tool_class"] = tool_class
        if duration_ns is not None:
            payload["duration_ns"] = duration_ns
        if duration_reason is not None:
            payload["duration_reason"] = duration_reason
        if wire_str is not None:
            assert_no_secrets(wire_str)
            payload["wire_str"] = wire_str
        if telemetry_meta is not None:
            assert_no_secrets(telemetry_meta)
            payload["telemetry_meta"] = dict(telemetry_meta)
        if safe_output is not None:
            assert_no_secrets(safe_output)
            payload["safe_output"] = dict(safe_output)
        if trace_id is not None:
            payload["trace_id"] = trace_id
        if span_id is not None:
            payload["span_id"] = span_id
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="session",
                scope_id=session_id,
                kind="tool.finished",
                payload=payload,
                role=role,
                turn_id=turn_id,
                run_id=run_id,
                call_id=call_id,
                parent_call_id=parent_call_id,
                model_call_id=model_call_id,
                server_id=server_id,
                is_fixture=is_fixture,
                fixture_ref=fixture_ref,
                trace_id=trace_id,
                span_id=span_id,
                ts=ts,
                env=env,
                series_id=series_id,
                duration_ns=duration_ns,
                duration_reason=duration_reason,
                parent_context=parent_context,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
            )
        )

    def record_agent_started(
        self,
        session_id: str,
        *,
        run_id: str,
        parent_call_id: str,
        server_id: str,
        task: str,
        role: str = "local",
        turn_id: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        parent_context: Any | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="session",
                scope_id=session_id,
                kind="agent.started",
                payload={"server_id": server_id, "task": task},
                role=role,
                turn_id=turn_id,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                is_fixture=is_fixture,
                fixture_ref=fixture_ref,
                ts=ts,
                env=env,
                series_id=series_id,
                parent_context=parent_context,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
            )
        )

    def record_agent_finished(
        self,
        session_id: str,
        *,
        run_id: str,
        parent_call_id: str,
        result: Mapping[str, Any] | None = None,
        outcome: str | None = None,
        escalation_kind: str | None = None,
        close_reason: str | None = None,
        closed_event_id: str | None = None,
        duration_ns: int | None = None,
        duration_reason: str | None = None,
        server_id: str | None = None,
        role: str = "local",
        turn_id: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        parent_context: Any | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        payload: dict[str, Any] = {}
        if result is not None:
            payload["result"] = dict(result)
        if outcome is not None:
            payload["outcome"] = outcome
        if escalation_kind is not None:
            payload["escalation_kind"] = escalation_kind
        if close_reason is not None:
            payload["close_reason"] = close_reason
        if closed_event_id is not None:
            payload["closed_event_id"] = closed_event_id
        if duration_ns is not None:
            payload["duration_ns"] = duration_ns
        if duration_reason is not None:
            payload["duration_reason"] = duration_reason
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="session",
                scope_id=session_id,
                kind="agent.finished",
                payload=payload,
                role=role,
                turn_id=turn_id,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                is_fixture=is_fixture,
                fixture_ref=fixture_ref,
                ts=ts,
                env=env,
                series_id=series_id,
                duration_ns=duration_ns,
                duration_reason=duration_reason,
                parent_context=parent_context,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
            )
        )

    def record_add_step(
        self,
        *,
        scope_kind: str,
        scope_id: str,
        step: str,
        outcome: str,
        details: Mapping[str, Any] | None = None,
        operation_id: str | None = None,
        server_id: str | None = None,
        role: str | None = None,
        turn_id: str | None = None,
        duration_ns: int | None = None,
        duration_reason: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        parent_context: Any | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        payload: dict[str, Any] = {"step": step, "outcome": outcome}
        if details is not None:
            assert_no_secrets(details)
            payload.update(dict(details))
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind=scope_kind,
                scope_id=scope_id,
                kind="add.step",
                payload=payload,
                operation_id=operation_id,
                server_id=server_id,
                role=role,
                turn_id=turn_id,
                ts=ts,
                env=env,
                series_id=series_id,
                duration_ns=duration_ns,
                duration_reason=duration_reason,
                parent_context=parent_context,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
            )
        )

    def record_turn_started(
        self,
        scope_kind: str,
        scope_id: str,
        *,
        role: str,
        turn_id: str,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        node_name: str | None = None,
        started_mono_ns: int | None = None,
        process_instance_id: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        clock_source: str | None = None,
        parent_context: Any | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        payload: dict[str, Any] = {
            "role": role,
            "turn_id": turn_id,
            "run_id": run_id,
            "parent_call_id": parent_call_id,
            "server_id": server_id,
            "node_name": node_name,
            "started_mono_ns": (
                started_mono_ns if started_mono_ns is not None else self.now_monotonic_ns()
            ),
            "process_instance_id": process_instance_id or self._process_instance_id,
        }
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind=scope_kind,
                scope_id=scope_id,
                kind="turn.started",
                payload=payload,
                role=role,
                turn_id=turn_id,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                ts=ts,
                clock_source=clock_source,
                parent_context=parent_context,
                sli_excluded=sli_excluded,
            )
        )

    def record_turn_finished(
        self,
        scope_kind: str,
        scope_id: str,
        *,
        role: str,
        turn_id: str,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        node_name: str | None = None,
        outcome: str,
        duration_ns: int | None = None,
        duration_reason: str | None = None,
        next_node: str | None = None,
        transition_reason: str | None = None,
        wait_id: str | None = None,
        close_reason: str | None = None,
        model_call_id: str | None = None,
        call_id: str | None = None,
        action_name: str | None = None,
        first_problem: Mapping[str, Any] | None = None,
        first_problem_path: str | None = None,
        error_code: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        clock_source: str | None = None,
        parent_context: Any | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        payload: dict[str, Any] = {
            "role": role,
            "turn_id": turn_id,
            "run_id": run_id,
            "parent_call_id": parent_call_id,
            "server_id": server_id,
            "node_name": node_name,
            "outcome": outcome,
            "duration_ns": duration_ns,
            "duration_reason": duration_reason,
            "next_node": next_node,
            "transition_reason": transition_reason,
            "wait_id": wait_id,
            "close_reason": close_reason,
            "model_call_id": model_call_id,
            "call_id": call_id,
            "action_name": action_name,
            "first_problem": dict(first_problem) if first_problem is not None else None,
            "first_problem_path": first_problem_path,
            "error_code": error_code,
        }
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind=scope_kind,
                scope_id=scope_id,
                kind="turn.finished",
                payload=payload,
                role=role,
                turn_id=turn_id,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                model_call_id=model_call_id,
                call_id=call_id,
                duration_ns=duration_ns,
                duration_reason=duration_reason,
                ts=ts,
                clock_source=clock_source,
                parent_context=parent_context,
                sli_excluded=sli_excluded,
            )
        )

    def record_state_read(
        self,
        scope_kind: str,
        scope_id: str,
        *,
        scope: str,
        role: str,
        turn_id: str,
        run_id: str | None = None,
        field_name: str,
        source: str,
        source_version: str | int | None = None,
        safe_summary: Mapping[str, Any] | None = None,
        snapshot_event_id: str | None = None,
        snapshot_sha256: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        clock_source: str | None = None,
        parent_context: Any | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        payload: dict[str, Any] = {
            "scope": scope,
            "role": role,
            "turn_id": turn_id,
            "run_id": run_id,
            "field_name": field_name,
            "source": source,
            "source_version": source_version,
            "safe_summary": dict(safe_summary) if safe_summary is not None else None,
            "snapshot_event_id": snapshot_event_id,
            "snapshot_sha256": snapshot_sha256,
        }
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind=scope_kind,
                scope_id=scope_id,
                kind="state.read",
                payload=payload,
                role=role,
                turn_id=turn_id,
                run_id=run_id,
                ts=ts,
                clock_source=clock_source,
                parent_context=parent_context,
                sli_excluded=sli_excluded,
            )
        )

    def record_state_write(
        self,
        scope_kind: str,
        scope_id: str,
        *,
        scope: str,
        role: str,
        turn_id: str,
        run_id: str | None = None,
        call_id: str | None = None,
        phase: str,
        field_name: str,
        version: str | int | None = None,
        before_safe: Mapping[str, Any] | None = None,
        after_safe: Mapping[str, Any] | None = None,
        snapshot_event_id: str | None = None,
        next_node: str | None = None,
        transition_reason: str | None = None,
        wait_id: str | None = None,
        close_reason: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        clock_source: str | None = None,
        parent_context: Any | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        payload: dict[str, Any] = {
            "scope": scope,
            "role": role,
            "turn_id": turn_id,
            "run_id": run_id,
            "call_id": call_id,
            "phase": phase,
            "field_name": field_name,
            "version": version,
            "before_safe": dict(before_safe) if before_safe is not None else None,
            "after_safe": dict(after_safe) if after_safe is not None else None,
            "snapshot_event_id": snapshot_event_id,
            "next_node": next_node,
            "transition_reason": transition_reason,
            "wait_id": wait_id,
            "close_reason": close_reason,
        }
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind=scope_kind,
                scope_id=scope_id,
                kind="state.write",
                payload=payload,
                role=role,
                turn_id=turn_id,
                run_id=run_id,
                call_id=call_id,
                ts=ts,
                clock_source=clock_source,
                parent_context=parent_context,
                sli_excluded=sli_excluded,
            )
        )

    def record_ssh_attempt(
        self,
        scope_kind: str,
        scope_id: str,
        *,
        attempt_no: int,
        outcome: str,
        duration_ns: int | None = None,
        terminates_retry: bool = False,
        error_code: str | None = None,
        run_id: str | None = None,
        call_id: str | None = None,
        turn_id: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        clock_source: str | None = None,
        parent_context: Any | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        payload: dict[str, Any] = {
            "attempt_no": attempt_no,
            "outcome": outcome,
            "duration_ns": duration_ns,
            "terminates_retry": terminates_retry,
            "error_code": error_code,
        }
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind=scope_kind,
                scope_id=scope_id,
                kind="ssh.attempt",
                payload=payload,
                attempt_no=attempt_no,
                run_id=run_id,
                call_id=call_id,
                turn_id=turn_id,
                duration_ns=duration_ns,
                ts=ts,
                clock_source=clock_source,
                parent_context=parent_context,
                sli_excluded=sli_excluded,
            )
        )

    def record_server_deleted(
        self,
        operation_id: str,
        *,
        server_id: str,
        server_name: str,
        host_reachable: bool,
        cleanup_outcome: str,
        residual: Sequence[str] = (),
        warning: str | None = None,
        ip: str | None = None,
        install_operation_id: str | None = None,
        manifest_version: str | None = None,
        db_deleted: bool | None = None,
        warning_code: str | None = None,
        warning_shown: bool | None = None,
        duration_ns: int | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        parent_context: Any | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        payload: dict[str, Any] = {
            "delete_operation_id": operation_id,
            "server_id": server_id,
            "server_name": server_name,
            "host_reachable": host_reachable,
            "cleanup_outcome": cleanup_outcome,
            "residual": list(residual),
            "warning": warning,
        }
        if ip is not None:
            payload["ip"] = ip
        if install_operation_id is not None:
            payload["install_operation_id"] = install_operation_id
        if manifest_version is not None:
            payload["manifest_version"] = manifest_version
        if db_deleted is not None:
            payload["db_deleted"] = bool(db_deleted)
        if warning_code is not None:
            payload["warning_code"] = warning_code
        if warning_shown is not None:
            payload["warning_shown"] = bool(warning_shown)
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="operation",
                scope_id=operation_id,
                kind="server.deleted",
                payload=payload,
                operation_id=operation_id,
                server_id=server_id,
                duration_ns=duration_ns,
                ts=ts,
                env=env,
                series_id=series_id,
                parent_context=parent_context,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
            )
        )

    def record_system_error(
        self,
        *,
        scope_kind: str,
        scope_id: str,
        step: str,
        detail: str,
        exception_type: str | None = None,
        needs_reconciliation: bool = False,
        context: Mapping[str, Any] | None = None,
        role: str | None = None,
        turn_id: str | None = None,
        run_id: str | None = None,
        call_id: str | None = None,
        model_call_id: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        parent_context: Any | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        payload: dict[str, Any] = {
            "step": step,
            "detail": detail,
            "exception_type": exception_type,
            "needs_reconciliation": needs_reconciliation,
        }
        if context is not None:
            payload["context"] = dict(context)
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind=scope_kind,
                scope_id=scope_id,
                kind="system.error",
                payload=payload,
                role=role,
                turn_id=turn_id,
                run_id=run_id,
                call_id=call_id,
                model_call_id=model_call_id,
                ts=ts,
                env=env,
                series_id=series_id,
                parent_context=parent_context,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
            )
        )

    def record_system_error_safe(
        self,
        *,
        scope_kind: str,
        scope_id: str,
        step: str,
        detail: str,
        exception_type: str | None = None,
        needs_reconciliation: bool = False,
        context: Mapping[str, Any] | None = None,
        role: str | None = None,
        turn_id: str | None = None,
        run_id: str | None = None,
        call_id: str | None = None,
        model_call_id: str | None = None,
        event_id: str | None = None,
        request_id: str | None = None,
        reason_code: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        close_session: bool = True,
        parent_context: Any | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> SystemErrorOutcome:
        """Persist ``system.error`` + safe user message + ``internal_error`` closure, with JSON log fallback.

        Supports idempotency v2 when ``event_id`` is provided, preserves original ``observed_at_utc``
        on retry, never leaks SSH keys, and always returns ``INTERNAL_ERROR_USER_MESSAGE``.
        """
        safe_detail = str(redact_secrets(detail))
        safe_context = redact_secrets(dict(context)) if context is not None else None
        ts_explicit = ts is not None
        chosen_env = env if env is not None else self._env
        chosen_series = series_id if series_id is not None else self._series_id

        err_payload: dict[str, Any] = {
            "step": step,
            "detail": safe_detail,
            "exception_type": exception_type,
            "needs_reconciliation": needs_reconciliation,
        }
        if reason_code is not None:
            err_payload["reason_code"] = reason_code
        if safe_context is not None:
            err_payload["context"] = safe_context

        err_norm = _validate_and_normalize_event(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind=scope_kind,
                scope_id=scope_id,
                kind="system.error",
                payload=err_payload,
                role=role,
                turn_id=turn_id,
                run_id=run_id,
                call_id=call_id,
                model_call_id=model_call_id,
                request_id=request_id,
                ts=ts if ts_explicit else None,
                env=chosen_env,
                series_id=chosen_series,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
                parent_context=parent_context,
            ),
            default_env=self._env,
            default_series_id=self._series_id,
        )
        req_parent = self._resolve_active_request_for_event(err_norm, parent_context)
        eff_request_id = request_id or (req_parent.request_id if req_parent is not None else None)
        eff_trace_id = req_parent.trace_id if req_parent is not None else None
        eff_trace_mode = req_parent.trace_mode if req_parent is not None else None
        with self._runtime_lock:
            req_handle = self._requests_by_id.get(eff_request_id) if eff_request_id is not None else None
        eff_sli_excluded = (
            bool(sli_excluded)
            if sli_excluded is not None
            else (req_handle.sli_excluded if req_handle is not None else False)
        )

        committed_events: list[tuple[_NormalizedEvent, JournalPosition]] = []
        try:
            with immediate_transaction(self._engine) as session:
                observed_utc = utc_now_iso()
                err_pos = self._append_in_session(
                    session,
                    err_norm,
                    resolved_request_id=eff_request_id,
                    resolved_trace_id=eff_trace_id,
                    resolved_span_id=None,
                    resolved_parent_span_id=(
                        req_parent.parent_span_id
                        if req_parent is not None and req_parent.trace_mode == "otel_eval"
                        else None
                    ),
                    resolved_trace_mode=eff_trace_mode,
                    resolved_sli_excluded=eff_sli_excluded,
                    observed_at_utc=observed_utc,
                )
                if not err_pos.deduplicated:
                    committed_events.append((err_norm, err_pos))

                msg_id: str | None = None
                if scope_kind == "session" and close_session and not err_pos.deduplicated:
                    already_closed = session.execute(
                        select(JournalEventRow.event_id).where(
                            JournalEventRow.scope_kind == "session",
                            JournalEventRow.scope_id == scope_id,
                            JournalEventRow.kind == "session.closed",
                        )
                    ).first()
                    if already_closed is None:
                        msg_id = f"msg-{uuid4().hex}"
                        msg_norm = _validate_and_normalize_event(
                            JournalEventInput(
                                event_id=f"evt-{uuid4().hex}",
                                scope_kind="session",
                                scope_id=scope_id,
                                kind="message",
                                payload={
                                    "public_kind": "message",
                                    "message_id": msg_id,
                                    "speaker": "system",
                                    "text": INTERNAL_ERROR_USER_MESSAGE,
                                    "step": step,
                                    "close_reason": "internal_error",
                                },
                                message_id=msg_id,
                                ts=ts if ts_explicit else None,
                                env=chosen_env,
                                series_id=chosen_series,
                                clock_source=clock_source,
                                sli_excluded=eff_sli_excluded,
                            ),
                            default_env=self._env,
                            default_series_id=self._series_id,
                        )
                        msg_pos = self._append_in_session(
                            session,
                            msg_norm,
                            resolved_request_id=eff_request_id,
                            resolved_trace_id=eff_trace_id,
                            resolved_trace_mode=eff_trace_mode,
                            resolved_sli_excluded=eff_sli_excluded,
                            observed_at_utc=observed_utc,
                        )
                        committed_events.append((msg_norm, msg_pos))

                        close_norm = _validate_and_normalize_event(
                            JournalEventInput(
                                event_id=f"evt-{uuid4().hex}",
                                scope_kind="session",
                                scope_id=scope_id,
                                kind="session.closed",
                                payload={"reason": "internal_error"},
                                ts=ts if ts_explicit else None,
                                env=chosen_env,
                                series_id=chosen_series,
                                clock_source=clock_source,
                                sli_excluded=eff_sli_excluded,
                            ),
                            default_env=self._env,
                            default_series_id=self._series_id,
                        )
                        sess_dur_ns, sess_dur_reason = self._track_monotonic_step_duration(close_norm)
                        close_pos = self._append_in_session(
                            session,
                            close_norm,
                            resolved_request_id=eff_request_id,
                            resolved_trace_id=eff_trace_id,
                            resolved_trace_mode=eff_trace_mode,
                            resolved_sli_excluded=eff_sli_excluded,
                            resolved_duration_ns=sess_dur_ns,
                            resolved_duration_reason=sess_dur_reason,
                            observed_at_utc=observed_utc,
                        )
                        committed_events.append((close_norm, close_pos))

            for c_norm, c_pos in committed_events:
                self._finalize_telemetry_after_append(
                    c_norm,
                    resolved_request_id=c_pos.request_id,
                    closing_ref=None,
                    event_id=c_pos.event_id,
                )
                self._emit_primary_log(norm=c_norm, pos=c_pos, trace_mode=eff_trace_mode)

            return SystemErrorOutcome(
                user_message=INTERNAL_ERROR_USER_MESSAGE,
                close_reason="internal_error",
                persisted=True,
                logged_to_fallback=False,
                error_event_id=err_pos.event_id,
                message_id=msg_id,
                storage_error=None,
            )
        except (SQLAlchemyError, OSError, JournalStorageError) as exc:
            observed_fb = utc_now_iso()
            eff_env_lit: Literal["client", "eval"] = "eval" if chosen_env == "eval" else "client"
            fb_trace_mode: TraceMode | None = (
                eff_trace_mode
                if eff_trace_mode in ("otel_eval", "local_client", "eval_untraced")
                else None
            )
            if eff_env_lit == "client":
                fb_trace_mode = "local_client" if eff_trace_id is not None else None
            safe_scope_kind: Literal["session", "operation", "process"] = (
                "operation" if scope_kind == "operation" else "session"
            )
            safe_fb = SafeLogRecord(
                observed_at_utc=observed_fb,
                level="ERROR",
                env=eff_env_lit,
                logger=self._fallback_logger.name,
                event="system.error.fallback",
                trace_id=eff_trace_id,
                trace_mode=fb_trace_mode,
                request_id=_to_safe_log_id(eff_request_id),
                scope_kind=safe_scope_kind,
                scope_id=_to_safe_log_id(scope_id),
                unbound=(eff_request_id is None and eff_trace_id is None),
                step=_to_safe_log_code(step, fallback="system_error"),
                outcome="internal_error",
                reason_code=_to_safe_log_code(reason_code, fallback="storage_unavailable"),
                event_id=_to_safe_log_id(err_norm.event_id),
                seq=None,
                fallback=True,
                role=_to_safe_log_role(role),
                turn_id=_to_safe_log_id(turn_id),
                run_id=_to_safe_log_id(run_id),
                call_id=_to_safe_log_id(call_id),
                model_call_id=_to_safe_log_id(model_call_id),
                needs_reconciliation=bool(needs_reconciliation),
            )
            _emit_validated_safe_log(self._fallback_logger, logging.ERROR, safe_fb)
            return SystemErrorOutcome(
                user_message=INTERNAL_ERROR_USER_MESSAGE,
                close_reason="internal_error",
                persisted=False,
                logged_to_fallback=True,
                error_event_id=None,
                message_id=None,
                storage_error=type(exc).__name__,
            )

    # ------------------------------------------------------------------
    # Querying, Request Inspection & Replay Extraction (U02 / O-01 / Group E)
    # ------------------------------------------------------------------

    def get_request_record(self, request_id: str) -> RequestRecord | None:
        """Read and verify one ``RequestRecord`` (re-checking wait & duration boundaries)."""
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                req_row = session.get(RequestRecordRow, request_id)
                if req_row is None:
                    return None
                return _build_verified_request_record(session, req_row)
        except (SQLAlchemyError, OSError) as exc:
            raise JournalStorageError("Failed to read request record.") from exc

    def list_request_records(
        self,
        *,
        scope_kind: str | None = None,
        scope_id: str | None = None,
        session_id: str | None = None,
        trace_id: str | None = None,
    ) -> list[RequestRecord]:
        """List verified ``RequestRecord`` rows filtered by scope, session, or trace_id."""
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                stmt = select(RequestRecordRow).order_by(
                    RequestRecordRow.started_at_utc.asc(),
                    RequestRecordRow.request_id.asc(),
                )
                if scope_kind is not None:
                    stmt = stmt.where(RequestRecordRow.scope_kind == scope_kind)
                if scope_id is not None:
                    stmt = stmt.where(RequestRecordRow.scope_id == scope_id)
                if session_id is not None:
                    stmt = stmt.where(RequestRecordRow.session_id == session_id)
                if trace_id is not None:
                    stmt = stmt.where(RequestRecordRow.trace_id == trace_id)
                rows = session.scalars(stmt).all()
                return [_build_verified_request_record(session, r) for r in rows]
        except (SQLAlchemyError, OSError) as exc:
            raise JournalStorageError("Failed to list request records.") from exc

    def list_events_by_trace_id(self, trace_id: str) -> list[StoredJournalEvent]:
        """List all journal events correlated to ``trace_id``, strictly ordered by ``(scope_kind, scope_id, seq)``."""
        _require_non_empty_str(trace_id, "trace_id")
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                rows = session.scalars(
                    select(JournalEventRow)
                    .where(JournalEventRow.trace_id == trace_id)
                    .order_by(
                        JournalEventRow.scope_kind.asc(),
                        JournalEventRow.scope_id.asc(),
                        JournalEventRow.seq.asc(),
                    )
                ).all()
                return [_row_to_stored_event(r) for r in rows]
        except (SQLAlchemyError, OSError) as exc:
            raise JournalStorageError("Failed to list journal events by trace_id.") from exc

    def list_events_by_request_id(self, request_id: str) -> list[StoredJournalEvent]:
        """List all journal events correlated to ``request_id``, strictly ordered by ``(scope_kind, scope_id, seq)``."""
        _require_non_empty_str(request_id, "request_id")
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                rows = session.scalars(
                    select(JournalEventRow)
                    .where(JournalEventRow.request_id == request_id)
                    .order_by(
                        JournalEventRow.scope_kind.asc(),
                        JournalEventRow.scope_id.asc(),
                        JournalEventRow.seq.asc(),
                    )
                ).all()
                return [_row_to_stored_event(r) for r in rows]
        except (SQLAlchemyError, OSError) as exc:
            raise JournalStorageError("Failed to list journal events by request_id.") from exc

    def get_event(self, event_id: str) -> StoredJournalEvent:
        """Fetch a single stored event by ``event_id``."""
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                row = session.get(JournalEventRow, event_id)
                if row is None:
                    raise JournalNotFoundError(f"Journal event {event_id!r} not found.")
                return _row_to_stored_event(row)
        except JournalNotFoundError:
            raise
        except (SQLAlchemyError, OSError) as exc:
            raise JournalStorageError("Failed to read journal event.") from exc

    def list_events(
        self,
        *,
        scope_kind: str,
        scope_id: str,
        kind: str | None = None,
        after_seq: int = 0,
    ) -> list[StoredJournalEvent]:
        """List stored events for a scope strictly ordered by ``seq``."""
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                stmt = (
                    select(JournalEventRow)
                    .where(
                        JournalEventRow.scope_kind == scope_kind,
                        JournalEventRow.scope_id == scope_id,
                        JournalEventRow.seq > after_seq,
                    )
                    .order_by(JournalEventRow.seq.asc())
                )
                if kind is not None:
                    stmt = stmt.where(JournalEventRow.kind == kind)
                rows = session.scalars(stmt).all()
                return [_row_to_stored_event(r) for r in rows]
        except (SQLAlchemyError, OSError) as exc:
            raise JournalStorageError("Failed to list journal events.") from exc

    def extract_replay_tool_record(
        self,
        session_id: str,
        *,
        run_id: str | None,
        call_id: str,
        expected_name: str,
        expected_args: Mapping[str, Any],
    ) -> ReplayToolRecord:
        """Extract the exact terminal ``tool.finished`` reading for stand/eval replay.

        Matches ``(session_id, run_id, call_id)`` (including ``run_id=None`` for pre-agent
        ``delegate`` SSH ``infra`` failures) and verifies exact tool ``name`` and ``args``
        (including ``window.start`` and ``window.end``).
        """
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                stmt = select(JournalEventRow).where(
                    JournalEventRow.scope_kind == "session",
                    JournalEventRow.scope_id == session_id,
                    JournalEventRow.call_id == call_id,
                    JournalEventRow.kind == "tool.finished",
                )
                if run_id is None:
                    stmt = stmt.where(JournalEventRow.run_id.is_(None))
                else:
                    stmt = stmt.where(JournalEventRow.run_id == run_id)
                row = session.scalars(stmt).first()
        except (SQLAlchemyError, OSError) as exc:
            raise JournalStorageError("Failed to query replay record.") from exc

        if row is None:
            raise ReplayNotFoundError(
                f"No terminal tool.finished record for session={session_id!r}, "
                f"run_id={run_id!r}, call_id={call_id!r}."
            )

        payload = json.loads(row.payload)
        recorded_name = payload.get("name")
        recorded_args = payload.get("args")
        if recorded_name != expected_name or not _strict_json_equal(recorded_args, dict(expected_args)):
            raise ReplayMismatchError(
                f"Replay signature mismatch for call_id={call_id!r}: "
                f"expected ({expected_name!r}, {dict(expected_args)!r}), "
                f"found ({recorded_name!r}, {recorded_args!r})."
            )

        outcome = payload["outcome"]
        observation: dict[str, Any] | None = None
        error: dict[str, Any] | None = None
        if outcome == "ok":
            raw_res = payload["result"]
            observation = validate_observation_wire(raw_res) if "." in recorded_name else dict(raw_res)
        elif outcome == "error":
            error = validate_handle_error(payload["error"])
        else:
            raise ReplayMismatchError(f"Invalid recorded outcome {outcome!r}.")

        raw_wire = payload.get("wire_str")
        wire_str = raw_wire if isinstance(raw_wire, str) else None

        return ReplayToolRecord(
            event_id=row.event_id,
            session_id=session_id,
            seq=row.seq,
            ts=row.ts,
            run_id=row.run_id,
            call_id=row.call_id or call_id,
            parent_call_id=row.parent_call_id,
            model_call_id=row.model_call_id,
            server_id=row.server_id,
            name=recorded_name,
            args=dict(recorded_args),
            outcome=outcome,
            observation=observation,
            error=error,
            is_fixture=bool(row.is_fixture),
            fixture_ref=row.fixture_ref,
            trace_id=row.trace_id,
            span_id=row.span_id,
            wire_str=wire_str,
        )

    # ------------------------------------------------------------------
    # Public Chat Registry & Read-Only Archive Projection (U05 / U03)
    # ------------------------------------------------------------------

    def list_public_events(
        self,
        session_id: str,
        *,
        after_seq: int = 0,
        include_status: bool = True,
    ) -> list[PublicStreamEvent]:
        """Return public session events ordered by ``public_seq`` strictly after ``after_seq``."""
        _require_strict_int(after_seq, "after_seq", minimum=0)
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                opened = session.execute(
                    select(JournalEventRow.event_id).where(
                        JournalEventRow.scope_kind == "session",
                        JournalEventRow.scope_id == session_id,
                        JournalEventRow.kind == "session.opened",
                    )
                ).first()
                if opened is None:
                    raise JournalNotFoundError(f"Session {session_id!r} not found.")

                stmt = (
                    select(JournalEventRow)
                    .where(
                        JournalEventRow.scope_kind == "session",
                        JournalEventRow.scope_id == session_id,
                        JournalEventRow.public_seq.is_not(None),
                        JournalEventRow.public_seq > after_seq,
                    )
                    .order_by(JournalEventRow.public_seq.asc())
                )
                if not include_status:
                    stmt = stmt.where(JournalEventRow.kind != "status")
                rows = session.scalars(stmt).all()
                return [_row_to_public_event(r) for r in rows]
        except (JournalNotFoundError, JournalValidationError):
            raise
        except (SQLAlchemyError, OSError) as exc:
            raise JournalStorageError("Failed to read public stream events.") from exc

    def list_chat_registry(self, active_session_id: str | None = None) -> ChatRegistry:
        """Build U03/U05 ``GET /sessions`` registry over persisted sessions."""
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                opened_rows: Sequence[Any] = session.execute(
                    select(
                        JournalEventRow.scope_id,
                        JournalEventRow.payload,
                        JournalEventRow.ts,
                        literal_column("rowid").label("row_order"),
                    )
                    .where(
                        JournalEventRow.scope_kind == "session",
                        JournalEventRow.kind == "session.opened",
                    )
                    .order_by(JournalEventRow.ts.desc(), literal_column("rowid").desc())
                ).all()

                if not opened_rows:
                    if active_session_id is not None:
                        raise JournalNotFoundError(f"Active session {active_session_id!r} not found.")
                    return ChatRegistry(active_session_id=None, sessions=())

                # Fetch first user message per work session in one query.
                msg_rows = session.execute(
                    select(
                        JournalEventRow.scope_id,
                        JournalEventRow.seq,
                        JournalEventRow.payload,
                    )
                    .where(
                        JournalEventRow.scope_kind == "session",
                        JournalEventRow.kind == "message",
                    )
                    .order_by(JournalEventRow.scope_id.asc(), JournalEventRow.seq.asc())
                ).all()

                first_user_prompt: dict[str, str] = {}
                for sid, _seq, raw_payload in msg_rows:
                    if sid in first_user_prompt:
                        continue
                    p = json.loads(raw_payload)
                    if p.get("public_kind", "message") == "message" and p.get("speaker") == "user":
                        text_val = p.get("text", "")
                        if isinstance(text_val, str) and text_val.strip():
                            first_user_prompt[sid] = text_val

                entries_by_id: dict[str, ChatRegistryEntry] = {}
                ordered_ids: list[str] = []
                for sid, raw_payload, _ts, _order in opened_rows:
                    mode = json.loads(raw_payload)["mode"]
                    if mode == "add":
                        title = ADD_DEFAULT_TITLE
                    else:
                        title = first_user_prompt.get(sid, WORK_DEFAULT_TITLE)
                    entries_by_id[sid] = ChatRegistryEntry(session_id=sid, mode=mode, title=title)
                    ordered_ids.append(sid)

                if active_session_id is not None:
                    if active_session_id not in entries_by_id:
                        raise JournalNotFoundError(f"Active session {active_session_id!r} not found.")
                    ordered_entries = [entries_by_id[active_session_id]] + [
                        entries_by_id[sid] for sid in ordered_ids if sid != active_session_id
                    ]
                else:
                    ordered_entries = [entries_by_id[sid] for sid in ordered_ids]

                return ChatRegistry(
                    active_session_id=active_session_id,
                    sessions=tuple(ordered_entries),
                )
        except JournalNotFoundError:
            raise
        except (SQLAlchemyError, OSError) as exc:
            raise JournalStorageError("Failed to build chat registry.") from exc

    def get_session_archive(self, session_id: str) -> SessionArchiveSnapshot:
        """Build a read-only U03/U05 archive snapshot for a session.

        Excludes transient ``status`` (preserving cursor gaps) and all internal/thinking events.
        Preserves ``closed=None`` for interrupted sessions without fabricating a close reason.
        """
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                opened = session.execute(
                    select(JournalEventRow.payload).where(
                        JournalEventRow.scope_kind == "session",
                        JournalEventRow.scope_id == session_id,
                        JournalEventRow.kind == "session.opened",
                    )
                ).first()
                if opened is None:
                    raise JournalNotFoundError(f"Session {session_id!r} not found.")
                mode = json.loads(opened[0])["mode"]

                max_pub = session.execute(
                    select(func.max(JournalEventRow.public_seq)).where(
                        JournalEventRow.scope_kind == "session",
                        JournalEventRow.scope_id == session_id,
                        JournalEventRow.public_seq.is_not(None),
                    )
                ).scalar_one()
                cursor = 0 if max_pub is None else int(max_pub)

                public_rows = session.scalars(
                    select(JournalEventRow)
                    .where(
                        JournalEventRow.scope_kind == "session",
                        JournalEventRow.scope_id == session_id,
                        JournalEventRow.public_seq.is_not(None),
                        JournalEventRow.kind != "status",
                    )
                    .order_by(JournalEventRow.public_seq.asc())
                ).all()

                closed_row = session.execute(
                    select(JournalEventRow.payload).where(
                        JournalEventRow.scope_kind == "session",
                        JournalEventRow.scope_id == session_id,
                        JournalEventRow.kind == "session.closed",
                    )
                ).first()
                closed = (
                    {"kind": "closed", "reason": json.loads(closed_row[0])["reason"]}
                    if closed_row is not None
                    else None
                )

                events = tuple(_row_to_public_event(row) for row in public_rows)
                return SessionArchiveSnapshot(
                    session_id=session_id,
                    mode=mode,
                    cursor=cursor,
                    pending=None,
                    can_stop=False,
                    current_status=None,
                    events=events,
                    closed=closed,
                )
        except JournalNotFoundError:
            raise
        except (SQLAlchemyError, OSError) as exc:
            raise JournalStorageError("Failed to read session archive.") from exc

    def list_feedback(self, session_id: str | None = None) -> list[FeedbackRecord]:
        """List stored feedback records (optionally filtered to one ``session_id``)."""
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                stmt = select(FeedbackRecordRow).order_by(FeedbackRecordRow.ts.asc())
                if session_id is not None:
                    stmt = stmt.where(FeedbackRecordRow.session_id == session_id)
                rows = session.scalars(stmt).all()
                return [
                    FeedbackRecord(
                        session_id=r.session_id,
                        command_id=r.command_id,
                        event_id=r.event_id,
                        message_id=r.message_id,
                        rating=r.rating,
                        comment=r.comment,
                        ts=r.ts,
                    )
                    for r in rows
                ]
        except (SQLAlchemyError, OSError) as exc:
            raise JournalStorageError("Failed to list feedback records.") from exc

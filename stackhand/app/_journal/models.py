"""ORM tables, value objects, constants, exceptions, and row projections for the technical journal."""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    select,
    text,
)
from sqlalchemy.orm import Mapped, Session, mapped_column

from stackhand.app.db import Base
from stackhand.app.db import utc_now_iso as _db_utc_now_iso
from stackhand.observability.contracts import (
    CLOCK_SOURCES as VALID_CLOCK_SOURCES,
)
from stackhand.observability.contracts import (
    CORRELATION_STATUSES as VALID_CORRELATION_STATUSES,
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
    ClockSource,
    CorrelationStatus,
    DurationReason,
    RequestKind,
    TelemetryParentContext,
    TraceMode,
    make_local_trace_id,
)
from stackhand.observability.redaction import (
    SecretLeakageError as _BaseSecretLeakageError,
)
from stackhand.observability.redaction import (
    assert_no_secrets as _canonical_assert_no_secrets,
)
from stackhand.observability.redaction import (
    redact_secrets as _canonical_redact_secrets,
)
from stackhand.observability.redaction import (
    scrub_secret_text as _canonical_scrub_secret_text,
)

# ---------------------------------------------------------------------------
# Constants (aligned with journal.md, session-api.md, handles.md, operations.md, OD-002)
# ---------------------------------------------------------------------------

SUPPORTED_SCHEMA_VERSIONS = frozenset({1, 2})

VALID_ENVS = frozenset({"client", "eval"})
VALID_SCOPE_KINDS = frozenset({"session", "operation"})
VALID_SESSION_MODES = frozenset({"work", "add"})
VALID_REQUEST_WAIT_KINDS = frozenset({"question", "card"})
VALID_STATE_WRITE_PHASES = frozenset({"proposed", "applied", "rejected"})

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
VALID_ROLES = frozenset({"orchestrator", "local", "inspector", "curator"})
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

_PUBLIC_STREAM_KINDS = frozenset({"message", "status", "session.closed"})


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class JournalError(Exception):
    """Base error for U02/U05 journal operations."""


class JournalValidationError(JournalError, ValueError):
    """Raised when a journal event envelope or payload violates U02/U05 schema rules."""


class SecretLeakageError(JournalValidationError, _BaseSecretLeakageError):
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
# Secret Defense & Primitive Helpers
# ---------------------------------------------------------------------------


def _utc_now_iso() -> str:
    """Resolve ``utc_now_iso`` through the ``stackhand.app.journal`` facade so monkeypatches apply."""
    facade = sys.modules.get("stackhand.app.journal")
    fn = getattr(facade, "utc_now_iso", None) if facade is not None else None
    if callable(fn):
        return str(fn())
    return _db_utc_now_iso()


def assert_no_secrets(value: Any, *, path: str = "$") -> None:
    """Reject any SecretStr, TransportCredentials, SSH-key dict keys, or PEM/OpenSSH private keys."""
    _canonical_assert_no_secrets(value, path=path, error_cls=SecretLeakageError)


def redact_secrets(value: Any) -> Any:
    """Recursively strip SSH-key fields, SecretStr objects, and PEM/OpenSSH blocks before serialization.

    Guarantees ``assert_no_secrets(redact_secrets(x))`` always succeeds.
    """
    return _canonical_redact_secrets(value)


def scrub_secret_text(text: str, *, raw_secret: str | None = None) -> str:
    """Scrub PEM/OpenSSH private-key blocks and any full or line-level fragments of ``raw_secret``."""
    return _canonical_scrub_secret_text(text, raw_secret=raw_secret)


def canonical_json(data: Any) -> str:
    """Serialize ``data`` deterministically with sorted keys and compact separators."""
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


_canonical_json = canonical_json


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
    payload: Any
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


# ---------------------------------------------------------------------------
# Row Mappers & Request Verification Projections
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


def build_verified_request_record(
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


_build_verified_request_record = build_verified_request_record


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


__all__ = [
    "ADD_DEFAULT_TITLE",
    "INTERNAL_ERROR_USER_MESSAGE",
    "PROCESS_INSTANCE_ID",
    "SCHEMA_VERSION",
    "SLI_SQL_QUERY",
    "SUPPORTED_SCHEMA_VERSIONS",
    "VALID_CLOCK_SOURCES",
    "VALID_CLOSE_REASONS",
    "VALID_CORRELATION_STATUSES",
    "VALID_DURATION_REASONS",
    "VALID_ENVS",
    "VALID_EVENT_KINDS",
    "VALID_HANDLE_ERROR_CODES",
    "VALID_INFRA_SUBCODES",
    "VALID_MODEL_FINISHED_STATUSES",
    "VALID_PUBLIC_MESSAGE_KINDS",
    "VALID_RATINGS",
    "VALID_REQUEST_KINDS",
    "VALID_REQUEST_WAIT_KINDS",
    "VALID_ROLES",
    "VALID_SCOPE_KINDS",
    "VALID_SESSION_MODES",
    "VALID_SPEAKERS",
    "VALID_SSH_ATTEMPT_OUTCOMES",
    "VALID_STATE_WRITE_PHASES",
    "VALID_TRACE_MODES",
    "WORK_DEFAULT_TITLE",
    "_PUBLIC_STREAM_KINDS",
    "ActiveRequestHandle",
    "ChatRegistry",
    "ChatRegistryEntry",
    "ClockSource",
    "CorrelationStatus",
    "DuplicateSessionEventError",
    "DuplicateToolOutcomeError",
    "DurationReason",
    "EventConflictError",
    "FeedbackConflictError",
    "FeedbackReceipt",
    "FeedbackRecord",
    "FeedbackRecordRow",
    "JournalConflictError",
    "JournalError",
    "JournalEventInput",
    "JournalEventRow",
    "JournalNotFoundError",
    "JournalPosition",
    "JournalStorageError",
    "JournalValidationError",
    "ModelDispatchValidationRow",
    "PublicStreamEvent",
    "ReplayMismatchError",
    "ReplayNotFoundError",
    "ReplayToolRecord",
    "RequestKind",
    "RequestRecord",
    "RequestRecordRow",
    "RequestWait",
    "RequestWaitRow",
    "SecretLeakageError",
    "SessionArchiveSnapshot",
    "StoredJournalEvent",
    "SystemErrorOutcome",
    "TelemetryParentContext",
    "TraceMode",
    "_NormalizedEvent",
    "_build_verified_request_record",
    "_canonical_json",
    "_compute_correlation_status",
    "_compute_wait_total_from_rows",
    "_merge_non_overlapping_intervals_ns",
    "_require_non_empty_str",
    "_require_strict_bool",
    "_require_strict_int",
    "_row_to_public_event",
    "_row_to_request_wait",
    "_row_to_stored_event",
    "_utc_now_iso",
    "assert_no_secrets",
    "build_verified_request_record",
    "canonical_json",
    "make_local_trace_id",
    "make_request_id",
    "redact_secrets",
    "scrub_secret_text",
]

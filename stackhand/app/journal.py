"""U02 & U05: Append-only SQLite technical journal, replay extraction, and public chat history."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal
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

if TYPE_CHECKING:
    from stackhand.app.telemetry import ActiveTelemetrySpan, TelemetryRecorder

# ---------------------------------------------------------------------------
# Constants (aligned with journal.md, session-api.md, handles.md, operations.md)
# ---------------------------------------------------------------------------

SCHEMA_VERSION = 1

VALID_ENVS = frozenset({"client", "eval"})
VALID_SCOPE_KINDS = frozenset({"session", "operation"})
VALID_SESSION_MODES = frozenset({"work", "add"})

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
    }
)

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


@dataclass(frozen=True)
class JournalPosition:
    """Returned position ``(scope_kind, scope_id, seq)`` plus optional ``public_seq``."""

    event_id: str
    scope_kind: str
    scope_id: str
    seq: int
    public_seq: int | None = None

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

    def wire_content(self) -> str:
        """Return canonical wire JSON for ``ToolMessage.content`` without SSH access."""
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
    payload: dict[str, Any]
    payload_json: str
    content_hash: str


def _validate_and_normalize_event(
    event: JournalEventInput,
    *,
    default_env: str,
    default_series_id: str | None = None,
) -> _NormalizedEvent:
    event_id = _require_non_empty_str(event.event_id, "event_id")
    if event.schema_version != SCHEMA_VERSION:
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
        _require_strict_int(event.attempt_no, "attempt_no", minimum=1)

    try:
        ts_utc = normalize_utc_timestamp(event.ts)
    except ValueError as exc:
        raise JournalValidationError(str(exc)) from exc

    # Deep copy payload via dict conversion & check for secrets BEFORE any JSON serialization.
    payload = dict(event.payload)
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

    # Family-specific validation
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
            _require_strict_int(payload["elapsed_ns"], "model.finished.elapsed_ns", minimum=0)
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
        if trace_id is not None:
            payload.setdefault("trace_id", trace_id)
        if span_id is not None:
            payload.setdefault("span_id", span_id)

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

    try:
        payload_json = _canonical_json(payload)
    except (TypeError, ValueError) as exc:
        raise JournalValidationError("Journal event payload must be JSON-serializable.") from exc

    fingerprint_obj = {
        "schema_version": event.schema_version,
        "env": env,
        "series_id": series_id,
        "scope_kind": event.scope_kind,
        "scope_id": scope_id,
        "ts": ts_utc,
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
        "trace_id": trace_id,
        "span_id": span_id,
        "payload": payload,
    }
    content_hash = hashlib.sha256(_canonical_json(fingerprint_obj).encode("utf-8")).hexdigest()

    is_public = event.scope_kind == "session" and kind in _PUBLIC_STREAM_KINDS

    return _NormalizedEvent(
        event_id=event_id,
        schema_version=event.schema_version,
        env=env,
        series_id=series_id,
        scope_kind=event.scope_kind,
        scope_id=scope_id,
        ts=ts_utc,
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
        payload=payload,
        payload_json=payload_json,
        content_hash=content_hash,
    )


# ---------------------------------------------------------------------------
# JournalStore (U02 & U05)
# ---------------------------------------------------------------------------


class JournalStore:
    """Append-only SQLite technical journal and U05 public chat history repository."""

    def __init__(
        self,
        engine: Engine,
        *,
        env: str = "client",
        series_id: str | None = None,
        fallback_logger: logging.Logger | None = None,
        telemetry: TelemetryRecorder | None = None,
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
        self._telemetry = telemetry
        self._active_model_spans: dict[tuple[str, str, int], ActiveTelemetrySpan] = {}
        self._active_tool_spans: dict[tuple[str, str], ActiveTelemetrySpan] = {}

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

    # ------------------------------------------------------------------
    # Core Transactional Append
    # ------------------------------------------------------------------

    def _append_in_session(self, session: Session, norm: _NormalizedEvent) -> JournalPosition:
        existing = session.get(JournalEventRow, norm.event_id)
        if existing is not None:
            if existing.content_hash == norm.content_hash:
                return JournalPosition(
                    event_id=existing.event_id,
                    scope_kind=existing.scope_kind,
                    scope_id=existing.scope_id,
                    seq=existing.seq,
                    public_seq=existing.public_seq,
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
            trace_id=norm.trace_id,
            span_id=norm.span_id,
            payload=norm.payload_json,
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

    def _prepare_telemetry_for_append(
        self,
        event: JournalEventInput,
    ) -> tuple[
        JournalEventInput,
        tuple[str, str, int] | None,
        tuple[str, str] | None,
        ActiveTelemetrySpan | None,
        ActiveTelemetrySpan | None,
    ]:
        """Start/lookup stand OTel spans ONLY for actually executed model/tool calls."""
        if self._telemetry is None or not self._telemetry.is_enabled:
            return event, None, None, None, None
        eff_env = event.env if event.env is not None else self._env
        if eff_env != "eval":
            return event, None, None, None, None

        opened_model_key: tuple[str, str, int] | None = None
        opened_tool_key: tuple[str, str] | None = None
        closing_model_span: ActiveTelemetrySpan | None = None
        closing_tool_span: ActiveTelemetrySpan | None = None

        if (
            event.kind == "model.started"
            and event.trace_id is None
            and event.span_id is None
            and isinstance(event.model_call_id, str)
            and event.model_call_id.strip()
            and isinstance(event.attempt_no, int)
            and not isinstance(event.attempt_no, bool)
            and event.attempt_no >= 1
            and isinstance(event.role, str)
            and isinstance(event.turn_id, str)
            and event.turn_id.strip()
        ):
            parent_span = (
                self._active_tool_spans.get((event.scope_id, event.parent_call_id))
                if isinstance(event.parent_call_id, str)
                else None
            )
            extra_attrs: dict[str, Any] = {"stackhand.is_fixture": bool(event.is_fixture)}
            if event.fixture_ref is not None:
                extra_attrs["stackhand.fixture_ref"] = event.fixture_ref
            raw_model = event.payload.get("model") if isinstance(event.payload, Mapping) else None
            span = self._telemetry.start_model_span(
                session_id=event.scope_id,
                role=event.role,
                turn_id=event.turn_id,
                model_call_id=event.model_call_id,
                attempt_no=event.attempt_no,
                model=raw_model if isinstance(raw_model, str) else None,
                run_id=event.run_id,
                server_id=event.server_id,
                attributes=extra_attrs,
                parent_span=parent_span,
            )
            if span is not None:
                opened_model_key = (event.scope_id, event.model_call_id, event.attempt_no)
                self._active_model_spans[opened_model_key] = span
                event = replace(event, trace_id=span.trace_id, span_id=span.span_id)

        elif (
            event.kind == "model.finished"
            and isinstance(event.model_call_id, str)
            and isinstance(event.attempt_no, int)
            and not isinstance(event.attempt_no, bool)
        ):
            mkey = (event.scope_id, event.model_call_id, event.attempt_no)
            existing_span = self._active_model_spans.get(mkey)
            if existing_span is not None:
                closing_model_span = existing_span
                if event.trace_id is None and event.span_id is None:
                    event = replace(
                        event,
                        trace_id=existing_span.trace_id,
                        span_id=existing_span.span_id,
                    )

        elif (
            event.kind == "tool.started"
            and event.trace_id is None
            and event.span_id is None
            and isinstance(event.call_id, str)
            and event.call_id.strip()
            and isinstance(event.payload, Mapping)
            and isinstance(event.payload.get("name"), str)
            and str(event.payload["name"]).strip()
        ):
            parent_span = (
                self._active_tool_spans.get((event.scope_id, event.parent_call_id))
                if isinstance(event.parent_call_id, str)
                else None
            )
            extra_attrs = {"stackhand.is_fixture": bool(event.is_fixture)}
            if event.fixture_ref is not None:
                extra_attrs["stackhand.fixture_ref"] = event.fixture_ref
            span = self._telemetry.start_tool_span(
                session_id=event.scope_id,
                call_id=event.call_id,
                tool_name=str(event.payload["name"]),
                run_id=event.run_id,
                parent_call_id=event.parent_call_id,
                model_call_id=event.model_call_id,
                server_id=event.server_id,
                attributes=extra_attrs,
                parent_span=parent_span,
            )
            if span is not None:
                opened_tool_key = (event.scope_id, event.call_id)
                self._active_tool_spans[opened_tool_key] = span
                event = replace(event, trace_id=span.trace_id, span_id=span.span_id)

        elif event.kind == "tool.finished" and isinstance(event.call_id, str):
            tkey = (event.scope_id, event.call_id)
            existing_tool = self._active_tool_spans.get(tkey)
            if existing_tool is not None:
                closing_tool_span = existing_tool
                if event.trace_id is None and event.span_id is None:
                    event = replace(
                        event,
                        trace_id=existing_tool.trace_id,
                        span_id=existing_tool.span_id,
                    )

        return event, opened_model_key, opened_tool_key, closing_model_span, closing_tool_span

    def _finalize_telemetry_after_append(
        self,
        norm: _NormalizedEvent,
        *,
        closing_model_span: ActiveTelemetrySpan | None,
        closing_tool_span: ActiveTelemetrySpan | None,
    ) -> None:
        if closing_model_span is not None and norm.model_call_id is not None and norm.attempt_no is not None:
            self._active_model_spans.pop((norm.scope_id, norm.model_call_id, norm.attempt_no), None)
            status = str(norm.payload.get("status") or "")
            err_msg = (
                str(norm.payload.get("error_detail") or status)
                if status and status != "ok"
                else None
            )
            closing_model_span.end(
                error_message=err_msg,
                attributes={"stackhand.model.status": status},
            )
        if closing_tool_span is not None and norm.call_id is not None:
            self._active_tool_spans.pop((norm.scope_id, norm.call_id), None)
            outcome = str(norm.payload.get("outcome") or "")
            err_obj = norm.payload.get("error")
            err_msg = (
                str(err_obj.get("comment") or err_obj.get("code") or "tool_error")
                if outcome == "error" and isinstance(err_obj, Mapping)
                else ("tool_error" if outcome == "error" else None)
            )
            closing_tool_span.end(
                error_message=err_msg,
                attributes={
                    "stackhand.tool.outcome": outcome,
                    "stackhand.is_fixture": bool(norm.is_fixture),
                },
            )
        if norm.kind == "system.error" and norm.call_id is not None:
            errored_span = self._active_tool_spans.pop((norm.scope_id, norm.call_id), None)
            if errored_span is not None:
                errored_span.end(error_message=str(norm.payload.get("detail") or "system.error"))
        if norm.kind == "session.closed":
            for mkey in [k for k in self._active_model_spans if k[0] == norm.scope_id]:
                self._active_model_spans.pop(mkey).end()
            for tkey in [k for k in self._active_tool_spans if k[0] == norm.scope_id]:
                self._active_tool_spans.pop(tkey).end()

    def append(self, event: JournalEventInput) -> JournalPosition:
        """Append one validated event transactionally, assigning ``seq`` (and ``public_seq``)."""
        (
            enriched_event,
            opened_model_key,
            opened_tool_key,
            closing_model_span,
            closing_tool_span,
        ) = self._prepare_telemetry_for_append(event)
        try:
            norm = _validate_and_normalize_event(
                enriched_event,
                default_env=self._env,
                default_series_id=self._series_id,
            )
            with immediate_transaction(self._engine) as session:
                pos = self._append_in_session(session, norm)
        except (JournalValidationError, JournalConflictError):
            if opened_model_key is not None:
                sp = self._active_model_spans.pop(opened_model_key, None)
                if sp is not None:
                    sp.end(error_message="journal_validation_error")
            if opened_tool_key is not None:
                sp = self._active_tool_spans.pop(opened_tool_key, None)
                if sp is not None:
                    sp.end(error_message="journal_validation_error")
            raise
        except (SQLAlchemyError, OSError) as exc:
            if opened_model_key is not None:
                sp = self._active_model_spans.pop(opened_model_key, None)
                if sp is not None:
                    sp.end(error_message="journal_storage_error")
            if opened_tool_key is not None:
                sp = self._active_tool_spans.pop(opened_tool_key, None)
                if sp is not None:
                    sp.end(error_message="journal_storage_error")
            raise JournalStorageError("Failed to persist journal event.") from exc

        self._finalize_telemetry_after_append(
            norm,
            closing_model_span=closing_model_span,
            closing_tool_span=closing_tool_span,
        )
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
            )
        )

    def close_session(
        self,
        session_id: str,
        *,
        reason: str,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
    ) -> JournalPosition:
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="session",
                scope_id=session_id,
                kind="session.closed",
                payload={"reason": reason},
                is_fixture=is_fixture,
                fixture_ref=fixture_ref,
                ts=ts,
                env=env,
                series_id=series_id,
            )
        )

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
    ) -> FeedbackReceipt:
        """Persist idempotent feedback linked to an issued assistant answer of ``session_id``."""
        _require_non_empty_str(session_id, "session_id")
        _require_non_empty_str(command_id, "command_id")
        _require_non_empty_str(message_id, "message_id")
        if rating not in VALID_RATINGS:
            raise JournalValidationError(f"rating must be one of {sorted(VALID_RATINGS)}.")
        if comment is not None:
            if not isinstance(comment, str):
                raise JournalValidationError("comment must be a string or None.")
            assert_no_secrets(comment)

        ts_utc = normalize_utc_timestamp(ts)
        chosen_env = env if env is not None else self._env
        if chosen_env not in VALID_ENVS:
            raise JournalValidationError(f"Unsupported env {chosen_env!r}.")

        try:
            with immediate_transaction(self._engine) as session:
                existing = session.get(FeedbackRecordRow, (session_id, command_id))
                if existing is not None:
                    same = (
                        existing.message_id == message_id
                        and existing.rating == rating
                        and existing.comment == comment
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
                        ts=ts_utc,
                        env=chosen_env,
                        series_id=series_id,
                    ),
                    default_env=self._env,
                    default_series_id=self._series_id,
                )
                pos = self._append_in_session(session, norm)
                fb_row = FeedbackRecordRow(
                    session_id=session_id,
                    command_id=command_id,
                    event_id=pos.event_id,
                    message_id=message_id,
                    rating=rating,
                    comment=comment,
                    ts=ts_utc,
                )
                session.add(fb_row)
                session.flush()
                return FeedbackReceipt(
                    record=FeedbackRecord(
                        session_id=session_id,
                        command_id=command_id,
                        event_id=pos.event_id,
                        message_id=message_id,
                        rating=rating,
                        comment=comment,
                        ts=ts_utc,
                    ),
                    position=pos,
                    deduplicated=False,
                )
        except (JournalValidationError, JournalConflictError, JournalNotFoundError):
            raise
        except (SQLAlchemyError, OSError) as exc:
            raise JournalStorageError("Failed to record feedback.") from exc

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
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
    ) -> JournalPosition:
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="session",
                scope_id=session_id,
                kind="tool.started",
                payload={"name": name, "args": dict(args)},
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
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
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
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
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
            )
        )

    def record_agent_finished(
        self,
        session_id: str,
        *,
        run_id: str,
        parent_call_id: str,
        result: Mapping[str, Any],
        server_id: str | None = None,
        role: str = "local",
        turn_id: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
    ) -> JournalPosition:
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="session",
                scope_id=session_id,
                kind="agent.finished",
                payload={"result": dict(result)},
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
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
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
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
    ) -> JournalPosition:
        payload: dict[str, Any] = {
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
        return self.append(
            JournalEventInput(
                event_id=event_id or f"evt-{uuid4().hex}",
                scope_kind="operation",
                scope_id=operation_id,
                kind="server.deleted",
                payload=payload,
                operation_id=operation_id,
                server_id=server_id,
                ts=ts,
                env=env,
                series_id=series_id,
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
        ts: datetime | str | None = None,
        env: str | None = None,
        series_id: str | None = None,
        close_session: bool = True,
    ) -> SystemErrorOutcome:
        """Persist ``system.error`` + safe user message + ``internal_error`` closure, with JSON log fallback.

        Never leaks SSH keys into either SQLite or the fallback JSON application log, and
        always returns ``INTERNAL_ERROR_USER_MESSAGE`` for the engineer.
        """
        safe_detail = str(redact_secrets(detail))
        safe_context = redact_secrets(dict(context)) if context is not None else None
        ts_utc = normalize_utc_timestamp(ts) if ts is not None else utc_now_iso()
        chosen_env = env if env is not None else self._env
        chosen_series = series_id if series_id is not None else self._series_id

        err_payload: dict[str, Any] = {
            "step": step,
            "detail": safe_detail,
            "exception_type": exception_type,
            "needs_reconciliation": needs_reconciliation,
        }
        if safe_context is not None:
            err_payload["context"] = safe_context

        try:
            with immediate_transaction(self._engine) as session:
                err_norm = _validate_and_normalize_event(
                    JournalEventInput(
                        event_id=f"evt-{uuid4().hex}",
                        scope_kind=scope_kind,
                        scope_id=scope_id,
                        kind="system.error",
                        payload=err_payload,
                        role=role,
                        turn_id=turn_id,
                        run_id=run_id,
                        call_id=call_id,
                        model_call_id=model_call_id,
                        ts=ts_utc,
                        env=chosen_env,
                        series_id=chosen_series,
                    ),
                    default_env=self._env,
                    default_series_id=self._series_id,
                )
                err_pos = self._append_in_session(session, err_norm)

                msg_id: str | None = None
                if scope_kind == "session" and close_session:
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
                                ts=ts_utc,
                                env=chosen_env,
                                series_id=chosen_series,
                            ),
                            default_env=self._env,
                            default_series_id=self._series_id,
                        )
                        self._append_in_session(session, msg_norm)

                        close_norm = _validate_and_normalize_event(
                            JournalEventInput(
                                event_id=f"evt-{uuid4().hex}",
                                scope_kind="session",
                                scope_id=scope_id,
                                kind="session.closed",
                                payload={"reason": "internal_error"},
                                ts=ts_utc,
                                env=chosen_env,
                                series_id=chosen_series,
                            ),
                            default_env=self._env,
                            default_series_id=self._series_id,
                        )
                        self._append_in_session(session, close_norm)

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
            fallback_record = redact_secrets(
                {
                    "ts": ts_utc,
                    "level": "ERROR",
                    "event": "system.error.fallback",
                    "env": chosen_env,
                    "series_id": chosen_series,
                    "scope_kind": scope_kind,
                    "scope_id": scope_id,
                    "step": step,
                    "cause": safe_detail,
                    "detail": safe_detail,
                    "exception_type": exception_type,
                    "needs_reconciliation": needs_reconciliation,
                    "context": safe_context,
                    "storage_error_type": type(exc).__name__,
                    "user_message": INTERNAL_ERROR_USER_MESSAGE,
                    "close_reason": "internal_error",
                }
            )
            self._fallback_logger.error(json.dumps(fallback_record, ensure_ascii=False, sort_keys=True))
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
    # Querying & Replay Extraction (U02 / Group E)
    # ------------------------------------------------------------------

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

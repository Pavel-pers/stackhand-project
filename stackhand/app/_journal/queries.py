"""Read-only queries, replay extraction, chat registry, archive projection, and feedback listing."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from sqlalchemy import Engine, func, literal_column, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from stackhand.app._journal.models import (
    ADD_DEFAULT_TITLE,
    WORK_DEFAULT_TITLE,
    ChatRegistry,
    ChatRegistryEntry,
    FeedbackRecord,
    FeedbackRecordRow,
    JournalEventRow,
    JournalNotFoundError,
    JournalStorageError,
    JournalValidationError,
    PublicStreamEvent,
    ReplayMismatchError,
    ReplayNotFoundError,
    ReplayToolRecord,
    RequestRecord,
    RequestRecordRow,
    SessionArchiveSnapshot,
    StoredJournalEvent,
    _require_non_empty_str,
    _require_strict_int,
    _row_to_public_event,
    _row_to_stored_event,
    build_verified_request_record,
)
from stackhand.app._journal.validators import validate_handle_error, validate_observation_wire
from stackhand.observability.pointer import strict_json_equal


class JournalQueriesMixin:
    """Mixin providing read-only journal, request, replay, public archive, and feedback queries."""

    if TYPE_CHECKING:
        _engine: Engine

    def get_request_record(self, request_id: str) -> RequestRecord | None:
        """Read and verify one ``RequestRecord`` (re-checking wait & duration boundaries)."""
        try:
            with Session(self._engine, expire_on_commit=False) as session:
                req_row = session.get(RequestRecordRow, request_id)
                if req_row is None:
                    return None
                return build_verified_request_record(session, req_row)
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
                return [build_verified_request_record(session, r) for r in rows]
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
        if recorded_name != expected_name or not strict_json_equal(recorded_args, dict(expected_args)):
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


__all__ = ["JournalQueriesMixin"]

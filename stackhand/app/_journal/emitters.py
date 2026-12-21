"""Typed event emitter methods for all journal event families plus safe system-error recording."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from sqlalchemy import Engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from stackhand.app._journal.models import (
    INTERNAL_ERROR_USER_MESSAGE,
    VALID_ENVS,
    VALID_RATINGS,
    ActiveRequestHandle,
    FeedbackConflictError,
    FeedbackReceipt,
    FeedbackRecord,
    FeedbackRecordRow,
    JournalConflictError,
    JournalEventInput,
    JournalEventRow,
    JournalNotFoundError,
    JournalPosition,
    JournalStorageError,
    JournalValidationError,
    SystemErrorOutcome,
    TelemetryParentContext,
    TraceMode,
    _NormalizedEvent,
    _require_non_empty_str,
    _require_strict_int,
    _utc_now_iso,
    assert_no_secrets,
    redact_secrets,
)
from stackhand.app._journal.telemetry_bridge import (
    _emit_validated_safe_log,
    _to_safe_log_code,
    _to_safe_log_id,
    _to_safe_log_role,
)
from stackhand.app._journal.validators import _validate_and_normalize_event
from stackhand.app.db import immediate_transaction, normalize_utc_timestamp
from stackhand.app.servers import validate_card_draft
from stackhand.observability.safe_log import SafeLogRecord

if TYPE_CHECKING:
    from stackhand.app.telemetry import ActiveTelemetrySpan


class JournalEmittersMixin:
    """Mixin providing typed ``record_*`` / ``open_session`` / ``close_session`` helpers on ``JournalStore``."""

    if TYPE_CHECKING:
        _engine: Engine
        _env: str
        _series_id: str | None
        _fallback_logger: logging.Logger
        _process_instance_id: str
        _runtime_lock: threading.RLock
        _requests_by_id: dict[str, ActiveRequestHandle]

        def now_monotonic_ns(self) -> int: ...
        def append(self, event: JournalEventInput) -> JournalPosition: ...
        def _resolve_active_request_for_event(
            self,
            norm: _NormalizedEvent,
            parent_context: Any | None,
        ) -> TelemetryParentContext | None: ...
        def _track_monotonic_step_duration(
            self,
            norm: _NormalizedEvent,
        ) -> tuple[int | None, str | None]: ...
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
        ) -> JournalPosition: ...
        def _finalize_telemetry_after_append(
            self,
            norm: _NormalizedEvent,
            *,
            resolved_request_id: str | None,
            closing_ref: tuple[str, ActiveTelemetrySpan] | None,
            event_id: str,
        ) -> None: ...
        def _emit_primary_log(
            self,
            *,
            norm: _NormalizedEvent,
            pos: JournalPosition,
            trace_mode: str | None,
        ) -> None: ...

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
                observed_utc = _utc_now_iso()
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
        request_body_sha256: str | None = None,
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
        if request_body_sha256 is not None:
            payload["request_body_sha256"] = request_body_sha256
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
        gpu_time_source: str | None = None,
        gpu_source: str | None = None,
        gpu_sample_count: int | None = None,
        gpu_complete: bool | None = None,
        gpu_missing_reason: str | None = None,
        active_gpu_time_ns: int | None = None,
        util_weighted_gpu_time_ns: int | None = None,
        gpu_rate_usd_per_hour: float | None = None,
        gpu_rate_source: str | None = None,
        gpu_cost_usd: float | None = None,
        http_status: int | None = None,
        error_detail: str | None = None,
        ttft_start_monotonic_ns: int | None = None,
        ttft_first_token_monotonic_ns: int | None = None,
        ttft_ns: int | None = None,
        ttft_clock: str | None = None,
        ttft_measurer: str | None = None,
        ttft_missing_reason: str | None = None,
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
        o02_fields: dict[str, Any] = {
            "gpu_time_source": gpu_time_source,
            "gpu_source": gpu_source,
            "gpu_sample_count": gpu_sample_count,
            "gpu_complete": gpu_complete,
            "gpu_missing_reason": gpu_missing_reason,
            "active_gpu_time_ns": active_gpu_time_ns,
            "util_weighted_gpu_time_ns": util_weighted_gpu_time_ns,
            "gpu_rate_usd_per_hour": gpu_rate_usd_per_hour,
            "gpu_rate_source": gpu_rate_source,
            "gpu_cost_usd": gpu_cost_usd,
            "ttft_start_monotonic_ns": ttft_start_monotonic_ns,
            "ttft_first_token_monotonic_ns": ttft_first_token_monotonic_ns,
            "ttft_ns": ttft_ns,
            "ttft_clock": ttft_clock,
            "ttft_measurer": ttft_measurer,
            "ttft_missing_reason": ttft_missing_reason,
        }
        for fk, fv in o02_fields.items():
            if fv is not None:
                payload[fk] = fv
        if extra_metrics is not None:
            assert_no_secrets(extra_metrics)
            for mk, mv in extra_metrics.items():
                payload.setdefault(str(mk), mv)
        for fk in o02_fields:
            payload.setdefault(fk, None)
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
        turn_id: str | None = None,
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
                observed_utc = _utc_now_iso()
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
            observed_fb = _utc_now_iso()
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


__all__ = ["JournalEmittersMixin"]

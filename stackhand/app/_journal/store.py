"""Core ``JournalStore`` composing transactional append, request lifecycle, telemetry, emitters, and queries."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import Engine, func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from stackhand.app._journal.emitters import JournalEmittersMixin
from stackhand.app._journal.models import (
    PROCESS_INSTANCE_ID,
    VALID_CLOSE_REASONS,
    VALID_DURATION_REASONS,
    VALID_ENVS,
    VALID_REQUEST_KINDS,
    VALID_REQUEST_WAIT_KINDS,
    VALID_SCOPE_KINDS,
    ActiveRequestHandle,
    DuplicateSessionEventError,
    DuplicateToolOutcomeError,
    EventConflictError,
    JournalConflictError,
    JournalEventInput,
    JournalEventRow,
    JournalNotFoundError,
    JournalPosition,
    JournalStorageError,
    JournalValidationError,
    ModelDispatchValidationRow,
    RequestKind,
    RequestRecord,
    RequestRecordRow,
    RequestWaitRow,
    TelemetryParentContext,
    TraceMode,
    _compute_wait_total_from_rows,
    _NormalizedEvent,
    _require_non_empty_str,
    _require_strict_bool,
    _require_strict_int,
    _utc_now_iso,
    assert_no_secrets,
    build_verified_request_record,
    canonical_json,
    make_local_trace_id,
    make_request_id,
)
from stackhand.app._journal.queries import JournalQueriesMixin
from stackhand.app._journal.telemetry_bridge import JournalTelemetryMixin
from stackhand.app._journal.validators import _compute_v1_compat_hash, _validate_and_normalize_event
from stackhand.app.db import immediate_transaction, normalize_utc_timestamp

if TYPE_CHECKING:
    from stackhand.app.telemetry import ActiveTelemetrySpan, TelemetryRecorder


class JournalStore(JournalTelemetryMixin, JournalEmittersMixin, JournalQueriesMixin):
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
        observed_start = _utc_now_iso()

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
        observed_end = _utc_now_iso()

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
                verified = build_verified_request_record(db_session, req_row)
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
        eff_observed = observed_at_utc or _utc_now_iso()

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
        payload_json = canonical_json(payload_dict)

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
        problem_json = canonical_json(dict(first_problem)) if first_problem is not None else None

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
                observed_utc = _utc_now_iso()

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


__all__ = ["JournalStore"]

"""OpenTelemetry span bridge, safe-log emitters, and monotonic step duration tracking for JournalStore."""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal, cast

from stackhand.app._journal.models import (
    ActiveRequestHandle,
    JournalPosition,
    TelemetryParentContext,
    TraceMode,
    _NormalizedEvent,
    _utc_now_iso,
)
from stackhand.observability.contracts import (
    NormalizedRole,
    is_safe_technical_id,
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


class JournalTelemetryMixin:
    """Mixin providing OTel span lifecycle, safe JSON logging, and monotonic step duration tracking."""

    if TYPE_CHECKING:
        _fallback_logger: logging.Logger
        _event_logger: logging.Logger | None
        _telemetry: TelemetryRecorder | None
        _process_instance_id: str
        _runtime_lock: threading.RLock
        _active_request_spans: dict[tuple[str, str, str], ActiveTelemetrySpan]
        _active_turn_spans: dict[tuple[str, str, str, str, str, str], ActiveTelemetrySpan]
        _active_model_spans: dict[tuple[str, str, str, int], ActiveTelemetrySpan]
        _active_tool_spans: dict[tuple[str, str, str, str], ActiveTelemetrySpan]
        _active_agent_spans: dict[tuple[str, str, str], ActiveTelemetrySpan]
        _active_requests: dict[tuple[str, str], ActiveRequestHandle]
        _requests_by_id: dict[str, ActiveRequestHandle]
        _session_open_mono: dict[str, tuple[int, str]]
        _step_start_mono: dict[tuple[Any, ...], tuple[int, str]]

        def now_monotonic_ns(self) -> int: ...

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
            observed_at_utc=pos.observed_at_utc or _utc_now_iso(),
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
            observed_at_utc=_utc_now_iso(),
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


__all__ = [
    "JournalTelemetryMixin",
    "_emit_validated_safe_log",
    "_extract_safe_telemetry_meta_projection",
    "_to_safe_log_code",
    "_to_safe_log_id",
    "_to_safe_log_role",
]

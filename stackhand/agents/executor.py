"""A05. Unified action executor, quota & failure-streak engine, routing decisions, and U02 event sinks.

Implements one shared dispatch-and-execute node for all four roles (`orchestrator`, `local_agent`,
`inspector`, `curator`):
- Runs A03 reply inspection & Priority 1–6 checks (`inspect_turn_outcome`)
- Enforces Priority 7 special transitions (`question_limit`, `last_card`) and normal quotas
- Maintains session failure streaks `(consecutive_invalid, consecutive_quota_refusal)`
- Tracks attempt budgets separately from delivered final replies and shown confirmation cards
- Formats A04 diagnostics on retryable refusals and clears diagnostics upon execution
- Emits U02 journal events (`tool.started`, `tool.rejected`, `tool.finished`, `system.error`)
  to either an in-memory sink or real ``stackhand.app.journal.JournalStore``.
"""

from __future__ import annotations

import inspect
import json
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, runtime_checkable

from langchain_core.messages import ToolMessage
from pydantic import BaseModel

from stackhand.app.journal import JournalStorageError, JournalStore, redact_secrets
from stackhand.handles import HandleError, HandleResult, Observation
from stackhand.inference import NotSent, TurnOutcome

from .dispatch import (
    NonReplyInspection,
    ReplyInspection,
    ResolvedDelegateTarget,
    ServerResolverSource,
    inspect_turn_outcome,
)
from .feedback import format_diagnostic, problem_quota_exceeded
from .observability import (
    JournalStoreRoleTurnEventSink,
    RoleTurnEventSink,
    TelemetryParentContext,
    ToolClass,
    build_safe_tool_input,
    build_safe_tool_output,
    call_method_with_supported_kwargs,
    call_with_supported_kwargs,
    classify_tool_name,
    emit_ssh_attempts_to_sink,
    extract_telemetry_meta_dict,
    is_replay_propagating_exception,
    normalize_role_name,
)
from .projections import CardFields, InspectorArtifact, OrchestratorServerProjection
from .roles import ROLE_SPECS
from .schema_validation import ValidationProblem
from .serialization import dumps_model_json
from .state import (
    AddGraphState,
    ConsecutiveFailures,
    DeliveredReplyEvent,
    ExecutedActionEvent,
    LocalAgentRunState,
    RejectedAttemptEvent,
    WaitResolutionEvent,
    WorkGraphState,
)
from .types import CloseReason, InvalidStateError, RoleName, WaitKind

DecisionKind = Literal[
    "retry",
    "continue",
    "wait",
    "delegate",
    "handoff",
    "finish_run",
    "close",
]

DispatchEventKind = Literal[
    "tool.started",
    "tool.rejected",
    "tool.finished",
    "system.error",
]

MAX_CONSECUTIVE_INVALID = 3
MAX_CONSECUTIVE_QUOTA_REFUSALS = 10
MAX_DELIVERED_FINAL_REPLIES = 3
MAX_SHOWN_CARDS = 3


def _to_journal_role(role: RoleName) -> str:
    """Bridge Group A canonical ``local_agent`` to U02 ``JournalStore`` role string ``local``."""
    return normalize_role_name(role)


def _resolve_ts(
    ts: datetime | str | None,
    *,
    clock_fn: Callable[[], datetime] | None = None,
) -> datetime | str:
    if ts is not None:
        return ts
    if clock_fn is not None:
        return clock_fn()
    return datetime.now(UTC)


@dataclass(frozen=True)
class TurnMetadata:
    """Correlation IDs for U02 journal events of one logical model turn."""

    session_id: str | None = None
    turn_id: str = "turn-1"
    model_call_id: str = "mc-1"
    run_id: str | None = None
    parent_call_id: str | None = None
    server_id: str | None = None
    ts: datetime | str | None = None
    is_fixture: bool = False
    fixture_ref: str | None = None
    trace_id: str | None = None
    span_id: str | None = None
    parent_context: TelemetryParentContext | None = None


@dataclass(frozen=True)
class ActionExecutionRequest:
    """Structured admitted action passed to an execution callback."""

    role: RoleName
    name: str
    call_id: str
    arguments: Mapping[str, Any]
    parsed_model: BaseModel | None = None
    delegate_target: ResolvedDelegateTarget | None = None
    artifact: InspectorArtifact | None = None
    card: CardFields | None = None
    card_revision: int | None = None
    is_handle: bool = False
    thinking: str | None = None
    scope_kind: str = "session"
    session_id: str | None = None
    run_id: str | None = None
    parent_call_id: str | None = None
    turn_id: str | None = None
    model_call_id: str | None = None
    server_id: str | None = None


@dataclass(frozen=True)
class PendingWaitCall:
    """Saved call metadata for an open wait (`ask-user`, `QA`, `confirmation`) until engineer resumes."""

    call_id: str
    action_name: Literal["ask-user", "QA", "confirmation"]
    arguments: Mapping[str, Any]
    wait_kind: WaitKind
    wait_target_role: RoleName
    thinking: str | None = None
    raw_ollama_tool_calls: tuple[dict[str, Any], ...] | None = None
    local_tool_call_ids: Mapping[str, int] | None = None
    card: CardFields | None = None
    card_revision: int | None = None


ActionExecutor = Callable[[ActionExecutionRequest], Any]
AsyncActionExecutor = Callable[[ActionExecutionRequest], Awaitable[Any] | Any]


@dataclass(frozen=True)
class HandleExecutionOutput:
    """Optional wrapper returned by handle executors to attach per-observation fixture & telemetry metadata."""

    result: HandleResult
    is_fixture: bool | None = None
    fixture_ref: str | None = None
    telemetry_meta: Mapping[str, Any] | None = None
    ssh_attempts: tuple[Mapping[str, Any], ...] = ()


@dataclass(frozen=True)
class HandleReplayCallContext:
    """Full correlation context delivered to O-04 offline handle replay handlers (04.5)."""

    scope_kind: str
    scope_id: str
    run_id: str | None
    call_id: str
    parent_call_id: str | None
    turn_id: str
    model_call_id: str
    server_id: str | None
    role: str
    handle_name: str
    arguments: dict[str, Any]


ReplayHandleReturn = HandleResult | HandleExecutionOutput
ReplayHandleHandler = Callable[
    [HandleReplayCallContext],
    Awaitable[ReplayHandleReturn] | ReplayHandleReturn,
]


# ---------------------------------------------------------------------------
# U02 Event Sinks (In-Memory & Real JournalStore Adapter)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DispatchEventRecord:
    """One recorded U02 event emitted by A05."""

    kind: DispatchEventKind
    session_id: str
    role: RoleName
    turn_id: str
    model_call_id: str
    run_id: str | None
    parent_call_id: str | None
    call_id: str | None
    server_id: str | None
    payload: dict[str, Any]


@dataclass(frozen=True)
class DispatchValidationRecord:
    """Validation verdict keyed by ``model_call_id`` for U02 / Group E format metrics."""

    model_call_id: str
    format_valid: bool
    fmt_json: bool
    fmt_schema: bool
    executed: bool
    first_problem: dict[str, Any] | None = None


@runtime_checkable
class DispatchEventSink(Protocol):
    """Protocol implemented by in-memory test sinks and ``JournalStoreDispatchSink``."""

    def on_tool_started(
        self,
        *,
        session_id: str,
        role: RoleName,
        turn_id: str,
        model_call_id: str,
        call_id: str,
        name: str,
        args: Mapping[str, Any],
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        meta: TurnMetadata | None = None,
        tool_class: ToolClass | None = None,
        safe_input: Mapping[str, Any] | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> None: ...

    def on_tool_rejected(
        self,
        *,
        session_id: str,
        role: RoleName,
        turn_id: str,
        model_call_id: str,
        reason: str,
        format_valid: bool,
        fmt_json: bool,
        fmt_schema: bool,
        name: str | None = None,
        args: Any = None,
        first_problem: Mapping[str, Any] | None = None,
        schema: Mapping[str, Any] | None = None,
        used: int | None = None,
        limit: int | None = None,
        call_id: str | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        meta: TurnMetadata | None = None,
        tool_class: ToolClass | None = None,
        safe_input: Mapping[str, Any] | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> None: ...

    def on_tool_finished(
        self,
        *,
        session_id: str,
        role: RoleName,
        turn_id: str,
        model_call_id: str,
        call_id: str,
        name: str,
        args: Mapping[str, Any],
        outcome: Literal["ok", "error"],
        result: Mapping[str, Any] | None = None,
        error: Mapping[str, Any] | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        meta: TurnMetadata | None = None,
        tool_class: ToolClass | None = None,
        duration_ns: int | None = None,
        duration_reason: str | None = None,
        wire_str: str | None = None,
        telemetry_meta: Mapping[str, Any] | None = None,
        safe_output: Mapping[str, Any] | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> None: ...

    def on_system_error(
        self,
        *,
        session_id: str,
        role: RoleName,
        turn_id: str,
        model_call_id: str,
        step: str,
        detail: str,
        exception_type: str | None = None,
        format_valid: bool | None = None,
        fmt_json: bool | None = None,
        fmt_schema: bool | None = None,
        call_id: str | None = None,
        run_id: str | None = None,
        context: Mapping[str, Any] | None = None,
        meta: TurnMetadata | None = None,
    ) -> None: ...


class InMemoryDispatchEventSink:
    """In-memory U02 event collector for fast isolated A-02 tests."""

    def __init__(self) -> None:
        self.events: list[DispatchEventRecord] = []
        self.validations: dict[str, DispatchValidationRecord] = {}

    def by_kind(self, kind: DispatchEventKind) -> list[DispatchEventRecord]:
        return [e for e in self.events if e.kind == kind]

    def for_model_call(self, model_call_id: str) -> list[DispatchEventRecord]:
        return [e for e in self.events if e.model_call_id == model_call_id]

    def validation_for(self, model_call_id: str) -> DispatchValidationRecord | None:
        return self.validations.get(model_call_id)

    def on_tool_started(
        self,
        *,
        session_id: str,
        role: RoleName,
        turn_id: str,
        model_call_id: str,
        call_id: str,
        name: str,
        args: Mapping[str, Any],
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        meta: TurnMetadata | None = None,
        tool_class: ToolClass | None = None,
        safe_input: Mapping[str, Any] | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> None:
        _ = parent_context
        payload: dict[str, Any] = {"name": name, "args": deepcopy(dict(args))}
        if tool_class is not None:
            payload["tool_class"] = tool_class
        if safe_input is not None:
            payload["safe_input"] = deepcopy(dict(safe_input))
        self.events.append(
            DispatchEventRecord(
                kind="tool.started",
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                run_id=run_id,
                parent_call_id=parent_call_id,
                call_id=call_id,
                server_id=server_id,
                payload=payload,
            )
        )

    def on_tool_rejected(
        self,
        *,
        session_id: str,
        role: RoleName,
        turn_id: str,
        model_call_id: str,
        reason: str,
        format_valid: bool,
        fmt_json: bool,
        fmt_schema: bool,
        name: str | None = None,
        args: Any = None,
        first_problem: Mapping[str, Any] | None = None,
        schema: Mapping[str, Any] | None = None,
        used: int | None = None,
        limit: int | None = None,
        call_id: str | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        meta: TurnMetadata | None = None,
        tool_class: ToolClass | None = None,
        safe_input: Mapping[str, Any] | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> None:
        _ = parent_context
        payload: dict[str, Any] = {
            "name": name,
            "args": deepcopy(args),
            "reason": reason,
            "executed": False,
            "format_valid": format_valid,
            "fmt_json": fmt_json,
            "fmt_schema": fmt_schema,
            "first_problem": dict(first_problem) if first_problem is not None else None,
        }
        if schema is not None:
            payload["schema"] = deepcopy(dict(schema))
        if used is not None:
            payload["used"] = used
        if limit is not None:
            payload["limit"] = limit
        if tool_class is not None:
            payload["tool_class"] = tool_class
        if safe_input is not None:
            payload["safe_input"] = deepcopy(dict(safe_input))
        self.events.append(
            DispatchEventRecord(
                kind="tool.rejected",
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                run_id=run_id,
                parent_call_id=parent_call_id,
                call_id=call_id,
                server_id=server_id,
                payload=payload,
            )
        )
        self.validations[model_call_id] = DispatchValidationRecord(
            model_call_id=model_call_id,
            format_valid=format_valid,
            fmt_json=fmt_json,
            fmt_schema=fmt_schema,
            executed=False,
            first_problem=dict(first_problem) if first_problem is not None else None,
        )

    def on_tool_finished(
        self,
        *,
        session_id: str,
        role: RoleName,
        turn_id: str,
        model_call_id: str,
        call_id: str,
        name: str,
        args: Mapping[str, Any],
        outcome: Literal["ok", "error"],
        result: Mapping[str, Any] | None = None,
        error: Mapping[str, Any] | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        meta: TurnMetadata | None = None,
        tool_class: ToolClass | None = None,
        duration_ns: int | None = None,
        duration_reason: str | None = None,
        wire_str: str | None = None,
        telemetry_meta: Mapping[str, Any] | None = None,
        safe_output: Mapping[str, Any] | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> None:
        _ = parent_context
        payload: dict[str, Any] = {
            "name": name,
            "args": deepcopy(dict(args)),
            "outcome": outcome,
            "executed": True,
        }
        if outcome == "ok":
            payload["result"] = deepcopy(dict(result)) if result is not None else None
        else:
            payload["error"] = deepcopy(dict(error)) if error is not None else None
        if tool_class is not None:
            payload["tool_class"] = tool_class
        if duration_ns is not None:
            payload["duration_ns"] = duration_ns
        if duration_reason is not None:
            payload["duration_reason"] = duration_reason
        if wire_str is not None:
            payload["wire_str"] = wire_str
        if telemetry_meta is not None:
            payload["telemetry_meta"] = deepcopy(dict(telemetry_meta))
        if safe_output is not None:
            payload["safe_output"] = deepcopy(dict(safe_output))
        if meta is not None:
            payload["is_fixture"] = meta.is_fixture
            payload["fixture_ref"] = meta.fixture_ref
        self.events.append(
            DispatchEventRecord(
                kind="tool.finished",
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                run_id=run_id,
                parent_call_id=parent_call_id,
                call_id=call_id,
                server_id=server_id,
                payload=payload,
            )
        )
        self.validations[model_call_id] = DispatchValidationRecord(
            model_call_id=model_call_id,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            first_problem=None,
        )

    def on_system_error(
        self,
        *,
        session_id: str,
        role: RoleName,
        turn_id: str,
        model_call_id: str,
        step: str,
        detail: str,
        exception_type: str | None = None,
        format_valid: bool | None = None,
        fmt_json: bool | None = None,
        fmt_schema: bool | None = None,
        call_id: str | None = None,
        run_id: str | None = None,
        context: Mapping[str, Any] | None = None,
        meta: TurnMetadata | None = None,
    ) -> None:
        safe_detail = str(redact_secrets(detail))
        payload: dict[str, Any] = {
            "step": step,
            "detail": safe_detail,
            "exception_type": exception_type,
        }
        if context is not None:
            payload["context"] = redact_secrets(dict(context))
        self.events.append(
            DispatchEventRecord(
                kind="system.error",
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                run_id=run_id,
                parent_call_id=None,
                call_id=call_id,
                server_id=None,
                payload=payload,
            )
        )
        if format_valid is not None and fmt_json is not None and fmt_schema is not None:
            self.validations[model_call_id] = DispatchValidationRecord(
                model_call_id=model_call_id,
                format_valid=format_valid,
                fmt_json=fmt_json,
                fmt_schema=fmt_schema,
                executed=False,
                first_problem=None,
            )


class JournalStoreDispatchSink:
    """Production adapter writing A05 dispatch events directly into U02 ``JournalStore``."""

    def __init__(
        self,
        store: JournalStore,
        *,
        close_session_on_system_error: bool = False,
        clock_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = store
        self._close_session_on_system_error = close_session_on_system_error
        self._clock_fn = clock_fn

    @property
    def store(self) -> JournalStore:
        return self._store

    @property
    def clock_fn(self) -> Callable[[], datetime] | None:
        return self._clock_fn

    def _ts(self, meta: TurnMetadata | None) -> datetime | str:
        return _resolve_ts(meta.ts if meta is not None else None, clock_fn=self._clock_fn)

    def on_tool_started(
        self,
        *,
        session_id: str,
        role: RoleName,
        turn_id: str,
        model_call_id: str,
        call_id: str,
        name: str,
        args: Mapping[str, Any],
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        meta: TurnMetadata | None = None,
        tool_class: ToolClass | None = None,
        safe_input: Mapping[str, Any] | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> None:
        safe_args = redact_secrets(dict(args))
        eff_parent = parent_context if parent_context is not None else (
            meta.parent_context if meta is not None else None
        )
        call_method_with_supported_kwargs(
            self._store,
            "record_tool_started",
            session_id,
            call_id=call_id,
            name=name,
            args=safe_args,
            role=_to_journal_role(role),
            turn_id=turn_id,
            run_id=run_id,
            parent_call_id=parent_call_id,
            model_call_id=model_call_id,
            server_id=server_id,
            trace_id=meta.trace_id if meta is not None else None,
            span_id=meta.span_id if meta is not None else None,
            ts=self._ts(meta),
            tool_class=tool_class,
            safe_input=redact_secrets(dict(safe_input)) if safe_input is not None else None,
            parent_context=eff_parent,
        )

    def on_tool_rejected(
        self,
        *,
        session_id: str,
        role: RoleName,
        turn_id: str,
        model_call_id: str,
        reason: str,
        format_valid: bool,
        fmt_json: bool,
        fmt_schema: bool,
        name: str | None = None,
        args: Any = None,
        first_problem: Mapping[str, Any] | None = None,
        schema: Mapping[str, Any] | None = None,
        used: int | None = None,
        limit: int | None = None,
        call_id: str | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        meta: TurnMetadata | None = None,
        tool_class: ToolClass | None = None,
        safe_input: Mapping[str, Any] | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> None:
        safe_args = redact_secrets(args) if args is not None else None
        safe_problem = redact_secrets(dict(first_problem)) if first_problem is not None else None
        eff_parent = parent_context if parent_context is not None else (
            meta.parent_context if meta is not None else None
        )
        call_method_with_supported_kwargs(
            self._store,
            "record_tool_rejected",
            session_id,
            reason=reason,
            format_valid=format_valid,
            fmt_json=fmt_json,
            fmt_schema=fmt_schema,
            name=name,
            args=safe_args,
            first_problem=safe_problem,
            schema=schema,
            used=used,
            limit=limit,
            call_id=call_id,
            role=_to_journal_role(role),
            turn_id=turn_id,
            run_id=run_id,
            parent_call_id=parent_call_id,
            model_call_id=model_call_id,
            server_id=server_id,
            trace_id=meta.trace_id if meta is not None else None,
            span_id=meta.span_id if meta is not None else None,
            ts=self._ts(meta),
            tool_class=tool_class,
            safe_input=redact_secrets(dict(safe_input)) if safe_input is not None else None,
            parent_context=eff_parent,
        )

    def on_tool_finished(
        self,
        *,
        session_id: str,
        role: RoleName,
        turn_id: str,
        model_call_id: str,
        call_id: str,
        name: str,
        args: Mapping[str, Any],
        outcome: Literal["ok", "error"],
        result: Mapping[str, Any] | None = None,
        error: Mapping[str, Any] | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        meta: TurnMetadata | None = None,
        tool_class: ToolClass | None = None,
        duration_ns: int | None = None,
        duration_reason: str | None = None,
        wire_str: str | None = None,
        telemetry_meta: Mapping[str, Any] | None = None,
        safe_output: Mapping[str, Any] | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> None:
        ts = self._ts(meta)
        safe_args = redact_secrets(dict(args))
        eff_parent = parent_context if parent_context is not None else (
            meta.parent_context if meta is not None else None
        )
        safe_wire = str(redact_secrets(wire_str)) if wire_str is not None else None
        pos = call_method_with_supported_kwargs(
            self._store,
            "record_tool_finished",
            session_id,
            call_id=call_id,
            name=name,
            args=safe_args,
            outcome=outcome,
            result=redact_secrets(dict(result)) if result is not None else None,
            error=redact_secrets(dict(error)) if error is not None else None,
            role=_to_journal_role(role),
            turn_id=turn_id,
            run_id=run_id,
            parent_call_id=parent_call_id,
            model_call_id=model_call_id,
            server_id=server_id,
            is_fixture=meta.is_fixture if meta is not None else False,
            fixture_ref=meta.fixture_ref if meta is not None else None,
            trace_id=meta.trace_id if meta is not None else None,
            span_id=meta.span_id if meta is not None else None,
            ts=ts,
            tool_class=tool_class,
            duration_ns=duration_ns,
            duration_reason=duration_reason,
            wire_str=safe_wire,
            telemetry_meta=(
                redact_secrets(dict(telemetry_meta)) if telemetry_meta is not None else None
            ),
            safe_output=(
                redact_secrets(dict(safe_output)) if safe_output is not None else None
            ),
            parent_context=eff_parent,
        )
        self._store.record_dispatch_validation(
            scope_kind="session",
            scope_id=session_id,
            model_call_id=model_call_id,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            first_problem=None,
            linked_event_id=pos.event_id,
            ts=ts,
        )

    def on_system_error(
        self,
        *,
        session_id: str,
        role: RoleName,
        turn_id: str,
        model_call_id: str,
        step: str,
        detail: str,
        exception_type: str | None = None,
        format_valid: bool | None = None,
        fmt_json: bool | None = None,
        fmt_schema: bool | None = None,
        call_id: str | None = None,
        run_id: str | None = None,
        context: Mapping[str, Any] | None = None,
        meta: TurnMetadata | None = None,
    ) -> None:
        ts = self._ts(meta)
        safe_detail = str(redact_secrets(detail))
        safe_context = redact_secrets(dict(context)) if context is not None else None
        if self._close_session_on_system_error:
            outcome = self._store.record_system_error_safe(
                scope_kind="session",
                scope_id=session_id,
                step=step,
                detail=safe_detail,
                exception_type=exception_type,
                context=safe_context,
                role=_to_journal_role(role),
                turn_id=turn_id,
                run_id=run_id,
                call_id=call_id,
                model_call_id=model_call_id,
                ts=ts,
            )
            linked_id = outcome.error_event_id
        else:
            pos = self._store.record_system_error(
                scope_kind="session",
                scope_id=session_id,
                step=step,
                detail=safe_detail,
                exception_type=exception_type,
                context=safe_context,
                role=_to_journal_role(role),
                turn_id=turn_id,
                run_id=run_id,
                call_id=call_id,
                model_call_id=model_call_id,
                ts=ts,
            )
            linked_id = pos.event_id

        if format_valid is not None:
            self._store.record_dispatch_validation(
                scope_kind="session",
                scope_id=session_id,
                model_call_id=model_call_id,
                format_valid=format_valid,
                fmt_json=fmt_json,
                fmt_schema=fmt_schema,
                executed=False,
                first_problem=None,
                linked_event_id=linked_id,
                ts=ts,
            )


# ---------------------------------------------------------------------------
# Quota & Available Actions Helpers
# ---------------------------------------------------------------------------


def _tool_names_from_schemas(tools: Sequence[Mapping[str, Any]]) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for item in tools:
        if not isinstance(item, Mapping):
            continue
        fn = item.get("function")
        if not isinstance(fn, Mapping):
            continue
        name = fn.get("name")
        if isinstance(name, str) and name and name not in seen:
            seen.add(name)
            names.append(name)
    return names


def _role_for_state(state: WorkGraphState | LocalAgentRunState | AddGraphState) -> RoleName:
    if isinstance(state, WorkGraphState):
        return "orchestrator"
    if isinstance(state, LocalAgentRunState):
        return "local_agent"
    if isinstance(state, AddGraphState):
        return state.active_role
    raise InvalidStateError(f"Unsupported graph state type: {type(state).__name__}")


def _quota_info_for_action(
    role: RoleName,
    action_name: str,
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
) -> tuple[str | None, int | None, int | None]:
    """Return ``(quota_key, remaining, limit)`` for ``action_name`` or ``(None, None, None)`` if unlimited."""
    spec = ROLE_SPECS[role]
    if role == "orchestrator":
        assert isinstance(state, WorkGraphState)
        if action_name == "delegate":
            return "delegate", state.quotas.delegate_remaining, spec.quota_for_key("delegate").limit
        if action_name == "ask-user":
            return "ask-user", state.quotas.ask_user_remaining, spec.quota_for_key("ask-user").limit
        if action_name in {"answer-user", "reject"}:
            return (
                "answer-user+reject",
                state.quotas.final_reply_remaining,
                spec.quota_for_key("answer-user+reject").limit,
            )
        return None, None, None

    if role == "local_agent":
        assert isinstance(state, LocalAgentRunState)
        if action_name in {"answer", "escalate"}:
            return None, None, None
        return "read", state.quotas.read_remaining, spec.quota_for_key("read").limit

    if role == "inspector":
        assert isinstance(state, AddGraphState)
        if action_name == "submit":
            return None, None, None
        if action_name == "ask-user":
            return (
                "ask-user",
                state.inspector_quotas.ask_user_remaining,
                spec.quota_for_key("ask-user").limit,
            )
        return "read", state.inspector_quotas.read_remaining, spec.quota_for_key("read").limit

    if role == "curator":
        assert isinstance(state, AddGraphState)
        if action_name == "deny":
            return None, None, None
        if action_name == "QA":
            return "QA", state.curator_quotas.qa_remaining, spec.quota_for_key("QA").limit
        if action_name == "confirmation":
            return (
                "confirmation",
                state.curator_quotas.confirmation_remaining,
                spec.quota_for_key("confirmation").limit,
            )
        return None, None, None

    raise InvalidStateError(f"Unsupported role: {role!r}")


def _deduct_quota_if_positive(
    role: RoleName,
    action_name: str,
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
) -> bool:
    """Decrement the action's quota by 1 if it has a quota and remaining > 0 (never goes below 0)."""
    key, remaining, _ = _quota_info_for_action(role, action_name, state)
    if key is None or remaining is None or remaining <= 0:
        return False

    if role == "orchestrator":
        assert isinstance(state, WorkGraphState)
        if key == "delegate":
            state.quotas.delegate_remaining -= 1
        elif key == "ask-user":
            state.quotas.ask_user_remaining -= 1
        elif key == "answer-user+reject":
            state.quotas.final_reply_remaining -= 1
    elif role == "local_agent":
        assert isinstance(state, LocalAgentRunState)
        state.quotas.read_remaining -= 1
    elif role == "inspector":
        assert isinstance(state, AddGraphState)
        if key == "read":
            state.inspector_quotas.read_remaining -= 1
        elif key == "ask-user":
            state.inspector_quotas.ask_user_remaining -= 1
    elif role == "curator":
        assert isinstance(state, AddGraphState)
        if key == "QA":
            state.curator_quotas.qa_remaining -= 1
        elif key == "confirmation":
            state.curator_quotas.confirmation_remaining -= 1
    return True


def available_actions_for_state(
    role: RoleName,
    tools: Sequence[Mapping[str, Any]],
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
) -> list[str]:
    """Compute Unicode-sorted list of actions available for the next turn per validation-feedback.md.

    Accounts for branch rules (curator ``after_third_card_remark`` retains ``["confirmation","deny"]``
    even when ``confirmation_remaining == 0``) and returns ``[]`` when all orchestrator quotas are 0.
    """
    tool_names = _tool_names_from_schemas(tools)
    avail: list[str] = []

    if role == "curator" and isinstance(state, AddGraphState) and state.curator_branch == "after_third_card_remark":
        for name in tool_names:
            if name in {"confirmation", "deny"}:
                avail.append(name)
        return sorted(set(avail))

    for name in tool_names:
        key, remaining, _ = _quota_info_for_action(role, name, state)
        if key is None or (remaining is not None and remaining > 0):
            avail.append(name)
    return sorted(set(avail))


# ---------------------------------------------------------------------------
# Routing Decision Model & State Helpers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DispatchDecision:
    """Routing and observability result produced by A05 for one logical model turn."""

    kind: DecisionKind
    role: RoleName
    format_valid: bool | None
    fmt_json: bool | None
    fmt_schema: bool | None
    executed: bool
    consecutive_failures: ConsecutiveFailures
    diagnostic: str | None = None
    close_reason: CloseReason | None = None
    action_name: str | None = None
    call_id: str | None = None
    arguments: Mapping[str, Any] | None = None
    available_actions: tuple[str, ...] = ()
    problem: ValidationProblem | None = None
    delegate_target: ResolvedDelegateTarget | None = None
    handle_result: HandleResult | None = None
    result_content: str | None = None
    tool_message: ToolMessage | None = None
    delivered_reply: DeliveredReplyEvent | None = None
    artifact: InspectorArtifact | None = None
    card: CardFields | None = None
    card_revision: int | None = None
    wait_kind: WaitKind | None = None
    wait_target_role: RoleName | None = None
    pending_wait_call: PendingWaitCall | None = None
    escalation_kind: str | None = None
    system_error_step: str | None = None
    system_error_detail: str | None = None
    quota_deducted: bool = False
    inspection: ReplyInspection | NonReplyInspection | None = None
    telemetry_meta: Mapping[str, Any] | None = None
    ssh_attempts: tuple[Mapping[str, Any], ...] = ()
    duration_ns: int | None = None


def _get_session_failures(
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    session_state: WorkGraphState | None,
    fallback_failures: ConsecutiveFailures | None,
) -> ConsecutiveFailures:
    if isinstance(state, (WorkGraphState, AddGraphState)):
        return state.consecutive_failures
    if session_state is not None:
        return session_state.consecutive_failures
    return fallback_failures if fallback_failures is not None else ConsecutiveFailures()


def _set_session_failures(
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    session_state: WorkGraphState | None,
    failures: ConsecutiveFailures,
) -> None:
    if isinstance(state, (WorkGraphState, AddGraphState)):
        state.consecutive_failures = failures
    elif session_state is not None:
        session_state.consecutive_failures = failures


def _set_session_closed(
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    session_state: WorkGraphState | None,
    reason: CloseReason,
) -> None:
    if isinstance(state, (WorkGraphState, AddGraphState)):
        state.closed_reason = reason
    elif session_state is not None:
        session_state.closed_reason = reason


def _record_rejected_on_state(
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    event: RejectedAttemptEvent,
    diagnostic: str,
) -> None:
    if isinstance(state, (WorkGraphState, LocalAgentRunState)):
        state.record_rejected_attempt(event, diagnostic)
    elif isinstance(state, AddGraphState):
        if state.active_role == "inspector":
            state.record_inspector_rejected(event, diagnostic)
        else:
            state.record_curator_rejected(event, diagnostic)


def _clear_diagnostic_on_state(
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
) -> None:
    state.clear_diagnostic()


def _append_executed_event_on_state(
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    event: ExecutedActionEvent | DeliveredReplyEvent,
) -> None:
    if isinstance(state, WorkGraphState):
        state.record_executed_action(event)
    elif isinstance(state, LocalAgentRunState):
        if not isinstance(event, ExecutedActionEvent):
            raise InvalidStateError("LocalAgentRunState accepts only ExecutedActionEvent")
        state.record_executed_action(event)
    elif isinstance(state, AddGraphState):
        if state.active_role == "inspector" and isinstance(event, ExecutedActionEvent):
            state.record_inspector_executed(event)
        else:
            state.clear_diagnostic()


def _normalize_handle_result(
    raw_result: Any,
) -> tuple[Literal["ok", "error"], Mapping[str, Any] | None, Mapping[str, Any] | None, str, HandleResult | None]:
    """Normalize handle executor output into ``(outcome, result_dict, error_dict, wire_str, typed_result)``."""
    if isinstance(raw_result, Observation):
        wire_str = raw_result.wire()
        return "ok", json.loads(wire_str), None, wire_str, raw_result
    if isinstance(raw_result, HandleError):
        wire_str = raw_result.wire()
        return "error", None, json.loads(wire_str), wire_str, raw_result
    if isinstance(raw_result, str):
        parsed = json.loads(raw_result)
        if not isinstance(parsed, dict):
            raise TypeError("Serialized handle result must be a JSON object")
        if "code" in parsed:
            err = HandleError.model_validate(parsed)
            wire_str = err.wire()
            return "error", None, json.loads(wire_str), wire_str, err
        obs = Observation.model_validate(parsed)
        wire_str = obs.wire()
        return "ok", json.loads(wire_str), None, wire_str, obs
    if isinstance(raw_result, Mapping):
        if "code" in raw_result:
            err = HandleError.model_validate(dict(raw_result))
            wire_str = err.wire()
            return "error", None, json.loads(wire_str), wire_str, err
        obs = Observation.model_validate(dict(raw_result))
        wire_str = obs.wire()
        return "ok", json.loads(wire_str), None, wire_str, obs
    raise TypeError(f"Unsupported handle executor result type: {type(raw_result).__name__}")


def _resolve_meta_ids(
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    meta: TurnMetadata | None,
    delegate_target: ResolvedDelegateTarget | None = None,
) -> tuple[str, str, str, str | None, str | None, str | None]:
    session_id = (
        meta.session_id
        if meta is not None and meta.session_id is not None
        else state.thread_id
    )
    turn_id = meta.turn_id if meta is not None else "turn-1"
    model_call_id = meta.model_call_id if meta is not None else "mc-1"
    run_id = (
        meta.run_id
        if meta is not None and meta.run_id is not None
        else (state.run_id if isinstance(state, LocalAgentRunState) else None)
    )
    parent_call_id = (
        meta.parent_call_id
        if meta is not None and meta.parent_call_id is not None
        else (state.parent_call_id if isinstance(state, LocalAgentRunState) else None)
    )
    server_id = (
        meta.server_id
        if meta is not None and meta.server_id is not None
        else (
            delegate_target.server_id
            if delegate_target is not None and delegate_target.server_id is not None
            else (state.server_id if isinstance(state, LocalAgentRunState) else None)
        )
    )
    return session_id, turn_id, model_call_id, run_id, parent_call_id, server_id


def _handle_pre_execution(
    *,
    outcome: TurnOutcome,
    tools: Sequence[Mapping[str, Any]],
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    session_state: WorkGraphState | None,
    consecutive_failures: ConsecutiveFailures | None,
    validators: Mapping[str, type[BaseModel]] | None,
    servers: Sequence[OrchestratorServerProjection] | None,
    server_resolver: ServerResolverSource | None,
    artifact: InspectorArtifact | None,
    at_model_call_ceiling: bool,
    event_sink: DispatchEventSink | None,
    meta: TurnMetadata | None,
    call_id_factory: Callable[[], str] | None = None,
) -> tuple[DispatchDecision | None, ReplyInspection | None]:
    """Run A03 inspection + Priority 1–7 gating.

    Returns ``(terminal_or_retry_decision, None)`` if the action is NOT admitted for execution,
    or ``(None, admitted_inspection)`` if admitted for single execution.
    """
    role = _role_for_state(state)
    failures = _get_session_failures(state, session_state, consecutive_failures)
    inspection = inspect_turn_outcome(
        outcome,
        tools,
        role=role,
        state=state,
        validators=validators,
        servers=servers,
        server_resolver=server_resolver,
        artifact=artifact,
        call_id_factory=call_id_factory,
    )

    # Non-reply outcomes (Failure / NotSent): no format check, no tool.rejected, no history event
    if isinstance(inspection, NonReplyInspection):
        if isinstance(inspection.outcome, NotSent):
            close_reason: CloseReason = (
                "model_limit"
                if inspection.outcome.reason == "model_call_limit"
                else "internal_error"
            )
        else:
            close_reason = "model_limit" if at_model_call_ceiling else "internal_error"
        _set_session_closed(state, session_state, close_reason)
        return (
            DispatchDecision(
                kind="close",
                role=role,
                format_valid=None,
                fmt_json=None,
                fmt_schema=None,
                executed=False,
                consecutive_failures=failures,
                close_reason=close_reason,
                inspection=inspection,
            ),
            None,
        )

    session_id, turn_id, model_call_id, run_id, parent_call_id, server_id = _resolve_meta_ids(
        state, meta, inspection.delegate_target
    )

    # Last allowed model call (100th work / 400th add): record format verdict, execute nothing, close model_limit
    if at_model_call_ceiling:
        if event_sink is not None:
            rej_name = inspection.recognized_name or inspection.raw_name
            call_with_supported_kwargs(
                event_sink.on_tool_rejected,
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                reason="model_limit",
                format_valid=inspection.format_valid,
                fmt_json=inspection.fmt_json,
                fmt_schema=inspection.fmt_schema,
                name=rej_name,
                args=inspection.raw_arguments,
                first_problem=(
                    inspection.problem.to_journal_first_problem()
                    if inspection.problem is not None
                    else None
                ),
                schema=inspection.parameters_schema,
                call_id=inspection.call_id if inspection.count == 1 else None,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                meta=meta,
                tool_class=classify_tool_name(rej_name) if isinstance(rej_name, str) and rej_name else None,
                safe_input=(
                    build_safe_tool_input(rej_name, inspection.raw_arguments)
                    if isinstance(rej_name, str) and rej_name
                    else None
                ),
                parent_context=meta.parent_context if meta is not None else None,
            )
        _set_session_closed(state, session_state, "model_limit")
        return (
            DispatchDecision(
                kind="close",
                role=role,
                format_valid=inspection.format_valid,
                fmt_json=inspection.fmt_json,
                fmt_schema=inspection.fmt_schema,
                executed=False,
                consecutive_failures=failures,
                close_reason="model_limit",
                action_name=inspection.recognized_name,
                call_id=inspection.call_id,
                arguments=inspection.raw_arguments,
                problem=inspection.problem,
                inspection=inspection,
            ),
            None,
        )

    # Priorities 1–6 rejected (invalid turn -> increment H, zero K)
    if inspection.problem is not None:
        quota_deducted = False
        used: int | None = None
        limit: int | None = None
        if inspection.recognized_name is not None:
            quota_deducted = _deduct_quota_if_positive(role, inspection.recognized_name, state)
            _, rem_after, limit = _quota_info_for_action(role, inspection.recognized_name, state)
            if rem_after is not None and limit is not None:
                used = limit - rem_after

        new_failures = failures.record_invalid()
        _set_session_failures(state, session_state, new_failures)

        if event_sink is not None:
            rej_name = inspection.recognized_name or inspection.raw_name
            call_with_supported_kwargs(
                event_sink.on_tool_rejected,
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                reason=inspection.problem.kind,
                format_valid=inspection.format_valid,
                fmt_json=inspection.fmt_json,
                fmt_schema=inspection.fmt_schema,
                name=rej_name,
                args=inspection.raw_arguments,
                first_problem=inspection.problem.to_journal_first_problem(),
                schema=inspection.parameters_schema,
                used=used,
                limit=limit,
                call_id=inspection.call_id if inspection.count == 1 else None,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                meta=meta,
                tool_class=classify_tool_name(rej_name) if isinstance(rej_name, str) and rej_name else None,
                safe_input=(
                    build_safe_tool_input(rej_name, inspection.raw_arguments)
                    if isinstance(rej_name, str) and rej_name
                    else None
                ),
                parent_context=meta.parent_context if meta is not None else None,
            )

        if new_failures.consecutive_invalid >= MAX_CONSECUTIVE_INVALID:
            _set_session_closed(state, session_state, "internal_error")
            return (
                DispatchDecision(
                    kind="close",
                    role=role,
                    format_valid=inspection.format_valid,
                    fmt_json=inspection.fmt_json,
                    fmt_schema=inspection.fmt_schema,
                    executed=False,
                    consecutive_failures=new_failures,
                    close_reason="internal_error",
                    action_name=inspection.recognized_name,
                    call_id=inspection.call_id,
                    arguments=inspection.raw_arguments,
                    problem=inspection.problem,
                    quota_deducted=quota_deducted,
                    inspection=inspection,
                ),
                None,
            )

        avail = available_actions_for_state(role, tools, state)
        template = inspection.template or (
            "known_invalid" if inspection.recognized_name is not None else "no_single_name"
        )
        diagnostic = format_diagnostic(
            template=template,
            available=avail,
            problem=inspection.problem,
            name=inspection.recognized_name,
            parameters_schema=inspection.parameters_schema,
        )
        rejected_event = RejectedAttemptEvent.from_attempt(
            count=inspection.count,
            name=inspection.recognized_name,
            arguments=inspection.raw_arguments,
            thinking=inspection.thinking,
        )
        _record_rejected_on_state(state, rejected_event, diagnostic)
        return (
            DispatchDecision(
                kind="retry",
                role=role,
                format_valid=inspection.format_valid,
                fmt_json=inspection.fmt_json,
                fmt_schema=inspection.fmt_schema,
                executed=False,
                consecutive_failures=new_failures,
                diagnostic=diagnostic,
                action_name=inspection.recognized_name,
                call_id=inspection.call_id,
                arguments=inspection.raw_arguments,
                available_actions=tuple(avail),
                problem=inspection.problem,
                quota_deducted=quota_deducted,
                inspection=inspection,
            ),
            None,
        )

    # Priority 7: schema & state passed (format_valid=True, fmt_json=True, fmt_schema=True)
    assert inspection.recognized_name is not None
    assert inspection.raw_arguments is not None
    assert inspection.call_id is not None
    action_name = inspection.recognized_name
    quota_key, remaining, limit = _quota_info_for_action(role, action_name, state)

    # Special transition 7a: Orchestrator 8th valid ask-user -> question_limit before showing
    if role == "orchestrator" and action_name == "ask-user" and remaining == 0:
        if event_sink is not None:
            call_with_supported_kwargs(
                event_sink.on_tool_rejected,
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                reason="question_limit",
                format_valid=True,
                fmt_json=True,
                fmt_schema=True,
                name=action_name,
                args=inspection.raw_arguments,
                first_problem={"kind": "question_limit", "path": None, "message": "лимит уточнений исчерпан."},
                schema=inspection.parameters_schema,
                used=limit,
                limit=limit,
                call_id=inspection.call_id,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                meta=meta,
                tool_class=classify_tool_name(action_name),
                safe_input=build_safe_tool_input(action_name, inspection.raw_arguments),
                parent_context=meta.parent_context if meta is not None else None,
            )
        _set_session_closed(state, session_state, "question_limit")
        return (
            DispatchDecision(
                kind="close",
                role=role,
                format_valid=True,
                fmt_json=True,
                fmt_schema=True,
                executed=False,
                consecutive_failures=failures,
                close_reason="question_limit",
                action_name=action_name,
                call_id=inspection.call_id,
                arguments=inspection.raw_arguments,
                inspection=inspection,
            ),
            None,
        )

    # Special transition 7b: Curator valid confirmation in after_third_card_remark -> last_card before 4th show
    if (
        role == "curator"
        and action_name == "confirmation"
        and isinstance(state, AddGraphState)
        and state.curator_branch == "after_third_card_remark"
    ):
        if event_sink is not None:
            call_with_supported_kwargs(
                event_sink.on_tool_rejected,
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                reason="last_card",
                format_valid=True,
                fmt_json=True,
                fmt_schema=True,
                name=action_name,
                args=inspection.raw_arguments,
                first_problem={"kind": "last_card", "path": None, "message": "третья карточка была последней."},
                schema=inspection.parameters_schema,
                used=limit,
                limit=limit,
                call_id=inspection.call_id,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                meta=meta,
                tool_class=classify_tool_name(action_name),
                safe_input=build_safe_tool_input(action_name, inspection.raw_arguments),
                parent_context=meta.parent_context if meta is not None else None,
            )
        _set_session_closed(state, session_state, "last_card")
        return (
            DispatchDecision(
                kind="close",
                role=role,
                format_valid=True,
                fmt_json=True,
                fmt_schema=True,
                executed=False,
                consecutive_failures=failures,
                close_reason="last_card",
                action_name=action_name,
                call_id=inspection.call_id,
                arguments=inspection.raw_arguments,
                inspection=inspection,
            ),
            None,
        )

    # Normal quota exhaustion (7c)
    if quota_key is not None and remaining == 0:
        new_failures = failures.record_quota_refusal()
        _set_session_failures(state, session_state, new_failures)
        quota_prob = problem_quota_exceeded()

        if event_sink is not None:
            call_with_supported_kwargs(
                event_sink.on_tool_rejected,
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                reason="quota_exceeded",
                format_valid=True,
                fmt_json=True,
                fmt_schema=True,
                name=action_name,
                args=inspection.raw_arguments,
                first_problem=quota_prob.to_journal_first_problem(),
                schema=inspection.parameters_schema,
                used=limit,
                limit=limit,
                call_id=inspection.call_id,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                meta=meta,
                tool_class=classify_tool_name(action_name),
                safe_input=build_safe_tool_input(action_name, inspection.raw_arguments),
                parent_context=meta.parent_context if meta is not None else None,
            )

        if new_failures.consecutive_quota_refusal >= MAX_CONSECUTIVE_QUOTA_REFUSALS:
            _set_session_closed(state, session_state, "tool_limit")
            return (
                DispatchDecision(
                    kind="close",
                    role=role,
                    format_valid=True,
                    fmt_json=True,
                    fmt_schema=True,
                    executed=False,
                    consecutive_failures=new_failures,
                    close_reason="tool_limit",
                    action_name=action_name,
                    call_id=inspection.call_id,
                    arguments=inspection.raw_arguments,
                    problem=quota_prob,
                    inspection=inspection,
                ),
                None,
            )

        avail = available_actions_for_state(role, tools, state)
        diagnostic = format_diagnostic(
            template="quota_exceeded",
            available=avail,
            name=action_name,
        )
        rejected_event = RejectedAttemptEvent.from_attempt(
            count=1,
            name=action_name,
            arguments=inspection.raw_arguments,
            thinking=inspection.thinking,
        )
        _record_rejected_on_state(state, rejected_event, diagnostic)
        return (
            DispatchDecision(
                kind="retry",
                role=role,
                format_valid=True,
                fmt_json=True,
                fmt_schema=True,
                executed=False,
                consecutive_failures=new_failures,
                diagnostic=diagnostic,
                action_name=action_name,
                call_id=inspection.call_id,
                arguments=inspection.raw_arguments,
                available_actions=tuple(avail),
                problem=quota_prob,
                inspection=inspection,
            ),
            None,
        )

    # Admitted!
    return None, inspection


def _finalize_admitted_execution(
    *,
    role: RoleName,
    inspection: ReplyInspection,
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    session_state: WorkGraphState | None,
    quota_deducted: bool,
    raw_exec_result: Any,
    executor_invoked: bool,
    event_sink: DispatchEventSink | None,
    meta: TurnMetadata | None,
    started_mono_ns: int | None = None,
    turn_sink: RoleTurnEventSink | None = None,
) -> DispatchDecision:
    assert inspection.recognized_name is not None
    assert inspection.raw_arguments is not None
    assert inspection.call_id is not None

    action_name = inspection.recognized_name
    raw_args = inspection.raw_arguments
    call_id = inspection.call_id
    is_handle = "." in action_name
    tool_class = classify_tool_name(action_name)
    duration_ns = (
        max(0, time.monotonic_ns() - started_mono_ns)
        if started_mono_ns is not None
        else None
    )
    session_id, turn_id, model_call_id, run_id, parent_call_id, server_id = _resolve_meta_ids(
        state, meta, inspection.delegate_target
    )
    parent_context = meta.parent_context if meta is not None else None

    reset_failures = ConsecutiveFailures(0, 0)
    _set_session_failures(state, session_state, reset_failures)
    _clear_diagnostic_on_state(state)

    # 1. Working or inspection handle execution
    if is_handle:
        effective_meta = meta
        unwrapped_result = raw_exec_result
        telemetry_meta: dict[str, Any] | None = None
        ssh_attempts: list[Mapping[str, Any]] = []
        if isinstance(raw_exec_result, HandleExecutionOutput):
            unwrapped_result = raw_exec_result.result
            if raw_exec_result.telemetry_meta is not None:
                telemetry_meta = deepcopy(dict(raw_exec_result.telemetry_meta))
            if raw_exec_result.ssh_attempts:
                ssh_attempts = list(raw_exec_result.ssh_attempts)
            if raw_exec_result.is_fixture is not None or raw_exec_result.fixture_ref is not None:
                base_meta = meta if meta is not None else TurnMetadata(
                    session_id=session_id,
                    turn_id=turn_id,
                    model_call_id=model_call_id,
                    run_id=run_id,
                    parent_call_id=parent_call_id,
                    server_id=server_id,
                )
                effective_meta = replace(
                    base_meta,
                    is_fixture=(
                        raw_exec_result.is_fixture
                        if raw_exec_result.is_fixture is not None
                        else base_meta.is_fixture
                    ),
                    fixture_ref=(
                        raw_exec_result.fixture_ref
                        if raw_exec_result.is_fixture is not False
                        else None
                    ),
                )
        if telemetry_meta is None:
            telemetry_meta = extract_telemetry_meta_dict(unwrapped_result)
        if not ssh_attempts and telemetry_meta is not None:
            raw_meta_attempts = telemetry_meta.get("ssh_attempts")
            if isinstance(raw_meta_attempts, Sequence) and not isinstance(raw_meta_attempts, (str, bytes)):
                ssh_attempts = [item for item in raw_meta_attempts if isinstance(item, Mapping)]

        eff_turn_sink = turn_sink
        fallback_clock = (
            event_sink.clock_fn if isinstance(event_sink, JournalStoreDispatchSink) else None
        )
        if eff_turn_sink is None and isinstance(event_sink, JournalStoreDispatchSink):
            eff_turn_sink = JournalStoreRoleTurnEventSink(event_sink.store, clock_fn=fallback_clock)
        normalized_ssh_attempts = (
            emit_ssh_attempts_to_sink(
                eff_turn_sink,
                ssh_attempts,
                scope_kind="session",
                scope_id=session_id,
                run_id=run_id,
                call_id=call_id,
                turn_id=turn_id,
                ts=_resolve_ts(
                    effective_meta.ts if effective_meta is not None else None,
                    clock_fn=fallback_clock,
                ),
                parent_context=parent_context,
            )
            if ssh_attempts
            else []
        )

        outcome, result_dict, error_dict, wire_str, typed_res = _normalize_handle_result(
            unwrapped_result
        )
        safe_output = build_safe_tool_output(
            action_name,
            outcome,
            result=result_dict,
            error=error_dict,
            telemetry_meta=telemetry_meta,
        )
        if event_sink is not None:
            call_with_supported_kwargs(
                event_sink.on_tool_finished,
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                call_id=call_id,
                name=action_name,
                args=raw_args,
                outcome=outcome,
                result=result_dict,
                error=error_dict,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                meta=effective_meta,
                tool_class=tool_class,
                duration_ns=duration_ns,
                wire_str=wire_str,
                telemetry_meta=telemetry_meta,
                safe_output=safe_output,
                parent_context=parent_context,
            )
        exec_event = ExecutedActionEvent(
            call_id=call_id,
            name=action_name,
            arguments=raw_args,
            result_content=wire_str,
            thinking=inspection.thinking,
            raw_ollama_tool_calls=inspection.raw_ollama_tool_calls,
            local_tool_call_ids=inspection.local_tool_call_id_map,
        )
        _append_executed_event_on_state(state, exec_event)
        tool_msg = ToolMessage(content=wire_str, name=action_name, tool_call_id=call_id)
        return DispatchDecision(
            kind="continue",
            role=role,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            consecutive_failures=reset_failures,
            action_name=action_name,
            call_id=call_id,
            arguments=raw_args,
            handle_result=typed_res,
            result_content=wire_str,
            tool_message=tool_msg,
            quota_deducted=quota_deducted,
            inspection=inspection,
            telemetry_meta=telemetry_meta,
            ssh_attempts=tuple(normalized_ssh_attempts),
            duration_ns=duration_ns,
        )

    # 2. Orchestrator delegate
    if role == "orchestrator" and action_name == "delegate":
        target = inspection.delegate_target
        if not executor_invoked:
            return DispatchDecision(
                kind="delegate",
                role=role,
                format_valid=True,
                fmt_json=True,
                fmt_schema=True,
                executed=True,
                consecutive_failures=reset_failures,
                action_name=action_name,
                call_id=call_id,
                arguments=raw_args,
                delegate_target=target,
                quota_deducted=quota_deducted,
                inspection=inspection,
                duration_ns=duration_ns,
            )

        if isinstance(raw_exec_result, HandleError):
            wire_str = raw_exec_result.wire()
            error_dict = json.loads(wire_str)
            safe_output = build_safe_tool_output(action_name, "error", error=error_dict)
            if event_sink is not None:
                call_with_supported_kwargs(
                    event_sink.on_tool_finished,
                    session_id=session_id,
                    role=role,
                    turn_id=turn_id,
                    model_call_id=model_call_id,
                    call_id=call_id,
                    name=action_name,
                    args=raw_args,
                    outcome="error",
                    error=error_dict,
                    run_id=run_id,
                    parent_call_id=parent_call_id,
                    server_id=server_id,
                    meta=meta,
                    tool_class=tool_class,
                    duration_ns=duration_ns,
                    wire_str=wire_str,
                    safe_output=safe_output,
                    parent_context=parent_context,
                )
            exec_event = ExecutedActionEvent(
                call_id=call_id,
                name=action_name,
                arguments=raw_args,
                result_content=wire_str,
                thinking=inspection.thinking,
                raw_ollama_tool_calls=inspection.raw_ollama_tool_calls,
                local_tool_call_ids=inspection.local_tool_call_id_map,
            )
            _append_executed_event_on_state(state, exec_event)
            return DispatchDecision(
                kind="continue",
                role=role,
                format_valid=True,
                fmt_json=True,
                fmt_schema=True,
                executed=True,
                consecutive_failures=reset_failures,
                action_name=action_name,
                call_id=call_id,
                arguments=raw_args,
                delegate_target=target,
                handle_result=raw_exec_result,
                result_content=wire_str,
                tool_message=ToolMessage(content=wire_str, name=action_name, tool_call_id=call_id),
                quota_deducted=quota_deducted,
                inspection=inspection,
                duration_ns=duration_ns,
            )

        if isinstance(raw_exec_result, str):
            res_str = raw_exec_result
            res_obj: dict[str, Any] = {
                "text": res_str,
                "server_id": target.server_id if target is not None else None,
            }
        elif isinstance(raw_exec_result, Mapping):
            res_obj = dict(raw_exec_result)
            res_str = dumps_model_json(res_obj)
        else:
            res_str = str(raw_exec_result)
            res_obj = {"text": res_str}

        safe_output = build_safe_tool_output(action_name, "ok", result=res_obj)
        if event_sink is not None:
            call_with_supported_kwargs(
                event_sink.on_tool_finished,
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                call_id=call_id,
                name=action_name,
                args=raw_args,
                outcome="ok",
                result=res_obj,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                meta=meta,
                tool_class=tool_class,
                duration_ns=duration_ns,
                wire_str=res_str,
                safe_output=safe_output,
                parent_context=parent_context,
            )
        exec_event = ExecutedActionEvent(
            call_id=call_id,
            name=action_name,
            arguments=raw_args,
            result_content=res_str,
            thinking=inspection.thinking,
            raw_ollama_tool_calls=inspection.raw_ollama_tool_calls,
            local_tool_call_ids=inspection.local_tool_call_id_map,
        )
        _append_executed_event_on_state(state, exec_event)
        return DispatchDecision(
            kind="continue",
            role=role,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            consecutive_failures=reset_failures,
            action_name=action_name,
            call_id=call_id,
            arguments=raw_args,
            delegate_target=target,
            result_content=res_str,
            tool_message=ToolMessage(content=res_str, name=action_name, tool_call_id=call_id),
            quota_deducted=quota_deducted,
            inspection=inspection,
            duration_ns=duration_ns,
        )

    # 3. Orchestrator answer-user / reject (track delivered replies separately from attempts!)
    if role == "orchestrator" and action_name in {"answer-user", "reject"}:
        assert isinstance(state, WorkGraphState)
        reply_action: Literal["answer-user", "reject"] = (
            "answer-user" if action_name == "answer-user" else "reject"
        )
        text = str(raw_args["text"])
        state.quotas.delivered_final_replies += 1
        delivered = DeliveredReplyEvent(
            action_name=reply_action,
            text=text,
            thinking=inspection.thinking,
        )
        _append_executed_event_on_state(state, delivered)
        res_payload_reply = {
            "text": text,
            "delivered_count": state.quotas.delivered_final_replies,
        }
        if event_sink is not None:
            call_with_supported_kwargs(
                event_sink.on_tool_finished,
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                call_id=call_id,
                name=action_name,
                args=raw_args,
                outcome="ok",
                result=res_payload_reply,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                meta=meta,
                tool_class=tool_class,
                duration_ns=duration_ns,
                safe_output=build_safe_tool_output(action_name, "ok", result=res_payload_reply),
                parent_context=parent_context,
            )
        if state.quotas.delivered_final_replies >= MAX_DELIVERED_FINAL_REPLIES:
            _set_session_closed(state, session_state, "answer_limit")
            return DispatchDecision(
                kind="close",
                role=role,
                format_valid=True,
                fmt_json=True,
                fmt_schema=True,
                executed=True,
                consecutive_failures=reset_failures,
                close_reason="answer_limit",
                action_name=action_name,
                call_id=call_id,
                arguments=raw_args,
                delivered_reply=delivered,
                result_content=text,
                quota_deducted=quota_deducted,
                inspection=inspection,
                duration_ns=duration_ns,
            )
        return DispatchDecision(
            kind="wait",
            role=role,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            consecutive_failures=reset_failures,
            action_name=action_name,
            call_id=call_id,
            arguments=raw_args,
            delivered_reply=delivered,
            result_content=text,
            wait_kind="prompt",
            wait_target_role="orchestrator",
            quota_deducted=quota_deducted,
            inspection=inspection,
            duration_ns=duration_ns,
        )

    # 4. Question waits: orchestrator ask-user, inspector ask-user, curator QA
    if (role in {"orchestrator", "inspector"} and action_name == "ask-user") or (
        role == "curator" and action_name == "QA"
    ):
        question_action: Literal["ask-user", "QA"] = "QA" if action_name == "QA" else "ask-user"
        question_text = str(raw_args["question"])
        res_payload_q = {"question": question_text}
        if event_sink is not None:
            call_with_supported_kwargs(
                event_sink.on_tool_finished,
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                call_id=call_id,
                name=action_name,
                args=raw_args,
                outcome="ok",
                result=res_payload_q,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                meta=meta,
                tool_class=tool_class,
                duration_ns=duration_ns,
                safe_output=build_safe_tool_output(action_name, "ok", result=res_payload_q),
                parent_context=parent_context,
            )
        pending = PendingWaitCall(
            call_id=call_id,
            action_name=question_action,
            arguments=deepcopy(raw_args),
            wait_kind="question",
            wait_target_role=role,
            thinking=inspection.thinking,
            raw_ollama_tool_calls=inspection.raw_ollama_tool_calls,
            local_tool_call_ids=inspection.local_tool_call_id_map,
        )
        return DispatchDecision(
            kind="wait",
            role=role,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            consecutive_failures=reset_failures,
            action_name=action_name,
            call_id=call_id,
            arguments=raw_args,
            result_content=question_text,
            wait_kind="question",
            wait_target_role=role,
            pending_wait_call=pending,
            quota_deducted=quota_deducted,
            inspection=inspection,
            duration_ns=duration_ns,
        )

    # 5. Local agent terminal actions: answer / escalate
    if role == "local_agent" and action_name in {"answer", "escalate"}:
        text = str(raw_args["text"])
        esc_kind = str(raw_args["kind"]) if action_name == "escalate" else None
        res_payload: dict[str, Any] = {"text": text}
        if esc_kind is not None:
            res_payload["kind"] = esc_kind
        if event_sink is not None:
            call_with_supported_kwargs(
                event_sink.on_tool_finished,
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                call_id=call_id,
                name=action_name,
                args=raw_args,
                outcome="ok",
                result=res_payload,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                meta=meta,
                tool_class=tool_class,
                duration_ns=duration_ns,
                safe_output=build_safe_tool_output(action_name, "ok", result=res_payload),
                parent_context=parent_context,
            )
        return DispatchDecision(
            kind="finish_run",
            role=role,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            consecutive_failures=reset_failures,
            action_name=action_name,
            call_id=call_id,
            arguments=raw_args,
            result_content=text,
            escalation_kind=esc_kind,
            quota_deducted=quota_deducted,
            inspection=inspection,
            duration_ns=duration_ns,
        )

    # 6. Inspector terminal submit -> immutable artifact handoff to curator
    if role == "inspector" and action_name == "submit":
        assert isinstance(state, AddGraphState)
        artifact = InspectorArtifact(
            full_desc=str(raw_args["full-desc"]),
            tags=tuple(raw_args["tags"]),
            tags_full_desc=dict(raw_args["tags-full-desc"]),
            submit_call_id=call_id,
        )
        state.handoff_to_curator(artifact)
        res_payload_submit = {"artifact": artifact.to_wire_dict()}
        if event_sink is not None:
            call_with_supported_kwargs(
                event_sink.on_tool_finished,
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                call_id=call_id,
                name=action_name,
                args=raw_args,
                outcome="ok",
                result=res_payload_submit,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                meta=meta,
                tool_class=tool_class,
                duration_ns=duration_ns,
                safe_output=build_safe_tool_output(action_name, "ok", result=res_payload_submit),
                parent_context=parent_context,
            )
        return DispatchDecision(
            kind="handoff",
            role=role,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            consecutive_failures=reset_failures,
            action_name=action_name,
            call_id=call_id,
            arguments=raw_args,
            artifact=artifact,
            quota_deducted=quota_deducted,
            inspection=inspection,
            duration_ns=duration_ns,
        )

    # 7. Curator confirmation -> validate CardFields, increment shown_cards, open card wait
    if role == "curator" and action_name == "confirmation":
        assert isinstance(state, AddGraphState)
        card = state.set_current_card(raw_args)
        state.curator_quotas.shown_cards += 1
        revision = state.curator_quotas.shown_cards
        res_payload_card = {"revision": revision, "card": card.to_public_dict()}
        if event_sink is not None:
            call_with_supported_kwargs(
                event_sink.on_tool_finished,
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                call_id=call_id,
                name=action_name,
                args=raw_args,
                outcome="ok",
                result=res_payload_card,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                meta=meta,
                tool_class=tool_class,
                duration_ns=duration_ns,
                safe_output=build_safe_tool_output(action_name, "ok", result=res_payload_card),
                parent_context=parent_context,
            )
        pending = PendingWaitCall(
            call_id=call_id,
            action_name="confirmation",
            arguments=deepcopy(raw_args),
            wait_kind="card",
            wait_target_role="curator",
            thinking=inspection.thinking,
            raw_ollama_tool_calls=inspection.raw_ollama_tool_calls,
            local_tool_call_ids=inspection.local_tool_call_id_map,
            card=card,
            card_revision=revision,
        )
        return DispatchDecision(
            kind="wait",
            role=role,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            consecutive_failures=reset_failures,
            action_name=action_name,
            call_id=call_id,
            arguments=raw_args,
            card=card,
            card_revision=revision,
            wait_kind="card",
            wait_target_role="curator",
            pending_wait_call=pending,
            quota_deducted=quota_deducted,
            inspection=inspection,
            duration_ns=duration_ns,
        )

    # 8. Curator deny -> close session with deny
    if role == "curator" and action_name == "deny":
        assert isinstance(state, AddGraphState)
        reason_text = str(raw_args["reason"])
        _set_session_closed(state, session_state, "deny")
        res_payload_deny = {"reason": reason_text}
        if event_sink is not None:
            call_with_supported_kwargs(
                event_sink.on_tool_finished,
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                call_id=call_id,
                name=action_name,
                args=raw_args,
                outcome="ok",
                result=res_payload_deny,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                meta=meta,
                tool_class=tool_class,
                duration_ns=duration_ns,
                safe_output=build_safe_tool_output(action_name, "ok", result=res_payload_deny),
                parent_context=parent_context,
            )
        return DispatchDecision(
            kind="close",
            role=role,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            consecutive_failures=reset_failures,
            close_reason="deny",
            action_name=action_name,
            call_id=call_id,
            arguments=raw_args,
            result_content=reason_text,
            quota_deducted=quota_deducted,
            inspection=inspection,
            duration_ns=duration_ns,
        )

    raise InvalidStateError(f"Unhandled admitted action {action_name!r} for role {role!r}")


def _build_execution_request(
    role: RoleName,
    inspection: ReplyInspection,
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    *,
    meta: TurnMetadata | None = None,
) -> ActionExecutionRequest:
    assert inspection.recognized_name is not None
    assert inspection.raw_arguments is not None
    assert inspection.call_id is not None
    action_name = inspection.recognized_name
    is_handle = "." in action_name
    artifact: InspectorArtifact | None = None
    card: CardFields | None = None
    card_revision: int | None = None
    if role == "inspector" and action_name == "submit":
        artifact = InspectorArtifact(
            full_desc=str(inspection.raw_arguments["full-desc"]),
            tags=tuple(inspection.raw_arguments["tags"]),
            tags_full_desc=dict(inspection.raw_arguments["tags-full-desc"]),
            submit_call_id=inspection.call_id,
        )
    elif role == "curator" and action_name == "confirmation" and isinstance(state, AddGraphState) and state.artifact is not None:
        card = CardFields.from_confirmation_and_artifact(inspection.raw_arguments, state.artifact)
        card_revision = state.curator_quotas.shown_cards + 1

    session_id, turn_id, model_call_id, run_id, parent_call_id, server_id = _resolve_meta_ids(
        state, meta, inspection.delegate_target
    )

    return ActionExecutionRequest(
        role=role,
        name=action_name,
        call_id=inspection.call_id,
        arguments=deepcopy(inspection.raw_arguments),
        parsed_model=inspection.parsed_model,
        delegate_target=inspection.delegate_target,
        artifact=artifact,
        card=card,
        card_revision=card_revision,
        is_handle=is_handle,
        thinking=inspection.thinking,
        scope_kind="session",
        session_id=session_id,
        run_id=run_id,
        parent_call_id=parent_call_id,
        turn_id=turn_id,
        model_call_id=model_call_id,
        server_id=server_id,
    )


def _handle_execution_exception(
    exc: Exception,
    *,
    role: RoleName,
    inspection: ReplyInspection,
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    session_state: WorkGraphState | None,
    failures: ConsecutiveFailures,
    quota_deducted: bool,
    event_sink: DispatchEventSink | None,
    meta: TurnMetadata | None,
) -> DispatchDecision:
    assert inspection.recognized_name is not None
    assert inspection.call_id is not None
    step = f"execute:{inspection.recognized_name}"
    safe_detail = str(redact_secrets(f"{type(exc).__name__}: {exc}"))
    session_id, turn_id, model_call_id, run_id, _, _ = _resolve_meta_ids(
        state, meta, inspection.delegate_target
    )
    if event_sink is not None:
        event_sink.on_system_error(
            session_id=session_id,
            role=role,
            turn_id=turn_id,
            model_call_id=model_call_id,
            step=step,
            detail=safe_detail,
            exception_type=type(exc).__name__,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            call_id=inspection.call_id,
            run_id=run_id,
            meta=meta,
        )
    _set_session_closed(state, session_state, "internal_error")
    return DispatchDecision(
        kind="close",
        role=role,
        format_valid=True,
        fmt_json=True,
        fmt_schema=True,
        executed=False,
        consecutive_failures=failures,
        close_reason="internal_error",
        action_name=inspection.recognized_name,
        call_id=inspection.call_id,
        arguments=inspection.raw_arguments,
        system_error_step=step,
        system_error_detail=safe_detail,
        quota_deducted=quota_deducted,
        inspection=inspection,
    )


@dataclass(frozen=True)
class _PreparedAdmittedExecution:
    """Prepared state for an admitted turn ready for sync or async action execution."""

    role: RoleName
    failures: ConsecutiveFailures
    inspection: ReplyInspection
    should_invoke_executor: bool
    quota_deducted: bool
    started_mono_ns: int


def _prepare_admitted_execution(
    outcome: TurnOutcome,
    *,
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    tools: Sequence[Mapping[str, Any]],
    has_executor: bool,
    session_state: WorkGraphState | None = None,
    consecutive_failures: ConsecutiveFailures | None = None,
    validators: Mapping[str, type[BaseModel]] | None = None,
    servers: Sequence[OrchestratorServerProjection] | None = None,
    server_resolver: ServerResolverSource | None = None,
    artifact: InspectorArtifact | None = None,
    at_model_call_ceiling: bool = False,
    invoke_executor_for_role_actions: bool = False,
    event_sink: DispatchEventSink | None = None,
    meta: TurnMetadata | None = None,
    call_id_factory: Callable[[], str] | None = None,
) -> tuple[DispatchDecision | None, _PreparedAdmittedExecution | None]:
    """Run shared A03+A04+A05 pre-execution checks, quota deduction, and `tool.started` emission."""
    role = _role_for_state(state)
    failures = _get_session_failures(state, session_state, consecutive_failures)

    early_decision, inspection = _handle_pre_execution(
        outcome=outcome,
        tools=tools,
        state=state,
        session_state=session_state,
        consecutive_failures=consecutive_failures,
        validators=validators,
        servers=servers,
        server_resolver=server_resolver,
        artifact=artifact,
        at_model_call_ceiling=at_model_call_ceiling,
        event_sink=event_sink,
        meta=meta,
        call_id_factory=call_id_factory,
    )
    if early_decision is not None:
        return early_decision, None
    assert inspection is not None
    assert inspection.recognized_name is not None
    assert inspection.raw_arguments is not None
    assert inspection.call_id is not None

    action_name = inspection.recognized_name
    is_handle = "." in action_name
    should_invoke_executor = (
        is_handle
        or (role == "orchestrator" and action_name == "delegate" and has_executor)
        or (invoke_executor_for_role_actions and has_executor)
    )
    if is_handle and not has_executor:
        raise InvalidStateError(f"Executing handle {action_name!r} requires an executor callable")

    quota_deducted = _deduct_quota_if_positive(role, action_name, state)
    session_id, turn_id, model_call_id, run_id, parent_call_id, server_id = _resolve_meta_ids(
        state, meta, inspection.delegate_target
    )

    started_mono_ns = time.monotonic_ns()
    if event_sink is not None:
        call_with_supported_kwargs(
            event_sink.on_tool_started,
            session_id=session_id,
            role=role,
            turn_id=turn_id,
            model_call_id=model_call_id,
            call_id=inspection.call_id,
            name=action_name,
            args=inspection.raw_arguments,
            run_id=run_id,
            parent_call_id=parent_call_id,
            server_id=server_id,
            meta=meta,
            tool_class=classify_tool_name(action_name),
            safe_input=build_safe_tool_input(action_name, inspection.raw_arguments),
            parent_context=meta.parent_context if meta is not None else None,
        )

    return None, _PreparedAdmittedExecution(
        role=role,
        failures=failures,
        inspection=inspection,
        should_invoke_executor=should_invoke_executor,
        quota_deducted=quota_deducted,
        started_mono_ns=started_mono_ns,
    )


def dispatch_turn(
    outcome: TurnOutcome,
    *,
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    tools: Sequence[Mapping[str, Any]],
    executor: ActionExecutor | None = None,
    session_state: WorkGraphState | None = None,
    consecutive_failures: ConsecutiveFailures | None = None,
    validators: Mapping[str, type[BaseModel]] | None = None,
    servers: Sequence[OrchestratorServerProjection] | None = None,
    server_resolver: ServerResolverSource | None = None,
    artifact: InspectorArtifact | None = None,
    at_model_call_ceiling: bool = False,
    invoke_executor_for_role_actions: bool = False,
    event_sink: DispatchEventSink | None = None,
    meta: TurnMetadata | None = None,
    turn_sink: RoleTurnEventSink | None = None,
    call_id_factory: Callable[[], str] | None = None,
) -> DispatchDecision:
    """Synchronous unified A03+A04+A05 dispatcher for all four roles."""
    early_decision, prepared = _prepare_admitted_execution(
        outcome,
        state=state,
        tools=tools,
        has_executor=executor is not None,
        session_state=session_state,
        consecutive_failures=consecutive_failures,
        validators=validators,
        servers=servers,
        server_resolver=server_resolver,
        artifact=artifact,
        at_model_call_ceiling=at_model_call_ceiling,
        invoke_executor_for_role_actions=invoke_executor_for_role_actions,
        event_sink=event_sink,
        meta=meta,
        call_id_factory=call_id_factory,
    )
    if early_decision is not None:
        return early_decision
    assert prepared is not None

    raw_exec_result: Any = None
    try:
        if prepared.should_invoke_executor:
            assert executor is not None
            req = _build_execution_request(prepared.role, prepared.inspection, state, meta=meta)
            raw_exec_result = executor(req)
        return _finalize_admitted_execution(
            role=prepared.role,
            inspection=prepared.inspection,
            state=state,
            session_state=session_state,
            quota_deducted=prepared.quota_deducted,
            raw_exec_result=raw_exec_result,
            executor_invoked=prepared.should_invoke_executor,
            event_sink=event_sink,
            meta=meta,
            started_mono_ns=prepared.started_mono_ns,
            turn_sink=turn_sink,
        )
    except JournalStorageError:
        raise
    except Exception as exc:
        if is_replay_propagating_exception(exc):
            raise
        return _handle_execution_exception(
            exc,
            role=prepared.role,
            inspection=prepared.inspection,
            state=state,
            session_state=session_state,
            failures=prepared.failures,
            quota_deducted=prepared.quota_deducted,
            event_sink=event_sink,
            meta=meta,
        )


async def adispatch_turn(
    outcome: TurnOutcome,
    *,
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    tools: Sequence[Mapping[str, Any]],
    executor: AsyncActionExecutor | None = None,
    session_state: WorkGraphState | None = None,
    consecutive_failures: ConsecutiveFailures | None = None,
    validators: Mapping[str, type[BaseModel]] | None = None,
    servers: Sequence[OrchestratorServerProjection] | None = None,
    server_resolver: ServerResolverSource | None = None,
    artifact: InspectorArtifact | None = None,
    at_model_call_ceiling: bool = False,
    invoke_executor_for_role_actions: bool = False,
    event_sink: DispatchEventSink | None = None,
    meta: TurnMetadata | None = None,
    turn_sink: RoleTurnEventSink | None = None,
    call_id_factory: Callable[[], str] | None = None,
) -> DispatchDecision:
    """Asynchronous unified A03+A04+A05 dispatcher (supports sync or async executors; propagates CancelledError)."""
    early_decision, prepared = _prepare_admitted_execution(
        outcome,
        state=state,
        tools=tools,
        has_executor=executor is not None,
        session_state=session_state,
        consecutive_failures=consecutive_failures,
        validators=validators,
        servers=servers,
        server_resolver=server_resolver,
        artifact=artifact,
        at_model_call_ceiling=at_model_call_ceiling,
        invoke_executor_for_role_actions=invoke_executor_for_role_actions,
        event_sink=event_sink,
        meta=meta,
        call_id_factory=call_id_factory,
    )
    if early_decision is not None:
        return early_decision
    assert prepared is not None

    raw_exec_result: Any = None
    try:
        if prepared.should_invoke_executor:
            assert executor is not None
            req = _build_execution_request(prepared.role, prepared.inspection, state, meta=meta)
            maybe_result = executor(req)
            raw_exec_result = (
                await maybe_result if inspect.isawaitable(maybe_result) else maybe_result
            )
        return _finalize_admitted_execution(
            role=prepared.role,
            inspection=prepared.inspection,
            state=state,
            session_state=session_state,
            quota_deducted=prepared.quota_deducted,
            raw_exec_result=raw_exec_result,
            executor_invoked=prepared.should_invoke_executor,
            event_sink=event_sink,
            meta=meta,
            started_mono_ns=prepared.started_mono_ns,
            turn_sink=turn_sink,
        )
    except JournalStorageError:
        raise
    except Exception as exc:
        if is_replay_propagating_exception(exc):
            raise
        return _handle_execution_exception(
            exc,
            role=prepared.role,
            inspection=prepared.inspection,
            state=state,
            session_state=session_state,
            failures=prepared.failures,
            quota_deducted=prepared.quota_deducted,
            event_sink=event_sink,
            meta=meta,
        )


# ---------------------------------------------------------------------------
# Resume Helpers (Zero Secondary Quota Deduction)
# ---------------------------------------------------------------------------


def apply_wait_resolution(
    state: WorkGraphState | AddGraphState,
    pending: PendingWaitCall,
    *,
    text: str,
    received_at: datetime | str,
) -> WaitResolutionEvent:
    """Resume an open question or card wait with engineer ``reply``/``remark`` without re-deducting quota.

    When a ``remark`` arrives on the 3rd shown curator card (``shown_cards >= 3``), transitions
    curator into ``after_third_card_remark`` so subsequent valid ``confirmation`` triggers ``last_card``.
    """
    input_kind: Literal["reply", "remark"] = (
        "remark" if pending.action_name == "confirmation" else "reply"
    )
    event = WaitResolutionEvent(
        call_id=pending.call_id,
        action_name=pending.action_name,
        action_arguments=pending.arguments,
        input_kind=input_kind,
        text=text,
        received_at=received_at if isinstance(received_at, str) else received_at.isoformat(),
        thinking=pending.thinking,
        raw_ollama_tool_calls=pending.raw_ollama_tool_calls,
        local_tool_call_ids=pending.local_tool_call_ids,
    )
    state.wait = None
    if isinstance(state, WorkGraphState):
        if pending.wait_target_role != "orchestrator":
            raise InvalidStateError(
                f"Cannot apply wait resolution for {pending.wait_target_role!r} to WorkGraphState"
            )
        state.record_executed_action(event)
    elif isinstance(state, AddGraphState):
        if pending.wait_target_role == "inspector":
            state.record_inspector_executed(event)
        elif pending.wait_target_role == "curator":
            state.record_curator_resolution(event)
            if input_kind == "remark" and state.curator_quotas.shown_cards >= MAX_SHOWN_CARDS:
                state.enter_after_third_card_remark()
        else:
            raise InvalidStateError(
                f"Cannot apply wait resolution for {pending.wait_target_role!r} to AddGraphState"
            )
    else:
        raise InvalidStateError(f"Unsupported state type for wait resolution: {type(state).__name__}")
    return event


def apply_delegate_result(
    state: WorkGraphState,
    decision: DispatchDecision,
    *,
    result_content: str,
    event_sink: DispatchEventSink | None = None,
    meta: TurnMetadata | None = None,
    error: HandleError | None = None,
    result_payload: Mapping[str, Any] | None = None,
    duration_ns: int | None = None,
) -> ExecutedActionEvent:
    """Attach a completed subgraph or SSH preflight result to a deferred ``delegate`` without re-deducting quota."""
    if decision.kind != "delegate" or decision.action_name != "delegate" or decision.call_id is None:
        raise InvalidStateError("apply_delegate_result requires a DispatchDecision with kind='delegate'")
    raw_args = dict(decision.arguments) if decision.arguments is not None else {}
    inspection = decision.inspection if isinstance(decision.inspection, ReplyInspection) else None
    final_content = error.wire() if error is not None else result_content
    parent_context = meta.parent_context if meta is not None else None

    if event_sink is not None:
        session_id, turn_id, model_call_id, run_id, parent_call_id, server_id = _resolve_meta_ids(
            state, meta, decision.delegate_target
        )
        if error is not None:
            error_dict = json.loads(error.wire())
            call_with_supported_kwargs(
                event_sink.on_tool_finished,
                session_id=session_id,
                role="orchestrator",
                turn_id=turn_id,
                model_call_id=model_call_id,
                call_id=decision.call_id,
                name="delegate",
                args=raw_args,
                outcome="error",
                error=error_dict,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                meta=meta,
                tool_class="delegate",
                duration_ns=duration_ns,
                wire_str=final_content,
                safe_output=build_safe_tool_output("delegate", "error", error=error_dict),
                parent_context=parent_context,
            )
        else:
            finished_payload: dict[str, Any] = (
                dict(result_payload)
                if result_payload is not None
                else {
                    "text": final_content,
                    "server_id": (
                        decision.delegate_target.server_id
                        if decision.delegate_target is not None
                        else None
                    ),
                }
            )
            call_with_supported_kwargs(
                event_sink.on_tool_finished,
                session_id=session_id,
                role="orchestrator",
                turn_id=turn_id,
                model_call_id=model_call_id,
                call_id=decision.call_id,
                name="delegate",
                args=raw_args,
                outcome="ok",
                result=finished_payload,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                meta=meta,
                tool_class="delegate",
                duration_ns=duration_ns,
                wire_str=final_content,
                safe_output=build_safe_tool_output("delegate", "ok", result=finished_payload),
                parent_context=parent_context,
            )

    event = ExecutedActionEvent(
        call_id=decision.call_id,
        name="delegate",
        arguments=raw_args,
        result_content=final_content,
        thinking=inspection.thinking if inspection is not None else None,
        raw_ollama_tool_calls=inspection.raw_ollama_tool_calls if inspection is not None else None,
        local_tool_call_ids=inspection.local_tool_call_id_map if inspection is not None else None,
    )
    state.record_executed_action(event)
    return event


__all__ = [
    "MAX_CONSECUTIVE_INVALID",
    "MAX_CONSECUTIVE_QUOTA_REFUSALS",
    "MAX_DELIVERED_FINAL_REPLIES",
    "MAX_SHOWN_CARDS",
    "ActionExecutionRequest",
    "ActionExecutor",
    "AsyncActionExecutor",
    "DecisionKind",
    "DispatchDecision",
    "DispatchEventKind",
    "DispatchEventRecord",
    "DispatchEventSink",
    "DispatchValidationRecord",
    "HandleExecutionOutput",
    "HandleReplayCallContext",
    "InMemoryDispatchEventSink",
    "JournalStoreDispatchSink",
    "PendingWaitCall",
    "ReplayHandleHandler",
    "ReplayHandleReturn",
    "TurnMetadata",
    "adispatch_turn",
    "apply_delegate_result",
    "apply_wait_resolution",
    "available_actions_for_state",
    "build_safe_tool_input",
    "build_safe_tool_output",
    "classify_tool_name",
    "dispatch_turn",
]

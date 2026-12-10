"""A06. Shared session call budget, logical turn execution, observer composition, and close messages.

Bridges Group A's context assembly (A02) and unified dispatcher (A03-A05) with Group I's
`TurnRunner` / `SessionCallBudget` / `JournalStoreTurnObserver` (I-3) and Group U's
`JournalStore` (U02), enforcing:
- Atomic per-session physical POST caps (100 `work` / 400 `add`) across all roles and retries.
- Format evaluation without action execution or partial publication on the final allowed send
  (#100 / #400), taking priority over 3-consecutive-invalid closure.
- Pre-admission counter/preflight exception capture into `system.error` with `step` and
  `input_tokens=None`, zero POSTs, and `internal_error` closure.
- Clean `asyncio.CancelledError` propagation on Stop (0 spend pre-POST; 1 accounted cancelled
  send mid-POST).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any, Literal
from uuid import uuid4

from stackhand.app.journal import (
    INTERNAL_ERROR_USER_MESSAGE,
    JournalStorageError,
    JournalStore,
    redact_secrets,
)
from stackhand.inference import (
    AdmissionPermit,
    AdmissionRequest,
    AttemptAdmission,
    InferencePreflightError,
    JournalEnv,
    JournalStoreTurnObserver,
    ModelFinishedRecord,
    ModelInput,
    ModelPreflightRecord,
    ModelStartedRecord,
    SessionCallBudget,
    TurnContext,
    TurnObserver,
    TurnOutcome,
    TurnRunner,
)

from .context import InstructionTemplate, assemble_model_input
from .dispatch import ServerResolverSource
from .executor import (
    AsyncActionExecutor,
    DispatchDecision,
    DispatchEventSink,
    JournalStoreDispatchSink,
    TurnMetadata,
    adispatch_turn,
)
from .roles import GRAPH_SPECS
from .state import AddGraphState, ConsecutiveFailures, LocalAgentRunState, WorkGraphState
from .types import CloseReason, GraphMode, HandleCatalogSource, InvalidStateError, RoleName

QUESTION_LIMIT_USER_MESSAGE = "Исчерпан лимит уточнений"
ANSWER_LIMIT_USER_MESSAGE = (
    "Исчерпан лимит ответов в одном чате. Откройте новый чат для продолжения."
)
TOOL_LIMIT_USER_MESSAGE = (
    "Исчерпан лимит повторных отклонений действий в одном чате. Откройте новый чат для продолжения."
)
MODEL_LIMIT_USER_MESSAGE = (
    "Исчерпан лимит обращений к модели в одном чате. Откройте новый чат для продолжения."
)
STOPPED_CLOSE_MESSAGE = "Работа остановлена инженером."
NEW_CHAT_CLOSE_MESSAGE = "Чат закрыт в связи с переходом к новому чату."
LAST_CARD_USER_MESSAGE = (
    "Исчерпан лимит редакций карточки подтверждения. Сервер не добавлен."
)
DENY_CLOSE_MESSAGE = "Добавление сервера отменено."
INSPECTION_ACCESS_LOST_MESSAGE = "Потерян доступ к серверу во время осмотра. Сервер не добавлен."
INSTALL_FAILED_MESSAGE = "Установка компонентов мониторинга не завершена. Сервер не добавлен."
ADDED_CLOSE_MESSAGE = "Сервер добавлен в список."

CLOSE_TECHNICAL_MESSAGES: Mapping[CloseReason, str] = MappingProxyType(
    {
        "added": ADDED_CLOSE_MESSAGE,
        "deny": DENY_CLOSE_MESSAGE,
        "last_card": LAST_CARD_USER_MESSAGE,
        "install_failed": INSTALL_FAILED_MESSAGE,
        "inspection_access_lost": INSPECTION_ACCESS_LOST_MESSAGE,
        "answer_limit": ANSWER_LIMIT_USER_MESSAGE,
        "question_limit": QUESTION_LIMIT_USER_MESSAGE,
        "tool_limit": TOOL_LIMIT_USER_MESSAGE,
        "model_limit": MODEL_LIMIT_USER_MESSAGE,
        "stopped": STOPPED_CLOSE_MESSAGE,
        "new_chat": NEW_CHAT_CLOSE_MESSAGE,
        "internal_error": INTERNAL_ERROR_USER_MESSAGE,
    }
)


def technical_message_for_close(reason: CloseReason) -> str:
    """Return canonical Russian technical closing message for ``reason``."""
    return CLOSE_TECHNICAL_MESSAGES[reason]


def _default_utc_now() -> datetime:
    return datetime.now(UTC)


def _default_model_call_id() -> str:
    return f"mc-{uuid4().hex}"


# ---------------------------------------------------------------------------
# Per-Session Atomic POST Budget Registry & Tracking Wrapper
# ---------------------------------------------------------------------------


class SessionBudgetRegistry:
    """In-process registry mapping each ``session_id`` to its atomic ``SessionCallBudget``."""

    def __init__(self) -> None:
        self._budgets: dict[str, SessionCallBudget] = {}

    def get_or_create(
        self,
        session_id: str,
        mode: GraphMode,
        *,
        initial_used: int = 0,
    ) -> SessionCallBudget:
        """Return existing ``SessionCallBudget`` for ``session_id`` or create one for ``mode``."""
        existing = self._budgets.get(session_id)
        if existing is not None:
            return existing
        budget = SessionCallBudget.for_mode(mode, used=initial_used)
        self._budgets[session_id] = budget
        return budget

    def register(self, session_id: str, budget: SessionCallBudget) -> None:
        """Pre-register an explicit ``SessionCallBudget`` (e.g., pre-seeded at 97 or 99 sends)."""
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("session_id must be a non-empty string")
        if not isinstance(budget, SessionCallBudget):
            raise TypeError(f"Expected SessionCallBudget, got {type(budget).__name__}")
        self._budgets[session_id] = budget

    def get(self, session_id: str) -> SessionCallBudget | None:
        """Look up the budget for ``session_id``, or ``None`` if not yet initialized."""
        return self._budgets.get(session_id)

    def stop(self, session_id: str) -> None:
        """Signal Stop on the session's ``SessionCallBudget`` if registered."""
        budget = self._budgets.get(session_id)
        if budget is not None:
            budget.stop()

    def clear(self) -> None:
        """Remove all registered session budgets (e.g., on eval sandbox reset)."""
        self._budgets.clear()

    def all_budgets(self) -> dict[str, SessionCallBudget]:
        """Return a shallow copy of all registered session budgets."""
        return dict(self._budgets)


class _TrackedPermit:
    """Two-phase permit delegating to an inner ``AdmissionPermit`` and counting only commits."""

    def __init__(self, tracker: TrackedAttemptAdmission, inner: AdmissionPermit) -> None:
        self._tracker = tracker
        self._inner = inner
        self._finalized = False

    def commit(self) -> None:
        if self._finalized:
            raise RuntimeError("Tracked admission permit already finalized")
        try:
            self._inner.commit()
        except BaseException:
            self._finalized = True
            self._tracker._reserved = max(0, self._tracker._reserved - 1)
            raise
        self._finalized = True
        self._tracker._reserved = max(0, self._tracker._reserved - 1)
        self._tracker._local_commits += 1
        if not self._tracker._delegates_usage_to_inner:
            self._tracker._fallback_used += 1

    def release(self) -> None:
        if not self._finalized:
            self._finalized = True
            self._tracker._reserved = max(0, self._tracker._reserved - 1)
            self._inner.release()


class TrackedAttemptAdmission:
    """``AttemptAdmission`` wrapper exposing exact committed count and ceiling status.

    When wrapping a ``SessionCallBudget`` (or an adapter exposing ``.used`` and ``.limit`` ints),
    reads authoritative usage directly from the underlying budget; otherwise tracks committed
    sends starting from ``initial_used`` against ``limit``.
    """

    def __init__(
        self,
        inner: AttemptAdmission,
        *,
        limit: int,
        initial_used: int = 0,
    ) -> None:
        if not isinstance(inner, AttemptAdmission):
            raise TypeError(f"Expected AttemptAdmission, got {type(inner).__name__}")
        if type(limit) is not int or limit < 0:
            raise ValueError(f"limit must be a non-negative int, got {limit!r}")
        if type(initial_used) is not int or initial_used < 0:
            raise ValueError(f"initial_used must be a non-negative int, got {initial_used!r}")
        self._inner = inner
        self._limit = limit
        self._fallback_used = initial_used
        self._reserved = 0
        self._local_commits = 0
        self._delegates_usage_to_inner = self._has_authoritative_budget(inner)

    @staticmethod
    def _has_authoritative_budget(admission: AttemptAdmission) -> bool:
        if isinstance(admission, SessionCallBudget):
            return True
        inner_used = getattr(admission, "used", None)
        inner_limit = getattr(admission, "limit", None)
        return type(inner_used) is int and type(inner_limit) is int

    @property
    def inner(self) -> AttemptAdmission:
        return self._inner

    @property
    def limit(self) -> int:
        if self._delegates_usage_to_inner:
            raw_limit = getattr(self._inner, "limit", self._limit)
            if type(raw_limit) is int:
                return raw_limit
        return self._limit

    @property
    def used(self) -> int:
        if self._delegates_usage_to_inner:
            raw_used = getattr(self._inner, "used", self._fallback_used)
            if type(raw_used) is int:
                return raw_used
        return self._fallback_used

    @property
    def reserved(self) -> int:
        if isinstance(self._inner, SessionCallBudget):
            return self._inner.reserved
        return self._reserved

    @property
    def commits_this_turn(self) -> int:
        return self._local_commits

    @property
    def at_ceiling(self) -> bool:
        """True iff committed physical sends have reached or exceeded the session ceiling."""
        return self.used >= self.limit

    async def request_attempt(self, request: AdmissionRequest) -> AdmissionPermit | None:
        permit = await self._inner.request_attempt(request)
        if permit is None:
            return None
        self._reserved += 1
        return _TrackedPermit(self, permit)


# ---------------------------------------------------------------------------
# Composite Observer & Dispatch Event Sink Helpers
# ---------------------------------------------------------------------------


class CompositeTurnObserver:
    """Fan-out ``TurnObserver`` delivering every model lifecycle record to multiple observers."""

    def __init__(self, observers: tuple[TurnObserver, ...]) -> None:
        self._observers = observers

    def on_preflight(self, record: ModelPreflightRecord) -> None:
        for obs in self._observers:
            obs.on_preflight(record)

    def on_started(self, record: ModelStartedRecord) -> None:
        for obs in self._observers:
            obs.on_started(record)

    def on_finished(self, record: ModelFinishedRecord) -> None:
        for obs in self._observers:
            obs.on_finished(record)


class CompositeDispatchEventSink:
    """Fan-out ``DispatchEventSink`` delivering every dispatch event to multiple sinks."""

    def __init__(self, sinks: tuple[DispatchEventSink, ...]) -> None:
        self._sinks = sinks

    def on_tool_started(self, **kwargs: Any) -> None:
        for sink in self._sinks:
            sink.on_tool_started(**kwargs)

    def on_tool_rejected(self, **kwargs: Any) -> None:
        for sink in self._sinks:
            sink.on_tool_rejected(**kwargs)

    def on_tool_finished(self, **kwargs: Any) -> None:
        for sink in self._sinks:
            sink.on_tool_finished(**kwargs)

    def on_system_error(self, **kwargs: Any) -> None:
        for sink in self._sinks:
            sink.on_system_error(**kwargs)


def compose_turn_observers(*observers: TurnObserver | None) -> TurnObserver | None:
    """Combine non-None observers while deduplicating identical ``JournalStore`` adapters."""
    unique: list[TurnObserver] = []
    seen_stores: set[int] = set()
    for obs in observers:
        if obs is None:
            continue
        if isinstance(obs, JournalStoreTurnObserver):
            store_key = id(obs.store)
            if store_key in seen_stores:
                continue
            seen_stores.add(store_key)
        unique.append(obs)
    if not unique:
        return None
    if len(unique) == 1:
        return unique[0]
    return CompositeTurnObserver(tuple(unique))


def compose_dispatch_sinks(*sinks: DispatchEventSink | None) -> DispatchEventSink | None:
    """Combine non-None dispatch sinks while deduplicating identical ``JournalStore`` adapters."""
    unique: list[DispatchEventSink] = []
    seen_stores: set[int] = set()
    for sink in sinks:
        if sink is None:
            continue
        if isinstance(sink, JournalStoreDispatchSink):
            store_key = id(sink.store)
            if store_key in seen_stores:
                continue
            seen_stores.add(store_key)
        unique.append(sink)
    if not unique:
        return None
    if len(unique) == 1:
        return unique[0]
    return CompositeDispatchEventSink(tuple(unique))


def make_journal_turn_observer(journal: JournalStore | None) -> TurnObserver | None:
    """Wrap a U02 ``JournalStore`` in ``JournalStoreTurnObserver`` when present."""
    if journal is None:
        return None
    return JournalStoreTurnObserver(journal)


def make_journal_dispatch_sink(journal: JournalStore | None) -> DispatchEventSink | None:
    """Wrap a U02 ``JournalStore`` in ``JournalStoreDispatchSink`` without double-closing."""
    if journal is None:
        return None
    return JournalStoreDispatchSink(journal, close_session_on_system_error=False)


# ---------------------------------------------------------------------------
# Shared A06 Logical Turn Execution (Work, Local Agent, Inspector, Curator)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TurnExecutionResult:
    """Complete outcome of one A06 logical model turn across I-3 `TurnRunner` and A-02 dispatch."""

    role: RoleName
    turn_id: str
    model_call_id: str
    model_input: ModelInput | None
    turn_context: TurnContext | None
    outcome: TurnOutcome | None
    decision: DispatchDecision
    model_calls_used: int
    model_call_limit: int
    at_model_call_ceiling: bool
    step_name: str | None = None


def _resolve_role_and_mode(
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    session_state: WorkGraphState | None,
) -> tuple[RoleName, GraphMode, int, CloseReason | None, ConsecutiveFailures]:
    if isinstance(state, WorkGraphState):
        return (
            "orchestrator",
            "work",
            state.session_model_calls,
            state.closed_reason,
            state.consecutive_failures,
        )
    if isinstance(state, LocalAgentRunState):
        if session_state is None:
            raise InvalidStateError("LocalAgentRunState execution requires parent WorkGraphState")
        return (
            "local_agent",
            "work",
            session_state.session_model_calls,
            session_state.closed_reason,
            session_state.consecutive_failures,
        )
    if isinstance(state, AddGraphState):
        return (
            state.active_role,
            "add",
            state.session_model_calls,
            state.closed_reason,
            state.consecutive_failures,
        )
    raise InvalidStateError(f"Unsupported graph state type: {type(state).__name__}")


def _sync_session_model_calls(
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    session_state: WorkGraphState | None,
    used: int,
) -> None:
    if isinstance(state, (WorkGraphState, AddGraphState)):
        state.session_model_calls = used
    elif session_state is not None:
        session_state.session_model_calls = used


def _mark_session_closed(
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    session_state: WorkGraphState | None,
    reason: CloseReason,
) -> None:
    if isinstance(state, (WorkGraphState, AddGraphState)):
        state.closed_reason = reason
    elif session_state is not None:
        session_state.closed_reason = reason


async def execute_role_turn(
    *,
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    instruction: InstructionTemplate,
    turn_runner: TurnRunner,
    admission: AttemptAdmission,
    session_id: str,
    turn_id: str,
    model_call_id: str | None = None,
    session_state: WorkGraphState | None = None,
    handle_catalog: HandleCatalogSource | None = None,
    executor: AsyncActionExecutor | None = None,
    server_resolver: ServerResolverSource | None = None,
    observer: TurnObserver | None = None,
    event_sink: DispatchEventSink | None = None,
    env: JournalEnv = "client",
    is_fixture: bool = False,
    fixture_ref: str | None = None,
    trace_id: str | None = None,
    span_id: str | None = None,
    utc_now: Callable[[], datetime] = _default_utc_now,
    invoke_executor_for_role_actions: bool = False,
) -> TurnExecutionResult:
    """Execute one complete A06 logical turn: A02 assembly -> I-3 `TurnRunner` -> A-02 dispatch.

    Shared by all four Stackhand roles (`orchestrator`, `local_agent`, `inspector`, `curator`).
    Enforces closed-session guard, pre-admission counter error capture into `system.error` with
    `input_tokens=None`, single network retry via `TurnRunner`, 100/400 session call ceiling
    with format-only evaluation on the final send, and `asyncio.CancelledError` propagation.
    """
    if not isinstance(instruction, InstructionTemplate):
        raise TypeError(f"Expected InstructionTemplate, got {type(instruction).__name__}")

    role, mode, current_used, existing_closed, current_failures = _resolve_role_and_mode(
        state, session_state
    )
    resolved_model_call_id = model_call_id or _default_model_call_id()
    call_limit = GRAPH_SPECS[mode].model_call_limit

    tracked = (
        admission
        if isinstance(admission, TrackedAttemptAdmission)
        else TrackedAttemptAdmission(admission, limit=call_limit, initial_used=current_used)
    )

    # Guard: closed / archived sessions must never invoke the model.
    if existing_closed is not None:
        return TurnExecutionResult(
            role=role,
            turn_id=turn_id,
            model_call_id=resolved_model_call_id,
            model_input=None,
            turn_context=None,
            outcome=None,
            decision=DispatchDecision(
                kind="close",
                role=role,
                format_valid=None,
                fmt_json=None,
                fmt_schema=None,
                executed=False,
                consecutive_failures=current_failures,
                close_reason=existing_closed,
            ),
            model_calls_used=tracked.used,
            model_call_limit=tracked.limit,
            at_model_call_ceiling=tracked.at_ceiling,
            step_name="closed_guard",
        )

    run_id = state.run_id if isinstance(state, LocalAgentRunState) else None
    parent_call_id = state.parent_call_id if isinstance(state, LocalAgentRunState) else None
    server_id = state.server_id if isinstance(state, LocalAgentRunState) else None
    meta = TurnMetadata(
        session_id=session_id,
        turn_id=turn_id,
        model_call_id=resolved_model_call_id,
        run_id=run_id,
        parent_call_id=parent_call_id,
        server_id=server_id,
        ts=utc_now(),
        is_fixture=is_fixture,
        fixture_ref=fixture_ref,
        trace_id=trace_id,
        span_id=span_id,
    )

    # Step 1: Deterministic A02 context assembly (before admission / POST).
    try:
        model_input = assemble_model_input(
            state,
            instruction=instruction,
            handle_catalog=handle_catalog,
            session_closed_reason=existing_closed,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 — unexpected pre-admission assembly failure maps to system.error
        safe_detail = str(redact_secrets(f"{type(exc).__name__}: {exc}"))
        if event_sink is not None:
            event_sink.on_system_error(
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=resolved_model_call_id,
                step="assemble_context",
                detail=safe_detail,
                exception_type=type(exc).__name__,
                format_valid=None,
                fmt_json=None,
                fmt_schema=None,
                run_id=run_id,
                context={"input_tokens": None},
                meta=meta,
            )
        _mark_session_closed(state, session_state, "internal_error")
        return TurnExecutionResult(
            role=role,
            turn_id=turn_id,
            model_call_id=resolved_model_call_id,
            model_input=None,
            turn_context=None,
            outcome=None,
            decision=DispatchDecision(
                kind="close",
                role=role,
                format_valid=None,
                fmt_json=None,
                fmt_schema=None,
                executed=False,
                consecutive_failures=current_failures,
                close_reason="internal_error",
                system_error_step="assemble_context",
                system_error_detail=safe_detail,
            ),
            model_calls_used=tracked.used,
            model_call_limit=tracked.limit,
            at_model_call_ceiling=tracked.at_ceiling,
            step_name="assemble_context",
        )

    turn_context = TurnContext(
        session_id=session_id,
        role=role,
        turn_id=turn_id,
        model_call_id=resolved_model_call_id,
        prompt_hash=instruction.version_hash,
        expected_tool=True,
        scope_kind="session",
        run_id=run_id,
        parent_call_id=parent_call_id,
        server_id=server_id,
        env=env,
        is_fixture=is_fixture,
        fixture_ref=fixture_ref,
        trace_id=trace_id,
        span_id=span_id,
    )

    # Step 2: Run I-3 TurnRunner (context gate -> atomic admission -> POST + max 1 network retry).
    try:
        outcome = await turn_runner.run_turn(
            model_input,
            context=turn_context,
            admission=tracked,
            observer=observer,
        )
    except asyncio.CancelledError:
        _sync_session_model_calls(state, session_state, tracked.used)
        raise
    except JournalStorageError:
        raise
    except Exception as exc:  # noqa: BLE001 — preflight/counter failure maps to system.error + internal_error
        _sync_session_model_calls(state, session_state, tracked.used)
        step: str = exc.step if isinstance(exc, InferencePreflightError) else "context_count"
        input_tokens: int | None = (
            exc.input_tokens if isinstance(exc, InferencePreflightError) else None
        )
        safe_detail = str(redact_secrets(f"{type(exc).__name__}: {exc}"))
        if event_sink is not None:
            event_sink.on_system_error(
                session_id=session_id,
                role=role,
                turn_id=turn_id,
                model_call_id=resolved_model_call_id,
                step=step,
                detail=safe_detail,
                exception_type=type(exc).__name__,
                format_valid=None,
                fmt_json=None,
                fmt_schema=None,
                run_id=run_id,
                context={"input_tokens": input_tokens},
                meta=meta,
            )
        _mark_session_closed(state, session_state, "internal_error")
        return TurnExecutionResult(
            role=role,
            turn_id=turn_id,
            model_call_id=resolved_model_call_id,
            model_input=model_input,
            turn_context=turn_context,
            outcome=None,
            decision=DispatchDecision(
                kind="close",
                role=role,
                format_valid=None,
                fmt_json=None,
                fmt_schema=None,
                executed=False,
                consecutive_failures=current_failures,
                close_reason="internal_error",
                system_error_step=step,
                system_error_detail=safe_detail,
            ),
            model_calls_used=tracked.used,
            model_call_limit=tracked.limit,
            at_model_call_ceiling=tracked.at_ceiling,
            step_name=step,
        )

    # Step 3: Sync committed physical POST count & evaluate session call ceiling (#100 / #400).
    _sync_session_model_calls(state, session_state, tracked.used)
    at_ceiling = tracked.at_ceiling

    # Step 4: Dispatch outcome via A-02 unified executor (format-only on ceiling, no execution).
    dispatch_meta = TurnMetadata(
        session_id=session_id,
        turn_id=turn_id,
        model_call_id=resolved_model_call_id,
        run_id=run_id,
        parent_call_id=parent_call_id,
        server_id=server_id,
        ts=utc_now(),
        is_fixture=is_fixture,
        fixture_ref=fixture_ref,
        trace_id=trace_id,
        span_id=span_id,
    )
    decision = await adispatch_turn(
        outcome,
        state=state,
        tools=model_input.tools,
        executor=executor,
        session_state=session_state,
        server_resolver=server_resolver,
        at_model_call_ceiling=at_ceiling,
        invoke_executor_for_role_actions=invoke_executor_for_role_actions,
        event_sink=event_sink,
        meta=dispatch_meta,
    )
    resolved_step: str | None = (
        decision.system_error_step
        or (str(decision.close_reason) if decision.close_reason is not None else decision.action_name)
    )
    return TurnExecutionResult(
        role=role,
        turn_id=turn_id,
        model_call_id=resolved_model_call_id,
        model_input=model_input,
        turn_context=turn_context,
        outcome=outcome,
        decision=decision,
        model_calls_used=tracked.used,
        model_call_limit=tracked.limit,
        at_model_call_ceiling=at_ceiling,
        step_name=resolved_step,
    )


SpeakerKind = Literal["assistant", "system"]

__all__ = [
    "ADDED_CLOSE_MESSAGE",
    "ANSWER_LIMIT_USER_MESSAGE",
    "CLOSE_TECHNICAL_MESSAGES",
    "DENY_CLOSE_MESSAGE",
    "INSPECTION_ACCESS_LOST_MESSAGE",
    "INSTALL_FAILED_MESSAGE",
    "LAST_CARD_USER_MESSAGE",
    "MODEL_LIMIT_USER_MESSAGE",
    "NEW_CHAT_CLOSE_MESSAGE",
    "QUESTION_LIMIT_USER_MESSAGE",
    "STOPPED_CLOSE_MESSAGE",
    "TOOL_LIMIT_USER_MESSAGE",
    "CompositeDispatchEventSink",
    "CompositeTurnObserver",
    "SessionBudgetRegistry",
    "SpeakerKind",
    "TrackedAttemptAdmission",
    "TurnExecutionResult",
    "compose_dispatch_sinks",
    "compose_turn_observers",
    "execute_role_turn",
    "make_journal_dispatch_sink",
    "make_journal_turn_observer",
    "technical_message_for_close",
]

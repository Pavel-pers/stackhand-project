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
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType, TracebackType
from typing import Any, Literal, Self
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
from .observability import (
    PROCESS_INSTANCE_ID,
    CompositeRoleTurnEventSink,
    InMemoryRoleTurnEventSink,
    JournalStoreRoleTurnEventSink,
    ReplaySequenceExhaustedError,
    ReplaySequenceFactory,
    RoleTurnEventSink,
    StateWritePhase,
    TelemetryParentContext,
    build_child_parent_context,
    call_with_supported_kwargs,
    compose_turn_event_sinks,
    is_replay_propagating_exception,
    make_journal_turn_event_sink,
    make_replay_sequence_factory,
    normalize_role_name,
    role_scope_for_role,
    safe_summary_sha256,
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
            call_with_supported_kwargs(sink.on_tool_started, **kwargs)

    def on_tool_rejected(self, **kwargs: Any) -> None:
        for sink in self._sinks:
            call_with_supported_kwargs(sink.on_tool_rejected, **kwargs)

    def on_tool_finished(self, **kwargs: Any) -> None:
        for sink in self._sinks:
            call_with_supported_kwargs(sink.on_tool_finished, **kwargs)

    def on_system_error(self, **kwargs: Any) -> None:
        for sink in self._sinks:
            call_with_supported_kwargs(sink.on_system_error, **kwargs)


def compose_turn_observers(*observers: TurnObserver | None) -> TurnObserver | None:
    """Combine non-None observers while flattening composites and deduplicating identical observers/stores."""
    unique: list[TurnObserver] = []
    seen_ids: set[int] = set()
    seen_stores: set[int] = set()

    def _add(item: TurnObserver | None) -> None:
        if item is None:
            return
        if isinstance(item, CompositeTurnObserver):
            for child in item._observers:
                _add(child)
            return
        if isinstance(item, JournalStoreTurnObserver):
            store_key = id(item.store)
            if store_key in seen_stores:
                return
            seen_stores.add(store_key)
        obj_key = id(item)
        if obj_key in seen_ids:
            return
        seen_ids.add(obj_key)
        unique.append(item)

    for obs in observers:
        _add(obs)
    if not unique:
        return None
    if len(unique) == 1:
        return unique[0]
    return CompositeTurnObserver(tuple(unique))


def compose_dispatch_sinks(*sinks: DispatchEventSink | None) -> DispatchEventSink | None:
    """Combine non-None dispatch sinks while flattening composites and deduplicating identical sinks/stores."""
    unique: list[DispatchEventSink] = []
    seen_ids: set[int] = set()
    seen_stores: dict[int, int] = {}

    def _add(item: DispatchEventSink | None) -> None:
        if item is None:
            return
        if isinstance(item, CompositeDispatchEventSink):
            for child in item._sinks:
                _add(child)
            return
        if isinstance(item, JournalStoreDispatchSink):
            store_key = id(item.store)
            if store_key in seen_stores:
                existing_idx = seen_stores[store_key]
                existing = unique[existing_idx]
                if (
                    isinstance(existing, JournalStoreDispatchSink)
                    and existing.clock_fn is None
                    and item.clock_fn is not None
                ):
                    unique[existing_idx] = item
                return
            seen_stores[store_key] = len(unique)
        obj_key = id(item)
        if obj_key in seen_ids:
            return
        seen_ids.add(obj_key)
        unique.append(item)

    for sink in sinks:
        _add(sink)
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


def make_journal_dispatch_sink(
    journal: JournalStore | None,
    *,
    clock_fn: Callable[[], datetime] | None = None,
) -> DispatchEventSink | None:
    """Wrap a U02 ``JournalStore`` in ``JournalStoreDispatchSink`` without double-closing."""
    if journal is None:
        return None
    return JournalStoreDispatchSink(
        journal,
        close_session_on_system_error=False,
        clock_fn=clock_fn,
    )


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
    turn_started_event_id: str | None = None
    turn_finished_event_id: str | None = None


def _default_node_name_for_role(role: RoleName) -> str:
    if role == "orchestrator":
        return "orchestrator_turn"
    if role == "local_agent":
        return "agent_turn"
    if role == "inspector":
        return "inspector_turn"
    return "curator_turn"


def _snapshot_safe_quotas(
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    role: RoleName,
) -> dict[str, Any]:
    if isinstance(state, WorkGraphState):
        return {
            **state.quotas.to_prompt_limits(),
            "delivered_final_replies": state.quotas.delivered_final_replies,
        }
    if isinstance(state, LocalAgentRunState):
        return dict(state.quotas.to_prompt_limits())
    if role == "inspector":
        return dict(state.inspector_quotas.to_prompt_limits())
    return {
        **state.curator_quotas.to_prompt_limits(),
        "shown_cards": state.curator_quotas.shown_cards,
    }


def _extract_event_id(result: Any) -> str | None:
    if isinstance(result, str) and result:
        return result
    ev_id = getattr(result, "event_id", None)
    if isinstance(ev_id, str) and ev_id:
        return ev_id
    return None


def _resolve_next_node_for_decision(
    role: RoleName,
    decision: DispatchDecision,
    *,
    defer_card_confirmation_write: bool,
) -> str:
    if decision.kind == "close":
        return "end"
    if decision.kind == "retry":
        return _default_node_name_for_role(role)
    if decision.kind == "continue":
        return _default_node_name_for_role(role)
    if decision.kind == "delegate":
        return "execute_delegate"
    if decision.kind == "finish_run":
        return "finish_run"
    if decision.kind == "handoff":
        return "handoff_to_curator"
    if decision.kind == "wait":
        if decision.wait_kind == "card" and defer_card_confirmation_write:
            return "verify_manifest_rights"
        return "prepare_wait"
    return _default_node_name_for_role(role)


class RoleTurnHandle:
    """Explicit lifecycle handle for one started role turn shared by A graphs and direct E entry points."""

    def __init__(
        self,
        *,
        scope_kind: str,
        scope_id: str,
        role: RoleName,
        turn_id: str,
        model_call_id: str,
        run_id: str | None,
        parent_call_id: str | None,
        server_id: str | None,
        node_name: str,
        started_mono_ns: int,
        process_instance_id: str,
        sink: RoleTurnEventSink | None,
        parent_context: TelemetryParentContext | None,
        child_parent_context: TelemetryParentContext | None,
        turn_started_event_id: str | None,
        utc_now: Callable[[], datetime],
    ) -> None:
        self.scope_kind = scope_kind
        self.scope_id = scope_id
        self.role: RoleName = role
        self.journal_role: str = normalize_role_name(role)
        self.scope: Literal["work", "local", "add"] = role_scope_for_role(role)
        self.turn_id = turn_id
        self.model_call_id = model_call_id
        self.run_id = run_id
        self.parent_call_id = parent_call_id
        self.server_id = server_id
        self.node_name = node_name
        self.started_mono_ns = started_mono_ns
        self.process_instance_id = process_instance_id
        self._sink = sink
        self.parent_context = parent_context
        self.child_parent_context = child_parent_context
        self.turn_started_event_id = turn_started_event_id
        self.turn_finished_event_id: str | None = None
        self._utc_now = utc_now
        self._finished = False

    @property
    def is_finished(self) -> bool:
        return self._finished

    @property
    def turn_span(self) -> Any:
        return self.child_parent_context.parent_span if self.child_parent_context is not None else None

    def record_state_read(
        self,
        *,
        scope: str | None = None,
        field_name: str,
        source: str,
        source_version: str | None = None,
        safe_summary: Mapping[str, Any] | None = None,
        snapshot_event_id: str | None = None,
        snapshot_sha256: str | None = None,
    ) -> str | None:
        if self._sink is None:
            return None
        res = self._sink.on_state_read(
            scope_kind=self.scope_kind,
            scope_id=self.scope_id,
            scope=scope or self.scope,
            role=self.journal_role,
            turn_id=self.turn_id,
            run_id=self.run_id,
            field_name=field_name,
            source=source,
            source_version=source_version,
            safe_summary=safe_summary,
            snapshot_event_id=snapshot_event_id,
            snapshot_sha256=snapshot_sha256,
            ts=self._utc_now(),
            parent_context=self.child_parent_context,
        )
        return _extract_event_id(res)

    def record_state_reads_for_state(
        self,
        state: WorkGraphState | LocalAgentRunState | AddGraphState,
    ) -> None:
        """Record factual allowlisted state reads performed during context assembly (0 secrets)."""
        if self._sink is None:
            return

        if isinstance(state, WorkGraphState):
            servers_wire = [s.to_wire_dict() for s in state.servers]
            self.record_state_read(
                scope="work",
                field_name="servers",
                source="work_state.servers",
                safe_summary={
                    "count": len(state.servers),
                    "tags": sorted({t for s in state.servers for t in s.tags}),
                },
                snapshot_sha256=safe_summary_sha256(servers_wire),
            )
            self.record_state_read(
                scope="work",
                field_name="quotas",
                source="work_state.quotas",
                safe_summary=_snapshot_safe_quotas(state, "orchestrator"),
            )
            self.record_state_read(
                scope="work",
                field_name="history",
                source="work_state.history",
                safe_summary={"length": len(state.history)},
                snapshot_sha256=safe_summary_sha256(
                    [type(ev).__name__ for ev in state.history]
                ),
            )
            self.record_state_read(
                scope="work",
                field_name="active_diagnostic",
                source="work_state.active_diagnostic",
                safe_summary={"present": state.active_diagnostic is not None},
            )
            self.record_state_read(
                scope="work",
                field_name="wait",
                source="work_state.wait",
                safe_summary={
                    "open": state.wait is not None,
                    "wait_id": state.wait.wait_id if state.wait is not None else None,
                },
            )
            return

        if isinstance(state, LocalAgentRunState):
            proj_wire = state.server_projection.to_wire_dict()
            self.record_state_read(
                scope="local",
                field_name="server_projection",
                source="local_run.server_projection",
                source_version=state.server_id,
                safe_summary={
                    "server_id": state.server_id,
                    "tags_count": len(state.server_projection.tags_full_desc),
                },
                snapshot_sha256=safe_summary_sha256(proj_wire),
            )
            self.record_state_read(
                scope="local",
                field_name="server_tags",
                source="local_run.server_tags",
                safe_summary={"tags": list(state.server_tags)},
            )
            self.record_state_read(
                scope="local",
                field_name="quotas",
                source="local_run.quotas",
                safe_summary=_snapshot_safe_quotas(state, "local_agent"),
            )
            self.record_state_read(
                scope="local",
                field_name="history",
                source="local_run.history",
                safe_summary={"length": len(state.history)},
                snapshot_sha256=safe_summary_sha256(
                    [type(ev).__name__ for ev in state.history]
                ),
            )
            self.record_state_read(
                scope="local",
                field_name="active_diagnostic",
                source="local_run.active_diagnostic",
                safe_summary={"present": state.active_diagnostic is not None},
            )
            return

        if isinstance(state, AddGraphState):
            if state.active_role == "inspector":
                form_sha = (
                    safe_summary_sha256(state.admitted_form.to_wire_dict())
                    if state.admitted_form is not None
                    else None
                )
                self.record_state_read(
                    scope="add",
                    field_name="admitted_form",
                    source="preflight.admitted_form",
                    safe_summary={
                        "preflight_status": state.preflight_status,
                        "present": state.admitted_form is not None,
                        "ssh_key_excluded": True,
                    },
                    snapshot_sha256=form_sha,
                )
                self.record_state_read(
                    scope="add",
                    field_name="checklist",
                    source="h03.checklist",
                    safe_summary={"length": len(state.checklist)},
                    snapshot_sha256=safe_summary_sha256(state.checklist),
                )
                self.record_state_read(
                    scope="add",
                    field_name="inspector_quotas",
                    source="add_state.inspector_quotas",
                    safe_summary=_snapshot_safe_quotas(state, "inspector"),
                )
                self.record_state_read(
                    scope="add",
                    field_name="inspector_history",
                    source="add_state.inspector_history",
                    safe_summary={"length": len(state.inspector_history)},
                    snapshot_sha256=safe_summary_sha256(
                        [type(ev).__name__ for ev in state.inspector_history]
                    ),
                )
                self.record_state_read(
                    scope="add",
                    field_name="inspector_active_diagnostic",
                    source="add_state.inspector_active_diagnostic",
                    safe_summary={"present": state.inspector_active_diagnostic is not None},
                )
            else:
                if state.artifact is not None:
                    self.record_state_read(
                        scope="add",
                        field_name="artifact",
                        source="inspector_submit",
                        source_version=state.artifact.artifact_version,
                        safe_summary={
                            "artifact_version": state.artifact.artifact_version,
                            "submit_call_id": state.artifact.submit_call_id,
                            "tags": list(state.artifact.tags),
                            "tags_count": len(state.artifact.tags),
                            "ssh_key_excluded": True,
                        },
                        snapshot_sha256=safe_summary_sha256(state.artifact.to_wire_dict()),
                    )
                others_wire = [o.to_wire_dict() for o in state.others]
                self.record_state_read(
                    scope="add",
                    field_name="others",
                    source="server_repo.curator_others",
                    safe_summary={
                        "count": len(state.others),
                        "tags_union": sorted({t for o in state.others for t in o.tags}),
                    },
                    snapshot_sha256=safe_summary_sha256(others_wire),
                )
                self.record_state_read(
                    scope="add",
                    field_name="curator_quotas",
                    source="add_state.curator_quotas",
                    safe_summary=_snapshot_safe_quotas(state, "curator"),
                )
                self.record_state_read(
                    scope="add",
                    field_name="curator_branch",
                    source="add_state.curator_branch",
                    safe_summary={"branch": state.curator_branch},
                )
                self.record_state_read(
                    scope="add",
                    field_name="curator_history",
                    source="add_state.curator_history",
                    safe_summary={"length": len(state.curator_history)},
                    snapshot_sha256=safe_summary_sha256(
                        [type(ev).__name__ for ev in state.curator_history]
                    ),
                )
                self.record_state_read(
                    scope="add",
                    field_name="curator_active_diagnostic",
                    source="add_state.curator_active_diagnostic",
                    safe_summary={"present": state.curator_active_diagnostic is not None},
                )

    def record_state_write(
        self,
        *,
        scope: str | None = None,
        field_name: str,
        phase: StateWritePhase,
        call_id: str | None = None,
        version: str | None = None,
        before_safe: Mapping[str, Any] | None = None,
        after_safe: Mapping[str, Any] | None = None,
        snapshot_event_id: str | None = None,
        next_node: str | None = None,
        transition_reason: str | None = None,
        wait_id: str | None = None,
        close_reason: str | None = None,
    ) -> str | None:
        if self._sink is None:
            return None
        res = self._sink.on_state_write(
            scope_kind=self.scope_kind,
            scope_id=self.scope_id,
            scope=scope or self.scope,
            role=self.journal_role,
            turn_id=self.turn_id,
            run_id=self.run_id,
            call_id=call_id,
            phase=phase,
            field_name=field_name,
            version=version,
            before_safe=before_safe,
            after_safe=after_safe,
            snapshot_event_id=snapshot_event_id,
            next_node=next_node,
            transition_reason=transition_reason,
            wait_id=wait_id,
            close_reason=close_reason,
            ts=self._utc_now(),
            parent_context=self.child_parent_context,
        )
        return _extract_event_id(res)

    def finish(
        self,
        *,
        outcome: str,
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
        duration_reason: str | None = None,
    ) -> str | None:
        if self._finished:
            return self.turn_finished_event_id
        self._finished = True
        if self._sink is None:
            return None

        resolved_duration_ns: int | None
        resolved_duration_reason: str | None = duration_reason
        if resolved_duration_reason is not None:
            resolved_duration_ns = None
        elif self.process_instance_id != PROCESS_INSTANCE_ID:
            resolved_duration_ns = None
            resolved_duration_reason = "process_mismatch"
        else:
            resolved_duration_ns = max(0, time.monotonic_ns() - self.started_mono_ns)

        res = self._sink.on_turn_finished(
            scope_kind=self.scope_kind,
            scope_id=self.scope_id,
            role=self.journal_role,
            turn_id=self.turn_id,
            run_id=self.run_id,
            parent_call_id=self.parent_call_id,
            server_id=self.server_id,
            node_name=self.node_name,
            outcome=outcome,
            duration_ns=resolved_duration_ns,
            duration_reason=resolved_duration_reason,
            next_node=next_node,
            transition_reason=transition_reason,
            wait_id=wait_id,
            close_reason=close_reason,
            model_call_id=model_call_id or self.model_call_id,
            call_id=call_id,
            action_name=action_name,
            first_problem=first_problem,
            first_problem_path=first_problem_path,
            error_code=error_code,
            ts=self._utc_now(),
            parent_context=self.parent_context,
        )
        self.turn_finished_event_id = _extract_event_id(res)
        return self.turn_finished_event_id

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        _tb: TracebackType | None,
    ) -> None:
        if not self._finished:
            if exc_type is asyncio.CancelledError:
                self.finish(outcome="cancelled", error_code="cancelled")
            elif exc_type is not None:
                self.finish(
                    outcome="error",
                    error_code=exc_type.__name__,
                )
            else:
                self.finish(outcome="ok")


def begin_role_turn(
    *,
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    session_id: str,
    turn_id: str,
    model_call_id: str | None = None,
    model_call_id_factory: Callable[[], str] | None = None,
    session_state: WorkGraphState | None = None,
    scope_kind: str = "session",
    node_name: str | None = None,
    journal: JournalStore | None = None,
    turn_sink: RoleTurnEventSink | None = None,
    parent_context: TelemetryParentContext | None = None,
    utc_now: Callable[[], datetime] = _default_utc_now,
    clock_fn: Callable[[], datetime] | None = None,
) -> RoleTurnHandle:
    """Start one logical role turn AFTER open-session guard and BEFORE context assembly.

    Shared by ``execute_role_turn`` (work/local/add graphs) and direct ``stackhand.eval.runner``
    entry points (``node-isolate``, ``system``). Records ``turn.started`` immediately with
    normalized role (``local_agent`` -> ``local``), monotonic start clock, and ``process_instance_id``,
    while keeping ``parent_context`` strictly separate from child event ``trace_id``/``span_id``.
    """
    if isinstance(state, WorkGraphState):
        role: RoleName = "orchestrator"
        closed_reason = state.closed_reason
    elif isinstance(state, LocalAgentRunState):
        role = "local_agent"
        closed_reason = session_state.closed_reason if session_state is not None else None
    elif isinstance(state, AddGraphState):
        role = state.active_role
        closed_reason = state.closed_reason
    else:
        raise InvalidStateError(f"Unsupported graph state type: {type(state).__name__}")

    if closed_reason is not None:
        raise InvalidStateError(f"Cannot begin role turn for closed session ({closed_reason})")

    effective_clock = clock_fn if clock_fn is not None else utc_now
    resolved_mc_id = (
        model_call_id
        or (model_call_id_factory() if model_call_id_factory is not None else _default_model_call_id())
    )
    run_id = state.run_id if isinstance(state, LocalAgentRunState) else None
    parent_call_id = state.parent_call_id if isinstance(state, LocalAgentRunState) else None
    server_id = state.server_id if isinstance(state, LocalAgentRunState) else None
    resolved_node = node_name or _default_node_name_for_role(role)
    effective_sink = compose_turn_event_sinks(
        make_journal_turn_event_sink(journal, clock_fn=effective_clock),
        turn_sink,
    )
    started_mono_ns = time.monotonic_ns()

    started_res: Any = None
    if effective_sink is not None:
        started_res = effective_sink.on_turn_started(
            scope_kind=scope_kind,
            scope_id=session_id,
            role=normalize_role_name(role),
            turn_id=turn_id,
            run_id=run_id,
            parent_call_id=parent_call_id,
            server_id=server_id,
            node_name=resolved_node,
            started_mono_ns=started_mono_ns,
            process_instance_id=PROCESS_INSTANCE_ID,
            ts=effective_clock(),
            parent_context=parent_context,
        )

    started_event_id = _extract_event_id(started_res)
    turn_span_id = getattr(started_res, "span_id", None) if not isinstance(started_res, str) else None
    turn_span_obj: Any = None
    if journal is not None:
        lookup_fn = getattr(journal, "get_active_turn_span", None)
        if callable(lookup_fn):
            turn_span_obj = call_with_supported_kwargs(
                lookup_fn,
                scope_kind=scope_kind,
                scope_id=session_id,
                run_id=run_id,
                turn_id=turn_id,
            )
    child_parent_ctx = build_child_parent_context(
        parent_context,
        span_id=turn_span_id if isinstance(turn_span_id, str) else None,
        span_obj=turn_span_obj,
    )
    return RoleTurnHandle(
        scope_kind=scope_kind,
        scope_id=session_id,
        role=role,
        turn_id=turn_id,
        model_call_id=resolved_mc_id,
        run_id=run_id,
        parent_call_id=parent_call_id,
        server_id=server_id,
        node_name=resolved_node,
        started_mono_ns=started_mono_ns,
        process_instance_id=PROCESS_INSTANCE_ID,
        sink=effective_sink,
        parent_context=parent_context,
        child_parent_context=child_parent_ctx,
        turn_started_event_id=started_event_id,
        utc_now=effective_clock,
    )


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
    model_call_id_factory: Callable[[], str] | None = None,
    call_id_factory: Callable[[], str] | None = None,
    session_state: WorkGraphState | None = None,
    handle_catalog: HandleCatalogSource | None = None,
    executor: AsyncActionExecutor | None = None,
    server_resolver: ServerResolverSource | None = None,
    observer: TurnObserver | None = None,
    event_sink: DispatchEventSink | None = None,
    turn_sink: RoleTurnEventSink | None = None,
    parent_context: TelemetryParentContext | None = None,
    node_name: str | None = None,
    defer_card_confirmation_write: bool = False,
    env: JournalEnv = "client",
    is_fixture: bool = False,
    fixture_ref: str | None = None,
    trace_id: str | None = None,
    span_id: str | None = None,
    utc_now: Callable[[], datetime] = _default_utc_now,
    clock_fn: Callable[[], datetime] | None = None,
    invoke_executor_for_role_actions: bool = False,
) -> TurnExecutionResult:
    """Execute one complete A06 logical turn: turn.started -> A02 assembly -> I-3 `TurnRunner` -> A-02 dispatch.

    Shared by all four Stackhand roles (`orchestrator`, `local_agent`, `inspector`, `curator`).
    Enforces closed-session guard, pre-admission counter error capture into `system.error` with
    `input_tokens=None`, single network retry via `TurnRunner`, 100/400 session call ceiling
    with format-only evaluation on the final send, and `asyncio.CancelledError` propagation.
    """
    if not isinstance(instruction, InstructionTemplate):
        raise TypeError(f"Expected InstructionTemplate, got {type(instruction).__name__}")

    effective_clock = clock_fn if clock_fn is not None else utc_now
    role, mode, current_used, existing_closed, current_failures = _resolve_role_and_mode(
        state, session_state
    )
    resolved_model_call_id = (
        model_call_id
        or (model_call_id_factory() if model_call_id_factory is not None else _default_model_call_id())
    )
    call_limit = GRAPH_SPECS[mode].model_call_limit

    tracked = (
        admission
        if isinstance(admission, TrackedAttemptAdmission)
        else TrackedAttemptAdmission(admission, limit=call_limit, initial_used=current_used)
    )

    # Guard: closed / archived sessions must never invoke the model or start a new role turn.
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

    inferred_journal: JournalStore | None = None
    if isinstance(event_sink, JournalStoreDispatchSink):
        inferred_journal = event_sink.store
    elif isinstance(event_sink, CompositeDispatchEventSink):
        for child_sink in event_sink._sinks:
            if isinstance(child_sink, JournalStoreDispatchSink):
                inferred_journal = child_sink.store
                break

    effective_turn_sink = compose_turn_event_sinks(
        make_journal_turn_event_sink(inferred_journal, clock_fn=effective_clock),
        turn_sink,
    )

    # Step 0: Open logical role turn AFTER closed_guard and BEFORE context assembly (O-02-T06).
    turn_handle = begin_role_turn(
        state=state,
        session_id=session_id,
        turn_id=turn_id,
        model_call_id=resolved_model_call_id,
        session_state=session_state,
        node_name=node_name,
        journal=inferred_journal,
        turn_sink=effective_turn_sink,
        parent_context=parent_context,
        clock_fn=effective_clock,
    )

    run_id = state.run_id if isinstance(state, LocalAgentRunState) else None
    parent_call_id = state.parent_call_id if isinstance(state, LocalAgentRunState) else None
    server_id = state.server_id if isinstance(state, LocalAgentRunState) else None
    before_quotas = _snapshot_safe_quotas(state, role)
    before_shown_cards = (
        state.curator_quotas.shown_cards if isinstance(state, AddGraphState) else None
    )

    def _build_turn_meta() -> TurnMetadata:
        return TurnMetadata(
            session_id=session_id,
            turn_id=turn_id,
            model_call_id=resolved_model_call_id,
            run_id=run_id,
            parent_call_id=parent_call_id,
            server_id=server_id,
            ts=effective_clock() if (event_sink is not None or effective_turn_sink is not None) else None,
            is_fixture=is_fixture,
            fixture_ref=fixture_ref,
            trace_id=trace_id,
            span_id=span_id,
            parent_context=turn_handle.child_parent_context,
        )

    # Step 1: Deterministic A02 context assembly (before admission / POST).
    try:
        model_input = assemble_model_input(
            state,
            instruction=instruction,
            handle_catalog=handle_catalog,
            session_closed_reason=existing_closed,
        )
        turn_handle.record_state_reads_for_state(state)
    except asyncio.CancelledError:
        turn_handle.finish(outcome="cancelled", error_code="cancelled")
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
                meta=_build_turn_meta(),
            )
        _mark_session_closed(state, session_state, "internal_error")
        turn_handle.record_state_write(
            field_name="closed_reason",
            phase="applied",
            before_safe={"closed_reason": None},
            after_safe={"closed_reason": "internal_error"},
            next_node="end",
            transition_reason="assemble_context_failed",
            close_reason="internal_error",
        )
        turn_handle.finish(
            outcome="error",
            next_node="end",
            transition_reason="assemble_context_failed",
            close_reason="internal_error",
            model_call_id=resolved_model_call_id,
            error_code="assemble_context_failed",
        )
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
            turn_started_event_id=turn_handle.turn_started_event_id,
            turn_finished_event_id=turn_handle.turn_finished_event_id,
        )

    # IMPORTANT (O-02 п. 1): Never stuff parent_context trace_id/span_id into child trace_id/span_id!
    turn_context = call_with_supported_kwargs(
        TurnContext,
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
        parent_context=turn_handle.child_parent_context,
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
        turn_handle.finish(outcome="cancelled", error_code="cancelled")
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
                meta=_build_turn_meta(),
            )
        _mark_session_closed(state, session_state, "internal_error")
        turn_handle.record_state_write(
            field_name="closed_reason",
            phase="applied",
            before_safe={"closed_reason": None},
            after_safe={"closed_reason": "internal_error"},
            next_node="end",
            transition_reason=step,
            close_reason="internal_error",
        )
        turn_handle.finish(
            outcome="error",
            next_node="end",
            transition_reason=step,
            close_reason="internal_error",
            model_call_id=resolved_model_call_id,
            error_code=step,
        )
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
            turn_started_event_id=turn_handle.turn_started_event_id,
            turn_finished_event_id=turn_handle.turn_finished_event_id,
        )

    # Step 3: Sync committed physical POST count & evaluate session call ceiling (#100 / #400).
    _sync_session_model_calls(state, session_state, tracked.used)
    at_ceiling = tracked.at_ceiling

    # Step 4: Dispatch outcome via A-02 unified executor (format-only on ceiling, no execution).
    dispatch_meta = _build_turn_meta()
    try:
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
            turn_sink=effective_turn_sink,
            call_id_factory=call_id_factory,
        )
    except asyncio.CancelledError:
        turn_handle.finish(outcome="cancelled", error_code="cancelled")
        raise
    except Exception as exc:
        if is_replay_propagating_exception(exc):
            turn_handle.finish(outcome="error", error_code=type(exc).__name__)
        raise

    next_node = _resolve_next_node_for_decision(
        role,
        decision,
        defer_card_confirmation_write=defer_card_confirmation_write,
    )
    is_deferred_card = (
        defer_card_confirmation_write
        and role == "curator"
        and decision.kind == "wait"
        and decision.wait_kind == "card"
    )

    # Step 5: Record confirmed/proposed/rejected state transitions & finish turn.
    if decision.kind == "handoff" and decision.artifact is not None:
        turn_handle.record_state_write(
            scope="add",
            field_name="artifact",
            phase="applied",
            call_id=decision.call_id,
            version=decision.artifact.artifact_version,
            before_safe={"present": False},
            after_safe={
                "artifact_version": decision.artifact.artifact_version,
                "submit_call_id": decision.artifact.submit_call_id,
                "tags": list(decision.artifact.tags),
            },
            next_node="handoff_to_curator",
            transition_reason="inspector_submit",
        )
    elif role == "curator" and decision.kind == "wait" and decision.wait_kind == "card" and decision.card is not None:
        card_phase: StateWritePhase = "proposed" if is_deferred_card else "applied"
        turn_handle.record_state_write(
            scope="add",
            field_name="current_card",
            phase=card_phase,
            call_id=decision.call_id,
            version=f"rev-{decision.card_revision}",
            before_safe={"shown_cards": before_shown_cards},
            after_safe={
                "revision": decision.card_revision,
                "tags": list(decision.card.tags),
                "shown_cards": before_shown_cards if is_deferred_card else decision.card_revision,
            },
            next_node=next_node,
            transition_reason="card_proposed" if is_deferred_card else "card_shown_ready",
        )
    elif role == "curator" and decision.kind == "close" and decision.close_reason == "last_card":
        turn_handle.record_state_write(
            scope="add",
            field_name="current_card",
            phase="rejected",
            call_id=decision.call_id,
            before_safe={"shown_cards": before_shown_cards},
            after_safe={"shown_cards": before_shown_cards},
            next_node="end",
            transition_reason="last_card",
            close_reason="last_card",
        )

    after_quotas = _snapshot_safe_quotas(state, role)
    if after_quotas != before_quotas and not is_deferred_card:
        turn_handle.record_state_write(
            field_name="quotas",
            phase="applied",
            call_id=decision.call_id,
            before_safe=before_quotas,
            after_safe=after_quotas,
            next_node=next_node,
            transition_reason=decision.action_name or decision.kind,
            close_reason=decision.close_reason,
        )

    if decision.kind == "close" and decision.close_reason is not None:
        turn_handle.record_state_write(
            field_name="closed_reason",
            phase="applied",
            call_id=decision.call_id,
            before_safe={"closed_reason": None},
            after_safe={"closed_reason": decision.close_reason},
            next_node="end",
            transition_reason=decision.system_error_step or str(decision.close_reason),
            close_reason=decision.close_reason,
        )

    first_problem_dict = (
        decision.problem.to_journal_first_problem() if decision.problem is not None else None
    )
    first_problem_path = (
        first_problem_dict.get("path") if isinstance(first_problem_dict, Mapping) else None
    )
    resolved_step: str | None = (
        decision.system_error_step
        or (str(decision.close_reason) if decision.close_reason is not None else decision.action_name)
    )
    turn_handle.finish(
        outcome=decision.kind,
        next_node=next_node,
        transition_reason=resolved_step or decision.kind,
        close_reason=decision.close_reason,
        model_call_id=resolved_model_call_id,
        call_id=decision.call_id,
        action_name=decision.action_name,
        first_problem=first_problem_dict,
        first_problem_path=str(first_problem_path) if isinstance(first_problem_path, str) else None,
        error_code=decision.system_error_step,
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
        turn_started_event_id=turn_handle.turn_started_event_id,
        turn_finished_event_id=turn_handle.turn_finished_event_id,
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
    "CompositeRoleTurnEventSink",
    "CompositeTurnObserver",
    "InMemoryRoleTurnEventSink",
    "JournalStoreRoleTurnEventSink",
    "ReplaySequenceExhaustedError",
    "ReplaySequenceFactory",
    "RoleTurnEventSink",
    "RoleTurnHandle",
    "SessionBudgetRegistry",
    "SpeakerKind",
    "TelemetryParentContext",
    "TrackedAttemptAdmission",
    "TurnExecutionResult",
    "begin_role_turn",
    "compose_dispatch_sinks",
    "compose_turn_event_sinks",
    "compose_turn_observers",
    "execute_role_turn",
    "make_journal_dispatch_sink",
    "make_journal_turn_event_sink",
    "make_journal_turn_observer",
    "make_replay_sequence_factory",
    "technical_message_for_close",
]

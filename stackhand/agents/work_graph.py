"""A06 & A09. Real LangGraph `StateGraph` for working chat sessions and orchestrator dialog.

Implements:
- One LangGraph `thread_id` per active session backed by `InMemorySaver`.
- Pure JSON-native checkpoint serialization (zero custom-class msgpack warnings, safe under
  `LANGGRAPH_STRICT_MSGPACK=true` and `LangGraphSessionRunner`).
- Strict node separation between `prepare_wait` (allocates `wait_id`, persists wait target &
  display data) and pure `interrupt()` nodes (`wait_question`, `wait_prompt`) so `Command(resume=...)`
  never duplicates questions/replies, never regenerates `wait_id`, and never double-deducts quotas.
- Direct plug-in compatibility with `stackhand.app.graph_adapter.LangGraphSessionRunner`,
  `SessionRuntimeContext`, `SessionManager`, and FastAPI `create_app`, as well as standalone
  direct invocation for unit and eval harnesses.
- Injectable `DelegateHandler` preserving A-02 duplicate-name / canonical IP disambiguation
  (ready for Phase A-04 SSH preflight + per-invocation `local_agent` subgraph).
"""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypedDict, cast, runtime_checkable
from uuid import uuid4

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from stackhand.app.journal import JournalStorageError, JournalStore, redact_secrets
from stackhand.app.servers import (
    LocalAgentProjection,
    ServerError,
    ServerRepository,
    TransportCredentials,
)
from stackhand.handles import (
    Connection,
    HandleError,
    HandleExecutor,
    HandleImpl,
    HostReader,
    HostRuntimeContext,
    TransportFailure,
    available,
)

if TYPE_CHECKING:
    from stackhand.app.graph_adapter import SessionRuntimeContext
from stackhand.inference import (
    AttemptAdmission,
    JournalEnv,
    TurnObserver,
    TurnRunner,
)

from .context import InstructionTemplate
from .dispatch import ReplyInspection, ResolvedDelegateTarget, ServerResolverSource
from .executor import (
    DispatchDecision,
    DispatchEventSink,
    HandleReplayCallContext,
    PendingWaitCall,
    ReplayHandleHandler,
    TurnMetadata,
    apply_delegate_result,
    apply_wait_resolution,
)
from .local_agent import (
    DEFAULT_LOCAL_AGENT_RECURSION_LIMIT,
    LOCAL_AGENT_EXEC_CONFIG_KEY,
    AgentRunEventSink,
    FixtureHandleOverride,
    LocalAgentExecutionContext,
    LocalAgentSubgraphDeps,
    LocalHandleDispatcher,
    TypeAHandleHook,
    compile_local_agent_subgraph,
    compose_agent_run_sinks,
    format_delegate_outcome,
    make_journal_agent_run_sink,
    parse_local_agent_output,
)
from .observability import (
    ReplaySentinelCredentials,
    RoleTurnEventSink,
    TelemetryParentContext,
    collect_ssh_attempts_compat,
    compose_turn_event_sinks,
    emit_ssh_attempts_to_sink,
    extract_parent_context_from_runtime,
    invoke_flexible_id_factory,
    is_replay_propagating_exception,
    is_replay_sentinel_credentials,
    make_journal_turn_event_sink,
)
from .projections import (
    CardFields,
    LocalAgentServerProjection,
    OrchestratorServerProjection,
    project_local_agent_server,
    project_orchestrator_server,
)
from .prompts import load_local_agent_prompt, load_orchestrator_prompt
from .runtime import (
    SessionBudgetRegistry,
    compose_dispatch_sinks,
    compose_turn_observers,
    execute_role_turn,
    make_journal_dispatch_sink,
    make_journal_turn_observer,
    technical_message_for_close,
)
from .serialization import dumps_model_json
from .state import (
    ConsecutiveFailures,
    DeliveredReplyEvent,
    ExecutedActionEvent,
    OrchestratorEvent,
    OrchestratorQuotas,
    RejectedAttemptEvent,
    SubsequentPromptEvent,
    WaitResolutionEvent,
    WaitState,
    WorkGraphState,
)
from .types import (
    CloseReason,
    GraphMode,
    HandleCatalogSource,
    InvalidStateError,
    RoleName,
    WaitKind,
)

DEFAULT_WORK_RECURSION_LIMIT = 250

WorkRoute = Literal[
    "orchestrator_turn",
    "execute_delegate",
    "prepare_wait",
    "wait_question",
    "wait_prompt",
    "end",
]


def _default_utc_now() -> datetime:
    return datetime.now(UTC)


def _default_id_factory(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex}"


def _default_wait_id_factory(session_id: str, wait_kind: WaitKind, counter: int) -> str:
    tag = "q" if wait_kind == "question" else "p"
    return f"wait-{session_id}-{tag}-{counter}"


# ---------------------------------------------------------------------------
# Delegate Boundary (Injectable in A-03; SSH + Local Subgraph in A-04)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DelegateRequest:
    """Validated delegation request handed to `DelegateHandler` after A-02 target resolution."""

    session_id: str
    turn_id: str
    model_call_id: str
    call_id: str
    server_name: str
    prompt: str
    raw_prompt: str
    target: ResolvedDelegateTarget
    runtime: SessionRuntimeContext | None = None


DelegateReturn = str | HandleError | Mapping[str, Any]
DelegateHandler = Callable[[DelegateRequest], Awaitable[DelegateReturn] | DelegateReturn]


@dataclass(frozen=True)
class PendingDelegateCall:
    """Admitted orchestrator `delegate` awaiting execution in the dedicated `execute_delegate` node."""

    call_id: str
    turn_id: str
    model_call_id: str
    arguments: dict[str, Any]
    target: ResolvedDelegateTarget
    thinking: str | None = None
    raw_ollama_tool_calls: tuple[dict[str, Any], ...] | None = None
    local_tool_call_ids: dict[str, int] | None = None
    quota_deducted: bool = True

    def to_dispatch_decision(self, failures: ConsecutiveFailures) -> DispatchDecision:
        """Reconstruct a canonical A-02 `DispatchDecision(kind='delegate')` for `apply_delegate_result`."""
        inspection = ReplyInspection(
            count=1,
            fmt_json=True,
            fmt_schema=True,
            format_valid=True,
            recognized_name="delegate",
            raw_name="delegate",
            call_id=self.call_id,
            is_local_call_id=bool(
                self.local_tool_call_ids and self.call_id in self.local_tool_call_ids
            ),
            raw_arguments=deepcopy(self.arguments),
            thinking=self.thinking,
            parameters_schema=None,
            problem=None,
            template=None,
            delegate_target=self.target,
            raw_ollama_tool_calls=self.raw_ollama_tool_calls,
            local_tool_call_id_map=dict(self.local_tool_call_ids)
            if self.local_tool_call_ids is not None
            else None,
        )
        return DispatchDecision(
            kind="delegate",
            role="orchestrator",
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            consecutive_failures=failures,
            action_name="delegate",
            call_id=self.call_id,
            arguments=deepcopy(self.arguments),
            delegate_target=self.target,
            quota_deducted=self.quota_deducted,
            inspection=inspection,
        )


# ---------------------------------------------------------------------------
# Pure JSON-Native Checkpoint Serialization Helpers (Strict Msgpack Safe)
# ---------------------------------------------------------------------------


def wait_state_to_dict(wait: WaitState | None) -> dict[str, Any] | None:
    if wait is None:
        return None
    return {
        "wait_kind": wait.wait_kind,
        "wait_target_role": wait.wait_target_role,
        "wait_id": wait.wait_id,
        "wait_payload": deepcopy(dict(wait.wait_payload)),
    }


def wait_state_from_dict(data: Mapping[str, Any] | None) -> WaitState | None:
    if data is None:
        return None
    return WaitState(
        wait_kind=cast(WaitKind, data["wait_kind"]),
        wait_target_role=cast(RoleName, data["wait_target_role"]),
        wait_id=str(data["wait_id"]),
        wait_payload=deepcopy(dict(data.get("wait_payload", {}))),
    )


def _event_to_dict(event: OrchestratorEvent) -> dict[str, Any]:
    if isinstance(event, SubsequentPromptEvent):
        return {
            "kind": "subsequent_prompt",
            "text": event.text,
            "received_at": event.received_at,
        }
    if isinstance(event, ExecutedActionEvent):
        return {
            "kind": "executed_action",
            "call_id": event.call_id,
            "name": event.name,
            "arguments": deepcopy(dict(event.arguments)),
            "result_content": event.result_content,
            "thinking": event.thinking,
            "raw_ollama_tool_calls": (
                [deepcopy(item) for item in event.raw_ollama_tool_calls]
                if event.raw_ollama_tool_calls is not None
                else None
            ),
            "local_tool_call_ids": (
                dict(event.local_tool_call_ids)
                if event.local_tool_call_ids is not None
                else None
            ),
        }
    if isinstance(event, WaitResolutionEvent):
        return {
            "kind": "wait_resolution",
            "call_id": event.call_id,
            "action_name": event.action_name,
            "action_arguments": deepcopy(dict(event.action_arguments)),
            "input_kind": event.input_kind,
            "text": event.text,
            "received_at": event.received_at,
            "thinking": event.thinking,
            "raw_ollama_tool_calls": (
                [deepcopy(item) for item in event.raw_ollama_tool_calls]
                if event.raw_ollama_tool_calls is not None
                else None
            ),
            "local_tool_call_ids": (
                dict(event.local_tool_call_ids)
                if event.local_tool_call_ids is not None
                else None
            ),
        }
    if isinstance(event, DeliveredReplyEvent):
        return {
            "kind": "delivered_reply",
            "action_name": event.action_name,
            "text": event.text,
            "thinking": event.thinking,
        }
    if isinstance(event, RejectedAttemptEvent):
        return {
            "kind": "rejected_attempt",
            "count": event.count,
            "name": event.name,
            "arguments": (
                deepcopy(dict(event.arguments)) if event.arguments is not None else None
            ),
            "thinking": event.thinking,
        }
    raise InvalidStateError(f"Unsupported orchestrator event type: {type(event).__name__}")


def _event_from_dict(data: Mapping[str, Any]) -> OrchestratorEvent:
    kind = data.get("kind")
    if kind == "subsequent_prompt":
        return SubsequentPromptEvent(
            text=str(data["text"]),
            received_at=str(data["received_at"]),
        )
    if kind == "executed_action":
        raw_calls = data.get("raw_ollama_tool_calls")
        local_ids = data.get("local_tool_call_ids")
        return ExecutedActionEvent(
            call_id=str(data["call_id"]),
            name=str(data["name"]),
            arguments=deepcopy(dict(data["arguments"])),
            result_content=str(data["result_content"]),
            thinking=data.get("thinking"),
            raw_ollama_tool_calls=(
                tuple(deepcopy(item) for item in raw_calls) if raw_calls is not None else None
            ),
            local_tool_call_ids=dict(local_ids) if local_ids is not None else None,
        )
    if kind == "wait_resolution":
        raw_calls = data.get("raw_ollama_tool_calls")
        local_ids = data.get("local_tool_call_ids")
        return WaitResolutionEvent(
            call_id=str(data["call_id"]),
            action_name=cast(Literal["ask-user", "QA", "confirmation"], data["action_name"]),
            action_arguments=deepcopy(dict(data["action_arguments"])),
            input_kind=cast(Literal["reply", "remark"], data["input_kind"]),
            text=str(data["text"]),
            received_at=str(data["received_at"]),
            thinking=data.get("thinking"),
            raw_ollama_tool_calls=(
                tuple(deepcopy(item) for item in raw_calls) if raw_calls is not None else None
            ),
            local_tool_call_ids=dict(local_ids) if local_ids is not None else None,
        )
    if kind == "delivered_reply":
        return DeliveredReplyEvent(
            action_name=cast(Literal["answer-user", "reject"], data["action_name"]),
            text=str(data["text"]),
            thinking=data.get("thinking"),
        )
    if kind == "rejected_attempt":
        args = data.get("arguments")
        return RejectedAttemptEvent(
            count=int(data["count"]),
            name=data.get("name"),
            arguments=deepcopy(dict(args)) if isinstance(args, Mapping) else None,
            thinking=data.get("thinking"),
        )
    raise InvalidStateError(f"Unsupported serialized orchestrator event kind: {kind!r}")


def work_state_to_dict(state: WorkGraphState) -> dict[str, Any]:
    """Serialize ``WorkGraphState`` into a pure JSON-native dict safe for LangGraph checkpointers."""
    return {
        "thread_id": state.thread_id,
        "initial_prompt": state.initial_prompt,
        "initial_prompt_received_at": state.initial_prompt_received_at,
        "servers": [s.to_wire_dict() for s in state.servers],
        "history": [_event_to_dict(ev) for ev in state.history],
        "quotas": {
            "delegate_remaining": state.quotas.delegate_remaining,
            "ask_user_remaining": state.quotas.ask_user_remaining,
            "final_reply_remaining": state.quotas.final_reply_remaining,
            "delivered_final_replies": state.quotas.delivered_final_replies,
        },
        "consecutive_failures": {
            "consecutive_invalid": state.consecutive_failures.consecutive_invalid,
            "consecutive_quota_refusal": state.consecutive_failures.consecutive_quota_refusal,
        },
        "session_model_calls": state.session_model_calls,
        "wait": wait_state_to_dict(state.wait),
        "active_diagnostic": state.active_diagnostic,
        "closed_reason": state.closed_reason,
        "model_call_limit": state.model_call_limit,
    }


def work_state_from_dict(data: Mapping[str, Any]) -> WorkGraphState:
    """Reconstruct ``WorkGraphState`` losslessly from a pure JSON-native dict."""
    q = data["quotas"]
    cf = data["consecutive_failures"]
    return WorkGraphState(
        thread_id=str(data["thread_id"]),
        initial_prompt=str(data["initial_prompt"]),
        initial_prompt_received_at=str(data["initial_prompt_received_at"]),
        servers=tuple(
            project_orchestrator_server(item) for item in data.get("servers", ())
        ),
        history=[_event_from_dict(ev) for ev in data.get("history", ())],
        quotas=OrchestratorQuotas(
            delegate_remaining=int(q["delegate_remaining"]),
            ask_user_remaining=int(q["ask_user_remaining"]),
            final_reply_remaining=int(q["final_reply_remaining"]),
            delivered_final_replies=int(q["delivered_final_replies"]),
        ),
        consecutive_failures=ConsecutiveFailures(
            consecutive_invalid=int(cf["consecutive_invalid"]),
            consecutive_quota_refusal=int(cf["consecutive_quota_refusal"]),
        ),
        session_model_calls=int(data.get("session_model_calls", 0)),
        wait=wait_state_from_dict(data.get("wait")),
        active_diagnostic=data.get("active_diagnostic"),
        closed_reason=cast(CloseReason | None, data.get("closed_reason")),
        model_call_limit=int(data.get("model_call_limit", 100)),
    )


def pending_wait_call_to_dict(pending: PendingWaitCall | None) -> dict[str, Any] | None:
    if pending is None:
        return None
    data: dict[str, Any] = {
        "call_id": pending.call_id,
        "action_name": pending.action_name,
        "arguments": deepcopy(dict(pending.arguments)),
        "wait_kind": pending.wait_kind,
        "wait_target_role": pending.wait_target_role,
        "thinking": pending.thinking,
        "raw_ollama_tool_calls": (
            [deepcopy(item) for item in pending.raw_ollama_tool_calls]
            if pending.raw_ollama_tool_calls is not None
            else None
        ),
        "local_tool_call_ids": (
            dict(pending.local_tool_call_ids)
            if pending.local_tool_call_ids is not None
            else None
        ),
    }
    if pending.card is not None:
        data["card"] = pending.card.to_wire_dict()
    if pending.card_revision is not None:
        data["card_revision"] = pending.card_revision
    return data


def pending_wait_call_from_dict(data: Mapping[str, Any] | None) -> PendingWaitCall | None:
    if data is None:
        return None
    raw_calls = data.get("raw_ollama_tool_calls")
    local_ids = data.get("local_tool_call_ids")
    raw_card = data.get("card")
    card: CardFields | None = (
        CardFields(
            server_name=str(raw_card["server-name"]),
            short_desc=str(raw_card["short-desc"]),
            tags=tuple(str(t) for t in raw_card["tags"]),
            tags_short_desc={str(k): str(v) for k, v in raw_card["tags-short-desc"].items()},
        )
        if isinstance(raw_card, Mapping)
        else None
    )
    raw_rev = data.get("card_revision")
    card_revision = int(raw_rev) if type(raw_rev) is int else None
    return PendingWaitCall(
        call_id=str(data["call_id"]),
        action_name=cast(Literal["ask-user", "QA", "confirmation"], data["action_name"]),
        arguments=deepcopy(dict(data["arguments"])),
        wait_kind=cast(WaitKind, data["wait_kind"]),
        wait_target_role=cast(RoleName, data["wait_target_role"]),
        thinking=data.get("thinking"),
        raw_ollama_tool_calls=(
            tuple(deepcopy(item) for item in raw_calls) if raw_calls is not None else None
        ),
        local_tool_call_ids=dict(local_ids) if local_ids is not None else None,
        card=card,
        card_revision=card_revision,
    )


def pending_delegate_to_dict(pending: PendingDelegateCall | None) -> dict[str, Any] | None:
    if pending is None:
        return None
    target = pending.target
    return {
        "call_id": pending.call_id,
        "turn_id": pending.turn_id,
        "model_call_id": pending.model_call_id,
        "arguments": deepcopy(dict(pending.arguments)),
        "thinking": pending.thinking,
        "raw_ollama_tool_calls": (
            [deepcopy(item) for item in pending.raw_ollama_tool_calls]
            if pending.raw_ollama_tool_calls is not None
            else None
        ),
        "local_tool_call_ids": (
            dict(pending.local_tool_call_ids)
            if pending.local_tool_call_ids is not None
            else None
        ),
        "quota_deducted": pending.quota_deducted,
        "target": {
            "server_name": target.server_name,
            "ip": target.ip,
            "delegation_prompt": target.delegation_prompt,
            "raw_prompt": target.raw_prompt,
            "disambiguated_by_ip": target.disambiguated_by_ip,
            "server_id": target.server_id,
            "tags": list(target.tags),
            "projection": target.projection.to_wire_dict() if target.projection is not None else None,
        },
    }


def pending_delegate_from_dict(data: Mapping[str, Any] | None) -> PendingDelegateCall | None:
    if data is None:
        return None
    t = data["target"]
    proj_raw = t.get("projection")
    projection: OrchestratorServerProjection | None = (
        project_orchestrator_server(proj_raw) if isinstance(proj_raw, Mapping) else None
    )
    target = ResolvedDelegateTarget(
        server_name=str(t["server_name"]),
        ip=str(t["ip"]),
        delegation_prompt=str(t["delegation_prompt"]),
        raw_prompt=str(t["raw_prompt"]),
        disambiguated_by_ip=bool(t.get("disambiguated_by_ip", False)),
        server_id=t.get("server_id"),
        tags=tuple(str(tag) for tag in t.get("tags", ())),
        projection=projection,
    )
    raw_calls = data.get("raw_ollama_tool_calls")
    local_ids = data.get("local_tool_call_ids")
    return PendingDelegateCall(
        call_id=str(data["call_id"]),
        turn_id=str(data["turn_id"]),
        model_call_id=str(data["model_call_id"]),
        arguments=deepcopy(dict(data["arguments"])),
        target=target,
        thinking=data.get("thinking"),
        raw_ollama_tool_calls=(
            tuple(deepcopy(item) for item in raw_calls) if raw_calls is not None else None
        ),
        local_tool_call_ids=dict(local_ids) if local_ids is not None else None,
        quota_deducted=bool(data.get("quota_deducted", True)),
    )


# ---------------------------------------------------------------------------
# Work Graph Dependencies & LangGraph State Definition
# ---------------------------------------------------------------------------


@dataclass
class WorkGraphDeps:
    """Injected runtime dependencies for `build_work_graph` (never checkpointed)."""

    turn_runner: TurnRunner
    delegate_handler: DelegateHandler | None = None
    instruction: InstructionTemplate | None = None
    local_agent_instruction: InstructionTemplate | None = None
    budget_registry: SessionBudgetRegistry = field(default_factory=SessionBudgetRegistry)
    admission_factory: Callable[[str, GraphMode, int], AttemptAdmission] | None = None
    server_resolver: ServerResolverSource | None = None
    server_repo: ServerRepository | None = None
    journal: JournalStore | None = None
    observer: TurnObserver | None = None
    event_sink: DispatchEventSink | None = None
    agent_run_sink: AgentRunEventSink | None = None
    turn_sink: RoleTurnEventSink | None = None
    parent_context: TelemetryParentContext | None = None
    handle_catalog: HandleCatalogSource = available
    handle_executor: HandleExecutor | None = None
    fixture_handle_overrides: Mapping[str, HandleImpl | FixtureHandleOverride] | None = None
    type_a_handler: TypeAHandleHook | None = None
    replay_handle_handler: ReplayHandleHandler | None = None
    transport_credentials: TransportCredentials | ReplaySentinelCredentials | None = None
    known_hosts: str | None = None
    ssh_port: int = 22
    ssh_retry_delay_s: float = 5.0
    ssh_check_timeout_s: float = 30.0
    host_reader_factory: Callable[[ResolvedDelegateTarget, TransportCredentials | None], HostReader] | None = None
    connection_factory: Callable[[ResolvedDelegateTarget, TransportCredentials], Connection] | None = None
    host_runtime_context_factory: Callable[[ResolvedDelegateTarget], HostRuntimeContext] | None = None
    local_agent_projection_loader: Callable[[ResolvedDelegateTarget], Any] | None = None
    local_agent_recursion_limit: int = DEFAULT_LOCAL_AGENT_RECURSION_LIMIT
    env: JournalEnv = "client"
    is_fixture: bool = False
    fixture_ref: str | None = None
    utc_now: Callable[[], datetime] = _default_utc_now
    clock_fn: Callable[[], datetime] | None = None
    id_factory: Callable[[str], str] = _default_id_factory
    run_id_factory: Callable[[], str] | None = None
    turn_id_factory: Callable[..., str] | None = None
    model_call_id_factory: Callable[[], str] | None = None
    call_id_factory: Callable[[], str] | None = None
    wait_id_factory: Callable[..., str] = _default_wait_id_factory
    emit_statuses: bool = True
    on_prepare_wait: Callable[[WaitState], None] | None = None

    def __post_init__(self) -> None:
        if self.instruction is None:
            self.instruction = load_orchestrator_prompt()
        elif self.instruction.role != "orchestrator":
            raise InvalidStateError(
                f"WorkGraphDeps.instruction must target 'orchestrator', got {self.instruction.role!r}"
            )
        if self.local_agent_instruction is None:
            self.local_agent_instruction = load_local_agent_prompt()
        elif self.local_agent_instruction.role != "local_agent":
            raise InvalidStateError(
                f"WorkGraphDeps.local_agent_instruction must target 'local_agent', "
                f"got {self.local_agent_instruction.role!r}"
            )

    @property
    def resolved_instruction(self) -> InstructionTemplate:
        assert self.instruction is not None
        return self.instruction

    @property
    def resolved_local_agent_instruction(self) -> InstructionTemplate:
        assert self.local_agent_instruction is not None
        return self.local_agent_instruction

    @property
    def effective_clock(self) -> Callable[[], datetime]:
        return self.clock_fn if self.clock_fn is not None else self.utc_now

    def next_run_id(self) -> str:
        if self.run_id_factory is not None:
            return self.run_id_factory()
        return self.id_factory("run")

    def next_turn_id(self, role_or_scope: str, turn_no: int) -> str:
        if self.turn_id_factory is not None:
            return invoke_flexible_id_factory(self.turn_id_factory, role_or_scope, turn_no)
        return f"turn-{turn_no}"

    def next_model_call_id(self) -> str:
        if self.model_call_id_factory is not None:
            return self.model_call_id_factory()
        return self.id_factory("mc")

    def next_wait_id(self, session_id: str, wait_kind: WaitKind, counter: int) -> str:
        return invoke_flexible_id_factory(self.wait_id_factory, session_id, wait_kind, counter)

    def resolve_admission(
        self,
        session_id: str,
        *,
        initial_used: int = 0,
    ) -> AttemptAdmission:
        if self.admission_factory is not None:
            return self.admission_factory(session_id, "work", initial_used)
        return self.budget_registry.get_or_create(session_id, "work", initial_used=initial_used)


class WorkLangGraphState(TypedDict, total=False):
    """Pure JSON-native LangGraph state compatible with `LangGraphSessionRunner` & `InMemorySaver`."""

    # Adapter-compatible entry fields (matching `make_default_work_initial_state`)
    session_id: str
    servers: list[dict[str, Any]]
    prompts: list[str]
    replies: list[str]
    step_index: int
    initial_prompt: str
    initial_prompt_received_at: str
    initial_model_calls: int

    # Canonical domain state (serialized pure JSON dicts)
    work_state: dict[str, Any]
    turn_counter: int
    wait_counter: int
    prepare_wait_count: int
    next_route: WorkRoute
    pending_delegate: dict[str, Any] | None
    pending_wait_call: dict[str, Any] | None
    pending_wait_kind: WaitKind | None
    pending_reply_text: str | None
    pending_reply_action: Literal["answer-user", "reject"] | None
    prepared_wait: dict[str, Any] | None

    # Last turn observability summary
    last_turn_id: str | None
    last_model_call_id: str | None
    last_decision_kind: str | None
    last_format_valid: bool | None
    last_executed: bool | None

    # Terminal completion fields (matching `stackhand.app.graph_adapter._parse_graph_output`)
    close_reason: CloseReason | None
    final_message: str | None
    final_speaker: Literal["assistant", "system"]
    assistant_reply_before_close: str | None
    step_name: str | None
    needs_reconciliation: bool


@runtime_checkable
class _WorkRuntimeProtocol(Protocol):
    """Structural protocol matching `stackhand.app.graph_adapter.SessionRuntimeContext` without circular import."""

    session_id: str
    server_repo: Any
    journal: Any

    async def emit_status(self, *args: Any, **kwargs: Any) -> int: ...

    async def emit_message(self, *args: Any, **kwargs: Any) -> tuple[str, int]: ...


def _extract_runtime(config: RunnableConfig | None) -> SessionRuntimeContext | None:
    if not isinstance(config, Mapping):
        return None
    configurable = config.get("configurable")
    if not isinstance(configurable, Mapping):
        return None
    runtime = configurable.get("runtime")
    if isinstance(runtime, _WorkRuntimeProtocol):
        return cast("SessionRuntimeContext", runtime)
    return None


def _extract_thread_id(state: Mapping[str, Any], config: RunnableConfig | None) -> str:
    raw_sid = state.get("session_id")
    if isinstance(raw_sid, str) and raw_sid.strip():
        return raw_sid
    if isinstance(config, Mapping):
        configurable = config.get("configurable")
        if isinstance(configurable, Mapping):
            tid = configurable.get("thread_id")
            if isinstance(tid, str) and tid.strip():
                return tid
    raise InvalidStateError("Work graph requires a non-empty 'session_id' or configurable 'thread_id'")


def _resolve_initial_prompt(state: Mapping[str, Any]) -> str:
    direct = state.get("initial_prompt")
    if isinstance(direct, str):
        return direct
    prompts = state.get("prompts")
    if isinstance(prompts, Sequence) and not isinstance(prompts, (str, bytes)) and len(prompts) > 0:
        first = prompts[0]
        if isinstance(first, str):
            return first
    raise InvalidStateError("Work graph start requires 'initial_prompt' or non-empty 'prompts'")


def _resolve_server_repo(
    deps: WorkGraphDeps,
    runtime: SessionRuntimeContext | None,
) -> ServerRepository | None:
    if deps.server_repo is not None:
        return deps.server_repo
    if runtime is not None:
        return runtime.server_repo
    return None


def _resolve_journal(
    deps: WorkGraphDeps,
    runtime: SessionRuntimeContext | None,
) -> JournalStore | None:
    if runtime is not None:
        return runtime.journal
    return deps.journal


def _resolve_parent_context(
    deps: WorkGraphDeps,
    runtime: SessionRuntimeContext | None,
) -> TelemetryParentContext | None:
    rt_ctx = extract_parent_context_from_runtime(runtime)
    if rt_ctx is not None:
        return rt_ctx
    return deps.parent_context


def _resolve_sinks_and_observer(
    deps: WorkGraphDeps,
    runtime: SessionRuntimeContext | None,
) -> tuple[
    TurnObserver | None,
    DispatchEventSink | None,
    AgentRunEventSink | None,
    RoleTurnEventSink | None,
]:
    journal = _resolve_journal(deps, runtime)
    observer = compose_turn_observers(make_journal_turn_observer(journal), deps.observer)
    event_sink = compose_dispatch_sinks(
        make_journal_dispatch_sink(journal, clock_fn=deps.effective_clock),
        deps.event_sink,
    )
    agent_sink = compose_agent_run_sinks(
        make_journal_agent_run_sink(journal, clock_fn=deps.effective_clock),
        deps.agent_run_sink,
    )
    turn_sink = compose_turn_event_sinks(
        make_journal_turn_event_sink(journal, clock_fn=deps.effective_clock),
        deps.turn_sink,
    )
    return observer, event_sink, agent_sink, turn_sink


def _resolve_server_resolver(
    deps: WorkGraphDeps,
    runtime: SessionRuntimeContext | None,
    ws: WorkGraphState,
) -> ServerResolverSource:
    if deps.server_resolver is not None:
        return deps.server_resolver
    if deps.server_repo is not None:
        return deps.server_repo
    if runtime is not None:
        return runtime.server_repo
    return ws.servers


def _resolve_delegate_runtime_target(
    deps: WorkGraphDeps,
    runtime: SessionRuntimeContext | None,
    target: ResolvedDelegateTarget,
) -> tuple[str, LocalAgentServerProjection, tuple[str, ...], HostReader, HostRuntimeContext]:
    """Resolve full projection, backend-only SSH credentials, `HostReader`, and `HostRuntimeContext`.

    Credentials stay strictly inside `Connection` / `HostReader` and NEVER enter LangGraph state,
    `ModelInput`, or `JournalStore`.
    """
    server_repo = _resolve_server_repo(deps, runtime)
    server_id = target.server_id
    if server_id is None and server_repo is not None:
        resolved_ref = server_repo.resolve_server_for_delegate(
            target.server_name,
            canonical_ip=target.ip,
        )
        server_id = resolved_ref.server_id

    tags: tuple[str, ...] = target.tags
    if deps.local_agent_projection_loader is not None:
        raw_proj = deps.local_agent_projection_loader(target)
        if isinstance(raw_proj, LocalAgentProjection):
            projection = project_local_agent_server(raw_proj)
            tags = raw_proj.tags
            server_id = server_id or raw_proj.server_id
        else:
            projection = project_local_agent_server(raw_proj)
            if not tags and isinstance(raw_proj, Mapping):
                raw_tags = raw_proj.get("tags")
                if isinstance(raw_tags, Sequence) and not isinstance(raw_tags, (str, bytes)):
                    tags = tuple(str(t) for t in raw_tags)
    elif server_repo is not None and server_id is not None:
        u01_proj = server_repo.get_local_agent_projection(server_id)
        projection = project_local_agent_server(u01_proj)
        tags = u01_proj.tags
    else:
        raise InvalidStateError(
            "Cannot resolve local_agent server projection without server_repo or "
            "local_agent_projection_loader"
        )

    effective_server_id = server_id or f"{target.server_name}@{target.ip}"
    effective_tags = tags if tags else ("host",)

    creds: TransportCredentials | ReplaySentinelCredentials | None = deps.transport_credentials
    if deps.host_reader_factory is not None:
        if creds is None and server_repo is not None and server_id is not None:
            try:
                loaded_creds = server_repo.get_transport_credentials(server_id)
            except (ServerError, KeyError, LookupError, ValueError):
                loaded_creds = None
            if loaded_creds is not None:
                if (
                    not is_replay_sentinel_credentials(loaded_creds)
                    and loaded_creds.ip != target.ip
                ):
                    raise InvalidStateError(
                        f"Transport credentials IP {loaded_creds.ip!r} disagrees with resolved target IP {target.ip!r}"
                    )
                creds = loaded_creds
        reader = deps.host_reader_factory(target, cast("TransportCredentials | None", creds))
    else:
        if is_replay_sentinel_credentials(creds):
            raise InvalidStateError(
                "ReplaySentinelCredentials cannot construct a live SSH Connection or HostReader"
            )
        if server_repo is not None and server_id is not None:
            creds = server_repo.get_transport_credentials(server_id)
            if creds.ip != target.ip:
                raise InvalidStateError(
                    f"Transport credentials IP {creds.ip!r} disagrees with resolved target IP {target.ip!r}"
                )
        if creds is None:
            raise InvalidStateError(
                "Cannot construct HostReader without ServerRepository credentials or host_reader_factory"
            )
        real_creds = cast(TransportCredentials, creds)
        if deps.connection_factory is not None:
            conn = deps.connection_factory(target, real_creds)
        else:
            if not deps.known_hosts:
                raise InvalidStateError(
                    "WorkGraphDeps.known_hosts is required to construct default SSH Connection"
                )
            conn = Connection(
                host=real_creds.ip,
                user=real_creds.user,
                private_key=real_creds.get_ssh_key(),
                known_hosts=deps.known_hosts,
                port=deps.ssh_port,
            )
        reader = HostReader(conn, retry_delay_s=deps.ssh_retry_delay_s)

    host_ctx = (
        deps.host_runtime_context_factory(target)
        if deps.host_runtime_context_factory is not None
        else HostRuntimeContext()
    )
    return effective_server_id, projection, effective_tags, reader, host_ctx


def _normalize_delegate_return(raw_result: DelegateReturn) -> tuple[str, HandleError | None]:
    if isinstance(raw_result, HandleError):
        return "", raw_result
    if isinstance(raw_result, str):
        return raw_result, None
    if isinstance(raw_result, Mapping):
        if "code" in raw_result and set(raw_result.keys()) <= {"code", "subcode", "comment", "example"}:
            return "", HandleError.model_validate(dict(raw_result))
        return dumps_model_json(dict(raw_result)), None
    raise TypeError(f"Unsupported DelegateHandler return type: {type(raw_result).__name__}")


def _closed_state_update(
    ws: WorkGraphState,
    *,
    reason: CloseReason,
    assistant_reply_before_close: str | None = None,
    step_name: str | None = None,
) -> dict[str, Any]:
    return {
        "work_state": work_state_to_dict(ws),
        "next_route": "end",
        "pending_delegate": None,
        "pending_wait_call": None,
        "pending_wait_kind": None,
        "pending_reply_text": None,
        "pending_reply_action": None,
        "prepared_wait": None,
        "close_reason": reason,
        "final_message": technical_message_for_close(reason),
        "final_speaker": "system",
        "assistant_reply_before_close": assistant_reply_before_close,
        "step_name": step_name or str(reason),
        "needs_reconciliation": False,
    }


def _handle_delegate_exception(
    exc: Exception,
    *,
    ws: WorkGraphState,
    pending: PendingDelegateCall,
    event_sink: DispatchEventSink | None,
    meta: TurnMetadata,
) -> dict[str, Any]:
    """Handle an unexpected delegation fault with secret redaction, `system.error`, and `internal_error` close."""
    safe_detail = str(redact_secrets(f"{type(exc).__name__}: {exc}"))
    if event_sink is not None:
        event_sink.on_system_error(
            session_id=ws.thread_id,
            role="orchestrator",
            turn_id=pending.turn_id,
            model_call_id=pending.model_call_id,
            step="execute:delegate",
            detail=safe_detail,
            exception_type=type(exc).__name__,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            call_id=pending.call_id,
            meta=meta,
        )
    ws.closed_reason = "internal_error"
    return _closed_state_update(ws, reason="internal_error", step_name="execute:delegate")


# ---------------------------------------------------------------------------
# Real LangGraph StateGraph Builder (A06 + A09)
# ---------------------------------------------------------------------------


def build_work_graph(deps: WorkGraphDeps) -> StateGraph[Any, Any, Any, Any]:
    """Build the canonical A06/A07/A08/A09 working-chat LangGraph ``StateGraph``.

    Returns an uncompiled ``StateGraph`` ready to plug directly into
    ``LangGraphSessionRunner(work_graph=build_work_graph(deps))`` or ``compile_work_graph(deps)``.
    """
    handle_dispatcher = LocalHandleDispatcher(
        handle_executor=deps.handle_executor,
        fixture_handle_overrides=deps.fixture_handle_overrides,
        type_a_handler=deps.type_a_handler,
        replay_handle_handler=deps.replay_handle_handler,
    )
    local_subgraph_deps = LocalAgentSubgraphDeps(
        turn_runner=deps.turn_runner,
        instruction=deps.resolved_local_agent_instruction,
        handle_catalog=deps.handle_catalog,
        handle_dispatcher=handle_dispatcher,
        budget_registry=deps.budget_registry,
        admission_factory=deps.admission_factory,
        journal=deps.journal,
        observer=deps.observer,
        event_sink=deps.event_sink,
        agent_run_sink=deps.agent_run_sink,
        turn_sink=deps.turn_sink,
        parent_context=deps.parent_context,
        env=deps.env,
        is_fixture=deps.is_fixture,
        fixture_ref=deps.fixture_ref,
        utc_now=deps.effective_clock,
        clock_fn=deps.effective_clock,
        id_factory=deps.id_factory,
        run_id_factory=deps.run_id_factory,
        turn_id_factory=deps.turn_id_factory,
        model_call_id_factory=deps.model_call_id_factory,
        call_id_factory=deps.call_id_factory,
        replay_handle_handler=deps.replay_handle_handler,
    )
    # Compiled with checkpointer=None so per-invocation calls inherit the parent InMemorySaver
    # under an isolated checkpoint namespace without leaking state across delegations.
    compiled_local_subgraph = compile_local_agent_subgraph(
        local_subgraph_deps,
        checkpointer=None,
        recursion_limit=deps.local_agent_recursion_limit,
    )

    async def init_session(
        state: WorkLangGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        session_id = _extract_thread_id(state, config)
        runtime = _extract_runtime(config)
        server_repo = _resolve_server_repo(deps, runtime)

        raw_ws = state.get("work_state")
        if isinstance(raw_ws, Mapping):
            ws = work_state_from_dict(raw_ws)
        else:
            initial_prompt = _resolve_initial_prompt(state)
            received_at = state.get("initial_prompt_received_at") or deps.effective_clock()
            if "servers" in state and state["servers"] is not None:
                raw_servers: Sequence[Any] = state["servers"]
            elif server_repo is not None:
                raw_servers = server_repo.list_orchestrator_projections()
            else:
                raw_servers = ()
            ws = WorkGraphState.start(
                thread_id=session_id,
                prompt=initial_prompt,
                received_at=received_at,
                servers=raw_servers,
            )

        seed_calls = state.get("initial_model_calls")
        if type(seed_calls) is int and seed_calls > 0 and ws.session_model_calls == 0:
            ws.session_model_calls = seed_calls

        # Ensure per-session budget exists and stays synchronized if pre-registered by caller/test.
        if deps.admission_factory is None:
            budget = deps.budget_registry.get_or_create(
                session_id,
                "work",
                initial_used=ws.session_model_calls,
            )
            ws.session_model_calls = budget.used

        prompts = list(state.get("prompts", []))
        if not prompts:
            prompts = [ws.initial_prompt]

        if ws.closed_reason is not None:
            return {
                "session_id": session_id,
                "servers": [s.to_wire_dict() for s in ws.servers],
                "prompts": prompts,
                "replies": list(state.get("replies", [])),
                "turn_counter": int(state.get("turn_counter", 0)),
                "wait_counter": int(state.get("wait_counter", 0)),
                "prepare_wait_count": int(state.get("prepare_wait_count", 0)),
                **_closed_state_update(ws, reason=ws.closed_reason, step_name="closed_guard"),
            }

        return {
            "session_id": session_id,
            "servers": [s.to_wire_dict() for s in ws.servers],
            "prompts": prompts,
            "replies": list(state.get("replies", [])),
            "work_state": work_state_to_dict(ws),
            "turn_counter": int(state.get("turn_counter", 0)),
            "wait_counter": int(state.get("wait_counter", 0)),
            "prepare_wait_count": int(state.get("prepare_wait_count", 0)),
            "next_route": "orchestrator_turn",
            "pending_delegate": None,
            "pending_wait_call": None,
            "pending_wait_kind": None,
            "pending_reply_text": None,
            "pending_reply_action": None,
            "prepared_wait": None,
            "close_reason": None,
            "final_message": None,
            "final_speaker": "system",
            "assistant_reply_before_close": None,
            "step_name": None,
            "needs_reconciliation": False,
        }

    async def orchestrator_turn(
        state: WorkLangGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        ws = work_state_from_dict(state["work_state"])
        if ws.closed_reason is not None:
            return _closed_state_update(ws, reason=ws.closed_reason, step_name="closed_guard")

        turn_no = int(state.get("turn_counter", 0)) + 1
        turn_id = deps.next_turn_id("orchestrator", turn_no)
        model_call_id = deps.next_model_call_id()
        runtime = _extract_runtime(config)

        if deps.emit_statuses and runtime is not None:
            await runtime.emit_status(
                "Обрабатываю запрос…",
                can_stop=True,
                code="thinking",
                turn_id=turn_id,
            )

        observer, event_sink, _, turn_sink = _resolve_sinks_and_observer(deps, runtime)
        parent_context = _resolve_parent_context(deps, runtime)
        server_resolver = _resolve_server_resolver(deps, runtime, ws)
        admission = deps.resolve_admission(ws.thread_id, initial_used=ws.session_model_calls)

        exec_result = await execute_role_turn(
            state=ws,
            instruction=deps.resolved_instruction,
            turn_runner=deps.turn_runner,
            admission=admission,
            session_id=ws.thread_id,
            turn_id=turn_id,
            model_call_id=model_call_id,
            call_id_factory=deps.call_id_factory,
            executor=None,
            server_resolver=server_resolver,
            observer=observer,
            event_sink=event_sink,
            turn_sink=turn_sink,
            parent_context=parent_context,
            node_name="orchestrator_turn",
            env=deps.env,
            is_fixture=deps.is_fixture,
            fixture_ref=deps.fixture_ref,
            utc_now=deps.effective_clock,
            clock_fn=deps.effective_clock,
        )

        decision = exec_result.decision
        base_update: dict[str, Any] = {
            "work_state": work_state_to_dict(ws),
            "turn_counter": turn_no,
            "last_turn_id": turn_id,
            "last_model_call_id": model_call_id,
            "last_decision_kind": decision.kind,
            "last_format_valid": decision.format_valid,
            "last_executed": decision.executed,
            "step_name": exec_result.step_name,
        }

        if decision.kind == "retry":
            return {
                **base_update,
                "next_route": "orchestrator_turn",
            }

        if decision.kind == "delegate":
            if (
                decision.call_id is None
                or decision.arguments is None
                or decision.delegate_target is None
            ):
                raise InvalidStateError("Admitted delegate decision missing call_id/arguments/target")
            inspection = (
                decision.inspection if isinstance(decision.inspection, ReplyInspection) else None
            )
            pending_delegate = PendingDelegateCall(
                call_id=decision.call_id,
                turn_id=turn_id,
                model_call_id=model_call_id,
                arguments=deepcopy(dict(decision.arguments)),
                target=decision.delegate_target,
                thinking=inspection.thinking if inspection is not None else None,
                raw_ollama_tool_calls=(
                    inspection.raw_ollama_tool_calls if inspection is not None else None
                ),
                local_tool_call_ids=(
                    dict(inspection.local_tool_call_id_map)
                    if inspection is not None and inspection.local_tool_call_id_map is not None
                    else None
                ),
                quota_deducted=decision.quota_deducted,
            )
            return {
                **base_update,
                "pending_delegate": pending_delegate_to_dict(pending_delegate),
                "next_route": "execute_delegate",
            }

        if decision.kind == "wait":
            if decision.wait_kind == "question":
                if decision.pending_wait_call is None:
                    raise InvalidStateError("Question wait decision missing pending_wait_call")
                return {
                    **base_update,
                    "pending_wait_kind": "question",
                    "pending_wait_call": pending_wait_call_to_dict(decision.pending_wait_call),
                    "pending_reply_text": None,
                    "pending_reply_action": None,
                    "next_route": "prepare_wait",
                }
            if decision.wait_kind == "prompt":
                reply_text = (
                    decision.delivered_reply.text
                    if decision.delivered_reply is not None
                    else decision.result_content
                )
                reply_action = (
                    decision.delivered_reply.action_name
                    if decision.delivered_reply is not None
                    else None
                )
                return {
                    **base_update,
                    "pending_wait_kind": "prompt",
                    "pending_wait_call": None,
                    "pending_reply_text": reply_text,
                    "pending_reply_action": reply_action,
                    "next_route": "prepare_wait",
                }
            raise InvalidStateError(f"Unsupported work wait_kind: {decision.wait_kind!r}")

        if decision.kind == "close":
            reason: CloseReason = decision.close_reason or "internal_error"
            assistant_reply: str | None = None
            if reason == "answer_limit":
                assistant_reply = (
                    decision.delivered_reply.text
                    if decision.delivered_reply is not None
                    else decision.result_content
                )
            return {
                **base_update,
                **_closed_state_update(
                    ws,
                    reason=reason,
                    assistant_reply_before_close=assistant_reply,
                    step_name=exec_result.step_name or str(reason),
                ),
            }

        raise InvalidStateError(
            f"Unexpected orchestrator DispatchDecision.kind: {decision.kind!r}"
        )

    async def execute_delegate(
        state: WorkLangGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        ws = work_state_from_dict(state["work_state"])
        if ws.closed_reason is not None:
            return _closed_state_update(ws, reason=ws.closed_reason, step_name="closed_guard")

        pending = pending_delegate_from_dict(state.get("pending_delegate"))
        if pending is None:
            raise InvalidStateError("execute_delegate entered without pending_delegate")

        runtime = _extract_runtime(config)
        journal = _resolve_journal(deps, runtime)
        observer, event_sink, agent_run_sink, turn_sink = _resolve_sinks_and_observer(deps, runtime)
        parent_context = _resolve_parent_context(deps, runtime)
        delegate_started_mono_ns = time.monotonic_ns()

        if deps.emit_statuses and runtime is not None:
            await runtime.emit_status(
                f"Опрашиваю сервер {pending.target.server_name}…",
                can_stop=True,
                code="delegating",
                turn_id=pending.turn_id,
            )

        def _make_delegate_meta(resolved_server_id: str | None = None) -> TurnMetadata:
            return TurnMetadata(
                session_id=ws.thread_id,
                turn_id=pending.turn_id,
                model_call_id=pending.model_call_id,
                server_id=pending.target.server_id or resolved_server_id,
                ts=deps.effective_clock() if (event_sink is not None or journal is not None) else None,
                is_fixture=deps.is_fixture,
                fixture_ref=deps.fixture_ref,
                parent_context=parent_context,
            )

        # Path A: Explicit custom DelegateHandler override (A-03 unit/dialog tests).
        if deps.delegate_handler is not None:
            req = DelegateRequest(
                session_id=ws.thread_id,
                turn_id=pending.turn_id,
                model_call_id=pending.model_call_id,
                call_id=pending.call_id,
                server_name=pending.target.server_name,
                prompt=pending.target.delegation_prompt,
                raw_prompt=pending.target.raw_prompt,
                target=pending.target,
                runtime=runtime,
            )
            try:
                maybe_result = deps.delegate_handler(req)
                raw_result = (
                    await maybe_result if inspect.isawaitable(maybe_result) else maybe_result
                )
                result_content, handle_error = _normalize_delegate_return(raw_result)
            except asyncio.CancelledError:
                raise
            except JournalStorageError:
                raise
            except Exception as exc:
                if is_replay_propagating_exception(exc):
                    raise
                return _handle_delegate_exception(
                    exc,
                    ws=ws,
                    pending=pending,
                    event_sink=event_sink,
                    meta=_make_delegate_meta(),
                )

            decision = pending.to_dispatch_decision(ws.consecutive_failures)
            apply_delegate_result(
                ws,
                decision,
                result_content=result_content,
                error=handle_error,
                event_sink=event_sink,
                meta=_make_delegate_meta(),
                duration_ns=max(0, time.monotonic_ns() - delegate_started_mono_ns),
            )
            return {
                "work_state": work_state_to_dict(ws),
                "pending_delegate": None,
                "next_route": "orchestrator_turn",
            }

        # Path B: Real A-04 delegation (SSH pre-check via HostReader.before_delegate -> per-invocation subgraph).
        resolved_server_id_for_meta: str | None = None
        try:
            (
                server_id,
                server_projection,
                server_tags,
                reader,
                host_context,
            ) = _resolve_delegate_runtime_target(deps, runtime, pending.target)
            resolved_server_id_for_meta = server_id

            # 1. Verify SSH connectivity ONLY before every local-agent launch (2 attempts, 5s pause, 0 sudo).
            ssh_exc: TransportFailure | None = None
            with collect_ssh_attempts_compat() as ssh_attempts:
                try:
                    await reader.before_delegate(timeout_s=deps.ssh_check_timeout_s)
                except TransportFailure as exc_ssh:
                    ssh_exc = exc_ssh
            if ssh_attempts:
                emit_ssh_attempts_to_sink(
                    turn_sink,
                    ssh_attempts,
                    scope_kind="session",
                    scope_id=ws.thread_id,
                    run_id=None,
                    call_id=pending.call_id,
                    turn_id=pending.turn_id,
                    ts=deps.effective_clock() if turn_sink is not None else None,
                    parent_context=parent_context,
                )
            if ssh_exc is not None:
                # Pre-launch SSH failure: return HandleError(infra) on parent delegate, ZERO agent.started!
                decision = pending.to_dispatch_decision(ws.consecutive_failures)
                apply_delegate_result(
                    ws,
                    decision,
                    result_content="",
                    error=ssh_exc.error,
                    event_sink=event_sink,
                    meta=_make_delegate_meta(server_id),
                    duration_ns=max(0, time.monotonic_ns() - delegate_started_mono_ns),
                )
                return {
                    "work_state": work_state_to_dict(ws),
                    "pending_delegate": None,
                    "next_route": "orchestrator_turn",
                }

            # 2. SSH succeeded -> launch per-invocation local_agent LangGraph subgraph (fresh memory, 20 reads).
            run_id = deps.next_run_id()
            admission = deps.resolve_admission(ws.thread_id, initial_used=ws.session_model_calls)
            exec_ctx = LocalAgentExecutionContext(
                reader=reader,
                host_context=host_context,
                admission=admission,
                observer=observer,
                event_sink=event_sink,
                agent_run_sink=agent_run_sink,
                turn_sink=turn_sink,
                parent_context=parent_context,
                handle_dispatcher=handle_dispatcher,
            )
            base_configurable = (
                dict(config.get("configurable", {})) if isinstance(config, Mapping) else {}
            )
            base_configurable[LOCAL_AGENT_EXEC_CONFIG_KEY] = exec_ctx
            sub_config: dict[str, Any] = dict(config) if isinstance(config, Mapping) else {}
            sub_config["configurable"] = base_configurable
            sub_config["recursion_limit"] = max(
                int(sub_config.get("recursion_limit", 25)),
                deps.local_agent_recursion_limit,
            )
            sub_input: dict[str, Any] = {
                "session_id": ws.thread_id,
                "run_id": run_id,
                "parent_call_id": pending.call_id,
                "parent_turn_id": pending.turn_id,
                "server_id": server_id,
                "server_name": pending.target.server_name,
                "delegation_prompt": pending.target.delegation_prompt,
                "server_projection": server_projection.to_wire_dict(),
                "server_tags": list(server_tags),
                "session_model_calls": ws.session_model_calls,
                "consecutive_invalid": ws.consecutive_failures.consecutive_invalid,
                "consecutive_quota_refusal": ws.consecutive_failures.consecutive_quota_refusal,
            }
            raw_sub_output = await compiled_local_subgraph.ainvoke(sub_input, config=sub_config)
            run_result = parse_local_agent_output(raw_sub_output)
        except asyncio.CancelledError:
            raise
        except JournalStorageError:
            raise
        except Exception as exc:
            if is_replay_propagating_exception(exc):
                raise
            return _handle_delegate_exception(
                exc,
                ws=ws,
                pending=pending,
                event_sink=event_sink,
                meta=_make_delegate_meta(resolved_server_id_for_meta),
            )

        # 3. Sync shared session counters (POST ceiling 100 & consecutive failure streaks) back to parent.
        ws.session_model_calls = run_result.session_model_calls
        ws.consecutive_failures = run_result.consecutive_failures

        # 4. Propagate terminal session closure from subgraph (model_limit, tool_limit, internal_error).
        if run_result.outcome == "closed":
            close_reason: CloseReason = run_result.close_reason or "internal_error"
            ws.closed_reason = close_reason
            if journal is not None:
                journal.record_dispatch_validation(
                    scope_kind="session",
                    scope_id=ws.thread_id,
                    model_call_id=pending.model_call_id,
                    format_valid=True,
                    fmt_json=True,
                    fmt_schema=True,
                    executed=True,
                    first_problem=None,
                    linked_event_id=None,
                    ts=deps.effective_clock(),
                )
            # Close the interrupted parent `delegate` TOOL span WITHOUT fabricating tool.finished (O-03-T11).
            # Under `SessionManager` (`runtime is not None`), defer closure to `journal.close_session(...)`
            # so `session.closed` stamps `stackhand.closed_event_id == session_closed_event_id`.
            if turn_sink is not None:
                if runtime is None:
                    turn_sink.on_close_interrupted_tool_span(
                        scope_kind="session",
                        scope_id=ws.thread_id,
                        run_id=None,
                        call_id=pending.call_id,
                        close_reason=close_reason,
                        closed_event_id=None,
                    )
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=ws.thread_id,
                    scope="work",
                    role="orchestrator",
                    turn_id=pending.turn_id,
                    run_id=None,
                    call_id=pending.call_id,
                    phase="applied",
                    field_name="closed_reason",
                    before_safe={"closed_reason": None},
                    after_safe={"closed_reason": close_reason},
                    next_node="end",
                    transition_reason=f"delegate_subgraph_{close_reason}",
                    close_reason=close_reason,
                    ts=deps.effective_clock(),
                    parent_context=parent_context,
                )
            return {
                **_closed_state_update(
                    ws,
                    reason=close_reason,
                    step_name=run_result.step_name or str(close_reason),
                ),
                "last_turn_id": run_result.last_turn_id or state.get("last_turn_id"),
                "last_model_call_id": run_result.last_model_call_id or state.get("last_model_call_id"),
                "last_decision_kind": "close",
                "last_format_valid": run_result.last_format_valid,
                "last_executed": False,
            }

        # 5. Bind single answer/escalate outcome back to original parent delegate tool_call_id.
        tool_content, finished_payload = format_delegate_outcome(run_result)
        decision = pending.to_dispatch_decision(ws.consecutive_failures)
        apply_delegate_result(
            ws,
            decision,
            result_content=tool_content,
            result_payload=finished_payload,
            event_sink=event_sink,
            meta=_make_delegate_meta(resolved_server_id_for_meta),
            duration_ns=max(0, time.monotonic_ns() - delegate_started_mono_ns),
        )
        return {
            "work_state": work_state_to_dict(ws),
            "pending_delegate": None,
            "next_route": "orchestrator_turn",
        }

    async def prepare_wait(
        state: WorkLangGraphState,
        config: RunnableConfig | None = None,
    ) -> dict[str, Any]:
        """Dedicated pre-wait node: persists role, wait kind, fresh `wait_id`, and display payload.

        Strictly separated from `interrupt()` so `Command(resume=...)` never re-runs this node,
        never regenerates `wait_id`, never duplicates question/reply publication, and never
        re-deducts any quota.
        """
        ws = work_state_from_dict(state["work_state"])
        if ws.closed_reason is not None:
            return _closed_state_update(ws, reason=ws.closed_reason, step_name="closed_guard")

        wait_kind = state.get("pending_wait_kind")
        if wait_kind not in ("question", "prompt"):
            raise InvalidStateError(f"prepare_wait requires wait_kind in ('question','prompt'), got {wait_kind!r}")

        wait_counter = int(state.get("wait_counter", 0)) + 1
        prepare_wait_count = int(state.get("prepare_wait_count", 0)) + 1
        wait_id = deps.next_wait_id(ws.thread_id, wait_kind, wait_counter)

        if wait_kind == "question":
            pending_call = pending_wait_call_from_dict(state.get("pending_wait_call"))
            if pending_call is None:
                raise InvalidStateError("prepare_wait(question) missing pending_wait_call")
            question_text = str(pending_call.arguments["question"])
            payload: dict[str, Any] = {
                "kind": "question",
                "wait_id": wait_id,
                "text": question_text,
                "options": [],
                "role": "orchestrator",
            }
            next_route: WorkRoute = "wait_question"
        else:
            payload = {
                "kind": "prompt",
                "wait_id": wait_id,
                "role": "orchestrator",
            }
            reply_text = state.get("pending_reply_text")
            if isinstance(reply_text, str) and reply_text:
                payload["reply_text"] = reply_text
                payload["speaker"] = "assistant"
            next_route = "wait_prompt"

        before_wait = (
            {"open": True, "wait_id": ws.wait.wait_id, "wait_kind": ws.wait.wait_kind}
            if ws.wait is not None
            else {"open": False, "wait_id": None}
        )
        prepared = WaitState(
            wait_kind=wait_kind,
            wait_target_role="orchestrator",
            wait_id=wait_id,
            wait_payload=payload,
        )
        ws.wait = prepared
        if deps.on_prepare_wait is not None:
            deps.on_prepare_wait(prepared)

        runtime = _extract_runtime(config)
        _, _, _, turn_sink = _resolve_sinks_and_observer(deps, runtime)
        if turn_sink is not None:
            turn_sink.on_state_write(
                scope_kind="session",
                scope_id=ws.thread_id,
                scope="work",
                role="orchestrator",
                turn_id=state.get("last_turn_id") or f"wait:{wait_id}",
                phase="applied",
                field_name="wait",
                before_safe=before_wait,
                after_safe={"open": True, "wait_id": wait_id, "wait_kind": wait_kind},
                next_node=next_route,
                transition_reason=f"prepare_wait_{wait_kind}",
                wait_id=wait_id,
                ts=deps.effective_clock(),
                parent_context=_resolve_parent_context(deps, runtime),
            )

        return {
            "work_state": work_state_to_dict(ws),
            "wait_counter": wait_counter,
            "prepare_wait_count": prepare_wait_count,
            "prepared_wait": wait_state_to_dict(prepared),
            "pending_reply_text": None,
            "pending_reply_action": None,
            "next_route": next_route,
        }

    async def wait_question(
        state: WorkLangGraphState,
        config: RunnableConfig | None = None,
    ) -> dict[str, Any]:
        """Pure `interrupt()` node for `ask-user`: reads prepared payload only; resumes once."""
        prepared = wait_state_from_dict(state.get("prepared_wait"))
        if prepared is None or prepared.wait_kind != "question":
            raise InvalidStateError("wait_question entered without prepared question wait")

        resume_payload = interrupt(deepcopy(dict(prepared.wait_payload)))

        ws = work_state_from_dict(state["work_state"])
        if ws.closed_reason is not None:
            return _closed_state_update(ws, reason=ws.closed_reason, step_name="closed_guard")

        if not isinstance(resume_payload, Mapping):
            raise InvalidStateError(
                f"wait_question resume payload must be a mapping, got {type(resume_payload).__name__}"
            )
        runtime = _extract_runtime(config)
        _, _, _, turn_sink = _resolve_sinks_and_observer(deps, runtime)
        parent_context = _resolve_parent_context(deps, runtime)
        input_type = str(resume_payload.get("type", "reply"))
        if input_type == "stop":
            ws.wait = None
            ws.closed_reason = "stopped"
            if turn_sink is not None:
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=ws.thread_id,
                    scope="work",
                    role="orchestrator",
                    turn_id=state.get("last_turn_id") or f"wait:{prepared.wait_id}",
                    phase="applied",
                    field_name="closed_reason",
                    before_safe={"closed_reason": None, "wait_id": prepared.wait_id},
                    after_safe={"closed_reason": "stopped", "wait_id": None},
                    next_node="end",
                    transition_reason="user_stop",
                    wait_id=prepared.wait_id,
                    close_reason="stopped",
                    ts=deps.effective_clock(),
                    parent_context=parent_context,
                )
            return _closed_state_update(ws, reason="stopped", step_name="user_stop")
        if input_type != "reply":
            raise InvalidStateError(f"wait_question expects input type 'reply', got {input_type!r}")
        if "wait_id" in resume_payload and resume_payload["wait_id"] != prepared.wait_id:
            raise InvalidStateError(
                f"Stale wait_id on wait_question: expected {prepared.wait_id!r}, "
                f"got {resume_payload['wait_id']!r}"
            )

        raw_text = resume_payload.get("text")
        if not isinstance(raw_text, str):
            raise InvalidStateError("wait_question reply requires string 'text'")

        pending_call = pending_wait_call_from_dict(state.get("pending_wait_call"))
        if pending_call is None:
            raise InvalidStateError("wait_question resume missing pending_wait_call")

        received_at = resume_payload.get("received_at") or deps.effective_clock()
        apply_wait_resolution(
            ws,
            pending_call,
            text=raw_text,
            received_at=received_at,
        )
        if turn_sink is not None:
            turn_sink.on_state_write(
                scope_kind="session",
                scope_id=ws.thread_id,
                scope="work",
                role="orchestrator",
                turn_id=state.get("last_turn_id") or f"wait:{prepared.wait_id}",
                call_id=pending_call.call_id,
                phase="applied",
                field_name="wait",
                before_safe={"open": True, "wait_id": prepared.wait_id, "wait_kind": "question"},
                after_safe={"open": False, "wait_id": None, "history_length": len(ws.history)},
                next_node="orchestrator_turn",
                transition_reason="question_reply_received",
                wait_id=prepared.wait_id,
                ts=deps.effective_clock(),
                parent_context=parent_context,
            )
        replies = list(state.get("replies", []))
        replies.append(raw_text)
        return {
            "work_state": work_state_to_dict(ws),
            "replies": replies,
            "prepared_wait": None,
            "pending_wait_call": None,
            "pending_wait_kind": None,
            "next_route": "orchestrator_turn",
        }

    async def wait_prompt(
        state: WorkLangGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        """Pure `interrupt()` node for next engineer `prompt`: refreshes servers in place on resume."""
        prepared = wait_state_from_dict(state.get("prepared_wait"))
        if prepared is None or prepared.wait_kind != "prompt":
            raise InvalidStateError("wait_prompt entered without prepared prompt wait")

        resume_payload = interrupt(deepcopy(dict(prepared.wait_payload)))

        ws = work_state_from_dict(state["work_state"])
        if ws.closed_reason is not None:
            return _closed_state_update(ws, reason=ws.closed_reason, step_name="closed_guard")

        if not isinstance(resume_payload, Mapping):
            raise InvalidStateError(
                f"wait_prompt resume payload must be a mapping, got {type(resume_payload).__name__}"
            )
        runtime = _extract_runtime(config)
        _, _, _, turn_sink = _resolve_sinks_and_observer(deps, runtime)
        parent_context = _resolve_parent_context(deps, runtime)
        input_type = str(resume_payload.get("type", "prompt"))
        if input_type == "stop":
            ws.wait = None
            ws.closed_reason = "stopped"
            if turn_sink is not None:
                turn_sink.on_state_write(
                    scope_kind="session",
                    scope_id=ws.thread_id,
                    scope="work",
                    role="orchestrator",
                    turn_id=state.get("last_turn_id") or f"wait:{prepared.wait_id}",
                    phase="applied",
                    field_name="closed_reason",
                    before_safe={"closed_reason": None, "wait_id": prepared.wait_id},
                    after_safe={"closed_reason": "stopped", "wait_id": None},
                    next_node="end",
                    transition_reason="user_stop",
                    wait_id=prepared.wait_id,
                    close_reason="stopped",
                    ts=deps.effective_clock(),
                    parent_context=parent_context,
                )
            return _closed_state_update(ws, reason="stopped", step_name="user_stop")
        if input_type != "prompt":
            raise InvalidStateError(f"wait_prompt expects input type 'prompt', got {input_type!r}")
        if "wait_id" in resume_payload and resume_payload["wait_id"] != prepared.wait_id:
            raise InvalidStateError(
                f"Stale wait_id on wait_prompt: expected {prepared.wait_id!r}, "
                f"got {resume_payload['wait_id']!r}"
            )

        raw_text = resume_payload.get("text")
        if not isinstance(raw_text, str):
            raise InvalidStateError("wait_prompt resume requires string 'text'")

        received_at = resume_payload.get("received_at") or deps.effective_clock()
        server_repo = _resolve_server_repo(deps, runtime)
        before_server_count = len(ws.servers)
        if "servers" in resume_payload and resume_payload["servers"] is not None:
            refreshed_servers: Sequence[Any] = resume_payload["servers"]
        elif server_repo is not None:
            refreshed_servers = server_repo.list_orchestrator_projections()
        else:
            refreshed_servers = ws.servers

        ws.update_for_new_prompt(
            text=raw_text,
            received_at=received_at,
            servers=refreshed_servers,
        )
        if turn_sink is not None:
            turn_sink.on_state_write(
                scope_kind="session",
                scope_id=ws.thread_id,
                scope="work",
                role="orchestrator",
                turn_id=state.get("last_turn_id") or f"wait:{prepared.wait_id}",
                phase="applied",
                field_name="wait",
                before_safe={
                    "open": True,
                    "wait_id": prepared.wait_id,
                    "wait_kind": "prompt",
                    "servers_count": before_server_count,
                },
                after_safe={
                    "open": False,
                    "wait_id": None,
                    "servers_count": len(ws.servers),
                    "history_length": len(ws.history),
                },
                next_node="orchestrator_turn",
                transition_reason="new_prompt_received",
                wait_id=prepared.wait_id,
                ts=deps.effective_clock(),
                parent_context=parent_context,
            )
        prompts = list(state.get("prompts", []))
        prompts.append(raw_text)
        return {
            "work_state": work_state_to_dict(ws),
            "prompts": prompts,
            "servers": [s.to_wire_dict() for s in ws.servers],
            "prepared_wait": None,
            "pending_wait_call": None,
            "pending_wait_kind": None,
            "next_route": "orchestrator_turn",
        }

    def _route(state: WorkLangGraphState) -> str:
        nxt = state.get("next_route", "end")
        return END if nxt == "end" else nxt

    graph = StateGraph(WorkLangGraphState)
    graph.add_node("init_session", init_session)
    graph.add_node("orchestrator_turn", orchestrator_turn)
    graph.add_node("execute_delegate", execute_delegate)
    graph.add_node("prepare_wait", prepare_wait)
    graph.add_node("wait_question", wait_question)
    graph.add_node("wait_prompt", wait_prompt)

    graph.add_edge(START, "init_session")
    graph.add_conditional_edges(
        "init_session",
        _route,
        {"orchestrator_turn": "orchestrator_turn", END: END},
    )
    graph.add_conditional_edges(
        "orchestrator_turn",
        _route,
        {
            "orchestrator_turn": "orchestrator_turn",
            "execute_delegate": "execute_delegate",
            "prepare_wait": "prepare_wait",
            END: END,
        },
    )
    graph.add_conditional_edges(
        "execute_delegate",
        _route,
        {"orchestrator_turn": "orchestrator_turn", END: END},
    )
    graph.add_conditional_edges(
        "prepare_wait",
        _route,
        {"wait_question": "wait_question", "wait_prompt": "wait_prompt", END: END},
    )
    graph.add_conditional_edges(
        "wait_question",
        _route,
        {"orchestrator_turn": "orchestrator_turn", END: END},
    )
    graph.add_conditional_edges(
        "wait_prompt",
        _route,
        {"orchestrator_turn": "orchestrator_turn", END: END},
    )
    return graph


def compile_work_graph(
    deps: WorkGraphDeps,
    *,
    checkpointer: InMemorySaver | None = None,
    recursion_limit: int = DEFAULT_WORK_RECURSION_LIMIT,
) -> Any:
    """Compile the working-chat LangGraph ``StateGraph`` with an in-process ``InMemorySaver``."""
    cp = checkpointer if checkpointer is not None else InMemorySaver()
    compiled = build_work_graph(deps).compile(checkpointer=cp)
    return compiled.with_config({"recursion_limit": recursion_limit})


# ---------------------------------------------------------------------------
# O-04 Replay Seam: Seed Work Graph at `prepare_wait` -> `wait_prompt` (04.2)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SeededWaitPromptSnapshot:
    """Verified checkpoint state seeded into a fresh ``InMemorySaver`` at ``wait_prompt`` (04.2)."""

    next_nodes: tuple[str, ...]
    wait_kind: WaitKind
    wait_id: str
    quotas: OrchestratorQuotas
    history_len: int
    session_model_calls: int
    delivered_final_replies: int
    state_values: dict[str, Any]
    interrupts: tuple[Any, ...] = ()


def _normalize_wait_prompt_snapshot_state(
    snapshot_state: WorkLangGraphState | Mapping[str, Any],
    *,
    expected_wait_id: str | None = None,
) -> tuple[dict[str, Any], WorkGraphState]:
    """Validate and normalize a full ``WorkLangGraphState`` dict or raw ``work_state`` dict for seeding."""
    if not isinstance(snapshot_state, Mapping):
        raise TypeError(
            f"snapshot_state must be a mapping, got {type(snapshot_state).__name__}."
        )

    if "work_state" in snapshot_state:
        raw_ws = snapshot_state["work_state"]
        if not isinstance(raw_ws, Mapping):
            raise ValueError(
                f"snapshot_state['work_state'] must be a mapping, got {type(raw_ws).__name__}."
            )
        try:
            ws = work_state_from_dict(raw_ws)
        except (KeyError, TypeError, ValueError, InvalidStateError) as exc:
            raise ValueError(f"Invalid work_state in snapshot_state: {exc}") from exc
        normalized: dict[str, Any] = deepcopy(dict(snapshot_state))
        normalized["work_state"] = work_state_to_dict(ws)
    else:
        try:
            ws = work_state_from_dict(snapshot_state)
        except (KeyError, TypeError, ValueError, InvalidStateError) as exc:
            raise ValueError(f"Invalid raw work_state snapshot: {exc}") from exc
        normalized = {
            "work_state": work_state_to_dict(ws),
            "next_route": "wait_prompt",
            "prepared_wait": wait_state_to_dict(ws.wait),
        }

    if ws.closed_reason is not None:
        raise ValueError(
            f"Cannot seed closed work graph at wait_prompt (closed_reason={ws.closed_reason!r})."
        )
    if ws.wait is None:
        raise ValueError(
            "Cannot seed work graph at wait_prompt: work_state.wait is missing."
        )
    if ws.wait.wait_kind != "prompt":
        raise ValueError(
            f"Cannot seed work graph at wait_prompt: expected wait_kind='prompt', "
            f"got {ws.wait.wait_kind!r}."
        )
    if not isinstance(ws.wait.wait_id, str) or not ws.wait.wait_id.strip():
        raise ValueError(
            "Cannot seed work graph at wait_prompt: wait.wait_id must be a non-empty string."
        )
    if expected_wait_id is not None and ws.wait.wait_id != expected_wait_id:
        raise ValueError(
            f"Seeded wait_id mismatch: expected {expected_wait_id!r}, got {ws.wait.wait_id!r}."
        )

    raw_prepared = normalized.get("prepared_wait")
    if raw_prepared is not None:
        if not isinstance(raw_prepared, Mapping):
            raise ValueError("snapshot_state['prepared_wait'] must be a mapping or None.")
        try:
            prepared = wait_state_from_dict(raw_prepared)
        except (KeyError, TypeError, ValueError, InvalidStateError) as exc:
            raise ValueError(f"Invalid prepared_wait in snapshot_state: {exc}") from exc
        if prepared is None or prepared.wait_kind != "prompt":
            raise ValueError(
                f"Cannot seed work graph at wait_prompt: prepared_wait has wait_kind="
                f"{prepared.wait_kind if prepared is not None else None!r}."
            )
        if prepared.wait_id != ws.wait.wait_id:
            raise ValueError(
                f"prepared_wait.wait_id {prepared.wait_id!r} disagrees with "
                f"work_state.wait.wait_id {ws.wait.wait_id!r}."
            )
    else:
        normalized["prepared_wait"] = wait_state_to_dict(ws.wait)

    raw_next_route = normalized.get("next_route")
    if raw_next_route is None:
        normalized["next_route"] = "wait_prompt"
    elif raw_next_route not in ("wait_prompt", "wait_question", "end"):
        raise ValueError(
            f"Cannot seed work graph at prepare_wait with next_route={raw_next_route!r}; "
            "expected 'wait_prompt'."
        )

    prompts = [ws.initial_prompt] + [
        ev.text for ev in ws.history if isinstance(ev, SubsequentPromptEvent)
    ]
    replies = [ev.text for ev in ws.history if isinstance(ev, WaitResolutionEvent)]
    normalized.setdefault("session_id", ws.thread_id)
    normalized.setdefault("servers", [s.to_wire_dict() for s in ws.servers])
    normalized.setdefault("prompts", prompts)
    normalized.setdefault("replies", replies)
    normalized.setdefault("turn_counter", 0)
    normalized.setdefault("wait_counter", 1)
    normalized.setdefault("prepare_wait_count", 1)
    if not isinstance(normalized.get("last_turn_id"), str) or not str(normalized["last_turn_id"]).strip():
        normalized["last_turn_id"] = f"wait:{ws.wait.wait_id}"
    normalized.setdefault("pending_delegate", None)
    normalized.setdefault("pending_wait_call", None)
    normalized.setdefault("pending_wait_kind", None)
    normalized.setdefault("pending_reply_text", None)
    normalized.setdefault("pending_reply_action", None)
    normalized.setdefault("close_reason", None)
    normalized.setdefault("final_message", None)
    normalized.setdefault("final_speaker", "system")
    normalized.setdefault("assistant_reply_before_close", None)
    normalized.setdefault("step_name", None)
    normalized.setdefault("needs_reconciliation", False)
    return normalized, ws


async def seed_work_graph_at_wait_prompt(
    graph: Any,
    config: Mapping[str, Any],
    snapshot_state: WorkLangGraphState | Mapping[str, Any],
    *,
    expected_wait_id: str | None = None,
    enter_interrupt: bool = False,
) -> SeededWaitPromptSnapshot:
    """Seed a clean ``InMemorySaver`` work graph directly at ``prepare_wait`` -> ``wait_prompt`` (04.2).

    Mechanics verified on pinned ``langgraph==1.3.1``:
    - ``await graph.aupdate_state(config, normalized_state, as_node="prepare_wait")`` writes the
      snapshot into the checkpointer with ``snapshot.next == ("wait_prompt",)`` and zero model calls.
    - Calling ``await graph.ainvoke(Command(resume=resume_payload), config=config)`` directly after
      seeding enters ``wait_prompt``, delivers ``resume_payload`` out of ``interrupt(...)`` without
      re-running ``prepare_wait`` or any prior prompt turns, and preserves all quotas & history.
    - Passing ``enter_interrupt=True`` additionally runs ``await graph.ainvoke(None, config=config)``
      (0 model calls) so ``wait_prompt`` pauses inside ``interrupt(...)`` and populates
      ``snapshot.interrupts`` before ``Command(resume=...)`` is sent.
    """
    if not isinstance(config, Mapping):
        raise TypeError(f"config must be a mapping, got {type(config).__name__}.")
    configurable = config.get("configurable")
    if not isinstance(configurable, Mapping) or not isinstance(configurable.get("thread_id"), str) or not str(configurable.get("thread_id")).strip():
        raise ValueError("seed_work_graph_at_wait_prompt requires config['configurable']['thread_id'].")

    normalized, expected_ws = _normalize_wait_prompt_snapshot_state(
        snapshot_state,
        expected_wait_id=expected_wait_id,
    )
    cfg = dict(config)
    await graph.aupdate_state(cfg, normalized, as_node="prepare_wait")

    pre_snap = await graph.aget_state(cfg)
    pre_next = tuple(str(node) for node in (getattr(pre_snap, "next", ()) or ()))
    if pre_next != ("wait_prompt",):
        raise ValueError(
            f"Seeded work graph did not route to ('wait_prompt',); got next={pre_next!r}."
        )

    if enter_interrupt:
        await graph.ainvoke(None, config=cfg)

    snap = await graph.aget_state(cfg)
    next_nodes = tuple(str(node) for node in (getattr(snap, "next", ()) or ()))
    if next_nodes != ("wait_prompt",):
        raise ValueError(
            f"Seeded work graph is not parked at ('wait_prompt',); got next={next_nodes!r}."
        )

    values = deepcopy(dict(getattr(snap, "values", {}) or {}))
    seeded_raw_ws = values.get("work_state")
    if seeded_raw_ws is None or not isinstance(seeded_raw_ws, Mapping):
        raise ValueError("Seeded work graph snapshot is missing 'work_state'.")
    seeded_ws = work_state_from_dict(seeded_raw_ws)
    if seeded_ws.wait is None or seeded_ws.wait.wait_kind != "prompt":
        raise ValueError(
            f"Seeded work graph snapshot must have wait_kind='prompt', got {seeded_ws.wait!r}."
        )
    if not seeded_ws.wait.wait_id.strip():
        raise ValueError("Seeded work graph snapshot has an empty wait_id.")
    if expected_wait_id is not None and seeded_ws.wait.wait_id != expected_wait_id:
        raise ValueError(
            f"Seeded work graph wait_id mismatch: expected {expected_wait_id!r}, "
            f"got {seeded_ws.wait.wait_id!r}."
        )
    if (
        seeded_ws.quotas != expected_ws.quotas
        or len(seeded_ws.history) != len(expected_ws.history)
        or seeded_ws.session_model_calls != expected_ws.session_model_calls
    ):
        raise ValueError(
            "Seeded work graph snapshot failed integrity check for quotas, history, or model call count."
        )

    interrupts = tuple(getattr(snap, "interrupts", ()) or ())
    return SeededWaitPromptSnapshot(
        next_nodes=next_nodes,
        wait_kind=seeded_ws.wait.wait_kind,
        wait_id=seeded_ws.wait.wait_id,
        quotas=deepcopy(seeded_ws.quotas),
        history_len=len(seeded_ws.history),
        session_model_calls=seeded_ws.session_model_calls,
        delivered_final_replies=seeded_ws.quotas.delivered_final_replies,
        state_values=values,
        interrupts=interrupts,
    )


__all__ = [
    "DEFAULT_WORK_RECURSION_LIMIT",
    "DelegateHandler",
    "DelegateRequest",
    "DelegateReturn",
    "HandleReplayCallContext",
    "PendingDelegateCall",
    "ReplayHandleHandler",
    "SeededWaitPromptSnapshot",
    "WorkGraphDeps",
    "WorkLangGraphState",
    "WorkRoute",
    "build_work_graph",
    "compile_work_graph",
    "pending_delegate_from_dict",
    "pending_delegate_to_dict",
    "pending_wait_call_from_dict",
    "pending_wait_call_to_dict",
    "seed_work_graph_at_wait_prompt",
    "wait_state_from_dict",
    "wait_state_to_dict",
    "work_state_from_dict",
    "work_state_to_dict",
]

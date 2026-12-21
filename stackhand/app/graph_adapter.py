"""U04: LangGraph background runner, H-lifecycle protocols, and scripted test graphs.

Separates graph transition logic (Group A / LangGraph StateGraph + InMemorySaver) from
session command admission, receipts, locks, and SSE fan-out (Group U SessionManager).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, cast, runtime_checkable
from uuid import uuid4

import langsmith
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import StateGraph
from langgraph.types import Command, Interrupt

from stackhand.agents.types import CloseReason, GraphMode, WaitKind
from stackhand.app._scripted_graphs import (
    AddScriptConfig,
    WorkScriptStep,
    build_scripted_add_graph,
    build_scripted_work_graph,
)
from stackhand.app.journal import (
    JournalStore,
    TelemetryParentContext,
)
from stackhand.app.schemas import PublicSpeaker
from stackhand.app.servers import (
    InstallIntent,
    ServerRepository,
    TransportCredentials,
)
from stackhand.handles.lifecycle_contracts import (
    InstallReceipt,
    ReceiptOutcome,
    ServerCleanupOutcome,
    ServerRemovalResult,
)

# ---------------------------------------------------------------------------
# Injectable Protocols for Deferred Group H Lifecycle Operations (H04/H13/H14)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PreflightCheckResult:
    """Outcome of SSH connectivity and privilege preflight check (H04 boundary)."""

    ok: bool
    code: str | None = None
    message: str | None = None
    applicable_profiles: tuple[str, ...] = ("host",)


@runtime_checkable
class PreflightChecker(Protocol):
    """Protocol for H04 SSH access and install-rights preflight checks."""

    async def check(
        self,
        credentials: TransportCredentials,
        *,
        description: str,
    ) -> PreflightCheckResult: ...


@runtime_checkable
class ToolkitInstaller(Protocol):
    """Protocol for H13 toolkit installation and rollback compensation."""

    async def install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt: ...

    async def compensate(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> tuple[str, tuple[str, ...]]: ...


@runtime_checkable
class ServerRemover(Protocol):
    """Protocol for H14 server logger cleanup during DELETE /servers/{server_id}."""

    async def remove(
        self,
        *,
        server_id: str,
        operation_id: str,
        manifest_version: str,
        credentials: TransportCredentials,
        tags: tuple[str, ...],
    ) -> ServerRemovalResult: ...


class AllowAllPreflightChecker:
    """Default U-P2 preflight stub (replaced by H04 in U-P4)."""

    async def check(
        self,
        credentials: TransportCredentials,
        *,
        description: str,
    ) -> PreflightCheckResult:
        _ = (credentials, description)
        return PreflightCheckResult(ok=True, applicable_profiles=("host",))


class SuccessToolkitInstaller:
    """Default U-P2 installer stub reporting ready for the exact intent (replaced by H13 in U-P5)."""

    async def install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt:
        _ = credentials
        return InstallReceipt(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            outcome="ready",
            records=(
                {
                    "profile": "host",
                    "src": "cpu",
                    "kind": "periodic",
                    "v": intent.manifest_version,
                    "observed": intent.created_at,
                    "new_write": True,
                },
            ),
            applied=("write_config", "start_service", "verify_ready"),
            residual=(),
        )

    async def compensate(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> tuple[str, tuple[str, ...]]:
        _ = (intent, credentials)
        return ("cleaned", ())


class CleanServerRemover:
    """Default U-P2 remover stub reporting clean host removal (replaced by H14 in U-P6)."""

    async def remove(
        self,
        *,
        server_id: str,
        operation_id: str,
        manifest_version: str,
        credentials: TransportCredentials,
        tags: tuple[str, ...],
    ) -> ServerRemovalResult:
        _ = (server_id, operation_id, manifest_version, credentials, tags)
        return ServerRemovalResult(
            host_reachable=True,
            cleanup_outcome="cleaned",
            residual=(),
            warning=None,
        )


# ---------------------------------------------------------------------------
# Adapter Boundary Value Objects & Runner Protocol
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GraphInterruptResult:
    """Returned when a LangGraph thread suspends at ``interrupt(...)`` waiting for user input."""

    wait_kind: WaitKind
    wait_id: str
    payload: dict[str, Any]


@dataclass(frozen=True)
class GraphCompletedResult:
    """Returned when a LangGraph thread reaches END with a terminal close reason."""

    close_reason: CloseReason
    final_message: str | None = None
    final_speaker: Literal["assistant", "system"] = "system"
    assistant_reply_before_close: str | None = None
    step: str | None = None
    needs_reconciliation: bool = False


GraphStepResult = GraphInterruptResult | GraphCompletedResult


@dataclass
class ThreadExecutionStats:
    """In-memory execution counters for one LangGraph ``thread_id`` (diagnostics & tests)."""

    thread_id: str
    starts: int = 0
    resumes: int = 0
    last_initial_servers: list[dict[str, Any]] = field(default_factory=list)
    resume_inputs: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class SessionRuntimeContext:
    """Non-checkpointed runtime handles injected via LangGraph ``config['configurable']['runtime']``."""

    session_id: str
    mode: GraphMode
    operation_id: str | None
    server_repo: ServerRepository
    journal: JournalStore
    installer: ToolkitInstaller
    transport_credentials: TransportCredentials | None
    emit_status: Callable[..., Awaitable[int]]
    emit_message: Callable[..., Awaitable[tuple[str, int]]]
    telemetry_parent: TelemetryParentContext | None = None
    request_id: str | None = None
    preflight_operation_id: str | None = None


@runtime_checkable
class SessionGraphRunner(Protocol):
    """Protocol executed by ``SessionManager`` inside detached background ``asyncio.Task``s."""

    async def start(
        self,
        *,
        session_id: str,
        mode: GraphMode,
        initial_state: Mapping[str, Any],
        runtime: SessionRuntimeContext,
    ) -> GraphStepResult: ...

    async def resume(
        self,
        *,
        session_id: str,
        mode: GraphMode,
        graph_input: Mapping[str, Any],
        runtime: SessionRuntimeContext,
    ) -> GraphStepResult: ...

    def get_thread_stats(self, session_id: str) -> ThreadExecutionStats: ...


def _extract_interrupt_value(raw_output: Mapping[str, Any]) -> Mapping[str, Any] | None:
    raw_interrupts = raw_output.get("__interrupt__")
    if not raw_interrupts:
        return None
    first = raw_interrupts[0]
    if isinstance(first, Interrupt):
        value = first.value
    elif isinstance(first, Mapping) and "value" in first:
        value = first["value"]
    else:
        value = first
    if not isinstance(value, Mapping):
        raise TypeError(f"LangGraph interrupt payload must be a mapping, got {type(value).__name__}.")
    return value


def _parse_graph_output(raw_output: Mapping[str, Any]) -> GraphStepResult:
    intr = _extract_interrupt_value(raw_output)
    if intr is not None:
        wait_kind = cast(WaitKind, intr["kind"])
        wait_id = str(intr["wait_id"])
        return GraphInterruptResult(
            wait_kind=wait_kind,
            wait_id=wait_id,
            payload=dict(intr),
        )

    close_reason = cast(CloseReason, raw_output.get("close_reason", "internal_error"))
    final_message = raw_output.get("final_message")
    raw_speaker = raw_output.get("final_speaker", "system")
    final_speaker: Literal["assistant", "system"] = (
        "assistant" if raw_speaker == "assistant" else "system"
    )
    assistant_reply = raw_output.get("assistant_reply_before_close")
    step_name = raw_output.get("step_name")
    needs_reconcile = bool(raw_output.get("needs_reconciliation", False))
    return GraphCompletedResult(
        close_reason=close_reason,
        final_message=str(final_message) if isinstance(final_message, str) else None,
        final_speaker=final_speaker,
        assistant_reply_before_close=(
            str(assistant_reply) if isinstance(assistant_reply, str) else None
        ),
        step=str(step_name) if isinstance(step_name, str) else None,
        needs_reconciliation=needs_reconcile,
    )


class LangGraphSessionRunner:
    """In-process LangGraph runner using ``InMemorySaver`` keyed by ``thread_id = session_id``."""

    def __init__(
        self,
        *,
        work_graph: StateGraph[Any, Any, Any, Any] | None = None,
        add_graph: StateGraph[Any, Any, Any, Any] | None = None,
        checkpointer: InMemorySaver | None = None,
        recursion_limit: int = 1000,
    ) -> None:
        if isinstance(recursion_limit, bool) or not isinstance(recursion_limit, int) or recursion_limit < 1:
            raise ValueError("recursion_limit must be an integer >= 1.")
        self._recursion_limit = recursion_limit
        self._checkpointer = checkpointer or InMemorySaver()
        self._work_builder = work_graph if work_graph is not None else build_scripted_work_graph()
        self._add_builder = add_graph if add_graph is not None else build_scripted_add_graph()
        self._work_app: Any = self._work_builder.compile(checkpointer=self._checkpointer)
        self._add_app: Any = self._add_builder.compile(checkpointer=self._checkpointer)
        self._stats: dict[str, ThreadExecutionStats] = {}

    @property
    def checkpointer(self) -> InMemorySaver:
        return self._checkpointer

    @property
    def recursion_limit(self) -> int:
        return self._recursion_limit

    def reset_runtime_state(self) -> None:
        """Reset the in-memory LangGraph checkpointer and clear per-thread execution stats."""
        self._checkpointer = InMemorySaver()
        self._work_app = self._work_builder.compile(checkpointer=self._checkpointer)
        self._add_app = self._add_builder.compile(checkpointer=self._checkpointer)
        self._stats.clear()

    def _graph_for_mode(self, mode: GraphMode) -> Any:
        return self._work_app if mode == "work" else self._add_app

    def get_thread_stats(self, session_id: str) -> ThreadExecutionStats:
        return self._stats.get(session_id, ThreadExecutionStats(thread_id=session_id))

    async def start(
        self,
        *,
        session_id: str,
        mode: GraphMode,
        initial_state: Mapping[str, Any],
        runtime: SessionRuntimeContext,
    ) -> GraphStepResult:
        stats = self._stats.setdefault(session_id, ThreadExecutionStats(thread_id=session_id))
        stats.starts += 1
        raw_servers = initial_state.get("servers")
        if isinstance(raw_servers, Sequence) and not isinstance(raw_servers, (str, bytes)):
            stats.last_initial_servers = [deepcopy(dict(item)) for item in raw_servers]

        graph = self._graph_for_mode(mode)
        config: dict[str, Any] = {
            "recursion_limit": self._recursion_limit,
            "configurable": {
                "thread_id": session_id,
                "runtime": runtime,
            },
        }
        with langsmith.tracing_context(enabled=False):
            raw_output = await graph.ainvoke(dict(initial_state), config=config)
        return _parse_graph_output(raw_output)

    async def resume(
        self,
        *,
        session_id: str,
        mode: GraphMode,
        graph_input: Mapping[str, Any],
        runtime: SessionRuntimeContext,
    ) -> GraphStepResult:
        stats = self._stats.setdefault(session_id, ThreadExecutionStats(thread_id=session_id))
        stats.resumes += 1
        stats.resume_inputs.append(deepcopy(dict(graph_input)))

        graph = self._graph_for_mode(mode)
        config: dict[str, Any] = {
            "recursion_limit": self._recursion_limit,
            "configurable": {
                "thread_id": session_id,
                "runtime": runtime,
            },
        }
        with langsmith.tracing_context(enabled=False):
            raw_output = await graph.ainvoke(Command(resume=dict(graph_input)), config=config)
        return _parse_graph_output(raw_output)


def make_default_work_initial_state(
    *,
    session_id: str,
    prompt_text: str,
    servers: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Build initial state dict passed to ``work`` LangGraph on first accepted prompt."""
    return {
        "session_id": session_id,
        "servers": [dict(s) for s in servers],
        "prompts": [prompt_text],
        "replies": [],
        "step_index": 0,
    }


def make_default_add_initial_state(
    *,
    session_id: str,
    operation_id: str,
    preflight_operation_id: str | None = None,
    form_ip: str,
    form_user: str,
    form_description: str,
) -> dict[str, Any]:
    """Build initial state dict passed to ``add`` LangGraph (excludes SSH key physically)."""
    state: dict[str, Any] = {
        "session_id": session_id,
        "operation_id": operation_id,
        "form_ip": form_ip,
        "form_user": form_user,
        "form_description": form_description,
        "asked_question": False,
        "card_revision": 0,
    }
    if preflight_operation_id is not None:
        state["preflight_operation_id"] = preflight_operation_id
    return state


def make_wait_id(prefix: str = "wait") -> str:
    return f"{prefix}-{uuid4().hex}"


__all__ = [
    "AddScriptConfig",
    "AllowAllPreflightChecker",
    "CleanServerRemover",
    "GraphCompletedResult",
    "GraphInterruptResult",
    "GraphStepResult",
    "InstallReceipt",
    "LangGraphSessionRunner",
    "PreflightCheckResult",
    "PreflightChecker",
    "PublicSpeaker",
    "ReceiptOutcome",
    "ServerCleanupOutcome",
    "ServerRemovalResult",
    "ServerRemover",
    "SessionGraphRunner",
    "SessionRuntimeContext",
    "SuccessToolkitInstaller",
    "ThreadExecutionStats",
    "ToolkitInstaller",
    "WorkScriptStep",
    "build_scripted_add_graph",
    "build_scripted_work_graph",
    "make_default_add_initial_state",
    "make_default_work_initial_state",
    "make_wait_id",
]

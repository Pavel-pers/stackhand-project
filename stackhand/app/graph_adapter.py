"""U04: LangGraph background runner, H-lifecycle protocols, and scripted test graphs.

Separates graph transition logic (Group A / LangGraph StateGraph + InMemorySaver) from
session command admission, receipts, locks, and SSE fan-out (Group U SessionManager).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypedDict, cast, runtime_checkable
from uuid import uuid4

import langsmith
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Interrupt, interrupt

from stackhand.agents.types import CloseReason, GraphMode, WaitKind
from stackhand.app.journal import (
    INTERNAL_ERROR_USER_MESSAGE,
    JournalStore,
    TelemetryParentContext,
)
from stackhand.app.schemas import PublicSpeaker, ServerCleanupOutcome
from stackhand.app.servers import (
    InstallIntent,
    ServerRepository,
    StorageUnavailableError,
    TransportCredentials,
    validate_card_draft,
)

if TYPE_CHECKING:
    from stackhand.app.install import CommitHook, InstallManifestSpec, RightsRechecker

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
    baseline_manifest: InstallManifestSpec | None = None


@runtime_checkable
class PreflightChecker(Protocol):
    """Protocol for H04 SSH access and install-rights preflight checks."""

    async def check(
        self,
        credentials: TransportCredentials,
        *,
        description: str,
    ) -> PreflightCheckResult: ...


@dataclass(frozen=True)
class InstallReceipt:
    """Typed installer receipt aligned with docs/canon/contracts/toolkit-lifecycle.md."""

    operation_id: str
    server_id: str
    outcome: Literal["ready", "failed_clean", "failed_residual", "unknown"]
    records: tuple[dict[str, Any], ...] = ()
    applied: tuple[str, ...] = ()
    residual: tuple[str, ...] = ()
    failure_step: str | None = None
    warning: str | None = None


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


@dataclass(frozen=True)
class ServerRemovalResult:
    """Outcome of H14 host cleanup during server deletion."""

    host_reachable: bool
    cleanup_outcome: ServerCleanupOutcome
    residual: tuple[str, ...] = ()
    warning: str | None = None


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
    assistant_role: str | None = None


GraphStepResult = GraphInterruptResult | GraphCompletedResult


@dataclass
class ThreadExecutionStats:
    """In-memory execution counters for one LangGraph ``thread_id`` (diagnostics & tests)."""

    thread_id: str
    starts: int = 0
    resumes: int = 0
    last_initial_servers: list[dict[str, Any]] = field(default_factory=list)
    resume_inputs: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class BaselineAdmission:
    """The exact user fields and toolkit manifest verified before consent."""

    server_name: str
    description: str
    manifest: InstallManifestSpec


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
    baseline_admission: BaselineAdmission | None = None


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


# ---------------------------------------------------------------------------
# Scripted LangGraph Work & Add Graphs (real StateGraph + interrupt + Command)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WorkScriptStep:
    """Declarative scripted step for ``build_scripted_work_graph``."""

    action: Literal["question", "reply_wait_prompt", "close"]
    status_text: str | None = None
    text: str = ""
    options: tuple[str, ...] = ()
    close_reason: CloseReason | None = None
    final_speaker: Literal["assistant", "system"] = "system"
    assistant_reply_before_close: str | None = None
    wait_before_emit: asyncio.Event | None = None
    on_entered: asyncio.Event | None = None
    wait_after_emit: asyncio.Event | None = None
    on_after_emit: asyncio.Event | None = None
    raise_exception: Exception | None = None
    step_name: str = "work_step"
    include_server_names_in_text: bool = False


class _WorkState(TypedDict, total=False):
    session_id: str
    servers: list[dict[str, Any]]
    prompts: list[str]
    replies: list[str]
    step_index: int
    next_action: str
    next_wait_id: str
    pending_question_text: str
    pending_question_options: list[str]
    pending_reply_text: str | None
    close_reason: str | None
    final_message: str | None
    final_speaker: str
    assistant_reply_before_close: str | None
    step_name: str | None
    needs_reconciliation: bool


def build_scripted_work_graph(
    steps: Sequence[WorkScriptStep] | None = None,
) -> StateGraph[Any, Any, Any, Any]:
    """Build a real LangGraph ``StateGraph`` for ``work`` sessions with ``interrupt()`` waits."""
    script: tuple[WorkScriptStep, ...] = (
        tuple(steps)
        if steps is not None
        else (
            WorkScriptStep(
                action="reply_wait_prompt",
                status_text="Проверяю серверы…",
                text="Проверка завершена. Показатели в норме.",
                include_server_names_in_text=True,
            ),
            WorkScriptStep(
                action="close",
                assistant_reply_before_close="Повторная проверка завершена.",
                close_reason="answer_limit",
                text="Достигнут лимит ответов в одном чате. Откройте новый чат для продолжения.",
            ),
        )
    )

    async def execute_step(state: _WorkState, config: RunnableConfig) -> dict[str, Any]:
        runtime: SessionRuntimeContext = config["configurable"]["runtime"]
        idx = int(state.get("step_index", 0))
        if idx >= len(script):
            return {
                "next_action": "end",
                "close_reason": "answer_limit",
                "final_message": "Достигнут лимит ответов в одном чате.",
                "final_speaker": "system",
                "step_name": "work_end",
            }

        step = script[idx]
        if step.on_entered is not None:
            step.on_entered.set()
        if step.wait_before_emit is not None:
            await step.wait_before_emit.wait()

        if step.raise_exception is not None:
            raise step.raise_exception

        if step.status_text is not None:
            await runtime.emit_status(step.status_text, can_stop=True)

        rendered_text = step.text
        if step.include_server_names_in_text:
            names = [str(s.get("server-name", "")) for s in state.get("servers", [])]
            rendered_text = f"{rendered_text} (серверы: {', '.join(names) if names else 'нет'})"

        if step.action == "question":
            wait_id = f"wait-{state['session_id']}-q-{idx + 1}"
            return {
                "next_action": "wait_question",
                "next_wait_id": wait_id,
                "pending_question_text": rendered_text,
                "pending_question_options": list(step.options),
                "step_name": step.step_name,
            }

        if step.action == "reply_wait_prompt":
            if step.wait_after_emit is not None:
                await runtime.emit_message("assistant", rendered_text, role="orchestrator")
                if step.on_after_emit is not None:
                    step.on_after_emit.set()
                await step.wait_after_emit.wait()
                wait_id = f"wait-{state['session_id']}-p-{idx + 1}"
                return {
                    "next_action": "wait_prompt",
                    "next_wait_id": wait_id,
                    "pending_reply_text": None,
                    "step_name": step.step_name,
                }
            wait_id = f"wait-{state['session_id']}-p-{idx + 1}"
            return {
                "next_action": "wait_prompt",
                "next_wait_id": wait_id,
                "pending_reply_text": rendered_text,
                "step_name": step.step_name,
            }

        # Terminal close step (with optional mid-step emission + pause barrier for SSE tests!)
        if step.assistant_reply_before_close is not None and step.wait_after_emit is not None:
            await runtime.emit_message("assistant", step.assistant_reply_before_close, role="orchestrator")
            if step.on_after_emit is not None:
                step.on_after_emit.set()
            await step.wait_after_emit.wait()
            return {
                "next_action": "end",
                "close_reason": step.close_reason or "answer_limit",
                "final_message": rendered_text or None,
                "final_speaker": step.final_speaker,
                "assistant_reply_before_close": None,
                "step_name": step.step_name,
            }

        if step.on_after_emit is not None:
            step.on_after_emit.set()
        if step.wait_after_emit is not None:
            await step.wait_after_emit.wait()

        return {
            "next_action": "end",
            "close_reason": step.close_reason or "answer_limit",
            "final_message": rendered_text or None,
            "final_speaker": step.final_speaker,
            "assistant_reply_before_close": step.assistant_reply_before_close,
            "step_name": step.step_name,
        }

    async def wait_question(state: _WorkState) -> dict[str, Any]:
        resume_payload = interrupt(
            {
                "kind": "question",
                "wait_id": state["next_wait_id"],
                "text": state["pending_question_text"],
                "options": list(state.get("pending_question_options", [])),
                "role": "orchestrator",
            }
        )
        replies = list(state.get("replies", []))
        if isinstance(resume_payload, Mapping) and isinstance(resume_payload.get("text"), str):
            replies.append(resume_payload["text"])
        return {
            "replies": replies,
            "step_index": int(state.get("step_index", 0)) + 1,
        }

    async def wait_prompt(state: _WorkState) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "kind": "prompt",
            "wait_id": state["next_wait_id"],
            "role": "orchestrator",
        }
        if state.get("pending_reply_text") is not None:
            payload["reply_text"] = state["pending_reply_text"]
            payload["speaker"] = "assistant"
        resume_payload = interrupt(payload)
        prompts = list(state.get("prompts", []))
        servers = list(state.get("servers", []))
        if isinstance(resume_payload, Mapping):
            if isinstance(resume_payload.get("text"), str):
                prompts.append(resume_payload["text"])
            if isinstance(resume_payload.get("servers"), list):
                servers = resume_payload["servers"]
        return {
            "prompts": prompts,
            "servers": servers,
            "pending_reply_text": None,
            "step_index": int(state.get("step_index", 0)) + 1,
        }

    def route_after_step(state: _WorkState) -> str:
        nxt = state.get("next_action", "end")
        if nxt == "wait_question":
            return "wait_question"
        if nxt == "wait_prompt":
            return "wait_prompt"
        return END

    graph = StateGraph(_WorkState)
    graph.add_node("execute_step", execute_step)
    graph.add_node("wait_question", wait_question)
    graph.add_node("wait_prompt", wait_prompt)
    graph.add_edge(START, "execute_step")
    graph.add_conditional_edges(
        "execute_step",
        route_after_step,
        {"wait_question": "wait_question", "wait_prompt": "wait_prompt", END: END},
    )
    graph.add_edge("wait_question", "execute_step")
    graph.add_edge("wait_prompt", "execute_step")
    return graph


@dataclass(frozen=True)
class AddScriptConfig:
    """Declarative configuration for ``build_scripted_add_graph``."""

    server_name: str = "Новый сервер"
    short_desc: str = "Linux-сервер приложения"
    full_desc: str = "Полное описание Linux-сервера по итогам осмотра."
    tags: tuple[str, ...] = ("host", "web")
    tags_short_desc: Mapping[str, str] = field(
        default_factory=lambda: {"host": "Базовый мониторинг Linux", "web": "Веб-сервер nginx"}
    )
    tags_full_desc: Mapping[str, str] = field(
        default_factory=lambda: {
            "host": "Ubuntu Linux x86_64, systemd.",
            "web": "nginx обслуживает HTTPS-трафик.",
        }
    )
    manifest_version: str = "v0.4-min"
    fixed_server_id: str | None = None
    inspector_question: str | None = None
    inspector_question_options: tuple[str, ...] = ()
    curator_question: str | None = None
    curator_question_options: tuple[str, ...] = ()
    card_revisions: tuple[Mapping[str, Any], ...] | None = None
    manifest_check_error: str | None = None
    manifest_check_close_reason: CloseReason = "deny"
    manifest_spec: InstallManifestSpec | None = None
    rights_rechecker: RightsRechecker | None = None
    commit_hook: CommitHook | None = None
    use_u09_coordinator: bool = False
    install_timeout_s: float | None = None
    rollback_timeout_s: float | None = None
    inspect_on_entered: asyncio.Event | None = None
    inspect_barrier: asyncio.Event | None = None
    inspect_close_reason: CloseReason | None = None
    inspect_close_message: str | None = None
    inspect_raise_exception: Exception | None = None
    remark_status_text: str = "Проверяю замечание…"
    remark_on_entered: asyncio.Event | None = None
    remark_barrier: asyncio.Event | None = None
    deny_remark_keywords: tuple[str, ...] = ("тег", "tags", "ip", "отмена")
    deny_remark_messages: Mapping[str, str] | None = None


class _AddState(TypedDict, total=False):
    session_id: str
    operation_id: str
    preflight_operation_id: str | None
    form_ip: str
    form_user: str
    form_description: str
    asked_question: bool
    asked_curator_question: bool
    inspector_reply: str | None
    curator_reply: str | None
    pending_question_role: str
    pending_question_text: str
    pending_question_options: list[str]
    card_revision: int
    card_server_name: str
    card_short_desc: str
    card_tags: list[str]
    card_tags_short_desc: dict[str, str]
    full_desc: str
    tags_full_desc: dict[str, str]
    manifest_version: str
    next_wait_id: str
    last_remark: str | None
    card_decision: str | None
    next_action: str
    close_reason: str | None
    final_message: str | None
    final_speaker: str
    step_name: str | None
    needs_reconciliation: bool


def _build_consent_text(tags: Sequence[str]) -> str:
    supported = [t for t in tags if not t.startswith("unsupported:")]
    tag_list = ", ".join(supported) if supported else "host"
    return (
        f"Подтверждение карточки разрешает установку компонентов мониторинга "
        f"для поддерживаемых профилей: {tag_list}."
    )


def build_scripted_add_graph(
    config_spec: AddScriptConfig | None = None,
) -> StateGraph[Any, Any, Any, Any]:
    """Build a real LangGraph ``StateGraph`` for ``add`` with a dedicated post-wait ``install`` node."""
    spec = config_spec or AddScriptConfig()

    async def inspect_node(state: _AddState, config: RunnableConfig) -> dict[str, Any]:
        runtime: SessionRuntimeContext = config["configurable"]["runtime"]
        await runtime.emit_status("Осматриваю сервер…", can_stop=True)

        if spec.inspect_on_entered is not None:
            spec.inspect_on_entered.set()
        if spec.inspect_barrier is not None:
            await spec.inspect_barrier.wait()

        if spec.inspect_raise_exception is not None:
            raise spec.inspect_raise_exception

        if spec.inspect_close_reason is not None:
            return {
                "next_action": "end",
                "close_reason": spec.inspect_close_reason,
                "final_message": spec.inspect_close_message
                or "Осмотр завершён до показа карточки подтверждения.",
                "final_speaker": "system",
                "step_name": "inspect",
            }

        if spec.inspector_question is not None and not state.get("asked_question", False):
            return {
                "next_action": "wait_question",
                "next_wait_id": f"wait-{state['session_id']}-insp-q1",
                "pending_question_role": "inspector",
                "pending_question_text": spec.inspector_question,
                "pending_question_options": list(spec.inspector_question_options),
                "step_name": "inspect_question",
            }

        if spec.curator_question is not None and not state.get("asked_curator_question", False):
            return {
                "next_action": "wait_question",
                "next_wait_id": f"wait-{state['session_id']}-cur-q1",
                "pending_question_role": "curator",
                "pending_question_text": spec.curator_question,
                "pending_question_options": list(spec.curator_question_options),
                "step_name": "curator_question",
            }

        if spec.manifest_check_error is not None:
            runtime.journal.record_add_step(
                scope_kind="session",
                scope_id=runtime.session_id,
                step="manifest_check",
                outcome="denied",
                details={"reason": spec.manifest_check_error},
                operation_id=runtime.operation_id,
            )
            return {
                "next_action": "end",
                "close_reason": spec.manifest_check_close_reason,
                "final_message": spec.manifest_check_error,
                "final_speaker": "system",
                "step_name": "manifest_check",
            }

        first_card = spec.card_revisions[0] if spec.card_revisions else None
        return {
            "next_action": "curate",
            "card_revision": 0,
            "card_server_name": str(first_card["server_name"]) if first_card else spec.server_name,
            "card_short_desc": str(first_card["short_desc"]) if first_card else spec.short_desc,
            "card_tags": list(first_card["tags"]) if first_card else list(spec.tags),
            "card_tags_short_desc": (
                dict(first_card["tags_short_desc"])
                if first_card
                else dict(spec.tags_short_desc)
            ),
            "full_desc": spec.full_desc,
            "tags_full_desc": dict(spec.tags_full_desc),
            "manifest_version": spec.manifest_version,
            "step_name": "inspect_done",
        }

    async def wait_question_node(state: _AddState) -> dict[str, Any]:
        role = state.get("pending_question_role", "inspector")
        resume_payload = interrupt(
            {
                "kind": "question",
                "wait_id": state["next_wait_id"],
                "text": state.get("pending_question_text")
                or spec.inspector_question
                or "Уточните назначение сервера.",
                "options": list(state.get("pending_question_options", [])),
                "role": role,
            }
        )
        reply_text = (
            str(resume_payload.get("text", "")) if isinstance(resume_payload, Mapping) else ""
        )
        if role == "curator":
            return {
                "asked_curator_question": True,
                "curator_reply": reply_text,
            }
        return {
            "asked_question": True,
            "inspector_reply": reply_text,
        }

    async def curate_node(state: _AddState, config: RunnableConfig) -> dict[str, Any]:
        runtime: SessionRuntimeContext = config["configurable"]["runtime"]
        current_rev = int(state.get("card_revision", 0))
        remark = state.get("last_remark")

        if current_rev == 0:
            await runtime.emit_status("Готовлю карточку сервера…", can_stop=True)
            next_rev = 1
            return {
                "next_action": "wait_card",
                "card_revision": next_rev,
                "next_wait_id": f"wait-{state['session_id']}-card-{next_rev}",
                "last_remark": None,
                "step_name": "curate_card_1",
            }

        # Processing a remark on an already shown card revision (1, 2, or 3).
        await runtime.emit_status(spec.remark_status_text, can_stop=True)
        if spec.remark_on_entered is not None:
            spec.remark_on_entered.set()
        if spec.remark_barrier is not None:
            await spec.remark_barrier.wait()

        remark_lower = (remark or "").lower()
        for kw in spec.deny_remark_keywords:
            if kw in remark_lower:
                custom_msg = (
                    spec.deny_remark_messages.get(kw)
                    if spec.deny_remark_messages is not None
                    else None
                )
                return {
                    "next_action": "end",
                    "close_reason": "deny",
                    "final_message": custom_msg
                    or "Изменение закрытых полей карточки недоступно. Добавление отменено.",
                    "final_speaker": "system",
                    "step_name": "curate_deny",
                }

        if current_rev >= 3:
            # Valid edit after 3rd card requires a 4th card -> close with last_card BEFORE showing 4th!
            return {
                "next_action": "end",
                "close_reason": "last_card",
                "final_message": "Лимит исчерпан, попробуйте снова",
                "final_speaker": "system",
                "step_name": "curate_last_card",
            }

        next_rev = current_rev + 1
        updated_name = state["card_server_name"]
        updated_desc = state["card_short_desc"]
        if spec.card_revisions is not None and len(spec.card_revisions) >= next_rev:
            rev_card = spec.card_revisions[next_rev - 1]
            updated_name = str(rev_card["server_name"])
            updated_desc = str(rev_card["short_desc"])
        elif remark:
            # Keep within U01 49-word limit cleanly.
            candidate = f"{spec.short_desc} ({remark.strip()})"
            if len(candidate.split()) <= 49:
                updated_desc = candidate

        return {
            "next_action": "wait_card",
            "card_revision": next_rev,
            "card_server_name": updated_name,
            "card_short_desc": updated_desc,
            "next_wait_id": f"wait-{state['session_id']}-card-{next_rev}",
            "last_remark": None,
            "step_name": f"curate_card_{next_rev}",
        }

    async def wait_card_node(state: _AddState) -> dict[str, Any]:
        # Pure wait node: NEVER performs toolkit installation before interrupt() (operations.md §2)!
        card_payload = validate_card_draft(
            {
                "server_name": state["card_server_name"],
                "short_desc": state["card_short_desc"],
                "tags": list(state["card_tags"]),
                "tags_short_desc": dict(state["card_tags_short_desc"]),
            }
        ).to_public_dict()
        resume_payload = interrupt(
            {
                "kind": "card",
                "wait_id": state["next_wait_id"],
                "revision": int(state["card_revision"]),
                "card": card_payload,
                "consent_text": _build_consent_text(state["card_tags"]),
                "role": "curator",
            }
        )
        decision_type = (
            str(resume_payload.get("type", "")) if isinstance(resume_payload, Mapping) else ""
        )
        if decision_type == "confirm":
            return {"card_decision": "confirm"}
        if decision_type == "remark":
            text_val = str(resume_payload.get("text", "")) if isinstance(resume_payload, Mapping) else ""
            return {"card_decision": "remark", "last_remark": text_val}
        return {
            "card_decision": "decline",
            "close_reason": "deny",
            "final_message": "Добавление сервера отменено инженером.",
            "final_speaker": "system",
            "step_name": "card_decline",
        }

    async def install_node(state: _AddState, config: RunnableConfig) -> dict[str, Any]:
        # Dedicated post-wait installation node executed ONLY after confirmed card consent.
        runtime: SessionRuntimeContext = config["configurable"]["runtime"]
        if runtime.transport_credentials is None or runtime.operation_id is None:
            return {
                "close_reason": "internal_error",
                "final_message": INTERNAL_ERROR_USER_MESSAGE,
                "final_speaker": "system",
                "step_name": "install_precondition",
                "needs_reconciliation": True,
            }

        if (
            spec.use_u09_coordinator
            or spec.manifest_spec is not None
            or spec.rights_rechecker is not None
            or spec.commit_hook is not None
        ):
            from stackhand.app.install import (
                DEFAULT_INSTALL_TIMEOUT_S,
                DEFAULT_ROLLBACK_TIMEOUT_S,
                InstallCommitCoordinator,
                build_default_manifest_spec,
            )

            manifest_spec = (
                spec.manifest_spec
                if spec.manifest_spec is not None
                else build_default_manifest_spec(state["manifest_version"], state["card_tags"])
            )
            coordinator = InstallCommitCoordinator(
                servers=runtime.server_repo,
                journal=runtime.journal,
                installer=runtime.installer,
                rights_rechecker=spec.rights_rechecker,
                commit_hook=spec.commit_hook,
                install_timeout_s=(
                    spec.install_timeout_s
                    if spec.install_timeout_s is not None
                    else DEFAULT_INSTALL_TIMEOUT_S
                ),
                rollback_timeout_s=(
                    spec.rollback_timeout_s
                    if spec.rollback_timeout_s is not None
                    else DEFAULT_ROLLBACK_TIMEOUT_S
                ),
            )
            outcome = await coordinator.execute_confirmed_install(
                operation_id=runtime.operation_id,
                session_id=runtime.session_id,
                card_revision=int(state["card_revision"]),
                manifest_spec=manifest_spec,
                credentials=runtime.transport_credentials,
                server_name=state["card_server_name"],
                short_desc=state["card_short_desc"],
                full_desc=state["full_desc"],
                tags=state["card_tags"],
                tags_short_desc=state["card_tags_short_desc"],
                tags_full_desc=state["tags_full_desc"],
                inspected_on=date.today(),
                server_id=spec.fixed_server_id,
            )
            return {
                "close_reason": outcome.close_reason,
                "final_message": outcome.user_message,
                "final_speaker": "system",
                "step_name": outcome.failure_step or "commit",
                "needs_reconciliation": outcome.needs_reconciliation,
            }

        intent = runtime.server_repo.create_install_intent(
            operation_id=runtime.operation_id,
            session_id=runtime.session_id,
            card_revision=int(state["card_revision"]),
            manifest_version=state["manifest_version"],
            conn_ip=runtime.transport_credentials.ip,
            conn_user=runtime.transport_credentials.user,
            ssh_key=runtime.transport_credentials.get_ssh_key(),
            server_name=state["card_server_name"],
            short_desc=state["card_short_desc"],
            full_desc=state["full_desc"],
            tags=state["card_tags"],
            tags_short_desc=state["card_tags_short_desc"],
            tags_full_desc=state["tags_full_desc"],
            inspected_on=date.today(),
            server_id=spec.fixed_server_id,
        )
        runtime.journal.record_add_step(
            scope_kind="session",
            scope_id=runtime.session_id,
            step="install",
            outcome="started",
            details={
                "card_revision": intent.card_revision,
                "manifest_version": intent.manifest_version,
            },
            operation_id=intent.operation_id,
            server_id=intent.server_id,
        )

        receipt = await runtime.installer.install(
            intent=intent,
            credentials=runtime.transport_credentials,
        )

        # Verify receipt identity matches exact (operation_id, server_id) of this intent.
        if receipt.operation_id != intent.operation_id or receipt.server_id != intent.server_id:
            runtime.server_repo.update_install_intent_status(intent.operation_id, "unknown")
            runtime.journal.record_system_error(
                scope_kind="session",
                scope_id=runtime.session_id,
                step="install_receipt_verify",
                detail="Installer receipt identity did not match install intent.",
                needs_reconciliation=True,
            )
            return {
                "close_reason": "internal_error",
                "final_message": INTERNAL_ERROR_USER_MESSAGE,
                "final_speaker": "system",
                "step_name": "install_receipt_verify",
                "needs_reconciliation": True,
            }

        if receipt.outcome == "failed_clean":
            runtime.server_repo.update_install_intent_status(intent.operation_id, "failed_clean")
            runtime.journal.record_add_step(
                scope_kind="session",
                scope_id=runtime.session_id,
                step="install",
                outcome="failed_clean",
                details={
                    "failure_step": receipt.failure_step,
                    "applied": list(receipt.applied),
                    "residual": [],
                },
                operation_id=intent.operation_id,
                server_id=intent.server_id,
            )
            return {
                "close_reason": "install_failed",
                "final_message": receipt.warning
                or "Установка компонентов мониторинга не выполнена. Изменения отменены, сервер не добавлен.",
                "final_speaker": "system",
                "step_name": "install_failed_clean",
            }

        if receipt.outcome == "failed_residual":
            runtime.server_repo.update_install_intent_status(intent.operation_id, "failed_residual")
            runtime.journal.record_add_step(
                scope_kind="session",
                scope_id=runtime.session_id,
                step="install",
                outcome="failed_residual",
                details={
                    "failure_step": receipt.failure_step,
                    "applied": list(receipt.applied),
                    "residual": list(receipt.residual),
                },
                operation_id=intent.operation_id,
                server_id=intent.server_id,
            )
            residual_desc = ", ".join(receipt.residual) if receipt.residual else "компоненты тулкита"
            return {
                "close_reason": "install_failed",
                "final_message": receipt.warning
                or f"Установка не завершена. Сервер не добавлен. Предупреждение: на хосте остались компоненты ({residual_desc}).",
                "final_speaker": "system",
                "step_name": "install_failed_residual",
            }

        if receipt.outcome != "ready" or len(receipt.residual) > 0:
            runtime.server_repo.update_install_intent_status(intent.operation_id, "unknown")
            runtime.journal.record_system_error(
                scope_kind="session",
                scope_id=runtime.session_id,
                step="install_unknown",
                detail="Installer outcome remained unknown after reconciliation.",
                needs_reconciliation=True,
            )
            return {
                "close_reason": "internal_error",
                "final_message": INTERNAL_ERROR_USER_MESSAGE,
                "final_speaker": "system",
                "step_name": "install_unknown",
                "needs_reconciliation": True,
            }

        # Ready verified -> atomic SQLite commit with independent reconciliation on failure.
        try:
            runtime.server_repo.commit_server_from_intent(
                intent.operation_id,
                intent.server_id,
                ready_verified=True,
            )
            runtime.journal.record_add_step(
                scope_kind="session",
                scope_id=runtime.session_id,
                step="commit",
                outcome="committed",
                operation_id=intent.operation_id,
                server_id=intent.server_id,
            )
            return {
                "close_reason": "added",
                "final_message": f"Сервер «{intent.server_name}» добавлен в список.",
                "final_speaker": "system",
                "step_name": "commit",
            }
        except StorageUnavailableError:
            reconciled = runtime.server_repo.reconcile_commit(intent.operation_id, intent.server_id)
            if reconciled.status == "owned_committed":
                return {
                    "close_reason": "added",
                    "final_message": f"Сервер «{intent.server_name}» добавлен в список.",
                    "final_speaker": "system",
                    "step_name": "commit_reconciled",
                }
            if reconciled.status == "absent" and reconciled.can_compensate:
                comp_outcome, comp_residual = await runtime.installer.compensate(
                    intent=intent,
                    credentials=runtime.transport_credentials,
                )
                runtime.journal.record_add_step(
                    scope_kind="session",
                    scope_id=runtime.session_id,
                    step="compensate",
                    outcome=comp_outcome,
                    details={"residual": list(comp_residual)},
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                )
            return {
                "close_reason": "internal_error",
                "final_message": INTERNAL_ERROR_USER_MESSAGE,
                "final_speaker": "system",
                "step_name": "commit_failed",
                "needs_reconciliation": reconciled.needs_reconciliation,
            }

    def route_after_inspect(state: _AddState) -> str:
        nxt = state.get("next_action", "end")
        if nxt == "wait_question":
            return "wait_question"
        if nxt == "curate":
            return "curate"
        return END

    def route_after_curate(state: _AddState) -> str:
        if state.get("next_action") == "wait_card":
            return "wait_card"
        return END

    def route_after_wait_card(state: _AddState) -> str:
        decision = state.get("card_decision")
        if decision == "confirm":
            return "install"
        if decision == "remark":
            return "curate"
        return END

    graph = StateGraph(_AddState)
    graph.add_node("inspect", inspect_node)
    graph.add_node("wait_question", wait_question_node)
    graph.add_node("curate", curate_node)
    graph.add_node("wait_card", wait_card_node)
    graph.add_node("install", install_node)
    graph.add_edge(START, "inspect")
    graph.add_conditional_edges(
        "inspect",
        route_after_inspect,
        {"wait_question": "wait_question", "curate": "curate", END: END},
    )
    graph.add_edge("wait_question", "inspect")
    graph.add_conditional_edges(
        "curate",
        route_after_curate,
        {"wait_card": "wait_card", END: END},
    )
    graph.add_conditional_edges(
        "wait_card",
        route_after_wait_card,
        {"install": "install", "curate": "curate", END: END},
    )
    graph.add_edge("install", END)
    return graph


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

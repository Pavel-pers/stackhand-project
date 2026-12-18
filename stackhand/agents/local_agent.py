"""A07 & A08. Per-invocation LangGraph `StateGraph` subgraph for `local_agent`, handle bridge, and lifecycle sinks.

Implements:
- Real `langgraph.graph.StateGraph` (`build_local_agent_subgraph`, `compile_local_agent_subgraph`)
  operating in `per-invocation` mode (inherits parent `InMemorySaver` checkpointer under isolated
  per-invocation checkpoint namespaces; starts every invocation with fresh `LocalAgentRunState`,
  empty history, and 20 A/B read attempts).
- Pure JSON-native checkpoint serialization (`LocalAgentLangGraphState`, `local_agent_state_to_dict`,
  `local_agent_state_from_dict`) safe under `LANGGRAPH_STRICT_MSGPACK=true` with zero warnings.
- Direct integration with `H-P2` `HandleExecutor` (`stackhand.handles.HandleExecutor`,
  `available("local", server_tags)`, `validate_handle_arguments`, unified timeouts, `TransportFailure`
  to `HandleError(code="infra")`, token trimming, and unexpected-exception propagation) plus a clean
  extensible hook for Type A fixture overrides prior to H-P5 (`is_fixture=True`).
- Shared session POST budget (100 calls) and consecutive failure streaks `(H, K)` with parent
  `WorkGraphState`, propagating `model_limit`, `tool_limit`, `internal_error`, and `CancelledError`.
- U02 `agent.started` / `agent.finished` lifecycle sinks preserving `(session_id, run_id,
  parent_call_id, server_id)` correlation for Group E and replay.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, TypedDict, cast, runtime_checkable
from uuid import uuid4

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from stackhand.app.journal import JournalStore, redact_secrets
from stackhand.handles import (
    Arguments,
    HandleError,
    HandleExecutor,
    HandleImpl,
    HandleResult,
    HostReader,
    HostRuntimeContext,
    Observation,
    TransportFailure,
    ValidationContext,
    available,
    get_handle,
    infra_error,
    validate_handle_arguments,
)
from stackhand.inference import (
    AttemptAdmission,
    JournalEnv,
    TurnObserver,
    TurnRunner,
)

from .context import InstructionTemplate
from .executor import (
    ActionExecutionRequest,
    DispatchEventSink,
    HandleExecutionOutput,
    HandleReplayCallContext,
    ReplayHandleHandler,
    ReplayHandleReturn,
)
from .observability import (
    PROCESS_INSTANCE_ID,
    RoleTurnEventSink,
    TelemetryParentContext,
    build_validation_error_meta,
    call_method_with_supported_kwargs,
    call_with_supported_kwargs,
    collect_ssh_attempts_compat,
    compose_turn_event_sinks,
    extract_telemetry_meta_dict,
    invoke_flexible_id_factory,
    make_journal_turn_event_sink,
    mark_replay_propagating_exception,
    normalize_role_name,
    normalize_ssh_attempt_record,
)
from .projections import project_local_agent_server
from .prompts import load_local_agent_prompt
from .runtime import (
    SessionBudgetRegistry,
    compose_dispatch_sinks,
    compose_turn_observers,
    execute_role_turn,
    make_journal_dispatch_sink,
    make_journal_turn_observer,
)
from .serialization import dumps_model_json
from .state import (
    ConsecutiveFailures,
    ExecutedActionEvent,
    LocalAgentEvent,
    LocalAgentQuotas,
    LocalAgentRunState,
    RejectedAttemptEvent,
    WorkGraphState,
)
from .types import (
    CloseReason,
    EscalationKind,
    HandleCatalogSource,
    InvalidStateError,
)

DEFAULT_LOCAL_AGENT_RECURSION_LIMIT = 150
LOCAL_AGENT_EXEC_CONFIG_KEY = "local_agent_exec"

LocalAgentRoute = Literal["agent_turn", "finish_run", "end"]
LocalAgentOutcomeKind = Literal["answer", "escalate", "closed"]


def _default_utc_now() -> datetime:
    return datetime.now(UTC)


def _default_id_factory(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex}"


# ---------------------------------------------------------------------------
# U02 Agent Lifecycle Sinks (`agent.started` & `agent.finished`)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AgentRunEventRecord:
    """One recorded `agent.started` or `agent.finished` lifecycle event."""

    kind: Literal["agent.started", "agent.finished"]
    session_id: str
    run_id: str
    parent_call_id: str
    server_id: str | None
    payload: dict[str, Any]
    turn_id: str | None = None


@runtime_checkable
class AgentRunEventSink(Protocol):
    """Protocol for persisting `agent.started` and `agent.finished` lifecycle events."""

    def on_agent_started(
        self,
        *,
        session_id: str,
        run_id: str,
        parent_call_id: str,
        server_id: str,
        task: str,
        turn_id: str | None = None,
        ts: datetime | str | None = None,
        env: JournalEnv | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> None: ...

    def on_agent_finished(
        self,
        *,
        session_id: str,
        run_id: str,
        parent_call_id: str,
        result: Mapping[str, Any],
        server_id: str | None = None,
        turn_id: str | None = None,
        ts: datetime | str | None = None,
        env: JournalEnv | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        outcome: LocalAgentOutcomeKind | None = None,
        escalation_kind: str | None = None,
        close_reason: str | None = None,
        closed_event_id: str | None = None,
        duration_ns: int | None = None,
        duration_reason: str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> None: ...


class InMemoryAgentRunSink:
    """In-memory collector for `agent.started` / `agent.finished` lifecycle events."""

    def __init__(self) -> None:
        self.events: list[AgentRunEventRecord] = []
        self.started: list[AgentRunEventRecord] = []
        self.finished: list[AgentRunEventRecord] = []

    def on_agent_started(
        self,
        *,
        session_id: str,
        run_id: str,
        parent_call_id: str,
        server_id: str,
        task: str,
        turn_id: str | None = None,
        ts: datetime | str | None = None,
        env: JournalEnv | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> None:
        _ = (ts, env, is_fixture, fixture_ref, parent_context)
        rec = AgentRunEventRecord(
            kind="agent.started",
            session_id=session_id,
            run_id=run_id,
            parent_call_id=parent_call_id,
            server_id=server_id,
            payload={"server_id": server_id, "task": str(redact_secrets(task))},
            turn_id=turn_id,
        )
        self.events.append(rec)
        self.started.append(rec)

    def on_agent_finished(
        self,
        *,
        session_id: str,
        run_id: str,
        parent_call_id: str,
        result: Mapping[str, Any],
        server_id: str | None = None,
        turn_id: str | None = None,
        ts: datetime | str | None = None,
        env: JournalEnv | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        outcome: LocalAgentOutcomeKind | None = None,
        escalation_kind: str | None = None,
        close_reason: str | None = None,
        closed_event_id: str | None = None,
        duration_ns: int | None = None,
        duration_reason: str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> None:
        _ = (ts, env, is_fixture, fixture_ref, parent_context)
        payload: dict[str, Any] = {"result": redact_secrets(dict(result))}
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
        rec = AgentRunEventRecord(
            kind="agent.finished",
            session_id=session_id,
            run_id=run_id,
            parent_call_id=parent_call_id,
            server_id=server_id,
            payload=payload,
            turn_id=turn_id,
        )
        self.events.append(rec)
        self.finished.append(rec)


class JournalStoreAgentRunSink:
    """Production adapter writing `agent.started` and `agent.finished` directly to U02 `JournalStore`."""

    def __init__(
        self,
        store: JournalStore,
        *,
        clock_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = store
        self._clock_fn = clock_fn

    @property
    def store(self) -> JournalStore:
        return self._store

    @property
    def clock_fn(self) -> Callable[[], datetime] | None:
        return self._clock_fn

    def _resolve_ts(self, ts: datetime | str | None) -> datetime | str | None:
        if ts is not None:
            return ts
        if self._clock_fn is not None:
            return self._clock_fn()
        return None

    def on_agent_started(
        self,
        *,
        session_id: str,
        run_id: str,
        parent_call_id: str,
        server_id: str,
        task: str,
        turn_id: str | None = None,
        ts: datetime | str | None = None,
        env: JournalEnv | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> None:
        call_method_with_supported_kwargs(
            self._store,
            "record_agent_started",
            session_id,
            run_id=run_id,
            parent_call_id=parent_call_id,
            server_id=server_id,
            task=str(redact_secrets(task)),
            role="local",
            turn_id=turn_id,
            ts=self._resolve_ts(ts),
            env=env,
            is_fixture=is_fixture,
            fixture_ref=fixture_ref,
            parent_context=parent_context,
        )

    def on_agent_finished(
        self,
        *,
        session_id: str,
        run_id: str,
        parent_call_id: str,
        result: Mapping[str, Any],
        server_id: str | None = None,
        turn_id: str | None = None,
        ts: datetime | str | None = None,
        env: JournalEnv | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        outcome: LocalAgentOutcomeKind | None = None,
        escalation_kind: str | None = None,
        close_reason: str | None = None,
        closed_event_id: str | None = None,
        duration_ns: int | None = None,
        duration_reason: str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> None:
        call_method_with_supported_kwargs(
            self._store,
            "record_agent_finished",
            session_id,
            run_id=run_id,
            parent_call_id=parent_call_id,
            result=redact_secrets(dict(result)),
            server_id=server_id,
            role="local",
            turn_id=turn_id,
            ts=self._resolve_ts(ts),
            env=env,
            is_fixture=is_fixture,
            fixture_ref=fixture_ref,
            outcome=outcome,
            escalation_kind=escalation_kind,
            close_reason=close_reason,
            closed_event_id=closed_event_id,
            duration_ns=duration_ns,
            duration_reason=duration_reason,
            parent_context=parent_context,
        )


class CompositeAgentRunSink:
    """Fan-out `AgentRunEventSink` delivering `agent.started` / `agent.finished` to multiple sinks."""

    def __init__(self, sinks: tuple[AgentRunEventSink, ...]) -> None:
        self._sinks = sinks

    def on_agent_started(self, **kwargs: Any) -> None:
        for sink in self._sinks:
            call_with_supported_kwargs(sink.on_agent_started, **kwargs)

    def on_agent_finished(self, **kwargs: Any) -> None:
        for sink in self._sinks:
            call_with_supported_kwargs(sink.on_agent_finished, **kwargs)


def make_journal_agent_run_sink(
    journal: JournalStore | None,
    *,
    clock_fn: Callable[[], datetime] | None = None,
) -> AgentRunEventSink | None:
    """Wrap a U02 `JournalStore` in `JournalStoreAgentRunSink` when present."""
    if journal is None:
        return None
    return JournalStoreAgentRunSink(journal, clock_fn=clock_fn)


def compose_agent_run_sinks(*sinks: AgentRunEventSink | None) -> AgentRunEventSink | None:
    """Combine non-None agent run sinks while flattening composites and deduplicating identical sinks/stores."""
    unique: list[AgentRunEventSink] = []
    seen_ids: set[int] = set()
    seen_stores: dict[int, int] = {}

    def _add(item: AgentRunEventSink | None) -> None:
        if item is None:
            return
        if isinstance(item, CompositeAgentRunSink):
            for child in item._sinks:
                _add(child)
            return
        if isinstance(item, JournalStoreAgentRunSink):
            store_key = id(item.store)
            if store_key in seen_stores:
                existing_idx = seen_stores[store_key]
                existing = unique[existing_idx]
                if (
                    isinstance(existing, JournalStoreAgentRunSink)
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
    return CompositeAgentRunSink(tuple(unique))


# ---------------------------------------------------------------------------
# Handle Execution Bridge (Real H-P2 HandleExecutor + Extensible Type A Hook)
# ---------------------------------------------------------------------------


TypeAHandleHook = Callable[
    [str, Arguments, HostReader | None, HostRuntimeContext, float],
    Awaitable[HandleResult | None] | HandleResult | None,
]


@dataclass(frozen=True)
class FixtureHandleOverride:
    """Explicit fixture override for one catalog handle, tagged `is_fixture=True` in U02."""

    handler: HandleImpl | None = None
    fixture_ref: str = "fixture://handle"
    context_handler: ReplayHandleHandler | None = None

    def __post_init__(self) -> None:
        if self.handler is None and self.context_handler is None:
            raise ValueError("FixtureHandleOverride requires either 'handler' or 'context_handler'.")


def _build_replay_call_context(
    request: ActionExecutionRequest,
    *,
    handle_name: str,
) -> HandleReplayCallContext:
    return HandleReplayCallContext(
        scope_kind=request.scope_kind,
        scope_id=request.session_id or "",
        run_id=request.run_id,
        call_id=request.call_id,
        parent_call_id=request.parent_call_id,
        turn_id=request.turn_id or "",
        model_call_id=request.model_call_id or "",
        server_id=request.server_id,
        role=normalize_role_name(request.role),
        handle_name=handle_name,
        arguments=deepcopy(dict(request.arguments)),
    )


def _normalize_context_handler_output(
    raw_out: Any,
    *,
    handle_name: str,
    default_fixture_ref: str,
    ssh_attempts: Sequence[Mapping[str, Any]] = (),
) -> HandleExecutionOutput:
    if isinstance(raw_out, HandleExecutionOutput):
        res = raw_out.result
        eff_ref = raw_out.fixture_ref or default_fixture_ref
        eff_meta = (
            raw_out.telemetry_meta
            if raw_out.telemetry_meta is not None
            else extract_telemetry_meta_dict(res)
        )
        eff_attempts = raw_out.ssh_attempts if raw_out.ssh_attempts else tuple(ssh_attempts)
        return HandleExecutionOutput(
            result=res,
            is_fixture=True,
            fixture_ref=eff_ref,
            telemetry_meta=eff_meta,
            ssh_attempts=eff_attempts,
        )
    if isinstance(raw_out, (Observation, HandleError)):
        return HandleExecutionOutput(
            result=raw_out,
            is_fixture=True,
            fixture_ref=default_fixture_ref,
            telemetry_meta=extract_telemetry_meta_dict(raw_out),
            ssh_attempts=tuple(ssh_attempts),
        )
    raise TypeError(
        f"Context/replay handle handler for {handle_name!r} returned unsupported type "
        f"{type(raw_out).__name__}; expected HandleResult or HandleExecutionOutput."
    )


class LocalHandleDispatcher:
    """Executes local-agent handles via real H-P2 `HandleExecutor` with clean Type A & O-04 replay hooks.

    Execution order:
    1. Canonical catalog lookup & strict `available("local", server_tags)` tag/role gate.
    2. Strict Pydantic argument validation against `handle.arguments`.
    3. Strict O-04 `replay_handle_handler` when configured (runs real `validate_handle_arguments`
       BEFORE invoking the handler; NEVER falls back to live `HandleExecutor`; marks and propagates
       handler exceptions cleanly; tags substituted outputs `is_fixture=True`).
    4. Explicit `fixture_handle_overrides` (runs real `validate_handle_arguments` + timeout +
       `TransportFailure` mapping + token trimming, and tags `is_fixture=True`).
    5. Explicit `type_a_handler` fixture hook when set and `handle.kind == "A"` (runs real
       `validate_handle_arguments` BEFORE calling the hook, takes precedence over
       `HandleExecutor` even after H-P5 registers Type A handles, and tags `is_fixture=True`).
    6. Real `HandleExecutor.execute(...)` for all implemented handles (all 10 Type B handles,
       plus H-P5 Type A handles when `type_a_handler is None`), tagged `is_fixture=False`.
    """

    def __init__(
        self,
        *,
        handle_executor: HandleExecutor | None = None,
        fixture_handle_overrides: Mapping[str, HandleImpl | FixtureHandleOverride] | None = None,
        type_a_handler: TypeAHandleHook | None = None,
        replay_handle_handler: ReplayHandleHandler | None = None,
        default_fixture_ref: str = "fixture://handle",
    ) -> None:
        self._executor = handle_executor if handle_executor is not None else HandleExecutor()
        self._overrides: dict[str, FixtureHandleOverride] = {}
        if fixture_handle_overrides is not None:
            for name, raw in fixture_handle_overrides.items():
                if isinstance(raw, FixtureHandleOverride):
                    self._overrides[name] = raw
                else:
                    self._overrides[name] = FixtureHandleOverride(
                        handler=raw,
                        fixture_ref=f"{default_fixture_ref}/{name}",
                    )
        self._type_a_handler = type_a_handler
        self._replay_handle_handler = replay_handle_handler
        self._default_fixture_ref = default_fixture_ref

    @property
    def handle_executor(self) -> HandleExecutor:
        return self._executor

    @property
    def replay_handle_handler(self) -> ReplayHandleHandler | None:
        return self._replay_handle_handler

    async def execute(
        self,
        request: ActionExecutionRequest,
        *,
        reader: HostReader | None,
        context: HostRuntimeContext,
        server_tags: Sequence[str],
    ) -> HandleExecutionOutput:
        """Execute one admitted local-agent handle and return result with per-observation fixture tags."""
        handle_name = request.name
        handle = get_handle(handle_name)

        allowed = available("local", server_tags)
        if handle_name not in allowed:
            raise PermissionError(
                f"Ручка {handle_name!r} недоступна для локального агента с тегами {tuple(server_tags)!r}."
            )

        if isinstance(request.parsed_model, handle.arguments):
            typed_args: Arguments = request.parsed_model
        else:
            typed_args = handle.arguments.model_validate(request.arguments)

        effective_timeout = float(handle.timeout_s)
        pre_ctx = ValidationContext(
            backup_paths=context.backup_paths,
            configured_https_sites=frozenset(context.https_sites.keys()),
        )

        # 0. Strict O-04 offline replay handle handler (pre-validation first; ZERO fallback to live HandleExecutor!)
        if self._replay_handle_handler is not None:
            pre_err = validate_handle_arguments(handle_name, typed_args, pre_ctx)
            if pre_err is not None:
                err_meta = build_validation_error_meta(handle_name, typed_args, pre_err)
                annotated_err = pre_err.with_telemetry_meta(err_meta)
                return HandleExecutionOutput(
                    result=annotated_err,
                    is_fixture=False,
                    fixture_ref=None,
                    telemetry_meta=err_meta.to_safe_dict(),
                    ssh_attempts=(),
                )
            replay_ctx = _build_replay_call_context(request, handle_name=handle_name)
            try:
                maybe_replay = self._replay_handle_handler(replay_ctx)
                raw_replay_out = (
                    await maybe_replay if inspect.isawaitable(maybe_replay) else maybe_replay
                )
                return _normalize_context_handler_output(
                    raw_replay_out,
                    handle_name=handle_name,
                    default_fixture_ref=f"replay://handle/{handle_name}",
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                mark_replay_propagating_exception(exc)
                raise

        # 1. Explicit fixture handle override (runs real pre-SSH semantic validation first!)
        override = self._overrides.get(handle_name)
        if override is not None:
            pre_err = validate_handle_arguments(handle_name, typed_args, pre_ctx)
            if pre_err is not None:
                err_meta = build_validation_error_meta(handle_name, typed_args, pre_err)
                annotated_err = pre_err.with_telemetry_meta(err_meta)
                return HandleExecutionOutput(
                    result=annotated_err,
                    is_fixture=False,
                    fixture_ref=None,
                    telemetry_meta=err_meta.to_safe_dict(),
                    ssh_attempts=(),
                )
            if override.context_handler is not None:
                ctx_handler = override.context_handler
                override_ctx = _build_replay_call_context(request, handle_name=handle_name)
                with collect_ssh_attempts_compat() as ssh_attempts:
                    timeout_cm = asyncio.timeout(effective_timeout)
                    try:
                        async with timeout_cm:
                            maybe_ctx_out = ctx_handler(override_ctx)
                            raw_ctx_out: Any = (
                                await maybe_ctx_out
                                if inspect.isawaitable(maybe_ctx_out)
                                else maybe_ctx_out
                            )
                    except TransportFailure as exc:
                        raw_ctx_out = exc.error
                    except TimeoutError:
                        if timeout_cm.expired():
                            raw_ctx_out = infra_error(
                                subcode="timeout",
                                comment=f"Время выполнения ручки {handle_name} истекло ({effective_timeout:g} с).",
                                example="Операция чтения не завершилась за отведённый таймаут.",
                            )
                        else:
                            raise
                if isinstance(raw_ctx_out, Observation) and context.count_tokens is not None:
                    raw_ctx_out = raw_ctx_out.bounded(context.count_tokens, limit=context.token_limit)
                return _normalize_context_handler_output(
                    raw_ctx_out,
                    handle_name=handle_name,
                    default_fixture_ref=override.fixture_ref,
                    ssh_attempts=ssh_attempts,
                )
            assert override.handler is not None
            override_fn = override.handler
            with collect_ssh_attempts_compat() as ssh_attempts:
                res = await self._run_with_timeout_and_budget(
                    handle_name=handle_name,
                    timeout_s=effective_timeout,
                    context=context,
                    coro_factory=lambda: override_fn(
                        typed_args,
                        cast(HostReader, reader),
                        context,
                        effective_timeout,
                    ),
                )
            return HandleExecutionOutput(
                result=res,
                is_fixture=True,
                fixture_ref=override.fixture_ref,
                telemetry_meta=extract_telemetry_meta_dict(res),
                ssh_attempts=tuple(ssh_attempts),
            )

        # 2. Explicit Type A fixture hook (only for kind == "A"; runs real validate_handle_arguments
        # first and takes precedence over HandleExecutor even after H-P5 registers Type A handles).
        if self._type_a_handler is not None and handle.kind == "A":
            pre_err = validate_handle_arguments(handle_name, typed_args, pre_ctx)
            if pre_err is not None:
                err_meta = build_validation_error_meta(handle_name, typed_args, pre_err)
                annotated_err = pre_err.with_telemetry_meta(err_meta)
                return HandleExecutionOutput(
                    result=annotated_err,
                    is_fixture=False,
                    fixture_ref=None,
                    telemetry_meta=err_meta.to_safe_dict(),
                    ssh_attempts=(),
                )

            async def _invoke_hook() -> HandleResult:
                assert self._type_a_handler is not None
                maybe = self._type_a_handler(
                    handle_name,
                    typed_args,
                    reader,
                    context,
                    effective_timeout,
                )
                out = await maybe if inspect.isawaitable(maybe) else maybe
                if out is None:
                    raise NotImplementedError(
                        f"Реализация ручки {handle_name!r} не зарегистрирована в исполнителе."
                    )
                return out

            with collect_ssh_attempts_compat() as ssh_attempts:
                hook_res = await self._run_with_timeout_and_budget(
                    handle_name=handle_name,
                    timeout_s=effective_timeout,
                    context=context,
                    coro_factory=_invoke_hook,
                )
            return HandleExecutionOutput(
                result=hook_res,
                is_fixture=True,
                fixture_ref=f"{self._default_fixture_ref}/{handle_name}",
                telemetry_meta=extract_telemetry_meta_dict(hook_res),
                ssh_attempts=tuple(ssh_attempts),
            )

        # 3. Real HandleExecutor (all 10 Type B handles, plus H-P5 Type A handles when type_a_handler is None)
        if self._executor.is_implemented(handle_name):
            if reader is None:
                raise InvalidStateError(
                    f"Real HandleExecutor requires a HostReader to execute {handle_name!r}"
                )
            exec_with_tel = getattr(self._executor, "execute_with_telemetry", None)
            if callable(exec_with_tel):
                outcome = await exec_with_tel(
                    handle_name,
                    typed_args,
                    reader,
                    context,
                    role="local",
                    tags=server_tags,
                    timeout_s=effective_timeout,
                )
                return HandleExecutionOutput(
                    result=outcome.result,
                    is_fixture=False,
                    fixture_ref=None,
                    telemetry_meta=outcome.meta.to_safe_dict(),
                    ssh_attempts=tuple(
                        normalize_ssh_attempt_record(item) for item in outcome.ssh_attempts
                    ),
                )
            with collect_ssh_attempts_compat() as ssh_attempts:
                real_res = await self._executor.execute(
                    handle_name,
                    typed_args,
                    reader,
                    context,
                    role="local",
                    tags=server_tags,
                    timeout_s=effective_timeout,
                )
            return HandleExecutionOutput(
                result=real_res,
                is_fixture=False,
                fixture_ref=None,
                telemetry_meta=extract_telemetry_meta_dict(real_res),
                ssh_attempts=tuple(ssh_attempts),
            )

        raise NotImplementedError(
            f"Реализация ручки {handle_name!r} не зарегистрирована в исполнителе."
        )

    @staticmethod
    async def _run_with_timeout_and_budget(
        *,
        handle_name: str,
        timeout_s: float,
        context: HostRuntimeContext,
        coro_factory: Callable[[], Awaitable[HandleResult]],
    ) -> HandleResult:
        timeout_cm = asyncio.timeout(timeout_s)
        try:
            async with timeout_cm:
                result = await coro_factory()
        except TransportFailure as exc:
            return exc.error
        except TimeoutError:
            if timeout_cm.expired():
                return infra_error(
                    subcode="timeout",
                    comment=f"Время выполнения ручки {handle_name} истекло ({timeout_s:g} с).",
                    example="Операция чтения не завершилась за отведённый таймаут.",
                )
            raise

        if isinstance(result, Observation) and context.count_tokens is not None:
            result = result.bounded(context.count_tokens, limit=context.token_limit)
        return result


# ---------------------------------------------------------------------------
# Pure JSON-Native Serialization for `LocalAgentRunState` (Strict Msgpack Safe)
# ---------------------------------------------------------------------------


def _local_event_to_dict(event: LocalAgentEvent) -> dict[str, Any]:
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
    raise InvalidStateError(f"Unsupported local_agent event type: {type(event).__name__}")


def _local_event_from_dict(data: Mapping[str, Any]) -> LocalAgentEvent:
    kind = data.get("kind")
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
    if kind == "rejected_attempt":
        args = data.get("arguments")
        return RejectedAttemptEvent(
            count=int(data["count"]),
            name=data.get("name"),
            arguments=deepcopy(dict(args)) if isinstance(args, Mapping) else None,
            thinking=data.get("thinking"),
        )
    raise InvalidStateError(f"Unsupported serialized local_agent event kind: {kind!r}")


def local_agent_state_to_dict(state: LocalAgentRunState) -> dict[str, Any]:
    """Serialize `LocalAgentRunState` into a pure JSON-native dict safe for LangGraph checkpointers."""
    return {
        "thread_id": state.thread_id,
        "run_id": state.run_id,
        "parent_call_id": state.parent_call_id,
        "prompt": state.prompt,
        "server_projection": state.server_projection.to_wire_dict(),
        "server_tags": list(state.server_tags),
        "server_id": state.server_id,
        "history": [_local_event_to_dict(ev) for ev in state.history],
        "read_remaining": state.quotas.read_remaining,
        "active_diagnostic": state.active_diagnostic,
    }


def local_agent_state_from_dict(data: Mapping[str, Any]) -> LocalAgentRunState:
    """Reconstruct `LocalAgentRunState` losslessly from a pure JSON-native dict."""
    return LocalAgentRunState(
        thread_id=str(data["thread_id"]),
        run_id=str(data["run_id"]),
        parent_call_id=str(data["parent_call_id"]),
        prompt=str(data["prompt"]),
        server_projection=project_local_agent_server(data["server_projection"]),
        server_tags=tuple(str(t) for t in data.get("server_tags", ())),
        server_id=data.get("server_id"),
        history=[_local_event_from_dict(ev) for ev in data.get("history", ())],
        quotas=LocalAgentQuotas(read_remaining=int(data.get("read_remaining", 20))),
        active_diagnostic=data.get("active_diagnostic"),
    )


# ---------------------------------------------------------------------------
# Subgraph Runtime Context, Dependencies, Output Model & LangGraph State
# ---------------------------------------------------------------------------


@dataclass
class LocalAgentExecutionContext:
    """Non-checkpointed per-invocation runtime bag passed via `config['configurable']`."""

    reader: HostReader | None = None
    host_context: HostRuntimeContext = field(default_factory=HostRuntimeContext)
    admission: AttemptAdmission | None = None
    observer: TurnObserver | None = None
    event_sink: DispatchEventSink | None = None
    agent_run_sink: AgentRunEventSink | None = None
    turn_sink: RoleTurnEventSink | None = None
    parent_context: TelemetryParentContext | None = None
    handle_dispatcher: LocalHandleDispatcher | None = None


@dataclass
class LocalAgentSubgraphDeps:
    """Injected runtime dependencies for `build_local_agent_subgraph` (never checkpointed)."""

    turn_runner: TurnRunner
    instruction: InstructionTemplate | None = None
    handle_catalog: HandleCatalogSource = available
    handle_dispatcher: LocalHandleDispatcher | None = None
    budget_registry: SessionBudgetRegistry = field(default_factory=SessionBudgetRegistry)
    admission_factory: Callable[[str, Literal["work"], int], AttemptAdmission] | None = None
    journal: JournalStore | None = None
    observer: TurnObserver | None = None
    event_sink: DispatchEventSink | None = None
    agent_run_sink: AgentRunEventSink | None = None
    turn_sink: RoleTurnEventSink | None = None
    parent_context: TelemetryParentContext | None = None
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
    replay_handle_handler: ReplayHandleHandler | None = None

    def __post_init__(self) -> None:
        if self.instruction is None:
            self.instruction = load_local_agent_prompt()
        elif self.instruction.role != "local_agent":
            raise InvalidStateError(
                f"LocalAgentSubgraphDeps.instruction must target 'local_agent', "
                f"got {self.instruction.role!r}"
            )
        if self.handle_dispatcher is None:
            self.handle_dispatcher = LocalHandleDispatcher(
                replay_handle_handler=self.replay_handle_handler,
            )
        elif (
            self.replay_handle_handler is not None
            and self.handle_dispatcher.replay_handle_handler is None
        ):
            self.handle_dispatcher = LocalHandleDispatcher(
                handle_executor=self.handle_dispatcher.handle_executor,
                fixture_handle_overrides=dict(self.handle_dispatcher._overrides),
                type_a_handler=self.handle_dispatcher._type_a_handler,
                replay_handle_handler=self.replay_handle_handler,
                default_fixture_ref=self.handle_dispatcher._default_fixture_ref,
            )

    @property
    def effective_clock(self) -> Callable[[], datetime]:
        return self.clock_fn if self.clock_fn is not None else self.utc_now

    def next_run_id(self) -> str:
        if self.run_id_factory is not None:
            return self.run_id_factory()
        return self.id_factory("run")

    def next_turn_id(self, run_id: str, turn_no: int) -> str:
        if self.turn_id_factory is not None:
            return invoke_flexible_id_factory(self.turn_id_factory, run_id, turn_no)
        return f"{run_id}:turn-{turn_no}"

    def next_model_call_id(self) -> str:
        if self.model_call_id_factory is not None:
            return self.model_call_id_factory()
        return self.id_factory("mc")

    @property
    def resolved_instruction(self) -> InstructionTemplate:
        assert self.instruction is not None
        return self.instruction

    @property
    def resolved_handle_dispatcher(self) -> LocalHandleDispatcher:
        assert self.handle_dispatcher is not None
        return self.handle_dispatcher

    def resolve_admission(self, session_id: str, *, initial_used: int = 0) -> AttemptAdmission:
        if self.admission_factory is not None:
            return self.admission_factory(session_id, "work", initial_used)
        return self.budget_registry.get_or_create(session_id, "work", initial_used=initial_used)


@dataclass(frozen=True)
class LocalAgentRunResult:
    """Structured terminal result returned by one `per-invocation` local_agent subgraph run."""

    outcome: LocalAgentOutcomeKind
    run_id: str
    parent_call_id: str
    server_id: str
    session_model_calls: int
    consecutive_failures: ConsecutiveFailures
    text: str | None = None
    escalation_kind: EscalationKind | None = None
    terminal_call_id: str | None = None
    close_reason: CloseReason | None = None
    step_name: str | None = None
    last_turn_id: str | None = None
    last_model_call_id: str | None = None
    last_format_valid: bool | None = None
    last_executed: bool | None = None
    read_remaining: int = 20


class LocalAgentLangGraphState(TypedDict, total=False):
    """Pure JSON-native LangGraph state for one `per-invocation` `local_agent` subgraph run."""

    # Per-invocation entry inputs (all JSON-native, zero credentials!)
    session_id: str
    run_id: str
    parent_call_id: str
    parent_turn_id: str
    server_id: str
    server_name: str
    delegation_prompt: str
    server_projection: dict[str, Any]
    server_tags: list[str]

    # Shared session counters synced in & out with parent WorkGraphState
    session_model_calls: int
    consecutive_invalid: int
    consecutive_quota_refusal: int

    # Isolated run state
    run_state: dict[str, Any]
    turn_counter: int
    next_route: LocalAgentRoute
    run_started_mono_ns: int
    run_process_instance_id: str

    # Terminal outcome fields
    outcome_kind: LocalAgentOutcomeKind | None
    terminal_call_id: str | None
    answer_text: str | None
    escalation_kind: EscalationKind | None
    escalation_text: str | None
    closed_reason: CloseReason | None
    step_name: str | None
    last_turn_id: str | None
    last_model_call_id: str | None
    last_format_valid: bool | None
    last_executed: bool | None


def _extract_exec_ctx(config: RunnableConfig | None) -> LocalAgentExecutionContext | None:
    if not isinstance(config, Mapping):
        return None
    configurable = config.get("configurable")
    if not isinstance(configurable, Mapping):
        return None
    ctx = configurable.get(LOCAL_AGENT_EXEC_CONFIG_KEY)
    if isinstance(ctx, LocalAgentExecutionContext):
        return ctx
    return None


def _build_session_proxy(state: LocalAgentLangGraphState) -> WorkGraphState:
    """Create a minimal parent session shell carrying shared session budget & failure streaks."""
    return WorkGraphState(
        thread_id=str(state["session_id"]),
        initial_prompt="(delegated)",
        initial_prompt_received_at="1970-01-01T00:00:00Z",
        servers=(),
        consecutive_failures=ConsecutiveFailures(
            consecutive_invalid=int(state.get("consecutive_invalid", 0)),
            consecutive_quota_refusal=int(state.get("consecutive_quota_refusal", 0)),
        ),
        session_model_calls=int(state.get("session_model_calls", 0)),
        closed_reason=state.get("closed_reason"),
    )


def parse_local_agent_output(raw_output: Mapping[str, Any]) -> LocalAgentRunResult:
    """Convert raw `LocalAgentLangGraphState` output from `ainvoke` into `LocalAgentRunResult`."""
    outcome = cast(LocalAgentOutcomeKind, raw_output.get("outcome_kind") or "closed")
    run_id = str(raw_output["run_id"])
    parent_call_id = str(raw_output["parent_call_id"])
    server_id = str(raw_output["server_id"])
    session_model_calls = int(raw_output.get("session_model_calls", 0))
    failures = ConsecutiveFailures(
        consecutive_invalid=int(raw_output.get("consecutive_invalid", 0)),
        consecutive_quota_refusal=int(raw_output.get("consecutive_quota_refusal", 0)),
    )
    raw_rs = raw_output.get("run_state")
    read_remaining = (
        int(raw_rs.get("read_remaining", 20)) if isinstance(raw_rs, Mapping) else 20
    )

    if outcome == "answer":
        return LocalAgentRunResult(
            outcome="answer",
            run_id=run_id,
            parent_call_id=parent_call_id,
            server_id=server_id,
            session_model_calls=session_model_calls,
            consecutive_failures=failures,
            text=str(raw_output.get("answer_text") or ""),
            terminal_call_id=raw_output.get("terminal_call_id"),
            last_turn_id=raw_output.get("last_turn_id"),
            last_model_call_id=raw_output.get("last_model_call_id"),
            last_format_valid=raw_output.get("last_format_valid"),
            last_executed=raw_output.get("last_executed"),
            read_remaining=read_remaining,
        )

    if outcome == "escalate":
        return LocalAgentRunResult(
            outcome="escalate",
            run_id=run_id,
            parent_call_id=parent_call_id,
            server_id=server_id,
            session_model_calls=session_model_calls,
            consecutive_failures=failures,
            text=str(raw_output.get("escalation_text") or ""),
            escalation_kind=cast(EscalationKind, raw_output["escalation_kind"]),
            terminal_call_id=raw_output.get("terminal_call_id"),
            last_turn_id=raw_output.get("last_turn_id"),
            last_model_call_id=raw_output.get("last_model_call_id"),
            last_format_valid=raw_output.get("last_format_valid"),
            last_executed=raw_output.get("last_executed"),
            read_remaining=read_remaining,
        )

    return LocalAgentRunResult(
        outcome="closed",
        run_id=run_id,
        parent_call_id=parent_call_id,
        server_id=server_id,
        session_model_calls=session_model_calls,
        consecutive_failures=failures,
        close_reason=cast(CloseReason, raw_output.get("closed_reason") or "internal_error"),
        step_name=raw_output.get("step_name"),
        last_turn_id=raw_output.get("last_turn_id"),
        last_model_call_id=raw_output.get("last_model_call_id"),
        last_format_valid=raw_output.get("last_format_valid"),
        last_executed=raw_output.get("last_executed"),
        read_remaining=read_remaining,
    )


def format_delegate_outcome(result: LocalAgentRunResult) -> tuple[str, dict[str, Any]]:
    """Format a completed `LocalAgentRunResult` (`answer` or `escalate`) for parent `delegate`.

    Returns ``(tool_message_content, tool_finished_result_payload)``:
    - ``answer``: plain Russian text in ``ToolMessage.content`` (per context-assembly.md &
      orchestrator.md) and structured ``{"action": "answer", "text": ..., "run_id": ...,
      "server_id": ...}`` in U02 ``tool.finished``.
    - ``escalate``: compact JSON ``{"action":"escalate","kind":...,"text":...}`` in
      ``ToolMessage.content`` so orchestrator sees both escalation kind and facts, and
      structured ``{"action": "escalate", "kind": ..., "text": ..., "run_id": ...,
      "server_id": ...}`` in U02 ``tool.finished`` (directly compatible with Group E scoring).
    """
    if result.outcome == "answer":
        text = result.text or ""
        return (
            text,
            {
                "action": "answer",
                "text": text,
                "run_id": result.run_id,
                "server_id": result.server_id,
            },
        )
    if result.outcome == "escalate" and result.escalation_kind is not None:
        text = result.text or ""
        wire_obj = {
            "action": "escalate",
            "kind": result.escalation_kind,
            "text": text,
        }
        return (
            dumps_model_json(wire_obj),
            {
                "action": "escalate",
                "kind": result.escalation_kind,
                "text": text,
                "run_id": result.run_id,
                "server_id": result.server_id,
            },
        )
    raise InvalidStateError(
        f"format_delegate_outcome requires 'answer' or 'escalate', got {result.outcome!r}"
    )


# ---------------------------------------------------------------------------
# Real LangGraph `StateGraph` Subgraph Builder (A07 & A08)
# ---------------------------------------------------------------------------


def build_local_agent_subgraph(
    deps: LocalAgentSubgraphDeps,
) -> StateGraph[Any, Any, Any, Any]:
    """Build the canonical `per-invocation` LangGraph `StateGraph` for `local_agent`.

    Compile with `checkpointer=None` (default in `compile_local_agent_subgraph`) when invoked from
    inside the parent `work_graph` node so LangGraph automatically inherits the parent checkpointer
    under an isolated per-invocation checkpoint namespace.
    """

    def _resolve_sinks(
        exec_ctx: LocalAgentExecutionContext | None,
    ) -> tuple[
        TurnObserver | None,
        DispatchEventSink | None,
        AgentRunEventSink | None,
        RoleTurnEventSink | None,
        TelemetryParentContext | None,
    ]:
        observer = compose_turn_observers(
            exec_ctx.observer if exec_ctx is not None else None,
            make_journal_turn_observer(deps.journal),
            deps.observer,
        )
        event_sink = compose_dispatch_sinks(
            exec_ctx.event_sink if exec_ctx is not None else None,
            make_journal_dispatch_sink(deps.journal, clock_fn=deps.effective_clock),
            deps.event_sink,
        )
        agent_sink = compose_agent_run_sinks(
            exec_ctx.agent_run_sink if exec_ctx is not None else None,
            make_journal_agent_run_sink(deps.journal, clock_fn=deps.effective_clock),
            deps.agent_run_sink,
        )
        turn_sink = compose_turn_event_sinks(
            exec_ctx.turn_sink if exec_ctx is not None else None,
            make_journal_turn_event_sink(deps.journal, clock_fn=deps.effective_clock),
            deps.turn_sink,
        )
        parent_context = (
            exec_ctx.parent_context
            if exec_ctx is not None and exec_ctx.parent_context is not None
            else deps.parent_context
        )
        return observer, event_sink, agent_sink, turn_sink, parent_context

    async def init_run(
        state: LocalAgentLangGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        session_id = str(state["session_id"])
        run_id = str(state.get("run_id") or deps.next_run_id())
        parent_call_id = str(state["parent_call_id"])
        parent_turn_id = str(state.get("parent_turn_id") or "turn-1")
        server_id = str(state["server_id"])
        delegation_prompt = str(state["delegation_prompt"])
        server_tags = tuple(str(t) for t in state.get("server_tags", ()))
        projection = project_local_agent_server(state["server_projection"])

        run_state = LocalAgentRunState.new_run(
            thread_id=session_id,
            run_id=run_id,
            parent_call_id=parent_call_id,
            prompt=delegation_prompt,
            server_record=projection,
            server_tags=server_tags,
            server_id=server_id,
        )

        exec_ctx = _extract_exec_ctx(config)
        _, _, agent_sink, _, parent_context = _resolve_sinks(exec_ctx)
        run_started_mono_ns = time.monotonic_ns()
        if agent_sink is not None:
            call_with_supported_kwargs(
                agent_sink.on_agent_started,
                session_id=session_id,
                run_id=run_id,
                parent_call_id=parent_call_id,
                server_id=server_id,
                task=delegation_prompt,
                turn_id=parent_turn_id,
                ts=deps.effective_clock(),
                env=deps.env,
                is_fixture=deps.is_fixture,
                fixture_ref=deps.fixture_ref,
                parent_context=parent_context,
            )

        return {
            "run_id": run_id,
            "run_state": local_agent_state_to_dict(run_state),
            "turn_counter": 0,
            "next_route": "agent_turn",
            "run_started_mono_ns": run_started_mono_ns,
            "run_process_instance_id": PROCESS_INSTANCE_ID,
            "outcome_kind": None,
            "terminal_call_id": None,
            "answer_text": None,
            "escalation_kind": None,
            "escalation_text": None,
            "closed_reason": None,
            "step_name": None,
            "last_turn_id": None,
            "last_model_call_id": None,
            "last_format_valid": None,
            "last_executed": None,
        }

    async def agent_turn(
        state: LocalAgentLangGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        run_state = local_agent_state_from_dict(state["run_state"])
        session_proxy = _build_session_proxy(state)
        if session_proxy.closed_reason is not None:
            return {
                "outcome_kind": "closed",
                "closed_reason": session_proxy.closed_reason,
                "step_name": "closed_guard",
                "next_route": "finish_run",
            }

        turn_no = int(state.get("turn_counter", 0)) + 1
        turn_id = deps.next_turn_id(run_state.run_id, turn_no)
        model_call_id = deps.next_model_call_id()

        exec_ctx = _extract_exec_ctx(config)
        observer, event_sink, _, turn_sink, parent_context = _resolve_sinks(exec_ctx)
        admission = (
            exec_ctx.admission
            if exec_ctx is not None and exec_ctx.admission is not None
            else deps.resolve_admission(
                run_state.thread_id,
                initial_used=session_proxy.session_model_calls,
            )
        )
        dispatcher = (
            exec_ctx.handle_dispatcher
            if exec_ctx is not None and exec_ctx.handle_dispatcher is not None
            else deps.resolved_handle_dispatcher
        )
        reader = exec_ctx.reader if exec_ctx is not None else None
        host_context = (
            exec_ctx.host_context if exec_ctx is not None else HostRuntimeContext()
        )

        async def _execute_handle(req: ActionExecutionRequest) -> HandleExecutionOutput:
            return await dispatcher.execute(
                req,
                reader=reader,
                context=host_context,
                server_tags=run_state.server_tags,
            )

        exec_result = await execute_role_turn(
            state=run_state,
            instruction=deps.resolved_instruction,
            turn_runner=deps.turn_runner,
            admission=admission,
            session_id=run_state.thread_id,
            turn_id=turn_id,
            model_call_id=model_call_id,
            call_id_factory=deps.call_id_factory,
            session_state=session_proxy,
            handle_catalog=deps.handle_catalog,
            executor=_execute_handle,
            observer=observer,
            event_sink=event_sink,
            turn_sink=turn_sink,
            parent_context=parent_context,
            node_name="agent_turn",
            env=deps.env,
            is_fixture=deps.is_fixture,
            fixture_ref=deps.fixture_ref,
            utc_now=deps.effective_clock,
            clock_fn=deps.effective_clock,
        )

        decision = exec_result.decision
        base_update: dict[str, Any] = {
            "run_state": local_agent_state_to_dict(run_state),
            "turn_counter": turn_no,
            "session_model_calls": session_proxy.session_model_calls,
            "consecutive_invalid": session_proxy.consecutive_failures.consecutive_invalid,
            "consecutive_quota_refusal": session_proxy.consecutive_failures.consecutive_quota_refusal,
            "last_turn_id": turn_id,
            "last_model_call_id": model_call_id,
            "last_format_valid": decision.format_valid,
            "last_executed": decision.executed,
            "step_name": exec_result.step_name,
        }

        if decision.kind in ("retry", "continue"):
            return {
                **base_update,
                "next_route": "agent_turn",
            }

        if decision.kind == "finish_run":
            if decision.action_name == "answer":
                return {
                    **base_update,
                    "outcome_kind": "answer",
                    "terminal_call_id": decision.call_id,
                    "answer_text": decision.result_content or "",
                    "escalation_kind": None,
                    "escalation_text": None,
                    "closed_reason": None,
                    "next_route": "finish_run",
                }
            if decision.action_name == "escalate":
                return {
                    **base_update,
                    "outcome_kind": "escalate",
                    "terminal_call_id": decision.call_id,
                    "answer_text": None,
                    "escalation_kind": cast(EscalationKind, decision.escalation_kind),
                    "escalation_text": decision.result_content or "",
                    "closed_reason": None,
                    "next_route": "finish_run",
                }
            raise InvalidStateError(
                f"Unexpected local_agent terminal action: {decision.action_name!r}"
            )

        if decision.kind == "close":
            reason: CloseReason = decision.close_reason or "internal_error"
            return {
                **base_update,
                "outcome_kind": "closed",
                "closed_reason": reason,
                "step_name": exec_result.step_name or str(reason),
                "next_route": "finish_run",
            }

        raise InvalidStateError(
            f"Unexpected local_agent DispatchDecision.kind: {decision.kind!r}"
        )

    async def finish_run(
        state: LocalAgentLangGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        outcome: LocalAgentOutcomeKind = state.get("outcome_kind") or "closed"
        session_id = str(state["session_id"])
        run_id = str(state["run_id"])
        parent_call_id = str(state["parent_call_id"])
        server_id = str(state["server_id"])
        last_turn_id = state.get("last_turn_id")

        if outcome == "answer":
            result_payload: dict[str, Any] = {
                "action": "answer",
                "text": str(state.get("answer_text") or ""),
                "call_id": state.get("terminal_call_id"),
            }
            esc_kind: str | None = None
            close_reason_val: str | None = None
        elif outcome == "escalate":
            esc_kind = (
                str(state.get("escalation_kind"))
                if state.get("escalation_kind") is not None
                else None
            )
            close_reason_val = None
            result_payload = {
                "action": "escalate",
                "kind": esc_kind,
                "text": str(state.get("escalation_text") or ""),
                "call_id": state.get("terminal_call_id"),
            }
        else:
            esc_kind = None
            close_reason_val = str(state.get("closed_reason") or "internal_error")
            result_payload = {
                "action": "closed",
                "close_reason": close_reason_val,
            }

        raw_started_mono = state.get("run_started_mono_ns")
        raw_proc_id = state.get("run_process_instance_id")
        duration_ns: int | None
        duration_reason: str | None = None
        if (
            isinstance(raw_started_mono, int)
            and not isinstance(raw_started_mono, bool)
            and raw_proc_id == PROCESS_INSTANCE_ID
        ):
            duration_ns = max(0, time.monotonic_ns() - raw_started_mono)
        else:
            duration_ns = None
            duration_reason = "missing_monotonic_start"

        exec_ctx = _extract_exec_ctx(config)
        _, _, agent_sink, _, parent_context = _resolve_sinks(exec_ctx)
        if agent_sink is not None:
            call_with_supported_kwargs(
                agent_sink.on_agent_finished,
                session_id=session_id,
                run_id=run_id,
                parent_call_id=parent_call_id,
                result=result_payload,
                server_id=server_id,
                turn_id=last_turn_id,
                ts=deps.effective_clock(),
                env=deps.env,
                is_fixture=deps.is_fixture,
                fixture_ref=deps.fixture_ref,
                outcome=outcome,
                escalation_kind=esc_kind,
                close_reason=close_reason_val,
                closed_event_id=None,
                duration_ns=duration_ns,
                duration_reason=duration_reason,
                parent_context=parent_context,
            )

        return {"next_route": "end"}

    def _route(state: LocalAgentLangGraphState) -> str:
        nxt = state.get("next_route", "end")
        return END if nxt == "end" else nxt

    graph = StateGraph(LocalAgentLangGraphState)
    graph.add_node("init_run", init_run)
    graph.add_node("agent_turn", agent_turn)
    graph.add_node("finish_run", finish_run)

    graph.add_edge(START, "init_run")
    graph.add_conditional_edges(
        "init_run",
        _route,
        {"agent_turn": "agent_turn", END: END},
    )
    graph.add_conditional_edges(
        "agent_turn",
        _route,
        {"agent_turn": "agent_turn", "finish_run": "finish_run", END: END},
    )
    graph.add_edge("finish_run", END)
    return graph


def compile_local_agent_subgraph(
    deps: LocalAgentSubgraphDeps,
    *,
    checkpointer: InMemorySaver | None = None,
    recursion_limit: int = DEFAULT_LOCAL_AGENT_RECURSION_LIMIT,
) -> Any:
    """Compile the `per-invocation` local_agent `StateGraph`.

    Pass ``checkpointer=None`` (the default) when invoked inside a parent LangGraph node so the
    subgraph automatically inherits the parent's `InMemorySaver` checkpointer under an isolated
    per-invocation namespace.
    """
    compiled = build_local_agent_subgraph(deps).compile(
        checkpointer=checkpointer,
        name="local_agent",
    )
    return compiled.with_config({"recursion_limit": recursion_limit})


__all__ = [
    "DEFAULT_LOCAL_AGENT_RECURSION_LIMIT",
    "LOCAL_AGENT_EXEC_CONFIG_KEY",
    "AgentRunEventRecord",
    "AgentRunEventSink",
    "CompositeAgentRunSink",
    "FixtureHandleOverride",
    "HandleReplayCallContext",
    "InMemoryAgentRunSink",
    "JournalStoreAgentRunSink",
    "LocalAgentExecutionContext",
    "LocalAgentLangGraphState",
    "LocalAgentOutcomeKind",
    "LocalAgentRoute",
    "LocalAgentRunResult",
    "LocalAgentSubgraphDeps",
    "LocalHandleDispatcher",
    "ReplayHandleHandler",
    "ReplayHandleReturn",
    "TypeAHandleHook",
    "build_local_agent_subgraph",
    "compile_local_agent_subgraph",
    "compose_agent_run_sinks",
    "format_delegate_outcome",
    "local_agent_state_from_dict",
    "local_agent_state_to_dict",
    "make_journal_agent_run_sink",
    "parse_local_agent_output",
]

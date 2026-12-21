"""Shared handle execution dispatch pipeline for ``local_agent`` and ``inspector``.

Consolidates ``FixtureHandleOverride``, ``build_replay_call_context``,
``normalize_context_handler_output``, ``BaseHandleDispatcher``,
``LocalHandleDispatcher``, and ``InspectorHandleDispatcher`` so replay hooks,
fixture overrides, pre-SSH semantic validation, timeout/budget bounding,
SSH attempt collection, and real ``HandleExecutor`` execution share one
canonical implementation with zero private cross-module imports.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Literal, cast

from stackhand.handles import (
    Arguments,
    Handle,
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

from .executor import (
    ActionExecutionRequest,
    HandleExecutionOutput,
    HandleReplayCallContext,
    ReplayHandleHandler,
)
from .observability import (
    build_validation_error_meta,
    collect_ssh_attempts_compat,
    extract_telemetry_meta_dict,
    mark_replay_propagating_exception,
    normalize_role_name,
    normalize_ssh_attempt_record,
)
from .types import InvalidStateError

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
            raise ValueError(
                "FixtureHandleOverride requires either 'handler' or 'context_handler'."
            )


def build_replay_call_context(
    request: ActionExecutionRequest,
    *,
    handle_name: str,
) -> HandleReplayCallContext:
    """Build an O-04 ``HandleReplayCallContext`` from an admitted ``ActionExecutionRequest``."""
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


def normalize_context_handler_output(
    raw_out: Any,
    *,
    handle_name: str,
    default_fixture_ref: str,
    ssh_attempts: Sequence[Mapping[str, Any]] = (),
) -> HandleExecutionOutput:
    """Normalize a replay/context handler return value into ``HandleExecutionOutput``."""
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


class BaseHandleDispatcher:
    """Shared execution pipeline for catalog handle dispatchers (replay, override, live executor)."""

    def __init__(
        self,
        *,
        handle_executor: HandleExecutor | None = None,
        fixture_handle_overrides: Mapping[str, HandleImpl | FixtureHandleOverride] | None = None,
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
        self._replay_handle_handler = replay_handle_handler
        self._default_fixture_ref = default_fixture_ref

    @property
    def handle_executor(self) -> HandleExecutor:
        return self._executor

    @property
    def replay_handle_handler(self) -> ReplayHandleHandler | None:
        return self._replay_handle_handler

    @staticmethod
    def _validate_typed_args(request: ActionExecutionRequest, handle: Handle) -> Arguments:
        if isinstance(request.parsed_model, handle.arguments):
            return request.parsed_model
        return handle.arguments.model_validate(dict(request.arguments))

    @staticmethod
    def _pre_validate_args(
        handle_name: str,
        typed_args: Arguments,
        host_context: HostRuntimeContext,
    ) -> HandleExecutionOutput | None:
        pre_ctx = ValidationContext(
            backup_paths=host_context.backup_paths,
            configured_https_sites=frozenset(host_context.https_sites.keys()),
        )
        pre_err = validate_handle_arguments(handle_name, typed_args, pre_ctx)
        if pre_err is None:
            return None
        err_meta = build_validation_error_meta(handle_name, typed_args, pre_err)
        annotated_err = pre_err.with_telemetry_meta(err_meta)
        return HandleExecutionOutput(
            result=annotated_err,
            is_fixture=False,
            fixture_ref=None,
            telemetry_meta=err_meta.to_safe_dict(),
            ssh_attempts=(),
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

    async def _execute_replay_handler(
        self,
        request: ActionExecutionRequest,
        *,
        handle_name: str,
        typed_args: Arguments,
        host_context: HostRuntimeContext,
    ) -> HandleExecutionOutput:
        assert self._replay_handle_handler is not None
        pre_err_out = self._pre_validate_args(handle_name, typed_args, host_context)
        if pre_err_out is not None:
            return pre_err_out
        replay_ctx = build_replay_call_context(request, handle_name=handle_name)
        try:
            maybe_replay = self._replay_handle_handler(replay_ctx)
            raw_replay_out = (
                await maybe_replay if inspect.isawaitable(maybe_replay) else maybe_replay
            )
            return normalize_context_handler_output(
                raw_replay_out,
                handle_name=handle_name,
                default_fixture_ref=f"replay://handle/{handle_name}",
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            mark_replay_propagating_exception(exc)
            raise

    async def _execute_fixture_override(
        self,
        request: ActionExecutionRequest,
        *,
        override: FixtureHandleOverride,
        handle_name: str,
        typed_args: Arguments,
        reader: HostReader | None,
        host_context: HostRuntimeContext,
        timeout_s: float,
    ) -> HandleExecutionOutput:
        pre_err_out = self._pre_validate_args(handle_name, typed_args, host_context)
        if pre_err_out is not None:
            return pre_err_out
        if override.context_handler is not None:
            ctx_handler = override.context_handler
            override_ctx = build_replay_call_context(request, handle_name=handle_name)
            with collect_ssh_attempts_compat() as ssh_attempts:
                timeout_cm = asyncio.timeout(timeout_s)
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
                            comment=(
                                f"Время выполнения ручки {handle_name} истекло ({timeout_s:g} с)."
                            ),
                            example="Операция чтения не завершилась за отведённый таймаут.",
                        )
                    else:
                        raise
            if isinstance(raw_ctx_out, Observation) and host_context.count_tokens is not None:
                raw_ctx_out = raw_ctx_out.bounded(
                    host_context.count_tokens, limit=host_context.token_limit
                )
            return normalize_context_handler_output(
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
                timeout_s=timeout_s,
                context=host_context,
                coro_factory=lambda: override_fn(
                    typed_args,
                    cast(HostReader, reader),
                    host_context,
                    timeout_s,
                ),
            )
        return HandleExecutionOutput(
            result=res,
            is_fixture=True,
            fixture_ref=override.fixture_ref,
            telemetry_meta=extract_telemetry_meta_dict(res),
            ssh_attempts=tuple(ssh_attempts),
        )

    async def _dispatch_handle(
        self,
        request: ActionExecutionRequest,
        *,
        role: Literal["local", "inspector"],
        reader: HostReader | None,
        host_context: HostRuntimeContext,
        server_tags: Sequence[str] = (),
        timeout_s: float | None = None,
        permission_error_message: str,
        validate_args_eagerly: bool = False,
        check_implemented_first: bool = False,
        pre_live_hook: Callable[
            [Handle, Arguments, float],
            Awaitable[HandleExecutionOutput | None],
        ]
        | None = None,
    ) -> HandleExecutionOutput:
        handle_name = request.name
        handle = get_handle(handle_name)

        allowed = available(role, server_tags)
        if handle_name not in allowed:
            raise PermissionError(permission_error_message)

        typed_args: Arguments | None = (
            self._validate_typed_args(request, handle) if validate_args_eagerly else None
        )
        effective_timeout = float(handle.timeout_s if timeout_s is None else timeout_s)

        # 0. Strict O-04 offline replay handle handler (pre-validation first; ZERO fallback to live HandleExecutor!)
        if self._replay_handle_handler is not None:
            resolved_args = (
                typed_args
                if typed_args is not None
                else self._validate_typed_args(request, handle)
            )
            return await self._execute_replay_handler(
                request,
                handle_name=handle_name,
                typed_args=resolved_args,
                host_context=host_context,
            )

        # 1. Explicit fixture handle override (runs real pre-SSH semantic validation first!)
        override = self._overrides.get(handle_name)
        if override is not None:
            resolved_args = (
                typed_args
                if typed_args is not None
                else self._validate_typed_args(request, handle)
            )
            return await self._execute_fixture_override(
                request,
                override=override,
                handle_name=handle_name,
                typed_args=resolved_args,
                reader=reader,
                host_context=host_context,
                timeout_s=effective_timeout,
            )

        # 2. Optional role-specific pre-live hook (e.g., LocalHandleDispatcher Type A fixture hook)
        if pre_live_hook is not None:
            resolved_args = (
                typed_args
                if typed_args is not None
                else self._validate_typed_args(request, handle)
            )
            hook_out = await pre_live_hook(handle, resolved_args, effective_timeout)
            if hook_out is not None:
                return hook_out

        # 3. Real HandleExecutor
        if check_implemented_first and not self._executor.is_implemented(handle_name):
            raise NotImplementedError(
                f"Реализация ручки {handle_name!r} не зарегистрирована в исполнителе."
            )
        if reader is None:
            raise InvalidStateError(
                f"Real HandleExecutor requires a HostReader to execute {handle_name!r}"
            )
        live_args: Arguments | dict[str, Any] = (
            typed_args if typed_args is not None else dict(request.arguments)
        )
        outcome = await self._executor.execute_with_telemetry(
            handle_name,
            live_args,
            reader,
            host_context,
            role=role,
            tags=server_tags,
            timeout_s=effective_timeout if validate_args_eagerly else timeout_s,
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


class LocalHandleDispatcher(BaseHandleDispatcher):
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
        super().__init__(
            handle_executor=handle_executor,
            fixture_handle_overrides=fixture_handle_overrides,
            replay_handle_handler=replay_handle_handler,
            default_fixture_ref=default_fixture_ref,
        )
        self._type_a_handler = type_a_handler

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

        async def _type_a_hook(
            handle: Handle,
            typed_args: Arguments,
            effective_timeout: float,
        ) -> HandleExecutionOutput | None:
            if self._type_a_handler is None or handle.kind != "A":
                return None
            pre_err_out = self._pre_validate_args(handle_name, typed_args, context)
            if pre_err_out is not None:
                return pre_err_out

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

        return await self._dispatch_handle(
            request,
            role="local",
            reader=reader,
            host_context=context,
            server_tags=server_tags,
            permission_error_message=(
                f"Ручка {handle_name!r} недоступна для локального агента "
                f"с тегами {tuple(server_tags)!r}."
            ),
            validate_args_eagerly=True,
            check_implemented_first=True,
            pre_live_hook=_type_a_hook,
        )


class InspectorHandleDispatcher(BaseHandleDispatcher):
    """Executes admitted ``insp.*`` handles via real ``H-P2`` ``HandleExecutor`` over ``HostReader``.

    Supports optional per-handle fixture overrides (validated against canonical ``H-P1`` argument
    schemas before dispatch and marked ``is_fixture=True``).
    """

    def __init__(
        self,
        *,
        handle_executor: HandleExecutor | None = None,
        fixture_handle_overrides: Mapping[str, HandleImpl | FixtureHandleOverride] | None = None,
        replay_handle_handler: ReplayHandleHandler | None = None,
    ) -> None:
        super().__init__(
            handle_executor=handle_executor,
            fixture_handle_overrides=fixture_handle_overrides,
            replay_handle_handler=replay_handle_handler,
            default_fixture_ref="fixture://handle",
        )

    async def execute(
        self,
        req: ActionExecutionRequest,
        *,
        reader: HostReader | None,
        host_context: HostRuntimeContext,
        timeout_s: float | None = None,
    ) -> HandleExecutionOutput:
        """Execute one admitted ``insp.*`` handle and return ``HandleExecutionOutput``."""
        return await self._dispatch_handle(
            req,
            role="inspector",
            reader=reader,
            host_context=host_context,
            server_tags=(),
            timeout_s=timeout_s,
            permission_error_message=f"Ручка {req.name!r} недоступна для роли 'inspector'.",
            validate_args_eagerly=False,
            check_implemented_first=False,
        )


__all__ = [
    "BaseHandleDispatcher",
    "FixtureHandleOverride",
    "InspectorHandleDispatcher",
    "LocalHandleDispatcher",
    "TypeAHandleHook",
    "build_replay_call_context",
    "normalize_context_handler_output",
]

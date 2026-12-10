"""Unified handle registry and execution runtime binding CATALOG, validation, SSH, timeouts, and budgeting."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping
from types import MappingProxyType
from typing import Any

from ._context import HostRuntimeContext, WebAccessLogConfig, WebTargetConfig
from .catalog import HANDLES_BY_NAME, Arguments, RoleName, available, get_handle
from .inspection import (
    insp_account_rights,
    insp_backup_jobs,
    insp_docker_containers,
    insp_hardware,
    insp_os_packages,
    insp_path_check,
    insp_ports,
    insp_scheduler,
    insp_services_processes,
    insp_volumes,
    insp_web_logs,
    insp_web_sites,
)
from .oneshot import (
    docker_log_excerpt,
    docker_now_containers,
    host_log_excerpt,
    host_now_inventory,
    host_now_resources,
    host_path_size,
    host_ssh_access,
    web_access_excerpt,
    web_cert_expiry,
    web_now_probe,
)
from .results import HandleResult, Observation, infra_error
from .ssh import HostReader, TransportFailure
from .validation import ValidationContext, validate_handle_arguments

HandleImpl = Callable[[Arguments, HostReader, HostRuntimeContext, float], Awaitable[HandleResult]]

IMPLEMENTED_HANDLES: Mapping[str, HandleImpl] = MappingProxyType(
    {
        # Inspection handles (12)
        "insp.hardware": insp_hardware,
        "insp.os_packages": insp_os_packages,
        "insp.services_processes": insp_services_processes,
        "insp.ports": insp_ports,
        "insp.volumes": insp_volumes,
        "insp.scheduler": insp_scheduler,
        "insp.backup_jobs": insp_backup_jobs,
        "insp.web_sites": insp_web_sites,
        "insp.web_logs": insp_web_logs,
        "insp.docker_containers": insp_docker_containers,
        "insp.path_check": insp_path_check,
        "insp.account_rights": insp_account_rights,
        # Working Type B handles (10)
        "host.now_resources": host_now_resources,
        "host.now_inventory": host_now_inventory,
        "host.path_size": host_path_size,
        "host.log_excerpt": host_log_excerpt,
        "host.ssh_access": host_ssh_access,
        "web.now_probe": web_now_probe,
        "web.access_excerpt": web_access_excerpt,
        "web.cert_expiry": web_cert_expiry,
        "docker.now_containers": docker_now_containers,
        "docker.log_excerpt": docker_log_excerpt,
    }
)

# Verify at import time that every registered handler corresponds to a canonical CATALOG entry.
_UNKNOWN_IMPL_NAMES = set(IMPLEMENTED_HANDLES) - set(HANDLES_BY_NAME)
if _UNKNOWN_IMPL_NAMES:  # pragma: no cover
    raise RuntimeError(f"Зарегистрированы неизвестные ручки вне каталога: {sorted(_UNKNOWN_IMPL_NAMES)}")


class HandleExecutor:
    """Single runtime entry point executing catalog handles against a ``HostReader``.

    Enforces:
    1. Canonical catalog lookup and optional role/tag gating via ``available(role, tags)``.
    2. Strict Pydantic schema validation (if raw mapping passed) and pre-SSH semantic
       validation via ``validate_handle_arguments``.
    3. Unified deadline enforcement (default 30 s from ``Handle.timeout_s``, overridable).
    4. Clean ``TransportFailure`` -> ``HandleError(code='infra')`` mapping without retrying reads.
    5. Pass-through propagation of unexpected Python exceptions as system failures.
    6. Whole-envelope token budget trimming via ``Observation.bounded(count_tokens, limit)``.

    Extensible for H-P5 (14 Type A historical handles) via ``register()`` or ``handlers=...``.
    """

    def __init__(self, handlers: Mapping[str, HandleImpl] | None = None) -> None:
        initial = IMPLEMENTED_HANDLES if handlers is None else handlers
        self._handlers: dict[str, HandleImpl] = {}
        for name, impl in initial.items():
            self.register(name, impl)

    def register(self, handle_name: str, impl: HandleImpl) -> None:
        """Register or override an async implementation for a canonical catalog handle."""
        if handle_name not in HANDLES_BY_NAME:
            raise KeyError(f"Ручка {handle_name!r} отсутствует в едином каталоге CATALOG.")
        self._handlers[handle_name] = impl

    @property
    def implemented_names(self) -> frozenset[str]:
        return frozenset(self._handlers.keys())

    def is_implemented(self, handle_name: str) -> bool:
        return handle_name in self._handlers

    async def execute(
        self,
        handle_name: str,
        arguments: Arguments | Mapping[str, Any],
        reader: HostReader,
        context: HostRuntimeContext | None = None,
        *,
        role: RoleName | None = None,
        tags: Iterable[str] = (),
        timeout_s: float | None = None,
    ) -> HandleResult:
        """Execute one catalog handle and return ``Observation`` or ``HandleError``."""
        handle = get_handle(handle_name)

        if role is not None:
            allowed = available(role, tags)
            if handle_name not in allowed:
                raise PermissionError(
                    f"Ручка {handle_name!r} недоступна для роли {role!r} с тегами {tuple(tags)!r}."
                )

        if isinstance(arguments, Mapping):
            typed_args = handle.arguments.model_validate(arguments)
        elif isinstance(arguments, handle.arguments):
            typed_args = arguments
        else:
            raise TypeError(
                f"Для ручки {handle_name!r} ожидается {handle.arguments.__name__} или Mapping, "
                f"получено {type(arguments).__name__}."
            )

        impl = self._handlers.get(handle_name)
        if impl is None:
            raise NotImplementedError(f"Реализация ручки {handle_name!r} не зарегистрирована в исполнителе.")

        raw_timeout = handle.timeout_s if timeout_s is None else timeout_s
        if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, (int, float)) or raw_timeout <= 0:
            raise ValueError("Таймаут исполнения ручки должен быть положительным числом.")
        effective_timeout = float(raw_timeout)

        ctx = context if context is not None else HostRuntimeContext()

        # Pre-SSH semantic checks (window order, path NUL, configured HTTPS sites, backup_paths)
        pre_ctx = ValidationContext(
            backup_paths=ctx.backup_paths,
            configured_https_sites=frozenset(ctx.https_sites.keys()),
        )
        pre_err = validate_handle_arguments(handle_name, typed_args, pre_ctx)
        if pre_err is not None:
            return pre_err

        timeout_cm = asyncio.timeout(effective_timeout)
        try:
            async with timeout_cm:
                result = await impl(typed_args, reader, ctx, effective_timeout)
        except TransportFailure as exc:
            return exc.error
        except TimeoutError:
            if timeout_cm.expired():
                return infra_error(
                    subcode="timeout",
                    comment=f"Время выполнения ручки {handle_name} истекло ({effective_timeout:g} с).",
                    example="Операция чтения не завершилась за отведённый таймаут.",
                )
            raise

        if isinstance(result, Observation) and ctx.count_tokens is not None:
            result = result.bounded(ctx.count_tokens, limit=ctx.token_limit)

        return result


__all__ = [
    "IMPLEMENTED_HANDLES",
    "HandleExecutor",
    "HandleImpl",
    "HostRuntimeContext",
    "WebAccessLogConfig",
    "WebTargetConfig",
]

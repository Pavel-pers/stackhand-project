"""Shared internal predicates, formatters, and runtime helpers for ``stackhand.handles``."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, TypeGuard

if TYPE_CHECKING:
    from ._context import HostRuntimeContext
    from .catalog import Arguments
    from .results import HandleError
    from .ssh import TransportFailure

_FATAL_TRANSPORT_SUBCODES: frozenset[str] = frozenset({"unreachable", "timeout", "auth-rejected"})


def is_finite_number(value: Any) -> TypeGuard[int | float]:
    """Return ``True`` iff ``value`` is a non-bool finite ``int`` or ``float``."""
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(float(value))


def is_non_empty_str(value: Any) -> TypeGuard[str]:
    """Return ``True`` iff ``value`` is a ``str`` with at least one non-whitespace character."""
    return isinstance(value, str) and bool(value.strip())


def format_utc_iso(ts: float) -> str:
    """Format a Unix UTC timestamp as ISO-8601 with ``Z`` suffix (preserving sub-second precision)."""
    dt = datetime.fromtimestamp(float(ts), tz=UTC)
    if dt.microsecond == 0:
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return dt.isoformat().replace("+00:00", "Z")


def is_fatal_transport(exc: TransportFailure) -> bool:
    """Return ``True`` if ``exc`` represents a connection-level failure that aborts the handle call."""
    return exc.error.subcode in _FATAL_TRANSPORT_SUBCODES


def ctx_or_default(ctx: HostRuntimeContext | None) -> HostRuntimeContext:
    """Return ``ctx`` when supplied, otherwise construct a default ``HostRuntimeContext``."""
    if ctx is not None:
        return ctx
    from ._context import HostRuntimeContext

    return HostRuntimeContext()


def attach_validation_meta(
    handle_name: str,
    arguments: Arguments,
    error: HandleError,
) -> HandleError:
    """Attach secret-free pre-execution validation telemetry metadata to ``error``."""
    from .telemetry import build_validation_error_meta

    return error.with_telemetry_meta(build_validation_error_meta(handle_name, arguments, error))


__all__ = [
    "attach_validation_meta",
    "ctx_or_default",
    "format_utc_iso",
    "is_fatal_transport",
    "is_finite_number",
    "is_non_empty_str",
]

"""U12: OpenTelemetry -> Arize Phoenix instrumentation with strict client no-op and secret scrubbing."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import requests
from pydantic import SecretStr, ValidationError
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from stackhand.app.config import DEFAULT_PHOENIX_OTLP_ENDPOINT, AppRuntimeConfig
from stackhand.app.journal import assert_no_secrets
from stackhand.observability.contracts import (
    DEFAULT_PHOENIX_PROJECT,
    CorrelationStatus,
    SpanTreeVerificationResult,
    SpanTriple,
    TraceGap,
    TraceLookupReport,
    TraceMode,
    is_otel_trace_id,
    is_safe_technical_id,
    normalize_role_name,
)
from stackhand.observability.safe_log import (
    SafeSpanAttributes,
    contains_secret_or_forbidden_material,
    is_forbidden_export_key,
    validate_span_event_attributes,
    validate_span_name,
)

if TYPE_CHECKING:
    from opentelemetry.context import Context
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SpanExporter
    from opentelemetry.trace import Span, SpanKind, Tracer

_SpanKindName = Literal["client", "internal", "server"]


def _resolve_span_kind(kind_name: _SpanKindName) -> SpanKind:
    from opentelemetry.trace import SpanKind

    if kind_name == "client":
        return SpanKind.CLIENT
    if kind_name == "server":
        return SpanKind.SERVER
    return SpanKind.INTERNAL

SpanAttributePrimitive = str | bool | int | float
SpanAttributeValue = SpanAttributePrimitive | list[str] | list[bool] | list[int] | list[float]

_SAFE_CODE_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_SAFE_EVAL_UNIT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_SAFE_SPAN_ATTR_ALIASES: frozenset[str] = frozenset(
    field.alias for field in SafeSpanAttributes.model_fields.values() if field.alias is not None
)
_OPENINFERENCE_PASSTHROUGH_KEYS: frozenset[str] = frozenset(
    {
        "openinference.span.kind",
        "session.id",
        "input.value",
        "input.mime_type",
        "output.value",
        "output.mime_type",
        "tool.name",
        "tool.parameters",
        "metadata",
        "llm.model_name",
        "llm.provider",
        "llm.system",
        "llm.token_count.prompt",
        "llm.token_count.completion",
        "llm.token_count.total",
    }
)
_EXTRA_SAFE_STRUCTURAL_KEYS: frozenset[str] = frozenset(
    {
        "stackhand.scope_kind",
        "stackhand.scope_id",
        "stackhand.sli_excluded",
        "stackhand.preflight_operation_id",
        "stackhand.eval_unit_ref",
        "stackhand.repeat_no",
        "stackhand.node_name",
        "stackhand.interrupted",
        "stackhand.close_reason",
        "stackhand.closed_event_id",
        "stackhand.request.outcome",
        "stackhand.agent.outcome",
        "stackhand.escalation_kind",
        "stackhand.attempt_id",
    }
)
_SAFE_OTLP_BASE_HEADERS = frozenset(
    {
        "accept",
        "accept-encoding",
        "connection",
        "content-encoding",
        "content-length",
        "content-type",
        "host",
        "user-agent",
    }
)


def _sanitize_span_name(raw_name: str, *, fallback: str = "stackhand.span") -> str:
    candidate = raw_name.strip().lower() if isinstance(raw_name, str) else ""
    try:
        return validate_span_name(candidate)
    except ValueError:
        return fallback


def _sanitize_error_code(raw_code: str | None, *, fallback: str = "error") -> str:
    if not isinstance(raw_code, str):
        return fallback
    candidate = raw_code.strip().lower()
    if (
        candidate
        and _SAFE_CODE_RE.fullmatch(candidate)
        and not contains_secret_or_forbidden_material(candidate)
    ):
        return candidate
    return fallback


class _IsolatedOtlpSession(requests.Session):
    """Hardened ``requests.Session`` blocking env proxies, redirects, and ambient headers."""

    def __init__(self, *, allowed_header_names: Sequence[str] = ()) -> None:
        super().__init__()
        self.trust_env = False
        self.max_redirects = 0
        self._allowed_headers = _SAFE_OTLP_BASE_HEADERS | frozenset(
            name.strip().lower() for name in allowed_header_names if name.strip()
        )

    def send(
        self,
        request: requests.PreparedRequest,
        **kwargs: Any,
    ) -> requests.Response:
        kwargs["allow_redirects"] = False
        kwargs["proxies"] = {}
        if request.headers is not None:
            for hdr in list(request.headers.keys()):
                if hdr.lower() not in self._allowed_headers:
                    del request.headers[hdr]
        return super().send(request, **kwargs)


def _resolve_parent_otel_context(
    *,
    parent_span: ActiveTelemetrySpan | None = None,
    parent_context: Any | None = None,
) -> Context:
    """Resolve an explicit OTel ``Context`` without ever inheriting ambient global spans."""
    from opentelemetry.context import Context
    from opentelemetry.trace import Span, set_span_in_context

    if parent_span is not None:
        return parent_span.as_parent_context()
    if isinstance(parent_context, Context):
        return parent_context
    if parent_context is not None:
        if isinstance(parent_context, Span):
            return set_span_in_context(parent_context, Context())
        p_span = getattr(parent_context, "parent_span", None)
        if p_span is not None:
            if isinstance(p_span, ActiveTelemetrySpan):
                return p_span.as_parent_context()
            if isinstance(p_span, Span):
                return set_span_in_context(p_span, Context())
        as_parent = getattr(parent_context, "as_parent_context", None)
        if callable(as_parent):
            ctx = as_parent()
            if isinstance(ctx, Context):
                return ctx
        otel_ctx = getattr(parent_context, "otel_context", None)
        if isinstance(otel_ctx, Context):
            return otel_ctx
    return Context()


@dataclass(frozen=True)
class TraceSpanContext:
    """Active OpenTelemetry trace/span identifiers correlated into ``JournalStore``."""

    trace_id: str | None
    span_id: str | None
    parent_span_id: str | None = None

    @property
    def is_active(self) -> bool:
        return self.trace_id is not None and self.span_id is not None


class ActiveTelemetrySpan:
    """Explicit lifecycle handle for an OpenTelemetry span safe across async / LangGraph node boundaries.

    Unlike ``start_as_current_span``, this handle never mutates ``contextvars`` tokens, so starting
    a span in one LangGraph node (e.g. ``tool.started`` for ``delegate``) and ending it in another
    node (``tool.finished``) never triggers cross-context token detach errors.
    """

    def __init__(self, span: Span) -> None:
        self._span = span
        ctx = span.get_span_context()
        self._trace_id = f"{ctx.trace_id:032x}"
        self._span_id = f"{ctx.span_id:016x}"
        parent = getattr(span, "parent", None)
        self._parent_span_id: str | None = (
            f"{parent.span_id:016x}"
            if parent is not None and getattr(parent, "is_valid", False) and getattr(parent, "span_id", 0)
            else None
        )
        self._ended = False

    @property
    def trace_id(self) -> str:
        return self._trace_id

    @property
    def span_id(self) -> str:
        return self._span_id

    @property
    def parent_span_id(self) -> str | None:
        return self._parent_span_id

    @property
    def is_ended(self) -> bool:
        return self._ended

    def as_parent_context(self) -> Context:
        """Build an explicit OTel Context referencing this span as parent (isolated from ambient context)."""
        from opentelemetry.context import Context
        from opentelemetry.trace import set_span_in_context

        return set_span_in_context(self._span, Context())

    def add_event(
        self,
        name: str,
        attributes: Mapping[str, Any] | None = None,
    ) -> None:
        """Attach a strictly allowlisted span event validated via ``validate_span_event_attributes``."""
        if self._ended:
            return
        try:
            safe_name = validate_span_name(name)
            safe_attrs = validate_span_event_attributes(safe_name, attributes or {})
        except (ValueError, TypeError):
            self._span.add_event("stackhand.event.rejected", {"reason_code": "span_event_rejected"})
            return
        self._span.add_event(safe_name, safe_attrs)

    def end(
        self,
        *,
        error_code: str | None = None,
        error_message: str | None = None,
        attributes: Mapping[str, Any] | None = None,
    ) -> None:
        """Idempotently attach safe terminal attributes/error code status and end the span."""
        if self._ended:
            return
        self._ended = True
        if attributes:
            safe_attrs = sanitize_span_attributes(attributes)
            for attr_key, attr_val in safe_attrs.items():
                self._span.set_attribute(attr_key, attr_val)
        err_token = error_code if error_code is not None else error_message
        if err_token is not None:
            from opentelemetry.trace import Status, StatusCode

            safe_code = _sanitize_error_code(err_token, fallback="error")
            self._span.set_status(Status(StatusCode.ERROR, safe_code))
        self._span.end()


@dataclass(frozen=True)
class PhoenixSmokeResult:
    """Result of a live one-shot OTLP HTTP smoke probe against Arize Phoenix."""

    endpoint: str
    healthz_status: int | None
    otlp_http_statuses: tuple[int, ...]
    otlp_export_ok: bool
    trace_id: str | None
    model_span_id: str | None
    tool_span_id: str | None
    phoenix_trace_verified: bool
    detail: str


def _validate_extra_structural_attr(key: str, val: Any) -> SpanAttributePrimitive | None:
    if val is None:
        return None
    if key in ("stackhand.sli_excluded", "stackhand.interrupted"):
        return val if type(val) is bool else None
    if key == "stackhand.repeat_no":
        return val if type(val) is int and val >= 1 else None
    if not isinstance(val, str) or not val.strip():
        return None
    if contains_secret_or_forbidden_material(val):
        return None
    if key == "stackhand.scope_kind":
        return val if val in ("session", "operation", "process") else None
    if key in (
        "stackhand.scope_id",
        "stackhand.preflight_operation_id",
        "stackhand.closed_event_id",
        "stackhand.attempt_id",
    ):
        return val if is_safe_technical_id(val) else None
    if key == "stackhand.eval_unit_ref":
        return val if _SAFE_EVAL_UNIT_RE.fullmatch(val) else None
    if key in (
        "stackhand.node_name",
        "stackhand.close_reason",
        "stackhand.request.outcome",
        "stackhand.agent.outcome",
        "stackhand.escalation_kind",
    ):
        lowered = val.strip().lower()
        return lowered if _SAFE_CODE_RE.fullmatch(lowered) else None
    return None


def _validate_openinference_passthrough_attr(key: str, val: Any) -> SpanAttributePrimitive | None:
    if val is None:
        return None
    if key in (
        "llm.token_count.prompt",
        "llm.token_count.completion",
        "llm.token_count.total",
    ):
        return val if type(val) is int and val >= 0 else None
    if not isinstance(val, str):
        return None
    if contains_secret_or_forbidden_material(val):
        return None
    if key in ("input.value", "output.value", "tool.parameters", "metadata"):
        # Parse JSON and check nested keys/values so forbidden export keys never slip through!
        try:
            parsed = json.loads(val)
        except ValueError:
            return None
        if contains_secret_or_forbidden_material(parsed):
            return None
        return val
    return val


def sanitize_span_attributes(
    attributes: Mapping[str, Any] | None,
) -> dict[str, SpanAttributeValue]:
    """Strictly allowlist and validate OTel/OpenInference span attributes before export (01b / 01.5).

    Drops every non-allowlisted key, forbidden export key, secret, IP literal, and free-text field.
    Validates canonical keys through ``SafeSpanAttributes(strict=True, extra='forbid')``.
    """
    if not attributes:
        return {}

    safe_model_input: dict[str, Any] = {}
    passthrough_out: dict[str, SpanAttributeValue] = {}
    structural_out: dict[str, SpanAttributeValue] = {}

    for raw_key, raw_val in attributes.items():
        if not isinstance(raw_key, str) or not raw_key or raw_val is None:
            continue
        if raw_key in _SAFE_SPAN_ATTR_ALIASES:
            val_to_validate = raw_val
            if raw_key == "stackhand.role" and isinstance(raw_val, str):
                try:
                    val_to_validate = normalize_role_name(raw_val)
                except ValueError:
                    continue
            safe_model_input[raw_key] = val_to_validate
        elif raw_key in _OPENINFERENCE_PASSTHROUGH_KEYS:
            checked = _validate_openinference_passthrough_attr(raw_key, raw_val)
            if checked is not None:
                passthrough_out[raw_key] = checked
        elif raw_key in _EXTRA_SAFE_STRUCTURAL_KEYS:
            checked = _validate_extra_structural_attr(raw_key, raw_val)
            if checked is not None:
                structural_out[raw_key] = checked
        elif is_forbidden_export_key(raw_key):
            continue
        # All other keys are strictly dropped (pre-serialization data minimization).

    sanitized: dict[str, SpanAttributeValue] = {}
    if safe_model_input:
        try:
            validated = SafeSpanAttributes.model_validate(safe_model_input)
            sanitized.update(validated.to_otel_dict())
        except ValidationError:
            # Validate field-by-field so one bad optional attribute never drops valid technical IDs.
            for k, v in safe_model_input.items():
                try:
                    single = SafeSpanAttributes.model_validate({k: v})
                    sanitized.update(single.to_otel_dict())
                except ValidationError:
                    continue

    sanitized.update(passthrough_out)
    sanitized.update(structural_out)
    assert_no_secrets(sanitized)
    return sanitized


class TelemetryRecorder:
    """Isolated OpenTelemetry span recorder separating client (strict no-op) and stand (eval) modes.

    Uses a per-instance ``TracerProvider`` (never mutating global OTel state) so client and
    stand configurations remain cleanly isolated even within the same test process.
    """

    def __init__(
        self,
        *,
        env: Literal["client", "eval"],
        enabled: bool,
        service_name: str = "stackhand-backend",
        phoenix_otlp_endpoint: str | None = None,
        phoenix_api_key: SecretStr | None = None,
        otlp_headers: Mapping[str, str] | None = None,
        span_exporter: SpanExporter | None = None,
        use_simple_processor: bool = True,
        otlp_timeout_s: float = 5.0,
    ) -> None:
        self._owned_session: requests.Session | None = None
        if env == "client":
            if (
                enabled
                or phoenix_otlp_endpoint is not None
                or phoenix_api_key is not None
                or otlp_headers is not None
                or span_exporter is not None
            ):
                raise ValueError(
                    "Client environment forbids OpenTelemetry tracing and external span exporters."
                )
            self._env: Literal["client", "eval"] = "client"
            self._enabled = False
            self._service_name = service_name
            self._endpoint: str | None = None
            self._exporter_count = 0
            self._provider: TracerProvider | None = None
            self._tracer: Tracer | None = None
            return

        self._env = "eval"
        self._service_name = service_name
        if not enabled:
            self._enabled = False
            self._endpoint = None
            self._exporter_count = 0
            self._provider = None
            self._tracer = None
            return

        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor

        effective_endpoint = phoenix_otlp_endpoint or DEFAULT_PHOENIX_OTLP_ENDPOINT
        # Use direct Resource(...) instead of Resource.create(...) so OTEL_RESOURCE_ATTRIBUTES,
        # OTEL_SERVICE_NAME, and default env/host resource detectors can NEVER leak into exports.
        resource = Resource(
            {
                "service.name": service_name,
                "deployment.environment": "eval",
            }
        )
        provider = TracerProvider(resource=resource)
        resolved_headers: dict[str, str] = dict(otlp_headers) if otlp_headers else {}
        if phoenix_api_key is not None:
            raw_token = phoenix_api_key.get_secret_value().strip()
            if raw_token and "Authorization" not in resolved_headers:
                resolved_headers["Authorization"] = f"Bearer {raw_token}"

        if span_exporter is not None:
            exporter: SpanExporter = span_exporter
        else:
            otlp_session = _IsolatedOtlpSession(allowed_header_names=list(resolved_headers.keys()))
            self._owned_session = otlp_session
            otlp_exporter = OTLPSpanExporter(
                endpoint=effective_endpoint,
                headers=resolved_headers or None,
                timeout=otlp_timeout_s,
                session=otlp_session,
            )
            # Strip any ambient headers merged by OTel SDK from OTEL_EXPORTER_OTLP_*HEADERS env vars.
            client_obj = getattr(otlp_exporter, "_client", None)
            client_headers = getattr(client_obj, "_headers", None)
            if client_obj is not None and isinstance(client_headers, dict):
                explicit_lower = {k.lower(): v for k, v in resolved_headers.items()}
                cleaned_headers: dict[str, str] = {}
                for k, v in client_headers.items():
                    kl = k.lower()
                    if kl in ("content-type", "content-encoding") or kl in explicit_lower:
                        cleaned_headers[k] = v
                for k, v in resolved_headers.items():
                    cleaned_headers[k.lower()] = v
                client_obj._headers = cleaned_headers
            exporter = otlp_exporter

        processor = (
            SimpleSpanProcessor(exporter)
            if use_simple_processor
            else BatchSpanProcessor(exporter)
        )
        provider.add_span_processor(processor)

        self._enabled = True
        self._endpoint = None if span_exporter is not None else effective_endpoint
        self._exporter_count = 1
        self._provider = provider
        self._tracer = provider.get_tracer("stackhand.app.telemetry", "0.4.0")

    @classmethod
    def from_config(
        cls,
        config: AppRuntimeConfig,
        *,
        otlp_headers: Mapping[str, str] | None = None,
        span_exporter: SpanExporter | None = None,
        use_simple_processor: bool = True,
        otlp_timeout_s: float = 5.0,
    ) -> TelemetryRecorder:
        """Construct a ``TelemetryRecorder`` strictly obeying ``AppRuntimeConfig``."""
        if config.env == "client":
            if span_exporter is not None or otlp_headers is not None:
                raise ValueError("Client environment forbids attaching a span_exporter or OTLP headers.")
            return cls(env="client", enabled=False, service_name=config.service_name)
        return cls(
            env="eval",
            enabled=config.tracing_enabled,
            service_name=config.service_name,
            phoenix_otlp_endpoint=config.phoenix_otlp_endpoint,
            phoenix_api_key=config.phoenix_api_key,
            otlp_headers=otlp_headers,
            span_exporter=span_exporter,
            use_simple_processor=use_simple_processor,
            otlp_timeout_s=otlp_timeout_s,
        )

    @classmethod
    def disabled(cls, env: Literal["client", "eval"] = "client") -> TelemetryRecorder:
        """Build a strictly disabled zero-exporter recorder."""
        return cls(env=env, enabled=False)

    @property
    def env(self) -> Literal["client", "eval"]:
        return self._env

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    @property
    def exporter_count(self) -> int:
        return self._exporter_count

    @property
    def phoenix_otlp_endpoint(self) -> str | None:
        return self._endpoint

    @property
    def service_name(self) -> str:
        return self._service_name

    @property
    def tracer_provider(self) -> TracerProvider | None:
        return self._provider

    @contextmanager
    def _open_span(
        self,
        span_name: str,
        *,
        kind: _SpanKindName,
        base_attributes: Mapping[str, Any],
        extra_attributes: Mapping[str, Any] | None,
    ) -> Iterator[TraceSpanContext]:
        if not self._enabled or self._tracer is None:
            yield TraceSpanContext(trace_id=None, span_id=None)
            return

        from opentelemetry.trace import Status, StatusCode

        merged: dict[str, Any] = dict(base_attributes)
        if extra_attributes:
            merged.update(extra_attributes)
        safe_attrs = sanitize_span_attributes(merged)

        safe_name = _sanitize_span_name(span_name, fallback="stackhand.span")
        # Disable OTel's raw exception recording so exception messages/secrets never bypass minimization.
        with self._tracer.start_as_current_span(
            safe_name,
            kind=_resolve_span_kind(kind),
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            for attr_key, attr_val in safe_attrs.items():
                span.set_attribute(attr_key, attr_val)
            ctx = span.get_span_context()
            trace_id = f"{ctx.trace_id:032x}"
            span_id = f"{ctx.span_id:016x}"
            parent = getattr(span, "parent", None)
            parent_span_id = (
                f"{parent.span_id:016x}"
                if parent is not None
                and getattr(parent, "is_valid", False)
                and getattr(parent, "span_id", 0)
                else None
            )
            try:
                yield TraceSpanContext(
                    trace_id=trace_id,
                    span_id=span_id,
                    parent_span_id=parent_span_id,
                )
            except BaseException as exc:
                span.add_event(
                    "exception",
                    {
                        "exception.type": type(exc).__qualname__,
                        "error_code": "unhandled_exception",
                    },
                )
                span.set_status(Status(StatusCode.ERROR, "unhandled_exception"))
                raise

    @contextmanager
    def trace_model_call(
        self,
        *,
        session_id: str,
        role: str,
        turn_id: str,
        model_call_id: str,
        attempt_no: int,
        model: str | None = None,
        run_id: str | None = None,
        server_id: str | None = None,
        attributes: Mapping[str, Any] | None = None,
    ) -> Iterator[TraceSpanContext]:
        """Trace one physical model call attempt and yield correlated ``(trace_id, span_id)``."""
        base: dict[str, Any] = {
            "openinference.span.kind": "LLM",
            "stackhand.env": self._env,
            "stackhand.session_id": session_id,
            "stackhand.role": role,
            "stackhand.turn_id": turn_id,
            "stackhand.model_call_id": model_call_id,
            "stackhand.attempt_no": attempt_no,
        }
        if model is not None:
            base["llm.model_name"] = model
        if run_id is not None:
            base["stackhand.run_id"] = run_id
        if server_id is not None:
            base["stackhand.server_id"] = server_id

        with self._open_span(
            f"stackhand.model.{role}",
            kind="client",
            base_attributes=base,
            extra_attributes=attributes,
        ) as span_ctx:
            yield span_ctx

    @contextmanager
    def trace_tool_call(
        self,
        *,
        session_id: str,
        call_id: str,
        tool_name: str,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        model_call_id: str | None = None,
        server_id: str | None = None,
        attributes: Mapping[str, Any] | None = None,
    ) -> Iterator[TraceSpanContext]:
        """Trace one handle or tool execution and yield correlated ``(trace_id, span_id)``."""
        base: dict[str, Any] = {
            "openinference.span.kind": "TOOL",
            "stackhand.env": self._env,
            "stackhand.session_id": session_id,
            "stackhand.call_id": call_id,
            "tool.name": tool_name,
            "stackhand.tool_name": tool_name,
        }
        if run_id is not None:
            base["stackhand.run_id"] = run_id
        if parent_call_id is not None:
            base["stackhand.parent_call_id"] = parent_call_id
        if model_call_id is not None:
            base["stackhand.model_call_id"] = model_call_id
        if server_id is not None:
            base["stackhand.server_id"] = server_id

        with self._open_span(
            f"stackhand.tool.{tool_name}",
            kind="internal",
            base_attributes=base,
            extra_attributes=attributes,
        ) as span_ctx:
            yield span_ctx

    def _start_managed_span(
        self,
        span_name: str,
        *,
        kind: _SpanKindName,
        base_attributes: Mapping[str, Any],
        extra_attributes: Mapping[str, Any] | None,
        parent_span: ActiveTelemetrySpan | None = None,
        parent_context: Any | None = None,
    ) -> ActiveTelemetrySpan | None:
        if not self._enabled or self._tracer is None:
            return None
        merged: dict[str, Any] = dict(base_attributes)
        if extra_attributes:
            merged.update(extra_attributes)
        safe_attrs = sanitize_span_attributes(merged)
        resolved_ctx = _resolve_parent_otel_context(
            parent_span=parent_span,
            parent_context=parent_context,
        )
        safe_name = _sanitize_span_name(span_name, fallback="stackhand.span")
        span = self._tracer.start_span(
            safe_name,
            context=resolved_ctx,
            kind=_resolve_span_kind(kind),
        )
        for attr_key, attr_val in safe_attrs.items():
            span.set_attribute(attr_key, attr_val)
        return ActiveTelemetrySpan(span)

    def start_request_root_span(
        self,
        *,
        request_id: str,
        request_kind: str,
        scope_kind: str,
        scope_id: str,
        session_id: str | None = None,
        operation_id: str | None = None,
        preflight_operation_id: str | None = None,
        eval_unit_ref: str | None = None,
        repeat_no: int | None = None,
        sli_excluded: bool = False,
        attributes: Mapping[str, Any] | None = None,
    ) -> ActiveTelemetrySpan | None:
        """Start an isolated request root span with explicit empty ``Context()`` (01.1 / 01a)."""
        base: dict[str, Any] = {
            "stackhand.env": self._env,
            "stackhand.request_id": request_id,
            "stackhand.request_kind": request_kind,
            "stackhand.scope_kind": scope_kind,
            "stackhand.scope_id": scope_id,
            "stackhand.sli_excluded": bool(sli_excluded),
        }
        if self._env == "eval" and self._enabled:
            from stackhand.observability.openinference import (
                build_chain_or_agent_span_attributes,
            )

            base.update(
                build_chain_or_agent_span_attributes(
                    env="eval",
                    span_kind="CHAIN",
                    session_id=session_id,
                )
            )
        if session_id is not None:
            base["stackhand.session_id"] = session_id
        if operation_id is not None:
            base["stackhand.operation_id"] = operation_id
        if preflight_operation_id is not None:
            base["stackhand.preflight_operation_id"] = preflight_operation_id
        if eval_unit_ref is not None:
            base["stackhand.eval_unit_ref"] = eval_unit_ref
        if repeat_no is not None:
            base["stackhand.repeat_no"] = repeat_no
        return self._start_managed_span(
            f"stackhand.request.{request_kind}",
            kind="server",
            base_attributes=base,
            extra_attributes=attributes,
            parent_context=None,
        )

    def start_turn_span(
        self,
        *,
        scope_kind: str,
        scope_id: str,
        role: str,
        turn_id: str,
        request_id: str | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        node_name: str | None = None,
        attributes: Mapping[str, Any] | None = None,
        parent_span: ActiveTelemetrySpan | None = None,
        parent_context: Any | None = None,
    ) -> ActiveTelemetrySpan | None:
        """Start an explicit non-contextvar role turn span."""
        norm_role = normalize_role_name(role)
        base: dict[str, Any] = {
            "stackhand.env": self._env,
            "stackhand.scope_kind": scope_kind,
            "stackhand.scope_id": scope_id,
            "stackhand.role": norm_role,
            "stackhand.turn_id": turn_id,
        }
        if self._env == "eval" and self._enabled:
            from stackhand.observability.openinference import (
                build_chain_or_agent_span_attributes,
            )

            base.update(
                build_chain_or_agent_span_attributes(
                    env="eval",
                    span_kind="AGENT",
                    session_id=scope_id if scope_kind == "session" else None,
                )
            )
        if scope_kind == "session":
            base["stackhand.session_id"] = scope_id
        if request_id is not None:
            base["stackhand.request_id"] = request_id
        if run_id is not None:
            base["stackhand.run_id"] = run_id
        if parent_call_id is not None:
            base["stackhand.parent_call_id"] = parent_call_id
        if server_id is not None:
            base["stackhand.server_id"] = server_id
        if node_name is not None:
            base["stackhand.node_name"] = node_name
        return self._start_managed_span(
            f"stackhand.turn.{norm_role}",
            kind="internal",
            base_attributes=base,
            extra_attributes=attributes,
            parent_span=parent_span,
            parent_context=parent_context,
        )

    def start_agent_span(
        self,
        *,
        session_id: str,
        run_id: str,
        parent_call_id: str,
        role: str = "local",
        request_id: str | None = None,
        server_id: str | None = None,
        attributes: Mapping[str, Any] | None = None,
        parent_span: ActiveTelemetrySpan | None = None,
        parent_context: Any | None = None,
    ) -> ActiveTelemetrySpan | None:
        """Start an explicit non-contextvar local-agent run span."""
        norm_role = normalize_role_name(role)
        base: dict[str, Any] = {
            "stackhand.env": self._env,
            "stackhand.session_id": session_id,
            "stackhand.role": norm_role,
            "stackhand.run_id": run_id,
            "stackhand.parent_call_id": parent_call_id,
        }
        if self._env == "eval" and self._enabled:
            from stackhand.observability.openinference import (
                build_chain_or_agent_span_attributes,
            )

            base.update(
                build_chain_or_agent_span_attributes(
                    env="eval",
                    span_kind="AGENT",
                    session_id=session_id,
                )
            )
        if request_id is not None:
            base["stackhand.request_id"] = request_id
        if server_id is not None:
            base["stackhand.server_id"] = server_id
        return self._start_managed_span(
            f"stackhand.agent.{norm_role}",
            kind="internal",
            base_attributes=base,
            extra_attributes=attributes,
            parent_span=parent_span,
            parent_context=parent_context,
        )

    def start_model_span(
        self,
        *,
        session_id: str,
        role: str,
        turn_id: str,
        model_call_id: str,
        attempt_no: int,
        model: str | None = None,
        request_id: str | None = None,
        run_id: str | None = None,
        server_id: str | None = None,
        safe_input: Mapping[str, Any] | None = None,
        metadata: Mapping[str, Any] | None = None,
        attributes: Mapping[str, Any] | None = None,
        parent_span: ActiveTelemetrySpan | None = None,
        parent_context: Any | None = None,
    ) -> ActiveTelemetrySpan | None:
        """Start an explicit non-contextvar LLM span (returns ``None`` in client/disabled mode)."""
        norm_role = normalize_role_name(role)
        base: dict[str, Any] = {
            "stackhand.env": self._env,
            "stackhand.session_id": session_id,
            "stackhand.role": norm_role,
            "stackhand.turn_id": turn_id,
            "stackhand.model_call_id": model_call_id,
            "stackhand.attempt_no": attempt_no,
        }
        if self._env == "eval" and self._enabled:
            from stackhand.observability.openinference import build_llm_span_attributes

            try:
                base.update(
                    build_llm_span_attributes(
                        env="eval",
                        model_name=model or "unknown",
                        system="ollama",
                        safe_input=safe_input,
                        session_id=session_id,
                        metadata=metadata,
                    )
                )
            except (ValueError, TypeError):
                base["openinference.span.kind"] = "LLM"
                base["session.id"] = session_id
        if request_id is not None:
            base["stackhand.request_id"] = request_id
        if run_id is not None:
            base["stackhand.run_id"] = run_id
        if server_id is not None:
            base["stackhand.server_id"] = server_id
        return self._start_managed_span(
            f"stackhand.model.{norm_role}",
            kind="client",
            base_attributes=base,
            extra_attributes=attributes,
            parent_span=parent_span,
            parent_context=parent_context,
        )

    def start_tool_span(
        self,
        *,
        session_id: str,
        call_id: str,
        tool_name: str,
        request_id: str | None = None,
        turn_id: str | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        model_call_id: str | None = None,
        server_id: str | None = None,
        safe_input: Mapping[str, Any] | None = None,
        metadata: Mapping[str, Any] | None = None,
        attributes: Mapping[str, Any] | None = None,
        parent_span: ActiveTelemetrySpan | None = None,
        parent_context: Any | None = None,
    ) -> ActiveTelemetrySpan | None:
        """Start an explicit non-contextvar TOOL span (returns ``None`` in client/disabled mode)."""
        base: dict[str, Any] = {
            "stackhand.env": self._env,
            "stackhand.session_id": session_id,
            "stackhand.call_id": call_id,
            "stackhand.tool_name": tool_name,
        }
        if self._env == "eval" and self._enabled:
            from stackhand.observability.openinference import build_tool_span_attributes

            try:
                base.update(
                    build_tool_span_attributes(
                        env="eval",
                        tool_name=tool_name,
                        safe_input=safe_input,
                        session_id=session_id,
                        metadata=metadata,
                    )
                )
            except (ValueError, TypeError):
                base["openinference.span.kind"] = "TOOL"
                base["session.id"] = session_id
                base["tool.name"] = tool_name
        if request_id is not None:
            base["stackhand.request_id"] = request_id
        if turn_id is not None:
            base["stackhand.turn_id"] = turn_id
        if run_id is not None:
            base["stackhand.run_id"] = run_id
        if parent_call_id is not None:
            base["stackhand.parent_call_id"] = parent_call_id
        if model_call_id is not None:
            base["stackhand.model_call_id"] = model_call_id
        if server_id is not None:
            base["stackhand.server_id"] = server_id
        return self._start_managed_span(
            f"stackhand.tool.{tool_name}",
            kind="internal",
            base_attributes=base,
            extra_attributes=attributes,
            parent_span=parent_span,
            parent_context=parent_context,
        )

    def force_flush(self, timeout_millis: int = 5000) -> bool:
        """Flush buffered spans if tracing is active."""
        if self._provider is None:
            return True
        return bool(self._provider.force_flush(timeout_millis=timeout_millis))

    def shutdown(self) -> None:
        """Flush and shut down the isolated ``TracerProvider`` and owned OTLP HTTP session."""
        if self._provider is not None:
            self._provider.shutdown()
            self._provider = None
            self._tracer = None
            self._enabled = False
            self._exporter_count = 0
        if self._owned_session is not None:
            self._owned_session.close()
            self._owned_session = None


def _query_phoenix_for_trace(
    base_url: str,
    trace_id: str,
    timeout_s: float,
    *,
    project_identifier: str = DEFAULT_PHOENIX_PROJECT,
    headers: Mapping[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
) -> bool:
    """Verify via hardened ``stackhand.observability.phoenix`` that ``trace_id`` was indexed."""
    from stackhand.observability.phoenix import fetch_phoenix_trace_spans

    res = fetch_phoenix_trace_spans(
        base_url,
        project_identifier=project_identifier,
        trace_id=trace_id,
        limit=1000,
        timeout_s=timeout_s,
        headers=headers,
        mode="auto",
        transport=transport,
    )
    if not res.ok:
        return False
    norm = trace_id.strip().lower()
    return any(sp.trace_id == norm for sp in res.spans)


def lookup_trace(
    trace_id: str,
    *,
    engine: Engine,
    log_files: Sequence[str | Path] = (),
    phoenix_base_url: str | None = None,
    project_identifier: str = DEFAULT_PHOENIX_PROJECT,
    phoenix_mode: Literal["auto", "phoenix_client", "httpx", "httpx_otlpv1"] = "auto",
    timeout_s: float = 5.0,
    headers: Mapping[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
) -> TraceLookupReport:
    """Reconcile one ``trace_id`` across SQLite, JSON logs, fallback logs, and optional Arize Phoenix (01.7 / 01c)."""
    from stackhand.app.journal import (
        JournalEventRow,
        RequestRecordRow,
        build_verified_request_record,
    )

    if not isinstance(trace_id, str) or not trace_id.strip():
        raise ValueError("trace_id must be a non-empty string.")
    clean_trace_id = trace_id.strip()

    gaps: list[TraceGap] = []
    incomplete_reasons: list[str] = []

    def _add_gap(
        code: str,
        *,
        detail_code: str | None = None,
        event_id: str | None = None,
        span_id: str | None = None,
        seq: int | None = None,
    ) -> None:
        gaps.append(
            TraceGap(
                code=code,
                detail_code=detail_code,
                event_id=event_id,
                span_id=span_id,
                seq=seq,
            )
        )
        if code not in incomplete_reasons:
            incomplete_reasons.append(code)

    req_rows: list[RequestRecordRow] = []
    ev_rows: list[JournalEventRow] = []
    verified_req = None

    with Session(engine, expire_on_commit=False) as db_session:
        req_rows = list(
            db_session.scalars(
                select(RequestRecordRow).where(RequestRecordRow.trace_id == clean_trace_id)
            ).all()
        )
        if len(req_rows) > 1:
            _add_gap("duplicate_request_record")
        primary_req = req_rows[0] if req_rows else None
        if primary_req is not None:
            verified_req = build_verified_request_record(db_session, primary_req)
            ev_rows = list(
                db_session.scalars(
                    select(JournalEventRow)
                    .where(
                        (JournalEventRow.trace_id == clean_trace_id)
                        | (JournalEventRow.request_id == primary_req.request_id)
                    )
                    .order_by(
                        JournalEventRow.scope_kind.asc(),
                        JournalEventRow.scope_id.asc(),
                        JournalEventRow.seq.asc(),
                        JournalEventRow.event_id.asc(),
                    )
                ).all()
            )
        else:
            ev_rows = list(
                db_session.scalars(
                    select(JournalEventRow)
                    .where(JournalEventRow.trace_id == clean_trace_id)
                    .order_by(
                        JournalEventRow.scope_kind.asc(),
                        JournalEventRow.scope_id.asc(),
                        JournalEventRow.seq.asc(),
                        JournalEventRow.event_id.asc(),
                    )
                ).all()
            )

    sqlite_event_ids: list[str] = [r.event_id for r in ev_rows]
    sqlite_event_id_set = set(sqlite_event_ids)

    resolved_env: Literal["client", "eval"] | None = None
    resolved_trace_mode: TraceMode | None = None
    resolved_request_id: str | None = None
    resolved_scope_kind: Literal["session", "operation", "process"] | None = None
    resolved_scope_id: str | None = None

    if verified_req is not None:
        resolved_env = cast(Literal["client", "eval"], verified_req.env)
        resolved_trace_mode = (
            cast(TraceMode, verified_req.trace_mode)
            if verified_req.trace_mode in ("otel_eval", "local_client", "eval_untraced")
            else None
        )
        resolved_request_id = verified_req.request_id
        resolved_scope_kind = cast(Literal["session", "operation", "process"], verified_req.scope_kind)
        resolved_scope_id = verified_req.scope_id
        if verified_req.outcome is None:
            _add_gap("missing_request_terminal", detail_code=verified_req.duration_reason)
        if verified_req.duration_ns is None and verified_req.outcome is not None:
            _add_gap("duration_unavailable", detail_code=verified_req.duration_reason)
        if verified_req.wait_ns is None:
            _add_gap("wait_unavailable", detail_code=verified_req.wait_reason)

    legacy_detected = False
    expected_spans_by_id: dict[str, SpanTriple] = {}
    if verified_req is not None and verified_req.root_span_id is not None:
        expected_spans_by_id[verified_req.root_span_id] = SpanTriple(
            trace_id=verified_req.trace_id,
            span_id=verified_req.root_span_id,
            parent_span_id=None,
        )

    for ev in ev_rows:
        if resolved_env is None and ev.env in ("client", "eval"):
            resolved_env = cast(Literal["client", "eval"], ev.env)
        if resolved_trace_mode is None and ev.trace_mode in ("otel_eval", "local_client", "eval_untraced"):
            resolved_trace_mode = cast(TraceMode, ev.trace_mode)
        if resolved_request_id is None and ev.request_id is not None:
            resolved_request_id = ev.request_id
        if resolved_scope_kind is None and ev.scope_kind in ("session", "operation", "process"):
            resolved_scope_kind = cast(Literal["session", "operation", "process"], ev.scope_kind)
        if resolved_scope_id is None:
            resolved_scope_id = ev.scope_id
        if ev.schema_version < 2 or (ev.request_id is None and ev.trace_mode is None):
            legacy_detected = True
            _add_gap("legacy_uncorrelated_event", event_id=ev.event_id, seq=ev.seq)
        if ev.trace_id != clean_trace_id:
            _add_gap("event_trace_id_mismatch", event_id=ev.event_id, seq=ev.seq)
        if ev.span_id is not None and ev.span_id not in expected_spans_by_id:
            expected_spans_by_id[ev.span_id] = SpanTriple(
                trace_id=ev.trace_id or clean_trace_id,
                span_id=ev.span_id,
                parent_span_id=ev.parent_span_id,
            )

    # Scan JSON log files if provided
    json_log_event_ids: list[str] = []
    json_log_event_id_set: set[str] = set()
    fallback_log_count = 0

    for raw_path in log_files:
        log_path = Path(raw_path)
        if not log_path.is_file():
            _add_gap("log_file_missing")
            continue
        for line in log_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            try:
                rec = json.loads(stripped)
            except ValueError:
                _add_gap("malformed_json_log_line")
                continue
            if not isinstance(rec, Mapping):
                continue
            matches_trace = rec.get("trace_id") == clean_trace_id
            matches_req = resolved_request_id is not None and rec.get("request_id") == resolved_request_id
            if not (matches_trace or matches_req):
                continue

            if resolved_env is None and rec.get("env") in ("client", "eval"):
                resolved_env = cast(Literal["client", "eval"], rec["env"])
            if resolved_trace_mode is None and rec.get("trace_mode") in (
                "otel_eval",
                "local_client",
                "eval_untraced",
            ):
                resolved_trace_mode = cast(TraceMode, rec["trace_mode"])
            if resolved_request_id is None and isinstance(rec.get("request_id"), str):
                resolved_request_id = rec["request_id"]
            if resolved_scope_kind is None and rec.get("scope_kind") in ("session", "operation", "process"):
                resolved_scope_kind = cast(Literal["session", "operation", "process"], rec["scope_kind"])
            if resolved_scope_id is None and isinstance(rec.get("scope_id"), str):
                resolved_scope_id = rec["scope_id"]

            ev_id = rec.get("event_id") if isinstance(rec.get("event_id"), str) else None
            if rec.get("fallback") is True:
                fallback_log_count += 1
                if rec.get("seq") is not None:
                    _add_gap("fallback_fabricated_seq", event_id=ev_id)
                _add_gap(
                    "sqlite_fallback_logged",
                    detail_code=rec.get("reason_code") if isinstance(rec.get("reason_code"), str) else None,
                    event_id=ev_id,
                )
            elif ev_id is not None and ev_id not in json_log_event_id_set:
                json_log_event_ids.append(ev_id)
                json_log_event_id_set.add(ev_id)

    if log_files:
        for eid in sqlite_event_ids:
            if eid not in json_log_event_id_set:
                _add_gap("missing_json_log_entry", event_id=eid)
        for eid in json_log_event_ids:
            if eid not in sqlite_event_id_set:
                _add_gap("missing_sqlite_event", event_id=eid)

    # Optional Phoenix span-tree verification (eval traces only; strictly forbidden for client!)
    phoenix_verification: SpanTreeVerificationResult | None = None
    if phoenix_base_url is not None:
        if resolved_env == "client" or resolved_trace_mode == "local_client":
            raise ValueError("Phoenix span-tree lookup is forbidden for client-environment traces.")
        if resolved_trace_mode == "otel_eval" or (
            resolved_trace_mode is None and is_otel_trace_id(clean_trace_id)
        ):
            from stackhand.observability.phoenix import (
                fetch_phoenix_trace_spans,
                verify_span_tree,
            )

            expected_triples = tuple(expected_spans_by_id.values())
            fetch_limit: int | None = (
                None
                if phoenix_mode in ("httpx", "httpx_otlpv1")
                else max(1000, len(expected_triples) + 50)
            )
            fetch_res = fetch_phoenix_trace_spans(
                phoenix_base_url,
                project_identifier=project_identifier,
                trace_id=clean_trace_id,
                limit=fetch_limit,
                timeout_s=timeout_s,
                headers=headers,
                mode=phoenix_mode,
                transport=transport,
            )
            phoenix_verification = verify_span_tree(
                expected_triples,
                fetch_res.spans,
                trace_id=clean_trace_id,
                fetch_ok=fetch_res.ok,
                fetch_error_reason=fetch_res.error_reason,
                truncated_fetch=fetch_res.truncated_at_limit,
                fetch_mode=fetch_res.mode,
            )
            if not phoenix_verification.ok:
                if not fetch_res.ok:
                    _add_gap("phoenix_fetch_failed", detail_code=fetch_res.error_reason)
                for sid in phoenix_verification.missing_span_ids:
                    _add_gap("phoenix_missing_span", span_id=sid)
                for sid in phoenix_verification.extra_span_ids:
                    _add_gap("phoenix_extra_span", span_id=sid)
                for sid, _exp_p, _obs_p in phoenix_verification.parent_mismatches:
                    _add_gap("phoenix_parent_mismatch", span_id=sid)
                for sid in phoenix_verification.duplicate_span_ids:
                    _add_gap("phoenix_duplicate_span", span_id=sid)
                for sid in phoenix_verification.cycle_span_ids:
                    _add_gap("phoenix_cycle", span_id=sid)
                for sid in phoenix_verification.unreachable_span_ids:
                    _add_gap("phoenix_unreachable_span", span_id=sid)
                if fetch_res.ok and len(phoenix_verification.root_span_ids) != 1:
                    _add_gap("phoenix_root_count_invalid")
                if phoenix_verification.truncated_fetch:
                    _add_gap("phoenix_truncated_fetch")

    has_any_evidence = bool(sqlite_event_ids or json_log_event_ids or fallback_log_count or verified_req is not None)
    correlation_status: CorrelationStatus
    if not has_any_evidence:
        _add_gap("trace_not_found")
        correlation_status = "unbound"
        complete = False
    elif legacy_detected:
        correlation_status = "legacy_uncorrelated"
        complete = False
    elif gaps:
        correlation_status = "incomplete"
        complete = False
    else:
        correlation_status = "correlated"
        complete = True

    return TraceLookupReport(
        trace_id=clean_trace_id,
        trace_mode=resolved_trace_mode,
        env=resolved_env,
        correlation_status=correlation_status,
        complete=complete,
        incomplete=not complete,
        request_id=resolved_request_id,
        scope_kind=resolved_scope_kind,
        scope_id=resolved_scope_id,
        sqlite_event_ids=tuple(sqlite_event_ids),
        json_log_event_ids=tuple(json_log_event_ids),
        fallback_log_count=fallback_log_count,
        phoenix_verification=phoenix_verification,
        gaps=tuple(gaps),
        incomplete_reasons=tuple(incomplete_reasons),
    )


def check_phoenix_otlp_smoke(
    endpoint: str = DEFAULT_PHOENIX_OTLP_ENDPOINT,
    *,
    service_name: str = "stackhand-u-p3-smoke",
    api_key: SecretStr | None = None,
    timeout_s: float = 5.0,
) -> PhoenixSmokeResult:
    """Send a correlated model + tool span pair to live Arize Phoenix via OTLP HTTP.

    Intended as an explicit live stand verification probe (NOT invoked by offline unit tests).
    """
    parsed = urlsplit(endpoint)
    base_url = f"{parsed.scheme}://{parsed.netloc}"

    env_key = os.environ.get("PHOENIX_API_KEY")
    effective_secret: SecretStr | None = (
        api_key if api_key is not None else (SecretStr(env_key) if env_key else None)
    )
    auth_headers: dict[str, str] | None = (
        {"Authorization": f"Bearer {effective_secret.get_secret_value()}"}
        if effective_secret is not None and effective_secret.get_secret_value().strip()
        else None
    )

    healthz_status: int | None = None
    try:
        with httpx.Client(
            base_url=base_url,
            trust_env=False,
            follow_redirects=False,
            headers=auth_headers or {},
            timeout=timeout_s,
        ) as hz_client:
            hz = hz_client.get("/healthz")
            healthz_status = hz.status_code
    except Exception as exc:  # noqa: BLE001
        return PhoenixSmokeResult(
            endpoint=endpoint,
            healthz_status=None,
            otlp_http_statuses=(),
            otlp_export_ok=False,
            trace_id=None,
            model_span_id=None,
            tool_span_id=None,
            phoenix_trace_verified=False,
            detail=f"Phoenix healthz failed: {type(exc).__name__}",
        )

    http_statuses: list[int] = []
    req_session = _IsolatedOtlpSession(
        allowed_header_names=list(auth_headers.keys()) if auth_headers else ()
    )

    def _capture_status(resp: requests.Response, *_args: Any, **_kwargs: Any) -> None:
        http_statuses.append(int(resp.status_code))

    req_session.hooks["response"].append(_capture_status)

    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.trace.export import SpanExporter as _OtelSpanExporter
    from opentelemetry.sdk.trace.export import SpanExportResult

    class _RecordingExporterWrapper(_OtelSpanExporter):
        """Thin wrapper capturing exact ``SpanExportResult`` codes from an underlying exporter."""

        def __init__(self, inner: _OtelSpanExporter) -> None:
            self._inner = inner
            self.results: list[SpanExportResult] = []

        def export(self, spans: Sequence[Any]) -> SpanExportResult:
            res = self._inner.export(spans)
            self.results.append(res)
            return res

        def shutdown(self) -> None:
            self._inner.shutdown()

        def force_flush(self, timeout_millis: int = 30000) -> bool:
            return bool(self._inner.force_flush(timeout_millis))

    inner_exporter = OTLPSpanExporter(
        endpoint=endpoint,
        headers=auth_headers,
        timeout=timeout_s,
        session=req_session,
    )
    wrapper = _RecordingExporterWrapper(inner_exporter)
    recorder = TelemetryRecorder(
        env="eval",
        enabled=True,
        service_name=service_name,
        phoenix_otlp_endpoint=endpoint,
        span_exporter=wrapper,
        use_simple_processor=True,
        otlp_timeout_s=timeout_s,
    )

    smoke_sid = f"smoke-{uuid4().hex[:12]}"
    trace_id: str | None = None
    model_span_id: str | None = None
    tool_span_id: str | None = None
    try:
        with recorder.trace_model_call(
            session_id=smoke_sid,
            role="local",
            turn_id="smoke-turn-1",
            model_call_id="smoke-mc-1",
            attempt_no=1,
            model="qwen3-smoke",
            run_id="smoke-run-1",
            attributes={"stackhand.smoke": True},
        ) as m_ctx:
            trace_id = m_ctx.trace_id
            model_span_id = m_ctx.span_id
            with recorder.trace_tool_call(
                session_id=smoke_sid,
                call_id="smoke-call-1",
                tool_name="host.volumes_usage",
                run_id="smoke-run-1",
                model_call_id="smoke-mc-1",
                attributes={"stackhand.smoke": True},
            ) as t_ctx:
                tool_span_id = t_ctx.span_id
        recorder.force_flush()
    finally:
        recorder.shutdown()
        req_session.close()

    otlp_ok = bool(wrapper.results) and all(r == SpanExportResult.SUCCESS for r in wrapper.results)
    verified = False
    if otlp_ok and trace_id is not None:
        verified = _query_phoenix_for_trace(base_url, trace_id, timeout_s, headers=auth_headers)

    detail = (
        f"healthz={healthz_status} otlp_http={http_statuses} "
        f"export_ok={otlp_ok} phoenix_trace_verified={verified}"
    )
    return PhoenixSmokeResult(
        endpoint=endpoint,
        healthz_status=healthz_status,
        otlp_http_statuses=tuple(http_statuses),
        otlp_export_ok=otlp_ok,
        trace_id=trace_id,
        model_span_id=model_span_id,
        tool_span_id=tool_span_id,
        phoenix_trace_verified=verified,
        detail=detail,
    )


def _cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stackhand U12 OpenTelemetry / Phoenix helper.")
    parser.add_argument(
        "--phoenix-smoke",
        action="store_true",
        help="Send a live correlated model+tool span pair to Arize Phoenix OTLP HTTP.",
    )
    parser.add_argument(
        "--endpoint",
        default=DEFAULT_PHOENIX_OTLP_ENDPOINT,
        help=f"OTLP HTTP traces endpoint (default: {DEFAULT_PHOENIX_OTLP_ENDPOINT}).",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.phoenix_smoke:
        result = check_phoenix_otlp_smoke(endpoint=args.endpoint)
        print(
            json.dumps(
                {
                    "endpoint": result.endpoint,
                    "healthz_status": result.healthz_status,
                    "otlp_http_statuses": list(result.otlp_http_statuses),
                    "otlp_export_ok": result.otlp_export_ok,
                    "trace_id": result.trace_id,
                    "model_span_id": result.model_span_id,
                    "tool_span_id": result.tool_span_id,
                    "phoenix_trace_verified": result.phoenix_trace_verified,
                    "detail": result.detail,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if result.otlp_export_ok else 1
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv[1:]))


__all__ = [
    "ActiveTelemetrySpan",
    "PhoenixSmokeResult",
    "SpanAttributePrimitive",
    "SpanAttributeValue",
    "TelemetryRecorder",
    "TraceSpanContext",
    "check_phoenix_otlp_smoke",
    "lookup_trace",
    "sanitize_span_attributes",
]

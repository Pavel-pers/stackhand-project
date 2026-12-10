"""U12: OpenTelemetry -> Arize Phoenix instrumentation with strict client no-op and secret scrubbing."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.trace import (
    Span,
    SpanKind,
    Status,
    StatusCode,
    Tracer,
    set_span_in_context,
)
from pydantic import SecretStr

from stackhand.app.config import DEFAULT_PHOENIX_OTLP_ENDPOINT, AppRuntimeConfig
from stackhand.app.journal import assert_no_secrets, redact_secrets

SpanAttributePrimitive = str | bool | int | float
SpanAttributeValue = SpanAttributePrimitive | list[str] | list[bool] | list[int] | list[float]


@dataclass(frozen=True)
class TraceSpanContext:
    """Active OpenTelemetry trace/span identifiers correlated into ``JournalStore``."""

    trace_id: str | None
    span_id: str | None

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
        self._ended = False

    @property
    def trace_id(self) -> str:
        return self._trace_id

    @property
    def span_id(self) -> str:
        return self._span_id

    @property
    def is_ended(self) -> bool:
        return self._ended

    def as_parent_context(self) -> Any:
        """Build an explicit OTel Context referencing this span as parent."""
        return set_span_in_context(self._span)

    def end(
        self,
        *,
        error_message: str | None = None,
        attributes: Mapping[str, Any] | None = None,
    ) -> None:
        """Idempotently attach secret-scrubbed terminal attributes/error status and end the span."""
        if self._ended:
            return
        self._ended = True
        if attributes:
            safe_attrs = sanitize_span_attributes(attributes)
            for attr_key, attr_val in safe_attrs.items():
                self._span.set_attribute(attr_key, attr_val)
        if error_message is not None:
            safe_msg = str(redact_secrets(error_message))
            self._span.set_status(Status(StatusCode.ERROR, safe_msg))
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


def _coerce_span_attribute_value(value: Any) -> SpanAttributeValue | None:
    """Convert a redacted Python value into an OTel-legal attribute value."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float, str)):
        return value
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray, str)):
        items = [v for v in value if v is not None]
        if not items:
            return []
        if all(isinstance(v, bool) for v in items):
            return list(items)
        if all(isinstance(v, int) and not isinstance(v, bool) for v in items):
            return list(items)
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in items):
            return [float(v) for v in items]
        if all(isinstance(v, str) for v in items):
            return list(items)
        return json.dumps(items, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if isinstance(value, Mapping):
        return json.dumps(dict(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return str(value)


def sanitize_span_attributes(
    attributes: Mapping[str, Any] | None,
) -> dict[str, SpanAttributeValue]:
    """Strip secret keys, ``SecretStr``, ``TransportCredentials``, and PEM blocks before OTel export.

    Guarantees ``assert_no_secrets`` succeeds on the returned attribute dictionary before any
    ``span.set_attribute(...)`` call executes.
    """
    if not attributes:
        return {}

    cleaned_raw = redact_secrets(dict(attributes))
    assert isinstance(cleaned_raw, dict)
    assert_no_secrets(cleaned_raw)

    sanitized: dict[str, SpanAttributeValue] = {}
    for key, val in cleaned_raw.items():
        coerced = _coerce_span_attribute_value(val)
        if coerced is not None:
            sanitized[str(key)] = coerced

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

        effective_endpoint = phoenix_otlp_endpoint or DEFAULT_PHOENIX_OTLP_ENDPOINT
        resource = Resource.create(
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

        exporter: SpanExporter = (
            span_exporter
            if span_exporter is not None
            else OTLPSpanExporter(
                endpoint=effective_endpoint,
                headers=resolved_headers or None,
                timeout=otlp_timeout_s,
            )
        )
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
        kind: SpanKind,
        base_attributes: Mapping[str, Any],
        extra_attributes: Mapping[str, Any] | None,
    ) -> Iterator[TraceSpanContext]:
        if not self._enabled or self._tracer is None:
            yield TraceSpanContext(trace_id=None, span_id=None)
            return

        merged: dict[str, Any] = dict(base_attributes)
        if extra_attributes:
            merged.update(extra_attributes)
        safe_attrs = sanitize_span_attributes(merged)

        # Disable OTel's raw exception recording so private key material in an exception
        # message can never bypass secret redaction.
        with self._tracer.start_as_current_span(
            span_name,
            kind=kind,
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            for attr_key, attr_val in safe_attrs.items():
                span.set_attribute(attr_key, attr_val)
            ctx = span.get_span_context()
            trace_id = f"{ctx.trace_id:032x}"
            span_id = f"{ctx.span_id:016x}"
            try:
                yield TraceSpanContext(trace_id=trace_id, span_id=span_id)
            except BaseException as exc:
                safe_msg = str(redact_secrets(str(exc) or type(exc).__name__))
                span.add_event(
                    "exception",
                    {
                        "exception.type": type(exc).__qualname__,
                        "exception.message": safe_msg,
                    },
                )
                span.set_status(Status(StatusCode.ERROR, safe_msg))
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
            kind=SpanKind.CLIENT,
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
            kind=SpanKind.INTERNAL,
            base_attributes=base,
            extra_attributes=attributes,
        ) as span_ctx:
            yield span_ctx

    def _start_managed_span(
        self,
        span_name: str,
        *,
        kind: SpanKind,
        base_attributes: Mapping[str, Any],
        extra_attributes: Mapping[str, Any] | None,
        parent_span: ActiveTelemetrySpan | None = None,
    ) -> ActiveTelemetrySpan | None:
        if not self._enabled or self._tracer is None:
            return None
        merged: dict[str, Any] = dict(base_attributes)
        if extra_attributes:
            merged.update(extra_attributes)
        safe_attrs = sanitize_span_attributes(merged)
        parent_ctx = parent_span.as_parent_context() if parent_span is not None else None
        span = self._tracer.start_span(
            span_name,
            context=parent_ctx,
            kind=kind,
        )
        for attr_key, attr_val in safe_attrs.items():
            span.set_attribute(attr_key, attr_val)
        return ActiveTelemetrySpan(span)

    def start_model_span(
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
        parent_span: ActiveTelemetrySpan | None = None,
    ) -> ActiveTelemetrySpan | None:
        """Start an explicit non-contextvar model span (returns ``None`` in client/disabled mode)."""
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
        return self._start_managed_span(
            f"stackhand.model.{role}",
            kind=SpanKind.CLIENT,
            base_attributes=base,
            extra_attributes=attributes,
            parent_span=parent_span,
        )

    def start_tool_span(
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
        parent_span: ActiveTelemetrySpan | None = None,
    ) -> ActiveTelemetrySpan | None:
        """Start an explicit non-contextvar tool span (returns ``None`` in client/disabled mode)."""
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
        return self._start_managed_span(
            f"stackhand.tool.{tool_name}",
            kind=SpanKind.INTERNAL,
            base_attributes=base,
            extra_attributes=attributes,
            parent_span=parent_span,
        )

    def force_flush(self, timeout_millis: int = 5000) -> bool:
        """Flush buffered spans if tracing is active."""
        if self._provider is None:
            return True
        return bool(self._provider.force_flush(timeout_millis=timeout_millis))

    def shutdown(self) -> None:
        """Flush and shut down the isolated ``TracerProvider``."""
        if self._provider is not None:
            self._provider.shutdown()
            self._provider = None
            self._tracer = None
            self._enabled = False
            self._exporter_count = 0


class _RecordingExporterWrapper(SpanExporter):
    """Thin wrapper capturing exact ``SpanExportResult`` codes from an underlying exporter."""

    def __init__(self, inner: SpanExporter) -> None:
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


def _query_phoenix_for_trace(
    base_url: str,
    trace_id: str,
    timeout_s: float,
    *,
    headers: Mapping[str, str] | None = None,
) -> bool:
    """Best-effort check via Phoenix GraphQL/REST to confirm ``trace_id`` was indexed."""
    req_headers = dict(headers) if headers else None
    try:
        # Phoenix exposes GraphQL at /graphql with default project spans/traces query.
        gql_query = {
            "query": (
                "query SmokeTraceLookup { "
                "projects(first: 10) { edges { node { name "
                "spans(first: 20, sort: {col: startTime, dir: desc}) { "
                "edges { node { context { traceId spanId } name } } } "
                "} } } }"
            )
        }
        resp = httpx.post(
            f"{base_url}/graphql",
            json=gql_query,
            headers=req_headers,
            timeout=timeout_s,
        )
        if resp.status_code == 200 and trace_id in resp.text:
            return True
    except httpx.HTTPError:
        return False

    try:
        resp2 = httpx.get(
            f"{base_url}/v1/projects/default/spans",
            params={"limit": 20},
            headers=req_headers,
            timeout=timeout_s,
        )
        if resp2.status_code == 200 and trace_id in resp2.text:
            return True
    except httpx.HTTPError:
        return False

    return False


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
        hz = httpx.get(f"{base_url}/healthz", timeout=timeout_s)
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
            detail=f"Phoenix healthz failed: {type(exc).__name__}: {exc}",
        )

    import requests

    http_statuses: list[int] = []
    req_session = requests.Session()

    def _capture_status(resp: requests.Response, *_args: Any, **_kwargs: Any) -> None:
        http_statuses.append(int(resp.status_code))

    req_session.hooks["response"].append(_capture_status)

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
    "sanitize_span_attributes",
]

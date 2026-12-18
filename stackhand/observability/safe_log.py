"""O-01 (01b / 01.5): Strict allowlisted safe JSON logging and span-attribute projection.

Enforces pre-serialization data minimization:
- Pydantic v2 ``ConfigDict(strict=True, extra="forbid")`` for JSON log lines and span attributes.
- Python 3.12 ``logging.Filter`` replacing untrusted/raw ``LogRecord`` objects with brand-new
  records containing validated JSON ONLY, NEVER calling ``record.getMessage()`` on raw records.
- Second-line secret & PII defense catching PEM private keys, SSH keys, Bearer tokens, IPv4
  literals, forbidden key names, and registered raw secret fragments.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from stackhand.observability.contracts import (
    NormalizedRole,
    RequestKind,
    ToolClass,
    TraceMode,
    TtftMissingReason,
    is_local_trace_id,
    is_otel_span_id,
    is_safe_technical_id,
    is_valid_trace_id,
)

LOG_SCHEMA_VERSION: Literal[1] = 1
SAFE_LOG_EXTRA_ATTR: str = "stackhand_safe_log"
_SAFE_PROJECTED_ATTR: str = "_stackhand_safe_projected"

_UTC_FIXED_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
_UTC_FIXED_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")
_SAFE_LOGGER_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,95}$")
_SAFE_CODE_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_SAFE_EVENT_RE = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")
_SAFE_SPAN_NAME_RE = re.compile(r"^[a-z][a-z0-9_.:-]{1,79}$")
_SAFE_TOOL_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
_SAFE_MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_SAFE_EXCEPTION_TYPE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_SAFE_ROUTE_RE = re.compile(
    r"^/$|^/(?:[A-Za-z0-9._-]+|\{[A-Za-z_][A-Za-z0-9_]*\})(?:/(?:[A-Za-z0-9._-]+|\{[A-Za-z_][A-Za-z0-9_]*\}))*$"
)
_HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})
_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})

# Explicit forbidden export keys (01.8 / OD-002).
FORBIDDEN_EXPORT_KEYS: frozenset[str] = frozenset(
    {
        "ssh_key",
        "conn_ssh_key",
        "private_key",
        "phoenix_api_key",
        "api_key",
        "authorization",
        "password",
        "secret",
        "token",
        "conn_ip",
        "conn_user",
        "ip",
        "host",
        "hostname",
        "user",
        "username",
        "prompt",
        "messages",
        "thinking",
        "reasoning_content",
        "wire_str",
        "raw_ollama_tool_calls_json",
        "result_content",
        "fixture_ref",
        "error_detail",
        "comment",
        "example",
        "exception",
        "exc_info",
        "traceback",
        "raw_body",
        "http_body",
        "description",
        "full_desc",
        "short_desc",
    }
)

_FORBIDDEN_KEY_SUBSTRINGS: tuple[str, ...] = (
    "ssh_key",
    "private_key",
    "api_key",
    "phoenix_api_key",
    "password",
    "authorization",
    "fixture_ref",
    "error_detail",
    "reasoning_content",
    "wire_str",
    "result_content",
    "raw_ollama_tool_calls",
    "raw_body",
    "http_body",
    "traceback",
    "exc_info",
)

_PEM_OR_OPENSSH_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*(?:PRIVATE|OPENSSH) KEY-----|"
    r"-----END [A-Z0-9 ]*(?:PRIVATE|OPENSSH) KEY-----|"
    r"OPENSSH PRIVATE KEY",
    re.IGNORECASE,
)
_SSH_PUBLIC_KEY_RE = re.compile(r"\b(?:ssh-rsa|ssh-ed25519|ecdsa-sha2-nistp\d+)\s+[A-Za-z0-9+/=]{16,}")
_AUTH_HEADER_RE = re.compile(r"\bauthorization\s*[:=]\s*(?:bearer|basic)\s+\S+", re.IGNORECASE)
_BEARER_TOKEN_RE = re.compile(
    r"\bbearer(?=\s+([A-Za-z0-9._~+/=-]{6,}+)(?=\s|$|[,;)\"'\]}]))",
    re.IGNORECASE,
)
_BASIC_CRED_RE = re.compile(
    r"\bbasic(?=\s+([A-Za-z0-9._~+/=-]{8,}+)(?=\s|$|[,;)\"'\]}]))",
    re.IGNORECASE,
)
_IPV4_RE = re.compile(
    r"(?<![0-9.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![0-9.])"
)

# Allowlisted route templates for Uvicorn access log projection (dynamic IDs folded safely).
_UVICORN_ROUTE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^/$"), "/"),
    (re.compile(r"^/healthz$"), "/healthz"),
    (re.compile(r"^/api/healthz$"), "/api/healthz"),
    (re.compile(r"^/sessions$"), "/sessions"),
    (re.compile(r"^/sessions/[^/?#]+$"), "/sessions/{session_id}"),
    (re.compile(r"^/sessions/[^/?#]+/input$"), "/sessions/{session_id}/input"),
    (re.compile(r"^/sessions/[^/?#]+/events$"), "/sessions/{session_id}/events"),
    (re.compile(r"^/sessions/[^/?#]+/feedback$"), "/sessions/{session_id}/feedback"),
    (re.compile(r"^/servers$"), "/servers"),
    (re.compile(r"^/servers/preflight$"), "/servers/preflight"),
    (re.compile(r"^/servers/[^/?#]+$"), "/servers/{server_id}"),
    (re.compile(r"^/sandbox/status$"), "/sandbox/status"),
    (re.compile(r"^/sandbox/reset$"), "/sandbox/reset"),
    (re.compile(r"^/ops/[^/?#]+$"), "/ops/{resource}"),
    (re.compile(r"^/assets/[^/?#]+$"), "/assets/{asset}"),
)

_UVICORN_ERROR_TEMPLATE_MAP: tuple[tuple[str, str], ...] = (
    ("Started server process", "uvicorn.server_started"),
    ("Waiting for application startup", "uvicorn.startup_waiting"),
    ("Application startup complete", "uvicorn.startup_complete"),
    ("Uvicorn running on", "uvicorn.listening"),
    ("Shutting down", "uvicorn.shutting_down"),
    ("Waiting for application shutdown", "uvicorn.shutdown_waiting"),
    ("Application shutdown complete", "uvicorn.shutdown_complete"),
    ("Finished server process", "uvicorn.server_stopped"),
)


def _utc_now_fixed() -> str:
    return datetime.now(UTC).strftime(_UTC_FIXED_FORMAT)


def _normalize_key(key: str) -> str:
    return key.strip().lower().replace("-", "_").replace(".", "_")


def is_forbidden_export_key(key: Any) -> bool:
    """Return True if ``key`` matches a forbidden secret, PII, or raw-content export field."""
    if not isinstance(key, str):
        return False
    raw_lower = key.strip().lower()
    if raw_lower.startswith("exception.") and raw_lower != "exception.type":
        return True
    norm = _normalize_key(key)
    if norm in FORBIDDEN_EXPORT_KEYS:
        return True
    if any(sub in norm for sub in _FORBIDDEN_KEY_SUBSTRINGS):
        return True
    # Catch dotted paths ending in an explicitly forbidden segment (e.g., "error.comment").
    segments = [seg.replace("-", "_") for seg in raw_lower.split(".") if seg]
    return len(segments) > 1 and segments[-1] in {
        "comment",
        "example",
        "prompt",
        "thinking",
        "messages",
        "ip",
        "host",
        "hostname",
        "user",
        "username",
        "password",
        "secret",
        "token",
        "description",
        "full_desc",
        "short_desc",
    }


def _has_control_or_newline(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def has_auth_scheme_secret(text: str) -> bool:
    """Return True if ``text`` contains an explicit Authorization header or Bearer/Basic secret token.

    Eliminates false positives on ordinary English prose (e.g. ``"basic checks"``,
    ``"basic metrics"``, ``"basic inspection."``, ``"bearer token"``) while catching:

    - Explicit ``Authorization: Bearer ...`` / ``Authorization: Basic ...`` headers (``:`` or ``=``).
    - ``Bearer <token>`` (length >= 6) where ``<token>`` is not a plain lowercase or TitleCase
      alphabetic word (ignoring trailing sentence period(s)).
    - ``Basic <credential>`` (length >= 8) where ``<credential>`` is not a plain lowercase or
      TitleCase alphabetic word (ignoring trailing sentence period(s)).
    """
    if _AUTH_HEADER_RE.search(text):
        return True
    for pattern in (_BEARER_TOKEN_RE, _BASIC_CRED_RE):
        for match in pattern.finditer(text):
            token = match.group(1).rstrip(".")
            if not token:
                continue
            if token.isalpha() and (token.islower() or token.istitle()):
                continue
            return True
    return False


def _string_contains_secret_or_forbidden(
    text: str,
    *,
    raw_secrets: Sequence[str] = (),
    check_ipv4: bool = True,
) -> bool:
    if _PEM_OR_OPENSSH_RE.search(text):
        return True
    if _SSH_PUBLIC_KEY_RE.search(text):
        return True
    if has_auth_scheme_secret(text):
        return True
    if check_ipv4:
        if _IPV4_RE.search(text):
            return True
        stripped = text.strip()
        if ":" in stripped:
            try:
                ipaddress.ip_address(stripped)
                return True
            except ValueError:
                pass
    for raw_secret in raw_secrets:
        if not isinstance(raw_secret, str) or not raw_secret:
            continue
        if len(raw_secret) >= 8 and raw_secret in text:
            return True
        stripped_secret = raw_secret.strip()
        if len(stripped_secret) >= 8 and stripped_secret in text:
            return True
        for line in raw_secret.splitlines():
            frag = line.strip()
            if len(frag) >= 8 and frag in text:
                return True
    return False


def contains_secret_or_forbidden_material(
    value: Any,
    *,
    raw_secrets: Sequence[str] = (),
    check_ipv4: bool = True,
) -> bool:
    """Second-line recursive scanner for secrets, PEM keys, Bearer tokens, IPv4s, and forbidden keys."""
    if value is None or isinstance(value, (bool, int, float)):
        return False
    cls_name = type(value).__name__
    if cls_name in ("SecretStr", "SecretBytes", "TransportCredentials") or hasattr(value, "get_secret_value"):
        return True
    if isinstance(value, str):
        return _string_contains_secret_or_forbidden(
            value,
            raw_secrets=raw_secrets,
            check_ipv4=check_ipv4,
        )
    if isinstance(value, (bytes, bytearray)):
        decoded = bytes(value).decode("utf-8", errors="replace")
        return _string_contains_secret_or_forbidden(
            decoded,
            raw_secrets=raw_secrets,
            check_ipv4=check_ipv4,
        )
    if isinstance(value, Mapping):
        for k, v in value.items():
            if is_forbidden_export_key(k):
                return True
            if isinstance(k, str) and _string_contains_secret_or_forbidden(
                k,
                raw_secrets=raw_secrets,
                check_ipv4=check_ipv4,
            ):
                return True
            if contains_secret_or_forbidden_material(
                v,
                raw_secrets=raw_secrets,
                check_ipv4=check_ipv4,
            ):
                return True
        return False
    if isinstance(value, Sequence):
        return any(
            contains_secret_or_forbidden_material(
                item,
                raw_secrets=raw_secrets,
                check_ipv4=check_ipv4,
            )
            for item in value
        )
    return False


def _validate_utc_fixed(value: str) -> str:
    if not _UTC_FIXED_RE.fullmatch(value):
        raise ValueError("observed_at_utc must strictly match YYYY-MM-DDTHH:MM:SS.ffffffZ.")
    try:
        datetime.strptime(value, _UTC_FIXED_FORMAT)
    except ValueError as exc:
        raise ValueError("observed_at_utc is not a valid calendar UTC timestamp.") from exc
    return value


def _validate_safe_code(value: str | None, label: str) -> str | None:
    if value is None:
        return None
    if not _SAFE_CODE_RE.fullmatch(value) or contains_secret_or_forbidden_material(value):
        raise ValueError(f"{label} must be a safe lowercase technical code.")
    return value


def _validate_optional_tech_id(value: str | None, label: str) -> str | None:
    if value is None:
        return None
    if not is_safe_technical_id(value) or contains_secret_or_forbidden_material(value):
        raise ValueError(f"{label} must be a safe technical identifier.")
    return value


# ---------------------------------------------------------------------------
# Strict Safe JSON Log Record (01b / 01.5)
# ---------------------------------------------------------------------------


class SafeLogRecord(BaseModel):
    """Strict allowlisted JSON log entry emitted by Stackhand handlers (zero PII/secrets)."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    log_version: Literal[1] = LOG_SCHEMA_VERSION
    observed_at_utc: str
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
    env: Literal["client", "eval"]
    logger: str
    event: str

    trace_id: str | None = None
    trace_mode: TraceMode | None = None
    request_id: str | None = None
    scope_kind: Literal["session", "operation", "process"] | None = None
    scope_id: str | None = None
    unbound: bool = False
    step: str | None = None
    outcome: str | None = None
    reason_code: str | None = None
    event_id: str | None = None
    span_id: str | None = None
    parent_span_id: str | None = None
    seq: int | None = Field(default=None, ge=1)
    fallback: bool = False
    role: NormalizedRole | None = None
    turn_id: str | None = None
    run_id: str | None = None
    call_id: str | None = None
    model_call_id: str | None = None
    attempt_no: int | None = Field(default=None, ge=1)
    http_status: int | None = Field(default=None, ge=100, le=599)
    http_method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"] | None = None
    http_route: str | None = None
    duration_ns: int | None = Field(default=None, ge=0)
    is_fixture: bool | None = None
    incomplete: bool | None = None
    needs_reconciliation: bool | None = None
    tracing_enabled: bool | None = None
    phoenix_configured: bool | None = None
    external_judge_allowed: bool | None = None
    port: int | None = Field(default=None, ge=1, le=65535)

    @field_validator("observed_at_utc")
    @classmethod
    def _check_observed_at_utc(cls, value: str) -> str:
        return _validate_utc_fixed(value)

    @field_validator("logger")
    @classmethod
    def _check_logger(cls, value: str) -> str:
        if not _SAFE_LOGGER_RE.fullmatch(value) or contains_secret_or_forbidden_material(value):
            raise ValueError("logger must be a safe dotted logger name.")
        return value

    @field_validator("event")
    @classmethod
    def _check_event(cls, value: str) -> str:
        if not _SAFE_EVENT_RE.fullmatch(value) or contains_secret_or_forbidden_material(value):
            raise ValueError("event must match strict lowercase event code pattern.")
        return value

    @field_validator("step", "outcome", "reason_code")
    @classmethod
    def _check_codes(cls, value: str | None) -> str | None:
        return _validate_safe_code(value, "code field")

    @field_validator("request_id", "scope_id", "event_id", "turn_id", "run_id", "call_id", "model_call_id")
    @classmethod
    def _check_ids(cls, value: str | None) -> str | None:
        return _validate_optional_tech_id(value, "technical ID")

    @field_validator("span_id", "parent_span_id")
    @classmethod
    def _check_span_ids(cls, value: str | None) -> str | None:
        if value is not None and not is_otel_span_id(value):
            raise ValueError("span_id / parent_span_id must be valid 16-char lowercase non-zero hex.")
        return value

    @field_validator("http_route")
    @classmethod
    def _check_http_route(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if "?" in value or "#" in value or _has_control_or_newline(value):
            raise ValueError("http_route must be a query-free route template.")
        if not _SAFE_ROUTE_RE.fullmatch(value) or contains_secret_or_forbidden_material(value):
            raise ValueError("http_route must match safe allowlisted route template syntax.")
        return value

    @model_validator(mode="after")
    def _enforce_cross_field_invariants(self) -> Self:
        if self.env == "client" and self.trace_mode == "otel_eval":
            raise ValueError("trace_mode='otel_eval' is forbidden in env='client'.")
        if (self.env == "client" or self.trace_mode in ("local_client", "eval_untraced")) and (
            self.span_id is not None or self.parent_span_id is not None
        ):
            raise ValueError("span_id and parent_span_id are forbidden in client or untraced mode.")
        if self.trace_id is not None:
            if self.env == "client" and not is_local_trace_id(self.trace_id):
                raise ValueError("Client trace_id must use local-<32hex> format.")
            if not is_valid_trace_id(self.trace_id, self.trace_mode):
                raise ValueError("trace_id does not match trace_mode.")
        if self.fallback is True and self.seq is not None:
            raise ValueError("seq must be None when fallback=True.")
        # Second-line defense across all populated string values.
        for field_name in type(self).model_fields:
            val = getattr(self, field_name)
            if isinstance(val, str) and (
                _has_control_or_newline(val) or contains_secret_or_forbidden_material(val)
            ):
                raise ValueError(f"Field {field_name!r} failed secret/control-character check.")
        return self


SafeJsonLogEntry = SafeLogRecord


# ---------------------------------------------------------------------------
# Strict Span Name, Span Attribute, and Span Event Validation
# ---------------------------------------------------------------------------


def validate_span_name(name: str) -> str:
    """Validate that an OpenTelemetry span name matches a fixed safe lowercase identifier."""
    if not isinstance(name, str) or not _SAFE_SPAN_NAME_RE.fullmatch(name):
        raise ValueError("Span name must match strict lowercase technical pattern (2..80 chars).")
    if _has_control_or_newline(name) or contains_secret_or_forbidden_material(name):
        raise ValueError("Span name contains forbidden or secret material.")
    return name


class SafeSpanAttributes(BaseModel):
    """Strict allowlisted OpenTelemetry span attribute model (zero PII/secrets/free text)."""

    model_config = ConfigDict(
        strict=True,
        extra="forbid",
        populate_by_name=True,
        allow_inf_nan=False,
    )

    openinference_span_kind: (
        Literal[
            "LLM",
            "CHAIN",
            "TOOL",
            "AGENT",
            "RETRIEVER",
            "RERANKER",
            "EMBEDDING",
            "GUARDRAIL",
            "EVALUATOR",
            "PROMPT",
            "DECISION",
            "UNKNOWN",
        ]
        | None
    ) = Field(default=None, alias="openinference.span.kind")
    session_id: str | None = Field(default=None, alias="session.id")
    env: Literal["client", "eval"] | None = Field(default=None, alias="stackhand.env")
    trace_mode: TraceMode | None = Field(default=None, alias="stackhand.trace_mode")
    request_id: str | None = Field(default=None, alias="stackhand.request_id")
    request_kind: RequestKind | None = Field(default=None, alias="stackhand.request_kind")
    stackhand_session_id: str | None = Field(default=None, alias="stackhand.session_id")
    operation_id: str | None = Field(default=None, alias="stackhand.operation_id")
    server_id: str | None = Field(default=None, alias="stackhand.server_id")
    role: NormalizedRole | None = Field(default=None, alias="stackhand.role")
    turn_id: str | None = Field(default=None, alias="stackhand.turn_id")
    run_id: str | None = Field(default=None, alias="stackhand.run_id")
    call_id: str | None = Field(default=None, alias="stackhand.call_id")
    parent_call_id: str | None = Field(default=None, alias="stackhand.parent_call_id")
    model_call_id: str | None = Field(default=None, alias="stackhand.model_call_id")
    attempt_no: int | None = Field(default=None, ge=1, alias="stackhand.attempt_no")
    event_id: str | None = Field(default=None, alias="stackhand.event_id")
    seq: int | None = Field(default=None, ge=1, alias="stackhand.seq")
    step: str | None = Field(default=None, alias="stackhand.step")
    outcome: str | None = Field(default=None, alias="stackhand.outcome")
    reason_code: str | None = Field(default=None, alias="stackhand.reason_code")
    error_code: str | None = Field(default=None, alias="stackhand.error_code")
    error_subcode: str | None = Field(default=None, alias="stackhand.error_subcode")
    exception_type: str | None = Field(default=None, alias="exception.type")
    model_status: str | None = Field(default=None, alias="stackhand.model.status")
    tool_name: str | None = Field(default=None, alias="tool.name")
    stackhand_tool_name: str | None = Field(default=None, alias="stackhand.tool_name")
    tool_class: ToolClass | None = Field(default=None, alias="stackhand.tool_class")
    tool_outcome: str | None = Field(default=None, alias="stackhand.tool.outcome")
    llm_model_name: str | None = Field(default=None, alias="llm.model_name")
    llm_provider: str | None = Field(default=None, alias="llm.provider")
    llm_system: str | None = Field(default=None, alias="llm.system")
    llm_token_count_prompt: int | None = Field(default=None, ge=0, alias="llm.token_count.prompt")
    llm_token_count_completion: int | None = Field(default=None, ge=0, alias="llm.token_count.completion")
    llm_token_count_total: int | None = Field(default=None, ge=0, alias="llm.token_count.total")
    model_hash: str | None = Field(default=None, alias="stackhand.model_hash")
    prompt_hash: str | None = Field(default=None, alias="stackhand.prompt_hash")
    request_body_sha256: str | None = Field(default=None, alias="stackhand.request_body_sha256")
    input_tokens: int | None = Field(default=None, ge=0, alias="stackhand.input_tokens")
    elapsed_ns: int | None = Field(default=None, ge=0, alias="stackhand.elapsed_ns")
    duration_ns: int | None = Field(default=None, ge=0, alias="stackhand.duration_ns")
    wait_ns: int | None = Field(default=None, ge=0, alias="stackhand.wait_ns")
    ttft_ns: int | None = Field(default=None, ge=0, alias="stackhand.ttft_ns")
    ttft_missing_reason: TtftMissingReason | None = Field(default=None, alias="stackhand.ttft_missing_reason")
    gpu_ns: int | None = Field(default=None, ge=0, alias="stackhand.gpu_ns")
    http_status: int | None = Field(default=None, ge=100, le=599, alias="http.response.status_code")
    is_fixture: bool | None = Field(default=None, alias="stackhand.is_fixture")
    format_valid: bool | None = Field(default=None, alias="stackhand.format_valid")
    executed: bool | None = Field(default=None, alias="stackhand.executed")
    truncated: bool | None = Field(default=None, alias="stackhand.truncated")
    needs_reconciliation: bool | None = Field(default=None, alias="stackhand.needs_reconciliation")
    smoke: bool | None = Field(default=None, alias="stackhand.smoke")

    @field_validator(
        "session_id",
        "request_id",
        "stackhand_session_id",
        "operation_id",
        "server_id",
        "turn_id",
        "run_id",
        "call_id",
        "parent_call_id",
        "model_call_id",
        "event_id",
        "model_hash",
        "prompt_hash",
        "request_body_sha256",
    )
    @classmethod
    def _check_safe_ids(cls, value: str | None) -> str | None:
        return _validate_optional_tech_id(value, "span attribute ID")

    @field_validator("llm_model_name")
    @classmethod
    def _check_model_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _SAFE_MODEL_NAME_RE.fullmatch(value) or contains_secret_or_forbidden_material(value):
            raise ValueError("llm.model_name must match strict safe model identifier pattern.")
        return value

    @field_validator(
        "step",
        "outcome",
        "reason_code",
        "error_code",
        "error_subcode",
        "model_status",
        "tool_outcome",
        "llm_provider",
        "llm_system",
    )
    @classmethod
    def _check_safe_codes(cls, value: str | None) -> str | None:
        return _validate_safe_code(value, "span attribute code")

    @field_validator("tool_name", "stackhand_tool_name")
    @classmethod
    def _check_tool_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _SAFE_TOOL_NAME_RE.fullmatch(value) or contains_secret_or_forbidden_material(value):
            raise ValueError("tool_name must match strict safe tool identifier pattern.")
        return value

    @field_validator("exception_type")
    @classmethod
    def _check_exception_type(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if (
            len(value) > 128
            or not _SAFE_EXCEPTION_TYPE_RE.fullmatch(value)
            or contains_secret_or_forbidden_material(value)
        ):
            raise ValueError("exception.type must be a valid Python class name.")
        return value

    @model_validator(mode="after")
    def _scan_all_strings(self) -> Self:
        for field_name in type(self).model_fields:
            val = getattr(self, field_name)
            if isinstance(val, str) and (
                _has_control_or_newline(val) or contains_secret_or_forbidden_material(val)
            ):
                raise ValueError(f"Span attribute {field_name!r} failed secret/control-char check.")
        return self

    def to_otel_dict(self) -> dict[str, str | int | float | bool]:
        """Serialize populated safe attributes using canonical OTel/OpenInference dotted keys."""
        return self.model_dump(by_alias=True, exclude_none=True)


_ALLOWED_SPAN_EVENT_ATTR_KEYS: frozenset[str] = frozenset(
    {
        "attempt_no",
        "duration_ns",
        "elapsed_ns",
        "outcome",
        "terminates_retry",
        "error_code",
        "error_subcode",
        "reason_code",
        "step",
        "status",
        "seq",
        "event_id",
        "call_id",
        "run_id",
        "model_call_id",
        "role",
        "http_status",
        "exception.type",
        "needs_reconciliation",
        "is_fixture",
        "truncated",
        "executed",
        "format_valid",
    }
)


def validate_span_event_attributes(
    event_name: str,
    attributes: Mapping[str, Any],
) -> dict[str, str | int | float | bool]:
    """Validate a span event name and allowlisted primitive attributes (forbids free text & secrets)."""
    validate_span_name(event_name)
    if not isinstance(attributes, Mapping):
        raise TypeError("Span event attributes must be a mapping.")

    cleaned: dict[str, str | int | float | bool] = {}
    for raw_key, raw_val in attributes.items():
        if not isinstance(raw_key, str) or not raw_key:
            raise ValueError("Span event attribute keys must be non-empty strings.")
        if is_forbidden_export_key(raw_key):
            raise ValueError(f"Forbidden span event attribute key {raw_key!r}.")
        if raw_key not in _ALLOWED_SPAN_EVENT_ATTR_KEYS:
            raise ValueError(f"Span event attribute key {raw_key!r} is not in the strict allowlist.")
        if raw_val is None:
            continue
        if isinstance(raw_val, bool):
            cleaned[raw_key] = raw_val
            continue
        if isinstance(raw_val, int):
            if raw_val < 0:
                raise ValueError(f"Numeric span event attribute {raw_key!r} must be >= 0.")
            cleaned[raw_key] = raw_val
            continue
        if isinstance(raw_val, str):
            if _has_control_or_newline(raw_val) or contains_secret_or_forbidden_material(raw_val):
                raise ValueError(f"Span event attribute {raw_key!r} contains forbidden/secret text.")
            if raw_key == "exception.type":
                if not _SAFE_EXCEPTION_TYPE_RE.fullmatch(raw_val) or len(raw_val) > 128:
                    raise ValueError("exception.type must be a valid exception class name.")
            elif raw_key in ("event_id", "call_id", "run_id", "model_call_id"):
                if not is_safe_technical_id(raw_val):
                    raise ValueError(f"Span event attribute {raw_key!r} must be a safe technical ID.")
            else:
                if not _SAFE_CODE_RE.fullmatch(raw_val):
                    raise ValueError(
                        f"Span event attribute {raw_key!r} must be a strict lowercase technical code."
                    )
            cleaned[raw_key] = raw_val
            continue
        raise ValueError(
            f"Span event attribute {raw_key!r} has unsupported non-primitive type {type(raw_val).__name__}."
        )
    return cleaned


# ---------------------------------------------------------------------------
# Rejected Record Builder, Python 3.12 LogRecord-Replacing Filter & Formatter
# ---------------------------------------------------------------------------


def _safe_logger_name(raw_name: Any) -> str:
    if (
        isinstance(raw_name, str)
        and _SAFE_LOGGER_RE.fullmatch(raw_name)
        and not contains_secret_or_forbidden_material(raw_name)
    ):
        return raw_name
    return "stackhand.logging"


def build_rejected_log_record(
    *,
    env: Literal["client", "eval"],
    logger_name: str = "stackhand.logging",
    observed_at_utc: str | None = None,
    reason_code: str = "log_projection_failed",
) -> SafeLogRecord:
    """Build a constant-code safe rejection record containing ZERO bytes of untrusted input."""
    ts = (
        observed_at_utc
        if (observed_at_utc and _UTC_FIXED_RE.fullmatch(observed_at_utc))
        else _utc_now_fixed()
    )
    safe_logger = _safe_logger_name(logger_name)
    safe_reason = (
        reason_code
        if isinstance(reason_code, str)
        and _SAFE_CODE_RE.fullmatch(reason_code)
        and not contains_secret_or_forbidden_material(reason_code)
        else "log_projection_failed"
    )
    return SafeLogRecord(
        log_version=LOG_SCHEMA_VERSION,
        observed_at_utc=ts,
        level="WARNING",
        env=env,
        logger=safe_logger,
        event="log.rejected",
        scope_kind="process",
        unbound=True,
        reason_code=safe_reason,
    )


def _normalize_uvicorn_route(raw_path: str) -> str | None:
    if not isinstance(raw_path, str) or _has_control_or_newline(raw_path):
        return None
    # Strip query string and fragment unconditionally so query secrets never leak.
    path_only = raw_path.split("?", 1)[0].split("#", 1)[0]
    for pattern, template in _UVICORN_ROUTE_PATTERNS:
        if pattern.fullmatch(path_only):
            return template
    return None


def _project_uvicorn_record(
    record: logging.LogRecord,
    *,
    env: Literal["client", "eval"],
    now_utc: str,
) -> SafeLogRecord:
    level_str = record.levelname if record.levelname in _LOG_LEVELS else "INFO"
    logger_name = _safe_logger_name(record.name)

    if record.name == "uvicorn.access":
        args = record.args
        if isinstance(args, tuple) and len(args) >= 5:
            # Uvicorn access format: (client_addr, method, full_path, http_version, status_code).
            # Client IP/port (`args[0]`) and raw query strings are dropped before validation.
            raw_method = args[1]
            raw_path = args[2]
            raw_status = args[4]
            method = raw_method if isinstance(raw_method, str) and raw_method in _HTTP_METHODS else None
            route = _normalize_uvicorn_route(raw_path) if isinstance(raw_path, str) else None
            status_int = raw_status if type(raw_status) is int and 100 <= raw_status <= 599 else None
            if method is not None and status_int is not None:
                return SafeLogRecord(
                    log_version=LOG_SCHEMA_VERSION,
                    observed_at_utc=now_utc,
                    level=level_str,  # type: ignore[arg-type]
                    env=env,
                    logger=logger_name,
                    event="http.access",
                    scope_kind="process",
                    unbound=True,
                    http_method=method,  # type: ignore[arg-type]
                    http_route=route,
                    http_status=status_int,
                    reason_code="route_omitted" if route is None else None,
                )
        return build_rejected_log_record(
            env=env,
            logger_name=logger_name,
            observed_at_utc=now_utc,
            reason_code="uvicorn_access_rejected",
        )

    # uvicorn / uvicorn.error: map known fixed template prefixes ONLY (never format `record.args`!).
    raw_msg = record.msg if isinstance(record.msg, str) else ""
    for prefix, event_code in _UVICORN_ERROR_TEMPLATE_MAP:
        if raw_msg.startswith(prefix):
            return SafeLogRecord(
                log_version=LOG_SCHEMA_VERSION,
                observed_at_utc=now_utc,
                level=level_str,  # type: ignore[arg-type]
                env=env,
                logger=logger_name,
                event=event_code,
                scope_kind="process",
                unbound=True,
            )

    return SafeLogRecord(
        log_version=LOG_SCHEMA_VERSION,
        observed_at_utc=now_utc,
        level=level_str,  # type: ignore[arg-type]
        env=env,
        logger=logger_name,
        event="uvicorn.lifecycle",
        scope_kind="process",
        unbound=True,
        reason_code="uvicorn_message_omitted",
    )


def _make_clean_log_record(safe_entry: SafeLogRecord) -> logging.LogRecord:
    numeric_level = getattr(logging, safe_entry.level, logging.INFO)
    json_line = safe_entry.model_dump_json(exclude_none=True)
    clean = logging.LogRecord(
        name=safe_entry.logger,
        level=numeric_level,
        pathname="",
        lineno=0,
        msg=json_line,
        args=(),
        exc_info=None,
        func=None,
        sinfo=None,
    )
    setattr(clean, _SAFE_PROJECTED_ATTR, True)
    return clean


class SafeJsonLoggingFilter(logging.Filter):
    """Python 3.12 ``logging.Filter`` replacing raw records with strictly validated safe JSON.

    Guarantees:
    - NEVER calls ``record.getMessage()`` on raw records.
    - Returns a brand-new ``logging.LogRecord`` with ``args=()``, ``exc_info=None``,
      ``stack_info=None``, and ZERO extra attributes from the original record.
    - Any invalid, untrusted, extra-field, or secret-bearing record degrades to a constant-code
      ``log.rejected`` record with ZERO bytes of the original message/args/exception.
    """

    def __init__(
        self,
        *,
        env: Literal["client", "eval"],
        raw_secrets: Sequence[str] = (),
        clock_utc: Callable[[], str] | None = None,
    ) -> None:
        super().__init__()
        if env not in ("client", "eval"):
            raise ValueError(f"Unsupported env {env!r}.")
        self._env: Literal["client", "eval"] = env
        self._raw_secrets: tuple[str, ...] = tuple(s for s in raw_secrets if isinstance(s, str) and s)
        self._clock_utc = clock_utc or _utc_now_fixed

    @property
    def env(self) -> Literal["client", "eval"]:
        return self._env

    def filter(self, record: logging.LogRecord) -> logging.LogRecord:  # type: ignore[override]
        now_utc = self._clock_utc()
        logger_name = _safe_logger_name(getattr(record, "name", "stackhand.logging"))

        # Re-validate already-projected records defensively (e.g., passed across multiple handlers).
        if getattr(record, _SAFE_PROJECTED_ATTR, False) is True and isinstance(record.msg, str):
            try:
                revalidated = SafeLogRecord.model_validate_json(record.msg)
                if revalidated.env != self._env:
                    raise ValueError("Projected log record env mismatch.")
                if contains_secret_or_forbidden_material(
                    revalidated.model_dump(exclude_none=True),
                    raw_secrets=self._raw_secrets,
                ):
                    raise ValueError("Projected log record triggered raw_secrets check.")
                return _make_clean_log_record(revalidated)
            except (ValidationError, ValueError, TypeError):
                return _make_clean_log_record(
                    build_rejected_log_record(
                        env=self._env,
                        logger_name=logger_name,
                        observed_at_utc=now_utc,
                        reason_code="log_projection_failed",
                    )
                )

        payload = getattr(record, SAFE_LOG_EXTRA_ATTR, None)
        if payload is not None:
            try:
                if isinstance(payload, SafeLogRecord):
                    raw_dict = payload.model_dump(exclude_none=True)
                elif isinstance(payload, Mapping):
                    raw_dict = dict(payload)
                    raw_dict.setdefault("log_version", LOG_SCHEMA_VERSION)
                    raw_dict.setdefault("observed_at_utc", now_utc)
                    raw_dict.setdefault(
                        "level",
                        record.levelname if record.levelname in _LOG_LEVELS else "INFO",
                    )
                    raw_dict.setdefault("env", self._env)
                    raw_dict.setdefault("logger", logger_name)
                else:
                    raise TypeError("stackhand_safe_log payload must be SafeLogRecord or Mapping.")

                if raw_dict.get("env") != self._env:
                    raise ValueError("Log record env disagrees with filter env.")
                if contains_secret_or_forbidden_material(raw_dict, raw_secrets=self._raw_secrets):
                    raise ValueError("Log record contains forbidden or secret material.")
                validated = SafeLogRecord.model_validate(raw_dict)
                if contains_secret_or_forbidden_material(
                    validated.model_dump(exclude_none=True),
                    raw_secrets=self._raw_secrets,
                ):
                    raise ValueError("Validated log record triggered secret scanner.")
                return _make_clean_log_record(validated)
            except (ValidationError, ValueError, TypeError):
                return _make_clean_log_record(
                    build_rejected_log_record(
                        env=self._env,
                        logger_name=logger_name,
                        observed_at_utc=now_utc,
                        reason_code="log_projection_failed",
                    )
                )

        if record.name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
            safe_uv = _project_uvicorn_record(record, env=self._env, now_utc=now_utc)
            if contains_secret_or_forbidden_material(
                safe_uv.model_dump(exclude_none=True),
                raw_secrets=self._raw_secrets,
            ):
                safe_uv = build_rejected_log_record(
                    env=self._env,
                    logger_name=logger_name,
                    observed_at_utc=now_utc,
                    reason_code="log_projection_failed",
                )
            return _make_clean_log_record(safe_uv)

        return _make_clean_log_record(
            build_rejected_log_record(
                env=self._env,
                logger_name=logger_name,
                observed_at_utc=now_utc,
                reason_code="log_projection_failed",
            )
        )


class SafeJsonPassthroughFormatter(logging.Formatter):
    """Defense-in-depth formatter emitting ONLY filter-projected safe JSON lines."""

    def __init__(
        self,
        *,
        env: Literal["client", "eval"] = "client",
        clock_utc: Callable[[], str] | None = None,
    ) -> None:
        super().__init__()
        if env not in ("client", "eval"):
            raise ValueError(f"Unsupported env {env!r}.")
        self._env: Literal["client", "eval"] = env
        self._clock_utc = clock_utc or _utc_now_fixed

    def format(self, record: logging.LogRecord) -> str:
        if (
            getattr(record, _SAFE_PROJECTED_ATTR, False) is True
            and isinstance(record.msg, str)
            and not record.args
            and record.exc_info is None
        ):
            return record.msg
        return build_rejected_log_record(
            env=self._env,
            logger_name="stackhand.logging",
            observed_at_utc=self._clock_utc(),
            reason_code="unfiltered_log_rejected",
        ).model_dump_json(exclude_none=True)


def emit_safe_log(
    logger: logging.Logger,
    level: int,
    payload: SafeLogRecord | Mapping[str, Any],
) -> None:
    """Emit a structured safe log payload via ``SAFE_LOG_EXTRA_ATTR`` with a constant placeholder msg."""
    logger.log(level, "safe_log", extra={SAFE_LOG_EXTRA_ATTR: payload})


__all__ = [
    "FORBIDDEN_EXPORT_KEYS",
    "LOG_SCHEMA_VERSION",
    "SAFE_LOG_EXTRA_ATTR",
    "SafeJsonLogEntry",
    "SafeJsonLoggingFilter",
    "SafeJsonPassthroughFormatter",
    "SafeLogRecord",
    "SafeSpanAttributes",
    "build_rejected_log_record",
    "contains_secret_or_forbidden_material",
    "emit_safe_log",
    "has_auth_scheme_secret",
    "is_forbidden_export_key",
    "validate_span_event_attributes",
    "validate_span_name",
]

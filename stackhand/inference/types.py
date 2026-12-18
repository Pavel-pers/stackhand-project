"""Contract types, configuration, metrics, and protocols for Stackhand inference (I-1)."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal, Protocol, runtime_checkable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from langchain_core.messages import AIMessage, BaseMessage

RAW_TOOL_CALLS_KEY = "ollama_tool_calls"
REASONING_CONTENT_KEY = "reasoning_content"
LOCAL_TOOL_CALL_IDS_KEY = "ollama_local_tool_call_ids"

USAGE_COUNT_KEYS: tuple[str, ...] = ("prompt_eval_count", "eval_count")
ENGINE_DURATION_KEYS: tuple[str, ...] = (
    "total_duration",
    "load_duration",
    "prompt_eval_duration",
    "eval_duration",
)

DEFAULT_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_NUM_CTX = 65536
DEFAULT_NUM_PREDICT = 8192
DEFAULT_MAX_INPUT_TOKENS = DEFAULT_NUM_CTX - DEFAULT_NUM_PREDICT
DEFAULT_TEMPERATURE = 1.0
DEFAULT_TOP_P = 0.95
DEFAULT_TOP_K = 20
DEFAULT_THINK: Literal["low"] = "low"
DEFAULT_ATTEMPT_TIMEOUT_S = 120.0
OLLAMA_TARGET_VERSION = "0.40.21"

STACKHAND_ATTEMPT_ID_HEADER = "X-Stackhand-Attempt-Id"
STACKHAND_TTFT_START_HEADER = "X-Stackhand-Ttft-Start-Monotonic-Ns"
STACKHAND_TTFT_FIRST_TOKEN_HEADER = "X-Stackhand-Ttft-First-Token-Monotonic-Ns"
STACKHAND_TTFT_CLOCK_HEADER = "X-Stackhand-Ttft-Clock"
STACKHAND_TTFT_MEASURER_HEADER = "X-Stackhand-Ttft-Measurer"
EXPECTED_TTFT_CLOCK = "linux_clock_monotonic"
EXPECTED_TTFT_MEASURER_PREFIX = "ollama_"
DEFAULT_TTFT_MEASURER = "ollama_0.40.21_llamacpp_b12973_v1"

_STRICT_UINT_RE = re.compile(r"[0-9]+")

FailureKind = Literal["network", "timeout", "http", "protocol"]
NotSentReason = Literal["context_overflow", "model_call_limit"]
PreflightStep = Literal["prepare", "render", "tokenize"]


class InferencePreflightError(ValueError):
    """Base error for local preflight failures before admission/POST (`prepare`, `render`, `tokenize`)."""

    def __init__(
        self,
        message: str,
        *,
        step: PreflightStep,
        input_tokens: int | None = None,
    ) -> None:
        super().__init__(message)
        self.step: PreflightStep = step
        self.input_tokens = input_tokens


class RequestPreparationError(InferencePreflightError):
    """Raised when local request preparation or JSON serialization fails before POST."""

    def __init__(
        self,
        message: str,
        *,
        step: PreflightStep = "prepare",
        input_tokens: int | None = None,
    ) -> None:
        super().__init__(message, step=step, input_tokens=input_tokens)


class RequestRenderError(InferencePreflightError):
    """Raised when local Ollama prompt rendering fails before tokenization."""

    def __init__(
        self,
        message: str,
        *,
        step: PreflightStep = "render",
        input_tokens: int | None = None,
    ) -> None:
        super().__init__(message, step=step, input_tokens=input_tokens)


class TokenizationError(InferencePreflightError):
    """Raised when GGUF metadata verification, tokenizer loading, or tokenization fails."""

    def __init__(
        self,
        message: str,
        *,
        step: PreflightStep = "tokenize",
        input_tokens: int | None = None,
    ) -> None:
        super().__init__(message, step=step, input_tokens=input_tokens)


@dataclass(frozen=True)
class ModelConfig:
    """Per-run Ollama build configuration and sampling parameters, shared by all four roles."""

    model: str
    seed: int
    think: str | bool | None = DEFAULT_THINK
    num_ctx: int = DEFAULT_NUM_CTX
    num_predict: int = DEFAULT_NUM_PREDICT
    temperature: float = DEFAULT_TEMPERATURE
    top_p: float = DEFAULT_TOP_P
    top_k: int = DEFAULT_TOP_K
    truncate: bool | None = False

    def __post_init__(self) -> None:
        if not isinstance(self.model, str) or not self.model.strip():
            raise ValueError("ModelConfig.model must be a non-empty string")
        if type(self.seed) is not int:
            raise TypeError("ModelConfig.seed must be an int")
        if self.think is not None and not isinstance(self.think, (str, bool)):
            raise TypeError("ModelConfig.think must be a str, bool, or None")
        if type(self.num_ctx) is not int or self.num_ctx <= 0:
            raise ValueError("ModelConfig.num_ctx must be a positive int")
        if type(self.num_predict) is not int or self.num_predict <= 0:
            raise ValueError("ModelConfig.num_predict must be a positive int")
        if isinstance(self.temperature, bool) or not isinstance(self.temperature, (int, float)):
            raise TypeError("ModelConfig.temperature must be a number")
        if isinstance(self.top_p, bool) or not isinstance(self.top_p, (int, float)):
            raise TypeError("ModelConfig.top_p must be a number")
        if type(self.top_k) is not int or self.top_k <= 0:
            raise ValueError("ModelConfig.top_k must be a positive int")
        if self.truncate is not None and type(self.truncate) is not bool:
            raise TypeError("ModelConfig.truncate must be a bool or None")


@dataclass(frozen=True)
class ModelInput:
    """Stateless input for one logical model turn of a single role.

    Accepts any Sequence (such as list or tuple) for messages and tools and stores
    immutable tuples internally so later caller mutations cannot affect the input.
    """

    messages: Sequence[BaseMessage]
    tools: Sequence[dict[str, Any]] = ()

    def __post_init__(self) -> None:
        if isinstance(self.messages, (str, bytes)) or not isinstance(self.messages, Sequence):
            raise TypeError("ModelInput.messages must be a sequence of BaseMessage")
        if isinstance(self.tools, (str, bytes)) or not isinstance(self.tools, Sequence):
            raise TypeError("ModelInput.tools must be a sequence of tool schema dicts")
        object.__setattr__(self, "messages", tuple(self.messages))
        object.__setattr__(self, "tools", tuple(self.tools))


@dataclass(frozen=True)
class PreparedRequest:
    """Canonical locally prepared Ollama `/api/chat` payload and exact UTF-8 wire bytes."""

    payload: dict[str, Any]
    body: bytes
    model: str
    seed: int

    @property
    def request_body_sha256(self) -> str:
        """Lowercase SHA-256 hex digest of the exact UTF-8 wire POST body bytes."""
        return hashlib.sha256(self.body).hexdigest()


@dataclass(frozen=True)
class TtftMeasurement:
    """Server-measured Time-To-First-Token (TTFT) metadata from stand Ollama HTTP headers (O-02).

    `ttft_ns` is populated ONLY when both monotonic marks, echoed `attempt_id`, clock source,
    measurer identifier, and non-decreasing order are strictly verified. Never substitutes
    `prompt_eval_duration`, `total_duration`, or HTTP first-byte latency.
    """

    attempt_id: str | None = None
    start_monotonic_ns: int | None = None
    first_token_monotonic_ns: int | None = None
    ttft_ns: int | None = None
    clock: str | None = None
    measurer: str | None = None
    missing_reason: str | None = None


def _lookup_header_ci(headers: Mapping[str, str], header_name: str) -> tuple[bool, str | None, bool]:
    """Case-insensitive header lookup returning `(present, stripped_value, duplicated)`."""
    get_list = getattr(headers, "get_list", None)
    if callable(get_list):
        values = [str(v).strip() for v in get_list(header_name)]
        if not values:
            return (False, None, False)
        if len(values) > 1:
            return (True, None, True)
        return (True, values[0], False)

    target = header_name.lower()
    matched: list[str] = []
    for k, v in headers.items():
        if str(k).lower() == target:
            matched.append(str(v).strip())
    if not matched:
        return (False, None, False)
    if len(matched) > 1:
        return (True, None, True)
    return (True, matched[0], False)


def _parse_positive_monotonic_ns(
    present: bool,
    raw: str | None,
    duplicated: bool,
) -> tuple[int | None, Literal["ok", "missing", "malformed"]]:
    if not present:
        return (None, "missing")
    if duplicated:
        return (None, "malformed")
    if raw is None or raw == "":
        return (None, "missing")
    if _STRICT_UINT_RE.fullmatch(raw) is None:
        return (None, "malformed")
    value = int(raw)
    if value <= 0:
        return (None, "malformed")
    return (value, "ok")


def parse_ttft_response_headers(
    headers: Mapping[str, str],
    *,
    expected_attempt_id: str,
) -> TtftMeasurement:
    """Strictly parse and validate the 5 stand Ollama TTFT HTTP response headers.

    Returns `TtftMeasurement` with `ttft_ns = first_token_monotonic_ns - start_monotonic_ns`
    and `missing_reason = None` ONLY when every check passes. Otherwise `ttft_ns` is strictly
    `None` with an explicit diagnostic `missing_reason`.
    """
    att_present, att_val, att_dup = _lookup_header_ci(headers, STACKHAND_ATTEMPT_ID_HEADER)
    start_present, start_val, start_dup = _lookup_header_ci(headers, STACKHAND_TTFT_START_HEADER)
    first_present, first_val, first_dup = _lookup_header_ci(
        headers, STACKHAND_TTFT_FIRST_TOKEN_HEADER
    )
    clock_present, clock_val, clock_dup = _lookup_header_ci(headers, STACKHAND_TTFT_CLOCK_HEADER)
    meas_present, meas_val, meas_dup = _lookup_header_ci(headers, STACKHAND_TTFT_MEASURER_HEADER)

    if not any((att_present, start_present, first_present, clock_present, meas_present)):
        return TtftMeasurement(
            attempt_id=expected_attempt_id,
            missing_reason="missing_headers",
        )

    start_ns, start_state = _parse_positive_monotonic_ns(start_present, start_val, start_dup)
    first_ns, first_state = _parse_positive_monotonic_ns(first_present, first_val, first_dup)
    clock = clock_val if (clock_present and not clock_dup and clock_val) else None
    measurer = meas_val if (meas_present and not meas_dup and meas_val) else None

    if not att_present or att_dup or not att_val:
        reason: str = "attempt_id_mismatch" if att_dup else "missing_attempt_id"
        return TtftMeasurement(
            attempt_id=expected_attempt_id,
            start_monotonic_ns=start_ns,
            first_token_monotonic_ns=first_ns,
            ttft_ns=None,
            clock=clock,
            measurer=measurer,
            missing_reason=reason,
        )

    if att_val != expected_attempt_id:
        return TtftMeasurement(
            attempt_id=expected_attempt_id,
            start_monotonic_ns=start_ns,
            first_token_monotonic_ns=first_ns,
            ttft_ns=None,
            clock=clock,
            measurer=measurer,
            missing_reason="attempt_id_mismatch",
        )

    if not clock_present or clock_dup or not clock:
        return TtftMeasurement(
            attempt_id=expected_attempt_id,
            start_monotonic_ns=start_ns,
            first_token_monotonic_ns=first_ns,
            ttft_ns=None,
            clock=clock,
            measurer=measurer,
            missing_reason="incompatible_clock" if clock_dup else "missing_clock",
        )

    if clock != EXPECTED_TTFT_CLOCK:
        return TtftMeasurement(
            attempt_id=expected_attempt_id,
            start_monotonic_ns=start_ns,
            first_token_monotonic_ns=first_ns,
            ttft_ns=None,
            clock=clock,
            measurer=measurer,
            missing_reason="incompatible_clock",
        )

    if not meas_present or meas_dup or not measurer:
        return TtftMeasurement(
            attempt_id=expected_attempt_id,
            start_monotonic_ns=start_ns,
            first_token_monotonic_ns=first_ns,
            ttft_ns=None,
            clock=clock,
            measurer=measurer,
            missing_reason="missing_measurer",
        )

    if start_state == "missing":
        return TtftMeasurement(
            attempt_id=expected_attempt_id,
            start_monotonic_ns=None,
            first_token_monotonic_ns=first_ns,
            ttft_ns=None,
            clock=clock,
            measurer=measurer,
            missing_reason="missing_start_mark",
        )

    if start_state == "malformed":
        return TtftMeasurement(
            attempt_id=expected_attempt_id,
            start_monotonic_ns=None,
            first_token_monotonic_ns=first_ns,
            ttft_ns=None,
            clock=clock,
            measurer=measurer,
            missing_reason="malformed_start_mark",
        )

    if first_state == "missing":
        return TtftMeasurement(
            attempt_id=expected_attempt_id,
            start_monotonic_ns=start_ns,
            first_token_monotonic_ns=None,
            ttft_ns=None,
            clock=clock,
            measurer=measurer,
            missing_reason="missing_first_token_mark",
        )

    if first_state == "malformed":
        return TtftMeasurement(
            attempt_id=expected_attempt_id,
            start_monotonic_ns=start_ns,
            first_token_monotonic_ns=None,
            ttft_ns=None,
            clock=clock,
            measurer=measurer,
            missing_reason="malformed_first_token_mark",
        )

    assert start_ns is not None and first_ns is not None
    if first_ns < start_ns:
        return TtftMeasurement(
            attempt_id=expected_attempt_id,
            start_monotonic_ns=start_ns,
            first_token_monotonic_ns=first_ns,
            ttft_ns=None,
            clock=clock,
            measurer=measurer,
            missing_reason="non_monotonic_order",
        )

    return TtftMeasurement(
        attempt_id=expected_attempt_id,
        start_monotonic_ns=start_ns,
        first_token_monotonic_ns=first_ns,
        ttft_ns=first_ns - start_ns,
        clock=clock,
        measurer=measurer,
        missing_reason=None,
    )


@dataclass(frozen=True)
class Reply:
    """Parseable assistant response from a single physical attempt."""

    message: AIMessage
    elapsed_ns: int
    http_status: int | None = None
    attempt_id: str | None = None
    ttft: TtftMeasurement | None = None
    raw_ollama_tool_calls_json: str | None = None


@dataclass(frozen=True)
class Failure:
    """Transport, timeout, HTTP status, or response-protocol failure of one attempt."""

    kind: FailureKind
    detail: str
    elapsed_ns: int
    status: int | None = None
    attempt_id: str | None = None


@dataclass(frozen=True)
class NotSent:
    """Outcome when a logical turn is rejected locally before sending an HTTP POST."""

    reason: NotSentReason
    input_tokens: int | None
    attempts_sent: int


@dataclass(frozen=True)
class EngineMetrics:
    """Raw server-reported token counters and Ollama durations (nanoseconds)."""

    prompt_eval_count: int | None = None
    eval_count: int | None = None
    total_duration: int | None = None
    load_duration: int | None = None
    prompt_eval_duration: int | None = None
    eval_duration: int | None = None

    @property
    def total_tokens(self) -> int | None:
        """Sum of prompt and completion tokens ONLY when both are present ints, else `None`."""
        if type(self.prompt_eval_count) is int and type(self.eval_count) is int:
            return self.prompt_eval_count + self.eval_count
        return None


AttemptOutcome = Reply | Failure
TurnOutcome = Reply | Failure | NotSent


def extract_engine_metrics(message: AIMessage) -> EngineMetrics:
    """Extract raw Ollama usage counters and durations from an `AIMessage`.

    Missing fields remain `None` (SQL NULL) and are never estimated or synthesized.
    """
    meta = message.response_metadata if isinstance(message.response_metadata, dict) else {}

    def _strict_int_or_none(key: str) -> int | None:
        val = meta.get(key)
        return val if type(val) is int and val >= 0 else None

    return EngineMetrics(
        prompt_eval_count=_strict_int_or_none("prompt_eval_count"),
        eval_count=_strict_int_or_none("eval_count"),
        total_duration=_strict_int_or_none("total_duration"),
        load_duration=_strict_int_or_none("load_duration"),
        prompt_eval_duration=_strict_int_or_none("prompt_eval_duration"),
        eval_duration=_strict_int_or_none("eval_duration"),
    )


def local_tool_call_ids(message: AIMessage) -> dict[str, int]:
    """Return a copy of client-assigned `{local_call_id: raw_position_index}` for `message`."""
    raw = message.additional_kwargs.get(LOCAL_TOOL_CALL_IDS_KEY)
    if not isinstance(raw, dict):
        return {}
    return {
        call_id: pos
        for call_id, pos in raw.items()
        if isinstance(call_id, str) and type(pos) is int
    }


def is_local_tool_call_id(message: AIMessage, call_id: str) -> bool:
    """Return True iff `call_id` on `message` was assigned locally because Ollama omitted an ID."""
    return call_id in local_tool_call_ids(message)


@dataclass(frozen=True)
class ScriptedProvenance:
    """Provenance metadata binding every scripted model observation to its leaf & fixture (I-4).

    Serialized losslessly into U02 `JournalStore.fixture_ref` so SQLite observations always
    retain `leaf_version`, `fixture_ref`, and optional `(test_id, test_hash, variant)` without
    real generation build fields.
    """

    leaf_version: str
    fixture_ref: str
    test_id: str | None = None
    test_hash: str | None = None
    variant: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.leaf_version, str) or not self.leaf_version.strip():
            raise ValueError("ScriptedProvenance.leaf_version must be a non-empty string")
        if not isinstance(self.fixture_ref, str) or not self.fixture_ref.strip():
            raise ValueError("ScriptedProvenance.fixture_ref must be a non-empty string")
        for attr in ("test_id", "test_hash", "variant"):
            val = getattr(self, attr)
            if val is not None and (not isinstance(val, str) or not val.strip()):
                raise ValueError(f"ScriptedProvenance.{attr} must be a non-empty string or None")

    def with_fixture_ref(self, fixture_ref: str) -> ScriptedProvenance:
        """Return a copy overriding `fixture_ref` (e.g. for a per-step scripted fixture)."""
        if not isinstance(fixture_ref, str) or not fixture_ref.strip():
            raise ValueError("fixture_ref must be a non-empty string")
        return replace(self, fixture_ref=fixture_ref)

    def to_fixture_ref(self, *, step_fixture_ref: str | None = None) -> str:
        """Encode provenance into a canonical human-readable & round-trip parseable `fixture_ref`."""
        base_ref = step_fixture_ref if step_fixture_ref is not None else self.fixture_ref
        if not isinstance(base_ref, str) or not base_ref.strip():
            raise ValueError("fixture_ref must be a non-empty string")
        parts = urlsplit(base_ref)
        existing = [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=False)
            if k not in {"leaf_version", "test_id", "variant", "test_hash"}
        ]
        params: list[tuple[str, str]] = [*existing, ("leaf_version", self.leaf_version)]
        if self.test_id is not None:
            params.append(("test_id", self.test_id))
        if self.variant is not None:
            params.append(("variant", self.variant))
        if self.test_hash is not None:
            params.append(("test_hash", self.test_hash))
        query = urlencode(params, safe="/:.-_")
        return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))

    @classmethod
    def from_fixture_ref(cls, encoded: str) -> ScriptedProvenance | None:
        """Parse a canonical `to_fixture_ref()` string back into `ScriptedProvenance`, if encoded."""
        if not isinstance(encoded, str) or not encoded.strip():
            return None
        parts = urlsplit(encoded)
        pairs = parse_qsl(parts.query, keep_blank_values=False)
        meta: dict[str, str] = {}
        remaining: list[tuple[str, str]] = []
        for k, v in pairs:
            if k in {"leaf_version", "test_id", "variant", "test_hash"}:
                meta[k] = v
            else:
                remaining.append((k, v))
        leaf_version = meta.get("leaf_version")
        if not leaf_version:
            return None
        base_query = urlencode(remaining, safe="/:.-_") if remaining else ""
        base_ref = urlunsplit((parts.scheme, parts.netloc, parts.path, base_query, parts.fragment))
        if not base_ref:
            return None
        return cls(
            leaf_version=leaf_version,
            fixture_ref=base_ref,
            test_id=meta.get("test_id"),
            test_hash=meta.get("test_hash"),
            variant=meta.get("variant"),
        )

    def to_dict(self) -> dict[str, str | None]:
        """Return JSON-serializable provenance metadata dict."""
        return {
            "leaf_version": self.leaf_version,
            "fixture_ref": self.fixture_ref,
            "test_id": self.test_id,
            "test_hash": self.test_hash,
            "variant": self.variant,
        }


@runtime_checkable
class AttemptClient(Protocol):
    """Single-attempt transport seam shared by live Ollama (I-1/I-3) and scripted tests (I-4)."""

    def prepare(self, request: ModelInput) -> PreparedRequest: ...

    async def attempt(self, request: ModelInput) -> AttemptOutcome: ...

    async def attempt_prepared(self, prepared: PreparedRequest) -> AttemptOutcome: ...

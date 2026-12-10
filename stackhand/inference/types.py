"""Contract types, configuration, metrics, and protocols for Stackhand inference (I-1)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol, runtime_checkable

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

FailureKind = Literal["network", "timeout", "http", "protocol"]
NotSentReason = Literal["context_overflow", "model_call_limit"]
PreflightStep = Literal["prepare", "render", "tokenize"]


class InferencePreflightError(ValueError):
    """Base error for local preflight failures before admission/POST (`prepare`, `render`, `tokenize`)."""

    def __init__(
        self,
        message: str,
        *,
        step: str,
        input_tokens: int | None = None,
    ) -> None:
        super().__init__(message)
        self.step = step
        self.input_tokens = input_tokens


class RequestPreparationError(InferencePreflightError):
    """Raised when local request preparation or JSON serialization fails before POST."""

    def __init__(
        self,
        message: str,
        *,
        step: str = "prepare",
        input_tokens: int | None = None,
    ) -> None:
        super().__init__(message, step=step, input_tokens=input_tokens)


class RequestRenderError(InferencePreflightError):
    """Raised when local Ollama prompt rendering fails before tokenization."""

    def __init__(
        self,
        message: str,
        *,
        step: str = "render",
        input_tokens: int | None = None,
    ) -> None:
        super().__init__(message, step=step, input_tokens=input_tokens)


class TokenizationError(InferencePreflightError):
    """Raised when GGUF metadata verification, tokenizer loading, or tokenization fails."""

    def __init__(
        self,
        message: str,
        *,
        step: str = "tokenize",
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


@dataclass(frozen=True)
class Reply:
    """Parseable assistant response from a single physical attempt."""

    message: AIMessage
    elapsed_ns: int


@dataclass(frozen=True)
class Failure:
    """Transport, timeout, HTTP status, or response-protocol failure of one attempt."""

    kind: FailureKind
    detail: str
    elapsed_ns: int
    status: int | None = None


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


AttemptOutcome = Reply | Failure
TurnOutcome = Reply | Failure | NotSent


def extract_engine_metrics(message: AIMessage) -> EngineMetrics:
    """Extract raw Ollama usage counters and durations from an `AIMessage`.

    Missing fields remain `None` (SQL NULL) and are never estimated or synthesized.
    """
    meta = message.response_metadata if isinstance(message.response_metadata, dict) else {}

    def _strict_int_or_none(key: str) -> int | None:
        val = meta.get(key)
        return val if type(val) is int else None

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


@runtime_checkable
class AttemptClient(Protocol):
    """Single-attempt transport seam shared by live Ollama (I-1/I-3) and scripted tests (I-4)."""

    def prepare(self, request: ModelInput) -> PreparedRequest: ...

    async def attempt(self, request: ModelInput) -> AttemptOutcome: ...

    async def attempt_prepared(self, prepared: PreparedRequest) -> AttemptOutcome: ...

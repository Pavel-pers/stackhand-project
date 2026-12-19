"""Logical turn orchestrator (`run_turn`), A06 admission, and U02 observation (Phase I-3 / I07, I08).

Coordinates:
1. Single local preparation + I-2 `ContextBudgetGate` check BEFORE admission/slot.
2. Atomic two-phase A06 admission per physical POST (100 work / 400 add cap), spent ONLY at POST start.
3. Single active attempt (`batch=1`) with post-slot 120s overall deadline and monotonic `elapsed_ns`.
4. Strictly ONE `network`-only byte-identical retry reusing the exact `PreparedRequest` and `model_call_id`.
5. Clean `asyncio.CancelledError` propagation on Stop (0 spend before POST; 1 accounted cancelled
   attempt if cancelled mid-POST; zero retries; slot always released).
6. Complete U02 observation emission (`model.preflight`, `model.started`, `model.finished`) via
   `TurnObserver` with both `InMemoryTurnObserver` and direct `JournalStoreTurnObserver`.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import inspect
import json
import math
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic_ns
from typing import Any, Literal, Protocol, runtime_checkable
from uuid import uuid4

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

from stackhand.inference.client import OllamaAttempt
from stackhand.inference.codec import serialize_raw_ollama_tool_calls_json
from stackhand.inference.context import ContextBudgetResult
from stackhand.inference.gpu_sampler import GpuSamplerProtocol
from stackhand.inference.profiles import RunBuildIdentity
from stackhand.inference.types import (
    DEFAULT_ATTEMPT_TIMEOUT_S,
    LOCAL_TOOL_CALL_IDS_KEY,
    RAW_TOOL_CALLS_KEY,
    REASONING_CONTENT_KEY,
    AttemptClient,
    AttemptOutcome,
    EngineMetrics,
    Failure,
    ModelInput,
    NotSent,
    NotSentReason,
    PreparedRequest,
    Reply,
    ScriptedProvenance,
    TtftMeasurement,
    TurnOutcome,
    extract_engine_metrics,
    local_tool_call_ids,
)

WORK_SESSION_CALL_LIMIT = 100
ADD_SESSION_CALL_LIMIT = 400

SessionMode = Literal["work", "add"]
SESSION_CALL_LIMITS: dict[SessionMode, int] = {
    "work": WORK_SESSION_CALL_LIMIT,
    "add": ADD_SESSION_CALL_LIMIT,
}

TurnRole = Literal["orchestrator", "local", "local_agent", "inspector", "curator", "baseline"]
JournalRole = Literal["orchestrator", "local", "inspector", "curator", "baseline"]
ModelFinishedStatus = Literal["ok", "network", "timeout", "http", "protocol", "cancelled"]
ScopeKind = Literal["session", "operation"]
JournalEnv = Literal["client", "eval"]

VALID_TURN_ROLES: frozenset[str] = frozenset(
    {"orchestrator", "local", "local_agent", "inspector", "curator", "baseline"}
)
_UTC_FIXED_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


def normalize_journal_role(role: str) -> JournalRole:
    """Normalize a Stackhand role name to U02 `JournalStore` canonical role vocabulary.

    Bridges Group A's `"local_agent"` to Group U's `"local"` while preserving
    `"orchestrator"`, `"local"`, `"inspector"`, and `"curator"`.
    """
    if role == "local_agent" or role == "local":
        return "local"
    if role == "orchestrator":
        return "orchestrator"
    if role == "inspector":
        return "inspector"
    if role == "curator":
        return "curator"
    if role == "baseline":
        return "baseline"
    raise ValueError(
        f"Unsupported Stackhand role {role!r}; expected one of {sorted(VALID_TURN_ROLES)}"
    )


def _format_utc_timestamp(dt: datetime) -> str:
    if not isinstance(dt, datetime) or dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("utc_now must return a timezone-aware datetime")
    return dt.astimezone(UTC).strftime(_UTC_FIXED_FORMAT)


def _default_utc_now() -> datetime:
    return datetime.now(UTC)


def derive_attempt_id(
    scope_kind: ScopeKind,
    scope_id: str,
    model_call_id: str,
    attempt_no: int,
) -> str:
    """Derive a deterministic opaque ASCII header-safe ID per physical model attempt."""
    raw = f"{scope_kind}:{scope_id}:{model_call_id}:{attempt_no}".encode()
    return f"att-{hashlib.sha256(raw).hexdigest()[:32]}"


def _validate_gpu_rate_usd_per_hour(rate: float | None) -> float | None:
    if rate is None:
        return None
    if (
        isinstance(rate, bool)
        or not isinstance(rate, (int, float))
        or not math.isfinite(float(rate))
        or float(rate) < 0.0
    ):
        raise ValueError("gpu_rate_usd_per_hour must be a non-negative finite number or None")
    return float(rate)


def compute_attempt_gpu_cost_usd(
    *,
    active_gpu_time_ns: int | None,
    gpu_complete: bool | None,
    is_fixture: bool,
    gpu_rate_usd_per_hour: float | None,
) -> float | None:
    """Compute per-attempt GPU USD cost strictly from complete measured active GPU time.

    Formula (RD-003 / O-02 02.7): `active_gpu_time_ns * gpu_rate_usd_per_hour / 3_600_000_000_000`.
    Returns `None` for scripted fixtures, incomplete/missing measurements, or missing tariff.
    Measured idle zero (`active_gpu_time_ns == 0`, `gpu_complete is True`, valid rate) returns `0.0`.
    """
    if is_fixture or gpu_complete is not True:
        return None
    if type(active_gpu_time_ns) is not int or active_gpu_time_ns < 0:
        return None
    rate = _validate_gpu_rate_usd_per_hour(gpu_rate_usd_per_hour)
    if rate is None:
        return None
    return (active_gpu_time_ns * rate) / 3_600_000_000_000


def _callable_accepts_kwarg(fn: Any, kwarg: str) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_KEYWORD:
            return True
        if param.name == kwarg and param.kind in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        ):
            return True
    return False


# ---------------------------------------------------------------------------
# A06 Atomic Admission Protocol & Reference Session Budget
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AdmissionRequest:
    """Metadata passed to A06 when requesting atomic permission for one physical POST."""

    session_id: str
    role: TurnRole
    turn_id: str
    model_call_id: str
    attempt_no: int
    input_tokens: int
    run_id: str | None = None
    parent_call_id: str | None = None


@runtime_checkable
class AdmissionPermit(Protocol):
    """Two-phase permit for a single physical model send.

    Budget is consumed strictly when `commit()` succeeds right as POST starts.
    If Stop / cancellation occurs before `commit()`, `release()` frees the reservation
    without incrementing consumed session calls.
    """

    def commit(self) -> None: ...

    def release(self) -> None: ...


@runtime_checkable
class AttemptAdmission(Protocol):
    """Atomic A06 admission gate consulted before every physical attempt (attempt 1 & retry 2).

    Returns an `AdmissionPermit` when within session limits, or `None` when the session
    call ceiling is exhausted (`NotSent("model_call_limit", ...)`).
    May raise `asyncio.CancelledError` when Stop has been accepted.
    """

    async def request_attempt(self, request: AdmissionRequest) -> AdmissionPermit | None: ...


class _SessionBudgetPermit:
    """Concrete two-phase permit backed by `SessionCallBudget`."""

    def __init__(self, budget: SessionCallBudget, request: AdmissionRequest) -> None:
        self._budget = budget
        self._request = request
        self._state: Literal["reserved", "committed", "released"] = "reserved"

    def commit(self) -> None:
        if self._state != "reserved":
            raise RuntimeError(f"Admission permit already finalized ({self._state})")
        if self._budget._stopped:
            self._state = "released"
            self._budget._reserved -= 1
            raise asyncio.CancelledError("Session stopped before POST start")
        self._state = "committed"
        self._budget._reserved -= 1
        self._budget._used += 1
        self._budget._committed_requests.append(self._request)

    def release(self) -> None:
        if self._state == "reserved":
            self._state = "released"
            self._budget._reserved -= 1


class SessionCallBudget:
    """Reference A06 session call budget enforcing 100 (work) / 400 (add) sends across all roles.

    Budget units are reserved on `request_attempt()` and spent ONLY on `permit.commit()` at
    POST start. Calling `stop()` before `commit()` releases any uncommitted reservation with
    zero spend and raises `asyncio.CancelledError`.
    """

    def __init__(self, limit: int, *, used: int = 0) -> None:
        if type(limit) is not int or limit < 0:
            raise ValueError("SessionCallBudget.limit must be a non-negative int")
        if type(used) is not int or used < 0 or used > limit:
            raise ValueError(f"SessionCallBudget.used must satisfy 0 <= used <= {limit}, got {used!r}")
        self._limit = limit
        self._used = used
        self._reserved = 0
        self._stopped = False
        self._requests: list[AdmissionRequest] = []
        self._committed_requests: list[AdmissionRequest] = []

    @classmethod
    def for_mode(cls, mode: SessionMode, *, used: int = 0) -> SessionCallBudget:
        """Create a session budget with canonical ceiling (100 for `work`, 400 for `add`)."""
        if mode not in SESSION_CALL_LIMITS:
            raise ValueError(
                f"Unsupported session mode {mode!r}; expected one of {sorted(SESSION_CALL_LIMITS)}"
            )
        return cls(SESSION_CALL_LIMITS[mode], used=used)

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def used(self) -> int:
        """Committed physical sends (POSTs actually started)."""
        return self._used

    @property
    def reserved(self) -> int:
        """In-progress granted permits not yet committed or released."""
        return self._reserved

    @property
    def remaining(self) -> int:
        """Unallocated physical sends remaining before the session ceiling."""
        return self._limit - self._used - self._reserved

    @property
    def is_stopped(self) -> bool:
        return self._stopped

    @property
    def requests(self) -> tuple[AdmissionRequest, ...]:
        """All admission requests evaluated by this budget in order."""
        return tuple(self._requests)

    @property
    def committed_requests(self) -> tuple[AdmissionRequest, ...]:
        """All physical sends actually committed (POST started) under this budget."""
        return tuple(self._committed_requests)

    def stop(self) -> None:
        """Signal session Stop: rejects future admissions and any uncommitted permit at commit."""
        self._stopped = True

    async def request_attempt(self, request: AdmissionRequest) -> AdmissionPermit | None:
        self._requests.append(request)
        if self._stopped:
            raise asyncio.CancelledError("Session stopped before admission")
        if self._used + self._reserved >= self._limit:
            return None
        self._reserved += 1
        return _SessionBudgetPermit(self, request)


# ---------------------------------------------------------------------------
# U02 Correlation Context, Serializers, Observation Records & Observers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TurnContext:
    """Correlation metadata linking one logical `run_turn` call to U02 journal and eval."""

    session_id: str
    role: TurnRole
    turn_id: str
    model_call_id: str = field(default_factory=lambda: f"mc-{uuid4().hex}")
    prompt_hash: str | None = None
    expected_tool: bool = True
    scope_kind: ScopeKind = "session"
    run_id: str | None = None
    parent_call_id: str | None = None
    server_id: str | None = None
    env: JournalEnv = "client"
    is_fixture: bool = False
    fixture_ref: str | None = None
    provenance: ScriptedProvenance | None = None
    trace_id: str | None = None
    span_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.session_id, str) or not self.session_id.strip():
            raise ValueError("TurnContext.session_id must be a non-empty string")
        if self.role not in VALID_TURN_ROLES:
            raise ValueError(
                f"TurnContext.role must be one of {sorted(VALID_TURN_ROLES)}, got {self.role!r}"
            )
        if not isinstance(self.turn_id, str) or not self.turn_id.strip():
            raise ValueError("TurnContext.turn_id must be a non-empty string")
        if not isinstance(self.model_call_id, str) or not self.model_call_id.strip():
            raise ValueError("TurnContext.model_call_id must be a non-empty string")
        if type(self.expected_tool) is not bool:
            raise TypeError("TurnContext.expected_tool must be a bool")
        if self.scope_kind not in ("session", "operation"):
            raise ValueError(f"Unsupported scope_kind {self.scope_kind!r}")
        if self.env not in ("client", "eval"):
            raise ValueError(f"Unsupported env {self.env!r}")
        if type(self.is_fixture) is not bool:
            raise TypeError("TurnContext.is_fixture must be a bool")
        if self.provenance is not None:
            if not isinstance(self.provenance, ScriptedProvenance):
                raise TypeError(
                    f"TurnContext.provenance must be ScriptedProvenance or None, "
                    f"got {type(self.provenance).__name__}"
                )
            object.__setattr__(self, "is_fixture", True)
            if self.fixture_ref is None:
                object.__setattr__(self, "fixture_ref", self.provenance.to_fixture_ref())

    @classmethod
    def for_scripted(
        cls,
        *,
        session_id: str,
        role: TurnRole,
        turn_id: str,
        provenance: ScriptedProvenance,
        model_call_id: str | None = None,
        prompt_hash: str | None = None,
        expected_tool: bool = True,
        scope_kind: ScopeKind = "session",
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        env: JournalEnv = "eval",
        trace_id: str | None = None,
        span_id: str | None = None,
    ) -> TurnContext:
        """Build a `TurnContext` bound to scripted fixture provenance (`is_fixture=True`)."""
        if not isinstance(provenance, ScriptedProvenance):
            raise TypeError(f"Expected ScriptedProvenance, got {type(provenance).__name__}")
        return cls(
            session_id=session_id,
            role=role,
            turn_id=turn_id,
            model_call_id=model_call_id if model_call_id is not None else f"mc-{uuid4().hex}",
            prompt_hash=prompt_hash,
            expected_tool=expected_tool,
            scope_kind=scope_kind,
            run_id=run_id,
            parent_call_id=parent_call_id,
            server_id=server_id,
            env=env,
            is_fixture=True,
            fixture_ref=provenance.to_fixture_ref(),
            provenance=provenance,
            trace_id=trace_id,
            span_id=span_id,
        )

    @property
    def leaf_version(self) -> str | None:
        return self.provenance.leaf_version if self.provenance is not None else None

    @property
    def scope_id(self) -> str:
        return self.session_id

    @property
    def journal_role(self) -> JournalRole:
        return normalize_journal_role(self.role)


def serialize_model_input(request: ModelInput) -> dict[str, Any]:
    """Serialize a full `ModelInput(messages, tools)` into a JSON-ready snapshot for U02."""
    serialized_messages: list[dict[str, Any]] = []
    for msg in request.messages:
        serialized_messages.append(_serialize_message(msg))
    return {
        "messages": serialized_messages,
        "tools": copy.deepcopy(list(request.tools)),
    }


def _serialize_message(message: BaseMessage) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "type": message.type,
        "content": copy.deepcopy(message.content),
    }
    if message.name is not None:
        entry["name"] = message.name
    if isinstance(message, AIMessage):
        entry["tool_calls"] = copy.deepcopy(list(message.tool_calls))
        entry["invalid_tool_calls"] = copy.deepcopy(list(message.invalid_tool_calls))
        thinking = message.additional_kwargs.get(REASONING_CONTENT_KEY)
        if thinking is not None:
            entry["thinking"] = thinking
        if RAW_TOOL_CALLS_KEY in message.additional_kwargs:
            entry[RAW_TOOL_CALLS_KEY] = copy.deepcopy(message.additional_kwargs[RAW_TOOL_CALLS_KEY])
        local_ids = local_tool_call_ids(message)
        if local_ids:
            entry[LOCAL_TOOL_CALL_IDS_KEY] = local_ids
    elif isinstance(message, ToolMessage):
        entry["tool_call_id"] = message.tool_call_id
    return entry


def serialize_ai_output(
    message: AIMessage,
    *,
    raw_ollama_tool_calls_json: str | None = None,
) -> dict[str, Any]:
    """Serialize a received `AIMessage` for U02 `model.finished.output`.

    Preserves `content`, `tool_calls`, `invalid_tool_calls`, raw `ollama_tool_calls`
    (with original JSON argument types, count, order, and IDs), exact wire key order
    in `raw_ollama_tool_calls_json` (immune to `_canonical_json(..., sort_keys=True)`),
    and local-ID origin map. Thinking is stored separately in `ModelFinishedRecord.thinking`.
    """
    raw_calls = message.additional_kwargs.get(RAW_TOOL_CALLS_KEY, [])
    local_ids = local_tool_call_ids(message)
    done_reason = (
        message.response_metadata.get("done_reason")
        if isinstance(message.response_metadata, dict)
        else None
    )
    effective_raw_json = (
        raw_ollama_tool_calls_json
        if raw_ollama_tool_calls_json is not None
        else serialize_raw_ollama_tool_calls_json(raw_calls)
    )
    output: dict[str, Any] = {
        "content": message.content,
        "tool_calls": copy.deepcopy(list(message.tool_calls)),
        "invalid_tool_calls": copy.deepcopy(list(message.invalid_tool_calls)),
        RAW_TOOL_CALLS_KEY: copy.deepcopy(raw_calls) if isinstance(raw_calls, list) else [],
        "raw_ollama_tool_calls_json": effective_raw_json,
    }
    if local_ids:
        output[LOCAL_TOOL_CALL_IDS_KEY] = local_ids
    if isinstance(done_reason, str):
        output["done_reason"] = done_reason
    return output


@dataclass(frozen=True)
class ModelPreflightRecord:
    """Observation record for U02 `model.preflight(sent=False)` (window or budget refusal)."""

    ts: str
    scope_kind: ScopeKind
    scope_id: str
    session_id: str
    env: JournalEnv
    role: TurnRole
    turn_id: str
    model_call_id: str
    sent: bool
    reason: NotSentReason
    input_tokens: int | None
    attempts_sent: int
    reserve: int | None = None
    context_limit: int | None = None
    run_id: str | None = None
    parent_call_id: str | None = None
    is_fixture: bool = False
    fixture_ref: str | None = None
    leaf_version: str | None = None
    provenance: ScriptedProvenance | None = None
    trace_id: str | None = None
    span_id: str | None = None
    request_body_sha256: str | None = None

    @property
    def kind(self) -> Literal["model.preflight"]:
        return "model.preflight"


@dataclass(frozen=True)
class ModelStartedRecord:
    """Observation record for U02 `model.started` emitted when a physical POST starts."""

    ts: str
    scope_kind: ScopeKind
    scope_id: str
    session_id: str
    env: JournalEnv
    role: TurnRole
    turn_id: str
    model_call_id: str
    attempt_no: int
    model_input: dict[str, Any]
    sent_http_json: dict[str, Any]
    request_body_sha256: str
    model: str | None
    model_hash: str | None
    prompt_hash: str | None
    input_tokens: int
    input_length: int
    run_id: str | None = None
    parent_call_id: str | None = None
    server_id: str | None = None
    is_fixture: bool = False
    fixture_ref: str | None = None
    leaf_version: str | None = None
    provenance: ScriptedProvenance | None = None
    trace_id: str | None = None
    span_id: str | None = None
    attempt_id: str | None = None

    @property
    def kind(self) -> Literal["model.started"]:
        return "model.started"


@dataclass(frozen=True)
class ModelFinishedRecord:
    """Observation record for U02 `model.finished` emitted on Reply, Failure, or in-flight cancel.

    `format_valid`, `fmt_json`, `fmt_schema`, and `executed` remain `None` from the inference
    client and are determined downstream by Group A's dispatcher (A03).
    """

    ts: str
    scope_kind: ScopeKind
    scope_id: str
    session_id: str
    env: JournalEnv
    role: TurnRole
    turn_id: str
    model_call_id: str
    attempt_no: int
    status: ModelFinishedStatus
    elapsed_ns: int
    expected_tool: bool
    format_valid: bool | None = None
    fmt_json: bool | None = None
    fmt_schema: bool | None = None
    executed: bool | None = None
    output: dict[str, Any] | None = None
    thinking: str | None = None
    model: str | None = None
    model_hash: str | None = None
    prompt_hash: str | None = None
    input_tokens: int | None = None
    input_length: int | None = None
    prompt_eval_count: int | None = None
    eval_count: int | None = None
    total_duration: int | None = None
    load_duration: int | None = None
    prompt_eval_duration: int | None = None
    eval_duration: int | None = None
    gpu_ns: int | None = None
    gpu_time_source: str | None = None
    http_status: int | None = None
    error_detail: str | None = None
    run_id: str | None = None
    parent_call_id: str | None = None
    server_id: str | None = None
    is_fixture: bool = False
    fixture_ref: str | None = None
    leaf_version: str | None = None
    provenance: ScriptedProvenance | None = None
    trace_id: str | None = None
    span_id: str | None = None
    request_body_sha256: str | None = None
    attempt_id: str | None = None
    ttft_start_monotonic_ns: int | None = None
    ttft_first_token_monotonic_ns: int | None = None
    ttft_ns: int | None = None
    ttft_clock: str | None = None
    ttft_measurer: str | None = None
    ttft_missing_reason: str | None = None
    gpu_source: str | None = None
    gpu_sample_count: int | None = None
    gpu_complete: bool | None = None
    gpu_missing_reason: str | None = None
    active_gpu_time_ns: int | None = None
    util_weighted_gpu_time_ns: int | None = None
    gpu_rate_usd_per_hour: float | None = None
    gpu_rate_source: str | None = None
    gpu_cost_usd: float | None = None

    @property
    def kind(self) -> Literal["model.finished"]:
        return "model.finished"


TurnEvent = ModelPreflightRecord | ModelStartedRecord | ModelFinishedRecord


@runtime_checkable
class TurnObserver(Protocol):
    """Observation sink receiving U02 model lifecycle events from `run_turn`."""

    def on_preflight(self, record: ModelPreflightRecord) -> None: ...

    def on_started(self, record: ModelStartedRecord) -> None: ...

    def on_finished(self, record: ModelFinishedRecord) -> None: ...


class NullTurnObserver:
    """No-op `TurnObserver` used when a caller does not attach a journal sink."""

    def on_preflight(self, record: ModelPreflightRecord) -> None:
        return None

    def on_started(self, record: ModelStartedRecord) -> None:
        return None

    def on_finished(self, record: ModelFinishedRecord) -> None:
        return None


class InMemoryTurnObserver:
    """In-memory `TurnObserver` capturing ordered events and typed lists for tests."""

    def __init__(self) -> None:
        self.events: list[TurnEvent] = []
        self.preflights: list[ModelPreflightRecord] = []
        self.started: list[ModelStartedRecord] = []
        self.finished: list[ModelFinishedRecord] = []

    def on_preflight(self, record: ModelPreflightRecord) -> None:
        self.preflights.append(record)
        self.events.append(record)

    def on_started(self, record: ModelStartedRecord) -> None:
        self.started.append(record)
        self.events.append(record)

    def on_finished(self, record: ModelFinishedRecord) -> None:
        self.finished.append(record)
        self.events.append(record)

    def clear(self) -> None:
        self.events.clear()
        self.preflights.clear()
        self.started.clear()
        self.finished.clear()


@runtime_checkable
class JournalStoreProtocol(Protocol):
    """Structural protocol matching `stackhand.app.journal.JournalStore` model event methods."""

    def record_model_preflight(
        self,
        session_id: str,
        *,
        model_call_id: str,
        sent: bool,
        reason: str | None = None,
        input_tokens: int | None = None,
        attempts_sent: int = 0,
        reserve: int | None = None,
        context_limit: int | None = None,
        role: str | None = None,
        turn_id: str | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        trace_id: str | None = None,
        span_id: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
    ) -> Any: ...

    def record_model_started(
        self,
        session_id: str,
        *,
        role: str,
        turn_id: str,
        model_call_id: str,
        attempt_no: int,
        model_input: Mapping[str, Any],
        sent_http_json: Mapping[str, Any],
        model: str | None = None,
        model_hash: str | None = None,
        prompt_hash: str | None = None,
        input_tokens: int | None = None,
        input_length: int | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        trace_id: str | None = None,
        span_id: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
    ) -> Any: ...

    def record_model_finished(
        self,
        session_id: str,
        *,
        role: str,
        turn_id: str,
        model_call_id: str,
        attempt_no: int,
        status: str,
        elapsed_ns: int,
        expected_tool: bool | None = None,
        format_valid: bool | None = None,
        fmt_json: bool | None = None,
        fmt_schema: bool | None = None,
        executed: bool | None = None,
        model_input: Mapping[str, Any] | None = None,
        sent_http_json: Mapping[str, Any] | None = None,
        output: Mapping[str, Any] | None = None,
        thinking: str | None = None,
        model: str | None = None,
        model_hash: str | None = None,
        prompt_hash: str | None = None,
        input_tokens: int | None = None,
        input_length: int | None = None,
        prompt_eval_count: int | None = None,
        eval_count: int | None = None,
        total_duration: int | None = None,
        load_duration: int | None = None,
        prompt_eval_duration: int | None = None,
        eval_duration: int | None = None,
        gpu_ns: int | None = None,
        http_status: int | None = None,
        error_detail: str | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        trace_id: str | None = None,
        span_id: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
    ) -> Any: ...


def _resolve_proxy_trace_ids(
    store: Any,
    *,
    trace_id: str | None,
    span_id: str | None,
    is_finished: bool,
) -> tuple[str | None, str | None]:
    """Preserve `_TracingJournalProxy` span propagation when appending via `JournalEventInput`."""
    if trace_id is not None or span_id is not None:
        return (trace_id, span_id)
    if not hasattr(store, "last_model_span"):
        return (None, None)
    if is_finished:
        last_span = getattr(store, "last_model_span", None)
        if (
            isinstance(last_span, tuple)
            and len(last_span) == 2
            and isinstance(last_span[0], str)
            and isinstance(last_span[1], str)
        ):
            return (last_span[0], last_span[1])
    try:
        from opentelemetry import trace as otel_trace

        span = otel_trace.get_current_span()
        ctx = span.get_span_context() if span is not None else None
        if ctx is not None and ctx.is_valid:
            return (f"{ctx.trace_id:032x}", f"{ctx.span_id:016x}")
    except Exception:  # noqa: BLE001
        return (None, None)
    return (None, None)


class JournalStoreTurnObserver:
    """Direct U02 `TurnObserver` adapter writing to `stackhand.app.journal.JournalStore`.

    Preserves exact parameter names, timezone-aware UTC timestamps, NULL unmeasured metrics,
    extended O-02/O-04 observability fields (`request_body_sha256`, `attempt_id`, TTFT marks,
    GPU provenance/cost, wire-order `raw_ollama_tool_calls_json`), and Group U's
    `SecretLeakageError` defense without introducing circular imports.
    """

    def __init__(
        self,
        store: JournalStoreProtocol,
        *,
        gpu_rate_usd_per_hour: float | None = None,
        gpu_rate_source: str | None = None,
    ) -> None:
        self._store = store
        self._gpu_rate_usd_per_hour = _validate_gpu_rate_usd_per_hour(gpu_rate_usd_per_hour)
        self._gpu_rate_source = gpu_rate_source
        self.positions: list[Any] = []

    @property
    def store(self) -> JournalStoreProtocol:
        return self._store

    @property
    def gpu_rate_usd_per_hour(self) -> float | None:
        return self._gpu_rate_usd_per_hour

    @property
    def gpu_rate_source(self) -> str | None:
        return self._gpu_rate_source

    def _try_append_event(
        self,
        *,
        scope_kind: ScopeKind,
        scope_id: str,
        kind: str,
        payload: Mapping[str, Any],
        role: str | None,
        turn_id: str | None,
        run_id: str | None,
        parent_call_id: str | None,
        server_id: str | None,
        model_call_id: str,
        attempt_no: int | None,
        is_fixture: bool,
        fixture_ref: str | None,
        trace_id: str | None,
        span_id: str | None,
        ts: str,
        env: str,
    ) -> tuple[bool, Any]:
        append_fn = getattr(self._store, "append", None)
        if not callable(append_fn):
            return (False, None)
        try:
            from stackhand.app.journal import JournalEventInput
        except ImportError:
            return (False, None)

        event = JournalEventInput(
            event_id=f"evt-{uuid4().hex}",
            scope_kind=scope_kind,
            scope_id=scope_id,
            kind=kind,
            payload=dict(payload),
            role=role,
            turn_id=turn_id,
            run_id=run_id,
            parent_call_id=parent_call_id,
            server_id=server_id,
            model_call_id=model_call_id,
            attempt_no=attempt_no,
            is_fixture=is_fixture,
            fixture_ref=fixture_ref,
            trace_id=trace_id,
            span_id=span_id,
            ts=ts,
            env=env,
        )
        return (True, append_fn(event))

    def on_preflight(self, record: ModelPreflightRecord) -> None:
        journal_role = normalize_journal_role(record.role)
        preflight_fn = getattr(self._store, "record_model_preflight", None)
        if callable(preflight_fn) and _callable_accepts_kwarg(preflight_fn, "request_body_sha256"):
            pos = preflight_fn(
                record.session_id,
                model_call_id=record.model_call_id,
                sent=record.sent,
                reason=record.reason,
                input_tokens=record.input_tokens,
                attempts_sent=record.attempts_sent,
                reserve=record.reserve,
                context_limit=record.context_limit,
                request_body_sha256=record.request_body_sha256,
                role=journal_role,
                turn_id=record.turn_id,
                run_id=record.run_id,
                parent_call_id=record.parent_call_id,
                is_fixture=record.is_fixture,
                fixture_ref=record.fixture_ref,
                trace_id=record.trace_id,
                span_id=record.span_id,
                ts=record.ts,
                env=record.env,
            )
            self.positions.append(pos)
            return

        payload: dict[str, Any] = {
            "sent": record.sent,
            "reason": record.reason,
            "input_tokens": record.input_tokens,
            "attempts_sent": record.attempts_sent,
            "request_body_sha256": record.request_body_sha256,
        }
        if record.reserve is not None:
            payload["reserve"] = record.reserve
        if record.context_limit is not None:
            payload["context_limit"] = record.context_limit

        trace_id, span_id = _resolve_proxy_trace_ids(
            self._store,
            trace_id=record.trace_id,
            span_id=record.span_id,
            is_finished=False,
        )
        used_append, pos = self._try_append_event(
            scope_kind=record.scope_kind,
            scope_id=record.scope_id,
            kind="model.preflight",
            payload=payload,
            role=journal_role,
            turn_id=record.turn_id,
            run_id=record.run_id,
            parent_call_id=record.parent_call_id,
            server_id=None,
            model_call_id=record.model_call_id,
            attempt_no=None,
            is_fixture=record.is_fixture,
            fixture_ref=record.fixture_ref,
            trace_id=trace_id,
            span_id=span_id,
            ts=record.ts,
            env=record.env,
        )
        if used_append:
            self.positions.append(pos)
            return

        pos = self._store.record_model_preflight(
            record.session_id,
            model_call_id=record.model_call_id,
            sent=record.sent,
            reason=record.reason,
            input_tokens=record.input_tokens,
            attempts_sent=record.attempts_sent,
            reserve=record.reserve,
            context_limit=record.context_limit,
            role=journal_role,
            turn_id=record.turn_id,
            run_id=record.run_id,
            parent_call_id=record.parent_call_id,
            is_fixture=record.is_fixture,
            fixture_ref=record.fixture_ref,
            trace_id=record.trace_id,
            span_id=record.span_id,
            ts=record.ts,
            env=record.env,
        )
        self.positions.append(pos)

    def on_started(self, record: ModelStartedRecord) -> None:
        journal_role = normalize_journal_role(record.role)
        started_fn = getattr(self._store, "record_model_started", None)
        if (
            callable(started_fn)
            and _callable_accepts_kwarg(started_fn, "request_body_sha256")
            and _callable_accepts_kwarg(started_fn, "attempt_id")
        ):
            pos = started_fn(
                record.session_id,
                role=journal_role,
                turn_id=record.turn_id,
                model_call_id=record.model_call_id,
                attempt_no=record.attempt_no,
                attempt_id=record.attempt_id,
                model_input=record.model_input,
                sent_http_json=record.sent_http_json,
                request_body_sha256=record.request_body_sha256,
                model=record.model,
                model_hash=record.model_hash,
                prompt_hash=record.prompt_hash,
                input_tokens=record.input_tokens,
                input_length=record.input_length,
                run_id=record.run_id,
                parent_call_id=record.parent_call_id,
                server_id=record.server_id,
                is_fixture=record.is_fixture,
                fixture_ref=record.fixture_ref,
                trace_id=record.trace_id,
                span_id=record.span_id,
                ts=record.ts,
                env=record.env,
            )
            self.positions.append(pos)
            return

        payload: dict[str, Any] = {
            "attempt_no": record.attempt_no,
            "attempt_id": record.attempt_id,
            "input": dict(record.model_input),
            "sent_http_json": dict(record.sent_http_json),
            "request_body_sha256": record.request_body_sha256,
            "model": record.model,
            "model_hash": record.model_hash,
            "prompt_hash": record.prompt_hash,
            "input_tokens": record.input_tokens,
            "input_length": record.input_length,
            "is_fixture": record.is_fixture,
            "fixture_ref": record.fixture_ref,
        }
        trace_id, span_id = _resolve_proxy_trace_ids(
            self._store,
            trace_id=record.trace_id,
            span_id=record.span_id,
            is_finished=False,
        )
        used_append, pos = self._try_append_event(
            scope_kind=record.scope_kind,
            scope_id=record.scope_id,
            kind="model.started",
            payload=payload,
            role=journal_role,
            turn_id=record.turn_id,
            run_id=record.run_id,
            parent_call_id=record.parent_call_id,
            server_id=record.server_id,
            model_call_id=record.model_call_id,
            attempt_no=record.attempt_no,
            is_fixture=record.is_fixture,
            fixture_ref=record.fixture_ref,
            trace_id=trace_id,
            span_id=span_id,
            ts=record.ts,
            env=record.env,
        )
        if used_append:
            self.positions.append(pos)
            return

        pos = self._store.record_model_started(
            record.session_id,
            role=journal_role,
            turn_id=record.turn_id,
            model_call_id=record.model_call_id,
            attempt_no=record.attempt_no,
            model_input=record.model_input,
            sent_http_json=record.sent_http_json,
            model=record.model,
            model_hash=record.model_hash,
            prompt_hash=record.prompt_hash,
            input_tokens=record.input_tokens,
            input_length=record.input_length,
            run_id=record.run_id,
            parent_call_id=record.parent_call_id,
            server_id=record.server_id,
            is_fixture=record.is_fixture,
            fixture_ref=record.fixture_ref,
            trace_id=record.trace_id,
            span_id=record.span_id,
            ts=record.ts,
            env=record.env,
        )
        self.positions.append(pos)

    def on_finished(self, record: ModelFinishedRecord) -> None:
        journal_role = normalize_journal_role(record.role)

        eff_rate = (
            record.gpu_rate_usd_per_hour
            if record.gpu_rate_usd_per_hour is not None
            else self._gpu_rate_usd_per_hour
        )
        eff_rate_source = (
            record.gpu_rate_source
            if record.gpu_rate_source is not None
            else self._gpu_rate_source
        )
        eff_active_gpu_ns = (
            record.active_gpu_time_ns
            if record.active_gpu_time_ns is not None
            else record.gpu_ns
        )
        eff_gpu_complete = (
            record.gpu_complete
            if record.gpu_complete is not None
            else (not record.is_fixture and eff_active_gpu_ns is not None)
        )
        if record.gpu_cost_usd is not None:
            eff_cost_usd: float | None = record.gpu_cost_usd
        else:
            eff_cost_usd = compute_attempt_gpu_cost_usd(
                active_gpu_time_ns=eff_active_gpu_ns,
                gpu_complete=eff_gpu_complete,
                is_fixture=record.is_fixture,
                gpu_rate_usd_per_hour=eff_rate,
            )

        finished_fn = getattr(self._store, "record_model_finished", None)
        if (
            callable(finished_fn)
            and _callable_accepts_kwarg(finished_fn, "request_body_sha256")
            and _callable_accepts_kwarg(finished_fn, "ttft_ns")
            and _callable_accepts_kwarg(finished_fn, "gpu_cost_usd")
        ):
            pos = finished_fn(
                record.session_id,
                role=journal_role,
                turn_id=record.turn_id,
                model_call_id=record.model_call_id,
                attempt_no=record.attempt_no,
                attempt_id=record.attempt_id,
                request_body_sha256=record.request_body_sha256,
                status=record.status,
                elapsed_ns=record.elapsed_ns,
                expected_tool=record.expected_tool,
                format_valid=record.format_valid,
                fmt_json=record.fmt_json,
                fmt_schema=record.fmt_schema,
                executed=record.executed,
                output=record.output,
                thinking=record.thinking,
                model=record.model,
                model_hash=record.model_hash,
                prompt_hash=record.prompt_hash,
                input_tokens=record.input_tokens,
                input_length=record.input_length,
                prompt_eval_count=record.prompt_eval_count,
                eval_count=record.eval_count,
                total_duration=record.total_duration,
                load_duration=record.load_duration,
                prompt_eval_duration=record.prompt_eval_duration,
                eval_duration=record.eval_duration,
                gpu_ns=record.gpu_ns,
                gpu_time_source=record.gpu_time_source,
                gpu_source=record.gpu_source,
                gpu_sample_count=record.gpu_sample_count,
                gpu_complete=eff_gpu_complete,
                gpu_missing_reason=record.gpu_missing_reason,
                active_gpu_time_ns=eff_active_gpu_ns,
                util_weighted_gpu_time_ns=record.util_weighted_gpu_time_ns,
                gpu_rate_usd_per_hour=eff_rate,
                gpu_rate_source=eff_rate_source,
                gpu_cost_usd=eff_cost_usd,
                http_status=record.http_status,
                error_detail=record.error_detail,
                ttft_start_monotonic_ns=record.ttft_start_monotonic_ns,
                ttft_first_token_monotonic_ns=record.ttft_first_token_monotonic_ns,
                ttft_ns=record.ttft_ns,
                ttft_clock=record.ttft_clock,
                ttft_measurer=record.ttft_measurer,
                ttft_missing_reason=record.ttft_missing_reason,
                run_id=record.run_id,
                parent_call_id=record.parent_call_id,
                server_id=record.server_id,
                is_fixture=record.is_fixture,
                fixture_ref=record.fixture_ref,
                trace_id=record.trace_id,
                span_id=record.span_id,
                ts=record.ts,
                env=record.env,
            )
            self.positions.append(pos)
            return

        payload: dict[str, Any] = {
            "attempt_no": record.attempt_no,
            "attempt_id": record.attempt_id,
            "request_body_sha256": record.request_body_sha256,
            "status": record.status,
            "elapsed_ns": record.elapsed_ns,
            "expected_tool": record.expected_tool,
            "format_valid": record.format_valid,
            "fmt_json": record.fmt_json,
            "fmt_schema": record.fmt_schema,
            "executed": record.executed,
            "input": None,
            "sent_http_json": None,
            "output": dict(record.output) if record.output is not None else None,
            "thinking": record.thinking,
            "model": record.model,
            "model_hash": record.model_hash,
            "prompt_hash": record.prompt_hash,
            "input_tokens": record.input_tokens,
            "input_length": record.input_length,
            "prompt_eval_count": record.prompt_eval_count,
            "eval_count": record.eval_count,
            "total_duration": record.total_duration,
            "load_duration": record.load_duration,
            "prompt_eval_duration": record.prompt_eval_duration,
            "eval_duration": record.eval_duration,
            "gpu_ns": record.gpu_ns,
            "gpu_time_ns": record.gpu_ns,
            "gpu_time_source": record.gpu_time_source,
            "gpu_source": record.gpu_source,
            "gpu_sample_count": record.gpu_sample_count,
            "gpu_complete": eff_gpu_complete,
            "gpu_missing_reason": record.gpu_missing_reason,
            "active_gpu_time_ns": eff_active_gpu_ns,
            "util_weighted_gpu_time_ns": record.util_weighted_gpu_time_ns,
            "gpu_rate_usd_per_hour": eff_rate,
            "gpu_rate_source": eff_rate_source,
            "gpu_cost_usd": eff_cost_usd,
            "http_status": record.http_status,
            "error_detail": record.error_detail,
            "ttft_start_monotonic_ns": record.ttft_start_monotonic_ns,
            "ttft_first_token_monotonic_ns": record.ttft_first_token_monotonic_ns,
            "ttft_ns": record.ttft_ns,
            "ttft_clock": record.ttft_clock,
            "ttft_measurer": record.ttft_measurer,
            "ttft_missing_reason": record.ttft_missing_reason,
            "is_fixture": record.is_fixture,
            "fixture_ref": record.fixture_ref,
        }
        trace_id, span_id = _resolve_proxy_trace_ids(
            self._store,
            trace_id=record.trace_id,
            span_id=record.span_id,
            is_finished=True,
        )
        used_append, pos = self._try_append_event(
            scope_kind=record.scope_kind,
            scope_id=record.scope_id,
            kind="model.finished",
            payload=payload,
            role=journal_role,
            turn_id=record.turn_id,
            run_id=record.run_id,
            parent_call_id=record.parent_call_id,
            server_id=record.server_id,
            model_call_id=record.model_call_id,
            attempt_no=record.attempt_no,
            is_fixture=record.is_fixture,
            fixture_ref=record.fixture_ref,
            trace_id=trace_id,
            span_id=span_id,
            ts=record.ts,
            env=record.env,
        )
        if used_append:
            self.positions.append(pos)
            return

        pos = self._store.record_model_finished(
            record.session_id,
            role=journal_role,
            turn_id=record.turn_id,
            model_call_id=record.model_call_id,
            attempt_no=record.attempt_no,
            status=record.status,
            elapsed_ns=record.elapsed_ns,
            expected_tool=record.expected_tool,
            format_valid=record.format_valid,
            fmt_json=record.fmt_json,
            fmt_schema=record.fmt_schema,
            executed=record.executed,
            output=record.output,
            thinking=record.thinking,
            model=record.model,
            model_hash=record.model_hash,
            prompt_hash=record.prompt_hash,
            input_tokens=record.input_tokens,
            input_length=record.input_length,
            prompt_eval_count=record.prompt_eval_count,
            eval_count=record.eval_count,
            total_duration=record.total_duration,
            load_duration=record.load_duration,
            prompt_eval_duration=record.prompt_eval_duration,
            eval_duration=record.eval_duration,
            gpu_ns=record.gpu_ns,
            http_status=record.http_status,
            error_detail=record.error_detail,
            run_id=record.run_id,
            parent_call_id=record.parent_call_id,
            server_id=record.server_id,
            is_fixture=record.is_fixture,
            fixture_ref=record.fixture_ref,
            trace_id=record.trace_id,
            span_id=record.span_id,
            ts=record.ts,
            env=record.env,
        )
        self.positions.append(pos)


# ---------------------------------------------------------------------------
# Context Gate Protocol & Unified Logical Turn Orchestrator (`TurnRunner`)
# ---------------------------------------------------------------------------


@runtime_checkable
class ContextGateProtocol(Protocol):
    """Preflight context-window gate protocol satisfied by `ContextBudgetGate`."""

    def check_prepared(
        self,
        prepared: PreparedRequest,
        *,
        num_ctx: int | None = None,
        num_predict: int | None = None,
    ) -> ContextBudgetResult: ...


class TurnRunner:
    """Unified logical-turn orchestrator shared by all four Stackhand roles and I-4 scripted mode."""

    def __init__(
        self,
        attempt_client: AttemptClient,
        context_gate: ContextGateProtocol,
        *,
        build_identity: RunBuildIdentity | None = None,
        admission: AttemptAdmission | None = None,
        observer: TurnObserver | None = None,
        gpu_sampler: GpuSamplerProtocol | None = None,
        gpu_rate_usd_per_hour: float | None = None,
        gpu_rate_source: str | None = None,
        timeout_s: float | None = None,
        clock_ns: Callable[[], int] | None = None,
        utc_now: Callable[[], datetime] | None = None,
        slot: asyncio.Lock | None = None,
        before_post: Callable[[int], Awaitable[None]] | None = None,
    ) -> None:
        if not isinstance(attempt_client, AttemptClient):
            raise TypeError(f"Expected AttemptClient, got {type(attempt_client).__name__}")
        if not isinstance(context_gate, ContextGateProtocol):
            raise TypeError(f"Expected ContextGateProtocol, got {type(context_gate).__name__}")
        if build_identity is not None and not isinstance(build_identity, RunBuildIdentity):
            raise TypeError(f"Expected RunBuildIdentity or None, got {type(build_identity).__name__}")
        if gpu_sampler is not None and not isinstance(gpu_sampler, GpuSamplerProtocol):
            raise TypeError(f"Expected GpuSamplerProtocol or None, got {type(gpu_sampler).__name__}")
        if (
            build_identity is not None
            and isinstance(attempt_client, OllamaAttempt)
            and build_identity.to_model_config() != attempt_client.config
        ):
            raise ValueError(
                "RunBuildIdentity parameters/model_tag/seed must match OllamaAttempt.config"
            )
        if timeout_s is not None and (
            isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0
        ):
            raise ValueError("timeout_s must be a positive number")
        if slot is not None and not isinstance(slot, asyncio.Lock):
            raise TypeError(f"Expected asyncio.Lock or None for slot, got {type(slot).__name__}")

        self._attempt_client = attempt_client
        self._context_gate = context_gate
        self._build_identity = build_identity
        self._default_admission = admission
        self._default_observer = observer
        self._gpu_sampler = gpu_sampler
        self._gpu_rate_usd_per_hour = _validate_gpu_rate_usd_per_hour(gpu_rate_usd_per_hour)
        self._gpu_rate_source = gpu_rate_source
        if timeout_s is not None:
            self._timeout_s = float(timeout_s)
        elif isinstance(attempt_client, OllamaAttempt):
            self._timeout_s = attempt_client.timeout_s
        else:
            self._timeout_s = DEFAULT_ATTEMPT_TIMEOUT_S

        if clock_ns is not None:
            self._clock_ns = clock_ns
        elif isinstance(attempt_client, OllamaAttempt):
            self._clock_ns = attempt_client.clock_ns
        else:
            self._clock_ns = monotonic_ns

        self._utc_now = utc_now if utc_now is not None else _default_utc_now

        if slot is not None:
            self._slot = slot
        elif isinstance(attempt_client, OllamaAttempt):
            self._slot = attempt_client.slot
        else:
            client_slot = getattr(attempt_client, "slot", None)
            self._slot = client_slot if isinstance(client_slot, asyncio.Lock) else asyncio.Lock()

        self._before_post = before_post

    @property
    def attempt_client(self) -> AttemptClient:
        return self._attempt_client

    @property
    def context_gate(self) -> ContextGateProtocol:
        return self._context_gate

    @property
    def build_identity(self) -> RunBuildIdentity | None:
        return self._build_identity

    @property
    def timeout_s(self) -> float:
        return self._timeout_s

    @property
    def slot(self) -> asyncio.Lock:
        """Single-active-attempt (`batch=1`) lock guarding physical sends."""
        return self._slot

    @property
    def gpu_sampler(self) -> GpuSamplerProtocol | None:
        """Optional uniform hardware GPU occupancy sampler attached to this runner."""
        return self._gpu_sampler

    @property
    def gpu_rate_usd_per_hour(self) -> float | None:
        """Optional GPU hourly tariff (USD/hour) used for per-attempt measured GPU cost."""
        return self._gpu_rate_usd_per_hour

    @property
    def gpu_rate_source(self) -> str | None:
        """Optional GPU tariff source label (e.g. `RD-003 (L40 48 GiB)`)."""
        return self._gpu_rate_source

    def _measure_gpu_interval_details(
        self,
        start_ns: int,
        end_ns: int,
        *,
        is_fixture: bool,
    ) -> dict[str, Any]:
        """Query attached hardware GPU sampler and return full provenance & cost fields."""
        if is_fixture:
            return {
                "gpu_ns": None,
                "gpu_time_source": None,
                "gpu_source": None,
                "gpu_sample_count": None,
                "gpu_complete": False,
                "gpu_missing_reason": "scripted_attempt",
                "active_gpu_time_ns": None,
                "util_weighted_gpu_time_ns": None,
                "gpu_rate_usd_per_hour": None,
                "gpu_rate_source": None,
                "gpu_cost_usd": None,
            }
        if self._gpu_sampler is None:
            return {
                "gpu_ns": None,
                "gpu_time_source": None,
                "gpu_source": None,
                "gpu_sample_count": None,
                "gpu_complete": False,
                "gpu_missing_reason": "sampler_not_configured",
                "active_gpu_time_ns": None,
                "util_weighted_gpu_time_ns": None,
                "gpu_rate_usd_per_hour": self._gpu_rate_usd_per_hour,
                "gpu_rate_source": self._gpu_rate_source,
                "gpu_cost_usd": None,
            }
        measurement = self._gpu_sampler.measure_interval(start_ns, max(start_ns, end_ns))
        if not measurement.complete:
            return {
                "gpu_ns": None,
                "gpu_time_source": None,
                "gpu_source": measurement.source,
                "gpu_sample_count": measurement.sample_count,
                "gpu_complete": False,
                "gpu_missing_reason": measurement.missing_reason or "incomplete_gpu_measurement",
                "active_gpu_time_ns": None,
                "util_weighted_gpu_time_ns": None,
                "gpu_rate_usd_per_hour": self._gpu_rate_usd_per_hour,
                "gpu_rate_source": self._gpu_rate_source,
                "gpu_cost_usd": None,
            }
        cost_usd = compute_attempt_gpu_cost_usd(
            active_gpu_time_ns=measurement.active_gpu_time_ns,
            gpu_complete=True,
            is_fixture=False,
            gpu_rate_usd_per_hour=self._gpu_rate_usd_per_hour,
        )
        return {
            "gpu_ns": measurement.active_gpu_time_ns,
            "gpu_time_source": measurement.source,
            "gpu_source": measurement.source,
            "gpu_sample_count": measurement.sample_count,
            "gpu_complete": True,
            "gpu_missing_reason": None,
            "active_gpu_time_ns": measurement.active_gpu_time_ns,
            "util_weighted_gpu_time_ns": measurement.util_weighted_gpu_time_ns,
            "gpu_rate_usd_per_hour": self._gpu_rate_usd_per_hour,
            "gpu_rate_source": self._gpu_rate_source,
            "gpu_cost_usd": cost_usd,
        }

    def _measure_gpu_interval(
        self,
        start_ns: int,
        end_ns: int,
        *,
        is_fixture: bool,
    ) -> tuple[int | None, str | None]:
        """Backward-compatible wrapper returning `(gpu_ns, gpu_time_source)`."""
        details = self._measure_gpu_interval_details(start_ns, end_ns, is_fixture=is_fixture)
        return (details["gpu_ns"], details["gpu_time_source"])

    def _now_iso(self) -> str:
        return _format_utc_timestamp(self._utc_now())

    def _resolve_scripted_provenance(
        self,
        context: TurnContext,
        *,
        step_fixture_ref: str | None = None,
    ) -> tuple[bool, str | None, str | None, ScriptedProvenance | None]:
        """Resolve `(is_fixture, fixture_ref, leaf_version, provenance)` for one event/attempt."""
        is_scripted = bool(getattr(self._attempt_client, "is_scripted", False))
        effective_is_fixture = True if is_scripted else context.is_fixture

        client_prov_raw = getattr(self._attempt_client, "provenance", None)
        client_prov = client_prov_raw if isinstance(client_prov_raw, ScriptedProvenance) else None
        base_prov = context.provenance if context.provenance is not None else client_prov

        if base_prov is not None:
            if step_fixture_ref is not None:
                resolved_prov = base_prov.with_fixture_ref(step_fixture_ref)
            elif context.provenance is None and context.fixture_ref is not None:
                parsed_ctx = ScriptedProvenance.from_fixture_ref(context.fixture_ref)
                resolved_prov = (
                    parsed_ctx
                    if parsed_ctx is not None
                    else base_prov.with_fixture_ref(context.fixture_ref)
                )
            else:
                resolved_prov = base_prov
            return (
                effective_is_fixture,
                resolved_prov.to_fixture_ref(),
                resolved_prov.leaf_version,
                resolved_prov,
            )

        raw_ref = step_fixture_ref if step_fixture_ref is not None else context.fixture_ref
        parsed = ScriptedProvenance.from_fixture_ref(raw_ref) if raw_ref is not None else None
        return (
            effective_is_fixture,
            raw_ref,
            parsed.leaf_version if parsed is not None else None,
            parsed,
        )

    def _peek_step_fixture_ref(self) -> str | None:
        peek_fn = getattr(self._attempt_client, "peek_next_fixture_ref", None)
        if callable(peek_fn):
            raw = peek_fn()
            return raw if isinstance(raw, str) else None
        return None

    async def _execute_single_attempt(
        self,
        prepared: PreparedRequest,
        *,
        start_ns: int,
        attempt_id: str,
    ) -> AttemptOutcome:
        if (
            isinstance(self._attempt_client, OllamaAttempt)
            and self._slot is self._attempt_client.slot
        ):
            return await self._attempt_client._attempt_prepared_unlocked(
                prepared,
                attempt_id=attempt_id,
                start_ns=start_ns,
                timeout_s=self._timeout_s,
                clock_ns=self._clock_ns,
            )

        unlocked = getattr(self._attempt_client, "_attempt_prepared_unlocked", None)
        client_slot = getattr(self._attempt_client, "slot", None)
        try:
            async with asyncio.timeout(self._timeout_s):
                if callable(unlocked) and self._slot is client_slot:
                    if _callable_accepts_kwarg(unlocked, "attempt_id"):
                        return await unlocked(prepared, attempt_id=attempt_id)
                    return await unlocked(prepared)
                if _callable_accepts_kwarg(self._attempt_client.attempt_prepared, "attempt_id"):
                    return await self._attempt_client.attempt_prepared(  # type: ignore[call-arg]
                        prepared,
                        attempt_id=attempt_id,
                    )
                return await self._attempt_client.attempt_prepared(prepared)
        except TimeoutError as exc:
            detail = str(exc).strip() or f"Attempt timed out after {self._timeout_s:g}s"
            return Failure(
                kind="timeout",
                detail=detail,
                elapsed_ns=max(0, self._clock_ns() - start_ns),
                status=None,
                attempt_id=attempt_id,
            )

    def _make_preflight_record(
        self,
        context: TurnContext,
        budget_result: ContextBudgetResult,
        resolved_provenance: tuple[bool, str | None, str | None, ScriptedProvenance | None],
        *,
        reason: NotSentReason,
        attempts_sent: int,
        request_body_sha256: str | None = None,
    ) -> ModelPreflightRecord:
        is_fixture, fixture_ref, leaf_version, provenance = resolved_provenance
        return ModelPreflightRecord(
            ts=self._now_iso(),
            scope_kind=context.scope_kind,
            scope_id=context.scope_id,
            session_id=context.session_id,
            env=context.env,
            role=context.role,
            turn_id=context.turn_id,
            model_call_id=context.model_call_id,
            sent=False,
            reason=reason,
            input_tokens=budget_result.input_tokens,
            attempts_sent=attempts_sent,
            reserve=budget_result.output_reserve,
            context_limit=budget_result.num_ctx,
            run_id=context.run_id,
            parent_call_id=context.parent_call_id,
            is_fixture=is_fixture,
            fixture_ref=fixture_ref,
            leaf_version=leaf_version,
            provenance=provenance,
            trace_id=context.trace_id,
            span_id=context.span_id,
            request_body_sha256=(
                request_body_sha256
                if request_body_sha256 is not None
                else budget_result.request_body_sha256
            ),
        )

    def _make_finished_record(
        self,
        context: TurnContext,
        resolved_provenance: tuple[bool, str | None, str | None, ScriptedProvenance | None],
        *,
        attempt_no: int,
        attempt_id: str | None,
        request_body_sha256: str | None,
        status: ModelFinishedStatus,
        start_ns: int,
        elapsed_ns: int,
        input_tokens: int,
        obs_model: str | None,
        obs_model_hash: str | None,
        output: dict[str, Any] | None = None,
        thinking: str | None = None,
        metrics: EngineMetrics | None = None,
        http_status: int | None = None,
        error_detail: str | None = None,
        ttft: TtftMeasurement | None = None,
        ttft_missing_reason: str | None = None,
    ) -> ModelFinishedRecord:
        is_fixture, fixture_ref, leaf_version, provenance = resolved_provenance
        gpu_details = self._measure_gpu_interval_details(
            start_ns,
            start_ns + elapsed_ns,
            is_fixture=is_fixture,
        )

        if is_fixture and status == "ok":
            ttft_start: int | None = None
            ttft_first: int | None = None
            ttft_ns: int | None = None
            ttft_clock: str | None = None
            ttft_measurer: str | None = None
            resolved_ttft_missing: str | None = "scripted_attempt"
        elif ttft is not None:
            ttft_start = ttft.start_monotonic_ns
            ttft_first = ttft.first_token_monotonic_ns
            ttft_ns = ttft.ttft_ns
            ttft_clock = ttft.clock
            ttft_measurer = ttft.measurer
            resolved_ttft_missing = ttft.missing_reason
        else:
            ttft_start = None
            ttft_first = None
            ttft_ns = None
            ttft_clock = None
            ttft_measurer = None
            resolved_ttft_missing = ttft_missing_reason

        return ModelFinishedRecord(
            ts=self._now_iso(),
            scope_kind=context.scope_kind,
            scope_id=context.scope_id,
            session_id=context.session_id,
            env=context.env,
            role=context.role,
            turn_id=context.turn_id,
            model_call_id=context.model_call_id,
            attempt_no=attempt_no,
            status=status,
            elapsed_ns=elapsed_ns,
            expected_tool=context.expected_tool,
            format_valid=None,
            fmt_json=None,
            fmt_schema=None,
            executed=None,
            output=output,
            thinking=thinking,
            model=obs_model,
            model_hash=obs_model_hash,
            prompt_hash=context.prompt_hash,
            input_tokens=input_tokens,
            input_length=input_tokens,
            prompt_eval_count=None if metrics is None else metrics.prompt_eval_count,
            eval_count=None if metrics is None else metrics.eval_count,
            total_duration=None if metrics is None else metrics.total_duration,
            load_duration=None if metrics is None else metrics.load_duration,
            prompt_eval_duration=None if metrics is None else metrics.prompt_eval_duration,
            eval_duration=None if metrics is None else metrics.eval_duration,
            gpu_ns=gpu_details["gpu_ns"],
            gpu_time_source=gpu_details["gpu_time_source"],
            http_status=http_status,
            error_detail=error_detail,
            run_id=context.run_id,
            parent_call_id=context.parent_call_id,
            server_id=context.server_id,
            is_fixture=is_fixture,
            fixture_ref=fixture_ref,
            leaf_version=leaf_version,
            provenance=provenance,
            trace_id=context.trace_id,
            span_id=context.span_id,
            request_body_sha256=request_body_sha256,
            attempt_id=attempt_id,
            ttft_start_monotonic_ns=ttft_start,
            ttft_first_token_monotonic_ns=ttft_first,
            ttft_ns=ttft_ns,
            ttft_clock=ttft_clock,
            ttft_measurer=ttft_measurer,
            ttft_missing_reason=resolved_ttft_missing,
            gpu_source=gpu_details["gpu_source"],
            gpu_sample_count=gpu_details["gpu_sample_count"],
            gpu_complete=gpu_details["gpu_complete"],
            gpu_missing_reason=gpu_details["gpu_missing_reason"],
            active_gpu_time_ns=gpu_details["active_gpu_time_ns"],
            util_weighted_gpu_time_ns=gpu_details["util_weighted_gpu_time_ns"],
            gpu_rate_usd_per_hour=gpu_details["gpu_rate_usd_per_hour"],
            gpu_rate_source=gpu_details["gpu_rate_source"],
            gpu_cost_usd=gpu_details["gpu_cost_usd"],
        )

    async def run_turn(
        self,
        request: ModelInput,
        *,
        context: TurnContext,
        admission: AttemptAdmission | None = None,
        observer: TurnObserver | None = None,
    ) -> TurnOutcome:
        """Execute one logical model turn with preflight gate, A06 admission, 1 network retry & U02."""
        if not isinstance(context, TurnContext):
            raise TypeError(f"Expected TurnContext, got {type(context).__name__}")

        resolved_admission = admission if admission is not None else self._default_admission
        if resolved_admission is None:
            raise ValueError("run_turn requires an AttemptAdmission (pass on TurnRunner or run_turn)")
        resolved_observer: TurnObserver = (
            observer
            if observer is not None
            else (self._default_observer if self._default_observer is not None else NullTurnObserver())
        )

        # Resolve baseline fixture/provenance metadata (enforces is_fixture=True for scripted clients).
        preflight_prov = self._resolve_scripted_provenance(context)
        effective_is_fixture = preflight_prov[0]

        # Step 1: Lock canonical request bytes & verify context window BEFORE slot or admission.
        # Any local prepare/render/tokenize InferencePreflightError propagates directly with
        # `.step` and `.input_tokens = None` (0 admissions, 0 POSTs, 0 model events).
        prepared = self._attempt_client.prepare(request)
        request_body_sha256 = prepared.request_body_sha256
        budget_result = self._context_gate.check_prepared(prepared)
        if not budget_result.allowed:
            resolved_observer.on_preflight(
                self._make_preflight_record(
                    context,
                    budget_result,
                    preflight_prov,
                    reason="context_overflow",
                    attempts_sent=0,
                    request_body_sha256=request_body_sha256,
                )
            )
            return NotSent(
                reason="context_overflow",
                input_tokens=budget_result.input_tokens,
                attempts_sent=0,
            )

        # Freeze immutable observation snapshots once for attempt 1 and any byte-identical retry.
        input_tokens = budget_result.input_tokens
        model_input_snapshot = serialize_model_input(request)
        sent_http_json: dict[str, Any] = json.loads(prepared.body.decode("utf-8"))

        # Fixture observations omit real generation build fields per inference-client.md & I-4.
        if effective_is_fixture:
            obs_model: str | None = None
            obs_model_hash: str | None = None
        elif self._build_identity is not None:
            obs_model = self._build_identity.model_tag
            obs_model_hash = self._build_identity.model_hash
        else:
            obs_model = prepared.model
            obs_model_hash = None

        attempts_sent = 0

        for attempt_no in (1, 2):
            async with self._slot:
                permit = await resolved_admission.request_attempt(
                    AdmissionRequest(
                        session_id=context.session_id,
                        role=context.role,
                        turn_id=context.turn_id,
                        model_call_id=context.model_call_id,
                        attempt_no=attempt_no,
                        input_tokens=input_tokens,
                        run_id=context.run_id,
                        parent_call_id=context.parent_call_id,
                    )
                )
                if permit is None:
                    resolved_observer.on_preflight(
                        self._make_preflight_record(
                            context,
                            budget_result,
                            preflight_prov,
                            reason="model_call_limit",
                            attempts_sent=attempts_sent,
                            request_body_sha256=request_body_sha256,
                        )
                    )
                    return NotSent(
                        reason="model_call_limit",
                        input_tokens=input_tokens,
                        attempts_sent=attempts_sent,
                    )

                committed = False
                try:
                    # Cooperative pre-POST cancellation checkpoint: if Stop arrives after permit
                    # grant but before POST starts, release the permit with 0 spend and 0 events.
                    await asyncio.sleep(0)
                    if self._before_post is not None:
                        await self._before_post(attempt_no)

                    # Atomic commit strictly at POST start (raises CancelledError if stopped).
                    permit.commit()
                    committed = True
                    attempts_sent += 1

                    attempt_id = derive_attempt_id(
                        context.scope_kind,
                        context.scope_id,
                        context.model_call_id,
                        attempt_no,
                    )

                    # Resolve per-attempt fixture provenance (supports per-step fixture_ref override).
                    attempt_prov = self._resolve_scripted_provenance(
                        context, step_fixture_ref=self._peek_step_fixture_ref()
                    )
                    (
                        attempt_is_fixture,
                        attempt_fixture_ref,
                        attempt_leaf_version,
                        attempt_provenance,
                    ) = attempt_prov

                    resolved_observer.on_started(
                        ModelStartedRecord(
                            ts=self._now_iso(),
                            scope_kind=context.scope_kind,
                            scope_id=context.scope_id,
                            session_id=context.session_id,
                            env=context.env,
                            role=context.role,
                            turn_id=context.turn_id,
                            model_call_id=context.model_call_id,
                            attempt_no=attempt_no,
                            model_input=copy.deepcopy(model_input_snapshot),
                            sent_http_json=copy.deepcopy(sent_http_json),
                            request_body_sha256=request_body_sha256,
                            model=obs_model,
                            model_hash=obs_model_hash,
                            prompt_hash=context.prompt_hash,
                            input_tokens=input_tokens,
                            input_length=input_tokens,
                            run_id=context.run_id,
                            parent_call_id=context.parent_call_id,
                            server_id=context.server_id,
                            is_fixture=attempt_is_fixture,
                            fixture_ref=attempt_fixture_ref,
                            leaf_version=attempt_leaf_version,
                            provenance=attempt_provenance,
                            trace_id=context.trace_id,
                            span_id=context.span_id,
                            attempt_id=attempt_id,
                        )
                    )

                    start_ns = self._clock_ns()
                    try:
                        outcome = await self._execute_single_attempt(
                            prepared,
                            start_ns=start_ns,
                            attempt_id=attempt_id,
                        )
                    except asyncio.CancelledError:
                        resolved_observer.on_finished(
                            self._make_finished_record(
                                context,
                                attempt_prov,
                                attempt_no=attempt_no,
                                attempt_id=attempt_id,
                                request_body_sha256=request_body_sha256,
                                status="cancelled",
                                start_ns=start_ns,
                                elapsed_ns=max(0, self._clock_ns() - start_ns),
                                input_tokens=input_tokens,
                                obs_model=obs_model,
                                obs_model_hash=obs_model_hash,
                                error_detail="cancelled",
                                ttft_missing_reason="attempt_cancelled",
                            )
                        )
                        raise

                    if isinstance(outcome, Reply):
                        metrics = (
                            None
                            if attempt_is_fixture
                            else extract_engine_metrics(outcome.message)
                        )
                        raw_thinking = outcome.message.additional_kwargs.get(REASONING_CONTENT_KEY)
                        thinking = raw_thinking if isinstance(raw_thinking, str) else None
                        resolved_attempt_id = (
                            outcome.attempt_id if outcome.attempt_id is not None else attempt_id
                        )
                        resolved_observer.on_finished(
                            self._make_finished_record(
                                context,
                                attempt_prov,
                                attempt_no=attempt_no,
                                attempt_id=resolved_attempt_id,
                                request_body_sha256=request_body_sha256,
                                status="ok",
                                start_ns=start_ns,
                                elapsed_ns=outcome.elapsed_ns,
                                input_tokens=input_tokens,
                                obs_model=obs_model,
                                obs_model_hash=obs_model_hash,
                                output=serialize_ai_output(
                                    outcome.message,
                                    raw_ollama_tool_calls_json=outcome.raw_ollama_tool_calls_json,
                                ),
                                thinking=thinking,
                                metrics=metrics,
                                http_status=outcome.http_status,
                                ttft=outcome.ttft,
                                ttft_missing_reason=(
                                    "scripted_attempt"
                                    if attempt_is_fixture
                                    else ("missing_headers" if outcome.ttft is None else None)
                                ),
                            )
                        )
                        return outcome

                    resolved_attempt_id = (
                        outcome.attempt_id if outcome.attempt_id is not None else attempt_id
                    )
                    resolved_observer.on_finished(
                        self._make_finished_record(
                            context,
                            attempt_prov,
                            attempt_no=attempt_no,
                            attempt_id=resolved_attempt_id,
                            request_body_sha256=request_body_sha256,
                            status=outcome.kind,
                            start_ns=start_ns,
                            elapsed_ns=outcome.elapsed_ns,
                            input_tokens=input_tokens,
                            obs_model=obs_model,
                            obs_model_hash=obs_model_hash,
                            http_status=outcome.status,
                            error_detail=outcome.detail,
                            ttft_missing_reason=f"attempt_failed_{outcome.kind}",
                        )
                    )
                    if outcome.kind == "network" and attempt_no == 1:
                        continue
                    return outcome
                finally:
                    if not committed:
                        permit.release()

        raise RuntimeError("Unreachable: logical turn loop exited without outcome")


async def run_turn(
    request: ModelInput,
    *,
    context: TurnContext,
    attempt_client: AttemptClient,
    context_gate: ContextGateProtocol,
    admission: AttemptAdmission,
    observer: TurnObserver | None = None,
    build_identity: RunBuildIdentity | None = None,
    gpu_sampler: GpuSamplerProtocol | None = None,
    gpu_rate_usd_per_hour: float | None = None,
    gpu_rate_source: str | None = None,
    timeout_s: float | None = None,
    clock_ns: Callable[[], int] | None = None,
    utc_now: Callable[[], datetime] | None = None,
    slot: asyncio.Lock | None = None,
    before_post: Callable[[int], Awaitable[None]] | None = None,
) -> TurnOutcome:
    """Functional entrypoint executing one logical model turn via `TurnRunner`."""
    runner = TurnRunner(
        attempt_client,
        context_gate,
        build_identity=build_identity,
        admission=admission,
        observer=observer,
        gpu_sampler=gpu_sampler,
        gpu_rate_usd_per_hour=gpu_rate_usd_per_hour,
        gpu_rate_source=gpu_rate_source,
        timeout_s=timeout_s,
        clock_ns=clock_ns,
        utc_now=utc_now,
        slot=slot,
        before_post=before_post,
    )
    return await runner.run_turn(request, context=context)

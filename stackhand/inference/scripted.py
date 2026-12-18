"""Finite-queue scripted attempt client and fixture provenance helpers (Phase I-4 / I06).

Plugs into the exact same `AttemptClient` / `TurnRunner.run_turn` seam as `OllamaAttempt`
with zero HTTP/socket calls so Group A (`A17`/`A18`) and Group E (`E05`/`E11`) can
deterministically exercise every system invariant, edge case, and cross-group boundary.
"""

from __future__ import annotations

import asyncio
import copy
from collections import deque
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Self
from uuid import uuid4

from langchain_core.messages import BaseMessage

from stackhand.inference.codec import (
    decode_ollama_reply,
    prepare_request,
    serialize_raw_ollama_tool_calls_json,
)
from stackhand.inference.profiles import QWEN38_27B_PROFILE, sha256_bytes
from stackhand.inference.turn import JournalEnv, ScopeKind, TurnContext, TurnRole
from stackhand.inference.types import (
    RAW_TOOL_CALLS_KEY,
    AttemptOutcome,
    Failure,
    FailureKind,
    ModelConfig,
    ModelInput,
    PreparedRequest,
    Reply,
    RequestPreparationError,
    ScriptedProvenance,
    TtftMeasurement,
)

DEFAULT_SCRIPTED_LEAF_VERSION = "inline"
DEFAULT_SCRIPTED_FIXTURE_REF = "scripted://inline"

ScriptedAttemptOutcome = AttemptOutcome | Literal["cancelled"]


# ---------------------------------------------------------------------------
# Typed Scripted Scenario Exceptions
# ---------------------------------------------------------------------------


class ScriptedScenarioError(RuntimeError):
    """Base error for scripted model scenario contract violations."""


@dataclass(frozen=True)
class ScriptedViolation:
    """Recorded scenario violation persisted inside `ScriptedAttemptClient`."""

    kind: Literal["queue_exhausted"]
    attempt_index: int
    total_steps: int
    body_sha256: str
    detail: str


class ScriptedQueueExhaustedError(ScriptedScenarioError):
    """Raised when an attempt is requested after the finite scripted queue is exhausted."""

    def __init__(
        self,
        message: str,
        *,
        attempt_index: int,
        total_steps: int,
        request_body_sha256: str | None = None,
        prepared_model: str | None = None,
        violations: tuple[ScriptedViolation, ...] = (),
    ) -> None:
        super().__init__(message)
        self.attempt_index = attempt_index
        self.total_steps = total_steps
        self.request_body_sha256 = request_body_sha256
        self.prepared_model = prepared_model
        self.violations = violations


class ScriptedQueueLeftoverError(ScriptedScenarioError):
    """Raised when a scripted scenario completes with unconsumed items still in the queue."""

    def __init__(
        self,
        message: str,
        *,
        remaining_count: int,
        consumed_count: int,
        total_steps: int,
    ) -> None:
        super().__init__(message)
        self.remaining_count = remaining_count
        self.consumed_count = consumed_count
        self.total_steps = total_steps


class ScriptedFixtureMissingError(ScriptedScenarioError):
    """Raised before scenario start when a mandatory fixture is missing (`incomplete`, 0 calls)."""

    def __init__(
        self,
        message: str,
        *,
        missing_fixtures: tuple[str, ...] = (),
        provenance: ScriptedProvenance | None = None,
    ) -> None:
        super().__init__(message)
        self.missing_fixtures = missing_fixtures
        self.provenance = provenance
        self.status: Literal["incomplete"] = "incomplete"
        self.model_error: Literal[False] = False


# ---------------------------------------------------------------------------
# Scripted Step, Snapshot & Pre-Start Fixture Check Models
# ---------------------------------------------------------------------------


def _clone_outcome(
    outcome: AttemptOutcome,
    *,
    attempt_id: str | None = None,
    force_scripted_ttft: bool = False,
) -> AttemptOutcome:
    if isinstance(outcome, Reply):
        cloned_msg = copy.deepcopy(outcome.message)
        raw_tc_json = (
            outcome.raw_ollama_tool_calls_json
            if outcome.raw_ollama_tool_calls_json is not None
            else serialize_raw_ollama_tool_calls_json(
                cloned_msg.additional_kwargs.get(RAW_TOOL_CALLS_KEY)
            )
        )
        effective_attempt_id = attempt_id if attempt_id is not None else outcome.attempt_id
        ttft = (
            TtftMeasurement(attempt_id=effective_attempt_id, missing_reason="scripted_attempt")
            if force_scripted_ttft
            else outcome.ttft
        )
        return Reply(
            message=cloned_msg,
            elapsed_ns=outcome.elapsed_ns,
            http_status=outcome.http_status,
            attempt_id=effective_attempt_id,
            ttft=ttft,
            raw_ollama_tool_calls_json=raw_tc_json,
        )
    if isinstance(outcome, Failure):
        effective_attempt_id = attempt_id if attempt_id is not None else outcome.attempt_id
        return Failure(
            kind=outcome.kind,
            detail=outcome.detail,
            elapsed_ns=outcome.elapsed_ns,
            status=outcome.status,
            attempt_id=effective_attempt_id,
        )
    raise TypeError(f"Expected Reply or Failure, got {type(outcome).__name__}")


@dataclass(frozen=True)
class ScriptedStep:
    """One element of a finite scripted attempt queue.

    Supports optional deterministic synchronization hooks (`on_started`, `wait_event`,
    `before_return`) for mid-attempt Stop and SSE disconnect testing, plus an optional
    per-step `fixture_ref` override.
    """

    outcome: AttemptOutcome
    fixture_ref: str | None = None
    on_started: asyncio.Event | None = None
    wait_event: asyncio.Event | None = None
    before_return: Callable[[PreparedRequest, int], Awaitable[None]] | None = None
    label: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.outcome, (Reply, Failure)):
            raise TypeError(
                f"ScriptedStep.outcome must be Reply or Failure, got {type(self.outcome).__name__}"
            )
        if self.fixture_ref is not None and (
            not isinstance(self.fixture_ref, str) or not self.fixture_ref.strip()
        ):
            raise ValueError("ScriptedStep.fixture_ref must be a non-empty string or None")
        if self.on_started is not None and not isinstance(self.on_started, asyncio.Event):
            raise TypeError("ScriptedStep.on_started must be an asyncio.Event or None")
        if self.wait_event is not None and not isinstance(self.wait_event, asyncio.Event):
            raise TypeError("ScriptedStep.wait_event must be an asyncio.Event or None")
        if self.before_return is not None and not callable(self.before_return):
            raise TypeError("ScriptedStep.before_return must be an async callable or None")
        if self.label is not None and (not isinstance(self.label, str) or not self.label.strip()):
            raise ValueError("ScriptedStep.label must be a non-empty string or None")
        # Isolate stored Reply from any subsequent mutation of caller's AIMessage.
        object.__setattr__(self, "outcome", _clone_outcome(self.outcome))


ScriptedStepInput = AttemptOutcome | ScriptedStep


@dataclass(frozen=True)
class ScriptedAttemptSnapshot:
    """Immutable deep-copied input and outcome snapshot captured for one started imitation."""

    index: int
    messages: tuple[BaseMessage, ...]
    tools: tuple[dict[str, Any], ...]
    prepared: PreparedRequest
    body_sha256: str
    outcome: ScriptedAttemptOutcome
    fixture_ref: str
    label: str | None = None


@dataclass(frozen=True)
class ScriptedScenarioSpec:
    """Pre-start specification binding a scripted scenario to provenance, fixtures, and steps."""

    provenance: ScriptedProvenance
    steps: tuple[ScriptedStep, ...]
    required_fixtures: tuple[Path, ...] = ()
    input_payload: Mapping[str, Any] | None = None
    input_required: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.provenance, ScriptedProvenance):
            raise TypeError(
                f"ScriptedScenarioSpec.provenance must be ScriptedProvenance, "
                f"got {type(self.provenance).__name__}"
            )
        normalized_steps = tuple(_coerce_step(item) for item in self.steps)
        object.__setattr__(self, "steps", normalized_steps)
        normalized_paths = tuple(Path(p) for p in self.required_fixtures)
        object.__setattr__(self, "required_fixtures", normalized_paths)
        if type(self.input_required) is not bool:
            raise TypeError("ScriptedScenarioSpec.input_required must be a bool")


@dataclass(frozen=True)
class ScriptedFixtureCheckResult:
    """Pre-start fixture readiness verdict (`ready` vs `incomplete`, never a model error)."""

    status: Literal["ready", "incomplete"]
    provenance: ScriptedProvenance
    missing_fixtures: tuple[str, ...] = ()
    reason: str | None = None
    model_error: Literal[False] = False

    @property
    def is_ready(self) -> bool:
        return self.status == "ready"


def _coerce_step(item: ScriptedStepInput) -> ScriptedStep:
    if isinstance(item, ScriptedStep):
        return item
    if isinstance(item, (Reply, Failure)):
        return ScriptedStep(outcome=item)
    raise TypeError(
        f"Expected Reply, Failure, or ScriptedStep in scripted queue, got {type(item).__name__}"
    )


# ---------------------------------------------------------------------------
# Pre-Start Mandatory Fixture Checks (Invariant 5 & Row 12)
# ---------------------------------------------------------------------------


def check_scripted_fixtures(spec: ScriptedScenarioSpec) -> ScriptedFixtureCheckResult:
    """Validate mandatory fixtures before starting a scripted scenario (0 attempts on missing)."""
    if not isinstance(spec, ScriptedScenarioSpec):
        raise TypeError(f"Expected ScriptedScenarioSpec, got {type(spec).__name__}")

    missing: list[str] = []
    for path in spec.required_fixtures:
        if not path.is_file():
            missing.append(str(path))
    if spec.input_required and spec.input_payload is None:
        missing.append(spec.provenance.fixture_ref)

    if missing:
        deduped = tuple(dict.fromkeys(missing))
        return ScriptedFixtureCheckResult(
            status="incomplete",
            provenance=spec.provenance,
            missing_fixtures=deduped,
            reason=f"Missing mandatory scripted fixture(s): {', '.join(deduped)}",
            model_error=False,
        )

    return ScriptedFixtureCheckResult(
        status="ready",
        provenance=spec.provenance,
        missing_fixtures=(),
        reason=None,
        model_error=False,
    )


def require_scripted_fixture(spec: ScriptedScenarioSpec) -> ScriptedScenarioSpec:
    """Ensure all mandatory fixtures exist prior to starting; raise `ScriptedFixtureMissingError`."""
    check = check_scripted_fixtures(spec)
    if not check.is_ready:
        raise ScriptedFixtureMissingError(
            check.reason or "Mandatory scripted fixture is missing",
            missing_fixtures=check.missing_fixtures,
            provenance=check.provenance,
        )
    return spec


def check_eval_variant_ready(
    loaded_package: Any,
    variant: str,
    *,
    leaf_version: str = "0.5",
) -> ScriptedFixtureCheckResult:
    """Check pre-start input fixture readiness on a Group E `LoadedPackage` variant.

    Uses structural attribute access so `stackhand.inference` stays decoupled from
    `stackhand.eval`. Marks the check `incomplete` (`model_error=False`) with 0 attempts
    whenever the variant or its mandatory input fixture is missing or non-executable.
    """
    test_id = str(getattr(loaded_package, "test_id", None) or getattr(loaded_package, "requested_test_id", "unknown"))
    test_hash = getattr(loaded_package, "computed_test_hash", None)
    variants_map = getattr(loaded_package, "variants", None)
    leaf_dir = getattr(loaded_package, "leaf_dir", None)

    if not isinstance(variants_map, Mapping) or variant not in variants_map:
        fallback_prov = ScriptedProvenance(
            leaf_version=leaf_version,
            fixture_ref=f"{test_id}:{variant}:missing",
            test_id=test_id,
            test_hash=test_hash if isinstance(test_hash, str) and test_hash else None,
            variant=variant,
        )
        return ScriptedFixtureCheckResult(
            status="incomplete",
            provenance=fallback_prov,
            missing_fixtures=(f"{test_id}:{variant}",),
            reason=f"Variant {variant!r} is missing from eval package {test_id!r}",
            model_error=False,
        )

    loaded_variant = variants_map[variant]
    input_rel = getattr(loaded_variant, "input_path", None)
    fixture_ref = (
        str(input_rel)
        if isinstance(input_rel, str) and input_rel.strip()
        else f"{test_id}:{variant}:input"
    )
    provenance = ScriptedProvenance(
        leaf_version=leaf_version,
        fixture_ref=fixture_ref,
        test_id=test_id,
        test_hash=test_hash if isinstance(test_hash, str) and test_hash else None,
        variant=variant,
    )

    missing: list[str] = []
    reasons: list[str] = []

    if getattr(loaded_variant, "input_data", None) is None:
        missing.append(fixture_ref)
        reasons.append(f"mandatory input fixture {fixture_ref!r} is missing or unreadable")

    if isinstance(leaf_dir, Path) and isinstance(input_rel, str) and input_rel.strip():
        candidate_path = (leaf_dir / input_rel).resolve()
        if not candidate_path.is_file():
            if fixture_ref not in missing:
                missing.append(fixture_ref)
            reasons.append(f"input fixture file not found on disk: {input_rel}")

    if not bool(getattr(loaded_variant, "executable", False)):
        diags = getattr(loaded_variant, "diagnostics", ()) or ()
        diag_codes = [str(getattr(d, "code", "unknown")) for d in diags]
        if diag_codes:
            reasons.append(f"variant not executable ({', '.join(diag_codes)})")
        else:
            reasons.append("variant is not executable")
        if not missing:
            missing.append(fixture_ref)

    if missing or reasons:
        return ScriptedFixtureCheckResult(
            status="incomplete",
            provenance=provenance,
            missing_fixtures=tuple(dict.fromkeys(missing)),
            reason="; ".join(dict.fromkeys(reasons)),
            model_error=False,
        )

    return ScriptedFixtureCheckResult(
        status="ready",
        provenance=provenance,
        missing_fixtures=(),
        reason=None,
        model_error=False,
    )


# ---------------------------------------------------------------------------
# Finite-Queue Scripted Attempt Client (`AttemptClient` Implementation)
# ---------------------------------------------------------------------------


class ScriptedAttemptClient:
    """Finite-queue scripted `AttemptClient` plugging into `TurnRunner.run_turn` (I06).

    Invariants enforced:
    1. Uses canonical `prepare_request(request, config)` (same seam as `OllamaAttempt`), 0 HTTP calls.
    2. Consumes strictly 1 element per started imitation; pre-send refusals preserve the queue.
       Never cycles or repeats once exhausted.
    3. Captures immutable deep-copied snapshots (`messages`, `tools`, `prepared`, `body_sha256`,
       `outcome`) immune to post-call mutations of caller state or returned messages.
    4. Retains any queue-exhaustion violation in `violations` / `exhausted_calls` so
       `assert_complete()` (and `with` / `async with` exit) ALWAYS fails even if an
       intermediate graph caught `ScriptedQueueExhaustedError`.
    5. Fails `assert_complete()` (and clean context-manager exit) with `ScriptedQueueLeftoverError`
       when unconsumed items remain.
    6. Exposes `is_scripted = True` and `provenance` so `TurnRunner` guarantees `is_fixture=True`,
       leaf version + fixture_ref, and omission of all real generation build/metric fields.
    """

    is_scripted: Literal[True] = True

    def __init__(
        self,
        steps: Sequence[ScriptedStepInput],
        *,
        config: ModelConfig | None = None,
        provenance: ScriptedProvenance | None = None,
        leaf_version: str | None = None,
        fixture_ref: str | None = None,
        test_id: str | None = None,
        test_hash: str | None = None,
        variant: str | None = None,
        slot: asyncio.Lock | None = None,
    ) -> None:
        if isinstance(steps, (str, bytes)) or not isinstance(steps, Sequence):
            raise TypeError("ScriptedAttemptClient.steps must be a sequence of Reply, Failure, or ScriptedStep")
        if config is not None and not isinstance(config, ModelConfig):
            raise TypeError(f"Expected ModelConfig or None, got {type(config).__name__}")
        if slot is not None and not isinstance(slot, asyncio.Lock):
            raise TypeError(f"Expected asyncio.Lock or None for slot, got {type(slot).__name__}")

        if provenance is not None:
            if not isinstance(provenance, ScriptedProvenance):
                raise TypeError(
                    f"Expected ScriptedProvenance or None, got {type(provenance).__name__}"
                )
            if any(x is not None for x in (leaf_version, fixture_ref, test_id, test_hash, variant)):
                raise ValueError(
                    "Pass either `provenance` or individual provenance fields, not both"
                )
            resolved_prov = provenance
        else:
            resolved_prov = ScriptedProvenance(
                leaf_version=leaf_version or DEFAULT_SCRIPTED_LEAF_VERSION,
                fixture_ref=fixture_ref or DEFAULT_SCRIPTED_FIXTURE_REF,
                test_id=test_id,
                test_hash=test_hash,
                variant=variant,
            )

        coerced = [_coerce_step(item) for item in steps]
        self._config: ModelConfig = (
            config if config is not None else QWEN38_27B_PROFILE.to_model_config(seed=0)
        )
        self._provenance: ScriptedProvenance = resolved_prov
        self._slot: asyncio.Lock = slot if slot is not None else asyncio.Lock()
        self._queue: deque[ScriptedStep] = deque(coerced)
        self._total_steps: int = len(coerced)
        self._consumed: int = 0
        self._exhausted_calls: int = 0
        self._snapshots: list[ScriptedAttemptSnapshot] = []
        self._violations: list[ScriptedViolation] = []
        self._prepared_inputs_by_id: dict[
            int, tuple[tuple[BaseMessage, ...], tuple[dict[str, Any], ...]]
        ] = {}
        self._prepared_inputs_by_hash: dict[
            str, tuple[tuple[BaseMessage, ...], tuple[dict[str, Any], ...]]
        ] = {}

    @classmethod
    def from_spec(
        cls,
        spec: ScriptedScenarioSpec,
        *,
        config: ModelConfig | None = None,
        slot: asyncio.Lock | None = None,
    ) -> ScriptedAttemptClient:
        """Validate mandatory fixtures first (`require_scripted_fixture`) and build a client."""
        checked = require_scripted_fixture(spec)
        return cls(
            checked.steps,
            config=config,
            provenance=checked.provenance,
            slot=slot,
        )

    @property
    def config(self) -> ModelConfig:
        return self._config

    @property
    def provenance(self) -> ScriptedProvenance:
        return self._provenance

    @property
    def slot(self) -> asyncio.Lock:
        """Single-active-attempt (`batch=1`) lock shared with `TurnRunner`."""
        return self._slot

    @property
    def total_steps(self) -> int:
        return self._total_steps

    @property
    def consumed_count(self) -> int:
        return self._consumed

    @property
    def remaining(self) -> int:
        return len(self._queue)

    @property
    def exhausted_calls(self) -> int:
        return self._exhausted_calls

    @property
    def http_requests_count(self) -> int:
        """Always 0: `ScriptedAttemptClient` never performs HTTP/socket I/O."""
        return 0

    @property
    def snapshots(self) -> tuple[ScriptedAttemptSnapshot, ...]:
        """Immutable tuple of deep-copied attempt snapshots in execution order."""
        return tuple(self._snapshots)

    @property
    def violations(self) -> tuple[ScriptedViolation, ...]:
        """Persisted scenario violations (retained even if caller caught an error)."""
        return tuple(self._violations)

    def peek_next_fixture_ref(self) -> str | None:
        """Non-mutating peek of the next step's optional `fixture_ref` override."""
        if not self._queue:
            return None
        return self._queue[0].fixture_ref

    def bind_context(
        self,
        *,
        session_id: str,
        role: TurnRole,
        turn_id: str,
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
        """Build a `TurnContext` pre-bound to this client's `ScriptedProvenance` (`is_fixture=True`)."""
        return bind_scripted_context(
            session_id=session_id,
            role=role,
            turn_id=turn_id,
            provenance=self._provenance,
            model_call_id=model_call_id,
            prompt_hash=prompt_hash,
            expected_tool=expected_tool,
            scope_kind=scope_kind,
            run_id=run_id,
            parent_call_id=parent_call_id,
            server_id=server_id,
            env=env,
            trace_id=trace_id,
            span_id=span_id,
        )

    def prepare(self, request: ModelInput) -> PreparedRequest:
        """Prepare canonical `/api/chat` bytes via I-1 and snapshot deep copies of inputs."""
        prepared = prepare_request(request, self._config)
        frozen_messages = tuple(copy.deepcopy(msg) for msg in request.messages)
        frozen_tools = tuple(copy.deepcopy(tool) for tool in request.tools)
        body_hash = sha256_bytes(prepared.body)
        self._prepared_inputs_by_id[id(prepared)] = (frozen_messages, frozen_tools)
        self._prepared_inputs_by_hash[body_hash] = (frozen_messages, frozen_tools)
        return prepared

    def _lookup_frozen_inputs(
        self,
        prepared: PreparedRequest,
        body_sha256: str,
    ) -> tuple[tuple[BaseMessage, ...], tuple[dict[str, Any], ...]]:
        found = self._prepared_inputs_by_id.get(id(prepared))
        if found is None:
            found = self._prepared_inputs_by_hash.get(body_sha256)
        if found is not None:
            msgs, tools = found
            return (
                tuple(copy.deepcopy(m) for m in msgs),
                tuple(copy.deepcopy(t) for t in tools),
            )
        raw_tools = prepared.payload.get("tools")
        fallback_tools: tuple[dict[str, Any], ...] = (
            tuple(copy.deepcopy(t) for t in raw_tools if isinstance(t, dict))
            if isinstance(raw_tools, list)
            else ()
        )
        return (), fallback_tools

    async def _attempt_prepared_unlocked(
        self,
        prepared: PreparedRequest,
        *,
        attempt_id: str | None = None,
    ) -> AttemptOutcome:
        if not isinstance(prepared, PreparedRequest):
            raise RequestPreparationError(
                f"Expected PreparedRequest, got {type(prepared).__name__}"
            )

        resolved_attempt_id = attempt_id if attempt_id is not None else f"att-{uuid4().hex}"
        body_sha256 = sha256_bytes(prepared.body)
        if not self._queue:
            attempt_index = self._consumed + self._exhausted_calls
            detail = (
                f"Scripted queue exhausted at attempt index {attempt_index} "
                f"(total_steps={self._total_steps}, consumed={self._consumed}, "
                f"body_sha256={body_sha256[:12]})"
            )
            violation = ScriptedViolation(
                kind="queue_exhausted",
                attempt_index=attempt_index,
                total_steps=self._total_steps,
                body_sha256=body_sha256,
                detail=detail,
            )
            self._violations.append(violation)
            self._exhausted_calls += 1
            raise ScriptedQueueExhaustedError(
                detail,
                attempt_index=attempt_index,
                total_steps=self._total_steps,
                request_body_sha256=body_sha256,
                prepared_model=prepared.model,
                violations=tuple(self._violations),
            )

        step = self._queue.popleft()
        attempt_index = self._consumed
        self._consumed += 1

        frozen_messages, frozen_tools = self._lookup_frozen_inputs(prepared, body_sha256)
        frozen_prepared = PreparedRequest(
            payload=copy.deepcopy(prepared.payload),
            body=prepared.body,
            model=prepared.model,
            seed=prepared.seed,
        )
        effective_ref = self._provenance.to_fixture_ref(step_fixture_ref=step.fixture_ref)

        try:
            if step.on_started is not None:
                step.on_started.set()
            if step.wait_event is not None:
                await step.wait_event.wait()
            if step.before_return is not None:
                await step.before_return(frozen_prepared, attempt_index)
        except asyncio.CancelledError:
            self._snapshots.append(
                ScriptedAttemptSnapshot(
                    index=attempt_index,
                    messages=frozen_messages,
                    tools=frozen_tools,
                    prepared=frozen_prepared,
                    body_sha256=body_sha256,
                    outcome="cancelled",
                    fixture_ref=effective_ref,
                    label=step.label,
                )
            )
            raise

        snapshot_outcome = _clone_outcome(
            step.outcome,
            attempt_id=resolved_attempt_id,
            force_scripted_ttft=True,
        )
        caller_outcome = _clone_outcome(
            step.outcome,
            attempt_id=resolved_attempt_id,
            force_scripted_ttft=True,
        )
        self._snapshots.append(
            ScriptedAttemptSnapshot(
                index=attempt_index,
                messages=frozen_messages,
                tools=frozen_tools,
                prepared=frozen_prepared,
                body_sha256=body_sha256,
                outcome=snapshot_outcome,
                fixture_ref=effective_ref,
                label=step.label,
            )
        )
        return caller_outcome

    async def attempt_prepared(
        self,
        prepared: PreparedRequest,
        *,
        attempt_id: str | None = None,
    ) -> AttemptOutcome:
        """Consume one scripted step for `prepared` under `batch=1` slot lock (0 HTTP calls)."""
        if not isinstance(prepared, PreparedRequest):
            raise RequestPreparationError(
                f"Expected PreparedRequest, got {type(prepared).__name__}"
            )
        async with self._slot:
            return await self._attempt_prepared_unlocked(prepared, attempt_id=attempt_id)

    async def attempt(
        self,
        request: ModelInput,
        *,
        attempt_id: str | None = None,
    ) -> AttemptOutcome:
        """Prepare `request` locally and consume one scripted step (0 HTTP calls)."""
        prepared = self.prepare(request)
        return await self.attempt_prepared(prepared, attempt_id=attempt_id)

    def assert_complete(self) -> None:
        """Fail if any extra exhausted attempt occurred (even if caught) OR if queue items remain."""
        if self._violations:
            first = self._violations[0]
            raise ScriptedQueueExhaustedError(
                f"Scripted scenario recorded {len(self._violations)} queue-exhaustion violation(s): "
                f"{first.detail}",
                attempt_index=first.attempt_index,
                total_steps=first.total_steps,
                request_body_sha256=first.body_sha256,
                violations=tuple(self._violations),
            )
        if self._queue:
            remaining = len(self._queue)
            raise ScriptedQueueLeftoverError(
                f"Scripted scenario finished with {remaining} unconsumed step(s) remaining "
                f"(consumed={self._consumed}, total_steps={self._total_steps})",
                remaining_count=remaining,
                consumed_count=self._consumed,
                total_steps=self._total_steps,
            )

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if exc_type is None:
            self.assert_complete()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        if exc_type is None:
            self.assert_complete()


# ---------------------------------------------------------------------------
# Context Binding & Contract-Faithful Scripted Outcome Builders
# ---------------------------------------------------------------------------


def bind_scripted_context(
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
    """Create a `TurnContext` bound to `provenance` with `is_fixture=True` and canonical `fixture_ref`."""
    return TurnContext.for_scripted(
        session_id=session_id,
        role=role,
        turn_id=turn_id,
        provenance=provenance,
        model_call_id=model_call_id,
        prompt_hash=prompt_hash,
        expected_tool=expected_tool,
        scope_kind=scope_kind,
        run_id=run_id,
        parent_call_id=parent_call_id,
        server_id=server_id,
        env=env,
        trace_id=trace_id,
        span_id=span_id,
    )


def make_scripted_raw_reply(
    *,
    content: str = "",
    tool_calls: Sequence[Any] | None = None,
    thinking: str | None = None,
    elapsed_ns: int = 1_000,
    done_reason: str | None = "stop",
    local_id_factory: Callable[[], str] | None = None,
) -> Reply:
    """Build a contract-faithful scripted `Reply` via `decode_ollama_reply` without engine metrics.

    Supports plain text replies, extra visible text alongside calls, multiple calls,
    malformed arguments, wrong JSON types (preserved verbatim in `ollama_tool_calls`),
    and optional `reasoning_content` thinking.
    """
    if type(elapsed_ns) is not int or elapsed_ns < 0:
        raise ValueError("elapsed_ns must be a non-negative int")
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    if thinking is not None:
        msg["thinking"] = thinking
    if tool_calls is not None:
        msg["tool_calls"] = copy.deepcopy(list(tool_calls))
    envelope: dict[str, Any] = {"done": True, "message": msg}
    if done_reason is not None:
        envelope["done_reason"] = done_reason
    ai_message = decode_ollama_reply(envelope, local_id_factory=local_id_factory)
    raw_tc_json = serialize_raw_ollama_tool_calls_json(
        ai_message.additional_kwargs.get(RAW_TOOL_CALLS_KEY)
    )
    return Reply(
        message=ai_message,
        elapsed_ns=elapsed_ns,
        raw_ollama_tool_calls_json=raw_tc_json,
    )


def make_scripted_tool_reply(
    name: str,
    arguments: Mapping[str, Any],
    *,
    call_id: str | None = None,
    thinking: str | None = None,
    content: str = "",
    elapsed_ns: int = 1_000,
    local_id_factory: Callable[[], str] | None = None,
) -> Reply:
    """Build a contract-faithful single native tool-call scripted `Reply`."""
    if not isinstance(name, str) or not name:
        raise ValueError("Tool name must be a non-empty string")
    if not isinstance(arguments, Mapping):
        raise TypeError("Tool arguments must be a mapping")
    call_obj: dict[str, Any] = {
        "function": {
            "name": name,
            "arguments": copy.deepcopy(dict(arguments)),
        }
    }
    if call_id is not None:
        if not isinstance(call_id, str) or not call_id:
            raise ValueError("call_id must be a non-empty string or None")
        call_obj["id"] = call_id
    return make_scripted_raw_reply(
        content=content,
        tool_calls=[call_obj],
        thinking=thinking,
        elapsed_ns=elapsed_ns,
        local_id_factory=local_id_factory,
    )


def make_scripted_failure(
    kind: FailureKind,
    detail: str,
    *,
    elapsed_ns: int = 1_000,
    status: int | None = None,
) -> Failure:
    """Build a scripted transport/timeout/HTTP/protocol `Failure`."""
    if kind not in ("network", "timeout", "http", "protocol"):
        raise ValueError(f"Unsupported Failure kind {kind!r}")
    if not isinstance(detail, str) or not detail.strip():
        raise ValueError("Failure detail must be a non-empty string")
    if type(elapsed_ns) is not int or elapsed_ns < 0:
        raise ValueError("elapsed_ns must be a non-negative int")
    return Failure(kind=kind, detail=detail, elapsed_ns=elapsed_ns, status=status)


__all__ = [
    "DEFAULT_SCRIPTED_FIXTURE_REF",
    "DEFAULT_SCRIPTED_LEAF_VERSION",
    "ScriptedAttemptClient",
    "ScriptedAttemptOutcome",
    "ScriptedAttemptSnapshot",
    "ScriptedFixtureCheckResult",
    "ScriptedFixtureMissingError",
    "ScriptedProvenance",
    "ScriptedQueueExhaustedError",
    "ScriptedQueueLeftoverError",
    "ScriptedScenarioError",
    "ScriptedScenarioSpec",
    "ScriptedStep",
    "ScriptedStepInput",
    "ScriptedViolation",
    "bind_scripted_context",
    "check_eval_variant_ready",
    "check_scripted_fixtures",
    "make_scripted_failure",
    "make_scripted_raw_reply",
    "make_scripted_tool_reply",
    "require_scripted_fixture",
]

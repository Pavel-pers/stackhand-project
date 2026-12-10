"""Shared strict fixture helpers for Phase A-03 tests (A06, A09, A13).

Uses real Group I (`prepare_request`, `ContextBudgetGate`, `TurnRunner`, `SessionCallBudget`)
and real Group U (`create_sqlite_engine`, `create_schema`, `ServerRepository`, `JournalStore`,
`LangGraphSessionRunner`, `SessionManager`, `create_app`), with a strict finite-queue
`ScriptedAttemptClient` (`is_fixture=True`) that verifies inputs and fails on both unexpected
extra model calls and unconsumed queue items.
"""

from __future__ import annotations

import asyncio
import json
from collections import deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import JournalStore, ModelDispatchValidationRow
from stackhand.app.servers import ServerRepository
from stackhand.inference import (
    QWEN38_27B_PROFILE,
    RAW_TOOL_CALLS_KEY,
    REASONING_CONTENT_KEY,
    AttemptOutcome,
    ContextBudgetGate,
    Failure,
    FailureKind,
    ModelConfig,
    ModelInput,
    PreparedRequest,
    Reply,
    prepare_request,
    sha256_bytes,
)

TEST_SSH_KEY = (
    "-----BEGIN OPENSSH PRIVATE KEY-----\n"
    "AAAAB3NzaC1yc2EAAAADAQABAAABgQC-test-fixture-only-key-material\n"
    "-----END OPENSSH PRIVATE KEY-----"
)


@lru_cache(maxsize=1)
def get_real_qwen38_gate() -> ContextBudgetGate:
    """Load the real SHA-256-verified Qwen3.8-27B GGUF `ContextBudgetGate` once per process."""
    return ContextBudgetGate(QWEN38_27B_PROFILE)


def default_test_model_config(*, seed: int = 42) -> ModelConfig:
    """Return pinned Qwen3.8-27B `ModelConfig` (num_ctx=65536, num_predict=8192, think='low')."""
    return QWEN38_27B_PROFILE.to_model_config(seed=seed)


def step_utc_clock(
    start: datetime = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC),
    step_seconds: int = 1,
) -> Callable[[], datetime]:
    """Deterministic monotonically increasing UTC clock for reproducible journal timestamps."""
    current = [start]

    def _now() -> datetime:
        val = current[0]
        current[0] = val + timedelta(seconds=step_seconds)
        return val

    return _now


def tool_reply(
    name: str,
    args: Mapping[str, Any],
    *,
    call_id: str,
    thinking: str | None = None,
    content: str = "",
    raw_args: Any = None,
    elapsed_ns: int = 12_000_000,
    prompt_eval_count: int = 512,
    eval_count: int = 48,
) -> Reply:
    """Build a realistic decoded Ollama `Reply` containing a single native tool call."""
    raw_arguments = deepcopy(dict(args)) if raw_args is None else deepcopy(raw_args)
    raw_call: dict[str, Any] = {
        "id": call_id,
        "type": "function",
        "function": {
            "name": name,
            "arguments": raw_arguments,
        },
    }
    additional_kwargs: dict[str, Any] = {RAW_TOOL_CALLS_KEY: [raw_call]}
    if thinking is not None:
        additional_kwargs[REASONING_CONTENT_KEY] = thinking

    tool_calls: list[dict[str, Any]] = []
    invalid_tool_calls: list[dict[str, Any]] = []
    if isinstance(raw_arguments, Mapping):
        tool_calls.append(
            {
                "id": call_id,
                "name": name,
                "args": deepcopy(dict(raw_arguments)),
                "type": "tool_call",
            }
        )
    else:
        invalid_tool_calls.append(
            {
                "id": call_id,
                "name": name,
                "args": json.dumps(raw_arguments, ensure_ascii=False),
                "error": "arguments must be a JSON object",
                "type": "invalid_tool_call",
            }
        )

    msg = AIMessage(
        content=content,
        tool_calls=tool_calls,
        invalid_tool_calls=invalid_tool_calls,
        additional_kwargs=additional_kwargs,
        response_metadata={
            "done_reason": "stop",
            "prompt_eval_count": prompt_eval_count,
            "eval_count": eval_count,
            "total_duration": 15_000_000,
            "load_duration": 1_000_000,
            "prompt_eval_duration": 8_000_000,
            "eval_duration": 6_000_000,
        },
    )
    return Reply(message=msg, elapsed_ns=elapsed_ns)


def text_reply(
    text: str,
    *,
    thinking: str | None = None,
    elapsed_ns: int = 9_000_000,
) -> Reply:
    """Build a decoded `Reply` containing plain text with zero native tool calls."""
    additional_kwargs: dict[str, Any] = {RAW_TOOL_CALLS_KEY: []}
    if thinking is not None:
        additional_kwargs[REASONING_CONTENT_KEY] = thinking
    msg = AIMessage(
        content=text,
        tool_calls=[],
        invalid_tool_calls=[],
        additional_kwargs=additional_kwargs,
        response_metadata={
            "done_reason": "stop",
            "prompt_eval_count": 400,
            "eval_count": 20,
        },
    )
    return Reply(message=msg, elapsed_ns=elapsed_ns)


def failure_outcome(
    kind: FailureKind,
    *,
    detail: str | None = None,
    status: int | None = None,
    elapsed_ns: int = 5_000_000,
) -> Failure:
    """Build a typed `Failure` for transport/timeout/HTTP/protocol tests."""
    default_details: dict[FailureKind, str] = {
        "network": "Simulated TCP connection reset",
        "timeout": "Attempt timed out after 120s",
        "http": "Ollama returned HTTP 500",
        "protocol": "Malformed JSON envelope from Ollama",
    }
    return Failure(
        kind=kind,
        detail=detail or default_details[kind],
        elapsed_ns=elapsed_ns,
        status=status if status is not None else (500 if kind == "http" else None),
    )


@dataclass
class ScriptedAttemptStep:
    """One scripted physical attempt response/failure with optional input check and async barriers."""

    outcome: AttemptOutcome
    on_enter: asyncio.Event | None = None
    wait_gate: asyncio.Event | None = None
    expect_input: Callable[[ModelInput], None] | None = None
    expect_prepared: Callable[[PreparedRequest], None] | None = None


@dataclass(frozen=True)
class RecordedAttempt:
    """Captured physical attempt record verifying inputs, wire bytes, and SHA-256."""

    index: int
    model_input: ModelInput
    prepared: PreparedRequest
    body_sha256: str


class ScriptedAttemptClient:
    """Strict finite-queue `AttemptClient` (`is_fixture=True`) using real I-1 `prepare_request`.

    Guarantees:
    - Every physical POST consumes exactly one step from the finite queue.
    - Extra calls past the end of the queue raise `AssertionError` immediately.
    - `assert_exhausted()` / `with client.strict_queue():` fails if any queued step remains unused.
    - Records every `ModelInput` and exact UTF-8 wire bytes/SHA-256 for assertion.
    """

    is_fixture: bool = True
    fixture_ref: str = "a03-scripted-attempt-queue"

    def __init__(
        self,
        steps: Sequence[AttemptOutcome | ScriptedAttemptStep],
        *,
        config: ModelConfig | None = None,
    ) -> None:
        self._config = config or default_test_model_config()
        self._queue: deque[ScriptedAttemptStep] = deque(
            step if isinstance(step, ScriptedAttemptStep) else ScriptedAttemptStep(outcome=step)
            for step in steps
        )
        self.prepared_inputs: list[ModelInput] = []
        self.recorded_attempts: list[RecordedAttempt] = []
        self._last_prepared_by_body: dict[bytes, ModelInput] = {}

    @property
    def remaining(self) -> int:
        return len(self._queue)

    def prepare(self, request: ModelInput) -> PreparedRequest:
        prepared = prepare_request(request, self._config)
        self.prepared_inputs.append(request)
        self._last_prepared_by_body[prepared.body] = request
        return prepared

    async def attempt(self, request: ModelInput) -> AttemptOutcome:
        prepared = self.prepare(request)
        return await self.attempt_prepared(prepared)

    async def attempt_prepared(self, prepared: PreparedRequest) -> AttemptOutcome:
        if not self._queue:
            raise AssertionError(
                f"Unexpected extra physical model attempt #{len(self.recorded_attempts) + 1}: "
                "scripted queue is already exhausted!"
            )
        step = self._queue.popleft()
        matched_input = self._last_prepared_by_body.get(prepared.body)
        if matched_input is None:
            matched_input = self.prepared_inputs[-1] if self.prepared_inputs else ModelInput(messages=())

        record = RecordedAttempt(
            index=len(self.recorded_attempts) + 1,
            model_input=matched_input,
            prepared=prepared,
            body_sha256=sha256_bytes(prepared.body),
        )
        self.recorded_attempts.append(record)

        if step.expect_input is not None:
            step.expect_input(matched_input)
        if step.expect_prepared is not None:
            step.expect_prepared(prepared)

        if step.on_enter is not None:
            step.on_enter.set()
        if step.wait_gate is not None:
            await step.wait_gate.wait()

        return step.outcome

    def assert_exhausted(self) -> None:
        if self._queue:
            raise AssertionError(
                f"ScriptedAttemptClient queue was NOT fully consumed: "
                f"{len(self._queue)} unused scripted step(s) remain!"
            )

    @contextmanager
    def strict_queue(self) -> Iterator[ScriptedAttemptClient]:
        yield self
        self.assert_exhausted()


def make_sqlite_env(
    tmp_path: Path,
    name: str = "a03.sqlite",
    *,
    env: str = "client",
) -> tuple[Engine, ServerRepository, JournalStore]:
    """Create a real SQLite DB with full Group U schema, `ServerRepository`, and `JournalStore`."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / name}")
    create_schema(engine)
    return engine, ServerRepository(engine), JournalStore(engine, env=env)


def seed_committed_server(
    repo: ServerRepository,
    *,
    operation_id: str,
    session_id: str,
    server_id: str,
    server_name: str,
    ip: str,
    user: str = "stackhand",
    short_desc: str = "Сервер приложения",
    full_desc: str = "Полное описание Linux-сервера.",
    tags: Sequence[str] = ("host",),
    tags_short_desc: Mapping[str, str] | None = None,
    tags_full_desc: Mapping[str, str] | None = None,
) -> str:
    """Commit a valid server record through U01's canonical install-intent -> ready commit path."""
    resolved_tags = list(tags)
    short_map = (
        dict(tags_short_desc)
        if tags_short_desc is not None
        else {t: f"Кратко по тегу {t}" for t in resolved_tags}
    )
    full_map = (
        dict(tags_full_desc)
        if tags_full_desc is not None
        else {t: f"Подробно по тегу {t}" for t in resolved_tags}
    )
    intent = repo.create_install_intent(
        operation_id=operation_id,
        session_id=session_id,
        card_revision=1,
        manifest_version="v0.4-min",
        conn_ip=ip,
        conn_user=user,
        ssh_key=TEST_SSH_KEY,
        server_name=server_name,
        short_desc=short_desc,
        full_desc=full_desc,
        tags=resolved_tags,
        tags_short_desc=short_map,
        tags_full_desc=full_map,
        inspected_on=date(2026, 10, 20),
        server_id=server_id,
    )
    committed = repo.commit_server_from_intent(
        intent.operation_id,
        intent.server_id,
        ready_verified=True,
    )
    return committed.server_id


def read_dispatch_validations(
    engine: Engine,
    session_id: str,
) -> list[ModelDispatchValidationRow]:
    """Read all persisted `ModelDispatchValidationRow` records for `session_id`."""
    with Session(engine, expire_on_commit=False) as session:
        stmt = (
            select(ModelDispatchValidationRow)
            .where(
                ModelDispatchValidationRow.scope_kind == "session",
                ModelDispatchValidationRow.scope_id == session_id,
            )
            .order_by(ModelDispatchValidationRow.ts.asc())
        )
        return list(session.scalars(stmt).all())

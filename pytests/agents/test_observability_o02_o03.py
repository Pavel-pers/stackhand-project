"""Group A observability tests for O-02, O-03, and 04.6 replay sentinel (frozen contract OD-002).

Covers all Group A business invariants against real merged components:
- `stackhand.observability.contracts` (`TelemetryParentContext`, `normalize_role_name`,
  `ReplaySentinelCredentials`, `make_local_trace_id`, `is_replay_sentinel_credentials`).
- `stackhand.handles.telemetry` (`collect_ssh_attempts`, `SshConnectAttempt`, `HandleTelemetryMeta`,
  `HandleExecutor.execute_with_telemetry`, live `HostReader` / `SystemToolkitInstaller` sentinel guard).
- Real AsyncSSH `FixtureHost`, real `TurnRunner` + `ContextBudgetGate` + `ScriptedAttemptClient`,
  real SQLite `JournalStore` + `ServerRepository`, plus a strict duck-typed OD-002 `JournalStore`
  spy matching Senior U's exact frozen signatures.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import asyncssh
import pytest
from langgraph.types import Command
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import SecretStr

from pytests.agents.helpers_a03 import (
    TEST_SSH_KEY,
    get_real_qwen38_gate,
    make_sqlite_env,
    read_dispatch_validations,
    step_utc_clock,
    tool_reply,
)
from pytests.agents.helpers_a04 import (
    configure_host_now_resources,
    make_fixed_host_context,
    make_fixture_connection_factory,
    make_i06_client,
    run_work_prompt,
    seed_server_for_fixture_host,
)
from pytests.agents.helpers_a05 import (
    admit_and_start_add_session,
    allow_install_profiles,
    configure_inspection_host,
    make_a05_client,
    make_add_connection_factory,
    send_add_remark,
)
from pytests.agents.helpers_a06 import (
    PlainNonReconcilableInstaller,
    ScriptedReconcilableInstaller,
    build_host_only_manifest,
    build_portal_web_manifest,
    ready_records_for,
)
from pytests.handles._ssh_fixture import FixtureHost
from stackhand.agents import (
    ActionExecutionRequest,
    AddConsentPayload,
    AddGraphDeps,
    AddGraphState,
    ConsentHandoffResult,
    FixtureHandleOverride,
    InMemoryAgentRunSink,
    InMemoryDispatchEventSink,
    InMemoryRoleTurnEventSink,
    InspectorArtifact,
    InspectorFormProjection,
    InspectorHandleDispatcher,
    JournalStoreAgentRunSink,
    JournalStoreDispatchSink,
    JournalStoreRoleTurnEventSink,
    LocalAgentRunState,
    LocalHandleDispatcher,
    ReplaySentinelCredentials,
    ReplaySequenceFactory,
    SessionBudgetRegistry,
    TelemetryParentContext,
    TurnMetadata,
    VerifiedInstallHandoff,
    WorkGraphDeps,
    WorkGraphState,
    add_state_from_dict,
    add_state_to_dict,
    adispatch_turn,
    begin_role_turn,
    build_add_graph,
    build_safe_tool_input,
    build_safe_tool_output,
    build_tools,
    build_work_graph,
    classify_tool_name,
    compile_add_graph,
    compile_work_graph,
    compose_turn_event_sinks,
    compose_turn_observers,
    consent_payload_from_dict,
    create_initial_add_state,
    execute_role_turn,
    is_replay_sentinel_credentials,
    load_orchestrator_prompt,
    make_journal_turn_observer,
    normalize_role_name,
    project_orchestrator_servers,
    verified_install_from_dict,
    verified_install_to_dict,
)
from stackhand.agents.observability import REPLAY_SENTINEL_DB_KEY
from stackhand.app.graph_adapter import InstallReceipt, LangGraphSessionRunner
from stackhand.app.install import (
    RightsRecheckResult,
    UnsettledCommitTransactionError,
)
from stackhand.app.journal import JournalPosition, JournalStore
from stackhand.app.servers import (
    InstallIntent,
    ServerNotFoundError,
    StorageUnavailableError,
    TransportCredentials,
)
from stackhand.app.sessions import (
    CreateSessionRequest,
    PromptInput,
    SessionInputRequest,
    SessionManager,
)
from stackhand.app.telemetry import TelemetryRecorder
from stackhand.handles import (
    Connection,
    HandleError,
    HandleExecutor,
    HostReader,
    HostRuntimeContext,
    Observation,
    SystemToolkitInstaller,
    TransportFailure,
    available,
)
from stackhand.handles.telemetry import SshConnectAttempt, emit_ssh_attempt
from stackhand.inference import (
    InMemoryTurnObserver,
    TurnRunner,
    make_scripted_tool_reply,
)
from stackhand.observability.contracts import make_local_trace_id

# ---------------------------------------------------------------------------
# Strict OD-002 U-Contract Spy Matching Exact Frozen Senior U Signatures
# ---------------------------------------------------------------------------


class Od002JournalStoreSpy:
    """Duck-typed JournalStore implementing exact frozen Senior U OD-002 signatures.

    Verifies that Group A passes exact parameter names (without unexpected kwargs)
    both before and after Group U merges into `main`.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._seq = 0

    def _next_pos(self, scope_kind: str, scope_id: str) -> JournalPosition:
        self._seq += 1
        return JournalPosition(
            event_id=f"evt-spy-{self._seq}",
            scope_kind=scope_kind,  # type: ignore[arg-type]
            scope_id=scope_id,
            seq=self._seq,
        )

    def record_turn_started(
        self,
        scope_kind: str,
        scope_id: str,
        *,
        role: str,
        turn_id: str,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        node_name: str | None = None,
        started_mono_ns: int | None = None,
        process_instance_id: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        clock_source: str | None = None,
        parent_context: TelemetryParentContext | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        pos = self._next_pos(scope_kind, scope_id)
        self.calls.append(
            (
                "record_turn_started",
                {
                    "scope_kind": scope_kind,
                    "scope_id": scope_id,
                    "role": role,
                    "turn_id": turn_id,
                    "run_id": run_id,
                    "parent_call_id": parent_call_id,
                    "server_id": server_id,
                    "node_name": node_name,
                    "started_mono_ns": started_mono_ns,
                    "process_instance_id": process_instance_id,
                    "event_id": event_id,
                    "ts": ts,
                    "clock_source": clock_source,
                    "parent_context": parent_context,
                    "sli_excluded": sli_excluded,
                },
            )
        )
        return pos

    def record_turn_finished(
        self,
        scope_kind: str,
        scope_id: str,
        *,
        role: str,
        turn_id: str,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        node_name: str | None = None,
        outcome: str,
        duration_ns: int | None = None,
        duration_reason: str | None = None,
        next_node: str | None = None,
        transition_reason: str | None = None,
        wait_id: str | None = None,
        close_reason: str | None = None,
        model_call_id: str | None = None,
        call_id: str | None = None,
        action_name: str | None = None,
        first_problem: Mapping[str, Any] | None = None,
        first_problem_path: str | None = None,
        error_code: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        clock_source: str | None = None,
        parent_context: TelemetryParentContext | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        pos = self._next_pos(scope_kind, scope_id)
        self.calls.append(
            (
                "record_turn_finished",
                {
                    "scope_kind": scope_kind,
                    "scope_id": scope_id,
                    "role": role,
                    "turn_id": turn_id,
                    "run_id": run_id,
                    "parent_call_id": parent_call_id,
                    "server_id": server_id,
                    "node_name": node_name,
                    "outcome": outcome,
                    "duration_ns": duration_ns,
                    "duration_reason": duration_reason,
                    "next_node": next_node,
                    "transition_reason": transition_reason,
                    "wait_id": wait_id,
                    "close_reason": close_reason,
                    "model_call_id": model_call_id,
                    "call_id": call_id,
                    "action_name": action_name,
                    "first_problem": first_problem,
                    "first_problem_path": first_problem_path,
                    "error_code": error_code,
                    "event_id": event_id,
                    "ts": ts,
                    "clock_source": clock_source,
                    "parent_context": parent_context,
                    "sli_excluded": sli_excluded,
                },
            )
        )
        return pos

    def record_state_read(
        self,
        scope_kind: str,
        scope_id: str,
        *,
        scope: str,
        role: str,
        turn_id: str,
        run_id: str | None = None,
        field_name: str,
        source: str,
        source_version: str | None = None,
        safe_summary: Mapping[str, Any] | None = None,
        snapshot_event_id: str | None = None,
        snapshot_sha256: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        clock_source: str | None = None,
        parent_context: TelemetryParentContext | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        pos = self._next_pos(scope_kind, scope_id)
        self.calls.append(
            (
                "record_state_read",
                {
                    "scope_kind": scope_kind,
                    "scope_id": scope_id,
                    "scope": scope,
                    "role": role,
                    "turn_id": turn_id,
                    "run_id": run_id,
                    "field_name": field_name,
                    "source": source,
                    "source_version": source_version,
                    "safe_summary": safe_summary,
                    "snapshot_event_id": snapshot_event_id,
                    "snapshot_sha256": snapshot_sha256,
                    "parent_context": parent_context,
                },
            )
        )
        return pos

    def record_state_write(
        self,
        scope_kind: str,
        scope_id: str,
        *,
        scope: str,
        role: str,
        turn_id: str | None,
        run_id: str | None = None,
        call_id: str | None = None,
        phase: str,
        field_name: str,
        version: str | None = None,
        before_safe: Mapping[str, Any] | None = None,
        after_safe: Mapping[str, Any] | None = None,
        snapshot_event_id: str | None = None,
        next_node: str | None = None,
        transition_reason: str | None = None,
        wait_id: str | None = None,
        close_reason: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        clock_source: str | None = None,
        parent_context: TelemetryParentContext | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        pos = self._next_pos(scope_kind, scope_id)
        self.calls.append(
            (
                "record_state_write",
                {
                    "scope_kind": scope_kind,
                    "scope_id": scope_id,
                    "scope": scope,
                    "role": role,
                    "turn_id": turn_id,
                    "run_id": run_id,
                    "call_id": call_id,
                    "phase": phase,
                    "field_name": field_name,
                    "version": version,
                    "before_safe": before_safe,
                    "after_safe": after_safe,
                    "next_node": next_node,
                    "transition_reason": transition_reason,
                    "wait_id": wait_id,
                    "close_reason": close_reason,
                    "parent_context": parent_context,
                },
            )
        )
        return pos

    def record_ssh_attempt(
        self,
        scope_kind: str,
        scope_id: str,
        *,
        attempt_no: int,
        outcome: str,
        duration_ns: int | None = None,
        terminates_retry: bool = False,
        error_code: str | None = None,
        run_id: str | None = None,
        call_id: str | None = None,
        turn_id: str | None = None,
        event_id: str | None = None,
        ts: datetime | str | None = None,
        clock_source: str | None = None,
        parent_context: TelemetryParentContext | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        pos = self._next_pos(scope_kind, scope_id)
        self.calls.append(
            (
                "record_ssh_attempt",
                {
                    "scope_kind": scope_kind,
                    "scope_id": scope_id,
                    "attempt_no": attempt_no,
                    "outcome": outcome,
                    "duration_ns": duration_ns,
                    "terminates_retry": terminates_retry,
                    "error_code": error_code,
                    "run_id": run_id,
                    "call_id": call_id,
                    "turn_id": turn_id,
                    "parent_context": parent_context,
                },
            )
        )
        return pos

    def close_interrupted_tool_span(
        self,
        scope_kind: str,
        scope_id: str,
        *,
        run_id: str | None = None,
        call_id: str,
        close_reason: str,
        closed_event_id: str | None = None,
    ) -> bool:
        self.calls.append(
            (
                "close_interrupted_tool_span",
                {
                    "scope_kind": scope_kind,
                    "scope_id": scope_id,
                    "run_id": run_id,
                    "call_id": call_id,
                    "close_reason": close_reason,
                    "closed_event_id": closed_event_id,
                },
            )
        )
        return True

    def record_tool_started(
        self,
        session_id: str,
        *,
        call_id: str,
        name: str,
        args: Mapping[str, Any],
        role: str,
        turn_id: str | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        model_call_id: str | None = None,
        server_id: str | None = None,
        trace_id: str | None = None,
        span_id: str | None = None,
        ts: datetime | str | None = None,
        tool_class: str | None = None,
        safe_input: Mapping[str, Any] | None = None,
        parent_context: TelemetryParentContext | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        pos = self._next_pos("session", session_id)
        self.calls.append(
            (
                "record_tool_started",
                {
                    "session_id": session_id,
                    "call_id": call_id,
                    "name": name,
                    "role": role,
                    "trace_id": trace_id,
                    "span_id": span_id,
                    "tool_class": tool_class,
                    "safe_input": safe_input,
                    "parent_context": parent_context,
                },
            )
        )
        return pos

    def record_tool_finished(
        self,
        session_id: str,
        *,
        call_id: str,
        name: str,
        args: Mapping[str, Any],
        outcome: str,
        result: Mapping[str, Any] | None = None,
        error: Mapping[str, Any] | None = None,
        role: str,
        turn_id: str | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        model_call_id: str | None = None,
        server_id: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        trace_id: str | None = None,
        span_id: str | None = None,
        ts: datetime | str | None = None,
        tool_class: str | None = None,
        duration_ns: int | None = None,
        duration_reason: str | None = None,
        wire_str: str | None = None,
        telemetry_meta: Mapping[str, Any] | None = None,
        safe_output: Mapping[str, Any] | None = None,
        parent_context: TelemetryParentContext | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        pos = self._next_pos("session", session_id)
        self.calls.append(
            (
                "record_tool_finished",
                {
                    "session_id": session_id,
                    "call_id": call_id,
                    "name": name,
                    "outcome": outcome,
                    "role": role,
                    "is_fixture": is_fixture,
                    "fixture_ref": fixture_ref,
                    "trace_id": trace_id,
                    "span_id": span_id,
                    "tool_class": tool_class,
                    "duration_ns": duration_ns,
                    "wire_str": wire_str,
                    "telemetry_meta": telemetry_meta,
                    "safe_output": safe_output,
                    "parent_context": parent_context,
                },
            )
        )
        return pos

    def record_dispatch_validation(self, **kwargs: Any) -> JournalPosition:
        pos = self._next_pos(kwargs.get("scope_kind", "session"), kwargs.get("scope_id", ""))
        self.calls.append(("record_dispatch_validation", dict(kwargs)))
        return pos

    def record_agent_started(
        self,
        session_id: str,
        *,
        run_id: str,
        parent_call_id: str,
        server_id: str,
        task: str,
        role: str = "local",
        turn_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        parent_context: TelemetryParentContext | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        pos = self._next_pos("session", session_id)
        self.calls.append(
            (
                "record_agent_started",
                {
                    "session_id": session_id,
                    "run_id": run_id,
                    "parent_call_id": parent_call_id,
                    "server_id": server_id,
                    "role": role,
                    "parent_context": parent_context,
                },
            )
        )
        return pos

    def record_agent_finished(
        self,
        session_id: str,
        *,
        run_id: str,
        parent_call_id: str,
        result: Mapping[str, Any],
        server_id: str | None = None,
        role: str = "local",
        turn_id: str | None = None,
        ts: datetime | str | None = None,
        env: str | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
        outcome: str | None = None,
        escalation_kind: str | None = None,
        close_reason: str | None = None,
        closed_event_id: str | None = None,
        duration_ns: int | None = None,
        duration_reason: str | None = None,
        parent_context: TelemetryParentContext | None = None,
        clock_source: str | None = None,
        sli_excluded: bool | None = None,
    ) -> JournalPosition:
        pos = self._next_pos("session", session_id)
        self.calls.append(
            (
                "record_agent_finished",
                {
                    "session_id": session_id,
                    "run_id": run_id,
                    "parent_call_id": parent_call_id,
                    "result": result,
                    "outcome": outcome,
                    "escalation_kind": escalation_kind,
                    "close_reason": close_reason,
                    "closed_event_id": closed_event_id,
                    "duration_ns": duration_ns,
                    "parent_context": parent_context,
                },
            )
        )
        return pos


class _StubRightsRechecker:
    def __init__(self, *, ok: bool = True, code: str | None = None, detail: str = "") -> None:
        self.ok = ok
        self.code = code
        self.detail = detail
        self.calls: list[tuple[Any, tuple[str, ...]]] = []

    async def recheck(
        self,
        credentials: TransportCredentials,
        supported_tags: Sequence[str],
    ) -> RightsRecheckResult:
        self.calls.append((credentials, tuple(supported_tags)))
        return RightsRecheckResult(ok=self.ok, code=self.code, detail=self.detail)


def _make_credentials(*, ip: str = "192.0.2.91", user: str = "stackhand") -> TransportCredentials:
    return TransportCredentials(ip=ip, user=user, _ssh_key=SecretStr(TEST_SSH_KEY))


def _valid_submit_args(*, tags: tuple[str, ...] = ("host",)) -> dict[str, Any]:
    return {
        "full-desc": "Ubuntu 24.04 Linux server inspected via read-only handles.",
        "tags": list(tags),
        "tags-full-desc": {t: f"Detailed findings for {t}." for t in tags},
    }


def _valid_card_args(
    *,
    server_name: str = "prod-web-1",
    tags: tuple[str, ...] = ("host",),
) -> dict[str, Any]:
    return {
        "server-name": server_name,
        "short-desc": "Боевой Linux сервер",
        "tags-short-desc": {t: f"Краткое описание {t}" for t in tags},
    }


def _make_otel_parent_ctx() -> TelemetryParentContext:
    return TelemetryParentContext(
        request_id="req-obs-test-001",
        trace_id="0123456789abcdef0123456789abcdef",
        trace_mode="otel_eval",
        root_span_id="1111222233334444",
        parent_span_id="5555666677778888",
    )


def _make_local_parent_ctx() -> TelemetryParentContext:
    return TelemetryParentContext(
        request_id="req-local-test-001",
        trace_id=make_local_trace_id(),
        trace_mode="local_client",
    )


def _make_work_state() -> WorkGraphState:
    return WorkGraphState.start(
        thread_id="sess-obs-work",
        prompt="Проверь нагрузку на web-1",
        received_at=datetime(2026, 12, 18, 10, 0, 0, tzinfo=UTC),
        servers=project_orchestrator_servers(
            [
                {
                    "server-id": "srv-1",
                    "server-name": "web-1",
                    "ip": "192.0.2.10",
                    "user": "stackhand",
                    "short-desc": "Основной веб-сервер",
                    "tags": ["host", "web"],
                    "tags-short-desc": {"host": "Ubuntu 24", "web": "Nginx"},
                }
            ]
        ),
    )


def _make_admitted_add_state_ready_for_install(
    *,
    tags: tuple[str, ...] = ("host",),
    server_name: str = "prod-web-1",
    ip: str = "192.0.2.91",
    user: str = "stackhand",
) -> AddGraphState:
    form = InspectorFormProjection(conn_ip=ip, conn_user=user, description="Боевой веб-сервер")
    st = AddGraphState.from_admitted_form(
        thread_id="sess-obs-add",
        form=form,
        checklist="check host",
        others=(),
    )
    artifact = InspectorArtifact(
        full_desc="Ubuntu 24.04 server with Nginx",
        tags=tags,
        tags_full_desc={t: f"details for {t}" for t in tags},
        submit_call_id="c-submit-1",
    )
    st.handoff_to_curator(artifact, others=())
    st.set_current_card(
        {
            "server-name": server_name,
            "short-desc": "Боевой сервер",
            "tags-short-desc": {t: f"brief {t}" for t in tags},
        }
    )
    st.curator_quotas.shown_cards = 1
    st.curator_quotas.confirmation_remaining = 2
    return st


# ===========================================================================
# 1. O-02-T06: Assemble Context Failure, Wait Nodes = 0 Turns, Role Normalization
# ===========================================================================


@pytest.mark.asyncio
async def test_o02_t06_assemble_context_error_records_one_turn_and_zero_posts() -> None:
    """O-02-T06: exception in assemble_model_input emits 1 turn.started -> system.error -> turn.finished, 0 POSTs."""
    work_state = _make_work_state()
    client = make_i06_client([], fixture_ref="o02-t06-zero-posts")
    runner = TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0)
    budget_reg = SessionBudgetRegistry()
    admission = budget_reg.get_or_create(work_state.thread_id, "work")
    dispatch_sink = InMemoryDispatchEventSink()
    turn_sink = InMemoryRoleTurnEventSink()
    parent_ctx = _make_otel_parent_ctx()

    with patch(
        "stackhand.agents.runtime.assemble_model_input",
        side_effect=RuntimeError("corrupted projection snapshot"),
    ):
        result = await execute_role_turn(
            state=work_state,
            instruction=load_orchestrator_prompt(),
            turn_runner=runner,
            admission=admission,
            session_id=work_state.thread_id,
            turn_id="turn-assemble-fail",
            model_call_id="mc-assemble-fail",
            event_sink=dispatch_sink,
            turn_sink=turn_sink,
            parent_context=parent_ctx,
            node_name="orchestrator_turn",
            utc_now=step_utc_clock(),
        )

    assert result.decision.kind == "close"
    assert result.decision.close_reason == "internal_error"
    assert result.model_calls_used == 0
    assert result.outcome is None
    assert client.snapshots == ()  # 0 POSTs sent!
    client.assert_complete()

    started = [ev for ev in turn_sink.events if ev.kind == "turn.started"]
    finished = [ev for ev in turn_sink.events if ev.kind == "turn.finished"]
    assert len(started) == 1
    assert len(finished) == 1
    assert started[0].role == "orchestrator"
    assert started[0].turn_id == "turn-assemble-fail"
    assert started[0].payload["node_name"] == "orchestrator_turn"
    assert isinstance(started[0].payload["started_mono_ns"], int)
    assert started[0].payload["process_instance_id"]
    assert started[0].parent_context == parent_ctx

    assert finished[0].payload["outcome"] == "error"
    assert finished[0].payload["close_reason"] == "internal_error"
    assert finished[0].payload["error_code"] == "assemble_context_failed"
    assert isinstance(finished[0].payload["duration_ns"], int)
    assert finished[0].payload["duration_ns"] >= 0

    sys_errs = [ev for ev in dispatch_sink.events if ev.kind == "system.error"]
    assert len(sys_errs) == 1
    assert sys_errs[0].payload["step"] == "assemble_context"
    assert sys_errs[0].payload["context"]["input_tokens"] is None


@pytest.mark.asyncio
async def test_o02_wait_nodes_do_not_add_role_turns_and_local_role_normalizes() -> None:
    """Wait nodes (wait_question / wait_prompt) add 0 turns; local_agent normalizes strictly to 'local'."""
    assert normalize_role_name("local_agent") == "local"
    assert normalize_role_name("local") == "local"
    assert normalize_role_name("orchestrator") == "orchestrator"
    assert normalize_role_name("inspector") == "inspector"
    assert normalize_role_name("curator") == "curator"

    turn_sink = InMemoryRoleTurnEventSink()
    client = make_i06_client(
        [
            make_scripted_tool_reply("ask-user", {"question": "Какой интервал?"}, call_id="c-q1"),
            make_scripted_tool_reply("answer-user", {"text": "Готово."}, call_id="c-ans1"),
        ],
        fixture_ref="o02-wait-zero-turns",
    )
    runner = TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0)
    deps = WorkGraphDeps(
        turn_runner=runner,
        turn_sink=turn_sink,
        parent_context=_make_local_parent_ctx(),
        utc_now=step_utc_clock(),
        is_fixture=True,
        fixture_ref="o02-wait-zero-turns",
    )
    graph = compile_work_graph(deps)
    cfg = {"configurable": {"thread_id": "sess-wait-0turns"}}

    await graph.ainvoke(
        {
            "session_id": "sess-wait-0turns",
            "initial_prompt": "Проверь сервис",
            "servers": [],
        },
        config=cfg,
    )
    # After 1st turn -> entered wait_question: must have exactly 1 turn started & finished!
    assert len([e for e in turn_sink.events if e.kind == "turn.started"]) == 1
    assert len([e for e in turn_sink.events if e.kind == "turn.finished"]) == 1
    assert any(
        e.kind == "state.write" and e.payload["field_name"] == "wait" for e in turn_sink.events
    )

    await graph.ainvoke(Command(resume={"type": "reply", "text": "За последний час"}), config=cfg)
    # After resume -> 2nd turn -> answer-user -> entered wait_prompt: exactly 2 turns total!
    assert len([e for e in turn_sink.events if e.kind == "turn.started"]) == 2
    assert len([e for e in turn_sink.events if e.kind == "turn.finished"]) == 2

    await graph.ainvoke(Command(resume={"type": "stop"}), config=cfg)
    # Stopping from wait_prompt adds ZERO role turns!
    assert len([e for e in turn_sink.events if e.kind == "turn.started"]) == 2
    assert len([e for e in turn_sink.events if e.kind == "turn.finished"]) == 2
    client.assert_complete()


# ===========================================================================
# 2. 02.1 / O-02-T13: Standalone begin_role_turn, Parent Context Isolation & U Spy
# ===========================================================================


@pytest.mark.asyncio
async def test_02_1_o02_t13_begin_role_turn_standalone_parent_context_and_u_spy() -> None:
    """Direct begin_role_turn works outside graphs (eval/runner.py style) and never stuffs parent IDs into child span_id."""
    spy = Od002JournalStoreSpy()
    turn_sink = JournalStoreRoleTurnEventSink(spy)  # type: ignore[arg-type]
    dispatch_sink = JournalStoreDispatchSink(spy)  # type: ignore[arg-type]
    agent_sink = JournalStoreAgentRunSink(spy)  # type: ignore[arg-type]
    parent_ctx = _make_otel_parent_ctx()

    local_state = LocalAgentRunState.new_run(
        thread_id="sess-standalone",
        run_id="run-standalone-1",
        parent_call_id="c-del-1",
        server_id="srv-1",
        prompt="Проверить CPU",
        server_record={
            "server-name": "web-1",
            "full-desc": "Ubuntu 24 web server",
            "tags": ["host"],
            "tags-full-desc": {"host": "Linux host"},
        },
        server_tags=("host",),
    )

    handle = begin_role_turn(
        state=local_state,
        session_id="sess-standalone",
        turn_id="turn-1",
        model_call_id="mc-1",
        node_name="eval_node_isolate",
        turn_sink=turn_sink,
        parent_context=parent_ctx,
        utc_now=step_utc_clock(),
    )
    assert handle.journal_role == "local"
    assert handle.child_parent_context is not None
    assert handle.child_parent_context.trace_id == parent_ctx.trace_id
    handle.record_state_reads_for_state(local_state)
    handle.record_state_write(
        field_name="quotas",
        phase="applied",
        call_id="c-read-1",
        before_safe={"read_remaining": 20},
        after_safe={"read_remaining": 19},
        next_node="agent_turn",
        transition_reason="host.now_resources",
    )
    handle.finish(
        outcome="continue",
        next_node="agent_turn",
        transition_reason="host.now_resources",
        model_call_id="mc-1",
        call_id="c-read-1",
        action_name="host.now_resources",
    )

    # Verify dispatch sink receives parent_context separately while keeping child trace_id/span_id=None!
    meta = TurnMetadata(
        session_id="sess-standalone",
        turn_id="turn-1",
        model_call_id="mc-1",
        run_id=local_state.run_id,
        parent_call_id=local_state.parent_call_id,
        server_id=local_state.server_id,
        parent_context=handle.child_parent_context,
    )
    assert meta.trace_id is None
    assert meta.span_id is None
    dispatch_sink.on_tool_started(
        session_id="sess-standalone",
        role="local_agent",
        turn_id="turn-1",
        model_call_id="mc-1",
        call_id="c-read-1",
        name="host.now_resources",
        args={},
        run_id=local_state.run_id,
        parent_call_id=local_state.parent_call_id,
        server_id=local_state.server_id,
        meta=meta,
        tool_class="handle_b",
        safe_input=build_safe_tool_input("host.now_resources", {}),
        parent_context=handle.child_parent_context,
    )
    dispatch_sink.on_tool_finished(
        session_id="sess-standalone",
        role="local_agent",
        turn_id="turn-1",
        model_call_id="mc-1",
        call_id="c-read-1",
        name="host.now_resources",
        args={},
        outcome="ok",
        result={"observed_at": "2026-12-18T10:00:00Z", "data": []},
        run_id=local_state.run_id,
        parent_call_id=local_state.parent_call_id,
        server_id=local_state.server_id,
        meta=meta,
        tool_class="handle_b",
        duration_ns=12345,
        wire_str='{"observed_at":"2026-12-18T10:00:00Z","data":[]}',
        telemetry_meta={"tool_class": "handle_b", "source_kind": "oneshot_ssh"},
        safe_output={"outcome": "ok", "tool_class": "handle_b"},
        parent_context=handle.child_parent_context,
    )
    assert local_state.server_id is not None
    agent_sink.on_agent_started(
        session_id="sess-standalone",
        run_id=local_state.run_id,
        parent_call_id=local_state.parent_call_id,
        server_id=local_state.server_id,
        task="Проверить CPU",
        parent_context=parent_ctx,
    )
    agent_sink.on_agent_finished(
        session_id="sess-standalone",
        run_id=local_state.run_id,
        parent_call_id=local_state.parent_call_id,
        result={"outcome": "answer", "text": "CPU 12%"},
        server_id=local_state.server_id,
        outcome="answer",
        escalation_kind=None,
        close_reason=None,
        duration_ns=55_000,
        parent_context=parent_ctx,
    )

    by_name = {name: [kw for n, kw in spy.calls if n == name] for name, _ in spy.calls}
    assert len(by_name["record_turn_started"]) == 1
    assert by_name["record_turn_started"][0]["role"] == "local"
    assert by_name["record_turn_started"][0]["parent_context"] == parent_ctx
    assert len(by_name["record_turn_finished"]) == 1
    assert by_name["record_turn_finished"][0]["role"] == "local"
    assert by_name["record_turn_finished"][0]["duration_ns"] >= 0
    assert len(by_name["record_state_read"]) >= 4
    assert all(r["role"] == "local" for r in by_name["record_state_read"])
    assert len(by_name["record_state_write"]) == 1
    assert by_name["record_tool_started"][0]["trace_id"] is None
    assert by_name["record_tool_started"][0]["span_id"] is None
    assert by_name["record_tool_started"][0]["parent_context"] == parent_ctx
    assert by_name["record_tool_finished"][0]["wire_str"] == '{"observed_at":"2026-12-18T10:00:00Z","data":[]}'
    assert by_name["record_tool_finished"][0]["tool_class"] == "handle_b"
    assert by_name["record_agent_finished"][0]["outcome"] == "answer"
    assert by_name["record_agent_finished"][0]["duration_ns"] == 55_000


# ===========================================================================
# 3. 02.3: compose_turn_observers Preserves Journal + Probe Without Duplicates
# ===========================================================================


@pytest.mark.asyncio
async def test_02_3_compose_turn_observers_no_duplicate_sqlite_rows(tmp_path: Path) -> None:
    """compose_turn_observers keeps JournalStoreTurnObserver + probe observer with 0 duplicate SQLite events."""
    engine, _, journal = make_sqlite_env(tmp_path, "o02_compose_observers.sqlite")
    try:
        work_state = _make_work_state()
        client = make_i06_client(
            [make_scripted_tool_reply("answer-user", {"text": "Всё штатно."}, call_id="c-1")],
            fixture_ref="o02-compose-023",
        )
        runner = TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0)
        budget_reg = SessionBudgetRegistry()
        admission = budget_reg.get_or_create(work_state.thread_id, "work")

        j_obs_1 = make_journal_turn_observer(journal)
        j_obs_2 = make_journal_turn_observer(journal)  # same JournalStore -> must deduplicate!
        probe_obs = InMemoryTurnObserver()
        nested = compose_turn_observers(j_obs_1, probe_obs)
        composed = compose_turn_observers(nested, j_obs_2, probe_obs)
        assert composed is not None

        res = await execute_role_turn(
            state=work_state,
            instruction=load_orchestrator_prompt(),
            turn_runner=runner,
            admission=admission,
            session_id=work_state.thread_id,
            turn_id="turn-023",
            model_call_id="mc-023",
            observer=composed,
            event_sink=JournalStoreDispatchSink(journal),
            utc_now=step_utc_clock(),
            is_fixture=True,
            fixture_ref="o02-compose-023",
        )
        assert res.decision.kind == "wait"
        client.assert_complete()

        # Probe observer saw every model event ONCE (deduplicated even across nested composition!)
        assert len(probe_obs.started) == 1
        assert len(probe_obs.finished) == 1

        # SQLite journal has EXACTLY 1 of each (0 duplicates!)
        events = journal.list_events(scope_kind="session", scope_id=work_state.thread_id)
        assert len([e for e in events if e.kind == "model.started"]) == 1
        assert len([e for e in events if e.kind == "model.finished"]) == 1
    finally:
        engine.dispose()


# ===========================================================================
# 4. 02.2 / O-02-T03 & O-02-T12: Artifact Version, Proposed vs Applied Card & last_card
# ===========================================================================


@pytest.mark.asyncio
async def test_02_2_o02_t03_artifact_version_and_card_proposed_rejected_rollback(
    tmp_path: Path,
) -> None:
    """Inspector submit version links to curator state.read; failed verify_manifest_rights rolls back BOTH shown_cards AND confirmation_remaining with 0 SSH keys leaked."""
    engine, _, journal = make_sqlite_env(tmp_path, "o02_t03_card_rollback.sqlite")
    try:
        turn_sink = InMemoryRoleTurnEventSink()
        creds = _make_credentials(ip="192.0.2.77", user="stackhand")
        client = make_a05_client(
            [
                make_scripted_tool_reply(
                    "submit",
                    _valid_submit_args(tags=("host",)),
                    call_id="c-insp-submit",
                ),
                make_scripted_tool_reply(
                    "confirmation",
                    _valid_card_args(tags=("host",)),
                    call_id="c-cur-card-1",
                ),
            ],
            fixture_ref="o02-t03-card-reject",
        )
        runner = TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0)

        async def _deny_rights(_form: Any, _tags: Any, _reader: Any, _policies: Any) -> None:
            emit_ssh_attempt(
                SshConnectAttempt(
                    attempt_no=1,
                    duration_ns=9_000,
                    outcome="ok",
                    terminates_retry=False,
                )
            )
            raise TransportFailure(
                "permission-denied",
                "sudo denied for host profile",
                "sudo -n failed",
            )

        deps = AddGraphDeps(
            turn_runner=runner,
            journal=journal,
            turn_sink=turn_sink,
            transport_credentials=creds,
            host_reader_factory=lambda _form, _creds: object(),  # type: ignore[arg-type,return-value]
            recheck_install_rights_handler=_deny_rights,
            utc_now=step_utc_clock(),
            is_fixture=True,
            fixture_ref="o02-t03-card-reject",
        )
        graph = compile_add_graph(deps)
        result = await graph.ainvoke(
            {
                "session_id": "sess-t03-reject",
                "operation_id": "op-t03-reject",
                "preflight_status": "admitted",
                "admitted_form": {
                    "conn-ip": "192.0.2.77",
                    "conn-user": "stackhand",
                    "description": "Тестовый хост",
                },
            },
            config={"configurable": {"thread_id": "sess-t03-reject"}},
        )
        client.assert_complete()
        assert result["close_reason"] == "deny"

        # Verify BOTH shown_cards AND confirmation_remaining were rolled back to untouched values!
        final_state = add_state_from_dict(result["add_state"])
        assert final_state.curator_quotas.shown_cards == 0
        assert final_state.curator_quotas.confirmation_remaining == 3
        assert final_state.current_card is None
        assert final_state.artifact is not None
        assert final_state.artifact.artifact_version.startswith("v1:")
        assert final_state.artifact.submit_call_id == "c-insp-submit"
        # Wire dict strictly keeps ONLY 3 canonical fields!
        assert set(final_state.artifact.to_wire_dict().keys()) == {
            "full-desc",
            "tags",
            "tags-full-desc",
        }

        # Verify inspector submit state.write links cleanly to curator artifact state.read!
        art_writes = [
            e
            for e in turn_sink.events
            if e.kind == "state.write" and e.payload["field_name"] == "artifact"
        ]
        assert len(art_writes) == 1
        assert art_writes[0].payload["phase"] == "applied"
        assert art_writes[0].payload["version"] == final_state.artifact.artifact_version

        art_reads = [
            e
            for e in turn_sink.events
            if e.kind == "state.read"
            and e.role == "curator"
            and e.payload["field_name"] == "artifact"
        ]
        assert len(art_reads) == 1
        assert art_reads[0].payload["source"] == "inspector_submit"
        assert art_reads[0].payload["source_version"] == final_state.artifact.artifact_version

        # Verify card went proposed -> rejected (NEVER applied!), and SSH attempt forwarded!
        card_writes = [
            e
            for e in turn_sink.events
            if e.kind == "state.write" and e.payload["field_name"] == "current_card"
        ]
        assert [e.payload["phase"] for e in card_writes] == ["proposed", "rejected"]
        assert card_writes[0].call_id == "c-cur-card-1"
        assert card_writes[1].call_id == "c-cur-card-1"
        assert card_writes[1].payload["close_reason"] == "deny"

        ssh_evs = [e for e in turn_sink.events if e.kind == "ssh.attempt"]
        assert len(ssh_evs) == 1
        assert ssh_evs[0].payload["outcome"] == "ok"
        assert ssh_evs[0].call_id == "c-cur-card-1"

        # Zero SSH key material anywhere in state.read / state.write / turn events!
        dumped = json.dumps(
            [{"kind": e.kind, "payload": e.payload} for e in turn_sink.events],
            ensure_ascii=False,
        )
        assert "BEGIN OPENSSH PRIVATE KEY" not in dumped
        assert "test-fixture-only-key-material" not in dumped
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_02_2_o02_t12_card_applied_and_last_card_after_third_remark(
    tmp_path: Path,
) -> None:
    """O-02-T12: 3 verified cards (proposed->applied each time) + 3rd remark + valid confirmation -> last_card (shown_cards stays 3, 0 4th card, phase=rejected)."""
    engine, repo, journal = make_sqlite_env(tmp_path, "o02_t12_last_card.sqlite")
    try:
        async with FixtureHost() as host:
            configure_inspection_host(host, allowed_profiles=("host",))
            allow_install_profiles(host, ("host",))
            turn_sink = InMemoryRoleTurnEventSink()
            client = make_a05_client(
                [
                    make_scripted_tool_reply(
                        "submit",
                        _valid_submit_args(tags=("host",)),
                        call_id="c-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        _valid_card_args(server_name="srv-rev1", tags=("host",)),
                        call_id="c-card-1",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        _valid_card_args(server_name="srv-rev2", tags=("host",)),
                        call_id="c-card-2",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        _valid_card_args(server_name="srv-rev3", tags=("host",)),
                        call_id="c-card-3",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        _valid_card_args(server_name="srv-rev4", tags=("host",)),
                        call_id="c-card-4",
                    ),
                ],
                fixture_ref="o02-t12-last-card",
            )
            runner = TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0)
            deps = AddGraphDeps(
                turn_runner=runner,
                journal=journal,
                turn_sink=turn_sink,
                connection_factory=make_add_connection_factory(host),
                utc_now=step_utc_clock(),
                is_fixture=True,
                fixture_ref="o02-t12-last-card",
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(add_graph=build_add_graph(deps)),
            )
            try:
                sid, _ = await admit_and_start_add_session(mgr, host, operation_id="op-t12")
                snap1 = await mgr.get_snapshot(sid)
                assert snap1.pending is not None and snap1.pending.kind == "card"
                await send_add_remark(mgr, sid, "Поправь имя 1", cmd_id="cmd-r1")
                await send_add_remark(mgr, sid, "Поправь имя 2", cmd_id="cmd-r2")
                await send_add_remark(mgr, sid, "Поправь имя 3", cmd_id="cmd-r3")
                final_snap = await mgr.get_snapshot(sid)
                client.assert_complete()

                assert final_snap.closed is not None
                assert final_snap.closed.reason == "last_card"
                assert final_snap.pending is None

                card_writes = [
                    e
                    for e in turn_sink.events
                    if e.kind == "state.write" and e.payload["field_name"] == "current_card"
                ]
                assert [e.payload["phase"] for e in card_writes] == [
                    "proposed",
                    "applied",
                    "proposed",
                    "applied",
                    "proposed",
                    "applied",
                    "rejected",
                ]
                assert card_writes[-1].payload["transition_reason"] == "last_card"
                assert card_writes[-1].payload["close_reason"] == "last_card"
                assert card_writes[-1].payload["before_safe"]["shown_cards"] == 3
                assert card_writes[-1].payload["after_safe"]["shown_cards"] == 3

                # Card shown steps in journal: strictly 3 (never 4!)
                j_events = journal.list_events(scope_kind="session", scope_id=sid)
                shown_steps = [
                    e
                    for e in j_events
                    if e.kind == "add.step"
                    and e.payload.get("step") == "card"
                    and e.payload.get("outcome") == "shown"
                ]
                assert len(shown_steps) == 3
            finally:
                await mgr.shutdown()
    finally:
        engine.dispose()


# ===========================================================================
# 5. O-02-T02 & O-03-T11: Delegation, Real SSH Attempts, SSH Failure & model_limit
# ===========================================================================


@pytest.mark.asyncio
async def test_o02_t02_two_delegations_and_ssh_failure_zero_agent_runs(tmp_path: Path) -> None:
    """Two delegates create 2 fresh runs with real AsyncSSH SshConnectAttempt; auth failure yields 0 agent runs + ssh.attempt."""
    engine, repo, journal = make_sqlite_env(tmp_path, "o02_t02_delegate.sqlite")
    try:
        async with FixtureHost() as host:
            configure_host_now_resources(host)
            srv_ip = "192.0.2.101"
            bad_ip = "192.0.2.102"
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-seed-app1",
                session_id="sess-seed-app1",
                server_id="srv-app-1",
                server_name="app-1",
                ip=srv_ip,
                short_desc="Основной сервер",
                full_desc="Ubuntu 24 Linux",
                tags=("host",),
            )
            rogue_key = asyncssh.generate_private_key("ssh-ed25519").export_private_key().decode("utf-8")
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-seed-bad",
                session_id="sess-seed-bad",
                server_id="srv-bad-auth",
                server_name="bad-auth-1",
                ip=bad_ip,
                short_desc="Сервер с неверным ключом",
                full_desc="Ubuntu 24 Linux",
                tags=("host",),
                override_ssh_key=rogue_key,
            )

            conn_factory = make_fixture_connection_factory({srv_ip: host, bad_ip: host})
            ctx_factory = make_fixed_host_context()

            turn_sink = InMemoryRoleTurnEventSink()
            agent_sink = InMemoryAgentRunSink()
            client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate", {"server-name": "app-1", "prompt": "Проверь CPU #1"}, call_id="c-del-1"
                    ),
                    make_scripted_tool_reply("host.now_resources", {}, call_id="c-loc-1"),
                    make_scripted_tool_reply("answer", {"text": "CPU 24%"}, call_id="c-ans-loc-1"),
                    make_scripted_tool_reply(
                        "delegate", {"server-name": "app-1", "prompt": "Проверь CPU #2"}, call_id="c-del-2"
                    ),
                    make_scripted_tool_reply("answer", {"text": "Повторно ок"}, call_id="c-ans-loc-2"),
                    make_scripted_tool_reply(
                        "answer-user", {"text": "Две проверки выполнены."}, call_id="c-final"
                    ),
                ],
                fixture_ref="o02-t02-two-del",
            )
            runner = TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0)
            deps = WorkGraphDeps(
                turn_runner=runner,
                server_repo=repo,
                journal=journal,
                agent_run_sink=agent_sink,
                turn_sink=turn_sink,
                parent_context=_make_otel_parent_ctx(),
                connection_factory=conn_factory,
                host_runtime_context_factory=ctx_factory,
                utc_now=step_utc_clock(),
                is_fixture=True,
                fixture_ref="o02-t02-two-del",
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )
            try:
                await run_work_prompt(mgr, "Проверь app-1 дважды", open_cmd="cmd-open-1", prompt_cmd="cmd-p1")
                client.assert_complete()

                starts = [e for e in agent_sink.events if e.kind == "agent.started"]
                finishes = [e for e in agent_sink.events if e.kind == "agent.finished"]
                assert len(starts) == 2
                assert len(finishes) == 2
                assert starts[0].run_id != starts[1].run_id
                assert [s.parent_call_id for s in starts] == ["c-del-1", "c-del-2"]
                assert all(f.payload["outcome"] == "answer" for f in finishes)
                assert all(f.payload.get("escalation_kind") is None for f in finishes)
                assert all(f.payload.get("close_reason") is None for f in finishes)
                assert all(
                    isinstance(f.payload["duration_ns"], int) and f.payload["duration_ns"] >= 0
                    for f in finishes
                )

                # Real H-P14 SshConnectAttempt emitted from real AsyncSSH `before_delegate` & `host.now_resources`!
                ssh_evs = [e for e in turn_sink.events if e.kind == "ssh.attempt"]
                assert len(ssh_evs) >= 2
                assert all(e.payload["outcome"] == "ok" for e in ssh_evs)
                assert any(e.call_id == "c-del-1" for e in ssh_evs)
                assert any(e.call_id == "c-del-2" for e in ssh_evs)
            finally:
                await mgr.shutdown()

            # Subcase B: SSH auth failure in before_delegate -> 0 agent runs + ssh.attempt(auth_rejected)!
            turn_sink_fail = InMemoryRoleTurnEventSink()
            agent_sink_fail = InMemoryAgentRunSink()
            client_fail = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate", {"server-name": "bad-auth-1", "prompt": "Проверь SSH"}, call_id="c-del-fail"
                    ),
                    make_scripted_tool_reply(
                        "answer-user", {"text": "Не удалось подключиться по SSH."}, call_id="c-ans-fail"
                    ),
                ],
                fixture_ref="o02-t02-ssh-fail",
            )
            runner_fail = TurnRunner(client_fail, get_real_qwen38_gate(), timeout_s=30.0)
            deps_fail = WorkGraphDeps(
                turn_runner=runner_fail,
                server_repo=repo,
                journal=journal,
                agent_run_sink=agent_sink_fail,
                turn_sink=turn_sink_fail,
                connection_factory=conn_factory,
                host_runtime_context_factory=ctx_factory,
                ssh_retry_delay_s=0.0,
                utc_now=step_utc_clock(),
                is_fixture=True,
                fixture_ref="o02-t02-ssh-fail",
            )
            mgr_fail = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps_fail)),
            )
            try:
                await run_work_prompt(
                    mgr_fail,
                    "Проверь bad-auth-1",
                    open_cmd="cmd-open-fail",
                    prompt_cmd="cmd-p-fail",
                )
                client_fail.assert_complete()
                assert agent_sink_fail.events == []  # STRICTLY 0 agent.started / agent.finished!
                ssh_fail_evs = [e for e in turn_sink_fail.events if e.kind == "ssh.attempt"]
                assert len(ssh_fail_evs) == 2
                assert [e.payload["attempt_no"] for e in ssh_fail_evs] == [1, 2]
                assert [e.payload["terminates_retry"] for e in ssh_fail_evs] == [False, True]
                assert all(e.call_id == "c-del-fail" for e in ssh_fail_evs)
                assert all(e.payload["outcome"] == "auth_rejected" for e in ssh_fail_evs)
            finally:
                await mgr_fail.shutdown()
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_o03_t11_model_limit_in_local_subgraph_closes_interrupted_delegate_span(
    tmp_path: Path,
) -> None:
    """O-03-T11: model_limit inside local subgraph emits agent.finished(closed/model_limit), 0 synthetic tool.finished, and calls close_interrupted_tool_span."""
    engine, repo, journal = make_sqlite_env(tmp_path, "o03_t11_model_limit.sqlite")
    try:
        async with FixtureHost() as host:
            configure_host_now_resources(host)
            lim_ip = "192.0.2.111"
            srv_id = seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-seed-lim",
                session_id="sess-seed-lim",
                server_id="srv-lim-1",
                server_name="lim-1",
                ip=lim_ip,
                short_desc="Test",
                full_desc="Ubuntu 24 Linux",
                tags=("host",),
            )

            spy = Od002JournalStoreSpy()
            in_mem_turn = InMemoryRoleTurnEventSink()
            composed_turn = compose_turn_event_sinks(
                JournalStoreRoleTurnEventSink(spy),  # type: ignore[arg-type]
                in_mem_turn,
            )
            agent_sink = InMemoryAgentRunSink()

            # Pre-seed budget at 98: orchestrator spends #99 (executes delegate), local agent spends #100 (at_ceiling -> model_limit)!
            client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate", {"server-name": "lim-1", "prompt": "Проверь диск"}, call_id="c-del-lim"
                    ),
                    make_scripted_tool_reply("host.now_resources", {}, call_id="c-loc-ceiling"),
                ],
                fixture_ref="o03-t11-model-limit",
            )
            runner = TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0)
            deps = WorkGraphDeps(
                turn_runner=runner,
                server_repo=repo,
                journal=journal,
                agent_run_sink=agent_sink,
                turn_sink=composed_turn,
                connection_factory=make_fixture_connection_factory({lim_ip: host}),
                host_runtime_context_factory=make_fixed_host_context(),
                utc_now=step_utc_clock(),
                is_fixture=True,
                fixture_ref="o03-t11-model-limit",
            )
            graph = compile_work_graph(deps)

            res = await graph.ainvoke(
                {
                    "session_id": "sess-t11",
                    "initial_prompt": "Проверь lim-1",
                    "servers": [
                        {
                            "server-id": srv_id,
                            "server-name": "lim-1",
                            "ip": lim_ip,
                            "user": host.allowed_user,
                            "short-desc": "Test",
                            "tags": ["host"],
                            "tags-short-desc": {"host": "Linux"},
                        }
                    ],
                    "initial_model_calls": 98,
                },
                config={"configurable": {"thread_id": "sess-t11"}},
            )
            client.assert_complete()
            assert res["close_reason"] == "model_limit"

            # 1. agent.finished recorded with outcome="closed", close_reason="model_limit"
            finishes = [e for e in agent_sink.events if e.kind == "agent.finished"]
            assert len(finishes) == 1
            assert finishes[0].payload["outcome"] == "closed"
            assert finishes[0].payload["close_reason"] == "model_limit"
            assert finishes[0].payload.get("escalation_kind") is None
            assert (
                isinstance(finishes[0].payload["duration_ns"], int)
                and finishes[0].payload["duration_ns"] >= 0
            )

            # 2. ZERO synthetic tool.finished for parent `delegate` in SQLite journal!
            j_events = journal.list_events(scope_kind="session", scope_id="sess-t11")
            delegate_finished = [
                e for e in j_events if e.kind == "tool.finished" and e.call_id == "c-del-lim"
            ]
            assert delegate_finished == []
            # Backfilled dispatch_validation with executed=True, linked_event_id=None!
            dvs = read_dispatch_validations(engine, "sess-t11")
            assert any(dv.executed == 1 and dv.linked_event_id is None for dv in dvs)

            # 3. close_interrupted_tool_span invoked on BOTH InMemory sink and U-contract Spy!
            assert len(in_mem_turn.interrupted_spans) == 1
            assert in_mem_turn.interrupted_spans[0]["call_id"] == "c-del-lim"
            assert in_mem_turn.interrupted_spans[0]["close_reason"] == "model_limit"
            assert in_mem_turn.interrupted_spans[0]["run_id"] is None

            spy_interrupted = [
                kw for name, kw in spy.calls if name == "close_interrupted_tool_span"
            ]
            assert len(spy_interrupted) == 1
            assert spy_interrupted[0]["call_id"] == "c-del-lim"
            assert spy_interrupted[0]["close_reason"] == "model_limit"
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_o03_t11_session_manager_model_limit_stamps_closed_event_id_on_delegate_span(
    tmp_path: Path,
) -> None:
    """O-03-T11 (`SessionManager`, `runtime is not None`): delegate span stays open for `session.closed` so `stackhand.closed_event_id` is stamped."""
    engine, repo, _base_journal = make_sqlite_env(tmp_path, "o03_t11_session_mgr.sqlite")
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)
    try:
        async with FixtureHost() as host:
            configure_host_now_resources(host)
            lim_ip = "192.0.2.112"
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-seed-lim-sm",
                session_id="sess-seed-lim-sm",
                server_id="srv-lim-sm-1",
                server_name="lim-sm-1",
                ip=lim_ip,
                short_desc="Test SM",
                full_desc="Ubuntu 24 Linux",
                tags=("host",),
            )

            in_mem_turn = InMemoryRoleTurnEventSink()
            agent_sink = InMemoryAgentRunSink()
            budget_registry = SessionBudgetRegistry()

            client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "lim-sm-1", "prompt": "Проверь нагрузку"},
                        call_id="c-del-sm-lim",
                    ),
                    make_scripted_tool_reply("host.now_resources", {}, call_id="c-loc-sm-lim"),
                ],
                fixture_ref="o03-t11-session-mgr",
            )
            runner = TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0)
            deps = WorkGraphDeps(
                turn_runner=runner,
                server_repo=repo,
                journal=journal,
                budget_registry=budget_registry,
                agent_run_sink=agent_sink,
                turn_sink=in_mem_turn,
                connection_factory=make_fixture_connection_factory({lim_ip: host}),
                host_runtime_context_factory=make_fixed_host_context(),
                utc_now=step_utc_clock(),
                is_fixture=True,
                fixture_ref="o03-t11-session-mgr",
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )
            try:
                created = await mgr.create_session(
                    CreateSessionRequest(command_id="cmd-open-t11-sm", mode="work")
                )
                sid = created.session_id
                snap0 = await mgr.get_snapshot(sid)
                assert snap0.pending is not None and snap0.pending.kind == "prompt"

                # Pre-seed budget at 98: orchestrator spends #99 (delegate), local agent hits #100 -> model_limit!
                budget_registry.get_or_create(sid, "work", initial_used=98)

                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id="cmd-p1-t11-sm",
                        input=PromptInput(
                            kind="prompt",
                            wait_id=snap0.pending.id,
                            text="Проверь lim-sm-1",
                        ),
                    ),
                )
                await mgr.wait_for_background_step(sid)
                final_snap = await mgr.get_snapshot(sid)
            finally:
                await mgr.shutdown()

            client.assert_complete()
            assert final_snap.closed is not None
            assert final_snap.closed.reason == "model_limit"

            # Under SessionManager (runtime is not None), execute_delegate MUST NOT prematurely close
            # the delegate span with closed_event_id=None!
            assert in_mem_turn.interrupted_spans == []

            events = journal.list_events(scope_kind="session", scope_id=sid)
            closed_events = [e for e in events if e.kind == "session.closed"]
            assert len(closed_events) == 1
            closed_ev = closed_events[0]
            assert closed_ev.payload["reason"] == "model_limit"

            # ZERO synthetic tool.finished for parent delegate; agent.finished closed with model_limit.
            assert [
                e for e in events if e.kind == "tool.finished" and e.call_id == "c-del-sm-lim"
            ] == []
            agent_fin = [e for e in events if e.kind == "agent.finished"]
            assert len(agent_fin) == 1
            assert agent_fin[0].payload["outcome"] == "closed"
            assert agent_fin[0].payload["close_reason"] == "model_limit"

            # Real OTel delegate TOOL span MUST be closed by session.closed with exact closed_event_id!
            telemetry.force_flush()
            finished_spans = list(exporter.get_finished_spans())
            delegate_spans = [
                sp
                for sp in finished_spans
                if sp.attributes is not None
                and sp.attributes.get("stackhand.call_id") == "c-del-sm-lim"
            ]
            assert len(delegate_spans) == 1
            attrs = dict(delegate_spans[0].attributes or {})
            assert attrs.get("stackhand.interrupted") is True
            assert attrs.get("stackhand.close_reason") == "model_limit"
            assert attrs.get("stackhand.closed_event_id") == closed_ev.event_id
    finally:
        telemetry.shutdown()
        engine.dispose()


# ===========================================================================
# 6. O-03 п. 4 / 04.4: Raw wire_str Capture, 5 Tool Classes & H-P14 Sidecar
# ===========================================================================


@pytest.mark.asyncio
async def test_o03_wire_str_exact_capture_tool_classes_and_h_p14_telemetry_meta() -> None:
    """Raw wire_str captured BEFORE _canonical_json matches ExecutedActionEvent & ToolMessage byte-for-byte; all 5 tool classes and H-P14 telemetry_meta forwarded cleanly."""
    assert classify_tool_name("answer-user") == "role_action"
    assert classify_tool_name("submit") == "role_action"
    assert classify_tool_name("confirmation") == "role_action"
    assert classify_tool_name("delegate") == "delegate"
    assert classify_tool_name("host.load_profile") == "handle_a"
    assert classify_tool_name("host.now_resources") == "handle_b"
    assert classify_tool_name("insp.hardware") == "handle_insp"

    async with FixtureHost() as host:
        configure_host_now_resources(host)
        conn = Connection(
            host="127.0.0.1",
            user=host.allowed_user,
            private_key=host.user_key.export_private_key().decode("utf-8"),
            known_hosts=str(host.known_hosts_path),
            port=host.port,
        )
        reader = HostReader(conn, retry_delay_s=0.0)
        dispatcher = LocalHandleDispatcher(handle_executor=HandleExecutor())

        local_state = LocalAgentRunState.new_run(
            thread_id="sess-wire",
            run_id="run-wire-1",
            parent_call_id="c-del-w1",
            server_id="srv-w1",
            prompt="Проверь ресурсы",
            server_record={
                "server-name": "web-w1",
                "full-desc": "Ubuntu 24",
                "tags": ["host"],
                "tags-full-desc": {"host": "Linux"},
            },
            server_tags=("host",),
        )
        tools = build_tools("local_agent", tags=("host",), handle_catalog=available)
        reply = tool_reply("host.now_resources", {}, call_id="c-wire-1")
        dispatch_sink = InMemoryDispatchEventSink()
        turn_sink = InMemoryRoleTurnEventSink()

        async def _exec(req: ActionExecutionRequest) -> Any:
            return await dispatcher.execute(
                req,
                reader=reader,
                context=HostRuntimeContext(cpu_sample_interval_s=0.0),
                server_tags=("host",),
            )

        decision = await adispatch_turn(
            reply,
            state=local_state,
            tools=tools,
            executor=_exec,
            event_sink=dispatch_sink,
            turn_sink=turn_sink,
            meta=TurnMetadata(
                session_id="sess-wire",
                turn_id="turn-1",
                model_call_id="mc-wire-1",
                run_id="run-wire-1",
                parent_call_id="c-del-w1",
                server_id="srv-w1",
                parent_context=_make_otel_parent_ctx(),
            ),
        )
        assert decision.kind == "continue"
        assert decision.tool_message is not None
        assert isinstance(decision.handle_result, Observation)
        expected_wire = decision.handle_result.wire()

        # Confirm wire() key order genuinely differs from sorted-keys canonical JSON!
        sorted_json = json.dumps(
            json.loads(expected_wire),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        assert expected_wire != sorted_json

        # Check exact byte-for-byte equality across wire_str, ExecutedActionEvent, and ToolMessage!
        finished_evs = [e for e in dispatch_sink.events if e.kind == "tool.finished"]
        assert len(finished_evs) == 1
        fin = finished_evs[0]
        assert fin.payload["wire_str"] == expected_wire
        assert fin.payload["wire_str"] == local_state.history[-1].result_content  # type: ignore[union-attr]
        assert fin.payload["wire_str"] == decision.tool_message.content
        assert fin.payload["tool_class"] == "handle_b"
        assert isinstance(fin.payload["duration_ns"], int) and fin.payload["duration_ns"] >= 0

        # Real H-P14 telemetry_meta sidecar present & NEVER leaks into wire()!
        tmeta = fin.payload["telemetry_meta"]
        assert isinstance(tmeta, dict)
        assert tmeta["tool_class"] == "handle_b"
        assert tmeta["source_kind"] == "oneshot_ssh"
        assert "telemetry_meta" not in expected_wire
        assert "ssh_attempts" not in expected_wire

        # Real H-P14 SshConnectAttempt forwarded to turn_sink!
        assert any(e.kind == "ssh.attempt" and e.call_id == "c-wire-1" for e in turn_sink.events)

        # Safe input/output never leak paths, IPs, comments, or raw log lines!
        safe_in = build_safe_tool_input(
            "host.load_profile",
            {
                "window": {"start": "2026-12-18T09:00:00Z", "end": "2026-12-18T10:00:00Z"},
                "step": "hour",
                "path": "/etc/shadow",
                "filter": "192.0.2.99 secret",
            },
        )
        assert safe_in["window_start"] == "2026-12-18T09:00:00Z"
        assert safe_in["step"] == "hour"
        assert "/etc/shadow" not in json.dumps(safe_in)
        assert "192.0.2.99" not in json.dumps(safe_in)

        safe_out = build_safe_tool_output(
            "host.log_excerpt",
            "error",
            error={
                "code": "infra",
                "subcode": "permission-denied",
                "comment": "raw secret /var/log/auth.log",
                "example": "ssh failed",
            },
            telemetry_meta=tmeta,
        )
        assert safe_out["code"] == "infra"
        assert safe_out["subcode"] == "permission-denied"
        assert "/var/log/auth.log" not in json.dumps(safe_out)
        assert "comment" not in safe_out


# ===========================================================================
# 7. 03.5 / O-03-T05: Early invalid-param Parity (Local vs Inspector, 0 Override Calls)
# ===========================================================================


@pytest.mark.asyncio
async def test_03_5_o03_t05_early_invalid_param_nul_byte_parity_local_and_inspector() -> None:
    """03.5 / O-03-T05: NUL byte in host.path_size (Local) & insp.path_check (Inspector) calls override 0 times and returns is_fixture=False, fixture_ref=None."""
    local_override_calls = 0
    insp_override_calls = 0

    async def _local_override(_args: Any, _reader: Any, _ctx: Any, _timeout: float) -> Observation:
        nonlocal local_override_calls
        local_override_calls += 1
        return Observation(observed_at="2026-12-18T10:00:00Z", data=[])

    async def _insp_override(_args: Any, _reader: Any, _ctx: Any, _timeout: float) -> Observation:
        nonlocal insp_override_calls
        insp_override_calls += 1
        return Observation(observed_at="2026-12-18T10:00:00Z", data=[])

    local_disp = LocalHandleDispatcher(
        fixture_handle_overrides={
            "host.path_size": FixtureHandleOverride(
                handler=_local_override,
                fixture_ref="fixture://local/host.path_size",
            )
        }
    )
    insp_disp = InspectorHandleDispatcher(
        fixture_handle_overrides={
            "insp.path_check": FixtureHandleOverride(
                handler=_insp_override,
                fixture_ref="fixture://insp/insp.path_check",
            )
        }
    )

    local_out = await local_disp.execute(
        ActionExecutionRequest(
            role="local_agent",
            name="host.path_size",
            call_id="c-nul-local",
            arguments={"path": "/var/log\x00/evil"},
        ),
        reader=None,
        context=HostRuntimeContext(),
        server_tags=("host",),
    )
    insp_out = await insp_disp.execute(
        ActionExecutionRequest(
            role="inspector",
            name="insp.path_check",
            call_id="c-nul-insp",
            arguments={"path": "/etc\x00/passwd"},
        ),
        reader=object(),  # type: ignore[arg-type]
        host_context=HostRuntimeContext(),
    )

    assert local_override_calls == 0
    assert insp_override_calls == 0

    assert isinstance(local_out.result, HandleError)
    assert local_out.result.code == "invalid-param"
    assert local_out.is_fixture is False
    assert local_out.fixture_ref is None
    assert local_out.telemetry_meta is not None
    assert local_out.telemetry_meta["pre_execution_invalid_param"] is True

    assert isinstance(insp_out.result, HandleError)
    assert insp_out.result.code == "invalid-param"
    assert insp_out.is_fixture is False
    assert insp_out.fixture_ref is None
    assert insp_out.telemetry_meta is not None
    assert insp_out.telemetry_meta["pre_execution_invalid_param"] is True


# ===========================================================================
# 8. 03.6 / O-03-T06..T07: add.step Enrichment & Per-Input mandatory_inputs
# ===========================================================================


@pytest.mark.asyncio
async def test_03_6_o03_t06_t07_add_step_mandatory_inputs_duplicate_cannot_mask_missing(
    tmp_path: Path,
) -> None:
    """O-03-T06..T07: add.step includes card_revision/manifest_version/operation_id/server_id/mandatory_inputs; duplicate evidence for 'front' cannot satisfy missing 'api'."""
    portal_spec = build_portal_web_manifest(manifest_version="v0.4-portal")
    creds = _make_credentials(ip="192.0.2.91", user="stackhand")

    # Case A (O-03-T07): Two records for input="front", ZERO records for input="api" -> rejected as unknown!
    engine_a, repo_a, journal_a = make_sqlite_env(tmp_path, "o03_t07_dup_front.sqlite")
    try:
        front_only_records = (
            {
                "profile": "host",
                "src": "cpu",
                "kind": "periodic",
                "v": "1",
                "observed": "2026-12-18T10:00:00Z",
                "new_write": True,
            },
            {
                "profile": "web",
                "src": "web_errors",
                "kind": "event",
                "v": "1",
                "site": "portal",
                "input": "front",
                "observed": "2026-12-18T10:00:00Z",
                "new_write": True,
            },
            {
                "profile": "web",
                "src": "web_errors",
                "kind": "event",
                "v": "1",
                "site": "portal",
                "input": "front",
                "observed": "2026-12-18T10:00:05Z",
                "new_write": True,
            },
            {
                "profile": "web",
                "src": "web_probes",
                "kind": "periodic",
                "v": "1",
                "site": "portal",
                "observed": "2026-12-18T10:00:00Z",
                "new_write": True,
            },
        )
        installer_a = PlainNonReconcilableInstaller(
            install_receipt_factory=lambda intent: InstallReceipt(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                outcome="ready",
                applied=("host", "web"),
                records=front_only_records,
            )
        )
        client_a = make_i06_client([], fixture_ref="o03-t07")
        deps_a = AddGraphDeps(
            turn_runner=TurnRunner(client_a, get_real_qwen38_gate(), timeout_s=30.0),
            journal=journal_a,
            server_repo=repo_a,
            installer=installer_a,
            transport_credentials=creds,
            rights_rechecker=_StubRightsRechecker(ok=True),
            manifest_spec=portal_spec,
            manifest_version="v0.4-portal",
            fixed_server_id="srv-portal-1",
            utc_now=step_utc_clock(),
            is_fixture=True,
            fixture_ref="o03-t07",
        )
        add_st_a = _make_admitted_add_state_ready_for_install(tags=("host", "web"))
        graph_a = build_add_graph(deps_a).compile()
        out_a = await graph_a.nodes["install_toolkit"].ainvoke(
            {
                "session_id": add_st_a.thread_id,
                "operation_id": "op-t07",
                "preflight_operation_id": "op-preflight-t07",
                "add_state": add_state_to_dict(add_st_a),
                "confirmed_wait_id": "w-card-1",
            },
            config={"configurable": {"thread_id": add_st_a.thread_id}},
        )
        assert out_a["close_reason"] == "internal_error"
        assert out_a["needs_reconciliation"] is True

        events_a = journal_a.list_events(scope_kind="session", scope_id=add_st_a.thread_id)
        unknown_steps = [
            e
            for e in events_a
            if e.kind == "add.step"
            and e.payload.get("step") == "install"
            and e.payload.get("outcome") == "unknown"
        ]
        assert len(unknown_steps) == 1
        det = unknown_steps[0].payload
        assert det["card_revision"] == 1
        assert det["manifest_version"] == "v0.4-portal"
        assert det["operation_id"] == "op-t07"
        assert det["preflight_operation_id"] == "op-preflight-t07"
        assert det["preflight_operation_id"] != det["operation_id"]
        assert det["server_id"] == "srv-portal-1"
        assert det["reported_outcome"] == "ready"
        assert det["validated_outcome"] == "unknown"
        assert det["receipt_valid"] is False
        assert det["needs_reconciliation"] is True
        by_input = {(m["src"], m["input"]): m for m in det["mandatory_inputs"]}
        assert by_input[("web_errors", "front")]["matched"] is True
        assert by_input[("web_errors", "front")]["new_write"] is True
        assert by_input[("web_errors", "api")]["matched"] is False
        assert by_input[("web_errors", "api")]["observed"] is None
        assert by_input[("web_errors", "api")]["new_write"] is None
    finally:
        engine_a.dispose()

    # Case B (O-03-T06): All 4 mandatory inputs confirmed with new_write=True -> ready!
    engine_b, repo_b, journal_b = make_sqlite_env(tmp_path, "o03_t06_all_ready.sqlite")
    try:
        installer_b = PlainNonReconcilableInstaller(
            install_receipt_factory=lambda intent: InstallReceipt(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                outcome="ready",
                applied=("host", "web"),
                records=ready_records_for(portal_spec),
            )
        )
        client_b = make_i06_client([], fixture_ref="o03-t06")
        deps_b = AddGraphDeps(
            turn_runner=TurnRunner(client_b, get_real_qwen38_gate(), timeout_s=30.0),
            journal=journal_b,
            server_repo=repo_b,
            installer=installer_b,
            transport_credentials=creds,
            rights_rechecker=_StubRightsRechecker(ok=True),
            manifest_spec=portal_spec,
            manifest_version="v0.4-portal",
            fixed_server_id="srv-portal-2",
            utc_now=step_utc_clock(),
            is_fixture=True,
            fixture_ref="o03-t06",
        )
        add_st_b = _make_admitted_add_state_ready_for_install(tags=("host", "web"))
        graph_b = build_add_graph(deps_b).compile()
        out_b = await graph_b.nodes["install_toolkit"].ainvoke(
            {
                "session_id": add_st_b.thread_id,
                "operation_id": "op-t06",
                "add_state": add_state_to_dict(add_st_b),
                "confirmed_wait_id": "w-card-1",
            },
            config={"configurable": {"thread_id": add_st_b.thread_id}},
        )
        assert out_b["next_route"] == "save_server"
        events_b = journal_b.list_events(scope_kind="session", scope_id=add_st_b.thread_id)
        ready_steps = [
            e
            for e in events_b
            if e.kind == "add.step"
            and e.payload.get("step") == "install"
            and e.payload.get("outcome") == "ready"
        ]
        assert len(ready_steps) == 1
        det_b = ready_steps[0].payload
        assert det_b["card_revision"] == 1
        assert det_b["manifest_version"] == "v0.4-portal"
        assert det_b["operation_id"] == "op-t06"
        assert det_b["preflight_operation_id"] is None
        assert det_b["server_id"] == "srv-portal-2"
        assert det_b["reported_outcome"] == "ready"
        assert det_b["validated_outcome"] == "ready"
        assert det_b["receipt_valid"] is True
        assert det_b["records_count"] == 4
        assert len(det_b["mandatory_inputs"]) == 4
        assert all(m["matched"] is True and m["new_write"] is True for m in det_b["mandatory_inputs"])
    finally:
        engine_b.dispose()


# ===========================================================================
# 9. 03.7 / O-03-T08: save_server Compensation Matrix (Incl. Intent server_id Mismatch!)
# ===========================================================================


@pytest.mark.asyncio
async def test_03_7_o03_t08_save_server_compensation_matrix(tmp_path: Path) -> None:
    """O-03-T08: strict matrix proving compensation runs ONLY on tx_completed + absent + can_compensate + exact matching (operation_id, server_id)."""
    creds = _make_credentials(ip="192.0.2.91", user="stackhand")
    host_spec = build_host_only_manifest()

    def _seed_intent(
        repo: Any,
        *,
        operation_id: str,
        server_id: str,
        session_id: str,
    ) -> InstallIntent:
        return repo.create_install_intent(
            operation_id=operation_id,
            session_id=session_id,
            card_revision=1,
            manifest_version="v0.4-min",
            conn_ip="192.0.2.91",
            conn_user="stackhand",
            ssh_key=TEST_SSH_KEY,
            server_name="prod-web-1",
            short_desc="Боевой сервер",
            full_desc="Ubuntu 24.04",
            tags=("host",),
            tags_short_desc={"host": "Linux"},
            tags_full_desc={"host": "Linux"},
            inspected_on=datetime(2026, 12, 18, tzinfo=UTC).date(),
            server_id=server_id,
            install_spec=host_spec.to_install_spec_dict(),
        )

    def _make_verified(operation_id: str, server_id: str) -> dict[str, Any]:
        payload = verified_install_to_dict(
            VerifiedInstallHandoff(
                operation_id=operation_id,
                server_id=server_id,
                manifest_version="v0.4-min",
                server_name="prod-web-1",
                ip="192.0.2.91",
                card_revision=1,
                applied=("host",),
                records_count=1,
                ready_verified=True,
            )
        )
        assert payload is not None
        return payload

    # (a) absent + can_compensate=True + matching (operation_id, server_id) + tx_completed=True -> COMPENSATES!
    eng_a, repo_a, journal_a = make_sqlite_env(tmp_path, "o03_t08_a_match.sqlite")
    try:
        _seed_intent(repo_a, operation_id="op-t08-a", server_id="srv-a", session_id="sess-t08-a")
        inst_a = ScriptedReconcilableInstaller()
        deps_a = AddGraphDeps(
            turn_runner=TurnRunner(make_i06_client([]), get_real_qwen38_gate(), timeout_s=30.0),
            journal=journal_a,
            server_repo=repo_a,
            installer=inst_a,
            transport_credentials=creds,
            commit_hook=lambda _r, _i: (_ for _ in ()).throw(
                StorageUnavailableError("commit failed cleanly after rollback")
            ),
            utc_now=step_utc_clock(),
        )
        add_st_a = _make_admitted_add_state_ready_for_install()
        add_st_a.thread_id = "sess-t08-a"
        out_a = await build_add_graph(deps_a).compile().nodes["save_server"].ainvoke(
            {
                "session_id": "sess-t08-a",
                "operation_id": "op-t08-a",
                "install_operation_id": "op-t08-a",
                "add_state": add_state_to_dict(add_st_a),
                "verified_install": _make_verified("op-t08-a", "srv-a"),
            },
            config={"configurable": {"thread_id": "sess-t08-a"}},
        )
        assert out_a["close_reason"] == "internal_error"
        assert out_a["install_compensated"] is True
        assert len(inst_a.compensate_calls) == 1
        ev_a = journal_a.list_events(scope_kind="session", scope_id="sess-t08-a")
        rec_a = next(e for e in ev_a if e.kind == "add.step" and e.payload["step"] == "commit_reconcile")
        comp_a = next(e for e in ev_a if e.kind == "add.step" and e.payload["step"] == "commit_compensate")
        assert rec_a.payload["tx_completed"] is True
        assert rec_a.payload["intent_present"] is True
        assert rec_a.payload["intent_server_id_matches"] is True
        assert rec_a.payload["intent_operation_id_matches"] is True
        assert comp_a.payload["compensation_executed"] is True
        assert comp_a.payload["compensation_outcome"] == "cleaned"
    finally:
        eng_a.dispose()

    # (b) CRITICAL O-03-T08: absent + can_compensate=True + MISMATCHED intent.server_id -> 0 COMPENSATIONS!
    eng_b, repo_b, journal_b = make_sqlite_env(tmp_path, "o03_t08_b_mismatch.sqlite")
    try:
        _seed_intent(repo_b, operation_id="op-t08-b", server_id="srv-different", session_id="sess-t08-b")
        inst_b = ScriptedReconcilableInstaller()
        deps_b = AddGraphDeps(
            turn_runner=TurnRunner(make_i06_client([]), get_real_qwen38_gate(), timeout_s=30.0),
            journal=journal_b,
            server_repo=repo_b,
            installer=inst_b,
            transport_credentials=creds,
            utc_now=step_utc_clock(),
        )
        add_st_b = _make_admitted_add_state_ready_for_install()
        add_st_b.thread_id = "sess-t08-b"
        out_b = await build_add_graph(deps_b).compile().nodes["save_server"].ainvoke(
            {
                "session_id": "sess-t08-b",
                "operation_id": "op-t08-b",
                "install_operation_id": "op-t08-b",
                "add_state": add_state_to_dict(add_st_b),
                "verified_install": _make_verified("op-t08-b", "srv-expected"),
            },
            config={"configurable": {"thread_id": "sess-t08-b"}},
        )
        assert out_b["close_reason"] == "internal_error"
        assert out_b["install_compensated"] is False
        assert out_b["needs_reconciliation"] is True
        assert inst_b.compensate_calls == []  # ZERO compensations on mismatched server_id!

        ev_b = journal_b.list_events(scope_kind="session", scope_id="sess-t08-b")
        rec_b = next(e for e in ev_b if e.kind == "add.step" and e.payload["step"] == "commit_reconcile")
        assert rec_b.payload["reconcile_status"] == "absent"
        assert rec_b.payload["can_compensate"] is True
        assert rec_b.payload["intent_present"] is True
        assert rec_b.payload["intent_server_id_matches"] is False
        assert rec_b.payload["intent_operation_id_matches"] is True
        assert rec_b.payload["compensation_executed"] is False
        assert rec_b.payload["compensation_outcome"] is None
        assert rec_b.payload["needs_reconciliation"] is True
        assert not any(
            e.kind == "add.step" and e.payload["step"] == "commit_compensate" for e in ev_b
        )
    finally:
        eng_b.dispose()

    # (c) UnsettledCommitTransactionError (tx_completed=False) -> 0 compensations!
    eng_c, repo_c, journal_c = make_sqlite_env(tmp_path, "o03_t08_c_unsettled.sqlite")
    try:
        _seed_intent(repo_c, operation_id="op-t08-c", server_id="srv-c", session_id="sess-t08-c")
        inst_c = ScriptedReconcilableInstaller()
        deps_c = AddGraphDeps(
            turn_runner=TurnRunner(make_i06_client([]), get_real_qwen38_gate(), timeout_s=30.0),
            journal=journal_c,
            server_repo=repo_c,
            installer=inst_c,
            transport_credentials=creds,
            commit_hook=lambda _r, _i: (_ for _ in ()).throw(
                UnsettledCommitTransactionError("SQLite commit still in flight")
            ),
            utc_now=step_utc_clock(),
        )
        add_st_c = _make_admitted_add_state_ready_for_install()
        add_st_c.thread_id = "sess-t08-c"
        out_c = await build_add_graph(deps_c).compile().nodes["save_server"].ainvoke(
            {
                "session_id": "sess-t08-c",
                "operation_id": "op-t08-c",
                "install_operation_id": "op-t08-c",
                "add_state": add_state_to_dict(add_st_c),
                "verified_install": _make_verified("op-t08-c", "srv-c"),
            },
            config={"configurable": {"thread_id": "sess-t08-c"}},
        )
        assert out_c["close_reason"] == "internal_error"
        assert out_c["install_compensated"] is False
        assert inst_c.compensate_calls == []
        ev_c = journal_c.list_events(scope_kind="session", scope_id="sess-t08-c")
        rec_c = next(e for e in ev_c if e.kind == "add.step" and e.payload["step"] == "commit_reconcile")
        assert rec_c.payload["tx_completed"] is False
        assert rec_c.payload["compensation_executed"] is False
        assert rec_c.payload["needs_reconciliation"] is True
    finally:
        eng_c.dispose()

    # (d) Missing intent (intent is None -> ServerNotFoundError) -> 0 compensations!
    eng_d, repo_d, journal_d = make_sqlite_env(tmp_path, "o03_t08_d_missing_intent.sqlite")
    try:
        inst_d = ScriptedReconcilableInstaller()
        deps_d = AddGraphDeps(
            turn_runner=TurnRunner(make_i06_client([]), get_real_qwen38_gate(), timeout_s=30.0),
            journal=journal_d,
            server_repo=repo_d,
            installer=inst_d,
            transport_credentials=creds,
            utc_now=step_utc_clock(),
        )
        add_st_d = _make_admitted_add_state_ready_for_install()
        add_st_d.thread_id = "sess-t08-d"
        out_d = await build_add_graph(deps_d).compile().nodes["save_server"].ainvoke(
            {
                "session_id": "sess-t08-d",
                "operation_id": "op-t08-d",
                "install_operation_id": "op-t08-d",
                "add_state": add_state_to_dict(add_st_d),
                "verified_install": _make_verified("op-t08-d", "srv-d"),
            },
            config={"configurable": {"thread_id": "sess-t08-d"}},
        )
        assert out_d["close_reason"] == "internal_error"
        assert out_d["install_compensated"] is False
        assert inst_d.compensate_calls == []
        ev_d = journal_d.list_events(scope_kind="session", scope_id="sess-t08-d")
        rec_d = next(e for e in ev_d if e.kind == "add.step" and e.payload["step"] == "commit_reconcile")
        assert rec_d.payload["intent_present"] is False
        assert rec_d.payload["intent_server_id_matches"] is False
        assert rec_d.payload["compensation_executed"] is False
        assert rec_d.payload["needs_reconciliation"] is True
        _ = ServerNotFoundError
    finally:
        eng_d.dispose()


# ===========================================================================
# 10. 04.6: In-Memory ReplaySentinelCredentials Guards & Live Rejection
# ===========================================================================


@pytest.mark.asyncio
async def test_04_6_replay_sentinel_allowed_only_on_offline_replay_and_rejected_on_live(
    tmp_path: Path,
) -> None:
    """04.6: ReplaySentinelCredentials passes ONLY with explicit offline replay adapters; strictly fails on live SystemToolkitInstaller, live HostReader, and credentials=None."""
    sentinel = ReplaySentinelCredentials(label="offline_replay_046")
    assert is_replay_sentinel_credentials(sentinel) is True
    assert is_replay_sentinel_credentials(None) is False
    host_spec = build_host_only_manifest()

    # (a) Allowed: explicit offline replay installer + rights_rechecker -> install_toolkit -> save_server -> added!
    eng_ok, repo_ok, journal_ok = make_sqlite_env(tmp_path, "o046_replay_ok.sqlite")
    try:
        offline_installer = PlainNonReconcilableInstaller(
            install_receipt_factory=lambda intent: InstallReceipt(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                outcome="ready",
                applied=("host",),
                records=ready_records_for(host_spec),
            )
        )
        rechecker = _StubRightsRechecker(ok=True)
        deps_ok = AddGraphDeps(
            turn_runner=TurnRunner(make_i06_client([]), get_real_qwen38_gate(), timeout_s=30.0),
            journal=journal_ok,
            server_repo=repo_ok,
            installer=offline_installer,
            transport_credentials=sentinel,
            rights_rechecker=rechecker,
            manifest_spec=host_spec,
            fixed_server_id="srv-replay-ok",
            utc_now=step_utc_clock(),
            is_fixture=True,
            fixture_ref="o046-replay",
        )
        compiled_ok = build_add_graph(deps_ok).compile()
        add_st = _make_admitted_add_state_ready_for_install()
        inst_out = await compiled_ok.nodes["install_toolkit"].ainvoke(
            {
                "session_id": add_st.thread_id,
                "operation_id": "op-replay-ok",
                "add_state": add_state_to_dict(add_st),
                "confirmed_wait_id": "w-card-1",
            },
            config={"configurable": {"thread_id": add_st.thread_id}},
        )
        assert inst_out["next_route"] == "save_server"
        assert len(offline_installer.install_calls) == 1
        assert len(rechecker.calls) == 1

        save_out = await compiled_ok.nodes["save_server"].ainvoke(
            {
                "session_id": add_st.thread_id,
                "operation_id": "op-replay-ok",
                "install_operation_id": "op-replay-ok",
                "add_state": inst_out["add_state"],
                "verified_install": inst_out["verified_install"],
            },
            config={"configurable": {"thread_id": add_st.thread_id}},
        )
        assert save_out["close_reason"] == "added"
        assert len(repo_ok.list_servers_public()) == 1

        # Confirm sentinel placeholder key NEVER appears in journal!
        journal_dump = json.dumps(
            [e.payload for e in journal_ok.list_events(scope_kind="session", scope_id=add_st.thread_id)],
            ensure_ascii=False,
        )
        assert REPLAY_SENTINEL_DB_KEY not in journal_dump
        assert "BEGIN OPENSSH PRIVATE KEY" not in journal_dump
    finally:
        eng_ok.dispose()

    # (b) REJECTED on live SystemToolkitInstaller -> install_precondition -> internal_error!
    eng_live, repo_live, journal_live = make_sqlite_env(tmp_path, "o046_live_installer.sqlite")
    try:
        live_installer = SystemToolkitInstaller(
            known_hosts="192.0.2.91 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey",
        )
        deps_live = AddGraphDeps(
            turn_runner=TurnRunner(make_i06_client([]), get_real_qwen38_gate(), timeout_s=30.0),
            journal=journal_live,
            server_repo=repo_live,
            installer=live_installer,
            transport_credentials=sentinel,
            rights_rechecker=_StubRightsRechecker(ok=True),
            manifest_spec=host_spec,
            utc_now=step_utc_clock(),
        )
        add_st_live = _make_admitted_add_state_ready_for_install()
        out_live = await build_add_graph(deps_live).compile().nodes["install_toolkit"].ainvoke(
            {
                "session_id": add_st_live.thread_id,
                "operation_id": "op-replay-live",
                "add_state": add_state_to_dict(add_st_live),
                "confirmed_wait_id": "w-card-1",
            },
            config={"configurable": {"thread_id": add_st_live.thread_id}},
        )
        assert out_live["close_reason"] == "internal_error"
        assert out_live["install_failure_step"] == "install_precondition"
        evs_live = journal_live.list_events(scope_kind="session", scope_id=add_st_live.thread_id)
        assert any(
            e.kind == "system.error" and e.payload.get("step") == "install_precondition"
            for e in evs_live
        )
    finally:
        eng_live.dispose()

    # (c) REJECTED when offline installer has NO host_reader_factory and NO rights_rechecker (live HostReader path)!
    eng_no_adapter, repo_no_adapter, journal_no_adapter = make_sqlite_env(
        tmp_path, "o046_no_adapter.sqlite"
    )
    try:
        offline_only = PlainNonReconcilableInstaller(
            install_receipt_factory=lambda intent: InstallReceipt(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                outcome="ready",
                records=ready_records_for(host_spec),
            )
        )
        deps_no_adapter = AddGraphDeps(
            turn_runner=TurnRunner(make_i06_client([]), get_real_qwen38_gate(), timeout_s=30.0),
            journal=journal_no_adapter,
            server_repo=repo_no_adapter,
            installer=offline_only,
            transport_credentials=sentinel,
            manifest_spec=host_spec,
            utc_now=step_utc_clock(),
        )
        add_st_na = _make_admitted_add_state_ready_for_install()
        out_na = await build_add_graph(deps_no_adapter).compile().nodes["install_toolkit"].ainvoke(
            {
                "session_id": add_st_na.thread_id,
                "operation_id": "op-replay-na",
                "add_state": add_state_to_dict(add_st_na),
                "confirmed_wait_id": "w-card-1",
            },
            config={"configurable": {"thread_id": add_st_na.thread_id}},
        )
        assert out_na["close_reason"] == "internal_error"
        assert out_na["install_failure_step"] == "install_precondition"
        assert offline_only.install_calls == []
    finally:
        eng_no_adapter.dispose()

    # (d) Production credentials=None STILL strictly fails in BOTH install_toolkit AND save_server!
    eng_none, repo_none, journal_none = make_sqlite_env(tmp_path, "o046_none_creds.sqlite")
    try:
        offline_none = PlainNonReconcilableInstaller(
            install_receipt_factory=lambda intent: InstallReceipt(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                outcome="ready",
                records=ready_records_for(host_spec),
            )
        )
        deps_none = AddGraphDeps(
            turn_runner=TurnRunner(make_i06_client([]), get_real_qwen38_gate(), timeout_s=30.0),
            journal=journal_none,
            server_repo=repo_none,
            installer=offline_none,
            transport_credentials=None,
            rights_rechecker=_StubRightsRechecker(ok=True),
            manifest_spec=host_spec,
            utc_now=step_utc_clock(),
        )
        compiled_none = build_add_graph(deps_none).compile()
        add_st_none = _make_admitted_add_state_ready_for_install()
        out_none_inst = await compiled_none.nodes["install_toolkit"].ainvoke(
            {
                "session_id": add_st_none.thread_id,
                "operation_id": "op-none",
                "add_state": add_state_to_dict(add_st_none),
                "confirmed_wait_id": "w-card-1",
            },
            config={"configurable": {"thread_id": add_st_none.thread_id}},
        )
        assert out_none_inst["close_reason"] == "internal_error"
        assert out_none_inst["install_failure_step"] == "install_precondition"
        assert offline_none.install_calls == []

        out_none_save = await compiled_none.nodes["save_server"].ainvoke(
            {
                "session_id": add_st_none.thread_id,
                "operation_id": "op-none",
                "install_operation_id": "op-none",
                "add_state": add_state_to_dict(add_st_none),
                "verified_install": verified_install_to_dict(
                    VerifiedInstallHandoff(
                        operation_id="op-none",
                        server_id="srv-none",
                        manifest_version="v0.4-min",
                        server_name="prod-web-1",
                        ip="192.0.2.91",
                        card_revision=1,
                        applied=("host",),
                        records_count=1,
                        ready_verified=True,
                    )
                ),
            },
            config={"configurable": {"thread_id": add_st_none.thread_id}},
        )
        assert out_none_save["close_reason"] == "internal_error"
        assert out_none_save["install_failure_step"] == "commit_precondition"
    finally:
        eng_none.dispose()

    # (e) Live Group H guard also rejects ReplaySentinelCredentials directly before any SSH I/O!
    with pytest.raises(ValueError, match="ReplaySentinelCredentials"):
        await HandleExecutor().execute_with_telemetry(
            "host.now_resources",
            {},
            sentinel,  # type: ignore[arg-type]
            HostRuntimeContext(),
        )


# ===========================================================================
# 11. Wave A-14 / O-01-T02 (CP-O1 Finding 4):
#     Strict separation of preflight_operation_id vs install_operation_id
# ===========================================================================


class _PostUP13RuntimeStub:
    """Structural runtime matching post-U-P13 SessionRuntimeContext (with preflight_operation_id)."""

    def __init__(
        self,
        *,
        session_id: str,
        operation_id: str | None,
        preflight_operation_id: str | None,
        server_repo: Any,
        journal: Any,
        installer: Any,
        transport_credentials: Any,
    ) -> None:
        self.session_id = session_id
        self.operation_id = operation_id
        self.preflight_operation_id = preflight_operation_id
        self.server_repo = server_repo
        self.journal = journal
        self.installer = installer
        self.transport_credentials = transport_credentials

    async def emit_status(self, *args: Any, **kwargs: Any) -> int:
        _ = (args, kwargs)
        return 1

    async def emit_message(self, *args: Any, **kwargs: Any) -> tuple[str, int]:
        _ = (args, kwargs)
        return ("msg-1", 1)


class _PreUP13RuntimeStub:
    """Structural runtime matching pre-U-P13 SessionRuntimeContext (NO preflight_operation_id attr)."""

    def __init__(
        self,
        *,
        session_id: str,
        operation_id: str | None,
        server_repo: Any,
        journal: Any,
        installer: Any,
        transport_credentials: Any,
    ) -> None:
        self.session_id = session_id
        self.operation_id = operation_id
        self.server_repo = server_repo
        self.journal = journal
        self.installer = installer
        self.transport_credentials = transport_credentials

    async def emit_status(self, *args: Any, **kwargs: Any) -> int:
        _ = (args, kwargs)
        return 1

    async def emit_message(self, *args: Any, **kwargs: Any) -> tuple[str, int]:
        _ = (args, kwargs)
        return ("msg-1", 1)


def _make_full_add_scripted_client(fixture_ref: str) -> Any:
    """Minimal 2-turn scripted client: inspector submits `host`, curator confirms card."""
    return make_i06_client(
        [
            tool_reply(
                "submit",
                {
                    "full-desc": "Боевой Linux-сервер приложений Ubuntu 24.04.",
                    "tags": ["host"],
                    "tags-full-desc": {"host": "Базовые системные метрики Linux."},
                },
                call_id="c-a14-submit",
            ),
            tool_reply(
                "confirmation",
                {
                    "server-name": "prod-a14-1",
                    "short-desc": "Боевой сервер приложений",
                    "tags-short-desc": {"host": "Linux-хост"},
                },
                call_id="c-a14-confirm",
            ),
        ],
        fixture_ref=fixture_ref,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("source_mode", ["state", "runtime"])
async def test_a14_o01_t02_explicit_separated_preflight_and_install_operation_ids(
    tmp_path: Path,
    source_mode: str,
) -> None:
    """O-01-T02 / A-14 (Case 1): distinct preflight_operation_id & operation_id flow strictly separated across InstallIntent, installer, save_server, and every add.step."""
    engine, repo, journal = make_sqlite_env(tmp_path, f"a14_explicit_{source_mode}.sqlite")
    host_spec = build_host_only_manifest()
    creds = _make_credentials(ip="192.0.2.114", user="stackhand")
    recorded_intents: list[InstallIntent] = []

    def _install_receipt(intent: InstallIntent) -> InstallReceipt:
        recorded_intents.append(intent)
        return InstallReceipt(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            outcome="ready",
            applied=("host",),
            records=ready_records_for(host_spec),
        )

    installer = PlainNonReconcilableInstaller(install_receipt_factory=_install_receipt)
    client = _make_full_add_scripted_client(f"a14-explicit-{source_mode}")

    async def _noop_recheck(*args: Any, **kwargs: Any) -> None:
        _ = (args, kwargs)

    try:
        deps = AddGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0),
            journal=None if source_mode == "runtime" else journal,
            server_repo=None if source_mode == "runtime" else repo,
            installer=None if source_mode == "runtime" else installer,
            transport_credentials=None if source_mode == "runtime" else creds,
            rights_rechecker=_StubRightsRechecker(ok=True),
            recheck_install_rights_handler=_noop_recheck,
            host_reader_factory=lambda _form, _creds: None,  # type: ignore[arg-type,return-value]
            manifest_spec=host_spec,
            fixed_server_id="srv-a14-1",
            utc_now=step_utc_clock(),
            is_fixture=True,
            fixture_ref=f"a14-explicit-{source_mode}",
        )
        graph = compile_add_graph(deps)
        sid = f"sess-a14-explicit-{source_mode}"

        runtime_stub = (
            _PostUP13RuntimeStub(
                session_id=sid,
                operation_id="op-install-1",
                preflight_operation_id="op-preflight-1",
                server_repo=repo,
                journal=journal,
                installer=installer,
                transport_credentials=creds,
            )
            if source_mode == "runtime"
            else None
        )
        cfg: dict[str, Any] = {"configurable": {"thread_id": sid}}
        if runtime_stub is not None:
            cfg["configurable"]["runtime"] = runtime_stub

        initial_state = create_initial_add_state(
            session_id=sid,
            form_ip="192.0.2.114",
            form_user="stackhand",
            form_description="Боевой сервер A-14",
            operation_id="op-install-1" if source_mode == "state" else None,
            preflight_operation_id="op-preflight-1" if source_mode == "state" else None,
        )

        mid_out = await graph.ainvoke(initial_state, config=cfg)
        assert "__interrupt__" in mid_out
        card_wait_id = mid_out["__interrupt__"][0].value["wait_id"]

        final_out = await graph.ainvoke(
            Command(
                resume={
                    "type": "confirm",
                    "wait_id": card_wait_id,
                    "command_id": "cmd-a14-confirm-1",
                }
            ),
            config=cfg,
        )
        client.assert_complete()
        assert final_out["close_reason"] == "added"
        assert final_out["install_operation_id"] == "op-install-1"
        assert final_out["preflight_operation_id"] == "op-preflight-1"

        # InstallIntent & installer.install received exact install_operation_id != preflight_operation_id
        assert len(recorded_intents) == 1
        assert recorded_intents[0].operation_id == "op-install-1"
        intent = repo.get_install_intent("op-install-1")
        assert intent.operation_id == "op-install-1"
        assert intent.server_id == "srv-a14-1"

        # VerifiedInstallHandoff & AddConsentPayload carry distinct IDs
        verified = verified_install_from_dict(final_out["verified_install"])
        assert verified is not None
        assert verified.operation_id == "op-install-1"
        consent = consent_payload_from_dict(final_out["consent_handoff"])
        assert consent is not None
        assert consent.operation_id == "op-install-1"
        assert consent.preflight_operation_id == "op-preflight-1"

        # Committed server row uses install_operation_id (never preflight_operation_id)
        committed_server = repo.get_server_lifecycle_meta("srv-a14-1")
        assert committed_server.operation_id == "op-install-1"

        # Every add.step event in the session records operation_id == "op-install-1"
        # and details["preflight_operation_id"] == "op-preflight-1" (!= operation_id)
        add_steps = [
            e
            for e in journal.list_events(scope_kind="session", scope_id=sid)
            if e.kind == "add.step"
        ]
        step_names = {e.payload.get("step") for e in add_steps}
        assert {"inspection", "recheck_install_rights", "card", "consent", "intent_saved", "recheck_rights", "install", "commit"} <= step_names
        for ev in add_steps:
            assert ev.operation_id == "op-install-1"
            assert ev.payload["operation_id"] == "op-install-1"
            assert ev.payload["preflight_operation_id"] == "op-preflight-1"
            assert ev.payload["preflight_operation_id"] != ev.operation_id
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_a14_o01_t02_colliding_or_missing_operation_id_mints_stable_distinct_install_id(
    tmp_path: Path,
) -> None:
    """O-01-T02 / A-14 (Case 2): colliding operation_id==preflight_operation_id or operation_id=None auto-mints one stable install_operation_id across install_toolkit, save_server, reconcile_commit, and repeated confirm."""
    host_spec = build_host_only_manifest()
    creds = _make_credentials(ip="192.0.2.115", user="stackhand")

    # (a) Colliding operation_id == preflight_operation_id with deterministic operation_id_factory
    eng_a, repo_a, journal_a = make_sqlite_env(tmp_path, "a14_collide_factory.sqlite")
    try:
        recorded_a: list[InstallIntent] = []

        def _receipt_a(intent: InstallIntent) -> InstallReceipt:
            recorded_a.append(intent)
            return InstallReceipt(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                outcome="ready",
                applied=("host",),
                records=ready_records_for(host_spec),
            )

        installer_a = PlainNonReconcilableInstaller(install_receipt_factory=_receipt_a)
        op_factory = ReplaySequenceFactory(["op-install-det-2"], label="a14-op")
        client_a = _make_full_add_scripted_client("a14-collide-factory")

        async def _noop_recheck(*args: Any, **kwargs: Any) -> None:
            _ = (args, kwargs)

        deps_a = AddGraphDeps(
            turn_runner=TurnRunner(client_a, get_real_qwen38_gate(), timeout_s=30.0),
            journal=journal_a,
            server_repo=repo_a,
            installer=installer_a,
            transport_credentials=creds,
            rights_rechecker=_StubRightsRechecker(ok=True),
            recheck_install_rights_handler=_noop_recheck,
            host_reader_factory=lambda _form, _creds: None,  # type: ignore[arg-type,return-value]
            manifest_spec=host_spec,
            fixed_server_id="srv-a14-2a",
            operation_id_factory=op_factory,
            utc_now=step_utc_clock(),
            is_fixture=True,
            fixture_ref="a14-collide-factory",
        )
        graph_a = compile_add_graph(deps_a)
        sid_a = "sess-a14-collide-2a"
        cfg_a = {"configurable": {"thread_id": sid_a}}

        mid_a = await graph_a.ainvoke(
            create_initial_add_state(
                session_id=sid_a,
                form_ip="192.0.2.115",
                form_user="stackhand",
                form_description="Colliding op test",
                operation_id="op-preflight-2",
                preflight_operation_id="op-preflight-2",
            ),
            config=cfg_a,
        )
        card_wait_a = mid_a["__interrupt__"][0].value["wait_id"]
        final_a = await graph_a.ainvoke(
            Command(resume={"type": "confirm", "wait_id": card_wait_a, "command_id": "cmd-a14-2a"}),
            config=cfg_a,
        )
        client_a.assert_complete()
        assert op_factory.remaining == 0
        assert final_a["close_reason"] == "added"
        assert final_a["install_operation_id"] == "op-install-det-2"
        assert final_a["preflight_operation_id"] == "op-preflight-2"
        assert len(recorded_a) == 1
        assert recorded_a[0].operation_id == "op-install-det-2"
        assert repo_a.get_server_lifecycle_meta("srv-a14-2a").operation_id == "op-install-det-2"
        verified_a = verified_install_from_dict(final_a["verified_install"])
        assert verified_a is not None and verified_a.operation_id == "op-install-det-2"
        for ev in journal_a.list_events(scope_kind="session", scope_id=sid_a):
            if ev.kind == "add.step":
                assert ev.operation_id == "op-install-det-2"
                assert ev.payload["operation_id"] == "op-install-det-2"
                assert ev.payload["preflight_operation_id"] == "op-preflight-2"
                assert ev.payload["preflight_operation_id"] != ev.operation_id
    finally:
        eng_a.dispose()

    # (b) operation_id=None with preflight_operation_id="op-preflight-2" and NO factory ->
    # auto-mints op-install-<hex>, stable across install_toolkit -> save_server (including reconcile_commit)
    eng_b, repo_b, journal_b = make_sqlite_env(tmp_path, "a14_missing_op.sqlite")
    try:
        recorded_b: list[InstallIntent] = []

        def _receipt_b(intent: InstallIntent) -> InstallReceipt:
            recorded_b.append(intent)
            return InstallReceipt(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                outcome="ready",
                applied=("host",),
                records=ready_records_for(host_spec),
            )

        installer_b = PlainNonReconcilableInstaller(install_receipt_factory=_receipt_b)
        reconcile_ops: list[str] = []
        real_reconcile = repo_b.reconcile_commit

        def _spy_reconcile(operation_id: str, server_id: str, *, conn_ip: str | None = None) -> Any:
            reconcile_ops.append(operation_id)
            return real_reconcile(operation_id, server_id, conn_ip=conn_ip)

        def _commit_then_raise_lost_response(repo: Any, intent: InstallIntent) -> Any:
            repo.commit_server_from_intent(intent.operation_id, intent.server_id, ready_verified=True)
            raise OSError("simulated lost commit response")

        deps_b = AddGraphDeps(
            turn_runner=TurnRunner(make_i06_client([]), get_real_qwen38_gate(), timeout_s=30.0),
            journal=journal_b,
            server_repo=repo_b,
            installer=installer_b,
            transport_credentials=creds,
            rights_rechecker=_StubRightsRechecker(ok=True),
            manifest_spec=host_spec,
            fixed_server_id="srv-a14-2b",
            commit_hook=_commit_then_raise_lost_response,
            utc_now=step_utc_clock(),
        )
        add_st_b = _make_admitted_add_state_ready_for_install()
        compiled_b = build_add_graph(deps_b).compile()
        install_out_b = await compiled_b.nodes["install_toolkit"].ainvoke(
            {
                "session_id": add_st_b.thread_id,
                "operation_id": None,
                "preflight_operation_id": "op-preflight-2",
                "add_state": add_state_to_dict(add_st_b),
                "confirmed_wait_id": "w-card-b",
            },
            config={"configurable": {"thread_id": add_st_b.thread_id}},
        )
        minted_op = install_out_b["install_operation_id"]
        assert isinstance(minted_op, str) and minted_op.startswith("op-install-")
        assert minted_op != "op-preflight-2"
        assert install_out_b["preflight_operation_id"] == "op-preflight-2"
        assert install_out_b["next_route"] == "save_server"
        assert len(recorded_b) == 1 and recorded_b[0].operation_id == minted_op
        verified_b = verified_install_from_dict(install_out_b["verified_install"])
        assert verified_b is not None and verified_b.operation_id == minted_op

        with patch.object(repo_b, "reconcile_commit", side_effect=_spy_reconcile):
            save_out_b = await compiled_b.nodes["save_server"].ainvoke(
                {
                    "session_id": add_st_b.thread_id,
                    **install_out_b,
                },
                config={"configurable": {"thread_id": add_st_b.thread_id}},
            )
        assert save_out_b["close_reason"] == "added"
        assert save_out_b["install_operation_id"] == minted_op
        assert save_out_b["preflight_operation_id"] == "op-preflight-2"
        assert reconcile_ops == [minted_op]
        assert repo_b.get_server_lifecycle_meta("srv-a14-2b").operation_id == minted_op
        for ev in journal_b.list_events(scope_kind="session", scope_id=add_st_b.thread_id):
            if ev.kind == "add.step":
                assert ev.operation_id == minted_op
                assert ev.payload["operation_id"] == minted_op
                assert ev.payload["preflight_operation_id"] == "op-preflight-2"
                assert ev.payload["preflight_operation_id"] != ev.operation_id
    finally:
        eng_b.dispose()

    # (c) Colliding factory fallback + repeated confirm re-delivery reuses pinned install_operation_id
    eng_c, repo_c, journal_c = make_sqlite_env(tmp_path, "a14_repeat_confirm.sqlite")
    try:
        consents_c: list[AddConsentPayload] = []

        def _capture_consent(payload: AddConsentPayload, _rt: Any) -> ConsentHandoffResult:
            consents_c.append(payload)
            return ConsentHandoffResult(close_reason=None)

        deps_c = AddGraphDeps(
            turn_runner=TurnRunner(make_i06_client([]), get_real_qwen38_gate(), timeout_s=30.0),
            journal=journal_c,
            server_repo=repo_c,
            consent_receiver=_capture_consent,
            operation_id_factory=lambda: "op-preflight-2",  # collides! must fall back to op-install-*
            utc_now=step_utc_clock(),
        )
        add_st_c = _make_admitted_add_state_ready_for_install()
        compiled_c = build_add_graph(deps_c).compile()
        first_c = await compiled_c.nodes["handle_consent"].ainvoke(
            {
                "session_id": add_st_c.thread_id,
                "operation_id": "op-preflight-2",
                "preflight_operation_id": "op-preflight-2",
                "add_state": add_state_to_dict(add_st_c),
                "confirmed_wait_id": "w-card-c",
            },
            config={"configurable": {"thread_id": add_st_c.thread_id}},
        )
        pinned_op = first_c["install_operation_id"]
        assert isinstance(pinned_op, str) and pinned_op.startswith("op-install-")
        assert pinned_op != "op-preflight-2"
        assert first_c["preflight_operation_id"] == "op-preflight-2"

        # Repeated confirm delivery on the pinned state MUST reuse the exact same install_operation_id!
        second_c = await compiled_c.nodes["handle_consent"].ainvoke(
            {
                "session_id": add_st_c.thread_id,
                **first_c,
                "operation_id": "op-preflight-2",  # even if caller passes colliding raw operation_id again
            },
            config={"configurable": {"thread_id": add_st_c.thread_id}},
        )
        assert second_c["install_operation_id"] == pinned_op
        assert len(consents_c) == 2
        assert consents_c[0].operation_id == pinned_op
        assert consents_c[1].operation_id == pinned_op
        assert consents_c[0].preflight_operation_id == "op-preflight-2"
        assert consents_c[1].preflight_operation_id == "op-preflight-2"
    finally:
        eng_c.dispose()

    # (d) Negative security guard: save_server refuses forged VerifiedInstallHandoff with operation_id == preflight_operation_id
    eng_d, repo_d, journal_d = make_sqlite_env(tmp_path, "a14_forged_save.sqlite")
    try:
        deps_d = AddGraphDeps(
            turn_runner=TurnRunner(make_i06_client([]), get_real_qwen38_gate(), timeout_s=30.0),
            journal=journal_d,
            server_repo=repo_d,
            installer=PlainNonReconcilableInstaller(
                install_receipt_factory=lambda intent: InstallReceipt(
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    outcome="ready",
                    records=ready_records_for(host_spec),
                )
            ),
            transport_credentials=creds,
            utc_now=step_utc_clock(),
        )
        add_st_d = _make_admitted_add_state_ready_for_install()
        out_d = await build_add_graph(deps_d).compile().nodes["save_server"].ainvoke(
            {
                "session_id": add_st_d.thread_id,
                "preflight_operation_id": "op-preflight-2",
                "add_state": add_state_to_dict(add_st_d),
                "verified_install": verified_install_to_dict(
                    VerifiedInstallHandoff(
                        operation_id="op-preflight-2",
                        server_id="srv-forged",
                        manifest_version="v0.4-min",
                        server_name="prod-web-1",
                        ip="192.0.2.115",
                        card_revision=1,
                        applied=("host",),
                        records_count=1,
                        ready_verified=True,
                    )
                ),
            },
            config={"configurable": {"thread_id": add_st_d.thread_id}},
        )
        assert out_d["close_reason"] == "internal_error"
        assert out_d["install_failure_step"] == "commit_precondition"
        assert repo_d.list_servers_public() == []
    finally:
        eng_d.dispose()


@pytest.mark.asyncio
async def test_a14_o01_t02_legacy_without_preflight_preserves_install_id_and_never_copies_preflight(
    tmp_path: Path,
) -> None:
    """O-01-T02 / A-14 (Case 3): when preflight_operation_id is None (incl. pre-U-P13 runtime), legacy operation_id is used for install and NEVER copied into preflight_operation_id."""
    engine, repo, journal = make_sqlite_env(tmp_path, "a14_legacy_no_preflight.sqlite")
    host_spec = build_host_only_manifest()
    creds = _make_credentials(ip="192.0.2.116", user="stackhand")
    recorded_intents: list[InstallIntent] = []

    def _receipt_legacy(intent: InstallIntent) -> InstallReceipt:
        recorded_intents.append(intent)
        return InstallReceipt(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            outcome="ready",
            applied=("host",),
            records=ready_records_for(host_spec),
        )

    installer = PlainNonReconcilableInstaller(install_receipt_factory=_receipt_legacy)
    try:
        add_st = _make_admitted_add_state_ready_for_install()
        # Use a pre-U-P13 runtime (has NO preflight_operation_id attribute at all!)
        legacy_runtime = _PreUP13RuntimeStub(
            session_id=add_st.thread_id,
            operation_id="op-legacy-1",
            server_repo=repo,
            journal=journal,
            installer=installer,
            transport_credentials=creds,
        )
        deps = AddGraphDeps(
            turn_runner=TurnRunner(make_i06_client([]), get_real_qwen38_gate(), timeout_s=30.0),
            rights_rechecker=_StubRightsRechecker(ok=True),
            manifest_spec=host_spec,
            fixed_server_id="srv-a14-legacy",
            utc_now=step_utc_clock(),
        )
        compiled = build_add_graph(deps).compile()
        install_out = await compiled.nodes["install_toolkit"].ainvoke(
            {
                "session_id": add_st.thread_id,
                "operation_id": "op-legacy-1",
                "add_state": add_state_to_dict(add_st),
                "confirmed_wait_id": "w-card-legacy",
            },
            config={
                "configurable": {
                    "thread_id": add_st.thread_id,
                    "runtime": legacy_runtime,
                }
            },
        )
        assert install_out["next_route"] == "save_server"
        assert install_out["install_operation_id"] == "op-legacy-1"
        assert install_out["preflight_operation_id"] is None
        consent = consent_payload_from_dict(install_out["consent_handoff"])
        assert consent is not None
        assert consent.operation_id == "op-legacy-1"
        assert consent.preflight_operation_id is None

        save_out = await compiled.nodes["save_server"].ainvoke(
            {
                "session_id": add_st.thread_id,
                **install_out,
            },
            config={
                "configurable": {
                    "thread_id": add_st.thread_id,
                    "runtime": legacy_runtime,
                }
            },
        )
        assert save_out["close_reason"] == "added"
        assert save_out["install_operation_id"] == "op-legacy-1"
        assert save_out["preflight_operation_id"] is None
        assert len(recorded_intents) == 1 and recorded_intents[0].operation_id == "op-legacy-1"
        assert repo.get_server_lifecycle_meta("srv-a14-legacy").operation_id == "op-legacy-1"

        add_steps = [
            e
            for e in journal.list_events(scope_kind="session", scope_id=add_st.thread_id)
            if e.kind == "add.step"
        ]
        assert len(add_steps) >= 5
        for ev in add_steps:
            assert ev.operation_id == "op-legacy-1"
            assert ev.payload["operation_id"] == "op-legacy-1"
            assert ev.payload["preflight_operation_id"] is None
    finally:
        engine.dispose()

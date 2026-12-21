"""CP-O1 Cross-Group 35-Check Integration & Acceptance Suite (O-01..O-03 + Live Stand Hook).

Exercises the REAL integrated cross-group stack end-to-end:
- Group U (`stackhand.app`): `JournalStore`, `TelemetryRecorder`, `SessionManager`,
  `LangGraphSessionRunner`, `create_app`, `ServerRepository`, `ServerDeletionService`,
  `validate_install_receipt`, `open_independent_session`, `lookup_trace`, `compute_sli_report`,
  `compute_resource_stats`, `export_observations_bundle`.
- Group A (`stackhand.agents`): `build_work_graph`, `build_add_graph`, `local_agent`,
  `execute_role_turn`, `begin_role_turn`, `adispatch_turn`, `LocalHandleDispatcher`,
  `InspectorHandleDispatcher`, `JournalStoreRoleTurnEventSink`, `JournalStoreDispatchSink`.
- Group H (`stackhand.handles`): `HandleExecutor`, `HostReader`, `CATALOG` (all 36 handles),
  `HandleTelemetryMeta`, `H15AcceptanceLedger`, `web_errors`, `host_volumes_usage`,
  `host_log_excerpt`, `web_access_excerpt`, `docker_log_excerpt`.
- Group I (`stackhand.inference`): `TurnRunner`, `OllamaAttempt`, `ScriptedAttemptClient`,
  `JournalStoreTurnObserver`, `ContextBudgetGate`, `build_exact_token_control_input`,
  `RunBuildIdentity`, `compute_attempt_gpu_cost_usd`, `compute_gpu_cost`.
- Group O (`stackhand.observability`): `contracts`, `safe_log`, `openinference`, `pointer`,
  `phoenix`, `ttft`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import logging.config as logging_config
import math
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, TypedDict, cast
from unittest.mock import patch

import httpx
import langsmith
import pytest
import pytest_socket
from hypothesis import example, given, settings
from hypothesis import strategies as st
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import SecretStr
from sqlalchemy import delete, text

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
)
from pytests.handles._ssh_fixture import FixtureHost
from pytests.inference.fixtures import WireRecorder, local_agent_input, ollama_envelope
from pytests.observability._cp_o1_fixtures import (
    CANON_SSH_KEY,
    CANON_WORK_WINDOW_1,
    CANON_WORK_WINDOW_2,
    ControllableMonotonicClock,
    GateToolkitInstaller,
    ScriptedPreflightChecker,
    StaticGpuSampler,
    StaticRemover,
    StepScenarioClock,
    assert_span_tree_parity,
    build_h15_ledger_for_36,
    cov_record,
    event_record,
    make_mock_phoenix_transport,
    serialize_spans_for_leak_scan,
    to_jsonl,
    unix_ts,
    wait_for_snapshot,
)
from stackhand.agents import (
    ActionExecutionRequest,
    AddGraphDeps,
    AddGraphState,
    FixtureHandleOverride,
    InspectorFormProjection,
    InspectorHandleDispatcher,
    JournalStoreDispatchSink,
    JournalStoreRoleTurnEventSink,
    LocalAgentRunState,
    LocalHandleDispatcher,
    OrchestratorQuotas,
    SessionBudgetRegistry,
    TurnMetadata,
    WorkGraphDeps,
    WorkGraphState,
    add_state_to_dict,
    adispatch_turn,
    assemble_model_input,
    begin_role_turn,
    build_add_graph,
    build_tools,
    build_work_graph,
    execute_role_turn,
    load_role_prompt,
)
from stackhand.agents.add_graph import VerifiedInstallHandoff, verified_install_to_dict
from stackhand.agents.observability import build_safe_tool_input, build_safe_tool_output
from stackhand.agents.state import InspectorArtifact, LocalAgentServerProjection
from stackhand.app.api import create_app
from stackhand.app.config import (
    AppRuntimeConfig,
    build_client_config,
    build_uvicorn_log_config,
    close_logger_handlers,
    configure_json_file_logger,
)
from stackhand.app.db import create_schema, create_sqlite_engine, ensure_schema, open_independent_session
from stackhand.app.graph_adapter import (
    AddScriptConfig,
    InstallReceipt,
    LangGraphSessionRunner,
    PreflightCheckResult,
    ServerRemovalResult,
    WorkScriptStep,
    build_scripted_add_graph,
    build_scripted_work_graph,
)
from stackhand.app.install import (
    RightsRecheckResult,
    UnsettledCommitTransactionError,
    validate_install_receipt,
)
from stackhand.app.journal import (
    INTERNAL_ERROR_USER_MESSAGE,
    EventConflictError,
    JournalStore,
    ModelDispatchValidationRow,
    ReplayNotFoundError,
    RequestWaitRow,
)
from stackhand.app.metrics import compute_resource_stats, compute_sli_report
from stackhand.app.removal import ServerDeletionService
from stackhand.app.replay import BuildIdentity, ManifestIdentity, export_observations_bundle
from stackhand.app.schemas import (
    CreateSessionRequest,
    PromptInput,
    ReplyInput,
    SessionInputRequest,
    StopInput,
)
from stackhand.app.servers import (
    InstallIntent,
    ServerRepository,
    StorageUnavailableError,
    TransportCredentials,
)
from stackhand.app.sessions import SessionManager
from stackhand.app.telemetry import TelemetryRecorder, lookup_trace
from stackhand.eval.acceptance_h15 import HandleVerificationEntry
from stackhand.handles import (
    CATALOG,
    Arguments,
    HandleError,
    HandleExecutor,
    HostReader,
    HostRuntimeContext,
    Observation,
    Window,
    available,
)
from stackhand.handles.ssh import Connection
from stackhand.handles.telemetry import (
    HandleExecutionOutcome,
    classify_tool_class,
)
from stackhand.inference import (
    DEFAULT_GPU_HOURLY_RATE_USD,
    DEFAULT_GPU_RATE_SOURCE,
    GPU_MEASUREMENT_SOURCE,
    QWEN38_27B_PROFILE,
    ContextBudgetGate,
    Failure,
    JournalStoreTurnObserver,
    ModelInput,
    NotSent,
    OllamaAttempt,
    Reply,
    RunBuildIdentity,
    ScriptedAttemptClient,
    ScriptedProvenance,
    ScriptedStep,
    SessionCallBudget,
    TurnContext,
    TurnRunner,
    build_exact_token_control_input,
    compute_attempt_gpu_cost_usd,
    compute_gpu_cost,
    hash_prompt_instruction,
    load_journal_events,
    make_scripted_raw_reply,
    make_scripted_tool_reply,
)
from stackhand.observability.contracts import (
    TTFT_CANONICAL_CLOCK,
    TTFT_CANONICAL_MEASURER,
    TTFT_HEADER_ATTEMPT_ID,
    TTFT_HEADER_CLOCK,
    TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS,
    TTFT_HEADER_MEASURER,
    TTFT_HEADER_START_MONOTONIC_NS,
    SpanTriple,
)
from stackhand.observability.phoenix import fetch_phoenix_trace_spans, verify_span_tree
from stackhand.observability.pointer import resolve_evidence_pointer, verify_evidence_value

TEST_MODEL_CONFIG = QWEN38_27B_PROFILE.to_model_config(seed=42)
DEFAULT_PROMPT_DT: str = "2026-10-27T10:00:00Z"


class _StubRightsRechecker:
    """Minimal RightsRechecker double for add_graph install_toolkit tests."""

    def __init__(self, *, ok: bool = True) -> None:
        self._ok = ok

    async def recheck(
        self,
        credentials: Any,
        supported_tags: Sequence[str],
        *,
        timeout_s: float = 30.0,
    ) -> RightsRecheckResult:
        _ = (credentials, timeout_s)
        return RightsRecheckResult(
            ok=self._ok,
            detail="" if self._ok else "Недостаточно прав.",
            code=None if self._ok else "insufficient_privileges",
        )


def _make_admitted_add_state(
    *,
    session_id: str = "sess-add-state",
    tags: tuple[str, ...] = ("host",),
) -> AddGraphState:
    form = InspectorFormProjection(
        conn_ip="192.0.2.91",
        conn_user="stackhand",
        description="Тестовый сервер",
    )
    st_obj = AddGraphState.from_admitted_form(
        thread_id=session_id,
        form=form,
        checklist="check host",
        others=(),
    )
    artifact = InspectorArtifact(
        full_desc="Ubuntu 24.04 Linux server inspected.",
        tags=tags,
        tags_full_desc={t: f"Findings for {t}." for t in tags},
        submit_call_id="c-submit-1",
    )
    st_obj.handoff_to_curator(artifact, others=())
    st_obj.set_current_card(
        {
            "server-name": "prod-web-1",
            "short-desc": "Боевой сервер",
            "tags-short-desc": {t: f"Кратко {t}" for t in tags},
        }
    )
    st_obj.curator_quotas.shown_cards = 1
    st_obj.curator_quotas.confirmation_remaining = 2
    return st_obj


# ===========================================================================
# SECTION A — O-01 (O-01-T01 .. O-01-T09)
# ===========================================================================


@pytest.mark.asyncio
async def test_o01_t01_two_prompts_one_session_waits_clock_split_and_lost_wait_boundary(
    tmp_path: Path,
) -> None:
    """O-01-T01: Real SessionManager + work_graph + JournalStore + TelemetryRecorder dual clocks & wait loss."""
    db_file = tmp_path / "cp_o01_t01.sqlite"
    log_file = tmp_path / "cp_o01_t01.jsonl"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    repo = ServerRepository(engine)
    scenario_clock = StepScenarioClock(datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC), step_s=1)
    mono_clock = ControllableMonotonicClock(initial_ns=50_000_000_000)
    logger = configure_json_file_logger(log_file, logger_name="stackhand.cp_o1.o01_t01", env="eval")
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(
        engine,
        env="eval",
        fallback_logger=logger,
        event_logger=logger,
        telemetry=telemetry,
        monotonic_ns_fn=mono_clock,
    )

    wall_before = datetime.now(UTC) - timedelta(seconds=2)

    client = make_i06_client(
        [
            tool_reply("ask-user", {"question": "Какой именно хост проверить?"}, call_id="c-ask-1"),
            tool_reply("answer-user", {"text": "На web-1 нагрузка в норме."}, call_id="c-ans-1"),
            tool_reply(
                "reject", {"text": "Недостаточно полномочий для внесения изменений."}, call_id="c-rej-2"
            ),
        ],
        fixture_ref="cp-o1-o01-t01",
    )
    turn_runner = TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0)
    deps = WorkGraphDeps(
        turn_runner=turn_runner,
        server_repo=repo,
        journal=journal,
        utc_now=scenario_clock,
        env="eval",
        is_fixture=True,
        fixture_ref="cp-o1-o01-t01",
    )
    runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
    mgr = SessionManager(
        server_repo=repo,
        journal=journal,
        runner=runner,
        clock_fn=scenario_clock,
        clock_source="scenario_clock",
    )

    try:
        # 1. Open empty work chat -> ZERO requests created!
        created = await mgr.create_session(CreateSessionRequest(command_id="o01-t01-open", mode="work"))
        sid = created.session_id
        assert journal.list_request_records(session_id=sid) == []

        snap0 = await mgr.get_snapshot(sid)
        assert snap0.pending is not None and snap0.pending.kind == "prompt"

        # 2. Prompt 1 -> clarification (ask-user) -> SSE subscribe + disconnect -> 4s wait -> reply -> 10s total answer
        await mgr.submit_input(
            sid,
            SessionInputRequest(
                command_id="o01-t01-p1",
                input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Проверь нагрузку"),
            ),
        )
        # Advance 3s before question arrives
        mono_clock.advance_s(3.0)
        await mgr.wait_for_background_step(sid)
        snap_q = await mgr.get_snapshot(sid)
        assert snap_q.pending is not None and snap_q.pending.kind == "question"
        q_wait_id = snap_q.pending.id

        # Simulate SSE subscribe and mid-wait client disconnect (session MUST stay alive under same root)
        _, sse_queue = await mgr.subscribe_events(sid, after_cursor=0)
        assert sse_queue is not None
        await mgr.unsubscribe_events(sid, sse_queue)

        # Advance 4s during user clarification wait
        mono_clock.advance_s(4.0)
        await mgr.submit_input(
            sid,
            SessionInputRequest(
                command_id="o01-t01-r1",
                input=ReplyInput(kind="reply", wait_id=q_wait_id, text="web-1"),
            ),
        )
        # Advance remaining 3s before answer completion -> total duration = 3 + 4 + 3 = 10s!
        mono_clock.advance_s(3.0)
        await mgr.wait_for_background_step(sid)
        snap_ans = await mgr.get_snapshot(sid)
        assert snap_ans.pending is not None and snap_ans.pending.kind == "prompt"

        # 3. Inter-prompt idle pause (30s) -> must NOT count toward Prompt 1 or Prompt 2!
        mono_clock.advance_s(30.0)

        # 4. Prompt 2 -> refusal (reject)
        await mgr.submit_input(
            sid,
            SessionInputRequest(
                command_id="o01-t01-p2",
                input=PromptInput(kind="prompt", wait_id=snap_ans.pending.id, text="Перезапусти nginx"),
            ),
        )
        mono_clock.advance_s(2.0)
        await mgr.wait_for_background_step(sid)

        client.assert_complete()
        wall_after = datetime.now(UTC) + timedelta(seconds=2)

        # Verify 2 distinct roots in 1 session
        reqs = journal.list_request_records(session_id=sid)
        assert len(reqs) == 2
        req1, req2 = reqs[0], reqs[1]
        assert req1.request_id != req2.request_id
        assert req1.trace_id != req2.trace_id
        assert req1.session_id == req2.session_id == sid
        assert req1.outcome == "answered"
        assert req2.outcome == "answered"
        assert req1.duration_ns == 10_000_000_000
        assert req1.wait_ns == 4_000_000_000
        assert req1.wait_reason is None
        assert req2.duration_ns == 2_000_000_000
        assert req2.wait_ns == 0

        # Lookup by root 1 excludes prompt 2 and inter-prompt pause
        close_logger_handlers(logger)
        rep1 = lookup_trace(req1.trace_id, engine=engine, log_files=[log_file])
        assert rep1.complete is True
        assert rep1.correlation_status == "correlated"
        evs_r1 = journal.list_events_by_request_id(req1.request_id)
        evs_r2 = journal.list_events_by_request_id(req2.request_id)
        assert set(rep1.sqlite_event_ids) == {e.event_id for e in evs_r1}
        assert set(rep1.sqlite_event_ids).isdisjoint({e.event_id for e in evs_r2})

        # Verify scenario ts preserved while observed_at_utc falls inside real UTC observation window!
        for ev in evs_r1:
            assert ev.observed_at_utc is not None
            obs_dt = datetime.fromisoformat(ev.observed_at_utc)
            assert wall_before <= obs_dt <= wall_after
            if ev.clock_source == "scenario_clock":
                assert ev.ts.startswith("2026-10-27T10:00:")

        # Verify exact span tree parity for BOTH roots
        spans = list(exporter.get_finished_spans())
        assert_span_tree_parity(journal, spans, trace_id=req1.trace_id)
        assert_span_tree_parity(journal, spans, trace_id=req2.trace_id)

        # Delete wait boundary row in request_waits -> ONLY wait_ns becomes None (wait_boundary_lost), duration_ns stays 10s!
        with engine.begin() as conn:
            conn.execute(delete(RequestWaitRow).where(RequestWaitRow.request_id == req1.request_id))
        rechecked = journal.get_request_record(req1.request_id)
        assert rechecked is not None
        assert rechecked.duration_ns == 10_000_000_000
        assert rechecked.duration_reason is None
        assert rechecked.wait_ns is None
        assert rechecked.wait_reason == "wait_boundary_lost"
    finally:
        await mgr.shutdown()
        telemetry.shutdown()
        close_logger_handlers(logger)
        engine.dispose()


@pytest.mark.asyncio
async def test_o01_t02_add_preflight_rejection_success_single_root_stop_409_and_delete_scope(
    tmp_path: Path,
) -> None:
    """O-01-T02: Failed preflight (op scope, 0 sessions), add single root + preflight_operation_id != install op_id, Stop 409, delete scope."""
    db_file = tmp_path / "cp_o01_t02.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    repo = ServerRepository(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)

    pf_checker = ScriptedPreflightChecker(
        [
            PreflightCheckResult(ok=False, code="ssh_unreachable", message="Хост недоступен."),
            PreflightCheckResult(ok=True, applicable_profiles=("host",)),
        ]
    )
    entered_install = asyncio.Event()
    release_install = asyncio.Event()
    installer = GateToolkitInstaller(entered_install, release_install)
    remover = StaticRemover()

    async with FixtureHost() as host:
        configure_inspection_host(host)
        allow_install_profiles(host, ("host",))
        client_i = make_a05_client(
            [
                tool_reply(
                    "submit",
                    {
                        "full-desc": "Ubuntu 24.04 Linux host inspected cleanly.",
                        "tags": ["host"],
                        "tags-full-desc": {"host": "Ubuntu 24.04 x86_64"},
                    },
                    call_id="c-t02-sub",
                ),
                tool_reply(
                    "confirmation",
                    {
                        "server-name": "srv-t02-rev1",
                        "short-desc": "Сервер T02 rev1",
                        "tags-short-desc": {"host": "Ubuntu Linux"},
                    },
                    call_id="c-t02-c1",
                ),
                tool_reply(
                    "confirmation",
                    {
                        "server-name": "srv-t02-final",
                        "short-desc": "Сервер T02 final",
                        "tags-short-desc": {"host": "Ubuntu Linux"},
                    },
                    call_id="c-t02-c2",
                ),
            ],
            fixture_ref="cp-o1-o01-t02",
        )
        add_deps = AddGraphDeps(
            turn_runner=TurnRunner(client_i, get_real_qwen38_gate(), timeout_s=30.0),
            server_repo=repo,
            journal=journal,
            installer=installer,
            rights_rechecker=_StubRightsRechecker(ok=True),
            connection_factory=make_add_connection_factory(host),
            fixed_server_id="srv-cp-o01-t02",
            utc_now=step_utc_clock(),
            env="eval",
            is_fixture=True,
            fixture_ref="cp-o1-o01-t02",
        )
        runner = LangGraphSessionRunner(add_graph=build_add_graph(add_deps))
        app = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            runner=runner,
            preflight_checker=pf_checker,
            installer=installer,
            server_remover=remover,
            env="eval",
            telemetry=telemetry,
        )

        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as http:
                form_body = {
                    "conn-ip": "192.0.2.52",
                    "conn-user": host.allowed_user,
                    "conn-ssh-key": host.user_key.export_private_key().decode("utf-8"),
                    "description": "Боевой сервер T02",
                }
                # 1. Form rejection -> 422, operation scope, ZERO sessions
                r_fail = await http.post("/servers/preflight", json=form_body)
                assert r_fail.status_code == 422
                assert (await http.get("/sessions")).json() == {"active_session_id": None, "sessions": []}
                pf_reqs = journal.list_request_records(scope_kind="operation")
                assert len(pf_reqs) == 1
                assert pf_reqs[0].request_kind == "preflight"
                assert pf_reqs[0].outcome == "failed"

                # 2. Successful preflight -> 200
                r_ok = await http.post("/servers/preflight", json=form_body)
                assert r_ok.status_code == 200
                adm_id = r_ok.json()["admission_id"]
                pf_ok_op_id = r_ok.json()["operation_id"]

                # 3. Create add session -> single root across remark + double confirm
                r_add = await http.post(
                    "/sessions",
                    json={"mode": "add", "command_id": "cp-t02-add-open", "admission_id": adm_id},
                )
                assert r_add.status_code == 200
                sid = r_add.json()["session_id"]

                snap_c1 = await wait_for_snapshot(
                    http, sid, lambda s: s["pending"] and s["pending"]["kind"] == "card"
                )
                c1_wid = snap_c1["pending"]["id"]

                # Remark -> revision 2
                r_rem = await http.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": "cp-t02-rem",
                        "input": {"kind": "remark", "wait_id": c1_wid, "text": "Измени имя на final"},
                    },
                )
                assert r_rem.status_code == 200
                snap_c2 = await wait_for_snapshot(
                    http,
                    sid,
                    lambda s: (
                        s["pending"] and s["pending"]["kind"] == "card" and s["pending"]["id"] != c1_wid
                    ),
                )
                c2_wid = snap_c2["pending"]["id"]

                # Double confirm with same command_id -> single install start
                r_conf1 = await http.post(
                    f"/sessions/{sid}/input",
                    json={"command_id": "cp-t02-conf", "input": {"kind": "confirm", "wait_id": c2_wid}},
                )
                assert r_conf1.status_code == 200
                await asyncio.wait_for(entered_install.wait(), timeout=5.0)

                r_conf2 = await http.post(
                    f"/sessions/{sid}/input",
                    json={"command_id": "cp-t02-conf", "input": {"kind": "confirm", "wait_id": c2_wid}},
                )
                assert r_conf2.status_code == 200
                assert r_conf2.json() == r_conf1.json()

                # Stop during protected phase -> HTTP 409!
                r_stop = await http.post(
                    f"/sessions/{sid}/input",
                    json={"command_id": "cp-t02-stop", "input": {"kind": "stop"}},
                )
                assert r_stop.status_code == 409
                assert r_stop.json()["code"] == "protected_phase"

                release_install.set()
                snap_done = await wait_for_snapshot(http, sid, lambda s: s["closed"] is not None)
                assert snap_done["closed"]["reason"] == "added"
                assert len(installer.calls) == 1
                install_op_id, installed_server_id = installer.calls[0]
                assert installed_server_id == "srv-cp-o01-t02"

                # Single add root, linked by preflight_operation_id AND distinct from install operation_id!
                add_reqs = journal.list_request_records(session_id=sid)
                assert len(add_reqs) == 1
                add_req = add_reqs[0]
                assert add_req.request_kind == "add_session"
                assert add_req.preflight_operation_id == pf_ok_op_id
                assert install_op_id != pf_ok_op_id, (
                    f"O-01-T02/OD-002 violation: install operation_id ({install_op_id!r}) "
                    f"must be distinct from preflight_operation_id ({pf_ok_op_id!r})"
                )
                add_evs = journal.list_events(scope_kind="session", scope_id=sid)
                assert all(e.request_id == add_req.request_id for e in add_evs)
                assert all(e.trace_id == add_req.trace_id for e in add_evs)
                assert_span_tree_parity(
                    journal, list(exporter.get_finished_spans()), trace_id=add_req.trace_id
                )

                # Server deletion -> standalone operation scope outside chat
                r_del = await http.delete(f"/servers/{installed_server_id}")
                assert r_del.status_code == 200
                del_reqs = [
                    r
                    for r in journal.list_request_records(scope_kind="operation")
                    if r.request_kind == "delete"
                ]
                assert len(del_reqs) == 1
                assert del_reqs[0].session_id is None
                assert del_reqs[0].trace_id != add_req.trace_id
                assert del_reqs[0].outcome == "cleaned"
        finally:
            await app.state.services.session_manager.shutdown()
            telemetry.shutdown()
            engine.dispose()


@pytest.mark.asyncio
async def test_o01_t03_idempotent_command_concurrent_start_and_conflict_on_data_or_ts_change(
    tmp_path: Path,
) -> None:
    """O-01-T03: Command idempotency, concurrent duplicate start without explicit ts, duplicate finish, and conflict on mutated data or explicit ts."""
    db_file = tmp_path / "cp_o01_t03.sqlite"
    log_file = tmp_path / "cp_o01_t03.jsonl"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    repo = ServerRepository(engine)
    logger = configure_json_file_logger(log_file, logger_name="stackhand.cp_o1.o01_t03", env="eval")
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(
        engine,
        env="eval",
        fallback_logger=logger,
        event_logger=logger,
        telemetry=telemetry,
    )
    mgr = SessionManager(
        server_repo=repo,
        journal=journal,
        runner=LangGraphSessionRunner(
            work_graph=build_scripted_work_graph((WorkScriptStep(action="reply_wait_prompt", text="Ок"),))
        ),
    )

    try:
        # 1. Repeat accepted create_session command -> identical receipt
        rec1 = await mgr.create_session(CreateSessionRequest(command_id="cp-t03-cmd-open", mode="work"))
        rec2 = await mgr.create_session(CreateSessionRequest(command_id="cp-t03-cmd-open", mode="work"))
        assert rec1.model_dump() == rec2.model_dump()
        sid = rec1.session_id

        req = journal.start_request(scope_kind="session", scope_id=sid, request_kind="work_prompt")

        # 2. Deliver tool.started WITHOUT explicit ts twice CONCURRENTLY across threads
        def _send_start() -> Any:
            return journal.record_tool_started(
                sid,
                call_id="c-conc-1",
                name="host.now_resources",
                args={"scope": "host"},
                tool_class="handle_b",
                safe_input={"tool": "host.now_resources", "tool_class": "handle_b"},
                event_id="evt-t03-start-1",
                ts=None,
                parent_context=req.telemetry_parent,
            )

        p_a, p_b = await asyncio.gather(
            asyncio.to_thread(_send_start),
            asyncio.to_thread(_send_start),
        )
        assert p_a.seq == p_b.seq
        assert p_a.observed_at_utc == p_b.observed_at_utc
        assert p_a.span_id == p_b.span_id
        assert sorted([p_a.deduplicated, p_b.deduplicated]) == [False, True]

        # 3. Deliver tool.finished twice -> original seq & observed_at_utc, 1 span
        obs_wire = {
            "observed_at": "2026-10-27T10:00:00Z",
            "data": [{"cpu_pct": 12}],
            "warnings": [],
            "truncated": False,
        }
        fin1 = journal.record_tool_finished(
            sid,
            call_id="c-conc-1",
            name="host.now_resources",
            args={"scope": "host"},
            outcome="ok",
            result=obs_wire,
            tool_class="handle_b",
            safe_output={"tool": "host.now_resources", "outcome": "ok"},
            event_id="evt-t03-fin-1",
            ts="2026-10-27T10:00:05Z",
            parent_context=req.telemetry_parent,
        )
        fin2 = journal.record_tool_finished(
            sid,
            call_id="c-conc-1",
            name="host.now_resources",
            args={"scope": "host"},
            outcome="ok",
            result=obs_wire,
            tool_class="handle_b",
            safe_output={"tool": "host.now_resources", "outcome": "ok"},
            event_id="evt-t03-fin-1",
            ts="2026-10-27T10:00:05Z",
            parent_context=req.telemetry_parent,
        )
        assert fin1.deduplicated is False and fin2.deduplicated is True
        assert fin2.seq == fin1.seq
        assert fin2.observed_at_utc == fin1.observed_at_utc

        # 4. Same event_id with mutated payload -> EventConflictError, original row immutable
        with pytest.raises(EventConflictError):
            journal.record_tool_started(
                sid,
                call_id="c-conc-1",
                name="host.now_resources",
                args={"scope": "MUTATED"},
                tool_class="handle_b",
                event_id="evt-t03-start-1",
                ts=None,
                parent_context=req.telemetry_parent,
            )

        # 5. Same event_id with mutated explicit ts -> EventConflictError, original row immutable
        with pytest.raises(EventConflictError):
            journal.record_tool_finished(
                sid,
                call_id="c-conc-1",
                name="host.now_resources",
                args={"scope": "host"},
                outcome="ok",
                result=obs_wire,
                tool_class="handle_b",
                safe_output={"tool": "host.now_resources", "outcome": "ok"},
                event_id="evt-t03-fin-1",
                ts="2026-10-27T10:09:59Z",
                parent_context=req.telemetry_parent,
            )

        orig_start = journal.get_event("evt-t03-start-1")
        orig_fin = journal.get_event("evt-t03-fin-1")
        assert orig_start.payload["args"] == {"scope": "host"}
        assert orig_fin.ts == "2026-10-27T10:00:05.000000Z"

        journal.finish_request(req.request_id, outcome="answered")
        close_logger_handlers(logger)

        # 1 OTel TOOL span for c-conc-1, 1 primary JSON log line per unique event_id!
        tool_spans = [
            s for s in exporter.get_finished_spans() if s.name == "stackhand.tool.host.now_resources"
        ]
        assert len(tool_spans) == 1

        log_rows = [json.loads(ln) for ln in log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        start_logs = [ln for ln in log_rows if ln.get("event_id") == "evt-t03-start-1"]
        fin_logs = [ln for ln in log_rows if ln.get("event_id") == "evt-t03-fin-1"]
        assert len(start_logs) == 1
        assert len(fin_logs) == 1
    finally:
        await mgr.shutdown()
        telemetry.shutdown()
        close_logger_handlers(logger)
        engine.dispose()


def test_o01_t04_eval_span_tree_two_attempts_same_call_id_two_runs_and_01c_proxy_firewall(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """O-01-T04: Foreign ambient span isolation, 2 attempts + same call_id across 2 runs, and BOTH 01c Phoenix paths proxy/header firewall."""
    db_file = tmp_path / "cp_o01_t04.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)

    # Create a foreign ambient OTel span to prove Stackhand detaches root with explicit Context()
    foreign_provider = TracerProvider()
    foreign_tracer = foreign_provider.get_tracer("foreign.ambient")

    try:
        journal.open_session("sess-t04", mode="work")
        with foreign_tracer.start_as_current_span("foreign.http.request") as foreign_span:
            foreign_trace_id = f"{foreign_span.get_span_context().trace_id:032x}"
            req = journal.start_request(scope_kind="session", scope_id="sess-t04", request_kind="work_prompt")
            assert req.trace_id != foreign_trace_id

            # Turn 1 with 2 model attempts under ONE model_call_id
            journal.record_turn_started(
                "session",
                "sess-t04",
                role="orchestrator",
                turn_id="turn-1",
                parent_context=req.telemetry_parent,
            )
            for att_no, status in ((1, "network_error"), (2, "ok")):
                journal.record_model_started(
                    "sess-t04",
                    role="orchestrator",
                    turn_id="turn-1",
                    model_call_id="mc-shared",
                    attempt_no=att_no,
                    model_input={"messages": []},
                    sent_http_json={"model": "stackhand-qwen38-27b:q8"},
                    model="stackhand-qwen38-27b:q8",
                    parent_context=req.telemetry_parent,
                )
                journal.record_model_finished(
                    "sess-t04",
                    role="orchestrator",
                    turn_id="turn-1",
                    model_call_id="mc-shared",
                    attempt_no=att_no,
                    status=status,
                    elapsed_ns=500_000,
                    expected_tool=True,
                    format_valid=True if status == "ok" else None,
                    parent_context=req.telemetry_parent,
                )

            # Two distinct agent runs sharing IDENTICAL call_id="shared-call-id"
            obs_wire = {
                "observed_at": "2026-10-27T10:00:00Z",
                "data": [{"ok": True}],
                "warnings": [],
                "truncated": False,
            }
            for idx, (del_cid, run_id) in enumerate((("c-del-1", "run-1"), ("c-del-2", "run-2")), start=1):
                journal.record_tool_started(
                    "sess-t04",
                    call_id=del_cid,
                    name="delegate",
                    args={"server-name": f"srv-{idx}", "prompt": "check"},
                    role="orchestrator",
                    turn_id="turn-1",
                    tool_class="delegate",
                    parent_context=req.telemetry_parent,
                )
                journal.record_agent_started(
                    "sess-t04",
                    run_id=run_id,
                    parent_call_id=del_cid,
                    server_id=f"srv-{idx}",
                    task="check",
                    parent_context=req.telemetry_parent,
                )
                journal.record_turn_started(
                    "session",
                    "sess-t04",
                    role="local",
                    turn_id=f"{run_id}:t1",
                    run_id=run_id,
                    parent_call_id=del_cid,
                    parent_context=req.telemetry_parent,
                )
                journal.record_tool_started(
                    "sess-t04",
                    call_id="shared-call-id",
                    name="host.now_resources",
                    args={},
                    role="local",
                    turn_id=f"{run_id}:t1",
                    run_id=run_id,
                    parent_call_id=del_cid,
                    tool_class="handle_b",
                    parent_context=req.telemetry_parent,
                )
                journal.record_tool_finished(
                    "sess-t04",
                    call_id="shared-call-id",
                    name="host.now_resources",
                    args={},
                    outcome="ok",
                    result=obs_wire,
                    role="local",
                    turn_id=f"{run_id}:t1",
                    run_id=run_id,
                    parent_call_id=del_cid,
                    tool_class="handle_b",
                    parent_context=req.telemetry_parent,
                )
                journal.record_turn_finished(
                    "session",
                    "sess-t04",
                    role="local",
                    turn_id=f"{run_id}:t1",
                    run_id=run_id,
                    parent_call_id=del_cid,
                    outcome="ok",
                    parent_context=req.telemetry_parent,
                )
                journal.record_agent_finished(
                    "sess-t04",
                    run_id=run_id,
                    parent_call_id=del_cid,
                    outcome="answer",
                    parent_context=req.telemetry_parent,
                )
                journal.record_tool_finished(
                    "sess-t04",
                    call_id=del_cid,
                    name="delegate",
                    args={"server-name": f"srv-{idx}", "prompt": "check"},
                    outcome="ok",
                    result={"action": "answer", "run_id": run_id},
                    role="orchestrator",
                    turn_id="turn-1",
                    tool_class="delegate",
                    parent_context=req.telemetry_parent,
                )

            journal.record_turn_finished(
                "session",
                "sess-t04",
                role="orchestrator",
                turn_id="turn-1",
                outcome="ok",
                parent_context=req.telemetry_parent,
            )
            journal.finish_request(req.request_id, outcome="answered")

        spans = list(exporter.get_finished_spans())
        verdict = assert_span_tree_parity(journal, spans, trace_id=req.trace_id)
        # 1 root + 1 orch turn + 2 attempts + 2 delegates + 2 agents + 2 local turns + 2 inner tools = 12 spans!
        assert verdict.expected_count == 12
        assert verdict.observed_count == 12

        llm_spans = [s for s in spans if (s.attributes or {}).get("openinference.span.kind") == "LLM"]
        assert len(llm_spans) == 2
        assert len({s.context.span_id for s in llm_spans}) == 2
        inner_tools = [s for s in spans if s.name == "stackhand.tool.host.now_resources"]
        assert len(inner_tools) == 2
        assert len({s.context.span_id for s in inner_tools}) == 2
        assert {dict(s.attributes or {})["stackhand.run_id"] for s in inner_tools} == {"run-1", "run-2"}

        # Verify BOTH 01c Phoenix paths (`phoenix_client` & `httpx` + `httpx_otlpv1`) under poisoned env proxy/headers!
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:19991")
        monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:19991")
        monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:19991")
        monkeypatch.setenv("PHOENIX_CLIENT_HEADERS", "x-canary-env=ENV_LEAK_BLOCKED")
        monkeypatch.setenv("PHOENIX_API_KEY", "pk_env_canary_blocked")
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "x-otlp-env=OTLP_LEAK_BLOCKED")

        # Build 101-span tree (>1 page) to exercise multi-page pagination & page-2 tamper detection!
        tid = req.trace_id
        big_root = SpanTriple(trace_id=tid, span_id="0000000000000001", parent_span_id=None)
        big_spans = [big_root] + [
            SpanTriple(trace_id=tid, span_id=f"{i:016x}", parent_span_id="0000000000000001")
            for i in range(2, 102)
        ]

        for mode_name in ("phoenix_client", "httpx", "httpx_otlpv1"):
            captured: list[httpx.Request] = []
            transport = make_mock_phoenix_transport(big_spans, page_size=50, captured_requests=captured)
            res = fetch_phoenix_trace_spans(
                "http://127.0.0.1:6006",
                trace_id=tid,
                limit=105 if mode_name == "phoenix_client" else None,
                mode=cast(Literal["phoenix_client", "httpx", "httpx_otlpv1"], mode_name),
                transport=transport,
            )
            assert res.ok is True, f"mode={mode_name} failed: {res}"
            assert len(res.spans) == 101
            assert res.pages_fetched >= 2
            tree_check = verify_span_tree(big_spans, res.spans, trace_id=tid, fetch_mode=res.mode)
            assert tree_check.ok is True
            # Zero env headers leaked!
            for http_req in captured:
                hdr_dump = json.dumps(dict(http_req.headers))
                assert "ENV_LEAK_BLOCKED" not in hdr_dump
                assert "pk_env_canary_blocked" not in hdr_dump
                assert "OTLP_LEAK_BLOCKED" not in hdr_dump

            # Tamper parent on span #101 (page 2+) -> MUST detect parent_mismatch!
            tampered = list(big_spans)
            tampered[-1] = SpanTriple(
                trace_id=tid, span_id=big_spans[-1].span_id, parent_span_id="0000000000000002"
            )
            t_res = fetch_phoenix_trace_spans(
                "http://127.0.0.1:6006",
                trace_id=tid,
                limit=105 if mode_name == "phoenix_client" else None,
                mode=cast(Literal["phoenix_client", "httpx", "httpx_otlpv1"], mode_name),
                transport=make_mock_phoenix_transport(tampered, page_size=50),
            )
            assert t_res.ok is True
            tamper_check = verify_span_tree(big_spans, t_res.spans, trace_id=tid, fetch_mode=t_res.mode)
            assert tamper_check.ok is False
            assert len(tamper_check.parent_mismatches) == 1
    finally:
        foreign_provider.shutdown()
        telemetry.shutdown()
        engine.dispose()


@pytest.mark.asyncio
async def test_o01_t05_stop_active_vs_idle_and_idempotent_late_feedback(
    tmp_path: Path,
) -> None:
    """O-01-T05: Stop active task -> 1 interrupted req; Stop idle wait_prompt -> preserves completed req; duplicate late feedback correlates once."""
    db_file = tmp_path / "cp_o01_t05.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    repo = ServerRepository(engine)
    mono = ControllableMonotonicClock()
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry, monotonic_ns_fn=mono)

    entered_active = asyncio.Event()
    never_finish = asyncio.Event()

    # Chat 1: Active task stopped mid-flight
    runner1 = LangGraphSessionRunner(
        work_graph=build_scripted_work_graph(
            (
                WorkScriptStep(
                    action="reply_wait_prompt", on_entered=entered_active, wait_before_emit=never_finish
                ),
            )
        )
    )
    mgr1 = SessionManager(server_repo=repo, journal=journal, runner=runner1)

    # Chat 2: Real work_graph answering Prompt 1, then Stop while idle in wait_prompt, then duplicate late feedback
    client2 = make_i06_client(
        [tool_reply("answer-user", {"text": "Все службы активны."}, call_id="c-t05-ans")],
        fixture_ref="cp-o1-o01-t05",
    )
    work_deps2 = WorkGraphDeps(
        turn_runner=TurnRunner(client2, get_real_qwen38_gate(), timeout_s=30.0),
        server_repo=repo,
        journal=journal,
        utc_now=step_utc_clock(),
        env="eval",
        is_fixture=True,
        fixture_ref="cp-o1-o01-t05",
    )
    mgr2 = SessionManager(
        server_repo=repo,
        journal=journal,
        runner=LangGraphSessionRunner(work_graph=build_work_graph(work_deps2)),
    )

    try:
        # Chat 1: Stop active task
        c1 = await mgr1.create_session(CreateSessionRequest(command_id="t05-open-1", mode="work"))
        s1 = c1.session_id
        w1 = (await mgr1.get_snapshot(s1)).pending
        assert w1 is not None
        await mgr1.submit_input(
            s1,
            SessionInputRequest(
                command_id="t05-p1",
                input=PromptInput(kind="prompt", wait_id=w1.id, text="Долгая проверка"),
            ),
        )
        await asyncio.wait_for(entered_active.wait(), timeout=3.0)
        mono.advance_s(5.0)
        await mgr1.submit_input(
            s1, SessionInputRequest(command_id="t05-stop-1", input=StopInput(kind="stop"))
        )
        reqs1 = journal.list_request_records(session_id=s1)
        assert len(reqs1) == 1
        assert reqs1[0].outcome == "stopped"
        assert reqs1[0].close_reason == "stopped"
        assert reqs1[0].duration_ns == 5_000_000_000

        # Chat 2: Complete prompt 1 -> idle wait_prompt -> Stop idle session -> late feedback x2
        c2 = await mgr2.create_session(CreateSessionRequest(command_id="t05-open-2", mode="work"))
        s2 = c2.session_id
        w2 = (await mgr2.get_snapshot(s2)).pending
        assert w2 is not None
        await mgr2.submit_input(
            s2,
            SessionInputRequest(
                command_id="t05-p2",
                input=PromptInput(kind="prompt", wait_id=w2.id, text="Статус сервисов"),
            ),
        )
        mono.advance_s(3.0)
        await mgr2.wait_for_background_step(s2)
        snap2 = await mgr2.get_snapshot(s2)
        assert snap2.pending is not None and snap2.pending.kind == "prompt"

        reqs2_before = journal.list_request_records(session_id=s2)
        assert len(reqs2_before) == 1
        req2_before = reqs2_before[0]
        assert req2_before.outcome == "answered"
        assert req2_before.duration_ns == 3_000_000_000
        assert req2_before.response_message_id is not None
        ans_msg_id = req2_before.response_message_id

        # Advance 15s while idle -> Stop idle session -> does NOT mutate completed request!
        mono.advance_s(15.0)
        await mgr2.submit_input(
            s2, SessionInputRequest(command_id="t05-stop-idle", input=StopInput(kind="stop"))
        )
        reqs2_after_stop = journal.list_request_records(session_id=s2)
        assert len(reqs2_after_stop) == 1
        assert reqs2_after_stop[0].outcome == "answered"
        assert reqs2_after_stop[0].duration_ns == 3_000_000_000

        # Deliver identical late feedback twice -> correlated ONCE without extending duration_ns!
        mono.advance_s(20.0)
        fb1 = journal.record_feedback(
            s2,
            command_id="t05-fb-1",
            message_id=ans_msg_id,
            rating="up",
            comment="Точно и быстро",
        )
        fb2 = journal.record_feedback(
            s2,
            command_id="t05-fb-1",
            message_id=ans_msg_id,
            rating="up",
            comment="Точно и быстро",
        )
        assert fb1.deduplicated is False and fb2.deduplicated is True
        assert fb1.position.event_id == fb2.position.event_id
        assert fb1.position.request_id == req2_before.request_id
        assert fb1.position.trace_id == req2_before.trace_id

        req2_final = journal.get_request_record(req2_before.request_id)
        assert req2_final is not None
        assert req2_final.outcome == "answered"
        assert req2_final.duration_ns == 3_000_000_000
        assert len(journal.list_feedback(s2)) == 1
    finally:
        await mgr1.shutdown()
        await mgr2.shutdown()
        telemetry.shutdown()
        engine.dispose()


@pytest.mark.asyncio
async def test_o01_t06_client_mode_zero_egress_langsmith_off_and_zero_eval_imports(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """O-01-T06: Client env zero egress (pytest-socket), LangSmith off, export forbidden, 0 openinference/phoenix imports."""
    # 1. Clean subprocess import firewall check
    proc = await asyncio.to_thread(
        subprocess.run,
        [
            sys.executable,
            "-c",
            (
                "import sys, stackhand.app as app, stackhand.observability as obs; "
                "eng = app.create_sqlite_engine('sqlite://'); "
                "app.create_schema(eng); "
                "j = app.JournalStore(eng, env='client'); "
                "r = j.start_request(scope_kind='session', scope_id='s1', request_kind='work_prompt'); "
                "j.finish_request(r.request_id, outcome='answered'); "
                "bad = [m for m in sys.modules if m.startswith(('openinference', 'phoenix'))]; "
                "assert not bad, f'Forbidden eval modules loaded in client mode: {bad}'"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    # 2. Poison LangSmith and OTLP env vars
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2_blocked_in_client")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:19999/v1/traces")

    # 3. Enabling tracing or injecting eval journal in client MUST be rejected
    with pytest.raises(ValueError):
        AppRuntimeConfig(env="client", tracing_enabled=True)
    with pytest.raises(ValueError):
        TelemetryRecorder(env="client", enabled=True)

    eval_tel = TelemetryRecorder(env="eval", enabled=True, span_exporter=InMemorySpanExporter())
    try:
        guard_eng = create_sqlite_engine("sqlite://")
        create_schema(guard_eng)
        with pytest.raises(ValueError):
            create_app(env="client", journal=JournalStore(guard_eng, env="eval", telemetry=eval_tel))
        guard_eng.dispose()
    finally:
        eval_tel.shutdown()

    # 4. Run BOTH work and add flows in env="client" with sockets disabled (allow_unix_socket=True)
    db_file = tmp_path / "cp_o01_t06.sqlite"
    log_file = tmp_path / "cp_o01_t06.jsonl"
    cfg = build_client_config(db_url=f"sqlite:///{db_file}", log_file=log_file)

    langsmith_enabled_seen: list[bool | None] = []

    class _LsCheckState(TypedDict, total=False):
        close_reason: str
        final_message: str
        final_speaker: str

    def _check_ls_node(state: _LsCheckState) -> _LsCheckState:
        _ = state
        langsmith_enabled_seen.append(langsmith.get_tracing_context().get("enabled"))
        return {
            "close_reason": "answer_limit",
            "final_message": "Клиентский ответ готов.",
            "final_speaker": "assistant",
        }

    ls_graph: StateGraph[_LsCheckState, Any, _LsCheckState, _LsCheckState] = StateGraph(_LsCheckState)
    ls_graph.add_node("check_ls", _check_ls_node)
    ls_graph.add_edge(START, "check_ls")
    ls_graph.add_edge("check_ls", END)

    runner = LangGraphSessionRunner(
        work_graph=ls_graph,
        add_graph=build_scripted_add_graph(AddScriptConfig(fixed_server_id="srv-cp-t06")),
    )
    app = create_app(config=cfg, runner=runner)
    services = app.state.services
    assert services.telemetry is not None
    assert services.telemetry.is_enabled is False
    assert services.telemetry.exporter_count == 0

    pytest_socket.disable_socket(allow_unix_socket=True)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as http:
            # Work path
            s_work = (await http.post("/sessions", json={"mode": "work", "command_id": "cp-t06-w"})).json()[
                "session_id"
            ]
            w_id = (await http.get(f"/sessions/{s_work}")).json()["pending"]["id"]
            await http.post(
                f"/sessions/{s_work}/input",
                json={
                    "command_id": "cp-t06-wp",
                    "input": {"kind": "prompt", "wait_id": w_id, "text": "Привет"},
                },
            )
            await wait_for_snapshot(http, s_work, lambda s: s["closed"] is not None)
            assert langsmith_enabled_seen == [False]

            # Add path
            pf = await http.post(
                "/servers/preflight",
                json={
                    "conn-ip": "10.6.6.16",
                    "conn-user": "ops",
                    "conn-ssh-key": CANON_SSH_KEY,
                    "description": "Клиентский сервер",
                },
            )
            assert pf.status_code == 200
            s_add = (
                await http.post(
                    "/sessions",
                    json={"mode": "add", "command_id": "cp-t06-a", "admission_id": pf.json()["admission_id"]},
                )
            ).json()["session_id"]
            c_snap = await wait_for_snapshot(
                http, s_add, lambda s: s["pending"] and s["pending"]["kind"] == "card"
            )
            await http.post(
                f"/sessions/{s_add}/input",
                json={
                    "command_id": "cp-t06-ac",
                    "input": {"kind": "confirm", "wait_id": c_snap["pending"]["id"]},
                },
            )
            await wait_for_snapshot(http, s_add, lambda s: s["closed"] is not None)
    finally:
        pytest_socket.enable_socket()
        await services.session_manager.shutdown()
        if services.app_logger is not None:
            close_logger_handlers(services.app_logger)

    w_reqs = services.journal.list_request_records(session_id=s_work)
    a_reqs = services.journal.list_request_records(session_id=s_add)
    assert len(w_reqs) == 1 and len(a_reqs) == 1
    assert w_reqs[0].trace_mode == "local_client" and w_reqs[0].root_span_id is None
    assert a_reqs[0].trace_mode == "local_client" and a_reqs[0].root_span_id is None
    assert lookup_trace(w_reqs[0].trace_id, engine=services.engine, log_files=[log_file]).complete is True
    assert lookup_trace(a_reqs[0].trace_id, engine=services.engine, log_files=[log_file]).complete is True
    with pytest.raises(ValueError):
        lookup_trace(w_reqs[0].trace_id, engine=services.engine, phoenix_base_url="http://127.0.0.1:6006")
    services.engine.dispose()


@pytest.mark.asyncio
async def test_o01_t07_synthetic_canary_sweep_across_json_http_otel_journal_and_fallback(
    tmp_path: Path,
) -> None:
    """O-01-T07: Synthetic canary markers across SSH key, desc, prompt, error, header, nested fields -> 0 leaks."""
    m_ssh = "CP_O1_CANARY_SSH_KEY_9901"
    m_desc = "CP_O1_CANARY_DESC_9902"
    m_prompt = "CP_O1_CANARY_PROMPT_9903"
    m_err = "CP_O1_CANARY_ERR_9904"
    m_hdr = "CP_O1_CANARY_HEADER_9905"
    m_nested = "CP_O1_CANARY_NESTED_9906"
    m_fixref = "CP_O1_CANARY_FIXREF_9907"
    m_wire = "CP_O1_CANARY_WIRE_9908"
    m_ip = "10.77.88.99"
    m_user = "canary_ops_9909"
    ssh_pem = f"-----BEGIN OPENSSH PRIVATE KEY-----\n{m_ssh}\n-----END OPENSSH PRIVATE KEY-----"
    all_markers = (m_ssh, m_desc, m_prompt, m_err, m_hdr, m_nested, m_fixref, m_wire, m_ip, m_user)

    db_file = tmp_path / "cp_o01_t07.sqlite"
    log_file = tmp_path / "cp_o01_t07_app.jsonl"
    uv_log_file = tmp_path / "cp_o01_t07_uv.jsonl"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    logger = configure_json_file_logger(log_file, logger_name="stackhand.cp_o1.o01_t07", env="eval")
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(
        engine,
        env="eval",
        fallback_logger=logger,
        event_logger=logger,
        telemetry=telemetry,
    )
    repo = ServerRepository(engine)
    runner = LangGraphSessionRunner(
        work_graph=build_scripted_work_graph(
            (WorkScriptStep(action="reply_wait_prompt", text="Разрешённый ответ инженеру CP-O1."),)
        )
    )
    app = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        runner=runner,
        env="eval",
        telemetry=telemetry,
        app_logger=logger,
    )

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as http:
            # 1. Validation error (422) with SSH key, description, user, custom header
            r_422 = await http.post(
                "/servers/preflight",
                headers={"X-Custom-Canary": m_hdr},
                json={
                    "conn-ip": "bad-ip",
                    "conn-user": m_user,
                    "conn-ssh-key": ssh_pem,
                    "description": m_desc,
                },
            )
            assert r_422.status_code == 422
            assert m_ssh not in r_422.text

            # 2. Normal work prompt + permitted assistant reply kept in public archive
            sid = (await http.post("/sessions", json={"mode": "work", "command_id": "cp-t07-w"})).json()[
                "session_id"
            ]
            w0 = (await http.get(f"/sessions/{sid}")).json()["pending"]["id"]
            await http.post(
                f"/sessions/{sid}/input",
                headers={"Authorization": f"Bearer {m_hdr}"},
                json={
                    "command_id": "cp-t07-p1",
                    "input": {"kind": "prompt", "wait_id": w0, "text": m_prompt},
                },
            )
            snap = await wait_for_snapshot(
                http, sid, lambda s: s["pending"] and s["pending"]["kind"] == "prompt"
            )
            pub_dump = json.dumps(snap, ensure_ascii=False)
            assert "Разрешённый ответ инженеру CP-O1." in pub_dump
            assert m_ssh not in pub_dump
            assert "trace_id" not in pub_dump

            # 3. Record model & tool events with nested/error/wire/fixture markers
            req = journal.start_request(scope_kind="session", scope_id=sid, request_kind="work_prompt")
            journal.record_model_started(
                sid,
                role="local",
                turn_id="t07-turn",
                model_call_id="t07-mc",
                attempt_no=1,
                model_input={"messages": [{"role": "user", "content": m_prompt, "nested": {"k": m_nested}}]},
                sent_http_json={"model": "stackhand-qwen38-27b:q8"},
                model="stackhand-qwen38-27b:q8",
                is_fixture=True,
                fixture_ref=m_fixref,
                parent_context=req.telemetry_parent,
            )
            journal.record_model_finished(
                sid,
                role="local",
                turn_id="t07-turn",
                model_call_id="t07-mc",
                attempt_no=1,
                status="ok",
                elapsed_ns=500_000,
                expected_tool=True,
                format_valid=True,
                output={"text": m_desc, "nested": {"err": m_nested}},
                error_detail=m_err,
                is_fixture=True,
                fixture_ref=m_fixref,
                parent_context=req.telemetry_parent,
            )
            journal.record_tool_started(
                sid,
                call_id="t07-call",
                name="host.now_resources",
                args={"host": m_ip, "user": m_user, "nested": {"v": m_nested}},
                parent_context=req.telemetry_parent,
            )
            journal.record_tool_finished(
                sid,
                call_id="t07-call",
                name="host.now_resources",
                args={"host": m_ip},
                outcome="error",
                error={"code": "infra", "subcode": "timeout", "comment": m_err, "example": m_nested},
                wire_str=m_wire,
                is_fixture=True,
                fixture_ref=m_fixref,
                parent_context=req.telemetry_parent,
            )
            journal.finish_request(req.request_id, outcome="answered")

            # Export observations bundle -> SSH key MUST be absent!
            obs_dir = tmp_path / "obs_cp_t07"
            bundle = export_observations_bundle(
                journal,
                scope_keys=[("session", sid)],
                manifest=ManifestIdentity(
                    run_id="run-cp-t07",
                    test_id="cp-o01-t07",
                    test_hash="b" * 64,
                    variant="A",
                    repeat=1,
                    build=BuildIdentity(
                        ollama_version="0.40.21",
                        model_name="stackhand-qwen38-27b:q8",
                        model_digest="sha256:abc",
                        modelfile_hash="def",
                        prompt_hashes={"orchestrator": "p1"},
                        dataset_version="1",
                        dataset_hash="h1",
                    ),
                ),
                output_dir=obs_dir,
            )
            assert bundle.is_complete is True
            assert m_ssh not in (obs_dir / "observations.jsonl").read_text(encoding="utf-8")

        # 4. Uvicorn access & error logs carrying IP, query header canary, and SSH key
        logging_config.dictConfig(
            build_uvicorn_log_config(env="eval", log_level="info", log_file=uv_log_file)
        )
        uv_acc = logging.getLogger("uvicorn.access")
        uv_err = logging.getLogger("uvicorn.error")
        uv_acc.info(
            '%s - "%s %s HTTP/%s" %d',
            f"{m_ip}:43210",
            "POST",
            f"/sessions/{sid}/input?hdr={m_hdr}",
            "1.1",
            200,
        )
        uv_err.error("Fault user=%s key=%s err=%s", m_user, ssh_pem, m_err)
        for lg in (uv_acc, uv_err, logging.getLogger("uvicorn")):
            close_logger_handlers(lg)

        # 5. SQLite outage fallback with markers in detail & nested context
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE feedback_records"))
            conn.execute(text("DROP TABLE model_dispatch_validations"))
            conn.execute(text("DROP TABLE journal_events"))
        journal.record_system_error_safe(
            scope_kind="session",
            scope_id=sid,
            step="cp_t07.fallback",
            detail=f"{m_err} {ssh_pem} {m_ip} {m_user}",
            context={"nested": {"secret": m_nested, "desc": m_desc}},
            request_id=req.request_id,
            parent_context=req.telemetry_parent,
        )
        close_logger_handlers(logger)

        app_log_text = log_file.read_text(encoding="utf-8")
        uv_log_text = uv_log_file.read_text(encoding="utf-8")
        spans_text = serialize_spans_for_leak_scan(list(exporter.get_finished_spans()))
        db_bytes = db_file.read_bytes()

        for marker in all_markers:
            assert marker not in app_log_text, f"Marker {marker!r} leaked into app JSON log"
            assert marker not in uv_log_text, f"Marker {marker!r} leaked into Uvicorn JSON log"
            assert marker not in spans_text, f"Marker {marker!r} leaked into OTel spans"
        assert m_ssh.encode("utf-8") not in db_bytes
    finally:
        await app.state.services.session_manager.shutdown()
        telemetry.shutdown()
        close_logger_handlers(logger)
        engine.dispose()


@pytest.mark.asyncio
async def test_o01_t08_phoenix_down_sqlite_failure_process_crash_and_legacy_v1_records(
    tmp_path: Path,
) -> None:
    """O-01-T08: Unreachable Phoenix, SQLite write failure fallback, process crash no fabricated outcome, legacy v1 records."""
    # (a) Unreachable Phoenix -> incomplete trace, SQLite & JSON intact
    db_a = tmp_path / "cp_t08_a.sqlite"
    log_a = tmp_path / "cp_t08_a.jsonl"
    eng_a = create_sqlite_engine(f"sqlite:///{db_a}")
    create_schema(eng_a)
    lg_a = configure_json_file_logger(log_a, logger_name="stackhand.cp_o1.t08a", env="eval")
    tel_a = TelemetryRecorder(env="eval", enabled=True, span_exporter=InMemorySpanExporter())
    j_a = JournalStore(eng_a, env="eval", fallback_logger=lg_a, event_logger=lg_a, telemetry=tel_a)
    j_a.open_session("s-cp-t08a", mode="work")
    req_a = j_a.start_request(scope_kind="session", scope_id="s-cp-t08a", request_kind="work_prompt")
    j_a.finish_request(req_a.request_id, outcome="answered")
    close_logger_handlers(lg_a)

    def _down(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Phoenix unreachable")

    rep_a = lookup_trace(
        req_a.trace_id,
        engine=eng_a,
        log_files=[log_a],
        phoenix_base_url="http://127.0.0.1:6006",
        phoenix_mode="httpx",
        transport=httpx.MockTransport(_down),
    )
    assert rep_a.incomplete is True and rep_a.complete is False
    assert any(g.code == "phoenix_fetch_failed" for g in rep_a.gaps)
    assert len(rep_a.sqlite_event_ids) >= 2 and len(rep_a.json_log_event_ids) >= 2
    tel_a.shutdown()
    eng_a.dispose()

    # (b) Broken SQLite write -> technical user message + fallback JSON log with trace_id/request_id, reason_code, seq=None
    db_b = tmp_path / "cp_t08_b.sqlite"
    log_b = tmp_path / "cp_t08_b.jsonl"
    eng_b = create_sqlite_engine(f"sqlite:///{db_b}")
    create_schema(eng_b)
    lg_b = configure_json_file_logger(log_b, logger_name="stackhand.cp_o1.t08b", env="client")
    j_b = JournalStore(eng_b, env="client", fallback_logger=lg_b, event_logger=lg_b)
    j_b.open_session("s-cp-t08b", mode="work")
    req_b = j_b.start_request(scope_kind="session", scope_id="s-cp-t08b", request_kind="work_prompt")
    with eng_b.begin() as conn:
        conn.execute(text("DROP TABLE journal_events"))
    out_b = j_b.record_system_error_safe(
        scope_kind="session",
        scope_id="s-cp-t08b",
        step="persist_turn",
        detail="sqlite write failed",
        request_id=req_b.request_id,
        parent_context=req_b.telemetry_parent,
    )
    assert out_b.persisted is False
    assert out_b.logged_to_fallback is True
    assert out_b.user_message == INTERNAL_ERROR_USER_MESSAGE
    close_logger_handlers(lg_b)
    fb_rows = [json.loads(ln) for ln in log_b.read_text(encoding="utf-8").splitlines() if ln.strip()]
    fb_ev = next(ln for ln in fb_rows if ln.get("event") == "system.error.fallback")
    assert fb_ev["trace_id"] == req_b.trace_id
    assert fb_ev["request_id"] == req_b.request_id
    assert fb_ev["fallback"] is True
    assert fb_ev.get("reason_code") is not None
    assert "seq" not in fb_ev
    eng_b.dispose()

    # (c) Interrupted process before final -> no fabricated outcome
    db_c = tmp_path / "cp_t08_c.sqlite"
    eng_c = create_sqlite_engine(f"sqlite:///{db_c}")
    create_schema(eng_c)
    j_c = JournalStore(eng_c, env="client")
    entered = asyncio.Event()
    stuck = asyncio.Event()
    mgr_c = SessionManager(
        server_repo=ServerRepository(eng_c),
        journal=j_c,
        runner=LangGraphSessionRunner(
            work_graph=build_scripted_work_graph(
                (WorkScriptStep(action="reply_wait_prompt", on_entered=entered, wait_before_emit=stuck),)
            )
        ),
    )
    s_c = (await mgr_c.create_session(CreateSessionRequest(command_id="cp-t08-c", mode="work"))).session_id
    w_c = (await mgr_c.get_snapshot(s_c)).pending
    assert w_c is not None
    await mgr_c.submit_input(
        s_c,
        SessionInputRequest(
            command_id="cp-t08-cp1",
            input=PromptInput(kind="prompt", wait_id=w_c.id, text="Зависни"),
        ),
    )
    await asyncio.wait_for(entered.wait(), timeout=3.0)
    await mgr_c.shutdown()

    assert j_c.get_session_archive(s_c).closed is None
    reqs_c = j_c.list_request_records(session_id=s_c)
    assert len(reqs_c) == 1
    assert reqs_c[0].outcome is None
    assert reqs_c[0].duration_reason == "unterminated"
    rep_c = lookup_trace(reqs_c[0].trace_id, engine=eng_c)
    assert rep_c.incomplete is True
    assert any(g.code == "missing_request_terminal" for g in rep_c.gaps)
    eng_c.dispose()

    # (d) Legacy schema_version=1 rows -> legacy_uncorrelated, incomplete=True, never stitched
    db_v1 = tmp_path / "cp_t08_v1.sqlite"
    raw = sqlite3.connect(db_v1)
    raw.executescript(
        """
        CREATE TABLE journal_events (
            event_id TEXT PRIMARY KEY, schema_version INTEGER NOT NULL, env TEXT NOT NULL,
            series_id TEXT, scope_kind TEXT NOT NULL, scope_id TEXT NOT NULL,
            seq INTEGER NOT NULL, public_seq INTEGER, ts TEXT NOT NULL, kind TEXT NOT NULL,
            session_id TEXT, operation_id TEXT, server_id TEXT, role TEXT, turn_id TEXT,
            run_id TEXT, call_id TEXT, parent_call_id TEXT, model_call_id TEXT,
            attempt_no INTEGER, message_id TEXT, is_fixture INTEGER NOT NULL DEFAULT 0,
            fixture_ref TEXT, trace_id TEXT, span_id TEXT, payload TEXT NOT NULL,
            content_hash TEXT NOT NULL
        );
        INSERT INTO journal_events (
            event_id, schema_version, env, scope_kind, scope_id, seq, public_seq,
            ts, kind, session_id, trace_id, span_id, payload, content_hash
        ) VALUES
        ('evt-legacy-open', 1, 'eval', 'session', 's-v1', 1, NULL,
         '2026-09-01T10:00:00.000000Z', 'session.opened', 's-v1', NULL, NULL,
         '{"mode":"work"}', 'h1'),
        ('evt-legacy-model', 1, 'eval', 'session', 's-v1', 2, NULL,
         '2026-09-01T10:00:01.000000Z', 'model.started', 's-v1',
         'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', 'bbbbbbbbbbbbbbbb',
         '{"model":"qwen3"}', 'h2');
        """
    )
    raw.commit()
    raw.close()

    ro_eng = create_sqlite_engine(f"sqlite:///file:{db_v1}?mode=ro&uri=true")
    with pytest.raises(ValueError):
        ensure_schema(ro_eng)
    ro_eng.dispose()

    rw_eng = create_sqlite_engine(f"sqlite:///{db_v1}")
    ensure_schema(rw_eng)
    j_v1 = JournalStore(rw_eng, env="eval")
    v1_evs = j_v1.list_events(scope_kind="session", scope_id="s-v1")
    assert all(e.correlation_status == "legacy_uncorrelated" for e in v1_evs)
    rep_v1 = lookup_trace("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", engine=rw_eng)
    assert rep_v1.correlation_status == "legacy_uncorrelated"
    assert rep_v1.incomplete is True
    assert rep_v1.sqlite_event_ids == ("evt-legacy-model",)
    rw_eng.dispose()


@pytest.mark.asyncio
async def test_o01_t09_non_rest_node_isolate_two_repeats_baseline_seq_and_sli_exclusion(
    tmp_path: Path,
) -> None:
    """O-01-T09: Non-REST node-isolate x2 repeats with baseline_seq + handle fixture -> product VIEW ev & SLI unchanged."""
    db_file = tmp_path / "cp_o01_t09.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", series_id="cp-t09", telemetry=telemetry)

    try:
        # 1. Seed 1 product session so baseline SLI & VIEW ev are non-empty
        journal.open_session("s-prod", mode="work", ts="2026-10-27T10:00:00Z")
        prod_req = journal.start_request(
            scope_kind="session",
            scope_id="s-prod",
            request_kind="work_prompt",
            ts="2026-10-27T10:00:01Z",
        )
        journal.record_model_started(
            "s-prod",
            role="orchestrator",
            turn_id="p-t1",
            model_call_id="p-mc1",
            attempt_no=1,
            model_input={"messages": []},
            sent_http_json={"model": "stackhand-qwen38-27b:q8"},
            ts="2026-10-27T10:00:02Z",
            parent_context=prod_req.telemetry_parent,
        )
        journal.record_model_finished(
            "s-prod",
            role="orchestrator",
            turn_id="p-t1",
            model_call_id="p-mc1",
            attempt_no=1,
            status="ok",
            elapsed_ns=1_000_000,
            expected_tool=True,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            ts="2026-10-27T10:00:03Z",
            parent_context=prod_req.telemetry_parent,
        )
        journal.record_dispatch_validation(
            scope_kind="session",
            scope_id="s-prod",
            model_call_id="p-mc1",
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            ts="2026-10-27T10:00:03Z",
        )
        journal.close_session("s-prod", reason="stopped", ts="2026-10-27T10:00:04Z")
        journal.finish_request(
            prod_req.request_id, outcome="stopped", close_reason="stopped", ts="2026-10-27T10:00:04Z"
        )

        with engine.connect() as conn:
            ev_count_before = conn.execute(text("SELECT count(*) FROM ev")).scalar_one()
        sli_before = compute_sli_report(
            engine,
            env="eval",
            from_utc="2026-10-27T09:00:00Z",
            to_utc="2026-10-27T11:00:00Z",
            series_id="cp-t09",
        )

        # 2. Execute 2 direct non-REST node-isolate repeats with pre-seeded baseline history + fixture handle
        async def _fixture_now_res(_a: Any, _r: Any, _c: Any, _t: float) -> Observation:
            return Observation(
                observed_at="2026-10-27T10:10:00Z",
                data=[{"cpu_pct": 14}],
                warnings=[],
                truncated=False,
            )

        dispatcher = LocalHandleDispatcher(
            fixture_handle_overrides={
                "host.now_resources": FixtureHandleOverride(
                    handler=_fixture_now_res,
                    fixture_ref="fixture://cp-o1/node-isolate-now-res",
                )
            }
        )
        tech_req_ids: list[str] = []
        for repeat_no in (1, 2):
            iso_sid = f"s-iso-rep-{repeat_no}"
            journal.open_session(
                iso_sid, mode="work", ts=f"2026-10-27T10:0{repeat_no}:00Z", sli_excluded=True
            )
            _, hist_pos = journal.record_message(
                iso_sid,
                speaker="user",
                text="Предыстория до baseline_seq",
                ts=f"2026-10-27T10:0{repeat_no}:01Z",
                sli_excluded=True,
            )
            baseline_seq = hist_pos.seq

            with journal.open_technical_request(
                scope_kind="session",
                scope_id=iso_sid,
                request_kind="eval_node_isolate",
                eval_unit_ref="node-isolate:local-01:v1",
                repeat_no=repeat_no,
                ts=f"2026-10-27T10:0{repeat_no}:02Z",
            ) as tech_req:
                tech_req_ids.append(tech_req.request_id)
                out = await dispatcher.execute(
                    ActionExecutionRequest(
                        role="local_agent",
                        name="host.now_resources",
                        call_id=f"c-iso-{repeat_no}",
                        arguments={},
                    ),
                    reader=None,
                    context=HostRuntimeContext(),
                    server_tags=("host",),
                )
                assert isinstance(out.result, Observation)
                assert out.is_fixture is True
                assert out.fixture_ref == "fixture://cp-o1/node-isolate-now-res"
                journal.record_tool_started(
                    iso_sid,
                    call_id=f"c-iso-{repeat_no}",
                    name="host.now_resources",
                    args={},
                    role="local",
                    turn_id=f"iso-t-{repeat_no}",
                    tool_class="handle_b",
                    parent_context=tech_req.telemetry_parent,
                )
                journal.record_tool_finished(
                    iso_sid,
                    call_id=f"c-iso-{repeat_no}",
                    name="host.now_resources",
                    args={},
                    outcome="ok",
                    result=json.loads(out.result.wire()),
                    role="local",
                    turn_id=f"iso-t-{repeat_no}",
                    tool_class="handle_b",
                    is_fixture=out.is_fixture,
                    fixture_ref=out.fixture_ref,
                    parent_context=tech_req.telemetry_parent,
                )

            all_evs = journal.list_events(scope_kind="session", scope_id=iso_sid)
            executed_after_baseline = [e for e in all_evs if e.seq > baseline_seq]
            assert all(e.request_id == tech_req.request_id for e in executed_after_baseline)
            assert all(e.seq > baseline_seq for e in executed_after_baseline)
            assert not any(e.event_id == hist_pos.event_id for e in executed_after_baseline)
            tool_fin = next(e for e in executed_after_baseline if e.kind == "tool.finished")
            assert tool_fin.is_fixture is True
            assert tool_fin.fixture_ref == "fixture://cp-o1/node-isolate-now-res"

        # 2 distinct technical roots with repeat_no = 1, 2
        r1 = journal.get_request_record(tech_req_ids[0])
        r2 = journal.get_request_record(tech_req_ids[1])
        assert r1 is not None and r2 is not None
        assert r1.request_id != r2.request_id and r1.trace_id != r2.trace_id
        assert (r1.repeat_no, r2.repeat_no) == (1, 2)
        assert r1.sli_excluded is True and r2.sli_excluded is True

        # Product VIEW ev and SLI report MUST be 100% unchanged!
        with engine.connect() as conn:
            ev_count_after = conn.execute(text("SELECT count(*) FROM ev")).scalar_one()
        sli_after = compute_sli_report(
            engine,
            env="eval",
            from_utc="2026-10-27T09:00:00Z",
            to_utc="2026-10-27T11:00:00Z",
            series_id="cp-t09",
        )
        assert ev_count_after == ev_count_before
        assert sli_after == sli_before
    finally:
        telemetry.shutdown()
        engine.dispose()


# ===========================================================================
# SECTION B — O-02 (O-02-T01 .. O-02-T13)
# ===========================================================================


@pytest.mark.asyncio
async def test_o02_t01_work_clarification_two_prompts_state_reads_writes_and_langgraph_history(
    tmp_path: Path,
) -> None:
    """O-02-T01: 1 work session with clarification + reply + 2nd prompt; cross-check journal, OTel spans & LangGraph aget_state_history."""
    db_file = tmp_path / "cp_o02_t01.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    repo = ServerRepository(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)

    client = make_i06_client(
        [
            tool_reply("ask-user", {"question": "За какое окно проверить ошибки?"}, call_id="c-o02-ask"),
            tool_reply("answer-user", {"text": "За последний час ошибок 5xx не было."}, call_id="c-o02-ans1"),
            tool_reply("answer-user", {"text": "Диск заполнен на 42%."}, call_id="c-o02-ans2"),
        ],
        fixture_ref="cp-o1-o02-t01",
    )
    deps = WorkGraphDeps(
        turn_runner=TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0),
        server_repo=repo,
        journal=journal,
        utc_now=step_utc_clock(),
        env="eval",
        is_fixture=True,
        fixture_ref="cp-o1-o02-t01",
    )
    runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
    mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

    try:
        sid = (
            await mgr.create_session(CreateSessionRequest(command_id="o02-t01-open", mode="work"))
        ).session_id
        w0 = (await mgr.get_snapshot(sid)).pending
        assert w0 is not None

        # Prompt 1 -> clarification -> reply -> answer 1
        await mgr.submit_input(
            sid,
            SessionInputRequest(
                command_id="o02-t01-p1",
                input=PromptInput(kind="prompt", wait_id=w0.id, text="Есть ли 5xx?"),
            ),
        )
        await mgr.wait_for_background_step(sid)
        sq = await mgr.get_snapshot(sid)
        assert sq.pending is not None and sq.pending.kind == "question"
        await mgr.submit_input(
            sid,
            SessionInputRequest(
                command_id="o02-t01-r1",
                input=ReplyInput(kind="reply", wait_id=sq.pending.id, text="За последний час"),
            ),
        )
        await mgr.wait_for_background_step(sid)
        sp2 = await mgr.get_snapshot(sid)
        assert sp2.pending is not None and sp2.pending.kind == "prompt"

        # Prompt 2 -> answer 2
        await mgr.submit_input(
            sid,
            SessionInputRequest(
                command_id="o02-t01-p2",
                input=PromptInput(kind="prompt", wait_id=sp2.pending.id, text="А что с диском?"),
            ),
        )
        await mgr.wait_for_background_step(sid)
        client.assert_complete()

        reqs = journal.list_request_records(session_id=sid)
        assert len(reqs) == 2
        req1, req2 = reqs
        evs_r1 = journal.list_events_by_request_id(req1.request_id)
        evs_r2 = journal.list_events_by_request_id(req2.request_id)

        # Clarification & reply belong strictly inside root 1
        assert any(e.kind == "message" and e.payload.get("public_kind") == "question" for e in evs_r1)
        assert not any(e.kind == "message" and e.payload.get("public_kind") == "question" for e in evs_r2)

        # Each turn records state.read + state.write (wait & quotas)
        turns_r1 = [e for e in evs_r1 if e.kind == "turn.started"]
        turns_r2 = [e for e in evs_r2 if e.kind == "turn.started"]
        assert len(turns_r1) == 2  # ask-user turn + answer-user turn
        assert len(turns_r2) == 1
        for turn_ev in (*turns_r1, *turns_r2):
            tid = turn_ev.turn_id
            scope_evs = evs_r1 if turn_ev in turns_r1 else evs_r2
            assert any(e.kind == "state.read" and e.turn_id == tid for e in scope_evs)
            assert any(e.kind == "state.write" and e.turn_id == tid for e in scope_evs)
        assert any(e.kind == "state.write" and e.payload.get("field_name") == "wait" for e in evs_r1)
        assert any(e.kind == "state.write" and e.payload.get("field_name") == "quotas" for e in evs_r1)

        # Cross-check OTel span trees for BOTH roots
        spans = list(exporter.get_finished_spans())
        assert_span_tree_parity(journal, spans, trace_id=req1.trace_id)
        assert_span_tree_parity(journal, spans, trace_id=req2.trace_id)

        # 02a: LangGraph aget_state_history (chronological order) proves orchestrator history preserved!
        work_app = runner._graph_for_mode("work")
        history_snaps = [
            snap async for snap in work_app.aget_state_history({"configurable": {"thread_id": sid}})
        ]
        history_snaps.reverse()
        assert len(history_snaps) >= 4
        final_ws = history_snaps[-1].values["work_state"]
        hist_events = final_ws["history"]
        assert len(hist_events) >= 4  # clarification resolution + answer 1 + prompt 2 + answer 2
        assert any(
            ev.get("kind") == "wait_resolution" and ev.get("text") == "За последний час" for ev in hist_events
        )
        assert any(
            ev.get("kind") == "subsequent_prompt" and ev.get("text") == "А что с диском?"
            for ev in hist_events
        )
    finally:
        await mgr.shutdown()
        telemetry.shutdown()
        engine.dispose()


@pytest.mark.asyncio
async def test_o02_t02_two_delegations_fresh_subgraph_memory_and_pre_launch_ssh_failure_zero_runs(
    tmp_path: Path,
) -> None:
    """O-02-T02: 2 delegations to same server -> 2 distinct run_ids with fresh history; 3rd with SSH auth failure -> 0 agent.started."""
    db_file = tmp_path / "cp_o02_t02.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    repo = ServerRepository(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)

    async with FixtureHost() as host:
        configure_host_now_resources(host)
        srv_ip = "192.0.2.120"
        seed_server_for_fixture_host(
            repo,
            host,
            operation_id="op-seed-o02t02",
            session_id="sess-seed-o02t02",
            server_id="srv-t02-shared",
            server_name="app-1",
            ip=srv_ip,
            short_desc="App server",
            full_desc="Ubuntu 24.04 app server",
            tags=("host",),
        )

        # After 2nd delegation finishes, reject SSH auth so 3rd delegation fails pre-launch!
        connect_calls = 0
        base_factory = make_fixture_connection_factory({srv_ip: host})

        def _toggle_conn_factory(target: Any, creds: TransportCredentials) -> Connection:
            nonlocal connect_calls
            connect_calls += 1
            if connect_calls >= 3:
                bad_creds = TransportCredentials(
                    ip=creds.ip,
                    user="wrong-user-for-ssh-fail",
                    _ssh_key=SecretStr(creds.get_ssh_key()),
                )
                return base_factory(target, bad_creds)
            return base_factory(target, creds)

        client = make_i06_client(
            [
                tool_reply("delegate", {"server-name": "app-1", "prompt": "Проверь CPU"}, call_id="c-del-1"),
                tool_reply("answer", {"text": "CPU 12%"}, call_id="c-loc-1"),
                tool_reply("delegate", {"server-name": "app-1", "prompt": "Проверь RAM"}, call_id="c-del-2"),
                tool_reply("answer", {"text": "RAM 40%"}, call_id="c-loc-2"),
                tool_reply("delegate", {"server-name": "app-1", "prompt": "Проверь диск"}, call_id="c-del-3"),
                tool_reply(
                    "answer-user", {"text": "CPU 12%, RAM 40%, третий доступ не удался."}, call_id="c-final"
                ),
            ],
            fixture_ref="cp-o1-o02-t02",
        )
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0),
            server_repo=repo,
            journal=journal,
            connection_factory=_toggle_conn_factory,
            host_runtime_context_factory=make_fixed_host_context(),
            ssh_retry_delay_s=0.0,
            utc_now=step_utc_clock(),
            env="eval",
            is_fixture=True,
            fixture_ref="cp-o1-o02-t02",
        )
        mgr = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
        )
        try:
            sid = (
                await mgr.create_session(CreateSessionRequest(command_id="o02-t02-open", mode="work"))
            ).session_id
            w0 = (await mgr.get_snapshot(sid)).pending
            assert w0 is not None
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="o02-t02-p1",
                    input=PromptInput(kind="prompt", wait_id=w0.id, text="Проверь app-1 тремя шагами"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            client.assert_complete()

            evs = journal.list_events(scope_kind="session", scope_id=sid)
            agent_starts = [e for e in evs if e.kind == "agent.started"]
            agent_finishes = [e for e in evs if e.kind == "agent.finished"]
            assert len(agent_starts) == 2
            assert len(agent_finishes) == 2
            run1, run2 = agent_starts[0].run_id, agent_starts[1].run_id
            assert run1 is not None and run2 is not None and run1 != run2
            assert agent_starts[0].parent_call_id == "c-del-1"
            assert agent_starts[1].parent_call_id == "c-del-2"
            # 3rd delegation failed SSH pre-launch -> ZERO agent.started with parent_call_id == "c-del-3"!
            assert not any(e.parent_call_id == "c-del-3" for e in agent_starts)

            # Both local agent runs started with empty initial local history (fresh subgraph memory!)
            for run_id in (run1, run2):
                reads = [
                    e
                    for e in evs
                    if e.kind == "state.read"
                    and e.run_id == run_id
                    and e.payload.get("field_name") == "history"
                ]
                assert len(reads) == 1
                assert reads[0].payload["safe_summary"]["length"] == 0

            # 3rd delegate finished with infra HandleError & recorded SSH failures
            del3_fin = next(e for e in evs if e.kind == "tool.finished" and e.call_id == "c-del-3")
            assert del3_fin.payload["outcome"] == "error"
            assert del3_fin.payload["error"]["code"] == "infra"

            req = journal.list_request_records(session_id=sid)[0]
            assert_span_tree_parity(journal, list(exporter.get_finished_spans()), trace_id=req.trace_id)
        finally:
            await mgr.shutdown()
            telemetry.shutdown()
            engine.dispose()


@pytest.mark.asyncio
async def test_o02_t03_inspector_submit_curator_artifact_linkage_remark_and_secret_firewall(
    tmp_path: Path,
) -> None:
    """O-02-T03: Inspector submit -> artifact_version & submit_call_id -> Curator read -> QA + remark + new rev + secret firewall."""
    m_desc = "CP_O1_O02_T03_DESC_CANARY_5512"
    m_insp = "CP_O1_O02_T03_INSP_CANARY_5513"
    m_qa = "CP_O1_O02_T03_QA_CANARY_5514"
    m_rem = "CP_O1_O02_T03_REMARK_CANARY_5515"

    db_file = tmp_path / "cp_o02_t03.sqlite"
    log_file = tmp_path / "cp_o02_t03.jsonl"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    repo = ServerRepository(engine)
    logger = configure_json_file_logger(log_file, logger_name="stackhand.cp_o1.o02_t03", env="eval")
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(
        engine, env="eval", fallback_logger=logger, event_logger=logger, telemetry=telemetry
    )

    async with FixtureHost() as host:
        configure_inspection_host(host)
        allow_install_profiles(host, ("host",))
        raw_ssh_key = host.user_key.export_private_key().decode("utf-8")
        ssh_key_body_marker = raw_ssh_key.splitlines()[1]

        client = make_a05_client(
            [
                tool_reply(
                    "submit",
                    {
                        "full-desc": f"Ubuntu 24.04 inspected {m_insp}",
                        "tags": ["host"],
                        "tags-full-desc": {"host": f"Linux details {m_insp}"},
                    },
                    call_id="c-t03-submit",
                ),
                tool_reply("QA", {"question": f"Уточните назначение {m_qa}?"}, call_id="c-t03-qa"),
                tool_reply(
                    "confirmation",
                    {
                        "server-name": "web-t03-v1",
                        "short-desc": f"Rev1 {m_desc}",
                        "tags-short-desc": {"host": "Linux"},
                    },
                    call_id="c-t03-card1",
                ),
                tool_reply(
                    "confirmation",
                    {
                        "server-name": "web-t03-v2",
                        "short-desc": f"Rev2 {m_desc}",
                        "tags-short-desc": {"host": "Linux"},
                    },
                    call_id="c-t03-card2",
                ),
            ],
            fixture_ref="cp-o1-o02-t03",
        )
        deps = AddGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0),
            server_repo=repo,
            journal=journal,
            connection_factory=make_add_connection_factory(host),
            utc_now=step_utc_clock(),
            env="eval",
            is_fixture=True,
            fixture_ref="cp-o1-o02-t03",
        )
        mgr = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(add_graph=build_add_graph(deps)),
        )
        try:
            sid, _ = await admit_and_start_add_session(
                mgr,
                host,
                description=f"Сервер с маркером {m_desc}",
                ssh_key_override=raw_ssh_key,
            )
            await mgr.wait_for_background_step(sid)
            snap_qa = await mgr.get_snapshot(sid)
            assert snap_qa.pending is not None and snap_qa.pending.kind == "question"

            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="o02-t03-reply",
                    input=ReplyInput(kind="reply", wait_id=snap_qa.pending.id, text=f"Ответ {m_qa}"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap_c1 = await mgr.get_snapshot(sid)
            assert snap_c1.pending is not None and snap_c1.pending.kind == "card"

            await send_add_remark(mgr, sid, f"Замечание {m_rem}", cmd_id="o02-t03-rem")
            snap_c2 = await mgr.get_snapshot(sid)
            assert snap_c2.pending is not None and snap_c2.pending.kind == "card"
            assert snap_c2.pending.id != snap_c1.pending.id

            await mgr.submit_input(
                sid, SessionInputRequest(command_id="o02-t03-stop", input=StopInput(kind="stop"))
            )
            client.assert_complete()

            evs = journal.list_events(scope_kind="session", scope_id=sid)
            # Inspector artifact write records artifact_version & submit_call_id; Curator reads exact artifact!
            art_writes = [
                e for e in evs if e.kind == "state.write" and e.payload.get("field_name") == "artifact"
            ]
            assert len(art_writes) >= 1
            art_after = art_writes[0].payload.get("after_safe") or {}
            art_ver = art_after.get("artifact_version")
            assert isinstance(art_ver, str) and art_ver.startswith("v1:")
            assert art_after.get("submit_call_id") == "c-t03-submit"

            curator_art_reads = [
                e
                for e in evs
                if e.kind == "state.read"
                and e.role == "curator"
                and e.payload.get("field_name") == "artifact"
            ]
            assert len(curator_art_reads) >= 1
            assert all(r.payload.get("source_version") == art_ver for r in curator_art_reads)

            # Two distinct card revisions applied
            card_msgs = [e for e in evs if e.kind == "message" and e.payload.get("public_kind") == "card"]
            assert [m.payload.get("revision") for m in card_msgs] == [1, 2]

            req = journal.list_request_records(session_id=sid)[0]
            spans = list(exporter.get_finished_spans())
            assert_span_tree_parity(journal, spans, trace_id=req.trace_id)

            # Secret firewall: 0 SSH key in SQLite; 0 private markers in JSON logs & OTel spans!
            close_logger_handlers(logger)
            log_text = log_file.read_text(encoding="utf-8")
            spans_text = serialize_spans_for_leak_scan(spans)
            assert b"BEGIN OPENSSH PRIVATE KEY" not in db_file.read_bytes()
            assert ssh_key_body_marker.encode("utf-8") not in db_file.read_bytes()
            for marker in ("BEGIN OPENSSH PRIVATE KEY", ssh_key_body_marker, m_desc, m_insp, m_qa, m_rem):
                assert marker not in log_text, f"Marker {marker!r} leaked into JSON log"
                assert marker not in spans_text, f"Marker {marker!r} leaked into OTel spans"
        finally:
            await mgr.shutdown()
            telemetry.shutdown()
            close_logger_handlers(logger)
            engine.dispose()


@pytest.mark.asyncio
async def test_o02_t04_network_retry_same_post_bytes_wrong_arg_type_1_0_and_model_correction(
    tmp_path: Path,
) -> None:
    """O-02-T04: Network error -> byte-identical retry -> wrong arg type (1/0 + field path) -> correction on new turn."""
    db_file = tmp_path / "cp_o02_t04.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)
    journal.open_session("s-o02-t04", mode="work")
    req = journal.start_request(scope_kind="session", scope_id="s-o02-t04", request_kind="work_prompt")

    captured_bodies: list[bytes] = []
    captured_attempt_ids: list[str] = []
    call_counter = 0

    def _transport_handler(http_req: httpx.Request) -> httpx.Response:
        nonlocal call_counter
        call_counter += 1
        captured_bodies.append(http_req.content)
        captured_attempt_ids.append(http_req.headers.get(TTFT_HEADER_ATTEMPT_ID, ""))
        if call_counter == 1:
            raise httpx.ConnectError("transient network drop")
        if call_counter == 2:
            # Valid JSON tool call, WRONG arg type (status="502" string instead of int!)
            return httpx.Response(
                200,
                json=ollama_envelope(
                    tool_calls=[
                        {
                            "function": {
                                "name": "web.errors",
                                "arguments": {"window": CANON_WORK_WINDOW_1, "status": "502"},
                            }
                        }
                    ]
                ),
            )
        # Turn 2 correction: valid int status=502
        return httpx.Response(
            200,
            json=ollama_envelope(
                tool_calls=[
                    {
                        "function": {
                            "name": "web.errors",
                            "arguments": {"window": CANON_WORK_WINDOW_1, "status": 502},
                        }
                    }
                ]
            ),
        )

    gate = ContextBudgetGate(QWEN38_27B_PROFILE)
    observer = JournalStoreTurnObserver(journal)
    dispatch_sink = JournalStoreDispatchSink(journal)
    turn_sink = JournalStoreRoleTurnEventSink(journal)
    tools = build_tools("local_agent", tags=("host", "web"), handle_catalog=available)
    instruction = load_role_prompt("local_agent")

    ws = WorkGraphState(
        thread_id="s-o02-t04",
        initial_prompt="Проверь 502",
        initial_prompt_received_at=DEFAULT_PROMPT_DT,
    )
    local_state = LocalAgentRunState(
        thread_id="s-o02-t04",
        run_id="run-o02-t04",
        parent_call_id="c-del-t04",
        prompt="Проверь ошибки 502",
        server_projection=LocalAgentServerProjection(
            full_desc="Ubuntu 24 Web",
            tags_full_desc={"host": "Linux", "web": "Nginx"},
        ),
        server_tags=("host", "web"),
        server_id="srv-1",
    )

    executed_calls: list[str] = []

    async def _stub_exec(exec_req: ActionExecutionRequest) -> Observation:
        executed_calls.append(exec_req.name)
        return Observation(
            period=Window.model_validate(CANON_WORK_WINDOW_1), data=[], warnings=[], truncated=False
        )

    try:
        async with OllamaAttempt(
            TEST_MODEL_CONFIG, transport=httpx.MockTransport(_transport_handler)
        ) as client:
            runner = TurnRunner(client, gate, observer=observer)
            budget = SessionCallBudget.for_mode("work")

            # Turn 1: network error -> retry -> wrong arg type (1/0)
            t1_handle = begin_role_turn(
                state=local_state,
                session_id="s-o02-t04",
                turn_id="t04-turn-1",
                model_call_id="mc-t04-1",
                session_state=ws,
                journal=journal,
                turn_sink=turn_sink,
                parent_context=req.telemetry_parent,
            )
            mi1 = assemble_model_input(local_state, instruction=instruction, handle_catalog=available)
            out1 = await runner.run_turn(
                mi1,
                context=TurnContext(
                    session_id="s-o02-t04",
                    role="local",
                    turn_id="t04-turn-1",
                    model_call_id="mc-t04-1",
                    prompt_hash=instruction.version_hash,
                    expected_tool=True,
                    run_id="run-o02-t04",
                    parent_call_id="c-del-t04",
                    server_id="srv-1",
                    env="eval",
                ),
                admission=budget,
            )
            assert isinstance(out1, Reply)
            dec1 = await adispatch_turn(
                out1,
                state=local_state,
                tools=tools,
                executor=_stub_exec,
                session_state=ws,
                event_sink=dispatch_sink,
                turn_sink=turn_sink,
                meta=TurnMetadata(
                    session_id="s-o02-t04",
                    turn_id="t04-turn-1",
                    model_call_id="mc-t04-1",
                    run_id="run-o02-t04",
                    parent_call_id="c-del-t04",
                    server_id="srv-1",
                    parent_context=t1_handle.child_parent_context,
                ),
            )
            t1_handle.finish(outcome="rejected", model_call_id="mc-t04-1")

            assert dec1.fmt_json is True
            assert dec1.fmt_schema is False
            assert dec1.format_valid is False
            assert dec1.executed is False
            assert dec1.problem is not None and dec1.problem.path == "status"
            assert executed_calls == []

            # Turn 2: model corrects to int status=502 -> executes!
            t2_handle = begin_role_turn(
                state=local_state,
                session_id="s-o02-t04",
                turn_id="t04-turn-2",
                model_call_id="mc-t04-2",
                session_state=ws,
                journal=journal,
                turn_sink=turn_sink,
                parent_context=req.telemetry_parent,
            )
            mi2 = assemble_model_input(local_state, instruction=instruction, handle_catalog=available)
            out2 = await runner.run_turn(
                mi2,
                context=TurnContext(
                    session_id="s-o02-t04",
                    role="local",
                    turn_id="t04-turn-2",
                    model_call_id="mc-t04-2",
                    prompt_hash=instruction.version_hash,
                    expected_tool=True,
                    run_id="run-o02-t04",
                    parent_call_id="c-del-t04",
                    server_id="srv-1",
                    env="eval",
                ),
                admission=budget,
            )
            assert isinstance(out2, Reply)
            dec2 = await adispatch_turn(
                out2,
                state=local_state,
                tools=tools,
                executor=_stub_exec,
                session_state=ws,
                event_sink=dispatch_sink,
                turn_sink=turn_sink,
                meta=TurnMetadata(
                    session_id="s-o02-t04",
                    turn_id="t04-turn-2",
                    model_call_id="mc-t04-2",
                    run_id="run-o02-t04",
                    parent_call_id="c-del-t04",
                    server_id="srv-1",
                    parent_context=t2_handle.child_parent_context,
                ),
            )
            t2_handle.finish(outcome="ok", model_call_id="mc-t04-2")
            assert dec2.format_valid is True and dec2.executed is True
            assert executed_calls == ["web.errors"]

        journal.finish_request(req.request_id, outcome="answered")

        # 2 turns, 3 physical attempts; attempts 1 & 2 had byte-identical POST body & distinct X-Stackhand-Attempt-Id!
        assert len(captured_bodies) == 3
        assert captured_bodies[0] == captured_bodies[1]
        assert captured_attempt_ids[0] != captured_attempt_ids[1]

        evs = journal.list_events(scope_kind="session", scope_id="s-o02-t04")
        assert len([e for e in evs if e.kind == "turn.started"]) == 2
        m_fins = [e for e in evs if e.kind == "model.finished"]
        assert len(m_fins) == 3
        # 1st attempt (network) has NO format validation!
        assert m_fins[0].attempt_no == 1 and m_fins[0].payload["status"] == "network"
        assert m_fins[0].payload["format_valid"] is None
        assert m_fins[0].payload["request_body_sha256"] == m_fins[1].payload["request_body_sha256"]

        dvs = {dv.model_call_id: dv for dv in read_dispatch_validations(engine, "s-o02-t04")}
        assert (
            dvs["mc-t04-1"].fmt_json == 1
            and dvs["mc-t04-1"].fmt_schema == 0
            and dvs["mc-t04-1"].executed == 0
        )
        assert (
            dvs["mc-t04-2"].fmt_json == 1
            and dvs["mc-t04-2"].fmt_schema == 1
            and dvs["mc-t04-2"].executed == 1
        )

        assert_span_tree_parity(journal, list(exporter.get_finished_spans()), trace_id=req.trace_id)
    finally:
        telemetry.shutdown()
        engine.dispose()


@pytest.mark.asyncio
async def test_o02_t05_two_tool_calls_0_0_quota_exceeded_1_1_and_corrupted_envelope_protocol(
    tmp_path: Path,
) -> None:
    """O-02-T05: 2 tool calls -> 0/0; valid call over quota -> 1/1 executed=False; corrupted envelope -> Failure(protocol) with no rating."""
    db_file = tmp_path / "cp_o02_t05.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    journal = JournalStore(engine, env="eval")
    journal.open_session("s-o02-t05", mode="work")
    req = journal.start_request(scope_kind="session", scope_id="s-o02-t05", request_kind="work_prompt")

    gate = ContextBudgetGate(QWEN38_27B_PROFILE)
    observer = JournalStoreTurnObserver(journal)
    dispatch_sink = JournalStoreDispatchSink(journal)
    tools = build_tools("orchestrator")
    instruction = load_role_prompt("orchestrator")
    exec_calls = 0

    async def _never_exec(_r: ActionExecutionRequest) -> Any:
        nonlocal exec_calls
        exec_calls += 1
        raise AssertionError("No tool must execute in O-02-T05")

    try:
        # Case 1: Two tool calls in one reply -> 0/0, 0 retries, 0 executions
        posts_1 = 0

        def _h_two(_req: httpx.Request) -> httpx.Response:
            nonlocal posts_1
            posts_1 += 1
            return httpx.Response(
                200,
                json=ollama_envelope(
                    tool_calls=[
                        {"function": {"name": "ask-user", "arguments": {"question": "Q1?"}}},
                        {"function": {"name": "answer-user", "arguments": {"text": "A1"}}},
                    ]
                ),
            )

        ws1 = WorkGraphState(
            thread_id="s-o02-t05",
            initial_prompt="Два вызова",
            initial_prompt_received_at=DEFAULT_PROMPT_DT,
        )
        async with OllamaAttempt(TEST_MODEL_CONFIG, transport=httpx.MockTransport(_h_two)) as cli1:
            out1 = await TurnRunner(cli1, gate, observer=observer).run_turn(
                assemble_model_input(ws1, instruction=instruction),
                context=TurnContext(
                    session_id="s-o02-t05",
                    role="orchestrator",
                    turn_id="t05-1",
                    model_call_id="mc-t05-two",
                    prompt_hash=instruction.version_hash,
                    expected_tool=True,
                    env="eval",
                ),
                admission=SessionCallBudget.for_mode("work"),
            )
        assert isinstance(out1, Reply) and posts_1 == 1
        dec1 = await adispatch_turn(
            out1,
            state=ws1,
            tools=tools,
            executor=_never_exec,
            event_sink=dispatch_sink,
            meta=TurnMetadata(session_id="s-o02-t05", turn_id="t05-1", model_call_id="mc-t05-two"),
        )
        assert (
            dec1.fmt_json is False
            and dec1.fmt_schema is False
            and dec1.format_valid is False
            and dec1.executed is False
        )

        # Case 2: Valid call over quota (ask_user_remaining=0) -> 1/1, executed=False, 0 retries
        posts_2 = 0

        def _h_quota(_req: httpx.Request) -> httpx.Response:
            nonlocal posts_2
            posts_2 += 1
            return httpx.Response(
                200,
                json=ollama_envelope(
                    tool_calls=[{"function": {"name": "ask-user", "arguments": {"question": "Сверх квоты?"}}}]
                ),
            )

        ws2 = WorkGraphState(
            thread_id="s-o02-t05",
            initial_prompt="Сверх квоты",
            initial_prompt_received_at=DEFAULT_PROMPT_DT,
            quotas=OrchestratorQuotas(ask_user_remaining=0),
        )
        async with OllamaAttempt(TEST_MODEL_CONFIG, transport=httpx.MockTransport(_h_quota)) as cli2:
            out2 = await TurnRunner(cli2, gate, observer=observer).run_turn(
                assemble_model_input(ws2, instruction=instruction),
                context=TurnContext(
                    session_id="s-o02-t05",
                    role="orchestrator",
                    turn_id="t05-2",
                    model_call_id="mc-t05-quota",
                    prompt_hash=instruction.version_hash,
                    expected_tool=True,
                    env="eval",
                ),
                admission=SessionCallBudget.for_mode("work"),
            )
        assert isinstance(out2, Reply) and posts_2 == 1
        dec2 = await adispatch_turn(
            out2,
            state=ws2,
            tools=tools,
            executor=_never_exec,
            event_sink=dispatch_sink,
            meta=TurnMetadata(session_id="s-o02-t05", turn_id="t05-2", model_call_id="mc-t05-quota"),
        )
        assert (
            dec2.fmt_json is True
            and dec2.fmt_schema is True
            and dec2.format_valid is True
            and dec2.executed is False
        )

        # Case 3: Corrupted HTTP envelope -> Failure(protocol), NO format rating, 0 network retries!
        posts_3 = 0

        def _h_corrupt(_req: httpx.Request) -> httpx.Response:
            nonlocal posts_3
            posts_3 += 1
            return httpx.Response(
                200, content=b"{corrupted-non-json", headers={"content-type": "application/json"}
            )

        ws3 = WorkGraphState(
            thread_id="s-o02-t05",
            initial_prompt="Битый конверт",
            initial_prompt_received_at=DEFAULT_PROMPT_DT,
        )
        async with OllamaAttempt(TEST_MODEL_CONFIG, transport=httpx.MockTransport(_h_corrupt)) as cli3:
            out3 = await TurnRunner(cli3, gate, observer=observer).run_turn(
                assemble_model_input(ws3, instruction=instruction),
                context=TurnContext(
                    session_id="s-o02-t05",
                    role="orchestrator",
                    turn_id="t05-3",
                    model_call_id="mc-t05-proto",
                    prompt_hash=instruction.version_hash,
                    expected_tool=True,
                    env="eval",
                ),
                admission=SessionCallBudget.for_mode("work"),
            )
        assert isinstance(out3, Failure) and out3.kind == "protocol"
        assert posts_3 == 1
        dec3 = await adispatch_turn(
            out3,
            state=ws3,
            tools=tools,
            executor=_never_exec,
            event_sink=dispatch_sink,
            meta=TurnMetadata(session_id="s-o02-t05", turn_id="t05-3", model_call_id="mc-t05-proto"),
        )
        assert (
            dec3.format_valid is None
            and dec3.fmt_json is None
            and dec3.fmt_schema is None
            and dec3.executed is False
        )

        assert exec_calls == 0
        dvs = {dv.model_call_id: dv for dv in read_dispatch_validations(engine, "s-o02-t05")}
        assert dvs["mc-t05-two"].fmt_json == 0 and dvs["mc-t05-two"].fmt_schema == 0
        assert (
            dvs["mc-t05-quota"].fmt_json == 1
            and dvs["mc-t05-quota"].fmt_schema == 1
            and dvs["mc-t05-quota"].executed == 0
        )
        assert "mc-t05-proto" not in dvs

        journal.finish_request(req.request_id, outcome="stopped", close_reason="stopped")
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_o02_t06_context_boundary_57344_vs_57345_stop_before_after_post_and_context_assembly_error(
    tmp_path: Path,
) -> None:
    """O-02-T06: 57344 vs 57345 preflight, Stop before vs after POST start, and client-mode assemble_context error."""
    gate = ContextBudgetGate(QWEN38_27B_PROFILE)
    ok_input, ok_res = build_exact_token_control_input(gate, TEST_MODEL_CONFIG, 57344)
    over_input, over_res = build_exact_token_control_input(gate, TEST_MODEL_CONFIG, 57345)
    assert ok_res.input_tokens == 57344 and over_res.input_tokens == 57345

    db_file = tmp_path / "cp_o02_t06.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    journal = JournalStore(engine, env="eval")
    journal.open_session("s-o02-t06", mode="work")
    observer = JournalStoreTurnObserver(journal)

    try:
        # 1. 57,344 passes POST; 57,345 yields NotSent + model.preflight(sent=False) with 0 POST!
        posts = 0

        def _ok_handler(_req: httpx.Request) -> httpx.Response:
            nonlocal posts
            posts += 1
            return httpx.Response(200, json=ollama_envelope(content="ok-57344"))

        async with OllamaAttempt(TEST_MODEL_CONFIG, transport=httpx.MockTransport(_ok_handler)) as cli:
            runner = TurnRunner(cli, gate, observer=observer)
            budget = SessionCallBudget.for_mode("work")
            out_ok = await runner.run_turn(
                ok_input,
                context=TurnContext(
                    session_id="s-o02-t06",
                    role="local",
                    turn_id="t06-ok",
                    model_call_id="mc-t06-ok",
                    prompt_hash=hash_prompt_instruction("p"),
                    env="eval",
                ),
                admission=budget,
            )
            out_over = await runner.run_turn(
                over_input,
                context=TurnContext(
                    session_id="s-o02-t06",
                    role="local",
                    turn_id="t06-over",
                    model_call_id="mc-t06-over",
                    prompt_hash=hash_prompt_instruction("p"),
                    env="eval",
                ),
                admission=budget,
            )
        assert isinstance(out_ok, Reply) and posts == 1
        assert isinstance(out_over, NotSent) and out_over.reason == "context_overflow"
        preflights = journal.list_events(scope_kind="session", scope_id="s-o02-t06", kind="model.preflight")
        assert any(
            e.model_call_id == "mc-t06-over"
            and e.payload["sent"] is False
            and e.payload["input_tokens"] == 57345
            for e in preflights
        )

        # 2. Stop before POST -> 0 sends
        before_posts = 0

        async def _cancel_before_post(_attempt_no: int) -> None:
            raise asyncio.CancelledError

        def _never_post(_req: httpx.Request) -> httpx.Response:
            nonlocal before_posts
            before_posts += 1
            return httpx.Response(200, json=ollama_envelope(content="never"))

        async with OllamaAttempt(TEST_MODEL_CONFIG, transport=httpx.MockTransport(_never_post)) as cli_pre:
            with pytest.raises(asyncio.CancelledError):
                await TurnRunner(cli_pre, gate, observer=observer, before_post=_cancel_before_post).run_turn(
                    local_agent_input(),
                    context=TurnContext(
                        session_id="s-o02-t06",
                        role="local",
                        turn_id="t06-stop-pre",
                        model_call_id="mc-t06-stop-pre",
                        prompt_hash=hash_prompt_instruction("p"),
                        env="eval",
                    ),
                    admission=SessionCallBudget.for_mode("work"),
                )
        assert before_posts == 0
        assert not any(
            e.model_call_id == "mc-t06-stop-pre"
            for e in journal.list_events(scope_kind="session", scope_id="s-o02-t06", kind="model.started")
        )

        # 3. Stop AFTER POST start -> 1 cancelled attempt, ttft_ns=None
        started_post = asyncio.Event()

        class _SlowCancelTransport(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                _ = request
                started_post.set()
                await asyncio.sleep(10.0)
                return httpx.Response(200, json=ollama_envelope(content="late"))

        async with OllamaAttempt(TEST_MODEL_CONFIG, transport=_SlowCancelTransport()) as cli_mid:
            task = asyncio.create_task(
                TurnRunner(cli_mid, gate, observer=observer).run_turn(
                    local_agent_input(),
                    context=TurnContext(
                        session_id="s-o02-t06",
                        role="local",
                        turn_id="t06-stop-mid",
                        model_call_id="mc-t06-stop-mid",
                        prompt_hash=hash_prompt_instruction("p"),
                        env="eval",
                    ),
                    admission=SessionCallBudget.for_mode("work"),
                )
            )
            await asyncio.wait_for(started_post.wait(), timeout=3.0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        cancelled_fins = [
            e
            for e in journal.list_events(scope_kind="session", scope_id="s-o02-t06", kind="model.finished")
            if e.model_call_id == "mc-t06-stop-mid"
        ]
        assert len(cancelled_fins) == 1
        assert cancelled_fins[0].payload["status"] == "cancelled"
        assert cancelled_fins[0].payload.get("ttft_ns") is None

        # 4. Client-mode context-assembly error -> 1 turn.started, system.error(assemble_context), internal_error, 0 sends, no usage
        client_eng = create_sqlite_engine(f"sqlite:///{tmp_path / 'cp_o02_t06_client.sqlite'}")
        create_schema(client_eng)
        client_journal = JournalStore(client_eng, env="client")
        client_journal.open_session("s-o02-t06-cli", mode="work")
        cli_req = client_journal.start_request(
            scope_kind="session", scope_id="s-o02-t06-cli", request_kind="work_prompt"
        )
        try:
            ws_cli = WorkGraphState(
                thread_id="s-o02-t06-cli",
                initial_prompt="Сбой сборки",
                initial_prompt_received_at=DEFAULT_PROMPT_DT,
            )
            scripted_unused = make_i06_client([], fixture_ref="cp-t06-cli")
            with patch(
                "stackhand.agents.runtime.assemble_model_input",
                side_effect=RuntimeError("synthetic_assembly_boom"),
            ):
                res = await execute_role_turn(
                    state=ws_cli,
                    instruction=load_role_prompt("orchestrator"),
                    turn_runner=TurnRunner(scripted_unused, gate),
                    admission=SessionCallBudget.for_mode("work"),
                    session_id="s-o02-t06-cli",
                    turn_id="t06-cli-turn",
                    model_call_id="mc-t06-cli",
                    observer=JournalStoreTurnObserver(client_journal),
                    event_sink=JournalStoreDispatchSink(client_journal),
                    turn_sink=JournalStoreRoleTurnEventSink(client_journal),
                    parent_context=cli_req.telemetry_parent,
                    env="client",
                )
            assert res.decision.kind == "close"
            assert res.decision.close_reason == "internal_error"
            assert res.step_name == "assemble_context"
            assert scripted_unused.consumed_count == 0
            cli_evs = client_journal.list_events(scope_kind="session", scope_id="s-o02-t06-cli")
            assert len([e for e in cli_evs if e.kind == "turn.started"]) == 1
            sys_errs = [e for e in cli_evs if e.kind == "system.error"]
            assert len(sys_errs) == 1
            assert sys_errs[0].payload["step"] == "assemble_context"
            assert not any(e.kind in ("model.started", "model.finished") for e in cli_evs)
        finally:
            client_eng.dispose()
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_o02_t07_model_call_limit_100_work_400_add_and_last_permit_network_failure(
    tmp_path: Path,
) -> None:
    """O-02-T07: Send 100 in work & 400 in add -> format_valid=True, executed=False, model_limit; last permit network error -> 0 retry POST."""
    db_file = tmp_path / "cp_o02_t07.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    journal = JournalStore(engine, env="eval")
    gate = ContextBudgetGate(QWEN38_27B_PROFILE)

    try:
        # 1. Work send #100 -> valid action, format_valid=True, executed=False, close model_limit
        journal.open_session("s-t07-work", mode="work")
        ws = WorkGraphState(
            thread_id="s-t07-work",
            initial_prompt="Последний вызов",
            initial_prompt_received_at=DEFAULT_PROMPT_DT,
            session_model_calls=99,
        )
        cli_w = make_i06_client(
            [tool_reply("ask-user", {"question": "Ещё вопрос?"}, call_id="c-w100")],
            fixture_ref="cp-o1-t07-w",
        )
        reg = SessionBudgetRegistry()
        adm_w = reg.get_or_create("s-t07-work", mode="work", initial_used=99)
        res_w = await execute_role_turn(
            state=ws,
            instruction=load_role_prompt("orchestrator"),
            turn_runner=TurnRunner(cli_w, gate),
            admission=adm_w,
            session_id="s-t07-work",
            turn_id="t-w100",
            model_call_id="mc-w100",
            observer=JournalStoreTurnObserver(journal),
            event_sink=JournalStoreDispatchSink(journal),
            turn_sink=JournalStoreRoleTurnEventSink(journal),
            env="eval",
        )
        assert res_w.decision.kind == "close"
        assert res_w.decision.close_reason == "model_limit"
        assert res_w.decision.format_valid is True
        assert res_w.decision.executed is False
        dvs_w = {dv.model_call_id: dv for dv in read_dispatch_validations(engine, "s-t07-work")}
        assert dvs_w["mc-w100"].format_valid == 1 and dvs_w["mc-w100"].executed == 0

        # 2. Add send #400 -> valid action, format_valid=True, executed=False, close model_limit
        journal.open_session("s-t07-add", mode="add", operation_id="op-t07-add")
        add_st = _make_admitted_add_state(session_id="s-t07-add")
        add_st.session_model_calls = 399
        cli_a = make_i06_client(
            [tool_reply("QA", {"question": "Последний вопрос куратора?"}, call_id="c-a400")],
            fixture_ref="cp-o1-t07-a",
        )
        adm_a = reg.get_or_create("s-t07-add", mode="add", initial_used=399)
        res_a = await execute_role_turn(
            state=add_st,
            instruction=load_role_prompt("curator"),
            turn_runner=TurnRunner(cli_a, gate),
            admission=adm_a,
            session_id="s-t07-add",
            turn_id="t-a400",
            model_call_id="mc-a400",
            observer=JournalStoreTurnObserver(journal),
            event_sink=JournalStoreDispatchSink(journal),
            turn_sink=JournalStoreRoleTurnEventSink(journal),
            env="eval",
        )
        assert res_a.decision.kind == "close"
        assert res_a.decision.close_reason == "model_limit"
        assert res_a.decision.format_valid is True
        assert res_a.decision.executed is False

        # 3. Last permit exhausted on network failure -> 1st attempt saved + retry preflight refusal, 0 2nd POST!
        journal.open_session("s-t07-net", mode="work")
        net_posts = 0

        def _always_drop(_req: httpx.Request) -> httpx.Response:
            nonlocal net_posts
            net_posts += 1
            raise httpx.ConnectError("network drop on slot 100")

        async with OllamaAttempt(TEST_MODEL_CONFIG, transport=httpx.MockTransport(_always_drop)) as cli_net:
            adm_net = SessionCallBudget(limit=100, used=99)
            out_net = await TurnRunner(cli_net, gate, observer=JournalStoreTurnObserver(journal)).run_turn(
                local_agent_input(),
                context=TurnContext(
                    session_id="s-t07-net",
                    role="local",
                    turn_id="t-net100",
                    model_call_id="mc-net100",
                    prompt_hash=hash_prompt_instruction("p"),
                    env="eval",
                ),
                admission=adm_net,
            )
        assert isinstance(out_net, NotSent) and out_net.reason == "model_call_limit"
        assert net_posts == 1
        net_fins = journal.list_events(scope_kind="session", scope_id="s-t07-net", kind="model.finished")
        net_prefs = journal.list_events(scope_kind="session", scope_id="s-t07-net", kind="model.preflight")
        assert len(net_fins) == 1 and net_fins[0].payload["status"] == "network"
        assert any(p.payload["sent"] is False and p.payload["attempts_sent"] == 1 for p in net_prefs)
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_o02_t08_same_prompt_hash_different_inputs_partial_usage_fixture_and_missing_gpu_not_zero(
    tmp_path: Path,
) -> None:
    """O-02-T08: Same prompt_hash / distinct inputs, partial OpenInference token counts (0 vs None), fixture no real cost, missing GPU != 0.0."""
    db_file = tmp_path / "cp_o02_t08.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)
    journal.open_session("s-o02-t08", mode="work")
    req = journal.start_request(scope_kind="session", scope_id="s-o02-t08", request_kind="work_prompt")

    gate = ContextBudgetGate(QWEN38_27B_PROFILE)
    observer = JournalStoreTurnObserver(
        journal, gpu_rate_usd_per_hour=0.50, gpu_rate_source=DEFAULT_GPU_RATE_SOURCE
    )
    p_hash = hash_prompt_instruction("Единая инструкция локального агента O-02-T08")

    try:
        # Run 1 (prompt_eval_count=12, eval_count=None) + Missing GPU sampler -> gpu_cost_usd=None (NEVER 0.0!)
        def _h_partial(_req: httpx.Request) -> httpx.Response:
            body = ollama_envelope(content="reply-1")
            body["prompt_eval_count"] = 12
            body.pop("eval_count", None)
            return httpx.Response(200, json=body)

        mi_a = ModelInput(messages=[SystemMessage(content="sys"), HumanMessage(content="history-A")])
        mi_b = ModelInput(
            messages=[SystemMessage(content="sys"), HumanMessage(content="history-B-different")]
        )

        async with OllamaAttempt(TEST_MODEL_CONFIG, transport=httpx.MockTransport(_h_partial)) as cli1:
            await TurnRunner(
                cli1,
                gate,
                observer=observer,
                gpu_sampler=StaticGpuSampler(active_ns=None, complete=False, missing_reason="sampler_gap"),
                gpu_rate_usd_per_hour=0.50,
                gpu_rate_source=DEFAULT_GPU_RATE_SOURCE,
            ).run_turn(
                mi_a,
                context=TurnContext(
                    session_id="s-o02-t08",
                    role="local",
                    turn_id="t08-1",
                    model_call_id="mc-t08-1",
                    prompt_hash=p_hash,
                    env="eval",
                ),
                admission=SessionCallBudget.for_mode("work"),
            )

        # Run 2 (prompt_eval_count=0, eval_count=7) + measured idle 0 GPU -> preserves 0 tokens & total=7, gpu_cost_usd==0.0
        def _h_zero_prompt(_req: httpx.Request) -> httpx.Response:
            body = ollama_envelope(content="reply-2")
            body["prompt_eval_count"] = 0
            body["eval_count"] = 7
            return httpx.Response(200, json=body)

        async with OllamaAttempt(TEST_MODEL_CONFIG, transport=httpx.MockTransport(_h_zero_prompt)) as cli2:
            await TurnRunner(
                cli2,
                gate,
                observer=observer,
                gpu_sampler=StaticGpuSampler(active_ns=0, complete=True),
                gpu_rate_usd_per_hour=0.50,
                gpu_rate_source=DEFAULT_GPU_RATE_SOURCE,
            ).run_turn(
                mi_b,
                context=TurnContext(
                    session_id="s-o02-t08",
                    role="local",
                    turn_id="t08-2",
                    model_call_id="mc-t08-2",
                    prompt_hash=p_hash,
                    env="eval",
                ),
                admission=SessionCallBudget.for_mode("work"),
            )

        # Run 3: Scripted fixture attempt -> is_fixture=True, gpu_cost_usd=None (no real cost!)
        scripted = make_i06_client(
            [tool_reply("answer-user", {"text": "fixture reply"}, call_id="c-fix")],
            fixture_ref="cp-o1-t08-fixture",
        )
        await TurnRunner(
            scripted,
            gate,
            observer=observer,
            gpu_sampler=StaticGpuSampler(active_ns=1_000_000_000, complete=True),
            gpu_rate_usd_per_hour=0.50,
            gpu_rate_source=DEFAULT_GPU_RATE_SOURCE,
        ).run_turn(
            mi_b,
            context=TurnContext(
                session_id="s-o02-t08",
                role="local",
                turn_id="t08-3",
                model_call_id="mc-t08-3",
                prompt_hash=p_hash,
                is_fixture=True,
                fixture_ref="cp-o1-t08-fixture",
                env="eval",
            ),
            admission=SessionCallBudget.for_mode("work"),
        )
        journal.finish_request(req.request_id, outcome="answered")

        fins = {
            e.model_call_id: e.payload
            for e in journal.list_events(scope_kind="session", scope_id="s-o02-t08", kind="model.finished")
        }
        # Identical prompt_hash, distinct inputs
        assert fins["mc-t08-1"]["prompt_hash"] == fins["mc-t08-2"]["prompt_hash"] == p_hash
        assert fins["mc-t08-1"]["request_body_sha256"] != fins["mc-t08-2"]["request_body_sha256"]
        # Missing GPU -> cost is None (NEVER 0.0); measured idle 0 -> cost is 0.0; fixture -> cost is None
        assert fins["mc-t08-1"]["gpu_cost_usd"] is None
        assert fins["mc-t08-1"]["gpu_missing_reason"] == "sampler_gap"
        assert fins["mc-t08-2"]["gpu_cost_usd"] == 0.0
        assert fins["mc-t08-3"]["is_fixture"] is True and fins["mc-t08-3"]["gpu_cost_usd"] is None

        # OpenInference token counts on exported LLM spans
        llm_spans = {
            dict(s.attributes or {})["stackhand.model_call_id"]: dict(s.attributes or {})
            for s in exporter.get_finished_spans()
            if (s.attributes or {}).get("openinference.span.kind") == "LLM"
        }
        assert llm_spans["mc-t08-1"]["llm.token_count.prompt"] == 12
        assert "llm.token_count.completion" not in llm_spans["mc-t08-1"]
        assert "llm.token_count.total" not in llm_spans["mc-t08-1"]
        assert llm_spans["mc-t08-2"]["llm.token_count.prompt"] == 0
        assert llm_spans["mc-t08-2"]["llm.token_count.completion"] == 7
        assert llm_spans["mc-t08-2"]["llm.token_count.total"] == 7
    finally:
        telemetry.shutdown()
        engine.dispose()


@pytest.mark.asyncio
async def test_o02_t09_ttft_httpx_positive_and_three_negative_fault_modes_plus_body_parity(
    tmp_path: Path,
) -> None:
    """O-02-T09: Real OllamaAttempt + TurnRunner + JournalStore + TelemetryRecorder TTFT positive + 3 negative modes + body parity."""
    db_file = tmp_path / "cp_o02_t09.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)
    journal.open_session("s-o02-t09", mode="work")
    req = journal.start_request(scope_kind="session", scope_id="s-o02-t09", request_kind="work_prompt")

    gate = ContextBudgetGate(QWEN38_27B_PROFILE)
    observer = JournalStoreTurnObserver(journal)
    shared_input = local_agent_input()
    p_hash = hash_prompt_instruction("TTFT parity prompt")

    def _make_ttft_transport(mode: str, body_sink: list[bytes]) -> httpx.MockTransport:
        def _handler(http_req: httpx.Request) -> httpx.Response:
            body_sink.append(http_req.content)
            att_id = http_req.headers.get(TTFT_HEADER_ATTEMPT_ID, "")
            headers: dict[str, str] = {}
            if mode == "positive":
                headers = {
                    TTFT_HEADER_ATTEMPT_ID: att_id,
                    TTFT_HEADER_START_MONOTONIC_NS: "2000000000",
                    TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS: "2035000000",
                    TTFT_HEADER_CLOCK: TTFT_CANONICAL_CLOCK,
                    TTFT_HEADER_MEASURER: TTFT_CANONICAL_MEASURER,
                }
            elif mode == "missing_first_mark":
                headers = {
                    TTFT_HEADER_ATTEMPT_ID: att_id,
                    TTFT_HEADER_START_MONOTONIC_NS: "2000000000",
                    TTFT_HEADER_CLOCK: TTFT_CANONICAL_CLOCK,
                    TTFT_HEADER_MEASURER: TTFT_CANONICAL_MEASURER,
                }
            elif mode == "swapped_attempt_id":
                headers = {
                    TTFT_HEADER_ATTEMPT_ID: "att-000000000000000000000000000000ff",
                    TTFT_HEADER_START_MONOTONIC_NS: "2000000000",
                    TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS: "2035000000",
                    TTFT_HEADER_CLOCK: TTFT_CANONICAL_CLOCK,
                    TTFT_HEADER_MEASURER: TTFT_CANONICAL_MEASURER,
                }
            elif mode == "incompatible_clock":
                headers = {
                    TTFT_HEADER_ATTEMPT_ID: att_id,
                    TTFT_HEADER_START_MONOTONIC_NS: "2000000000",
                    TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS: "2035000000",
                    TTFT_HEADER_CLOCK: "wall_utc_non_monotonic",
                    TTFT_HEADER_MEASURER: TTFT_CANONICAL_MEASURER,
                }
            return httpx.Response(
                200,
                json=ollama_envelope(
                    thinking="Проверяю метрики хоста",
                    tool_calls=[
                        {
                            "function": {
                                "name": "web.errors",
                                "arguments": {"window": CANON_WORK_WINDOW_1, "status": 502},
                            }
                        }
                    ],
                ),
                headers=headers,
            )

        return httpx.MockTransport(_handler)

    try:
        bodies_by_mode: dict[str, list[bytes]] = {}
        replies_by_mode: dict[str, Reply] = {}
        modes = ("control", "positive", "missing_first_mark", "swapped_attempt_id", "incompatible_clock")
        for idx, mode in enumerate(modes, start=1):
            sink: list[bytes] = []
            bodies_by_mode[mode] = sink
            async with OllamaAttempt(TEST_MODEL_CONFIG, transport=_make_ttft_transport(mode, sink)) as cli:
                out = await TurnRunner(cli, gate, observer=observer).run_turn(
                    shared_input,
                    context=TurnContext(
                        session_id="s-o02-t09",
                        role="local",
                        turn_id=f"t09-{idx}",
                        model_call_id=f"mc-t09-{mode}",
                        prompt_hash=p_hash,
                        expected_tool=True,
                        env="eval",
                    ),
                    admission=SessionCallBudget.for_mode("work"),
                )
            assert isinstance(out, Reply)
            replies_by_mode[mode] = out

        journal.finish_request(req.request_id, outcome="answered")

        # Body & protocol parity between positive TTFT and control: byte-identical POST body, thinking, arg types, attempt count!
        assert bodies_by_mode["positive"] == bodies_by_mode["control"]
        assert len(bodies_by_mode["positive"]) == 1
        assert (
            replies_by_mode["positive"].message.tool_calls[0]["args"]
            == replies_by_mode["control"].message.tool_calls[0]["args"]
        )
        assert type(replies_by_mode["positive"].message.tool_calls[0]["args"]["status"]) is int

        fins = {
            e.model_call_id: e.payload
            for e in journal.list_events(scope_kind="session", scope_id="s-o02-t09", kind="model.finished")
        }
        llm_spans = {
            dict(s.attributes or {})["stackhand.model_call_id"]: dict(s.attributes or {})
            for s in exporter.get_finished_spans()
            if (s.attributes or {}).get("openinference.span.kind") == "LLM"
        }

        # Positive TTFT
        pos = fins["mc-t09-positive"]
        assert pos["ttft_start_monotonic_ns"] == 2_000_000_000
        assert pos["ttft_first_token_monotonic_ns"] == 2_035_000_000
        assert pos["ttft_ns"] == 35_000_000
        assert pos["ttft_missing_reason"] is None
        assert pos["http_status"] == 200
        assert llm_spans["mc-t09-positive"]["stackhand.ttft_ns"] == 35_000_000
        assert llm_spans["mc-t09-positive"]["http.response.status_code"] == 200

        # Negative fault modes -> ttft_ns=None + exact Group I ttft_missing_reason preserved in SQLite & OTel LLM span!
        expected_reasons = {
            "mc-t09-missing_first_mark": "missing_first_token_mark",
            "mc-t09-swapped_attempt_id": "attempt_id_mismatch",
            "mc-t09-incompatible_clock": "incompatible_clock",
        }
        for mc_id, expected_reason in expected_reasons.items():
            assert fins[mc_id]["ttft_ns"] is None
            assert fins[mc_id]["ttft_missing_reason"] == expected_reason
            assert "stackhand.ttft_ns" not in llm_spans[mc_id]
            assert llm_spans[mc_id]["stackhand.ttft_missing_reason"] == expected_reason
    finally:
        telemetry.shutdown()
        engine.dispose()


@pytest.mark.asyncio
async def test_o02_t10_distinguish_escalate_ambiguous_reject_and_invalid_call_idempotent_reread(
    tmp_path: Path,
) -> None:
    """O-02-T10: Distinguish escalate(ambiguous) + ask-user, orchestrator reject, and tool.rejected; re-read gives identical counts."""
    db_file = tmp_path / "cp_o02_t10.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    repo = ServerRepository(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)

    async with FixtureHost() as host:
        configure_host_now_resources(host)
        srv_ip = "192.0.2.130"
        seed_server_for_fixture_host(
            repo,
            host,
            operation_id="op-seed-t10",
            session_id="sess-seed-t10",
            server_id="srv-t10",
            server_name="web-t10",
            ip=srv_ip,
            short_desc="Web",
            full_desc="Ubuntu 24 Web",
            tags=("host",),
        )
        client = make_i06_client(
            [
                tool_reply(
                    "delegate", {"server-name": "web-t10", "prompt": "Проверь сайт"}, call_id="c-t10-del"
                ),
                tool_reply(
                    "escalate",
                    {"kind": "ambiguous", "text": "На сервере два сайта: shop и blog."},
                    call_id="c-t10-esc",
                ),
                tool_reply(
                    "ask-user", {"question": "Какой сайт проверить: shop или blog?"}, call_id="c-t10-ask"
                ),
                # Invalid call rejected by Group A dispatcher before execution!
                make_scripted_raw_reply(
                    tool_calls=[{"name": "reject", "args": {"wrong_field": 123}, "id": "c-t10-bad"}]
                ),
                # Orchestrator corrects with valid reject
                tool_reply(
                    "reject", {"text": "Недостаточно прав для изменения конфигурации."}, call_id="c-t10-rej"
                ),
            ],
            fixture_ref="cp-o1-o02-t10",
        )
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0),
            server_repo=repo,
            journal=journal,
            connection_factory=make_fixture_connection_factory({srv_ip: host}),
            host_runtime_context_factory=make_fixed_host_context(),
            utc_now=step_utc_clock(),
            env="eval",
            is_fixture=True,
            fixture_ref="cp-o1-o02-t10",
        )
        mgr = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
        )
        try:
            sid = (
                await mgr.create_session(CreateSessionRequest(command_id="t10-open", mode="work"))
            ).session_id
            w0 = (await mgr.get_snapshot(sid)).pending
            assert w0 is not None
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="t10-p1",
                    input=PromptInput(kind="prompt", wait_id=w0.id, text="Перенастрой сайт на web-t10"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            sq = await mgr.get_snapshot(sid)
            assert sq.pending is not None and sq.pending.kind == "question"
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="t10-r1",
                    input=ReplyInput(kind="reply", wait_id=sq.pending.id, text="shop"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            client.assert_complete()

            def _summarize() -> tuple[int, int, int, int]:
                evs = journal.list_events(scope_kind="session", scope_id=sid)
                esc_n = sum(
                    1
                    for e in evs
                    if e.kind == "agent.finished"
                    and e.payload.get("outcome") == "escalate"
                    and e.payload.get("escalation_kind") == "ambiguous"
                )
                q_n = sum(
                    1 for e in evs if e.kind == "message" and e.payload.get("public_kind") == "question"
                )
                rej_tool_n = sum(1 for e in evs if e.kind == "tool.rejected")
                rej_reply_n = sum(
                    1 for e in evs if e.kind == "turn.finished" and e.payload.get("action_name") == "reject"
                )
                return (esc_n, q_n, rej_tool_n, rej_reply_n)

            counts_1 = _summarize()
            counts_2 = _summarize()
            assert counts_1 == counts_2 == (1, 1, 1, 1)
        finally:
            await mgr.shutdown()
            telemetry.shutdown()
            engine.dispose()


@pytest.mark.asyncio
async def test_o02_t11_real_gpu_cost_0_00025_usd_build_hash_and_tag_digest_swap_detection(
    tmp_path: Path,
) -> None:
    """O-02-T11: 1.8 GPU-s @ $0.50/h == $0.00025 parity + per-attempt span isolation + model_hash==build_hash + digest swap detection."""
    assert compute_attempt_gpu_cost_usd(
        active_gpu_time_ns=1_800_000_000,
        gpu_complete=True,
        is_fixture=False,
        gpu_rate_usd_per_hour=DEFAULT_GPU_HOURLY_RATE_USD,
    ) == pytest.approx(0.00025, rel=1e-12, abs=1e-15)

    id_a = RunBuildIdentity.from_profile(QWEN38_27B_PROFILE, TEST_MODEL_CONFIG, runtime_tag_digest="a" * 64)
    id_b = RunBuildIdentity.from_profile(QWEN38_27B_PROFILE, TEST_MODEL_CONFIG, runtime_tag_digest="b" * 64)
    assert id_a.model_tag == id_b.model_tag == QWEN38_27B_PROFILE.model_tag
    assert id_a.model_hash == id_a.build_hash and id_b.model_hash == id_b.build_hash
    assert id_a.model_hash != id_b.model_hash
    assert id_a.same_series_configuration(id_b) is False

    db_file = tmp_path / "cp_o02_t11.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", series_id="cp-t11", telemetry=telemetry)
    gate = ContextBudgetGate(QWEN38_27B_PROFILE)
    gpu_stub = StaticGpuSampler(
        active_ns=1_800_000_000,
        util_weighted_ns=1_440_000_000,
        sample_count=18,
        complete=True,
    )

    try:
        # Build A
        journal.open_session("s-t11-a", mode="work", ts="2026-12-18T12:00:00Z")
        req_a = journal.start_request(scope_kind="session", scope_id="s-t11-a", request_kind="work_prompt")
        async with OllamaAttempt(
            TEST_MODEL_CONFIG, transport=WireRecorder(ollama_envelope(content="build-a")).transport()
        ) as cli_a:
            await TurnRunner(
                cli_a,
                gate,
                build_identity=id_a,
                admission=SessionCallBudget.for_mode("work"),
                observer=JournalStoreTurnObserver(journal),
                gpu_sampler=gpu_stub,
                gpu_rate_usd_per_hour=0.50,
                gpu_rate_source=DEFAULT_GPU_RATE_SOURCE,
                utc_now=StepScenarioClock(datetime(2026, 12, 18, 12, 0, 1, tzinfo=UTC)),
            ).run_turn(
                local_agent_input(),
                context=TurnContext(
                    session_id="s-t11-a",
                    role="local",
                    turn_id="t11-a",
                    model_call_id="mc-t11-a",
                    prompt_hash=hash_prompt_instruction("p"),
                    env="eval",
                ),
            )
        journal.close_session("s-t11-a", reason="stopped", ts="2026-12-18T12:00:05Z")
        journal.finish_request(req_a.request_id, outcome="stopped", close_reason="stopped")

        fin_a = journal.list_events(scope_kind="session", scope_id="s-t11-a", kind="model.finished")[
            0
        ].payload
        assert fin_a["model_hash"] == id_a.build_hash
        assert fin_a["gpu_ns"] == 1_800_000_000
        assert fin_a["gpu_source"] == GPU_MEASUREMENT_SOURCE
        assert fin_a["gpu_cost_usd"] == pytest.approx(0.00025, rel=1e-12, abs=1e-15)

        i11_cost = compute_gpu_cost(
            load_journal_events(engine, env="eval", series_id="cp-t11"), hourly_rate_usd=0.50
        )
        u13_cost = compute_resource_stats(
            engine,
            env="eval",
            from_utc="2026-12-18T11:59:00Z",
            to_utc="2026-12-18T12:05:00Z",
            series_id="cp-t11",
            gpu_hourly_rate_usd=0.50,
        )
        assert i11_cost.total_gpu_seconds == pytest.approx(1.8)
        assert math.isclose(i11_cost.total_cost_usd or 0.0, 0.00025, rel_tol=1e-12)
        assert math.isclose(u13_cost.total_cost_usd or 0.0, 0.00025, rel_tol=1e-12)

        # Build B under same tag with swapped runtime_tag_digest -> isolated span & distinct model_hash!
        journal.open_session("s-t11-b", mode="work", ts="2026-12-18T12:00:10Z")
        req_b = journal.start_request(scope_kind="session", scope_id="s-t11-b", request_kind="work_prompt")
        async with OllamaAttempt(
            TEST_MODEL_CONFIG, transport=WireRecorder(ollama_envelope(content="build-b")).transport()
        ) as cli_b:
            await TurnRunner(
                cli_b,
                gate,
                build_identity=id_b,
                admission=SessionCallBudget.for_mode("work"),
                observer=JournalStoreTurnObserver(journal),
                gpu_sampler=gpu_stub,
                gpu_rate_usd_per_hour=0.50,
                gpu_rate_source=DEFAULT_GPU_RATE_SOURCE,
                utc_now=StepScenarioClock(datetime(2026, 12, 18, 12, 0, 11, tzinfo=UTC)),
            ).run_turn(
                local_agent_input(),
                context=TurnContext(
                    session_id="s-t11-b",
                    role="local",
                    turn_id="t11-b",
                    model_call_id="mc-t11-b",
                    prompt_hash=hash_prompt_instruction("p"),
                    env="eval",
                ),
            )
        journal.close_session("s-t11-b", reason="stopped", ts="2026-12-18T12:00:15Z")
        journal.finish_request(req_b.request_id, outcome="stopped", close_reason="stopped")

        fin_b = journal.list_events(scope_kind="session", scope_id="s-t11-b", kind="model.finished")[
            0
        ].payload
        assert fin_b["model_hash"] == id_b.build_hash and fin_b["model_hash"] != fin_a["model_hash"]

        llm_spans = [
            s
            for s in exporter.get_finished_spans()
            if (s.attributes or {}).get("openinference.span.kind") == "LLM"
        ]
        assert len(llm_spans) == 2
        assert len({s.context.span_id for s in llm_spans}) == 2
        assert {dict(s.attributes or {})["stackhand.model_hash"] for s in llm_spans} == {
            id_a.build_hash,
            id_b.build_hash,
        }
        assert all(dict(s.attributes or {})["stackhand.gpu_ns"] == 1_800_000_000 for s in llm_spans)
    finally:
        telemetry.shutdown()
        engine.dispose()


@pytest.mark.asyncio
async def test_o02_t12_fourth_card_triggers_last_card_without_fourth_show_and_missing_validation_gap(
    tmp_path: Path,
) -> None:
    """O-02-T12: Remark on 3rd card -> valid 4th card -> last_card without 4th show (02a history); deleting validation flags gap."""
    db_file = tmp_path / "cp_o02_t12.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    repo = ServerRepository(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)

    async with FixtureHost() as host:
        configure_inspection_host(host)
        allow_install_profiles(host, ("host",))
        client = make_a05_client(
            [
                tool_reply(
                    "submit",
                    {"full-desc": "Ubuntu 24.04", "tags": ["host"], "tags-full-desc": {"host": "Linux"}},
                    call_id="c-t12-sub",
                ),
                tool_reply(
                    "confirmation",
                    {"server-name": "c-v1", "short-desc": "v1", "tags-short-desc": {"host": "Linux"}},
                    call_id="c-t12-c1",
                ),
                tool_reply(
                    "confirmation",
                    {"server-name": "c-v2", "short-desc": "v2", "tags-short-desc": {"host": "Linux"}},
                    call_id="c-t12-c2",
                ),
                tool_reply(
                    "confirmation",
                    {"server-name": "c-v3", "short-desc": "v3", "tags-short-desc": {"host": "Linux"}},
                    call_id="c-t12-c3",
                ),
                tool_reply(
                    "confirmation",
                    {"server-name": "c-v4", "short-desc": "v4", "tags-short-desc": {"host": "Linux"}},
                    call_id="c-t12-c4",
                ),
            ],
            fixture_ref="cp-o1-o02-t12",
        )
        deps = AddGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0),
            server_repo=repo,
            journal=journal,
            connection_factory=make_add_connection_factory(host),
            utc_now=step_utc_clock(),
            env="eval",
            is_fixture=True,
            fixture_ref="cp-o1-o02-t12",
        )
        runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)
        try:
            sid, _ = await admit_and_start_add_session(mgr, host)
            await mgr.wait_for_background_step(sid)
            for idx in (1, 2, 3):
                await send_add_remark(mgr, sid, f"Правка #{idx}", cmd_id=f"t12-rem-{idx}")
            snap_final = await mgr.get_snapshot(sid)
            assert snap_final.closed is not None and snap_final.closed.reason == "last_card"
            client.assert_complete()

            evs = journal.list_events(scope_kind="session", scope_id=sid)
            card_msgs = [e for e in evs if e.kind == "message" and e.payload.get("public_kind") == "card"]
            assert [m.payload.get("revision") for m in card_msgs] == [1, 2, 3]

            # 02a: LangGraph aget_state_history confirms shown_cards NEVER exceeded 3!
            add_app = runner._graph_for_mode("add")
            snaps = [s async for s in add_app.aget_state_history({"configurable": {"thread_id": sid}})]
            snaps.reverse()
            assert (
                max(
                    int(s.values["add_state"]["curator_quotas"]["shown_cards"])
                    for s in snaps
                    if "add_state" in s.values
                )
                == 3
            )

            # Delete model_dispatch_validations row in a DB copy -> flags explicit missing-validation gap (valid_pct=None)!
            copy_db = tmp_path / "cp_o02_t12_gap.sqlite"
            copy_eng = create_sqlite_engine(f"sqlite:///{copy_db}")
            create_schema(copy_eng)
            copy_j = JournalStore(copy_eng, env="eval", series_id="t12-gap")
            copy_j.open_session("s-gap", mode="work", ts="2026-10-27T10:00:00Z")
            copy_j.record_model_started(
                "s-gap",
                role="curator",
                turn_id="t-gap",
                model_call_id="mc-gap",
                attempt_no=1,
                model_input={"messages": []},
                sent_http_json={"model": "stackhand-qwen38-27b:q8"},
                ts="2026-10-27T10:00:01Z",
            )
            copy_j.record_model_finished(
                "s-gap",
                role="curator",
                turn_id="t-gap",
                model_call_id="mc-gap",
                attempt_no=1,
                status="ok",
                elapsed_ns=500_000,
                expected_tool=True,
                ts="2026-10-27T10:00:02Z",
            )
            copy_j.record_dispatch_validation(
                scope_kind="session",
                scope_id="s-gap",
                model_call_id="mc-gap",
                format_valid=True,
                fmt_json=True,
                fmt_schema=True,
                executed=True,
                ts="2026-10-27T10:00:02Z",
            )
            sli_ok = compute_sli_report(
                copy_eng,
                env="eval",
                from_utc="2026-10-27T09:00:00Z",
                to_utc="2026-10-27T11:00:00Z",
                series_id="t12-gap",
            )
            assert sli_ok.valid_pct == 100.0

            with copy_eng.begin() as conn:
                conn.execute(
                    delete(ModelDispatchValidationRow).where(
                        ModelDispatchValidationRow.model_call_id == "mc-gap"
                    )
                )
            sli_gap = compute_sli_report(
                copy_eng,
                env="eval",
                from_utc="2026-10-27T09:00:00Z",
                to_utc="2026-10-27T11:00:00Z",
                series_id="t12-gap",
            )
            assert sli_gap.valid_pct is None
            assert "missing_or_invalid_format_valid" in sli_gap.incomplete_metrics.get("valid_pct", ())
            copy_eng.dispose()
        finally:
            await mgr.shutdown()
            telemetry.shutdown()
            engine.dispose()


@pytest.mark.asyncio
async def test_o02_t13_direct_begin_role_turn_node_isolate_and_system_scripted_zero_post(
    tmp_path: Path,
) -> None:
    """O-02-T13: Direct begin_role_turn + TurnRunner + adispatch_turn under technical root -> 0 fabricated delegation, 0 real POSTs."""
    db_file = tmp_path / "cp_o02_t13.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)
    gate = ContextBudgetGate(QWEN38_27B_PROFILE)

    try:
        # 1. Node-isolate direct path bypassing LangGraph
        iso_sid = "s-t13-node-iso"
        journal.open_session(iso_sid, mode="work", sli_excluded=True)
        _, base_pos = journal.record_message(
            iso_sid, speaker="user", text="История до baseline_seq", sli_excluded=True
        )
        baseline_seq = base_pos.seq

        prov = ScriptedProvenance(
            leaf_version="0.5",
            fixture_ref="fixture://cp-o1/o02-t13-system-scripted",
            test_id="case-t13",
            variant="A",
        )
        scripted_cli = ScriptedAttemptClient(
            steps=[
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "answer", {"text": "Изолированный ответ готов."}, call_id="c-t13-ans"
                    )
                )
            ],
            config=TEST_MODEL_CONFIG,
            provenance=prov,
        )
        ws = WorkGraphState(
            thread_id=iso_sid,
            initial_prompt="Запрос",
            initial_prompt_received_at=DEFAULT_PROMPT_DT,
        )
        loc = LocalAgentRunState(
            thread_id=iso_sid,
            run_id="run-t13-iso",
            parent_call_id="c-preseeded-del",
            prompt="Изолированный тест",
            server_projection=LocalAgentServerProjection(
                full_desc="Ubuntu 24 Iso",
                tags_full_desc={"host": "Linux"},
            ),
            server_tags=("host",),
            server_id="srv-iso",
        )
        instruction = load_role_prompt("local_agent")
        observer = JournalStoreTurnObserver(journal)
        dispatch_sink = JournalStoreDispatchSink(journal)
        turn_sink = JournalStoreRoleTurnEventSink(journal)

        with journal.open_technical_request(
            scope_kind="session",
            scope_id=iso_sid,
            request_kind="eval_node_isolate",
            eval_unit_ref="node-isolate:t13:v1",
            repeat_no=1,
        ) as tech_req:
            th = begin_role_turn(
                state=loc,
                session_id=iso_sid,
                turn_id="t13-turn-1",
                model_call_id="mc-t13-1",
                session_state=ws,
                journal=journal,
                turn_sink=turn_sink,
                parent_context=tech_req.telemetry_parent,
            )
            mi = assemble_model_input(loc, instruction=instruction, handle_catalog=available)
            th.record_state_reads_for_state(loc)
            out = await TurnRunner(scripted_cli, gate, observer=observer).run_turn(
                mi,
                context=TurnContext(
                    session_id=iso_sid,
                    role="local",
                    turn_id="t13-turn-1",
                    model_call_id="mc-t13-1",
                    prompt_hash=instruction.version_hash,
                    expected_tool=True,
                    run_id="run-t13-iso",
                    parent_call_id="c-preseeded-del",
                    server_id="srv-iso",
                    is_fixture=True,
                    fixture_ref=prov.fixture_ref,
                    env="eval",
                ),
                admission=SessionCallBudget.for_mode("work"),
            )
            dec = await adispatch_turn(
                out,
                state=loc,
                tools=build_tools("local_agent", tags=("host",), handle_catalog=available),
                session_state=ws,
                event_sink=dispatch_sink,
                turn_sink=turn_sink,
                meta=TurnMetadata(
                    session_id=iso_sid,
                    turn_id="t13-turn-1",
                    model_call_id="mc-t13-1",
                    run_id="run-t13-iso",
                    parent_call_id="c-preseeded-del",
                    server_id="srv-iso",
                    is_fixture=True,
                    fixture_ref=prov.fixture_ref,
                    parent_context=th.child_parent_context,
                ),
            )
            th.finish(outcome="ok", model_call_id="mc-t13-1", action_name=dec.action_name)

        scripted_cli.assert_complete()
        assert scripted_cli.http_requests_count == 0
        assert dec.action_name == "answer"

        evs = journal.list_events(scope_kind="session", scope_id=iso_sid)
        new_evs = [e for e in evs if e.seq > baseline_seq]
        assert all(e.request_id == tech_req.request_id for e in new_evs)
        assert not any(e.kind == "tool.started" and e.payload.get("name") == "delegate" for e in new_evs)
        assert not any(e.kind == "agent.started" for e in new_evs)
        m_fin = next(e for e in new_evs if e.kind == "model.finished")
        assert m_fin.is_fixture is True
        assert m_fin.fixture_ref == prov.to_fixture_ref()
        assert ScriptedProvenance.from_fixture_ref(m_fin.fixture_ref) == prov
        assert_span_tree_parity(journal, list(exporter.get_finished_spans()), trace_id=tech_req.trace_id)
    finally:
        telemetry.shutdown()
        engine.dispose()


# ===========================================================================
# SECTION C — O-03 (O-03-T01 .. O-03-T13)
# ===========================================================================


@pytest.mark.asyncio
async def test_o03_t01_web_errors_string_status_dispatch_reject_vs_reversed_window_handle_invalid_param(
    tmp_path: Path,
) -> None:
    """O-03-T01: web.errors string status -> A tool.rejected (0 H execs); valid types + reversed window -> 1 H invalid-param (0 SSH)."""
    db_file = tmp_path / "cp_o03_t01.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)
    journal.open_session("s-o03-t01", mode="work")
    req = journal.start_request(scope_kind="session", scope_id="s-o03-t01", request_kind="work_prompt")

    ws = WorkGraphState(
        thread_id="s-o03-t01",
        initial_prompt="Проверь web.errors",
        initial_prompt_received_at=DEFAULT_PROMPT_DT,
    )
    loc = LocalAgentRunState(
        thread_id="s-o03-t01",
        run_id="run-o03-t01",
        parent_call_id="c-del-o03t01",
        prompt="Проверь web.errors",
        server_projection=LocalAgentServerProjection(
            full_desc="Ubuntu 24 Web",
            tags_full_desc={"host": "Linux", "web": "Nginx"},
        ),
        server_tags=("host", "web"),
        server_id="srv-web",
    )
    tools = build_tools("local_agent", tags=("host", "web"), handle_catalog=available)
    dispatch_sink = JournalStoreDispatchSink(journal)
    turn_sink = JournalStoreRoleTurnEventSink(journal)

    async with FixtureHost() as host:
        reader = host.make_reader(retry_delay_s=0.0)
        dispatcher = LocalHandleDispatcher(handle_executor=HandleExecutor())
        h_calls = 0

        async def _exec(exec_req: ActionExecutionRequest) -> Any:
            nonlocal h_calls
            h_calls += 1
            return await dispatcher.execute(
                exec_req,
                reader=reader,
                context=HostRuntimeContext(),
                server_tags=("host", "web"),
            )

        try:
            # Case 1: String status "502" -> Group A tool.rejected, ZERO H executions, ZERO SSH!
            reply_str = make_scripted_raw_reply(
                tool_calls=[
                    {
                        "id": "c-str-status",
                        "function": {
                            "name": "web.errors",
                            "arguments": {"window": CANON_WORK_WINDOW_1, "status": "502"},
                        },
                    }
                ]
            )
            dec1 = await adispatch_turn(
                reply_str,
                state=loc,
                tools=tools,
                executor=_exec,
                session_state=ws,
                event_sink=dispatch_sink,
                turn_sink=turn_sink,
                meta=TurnMetadata(
                    session_id="s-o03-t01",
                    turn_id="t01-1",
                    model_call_id="mc-t01-1",
                    run_id="run-o03-t01",
                    parent_call_id="c-del-o03t01",
                    server_id="srv-web",
                    parent_context=req.telemetry_parent,
                ),
            )
            assert dec1.fmt_json is True and dec1.fmt_schema is False and dec1.executed is False
            assert h_calls == 0

            # Case 2: Valid JSON types + reversed window (start > end) -> 1 H execution returning invalid-param BEFORE host read!
            ssh_cmd_before = len(host.commands)
            ssh_sftp_before = len(host.sftp_ops)
            reply_rev = make_scripted_tool_reply(
                "web.errors",
                {
                    "window": {"start": "2026-10-27T09:00:00Z", "end": "2026-10-27T08:00:00Z"},
                    "status": 502,
                },
                call_id="c-rev-window",
            )
            dec2 = await adispatch_turn(
                reply_rev,
                state=loc,
                tools=tools,
                executor=_exec,
                session_state=ws,
                event_sink=dispatch_sink,
                turn_sink=turn_sink,
                meta=TurnMetadata(
                    session_id="s-o03-t01",
                    turn_id="t01-2",
                    model_call_id="mc-t01-2",
                    run_id="run-o03-t01",
                    parent_call_id="c-del-o03t01",
                    server_id="srv-web",
                    parent_context=req.telemetry_parent,
                ),
            )
            assert dec2.format_valid is True and dec2.executed is True
            assert h_calls == 1
            assert isinstance(dec2.handle_result, HandleError)
            assert dec2.handle_result.code == "invalid-param"
            assert (
                len(host.commands) == ssh_cmd_before and len(host.sftp_ops) == ssh_sftp_before
            )  # ZERO SSH host reads!
            assert dec2.telemetry_meta is not None
            assert dec2.telemetry_meta.get("pre_execution_invalid_param") is True

            journal.finish_request(req.request_id, outcome="answered")
            evs = journal.list_events(scope_kind="session", scope_id="s-o03-t01")
            assert len([e for e in evs if e.kind == "tool.rejected"]) == 1
            assert len([e for e in evs if e.kind == "tool.finished"]) == 1
            assert_span_tree_parity(journal, list(exporter.get_finished_spans()), trace_id=req.trace_id)
        finally:
            telemetry.shutdown()
            engine.dispose()


@pytest.mark.asyncio
async def test_o03_t02_two_ssh_auth_failures_zero_child_runs_and_same_call_id_two_runs(
    tmp_path: Path,
) -> None:
    """O-03-T02: 2 SSH auth failures -> 2 ssh.attempt + Span.add_event on delegate, 0 child runs; same call_id across outer delegate & inner handle closes cleanly."""
    db_file = tmp_path / "cp_o03_t02.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    repo = ServerRepository(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)

    async with FixtureHost() as host:
        configure_host_now_resources(host)
        srv_ip = "192.0.2.132"
        seed_server_for_fixture_host(
            repo,
            host,
            operation_id="op-seed-o03t02",
            session_id="sess-seed-o03t02",
            server_id="srv-o03-t02",
            server_name="srv-t02",
            ip=srv_ip,
            short_desc="Node",
            full_desc="Ubuntu 24 Node",
            tags=("host",),
        )

        # Delegation 1 fails SSH auth (2 attempts); Delegation 2 succeeds & shares IDENTICAL call_id with inner read!
        del_call_num = 0
        base_factory = make_fixture_connection_factory({srv_ip: host})

        def _conn_factory(target: Any, creds: TransportCredentials) -> Connection:
            nonlocal del_call_num
            del_call_num += 1
            if del_call_num == 1:
                bad_creds = TransportCredentials(
                    ip=creds.ip,
                    user="bad-auth-user",
                    _ssh_key=SecretStr(creds.get_ssh_key()),
                )
                return base_factory(target, bad_creds)
            return base_factory(target, creds)

        client = make_i06_client(
            [
                # Delegation 1 (fails SSH auth twice -> infra, 0 child runs)
                tool_reply(
                    "delegate", {"server-name": "srv-t02", "prompt": "Попытка 1"}, call_id="c-del-authfail"
                ),
                # Delegation 2 (succeeds, shares call_id="c-shared-id" with inner handle!)
                tool_reply(
                    "delegate", {"server-name": "srv-t02", "prompt": "Попытка 2"}, call_id="c-shared-id"
                ),
                tool_reply("host.now_resources", {}, call_id="c-shared-id"),
                tool_reply("answer", {"text": "CPU и RAM в норме."}, call_id="c-loc-ans"),
                tool_reply(
                    "answer-user", {"text": "Первый раз отказ SSH, второй раз успешно."}, call_id="c-orch-ans"
                ),
            ],
            fixture_ref="cp-o1-o03-t02",
        )
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0),
            server_repo=repo,
            journal=journal,
            connection_factory=_conn_factory,
            host_runtime_context_factory=make_fixed_host_context(),
            ssh_retry_delay_s=0.0,
            utc_now=step_utc_clock(),
            env="eval",
            is_fixture=True,
            fixture_ref="cp-o1-o03-t02",
        )
        mgr = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
        )
        try:
            sid = (
                await mgr.create_session(CreateSessionRequest(command_id="o03-t02-open", mode="work"))
            ).session_id
            w0 = (await mgr.get_snapshot(sid)).pending
            assert w0 is not None
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="o03-t02-p1",
                    input=PromptInput(kind="prompt", wait_id=w0.id, text="Проверь srv-t02"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            client.assert_complete()

            evs = journal.list_events(scope_kind="session", scope_id=sid)
            # 2 ssh.attempt records on c-del-authfail + 0 child agent runs for it
            auth_attempts = [e for e in evs if e.kind == "ssh.attempt" and e.call_id == "c-del-authfail"]
            assert len(auth_attempts) == 2
            assert [a.payload["attempt_no"] for a in auth_attempts] == [1, 2]
            assert all(a.payload["outcome"] == "auth_rejected" for a in auth_attempts)
            assert not any(e.kind == "agent.started" and e.parent_call_id == "c-del-authfail" for e in evs)
            auth_fin = next(e for e in evs if e.kind == "tool.finished" and e.call_id == "c-del-authfail")
            assert auth_fin.payload["outcome"] == "error" and auth_fin.payload["error"]["code"] == "infra"

            # Exported delegate span for c-del-authfail carries 2 ssh.attempt Span.add_event records!
            spans = list(exporter.get_finished_spans())
            fail_del_span = next(
                s for s in spans if (s.attributes or {}).get("stackhand.call_id") == "c-del-authfail"
            )
            ssh_span_events = [ev for ev in fail_del_span.events if ev.name == "ssh.attempt"]
            assert len(ssh_span_events) == 2

            # Identical call_id="c-shared-id" across outer delegate (run_id=None) & inner handle read (run_id!=None)
            shared_fins = [e for e in evs if e.kind == "tool.finished" and e.call_id == "c-shared-id"]
            assert len(shared_fins) == 2
            outer_fin = next(e for e in shared_fins if e.run_id is None)
            inner_fin = next(e for e in shared_fins if e.run_id is not None)
            assert outer_fin.payload["name"] == "delegate" and outer_fin.payload["outcome"] == "ok"
            assert inner_fin.payload["name"] == "host.now_resources" and inner_fin.payload["outcome"] == "ok"
            assert outer_fin.span_id != inner_fin.span_id

            req = journal.list_request_records(session_id=sid)[0]
            assert_span_tree_parity(journal, spans, trace_id=req.trace_id)
        finally:
            await mgr.shutdown()
            telemetry.shutdown()
            engine.dispose()


@pytest.mark.asyncio
async def test_o03_t03_four_way_zero_vs_no_data_vs_gap_vs_truncation_and_empty_type_b_excerpt(
    tmp_path: Path,
) -> None:
    """O-03-T03: 4-way distinction (measured zero, no-data, pre-filter gap, truncation) + empty Type-B excerpts preserve window & observed_at."""
    executor = HandleExecutor()
    t0700 = unix_ts(2026, 10, 27, 7, 0, 0)
    t0715 = unix_ts(2026, 10, 27, 7, 15, 0)
    t0720 = unix_ts(2026, 10, 27, 7, 20, 0)
    t0730 = unix_ts(2026, 10, 27, 7, 30, 0)
    t0800 = unix_ts(2026, 10, 27, 8, 0, 0)
    t0400 = unix_ts(2026, 10, 27, 4, 0, 0)
    t0500 = unix_ts(2026, 10, 27, 5, 0, 0)

    db_file = tmp_path / "cp_o03_t03.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)
    journal.open_session("s-o03-t03", mode="work")
    req = journal.start_request(scope_kind="session", scope_id="s-o03-t03", request_kind="work_prompt")

    async with FixtureHost() as host:
        reader = host.make_reader(retry_delay_s=0.0)
        try:
            # 1. Full coverage with 404 events queried for status=502 -> measured ZERO!
            host.write_fixture_file(
                "/var/log/stackhand/web_errors.jsonl",
                to_jsonl(
                    cov_record("web_errors", "open", t0700, t0700, site="shop", input_id="access"),
                    event_record(
                        "web_error",
                        "web_errors",
                        t0715,
                        {"status_code": 404, "url": "/x"},
                        site="shop",
                        input_id="access",
                    ),
                    cov_record(
                        "web_errors", "advance", t0700, t0800, site="shop", input_id="access", timestamp=t0800
                    ),
                ),
            )
            out_zero = await executor.execute_with_telemetry(
                "web.errors",
                {"window": CANON_WORK_WINDOW_1, "status": 502},
                reader,
                HostRuntimeContext(),
                role="local",
                tags=("host", "web"),
            )
            assert isinstance(out_zero.result, Observation)
            assert (
                out_zero.result.data == []
                and out_zero.result.warnings == []
                and out_zero.result.truncated is False
            )
            assert (
                out_zero.meta.coverage_known is True
                and out_zero.meta.full_coverage is True
                and out_zero.meta.gap_count == 0
            )

            # 2. No data for period (only earlier [04:00, 05:00) coverage) -> HandleError(no-data-for-period)
            host.write_fixture_file(
                "/var/log/stackhand/web_errors.jsonl",
                to_jsonl(
                    cov_record("web_errors", "open", t0400, t0400, site="shop", input_id="access"),
                    cov_record("web_errors", "advance", t0400, t0500, site="shop", input_id="access"),
                ),
            )
            out_nodata = await executor.execute_with_telemetry(
                "web.errors",
                {"window": CANON_WORK_WINDOW_1, "status": 502},
                reader,
                HostRuntimeContext(),
                role="local",
                tags=("host", "web"),
            )
            assert (
                isinstance(out_nodata.result, HandleError) and out_nodata.result.code == "no-data-for-period"
            )
            assert (
                out_nodata.meta.missing_reason == "no_data_for_period"
                and out_nodata.meta.full_coverage is False
            )

            # 3. Coverage gap [07:20, 07:30) captured BEFORE status=502 filter (data=[] yet gap_count=1 + warning!)
            host.write_fixture_file(
                "/var/log/stackhand/web_errors.jsonl",
                to_jsonl(
                    cov_record("web_errors", "open", t0700, t0700, site="shop", input_id="access"),
                    cov_record("web_errors", "advance", t0700, t0720, site="shop", input_id="access"),
                    cov_record(
                        "web_errors", "gap", t0720, t0730, site="shop", input_id="access", reason="restart"
                    ),
                    cov_record("web_errors", "open", t0730, t0730, site="shop", input_id="access"),
                    cov_record("web_errors", "advance", t0730, t0800, site="shop", input_id="access"),
                ),
            )
            out_gap = await executor.execute_with_telemetry(
                "web.errors",
                {"window": CANON_WORK_WINDOW_1, "status": 502},
                reader,
                HostRuntimeContext(),
                role="local",
                tags=("host", "web"),
            )
            assert isinstance(out_gap.result, Observation)
            assert out_gap.result.data == []
            assert out_gap.meta.full_coverage is False and out_gap.meta.gap_count == 1
            assert out_gap.meta.has_warnings is True and len(out_gap.result.warnings) >= 1

            # 4. Truncated output (many distinct (site, status) rows under small token_limit)
            many_recs: list[dict[str, Any]] = [
                rec
                for s_idx in range(4)
                for rec in (
                    cov_record("web_errors", "open", t0700, t0700, site=f"site-{s_idx}", input_id="access"),
                    cov_record(
                        "web_errors", "advance", t0700, t0800, site=f"site-{s_idx}", input_id="access"
                    ),
                )
            ]
            for idx in range(40):
                many_recs.append(
                    event_record(
                        "web_error",
                        "web_errors",
                        t0715 + idx,
                        {"status_code": 500 + (idx % 10), "url": f"/api/v1/resource-{idx:03d}/detail"},
                        site=f"site-{idx % 4}",
                        input_id="access",
                        source_pos=f"f1@{idx}",
                    )
                )
            host.write_fixture_file("/var/log/stackhand/web_errors.jsonl", to_jsonl(*many_recs))
            out_trunc = await executor.execute_with_telemetry(
                "web.errors",
                {"window": CANON_WORK_WINDOW_1},
                reader,
                HostRuntimeContext(count_tokens=lambda s: len(s.encode("utf-8")), token_limit=600),
                role="local",
                tags=("host", "web"),
            )
            assert isinstance(out_trunc.result, Observation)
            assert out_trunc.result.truncated is True and out_trunc.meta.truncated is True
            assert out_trunc.meta.full_coverage is True

            # 5. Type-B excerpt with lines=[] preserves window & observed_at (distinct from execution wall clock) without changing Observation.wire()!
            fact_dt = datetime(2025, 3, 14, 9, 26, 53, tzinfo=UTC)
            fact_iso = "2025-03-14T09:26:53Z"
            ex_win = {"start": "2025-03-14T08:00:00Z", "end": "2025-03-14T09:00:00Z"}
            host.write_fixture_file("/var/log/app.log", "2025-03-14T08:10:00Z INFO healthy\n")
            out_empty_b = await executor.execute_with_telemetry(
                "host.log_excerpt",
                {"path": "/var/log/app.log", "window": ex_win, "filter": "NO_MATCH_999", "max_lines": 20},
                reader,
                HostRuntimeContext(clock=lambda: fact_dt),
                role="local",
                tags=("host",),
            )
            assert isinstance(out_empty_b.result, Observation)
            assert out_empty_b.result.data[0]["lines"] == []
            assert out_empty_b.result.observed_at == fact_iso
            wire_obj = json.loads(out_empty_b.result.wire())
            assert "telemetry_meta" not in wire_obj and "source_kind" not in wire_obj
            assert out_empty_b.meta.window_start == ex_win["start"]
            assert out_empty_b.meta.window_end == ex_win["end"]
            assert out_empty_b.meta.observed_at == fact_iso
            assert out_empty_b.meta.is_empty_result is True

            # Persist gap & empty-B results into JournalStore to verify end-to-end telemetry_meta preservation
            journal.record_tool_started(
                "s-o03-t03",
                call_id="c-t03-b",
                name="host.log_excerpt",
                args={
                    "path": "/var/log/app.log",
                    "window": ex_win,
                    "filter": "NO_MATCH_999",
                    "max_lines": 20,
                },
                tool_class="handle_b",
                parent_context=req.telemetry_parent,
            )
            journal.record_tool_finished(
                "s-o03-t03",
                call_id="c-t03-b",
                name="host.log_excerpt",
                args={
                    "path": "/var/log/app.log",
                    "window": ex_win,
                    "filter": "NO_MATCH_999",
                    "max_lines": 20,
                },
                outcome="ok",
                result=wire_obj,
                tool_class="handle_b",
                telemetry_meta=out_empty_b.meta.to_safe_dict(),
                parent_context=req.telemetry_parent,
            )
            journal.finish_request(req.request_id, outcome="answered")
            fin_b = journal.list_events(scope_kind="session", scope_id="s-o03-t03", kind="tool.finished")[0]
            assert fin_b.payload["telemetry_meta"]["observed_at"] == fact_iso
            assert fin_b.observed_at_utc != fact_iso  # execution wall clock != fact time!
        finally:
            telemetry.shutdown()
            engine.dispose()


@pytest.mark.asyncio
async def test_o03_t04_read_timeout_no_retry_executor_exception_and_crash_after_start_no_fabricated_outcome(
    tmp_path: Path,
) -> None:
    """O-03-T04: infra/timeout -> escalation with 0 read retries; executor exception -> system.error + internal_error; crash after tool.started -> 0 fabricated tool.finished."""
    db_file = tmp_path / "cp_o03_t04.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    repo = ServerRepository(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)

    try:
        # (a) infra/timeout -> escalation with 0 read retries!
        async with FixtureHost() as host:
            srv_ip = "192.0.2.134"
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-seed-o03t04",
                session_id="sess-seed-o03t04",
                server_id="srv-o03-t04",
                server_name="slow-1",
                ip=srv_ip,
                short_desc="Slow",
                full_desc="Ubuntu 24 Slow",
                tags=("host",),
            )
            read_calls = 0

            async def _timeout_override(_a: Any, _r: Any, _c: Any, _t: float) -> HandleError:
                nonlocal read_calls
                read_calls += 1
                return HandleError(
                    code="infra",
                    subcode="timeout",
                    comment="Таймаут чтения хоста.",
                    example="повторить чтение позже",
                )

            client = make_i06_client(
                [
                    tool_reply(
                        "delegate", {"server-name": "slow-1", "prompt": "Проверь хост"}, call_id="c-t04-del"
                    ),
                    tool_reply("host.now_resources", {}, call_id="c-t04-read"),
                    tool_reply(
                        "escalate", {"kind": "infra", "text": "Таймаут чтения хоста."}, call_id="c-t04-esc"
                    ),
                    tool_reply(
                        "answer-user",
                        {"text": "Не удалось прочитать slow-1 из-за таймаута."},
                        call_id="c-t04-ans",
                    ),
                ],
                fixture_ref="cp-o1-o03-t04",
            )
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0),
                server_repo=repo,
                journal=journal,
                connection_factory=make_fixture_connection_factory({srv_ip: host}),
                host_runtime_context_factory=make_fixed_host_context(),
                fixture_handle_overrides={
                    "host.now_resources": FixtureHandleOverride(
                        handler=_timeout_override, fixture_ref="fixture://cp-o1/timeout"
                    )
                },
                utc_now=step_utc_clock(),
                env="eval",
                is_fixture=True,
                fixture_ref="cp-o1-o03-t04",
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )
            try:
                sid_a = (
                    await mgr.create_session(CreateSessionRequest(command_id="t04-a-open", mode="work"))
                ).session_id
                w0 = (await mgr.get_snapshot(sid_a)).pending
                assert w0 is not None
                await mgr.submit_input(
                    sid_a,
                    SessionInputRequest(
                        command_id="t04-a-p1",
                        input=PromptInput(kind="prompt", wait_id=w0.id, text="Проверь slow-1"),
                    ),
                )
                await mgr.wait_for_background_step(sid_a)
                client.assert_complete()
                assert read_calls == 1  # Strictly 0 automatic read retries!
                evs_a = journal.list_events(scope_kind="session", scope_id=sid_a)
                esc = next(e for e in evs_a if e.kind == "agent.finished")
                assert esc.payload["outcome"] == "escalate" and esc.payload["escalation_kind"] == "infra"
            finally:
                await mgr.shutdown()

        # (b) Unexpected executor exception -> system.error with step + internal_error
        journal.open_session("s-o03-t04-exc", mode="work")
        req_b = journal.start_request(
            scope_kind="session", scope_id="s-o03-t04-exc", request_kind="work_prompt"
        )
        ws_b = WorkGraphState(
            thread_id="s-o03-t04-exc",
            initial_prompt="Test",
            initial_prompt_received_at=DEFAULT_PROMPT_DT,
        )
        loc_b = LocalAgentRunState(
            thread_id="s-o03-t04-exc",
            run_id="run-exc",
            parent_call_id="c-del-exc",
            prompt="Check",
            server_projection=LocalAgentServerProjection(
                full_desc="S",
                tags_full_desc={"host": "Linux"},
            ),
            server_tags=("host",),
            server_id="srv-1",
        )

        async def _boom_exec(_r: ActionExecutionRequest) -> Any:
            raise RuntimeError("unexpected_executor_crash")

        dec_b = await adispatch_turn(
            make_scripted_tool_reply("host.now_resources", {}, call_id="c-boom"),
            state=loc_b,
            tools=build_tools("local_agent", tags=("host",), handle_catalog=available),
            executor=_boom_exec,
            session_state=ws_b,
            event_sink=JournalStoreDispatchSink(journal),
            meta=TurnMetadata(
                session_id="s-o03-t04-exc",
                turn_id="t-exc",
                model_call_id="mc-exc",
                run_id="run-exc",
                parent_call_id="c-del-exc",
                parent_context=req_b.telemetry_parent,
            ),
        )
        assert dec_b.kind == "close" and dec_b.close_reason == "internal_error"
        sys_errs_b = journal.list_events(scope_kind="session", scope_id="s-o03-t04-exc", kind="system.error")
        assert len(sys_errs_b) == 1 and bool(sys_errs_b[0].payload.get("step"))
        journal.finish_request(req_b.request_id, outcome="internal_error", close_reason="internal_error")

        # (c) Crash after tool.started -> incomplete trace, ZERO fabricated tool.finished!
        journal.open_session("s-o03-t04-crash", mode="work")
        req_c = journal.start_request(
            scope_kind="session", scope_id="s-o03-t04-crash", request_kind="work_prompt"
        )
        journal.record_tool_started(
            "s-o03-t04-crash",
            call_id="c-crash-open",
            name="host.now_resources",
            args={},
            tool_class="handle_b",
            parent_context=req_c.telemetry_parent,
        )
        # Simulate abrupt process exit: release spans without fabricating tool.finished or request.finished!
        journal.release_request_spans(req_c.request_id, error_code="process_shutdown")
        assert (
            journal.list_events(scope_kind="session", scope_id="s-o03-t04-crash", kind="tool.finished") == []
        )
        rep_c = lookup_trace(req_c.trace_id, engine=engine)
        assert rep_c.incomplete is True
        assert any(g.code == "missing_request_terminal" for g in rep_c.gaps)
    finally:
        telemetry.shutdown()
        engine.dispose()


@pytest.mark.asyncio
async def test_o03_t05_nul_byte_03_5_parity_mixed_inspection_fixture_idempotent_retry_and_ssh_loss(
    tmp_path: Path,
) -> None:
    """O-03-T05: 03.5 NUL-byte parity (Local & Inspector), mixed fixture+live inspection, idempotent retry, SSH loss -> inspection_access_lost."""
    # 1. 03.5 NUL-byte parity on BOTH LocalHandleDispatcher & InspectorHandleDispatcher
    local_override_calls = 0
    insp_override_calls = 0

    async def _loc_ov(_a: Any, _r: Any, _c: Any, _t: float) -> Observation:
        nonlocal local_override_calls
        local_override_calls += 1
        return Observation(observed_at="2026-10-27T10:00:00Z", data=[])

    async def _insp_ov(_a: Any, _r: Any, _c: Any, _t: float) -> Observation:
        nonlocal insp_override_calls
        insp_override_calls += 1
        return Observation(observed_at="2026-10-27T10:00:00Z", data=[])

    loc_disp = LocalHandleDispatcher(
        fixture_handle_overrides={
            "host.path_size": FixtureHandleOverride(handler=_loc_ov, fixture_ref="fixture://local/path_size")
        }
    )
    insp_disp = InspectorHandleDispatcher(
        fixture_handle_overrides={
            "insp.path_check": FixtureHandleOverride(
                handler=_insp_ov, fixture_ref="fixture://insp/path_check"
            )
        }
    )
    out_loc = await loc_disp.execute(
        ActionExecutionRequest(
            role="local_agent", name="host.path_size", call_id="c-nul-l", arguments={"path": "/var\x00/x"}
        ),
        reader=None,
        context=HostRuntimeContext(),
        server_tags=("host",),
    )
    out_insp = await insp_disp.execute(
        ActionExecutionRequest(
            role="inspector", name="insp.path_check", call_id="c-nul-i", arguments={"path": "/etc\x00/y"}
        ),
        reader=cast(HostReader, object()),
        host_context=HostRuntimeContext(),
    )
    assert local_override_calls == 0 and insp_override_calls == 0
    assert isinstance(out_loc.result, HandleError) and out_loc.result.code == "invalid-param"
    assert out_loc.is_fixture is False and out_loc.fixture_ref is None
    assert isinstance(out_insp.result, HandleError) and out_insp.result.code == "invalid-param"
    assert out_insp.is_fixture is False and out_insp.fixture_ref is None

    # 2. Mixed inspection (1 fixture handle + 1 live FixtureHost handle) + idempotent event retry + SSH loss -> inspection_access_lost!
    db_file = tmp_path / "cp_o03_t05.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    repo = ServerRepository(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)

    async with FixtureHost() as host:
        configure_inspection_host(host)
        allow_install_profiles(host, ("host",))

        async def _fix_os(_a: Any, _r: Any, _c: Any, _t: float) -> Observation:
            return Observation(
                observed_at="2026-10-27T10:00:00Z",
                data=[{"os": "Ubuntu 24.04"}],
                warnings=[],
                truncated=False,
            )

        installer = ScriptedReconcilableInstaller()
        client = make_a05_client(
            [
                tool_reply("insp.os_packages", {}, call_id="c-insp-fix"),
                tool_reply("insp.services_processes", {}, call_id="c-insp-live"),
                tool_reply(
                    "submit",
                    {"full-desc": "Ubuntu 24", "tags": ["host"], "tags-full-desc": {"host": "Linux"}},
                    call_id="c-insp-sub",
                ),
                tool_reply(
                    "confirmation",
                    {"server-name": "t05-mix", "short-desc": "Mix", "tags-short-desc": {"host": "Linux"}},
                    call_id="c-insp-card",
                ),
            ],
            fixture_ref="cp-o1-t05-mix",
        )
        deps = AddGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0),
            server_repo=repo,
            journal=journal,
            installer=installer,
            connection_factory=make_add_connection_factory(host),
            fixture_handle_overrides={
                "insp.os_packages": FixtureHandleOverride(
                    handler=_fix_os, fixture_ref="fixture://cp-o1/insp-os"
                )
            },
            utc_now=step_utc_clock(),
            env="eval",
            is_fixture=False,
        )
        mgr = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(add_graph=build_add_graph(deps)),
        )
        try:
            sid, _ = await admit_and_start_add_session(mgr, host)
            await mgr.wait_for_background_step(sid)
            await mgr.submit_input(
                sid, SessionInputRequest(command_id="t05-stop", input=StopInput(kind="stop"))
            )
            client.assert_complete()

            tool_fins = {
                e.call_id: e
                for e in journal.list_events(scope_kind="session", scope_id=sid, kind="tool.finished")
            }
            assert tool_fins["c-insp-fix"].is_fixture is True
            assert tool_fins["c-insp-fix"].fixture_ref == "fixture://cp-o1/insp-os"
            assert tool_fins["c-insp-live"].is_fixture is False
            assert tool_fins["c-insp-live"].fixture_ref is None

            # Idempotent re-delivery of tool.finished -> 0 duplicate row or span!
            orig_ev = tool_fins["c-insp-live"]
            dup_pos = journal.record_tool_finished(
                sid,
                call_id="c-insp-live",
                name=orig_ev.payload["name"],
                args=orig_ev.payload["args"],
                outcome="ok",
                result=orig_ev.payload["result"],
                role=orig_ev.role,
                turn_id=orig_ev.turn_id,
                model_call_id=orig_ev.model_call_id,
                tool_class=orig_ev.payload.get("tool_class"),
                duration_ns=orig_ev.duration_ns,
                wire_str=orig_ev.payload.get("wire_str"),
                telemetry_meta=orig_ev.payload.get("telemetry_meta"),
                safe_output=orig_ev.payload.get("safe_output"),
                event_id=orig_ev.event_id,
                ts=orig_ev.ts,
            )
            assert dup_pos.deduplicated is True and dup_pos.seq == orig_ev.seq
            assert (
                len(
                    [
                        s
                        for s in exporter.get_finished_spans()
                        if (s.attributes or {}).get("stackhand.call_id") == "c-insp-live"
                    ]
                )
                == 1
            )

            # 3. SSH loss during inspection -> inspection_access_lost, 0 installs!
            async def _ssh_loss_ov(_a: Any, _r: Any, _c: Any, _t: float) -> HandleError:
                return HandleError(
                    code="infra",
                    subcode="unreachable",
                    comment="Потеряна связь SSH.",
                    example="проверить доступность SSH",
                )

            client_loss = make_a05_client(
                [tool_reply("insp.services_processes", {}, call_id="c-insp-lost")],
                fixture_ref="cp-o1-t05-loss",
            )
            deps_loss = AddGraphDeps(
                turn_runner=TurnRunner(client_loss, get_real_qwen38_gate(), timeout_s=30.0),
                server_repo=repo,
                journal=journal,
                installer=installer,
                connection_factory=make_add_connection_factory(host),
                fixture_handle_overrides={
                    "insp.services_processes": FixtureHandleOverride(
                        handler=_ssh_loss_ov, fixture_ref="fixture://cp-o1/ssh-lost"
                    )
                },
                utc_now=step_utc_clock(),
                env="eval",
                is_fixture=True,
                fixture_ref="cp-o1-t05-loss",
            )
            mgr_loss = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(add_graph=build_add_graph(deps_loss)),
            )
            try:
                sid_loss, _ = await admit_and_start_add_session(
                    mgr_loss, host, conn_ip="192.0.2.59", operation_id="op-t05-loss"
                )
                await mgr_loss.wait_for_background_step(sid_loss)
                snap_loss = await mgr_loss.get_snapshot(sid_loss)
                assert snap_loss.closed is not None and snap_loss.closed.reason == "inspection_access_lost"
                assert installer.install_calls == []
            finally:
                await mgr_loss.shutdown()
        finally:
            await mgr.shutdown()
            telemetry.shutdown()
            engine.dispose()


@given(
    dup_front_count=st.integers(min_value=1, max_value=3),
    include_api=st.booleans(),
    api_new_write=st.booleans(),
    confirm_repeats=st.integers(min_value=1, max_value=3),
)
@example(dup_front_count=2, include_api=False, api_new_write=True, confirm_repeats=2)
@example(dup_front_count=1, include_api=True, api_new_write=False, confirm_repeats=2)
@example(dup_front_count=1, include_api=True, api_new_write=True, confirm_repeats=3)
@settings(database=None, max_examples=25, deadline=None)
def test_o03_t06_hypothesis_03e_preflight_confirm_idempotency_and_mandatory_inputs_new_write(
    dup_front_count: int,
    include_api: bool,
    api_new_write: bool,
    confirm_repeats: int,
) -> None:
    """O-03-T06 (03e Hypothesis): duplicate input A never satisfies missing input B; new_write=True per input; double confirm -> 1 intent & 1 install."""
    portal_spec = build_portal_web_manifest(manifest_version="v0.4-portal")
    records: list[dict[str, Any]] = [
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
            "src": "web_probes",
            "kind": "periodic",
            "v": "1",
            "site": "portal",
            "observed": "2026-12-18T10:00:00Z",
            "new_write": True,
        },
    ]
    for i in range(dup_front_count):
        records.append(
            {
                "profile": "web",
                "src": "web_errors",
                "kind": "event",
                "v": "1",
                "site": "portal",
                "input": "front",
                "observed": f"2026-12-18T10:00:0{i}Z",
                "new_write": True,
            }
        )
    if include_api:
        records.append(
            {
                "profile": "web",
                "src": "web_errors",
                "kind": "event",
                "v": "1",
                "site": "portal",
                "input": "api",
                "observed": "2026-12-18T10:00:09Z",
                "new_write": api_new_write,
            }
        )

    receipt = InstallReceipt(
        operation_id="op-hyp-t06",
        server_id="srv-hyp-t06",
        outcome="ready",
        applied=("host", "web"),
        records=tuple(records),
    )
    verdict = validate_install_receipt(
        receipt,
        expected_operation_id="op-hyp-t06",
        expected_server_id="srv-hyp-t06",
        manifest_spec=portal_spec,
    )
    expected_valid = include_api and api_new_write
    assert verdict.valid is expected_valid
    by_input = {(m["src"], m["input"]): m for m in verdict.mandatory_inputs}
    assert by_input[("web_errors", "front")]["matched"] is True
    assert by_input[("web_errors", "api")]["matched"] is expected_valid

    # Also verify preflight reject (operation scope) + successful preflight link + N repeated confirms -> strictly 1 install!
    async def _run_confirm_idempotency() -> None:
        with tempfile.TemporaryDirectory() as td:
            eng = create_sqlite_engine(f"sqlite:///{Path(td) / 't06.sqlite'}")
            create_schema(eng)
            repo = ServerRepository(eng)
            j = JournalStore(eng, env="client")
            entered = asyncio.Event()
            release = asyncio.Event()
            inst = GateToolkitInstaller(entered, release)
            app = create_app(
                engine=eng,
                server_repo=repo,
                journal=j,
                runner=LangGraphSessionRunner(
                    add_graph=build_scripted_add_graph(AddScriptConfig(fixed_server_id="srv-hyp-idemp"))
                ),
                preflight_checker=ScriptedPreflightChecker(
                    [
                        PreflightCheckResult(ok=False, code="ssh_unreachable", message="fail"),
                        PreflightCheckResult(ok=True, applicable_profiles=("host",)),
                    ]
                ),
                installer=inst,
                env="client",
            )
            try:
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://testserver"
                ) as http:
                    form = {
                        "conn-ip": "192.0.2.66",
                        "conn-user": "ops",
                        "conn-ssh-key": CANON_SSH_KEY,
                        "description": "Hyp T06",
                    }
                    r_bad = await http.post("/servers/preflight", json=form)
                    assert r_bad.status_code == 422
                    assert len(j.list_request_records(scope_kind="operation")) == 1
                    r_ok = await http.post("/servers/preflight", json=form)
                    assert r_ok.status_code == 200
                    pf_op = r_ok.json()["operation_id"]
                    s_add = (
                        await http.post(
                            "/sessions",
                            json={
                                "mode": "add",
                                "command_id": "hyp-open",
                                "admission_id": r_ok.json()["admission_id"],
                            },
                        )
                    ).json()["session_id"]
                    c_snap = await wait_for_snapshot(
                        http, s_add, lambda s: s["pending"] and s["pending"]["kind"] == "card"
                    )
                    wid = c_snap["pending"]["id"]
                    first_receipt = (
                        await http.post(
                            f"/sessions/{s_add}/input",
                            json={"command_id": "hyp-conf", "input": {"kind": "confirm", "wait_id": wid}},
                        )
                    ).json()
                    await asyncio.wait_for(entered.wait(), timeout=3.0)
                    for _ in range(confirm_repeats - 1):
                        dup_r = await http.post(
                            f"/sessions/{s_add}/input",
                            json={"command_id": "hyp-conf", "input": {"kind": "confirm", "wait_id": wid}},
                        )
                        assert dup_r.status_code == 200 and dup_r.json() == first_receipt
                    release.set()
                    done = await wait_for_snapshot(http, s_add, lambda s: s["closed"] is not None)
                    assert done["closed"]["reason"] == "added"
                    assert len(inst.calls) == 1
                    add_req = j.list_request_records(session_id=s_add)[0]
                    assert add_req.preflight_operation_id == pf_op
            finally:
                await app.state.services.session_manager.shutdown()
                eng.dispose()

    asyncio.run(_run_confirm_idempotency())


@given(
    outcome_kind=st.sampled_from(["failed_clean", "failed_residual", "unknown_missing_receipt"]),
    residual_count=st.integers(min_value=1, max_value=3),
)
@example(outcome_kind="failed_clean", residual_count=1)
@example(outcome_kind="failed_residual", residual_count=2)
@example(outcome_kind="unknown_missing_receipt", residual_count=1)
@settings(database=None, max_examples=25, deadline=None)
def test_o03_t07_hypothesis_03e_failed_clean_failed_residual_and_unknown_install_outcomes(
    outcome_kind: str,
    residual_count: int,
) -> None:
    """O-03-T07 (03e Hypothesis): failed_clean vs failed_residual (warning + residual) vs unresolved unknown (0 save, 0 retry, 0 auto-cleanup)."""
    host_spec = build_host_only_manifest()
    creds = TransportCredentials(ip="192.0.2.77", user="stackhand", _ssh_key=SecretStr(TEST_SSH_KEY))
    residual_paths = tuple(f"/etc/telegraf/telegraf.d/stackhand-res-{i}.conf" for i in range(residual_count))

    async def _run_case() -> None:
        with tempfile.TemporaryDirectory() as td:
            eng, repo, journal = make_sqlite_env(Path(td), f"t07_{outcome_kind}.sqlite")
            try:
                if outcome_kind == "failed_clean":
                    installer = PlainNonReconcilableInstaller(
                        install_receipt_factory=lambda intent: InstallReceipt(
                            operation_id=intent.operation_id,
                            server_id=intent.server_id,
                            outcome="failed_clean",
                            applied=("host",),
                            residual=(),
                            failure_step="telegraf_verify",
                        )
                    )
                elif outcome_kind == "failed_residual":
                    installer = PlainNonReconcilableInstaller(
                        install_receipt_factory=lambda intent: InstallReceipt(
                            operation_id=intent.operation_id,
                            server_id=intent.server_id,
                            outcome="failed_residual",
                            applied=("host",),
                            residual=residual_paths,
                            failure_step="telegraf_verify",
                        )
                    )
                else:
                    installer = PlainNonReconcilableInstaller(
                        install_receipt_factory=lambda intent: InstallReceipt(
                            operation_id=intent.operation_id,
                            server_id=intent.server_id,
                            outcome="unknown",
                            applied=(),
                            residual=(),
                            failure_step="ssh_drop_mid_install",
                        )
                    )

                deps = AddGraphDeps(
                    turn_runner=TurnRunner(make_i06_client([]), get_real_qwen38_gate(), timeout_s=30.0),
                    journal=journal,
                    server_repo=repo,
                    installer=installer,
                    transport_credentials=creds,
                    rights_rechecker=_StubRightsRechecker(ok=True),
                    manifest_spec=host_spec,
                    manifest_version="v0.4-min",
                    fixed_server_id="srv-t07-hyp",
                    utc_now=step_utc_clock(),
                )
                add_st = _make_admitted_add_state(session_id="sess-t07-hyp")
                out = (
                    await build_add_graph(deps)
                    .compile()
                    .nodes["install_toolkit"]
                    .ainvoke(
                        {
                            "session_id": "sess-t07-hyp",
                            "operation_id": "op-t07-hyp",
                            "add_state": add_state_to_dict(add_st),
                            "confirmed_wait_id": "w-card-1",
                        },
                        config={"configurable": {"thread_id": "sess-t07-hyp"}},
                    )
                )
                # ZERO server saved, strictly 1 install call (no retries!), ZERO auto-cleanup compensations!
                assert repo.list_servers_public() == []
                assert len(installer.install_calls) == 1
                assert installer.compensate_calls == []

                evs = journal.list_events(scope_kind="session", scope_id="sess-t07-hyp")
                inst_steps = [
                    e
                    for e in evs
                    if e.kind == "add.step"
                    and e.payload.get("step") == "install"
                    and e.payload.get("outcome") != "started"
                ]
                assert len(inst_steps) == 1
                inst_step = inst_steps[0]
                if outcome_kind == "failed_clean":
                    assert out["close_reason"] == "install_failed"
                    assert inst_step.payload["outcome"] == "failed_clean"
                    assert inst_step.payload.get("residual", []) == []
                elif outcome_kind == "failed_residual":
                    assert out["close_reason"] == "install_failed"
                    assert inst_step.payload["outcome"] == "failed_residual"
                    assert tuple(inst_step.payload["residual"]) == residual_paths
                    assert out.get("final_message") is not None
                else:
                    assert out["close_reason"] == "internal_error"
                    assert out["needs_reconciliation"] is True
                    assert inst_step.payload["outcome"] == "unknown"
            finally:
                eng.dispose()

    asyncio.run(_run_case())


@given(
    scenario=st.sampled_from(
        [
            "owned_row_committed",
            "foreign_row_present",
            "db_unavailable_reconcile",
            "unsettled_tx",
            "absent_missing_intent",
            "absent_foreign_server_id_intent",
            "absent_owned_intent_can_compensate",
        ]
    )
)
@example(scenario="absent_foreign_server_id_intent")
@example(scenario="absent_owned_intent_can_compensate")
@example(scenario="owned_row_committed")
@example(scenario="unsettled_tx")
@settings(database=None, max_examples=25, deadline=None)
def test_o03_t08_hypothesis_03e_commit_reconcile_and_foreign_server_id_zero_compensations(
    scenario: str,
) -> None:
    """O-03-T08 (03e Hypothesis): File-backed SQLite + open_independent_session; foreign server_id intent -> STRICTLY 0 compensations!"""
    host_spec = build_host_only_manifest()
    creds = TransportCredentials(ip="192.0.2.88", user="stackhand", _ssh_key=SecretStr(TEST_SSH_KEY))

    async def _run_reconcile() -> None:
        with tempfile.TemporaryDirectory() as td:
            db_file = Path(td) / f"t08_{scenario}.sqlite"
            eng = create_sqlite_engine(f"sqlite:///{db_file}")
            create_schema(eng)
            repo = ServerRepository(eng)
            journal = JournalStore(eng, env="eval")
            sid = f"sess-t08-{scenario}"
            op_id = f"op-t08-{scenario}"
            expected_srv = "srv-t08-owned"

            def _seed_intent(operation_id: str, server_id: str, ip: str = "192.0.2.88") -> InstallIntent:
                return repo.create_install_intent(
                    operation_id=operation_id,
                    session_id=sid,
                    card_revision=1,
                    manifest_version="v0.4-min",
                    conn_ip=ip,
                    conn_user="stackhand",
                    ssh_key=TEST_SSH_KEY,
                    server_name="prod-t08",
                    short_desc="T08",
                    full_desc="Ubuntu 24.04",
                    tags=("host",),
                    tags_short_desc={"host": "Linux"},
                    tags_full_desc={"host": "Linux"},
                    inspected_on=date(2026, 12, 18),
                    server_id=server_id,
                    install_spec=host_spec.to_install_spec_dict(),
                )

            try:
                inst = ScriptedReconcilableInstaller()
                commit_hook: Any = None

                if scenario == "owned_row_committed":
                    intent = _seed_intent(op_id, expected_srv)

                    # Commit row inside independent connection, then raise StorageUnavailableError simulating lost ACK!
                    def _commit_then_drop_ack(r: ServerRepository, _i: Any) -> Any:
                        with open_independent_session(eng) as indep:
                            r.commit_server_from_intent_in_session(
                                indep, intent.operation_id, intent.server_id, ready_verified=True
                            )
                            indep.commit()
                        raise StorageUnavailableError("ACK lost after commit succeeded")

                    commit_hook = _commit_then_drop_ack
                elif scenario == "foreign_row_present":
                    _seed_intent(op_id, expected_srv)
                    foreign_intent = _seed_intent("op-foreign-99", "srv-foreign-99")
                    repo.commit_server_from_intent(
                        foreign_intent.operation_id, foreign_intent.server_id, ready_verified=True
                    )
                elif scenario == "db_unavailable_reconcile":
                    _seed_intent(op_id, expected_srv)

                    def _drop_db(_r: Any, _i: Any) -> Any:
                        with eng.begin() as conn:
                            conn.execute(text("DROP TABLE servers"))
                        raise StorageUnavailableError("DB vanished")

                    commit_hook = _drop_db
                elif scenario == "unsettled_tx":
                    _seed_intent(op_id, expected_srv)
                    commit_hook = lambda _r, _i: (_ for _ in ()).throw(
                        UnsettledCommitTransactionError("SQLite commit still unsettled")
                    )
                elif scenario == "absent_missing_intent":
                    pass  # No intent seeded at all
                elif scenario == "absent_foreign_server_id_intent":
                    # CRITICAL O-03-T08: intent exists for op_id, absent + can_compensate=True, BUT intent.server_id is FOREIGN!
                    _seed_intent(op_id, "srv-FOREIGN-MISMATCH")
                elif scenario == "absent_owned_intent_can_compensate":
                    _seed_intent(op_id, expected_srv)
                    commit_hook = lambda _r, _i: (_ for _ in ()).throw(
                        StorageUnavailableError("clean rollback before commit")
                    )

                deps = AddGraphDeps(
                    turn_runner=TurnRunner(make_i06_client([]), get_real_qwen38_gate(), timeout_s=30.0),
                    journal=journal,
                    server_repo=repo,
                    installer=inst,
                    transport_credentials=creds,
                    commit_hook=commit_hook,
                    utc_now=step_utc_clock(),
                )
                add_st = _make_admitted_add_state(session_id=sid)
                verified = verified_install_to_dict(
                    VerifiedInstallHandoff(
                        operation_id=op_id,
                        server_id=expected_srv,
                        manifest_version="v0.4-min",
                        server_name="prod-t08",
                        ip="192.0.2.88",
                        card_revision=1,
                        applied=("host",),
                        records_count=1,
                        ready_verified=True,
                    )
                )
                out = (
                    await build_add_graph(deps)
                    .compile()
                    .nodes["save_server"]
                    .ainvoke(
                        {
                            "session_id": sid,
                            "operation_id": op_id,
                            "install_operation_id": op_id,
                            "add_state": add_state_to_dict(add_st),
                            "verified_install": verified,
                        },
                        config={"configurable": {"thread_id": sid}},
                    )
                )

                if scenario == "owned_row_committed":
                    assert out["close_reason"] == "added"
                    assert inst.compensate_calls == []
                elif scenario == "absent_owned_intent_can_compensate":
                    assert out["close_reason"] == "internal_error"
                    assert out["install_compensated"] is True
                    assert len(inst.compensate_calls) == 1
                else:
                    # Foreign row, DB unavailable, unsettled tx, missing intent, AND foreign server_id intent -> STRICTLY 0 compensations!
                    assert out["close_reason"] == "internal_error"
                    assert out["install_compensated"] is False
                    assert inst.compensate_calls == []
                    if scenario == "absent_foreign_server_id_intent":
                        evs = journal.list_events(scope_kind="session", scope_id=sid)
                        rec_ev = next(
                            e for e in evs if e.kind == "add.step" and e.payload["step"] == "commit_reconcile"
                        )
                        assert rec_ev.payload["reconcile_status"] == "absent"
                        assert rec_ev.payload["can_compensate"] is True
                        assert rec_ev.payload["intent_server_id_matches"] is False
                        assert rec_ev.payload["compensation_executed"] is False
            finally:
                eng.dispose()

    asyncio.run(_run_reconcile())


@pytest.mark.asyncio
async def test_o03_t09_delete_unreachable_server_and_readd_same_ip_isolated(
    tmp_path: Path,
) -> None:
    """O-03-T09: Delete unreachable server -> operation scope + warning + DB deleted; re-add same IP -> new server_id isolated, old ID 404."""
    db_file = tmp_path / "cp_o03_t09.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    repo = ServerRepository(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)

    unreachable_remover = StaticRemover(
        ServerRemovalResult(
            host_reachable=False,
            cleanup_outcome="host_unreachable",
            residual=(),
            warning="Сервер недоступен; строка удалена из базы, очистка хоста не выполнена.",
        )
    )
    del_svc = ServerDeletionService(servers=repo, journal=journal, remover=unreachable_remover)
    app = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        runner=LangGraphSessionRunner(
            add_graph=build_scripted_add_graph(AddScriptConfig(fixed_server_id="srv-readded-new"))
        ),
        preflight_checker=ScriptedPreflightChecker(
            [PreflightCheckResult(ok=True, applicable_profiles=("host",))]
        ),
        deletion_service=del_svc,
        env="eval",
        telemetry=telemetry,
    )

    try:
        # Seed original server at 192.0.2.209
        orig_intent = repo.create_install_intent(
            operation_id="op-orig-209",
            session_id="sess-orig-209",
            card_revision=1,
            manifest_version="v0.4-min",
            conn_ip="192.0.2.209",
            conn_user="ops",
            ssh_key=CANON_SSH_KEY,
            server_name="srv-old-209",
            short_desc="Old",
            full_desc="Old server",
            tags=("host",),
            tags_short_desc={"host": "Linux"},
            tags_full_desc={"host": "Linux"},
            inspected_on=date(2026, 10, 27),
            server_id="srv-orig-209",
        )
        repo.commit_server_from_intent(orig_intent.operation_id, orig_intent.server_id, ready_verified=True)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as http:
            # 1. Delete unreachable server via real ServerDeletionService
            r_del = await http.delete("/servers/srv-orig-209")
            assert r_del.status_code == 200
            del_body = r_del.json()
            assert del_body["host_reachable"] is False
            assert del_body["cleanup_outcome"] == "host_unreachable"
            assert del_body["warning"] is not None

            # Old server_id returns 404!
            assert (await http.get("/servers/srv-orig-209")).status_code == 404

            del_reqs = [
                r for r in journal.list_request_records(scope_kind="operation") if r.request_kind == "delete"
            ]
            assert len(del_reqs) == 1 and del_reqs[0].session_id is None
            del_ev = journal.list_events(
                scope_kind="operation", scope_id=del_reqs[0].scope_id, kind="server.deleted"
            )[0]
            assert del_ev.payload["db_deleted"] is True and del_ev.payload["warning_shown"] is True

            # 2. Re-add SAME IP 192.0.2.209 -> new server_id cleanly isolated!
            pf = await http.post(
                "/servers/preflight",
                json={
                    "conn-ip": "192.0.2.209",
                    "conn-user": "ops",
                    "conn-ssh-key": CANON_SSH_KEY,
                    "description": "Свежий сервер на том же IP",
                },
            )
            assert pf.status_code == 200
            s_add = (
                await http.post(
                    "/sessions",
                    json={
                        "mode": "add",
                        "command_id": "t09-readd",
                        "admission_id": pf.json()["admission_id"],
                    },
                )
            ).json()["session_id"]
            c_snap = await wait_for_snapshot(
                http, s_add, lambda s: s["pending"] and s["pending"]["kind"] == "card"
            )
            await http.post(
                f"/sessions/{s_add}/input",
                json={
                    "command_id": "t09-readd-conf",
                    "input": {"kind": "confirm", "wait_id": c_snap["pending"]["id"]},
                },
            )
            done = await wait_for_snapshot(http, s_add, lambda s: s["closed"] is not None)
            assert done["closed"]["reason"] == "added"

            # New server exists with new ID, old ID stays 404!
            r_new = await http.get("/servers/srv-readded-new")
            assert r_new.status_code == 200 and r_new.json()["ip"] == "192.0.2.209"
            assert (await http.get("/servers/srv-orig-209")).status_code == 404
            new_meta = repo.get_server_lifecycle_meta("srv-readded-new")
            assert new_meta.server_id != "srv-orig-209" and new_meta.operation_id != "op-orig-209"
    finally:
        await app.state.services.session_manager.shutdown()
        telemetry.shutdown()
        engine.dispose()


@pytest.mark.asyncio
async def test_o03_t10_tool_canary_sweep_across_eval_and_client_envs(
    tmp_path: Path,
) -> None:
    """O-03-T10: Control markers in credentials, excerpt, error, fixture_ref across eval & client -> 0 leaks; client keeps local correlation with 0 export."""
    m_key = "CP_O1_T10_CRED_CANARY_8801"
    m_excerpt = "CP_O1_T10_EXCERPT_CANARY_8802"
    m_err = "CP_O1_T10_ERR_CANARY_8803"
    m_fixref = "CP_O1_T10_FIXREF_CANARY_8804"
    ssh_pem = f"-----BEGIN OPENSSH PRIVATE KEY-----\n{m_key}\n-----END OPENSSH PRIVATE KEY-----"
    markers = (m_key, m_excerpt, m_err, m_fixref)

    for env_name in ("eval", "client"):
        db_file = tmp_path / f"cp_o03_t10_{env_name}.sqlite"
        log_file = tmp_path / f"cp_o03_t10_{env_name}.jsonl"
        engine = create_sqlite_engine(f"sqlite:///{db_file}")
        create_schema(engine)
        logger = configure_json_file_logger(
            log_file, logger_name=f"stackhand.cp_o1.o03_t10.{env_name}", env=env_name
        )
        exporter = InMemorySpanExporter()
        telemetry = (
            TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
            if env_name == "eval"
            else TelemetryRecorder.disabled(env="client")
        )
        journal = JournalStore(
            engine,
            env=env_name,
            fallback_logger=logger,
            event_logger=logger,
            telemetry=telemetry,
        )
        try:
            journal.open_session(f"s-t10-{env_name}", mode="work")
            req = journal.start_request(
                scope_kind="session", scope_id=f"s-t10-{env_name}", request_kind="work_prompt"
            )

            # Excerpt observation with marker
            obs = Observation(
                observed_at="2026-10-27T10:00:00Z",
                data=[{"path": "/var/log/app.log", "lines": [f"ERROR token={m_excerpt}"]}],
                warnings=[],
                truncated=False,
            )
            safe_in_1 = build_safe_tool_input(
                "host.log_excerpt", {"path": "/var/log/app.log", "filter": m_excerpt}
            )
            safe_out_1 = build_safe_tool_output("host.log_excerpt", "ok", result=json.loads(obs.wire()))
            journal.record_tool_started(
                f"s-t10-{env_name}",
                call_id="c-t10-ex",
                name="host.log_excerpt",
                args={"path": "/var/log/app.log", "filter": m_excerpt},
                tool_class="handle_b",
                safe_input=safe_in_1,
                parent_context=req.telemetry_parent,
            )
            journal.record_tool_finished(
                f"s-t10-{env_name}",
                call_id="c-t10-ex",
                name="host.log_excerpt",
                args={"path": "/var/log/app.log", "filter": m_excerpt},
                outcome="ok",
                result=json.loads(obs.wire()),
                tool_class="handle_b",
                wire_str=obs.wire(),
                safe_output=safe_out_1,
                is_fixture=True,
                fixture_ref=f"fixture://cp-o1/{m_fixref}",
                parent_context=req.telemetry_parent,
            )

            # Tool error carrying marker in comment + SSH key scrubbed before persistence!
            safe_out_err = build_safe_tool_output(
                "host.now_resources",
                "error",
                error={"code": "infra", "subcode": "auth-rejected", "comment": f"{m_err} {ssh_pem}"},
            )
            journal.record_tool_started(
                f"s-t10-{env_name}",
                call_id="c-t10-err",
                name="host.now_resources",
                args={},
                tool_class="handle_b",
                parent_context=req.telemetry_parent,
            )
            journal.record_tool_finished(
                f"s-t10-{env_name}",
                call_id="c-t10-err",
                name="host.now_resources",
                args={},
                outcome="error",
                error={
                    "code": "infra",
                    "subcode": "auth-rejected",
                    "comment": m_err,
                    "example": "повторить после проверки SSH",
                },
                tool_class="handle_b",
                safe_output=safe_out_err,
                is_fixture=True,
                fixture_ref=f"fixture://cp-o1/{m_fixref}",
                parent_context=req.telemetry_parent,
            )
            journal.finish_request(req.request_id, outcome="answered")
            close_logger_handlers(logger)

            log_text = log_file.read_text(encoding="utf-8")
            spans = list(exporter.get_finished_spans())
            spans_text = serialize_spans_for_leak_scan(spans)
            for mk in markers:
                assert mk not in log_text, f"[{env_name}] marker {mk!r} leaked into JSON logs"
                assert mk not in spans_text, f"[{env_name}] marker {mk!r} leaked into OTel spans"
            assert m_key.encode("utf-8") not in db_file.read_bytes()

            rep = lookup_trace(req.trace_id, engine=engine, log_files=[log_file])
            assert rep.complete is True and rep.correlation_status == "correlated"
            if env_name == "client":
                assert spans == []
                assert telemetry.exporter_count == 0
                assert req.trace_id.startswith("local-")
            else:
                assert len(spans) >= 3
        finally:
            telemetry.shutdown()
            close_logger_handlers(logger)
            engine.dispose()


@pytest.mark.asyncio
async def test_o03_t11_subgraph_100th_send_model_limit_closes_delegate_span_without_synthetic_tool_finished(
    tmp_path: Path,
) -> None:
    """O-03-T11: Exhaust 100th send inside local agent -> delegate TOOL span closed with model_limit + session.closed ref, 0 synthetic tool.finished."""
    db_file = tmp_path / "cp_o03_t11.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    repo = ServerRepository(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)

    async with FixtureHost() as host:
        configure_host_now_resources(host)
        lim_ip = "192.0.2.141"
        seed_server_for_fixture_host(
            repo,
            host,
            operation_id="op-seed-cp-t11",
            session_id="sess-seed-cp-t11",
            server_id="srv-cp-t11",
            server_name="lim-node",
            ip=lim_ip,
            short_desc="Limit test",
            full_desc="Ubuntu 24 Linux",
            tags=("host",),
        )
        client = make_i06_client(
            [
                tool_reply(
                    "delegate", {"server-name": "lim-node", "prompt": "Проверь ресурсы"}, call_id="c-del-100"
                ),
                tool_reply("host.now_resources", {}, call_id="c-loc-100"),
            ],
            fixture_ref="cp-o1-o03-t11",
        )
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), timeout_s=30.0),
            server_repo=repo,
            journal=journal,
            connection_factory=make_fixture_connection_factory({lim_ip: host}),
            host_runtime_context_factory=make_fixed_host_context(),
            utc_now=step_utc_clock(),
            env="eval",
            is_fixture=True,
            fixture_ref="cp-o1-o03-t11",
        )
        mgr = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
        )
        try:
            created = await mgr.create_session(CreateSessionRequest(command_id="cp-t11-open", mode="work"))
            sid = created.session_id
            # Pre-seed budget at 98: orchestrator spends #99 (delegate), local agent spends #100 -> model_limit!
            deps.budget_registry.get_or_create(sid, mode="work", initial_used=98)
            w0 = (await mgr.get_snapshot(sid)).pending
            assert w0 is not None
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="cp-t11-p1",
                    input=PromptInput(kind="prompt", wait_id=w0.id, text="Проверь lim-node"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            client.assert_complete()

            snap = await mgr.get_snapshot(sid)
            assert snap.closed is not None and snap.closed.reason == "model_limit"

            evs = journal.list_events(scope_kind="session", scope_id=sid)
            # 1. ZERO synthetic tool.finished on parent delegate, ZERO synthetic escalation or handle error
            assert [e for e in evs if e.kind == "tool.finished" and e.call_id == "c-del-100"] == []
            assert [e for e in evs if e.kind == "tool.finished"] == []
            agent_fin = next(e for e in evs if e.kind == "agent.finished")
            assert agent_fin.payload["outcome"] == "closed"
            assert agent_fin.payload["close_reason"] == "model_limit"
            assert agent_fin.payload.get("escalation_kind") is None

            # 2. Parent delegate executed=True in dispatch_validations; last 100th local response executed=False
            dvs = read_dispatch_validations(engine, sid)
            assert any(dv.executed == 1 and dv.linked_event_id is None for dv in dvs)
            assert any(dv.format_valid == 1 and dv.executed == 0 for dv in dvs)

            # 3. STRICT O-03-T11 check: exported delegate TOOL span closed with model_limit + session.closed event_id ref!
            closed_ev = next(e for e in evs if e.kind == "session.closed")
            spans = list(exporter.get_finished_spans())
            del_span = next(s for s in spans if s.name == "stackhand.tool.delegate")
            del_attrs = dict(del_span.attributes or {})
            assert del_attrs.get("stackhand.interrupted") is True
            assert del_attrs.get("stackhand.close_reason") == "model_limit"
            assert del_attrs.get("stackhand.closed_event_id") == closed_ev.event_id, (
                f"O-03-T11 BUG (Finding 1): delegate TOOL span missing stackhand.closed_event_id "
                f"(expected {closed_ev.event_id!r}, got attrs={del_attrs!r})"
            )

            req = journal.list_request_records(session_id=sid)[0]
            assert_span_tree_parity(journal, spans, trace_id=req.trace_id)
        finally:
            await mgr.shutdown()
            telemetry.shutdown()
            engine.dispose()


@pytest.mark.asyncio
async def test_o03_t12_two_windows_45_vs_81_json_pointer_tool_message_and_openinference_io(
    tmp_path: Path,
) -> None:
    """O-03-T12: Two host.volumes_usage reads (45% vs 81% + warning + truncated) + HandleError; wire_str == ToolMessage.content; JSON Pointer & OpenInference IO."""
    db_file = tmp_path / "cp_o03_t12.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)
    journal.open_session("s-o03-t12", mode="work")
    req = journal.start_request(scope_kind="session", scope_id="s-o03-t12", request_kind="work_prompt")

    ws = WorkGraphState(
        thread_id="s-o03-t12",
        initial_prompt="Проверь диски за два окна",
        initial_prompt_received_at=DEFAULT_PROMPT_DT,
    )
    loc = LocalAgentRunState(
        thread_id="s-o03-t12",
        run_id="run-o03-t12",
        parent_call_id="c-del-t12",
        prompt="Проверь заполнение дисков за два окна",
        server_projection=LocalAgentServerProjection(
            full_desc="Ubuntu 24 Disk",
            tags_full_desc={"host": "Linux"},
        ),
        server_tags=("host",),
        server_id="srv-disk",
    )
    tools = build_tools("local_agent", tags=("host",), handle_catalog=available)
    instruction = load_role_prompt("local_agent")
    dispatch_sink = JournalStoreDispatchSink(journal)
    turn_sink = JournalStoreRoleTurnEventSink(journal)

    obs_w1 = Observation(
        period=Window.model_validate(CANON_WORK_WINDOW_1),
        data=[{"mountpoint": "/", "used_pct": 45, "unit": "%"}],
        warnings=[],
        truncated=False,
    )
    obs_w2 = Observation(
        period=Window.model_validate(CANON_WORK_WINDOW_2),
        data=[{"mountpoint": "/", "used_pct": 81, "unit": "%"}],
        warnings=["Неполное покрытие окна для /."],
        truncated=True,
    )
    err_w3 = HandleError(
        code="no-data-for-period",
        comment="Нет наблюдений за выбранное окно.",
        example="выбрать другой период",
    )

    async def _scripted_volumes(args: Arguments, _r: Any, _c: Any, _t: float) -> Observation | HandleError:
        win = getattr(args, "window", None)
        assert isinstance(win, Window)
        if win.start == CANON_WORK_WINDOW_1["start"]:
            return obs_w1
        if win.start == CANON_WORK_WINDOW_2["start"]:
            return obs_w2
        return err_w3

    dispatcher = LocalHandleDispatcher(
        fixture_handle_overrides={
            "host.volumes_usage": FixtureHandleOverride(
                handler=_scripted_volumes, fixture_ref="fixture://cp-o1/volumes-t12"
            )
        }
    )

    async def _exec(exec_req: ActionExecutionRequest) -> Any:
        return await dispatcher.execute(
            exec_req, reader=None, context=HostRuntimeContext(), server_tags=("host",)
        )

    try:
        # Read 1: window 1 -> 45%
        dec1 = await adispatch_turn(
            make_scripted_tool_reply(
                "host.volumes_usage", {"window": CANON_WORK_WINDOW_1}, call_id="c-vol-w1"
            ),
            state=loc,
            tools=tools,
            executor=_exec,
            session_state=ws,
            event_sink=dispatch_sink,
            turn_sink=turn_sink,
            meta=TurnMetadata(
                session_id="s-o03-t12",
                turn_id="t12-1",
                model_call_id="mc-t12-1",
                run_id="run-o03-t12",
                parent_call_id="c-del-t12",
                server_id="srv-disk",
                parent_context=req.telemetry_parent,
            ),
        )
        assert dec1.executed is True and dec1.tool_message is not None

        # Read 2: window 2 -> 81%, warning + truncated=True
        dec2 = await adispatch_turn(
            make_scripted_tool_reply(
                "host.volumes_usage", {"window": CANON_WORK_WINDOW_2}, call_id="c-vol-w2"
            ),
            state=loc,
            tools=tools,
            executor=_exec,
            session_state=ws,
            event_sink=dispatch_sink,
            turn_sink=turn_sink,
            meta=TurnMetadata(
                session_id="s-o03-t12",
                turn_id="t12-2",
                model_call_id="mc-t12-2",
                run_id="run-o03-t12",
                parent_call_id="c-del-t12",
                server_id="srv-disk",
                parent_context=req.telemetry_parent,
            ),
        )
        assert dec2.executed is True and dec2.tool_message is not None

        # Next model input contains exact ToolMessage.content matching protected journal wire_str!
        next_input = assemble_model_input(loc, instruction=instruction, handle_catalog=available)
        tool_msgs = [m for m in next_input.messages if isinstance(m, ToolMessage)]
        assert len(tool_msgs) == 2
        replay_w1 = journal.extract_replay_tool_record(
            "s-o03-t12",
            run_id="run-o03-t12",
            call_id="c-vol-w1",
            expected_name="host.volumes_usage",
            expected_args={"window": CANON_WORK_WINDOW_1},
        )
        replay_w2 = journal.extract_replay_tool_record(
            "s-o03-t12",
            run_id="run-o03-t12",
            call_id="c-vol-w2",
            expected_name="host.volumes_usage",
            expected_args={"window": CANON_WORK_WINDOW_2},
        )
        assert tool_msgs[0].content == replay_w1.wire_content()
        assert tool_msgs[1].content == replay_w2.wire_content()

        # Separate HandleError turn
        win_3 = {"start": "2026-10-27T09:00:00Z", "end": "2026-10-27T10:00:00Z"}
        dec3 = await adispatch_turn(
            make_scripted_tool_reply("host.volumes_usage", {"window": win_3}, call_id="c-vol-err"),
            state=loc,
            tools=tools,
            executor=_exec,
            session_state=ws,
            event_sink=dispatch_sink,
            turn_sink=turn_sink,
            meta=TurnMetadata(
                session_id="s-o03-t12",
                turn_id="t12-3",
                model_call_id="mc-t12-3",
                run_id="run-o03-t12",
                parent_call_id="c-del-t12",
                server_id="srv-disk",
                parent_context=req.telemetry_parent,
            ),
        )
        assert dec3.executed is True and isinstance(dec3.handle_result, HandleError)
        journal.finish_request(req.request_id, outcome="answered")

        # RFC 6901 JSON Pointer verification: resolves 81 ONLY on window 2, rejects window 1 & wrong run!
        evs_by_call = {
            e.call_id: e
            for e in journal.list_events(scope_kind="session", scope_id="s-o03-t12", kind="tool.finished")
        }
        ev_w1 = evs_by_call["c-vol-w1"]
        ev_w2 = evs_by_call["c-vol-w2"]
        assert resolve_evidence_pointer(ev_w2.payload, "/result/data/0/used_pct").value == 81
        assert verify_evidence_value(ev_w2.payload, "/result/data/0/used_pct", 81).matched is True
        assert verify_evidence_value(ev_w1.payload, "/result/data/0/used_pct", 81).matched is False
        assert verify_evidence_value(ev_w1.payload, "/result/data/0/used_pct", 45).matched is True
        # Wrong run_id rejected strictly by extract_replay_tool_record
        with pytest.raises(ReplayNotFoundError):
            journal.extract_replay_tool_record(
                "s-o03-t12",
                run_id="run-WRONG",
                call_id="c-vol-w2",
                expected_name="host.volumes_usage",
                expected_args={"window": CANON_WORK_WINDOW_2},
            )

        # OpenInference input.value & output.value (application/json) on exported TOOL spans
        spans_by_call = {
            dict(s.attributes or {})["stackhand.call_id"]: dict(s.attributes or {})
            for s in exporter.get_finished_spans()
            if (s.attributes or {}).get("openinference.span.kind") == "TOOL"
        }
        a_w2 = spans_by_call["c-vol-w2"]
        assert a_w2["input.mime_type"] == "application/json"
        assert a_w2["output.mime_type"] == "application/json"
        in_w2 = json.loads(str(a_w2["input.value"]))
        out_w2 = json.loads(str(a_w2["output.value"]))
        assert in_w2["window_start"] == CANON_WORK_WINDOW_2["start"]
        assert in_w2["window_end"] == CANON_WORK_WINDOW_2["end"]
        assert out_w2["metrics"]["used_pct"] == 81
        assert out_w2["has_warnings"] is True
        assert out_w2["truncated"] is True

        a_err = spans_by_call["c-vol-err"]
        out_err = json.loads(str(a_err["output.value"]))
        assert out_err["outcome"] == "error"
        assert out_err["code"] == "no-data-for-period"
        assert "Нет наблюдений" not in str(a_err["output.value"])
    finally:
        telemetry.shutdown()
        engine.dispose()


@pytest.mark.asyncio
async def test_o03_t13_h15_full_36_handle_catalog_tool_span_and_event_parity(
    tmp_path: Path,
) -> None:
    """O-03-T13: All 36 H15 handles (14 A, 10 B, 12 insp.*) through HandleExecutor + JournalStore + TelemetryRecorder + H15AcceptanceLedger."""
    assert len(CATALOG) == 36
    canary_marker = "CP_O1_T13_SECRET_LEAK_CANARY_7736"

    db_file = tmp_path / "cp_o03_t13.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)
    journal.open_session("s-o03-t13", mode="work")
    req = journal.start_request(scope_kind="session", scope_id="s-o03-t13", request_kind="work_prompt")

    def _make_stub_handler(h_name: str, h_kind: str) -> Any:
        async def _stub(
            arguments: Arguments,
            reader: HostReader,
            ctx: HostRuntimeContext,
            timeout_s: float,
        ) -> Observation:
            _ = (reader, timeout_s)
            win = getattr(arguments, "window", None)
            if h_kind == "A" and isinstance(win, Window):
                return Observation(
                    data=[{"value": 1, "note": canary_marker}], period=win, warnings=[], truncated=False
                )
            return Observation(
                data=[{"value": 1, "note": canary_marker}],
                observed_at=ctx.now_iso(),
                warnings=[],
                truncated=False,
            )

        _stub.__name__ = f"stub_{h_name.replace('.', '_')}"
        return _stub

    real_host_handles = {"host.now_resources", "insp.os_packages", "insp.services_processes"}
    default_exec = HandleExecutor()
    handlers: dict[str, Any] = {}
    for h in CATALOG:
        if h.name in real_host_handles:
            handlers[h.name] = default_exec._handlers[h.name]
        else:
            handlers[h.name] = _make_stub_handler(h.name, h.kind)
    executor = HandleExecutor(handlers)
    fixed_dt = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
    ctx = HostRuntimeContext(clock=lambda: fixed_dt, backup_paths=("/backup/pg",))

    entries: list[HandleVerificationEntry] = []
    expected_fin_event_by_call: dict[
        str, tuple[str, str, str]
    ] = {}  # call_id -> (event_id, turn_id, tool_class)

    async with FixtureHost() as host:
        configure_host_now_resources(host)
        configure_inspection_host(host)
        reader = host.make_reader(retry_delay_s=0.0)
        try:
            for idx, handle in enumerate(CATALOG, start=1):
                is_real = handle.name in real_host_handles
                role: Literal["inspector", "local"] = "inspector" if handle.role == "inspector" else "local"
                tags = () if role == "inspector" else ("host", "web", "docker")
                args = dict(handle.example_arguments)
                outcome = await executor.execute_with_telemetry(
                    handle.name, args, reader, ctx, role=role, tags=tags
                )
                assert isinstance(outcome, HandleExecutionOutcome)
                assert isinstance(outcome.result, Observation)
                wire_str = outcome.result.wire()
                wire_dict = json.loads(wire_str)
                expected_tool_class = classify_tool_class(handle.name)
                assert outcome.meta.tool_class == expected_tool_class

                call_id = f"c-h36-{idx:02d}"
                turn_id = f"turn-h36-{idx:02d}"
                safe_in = build_safe_tool_input(handle.name, args)
                safe_out = build_safe_tool_output(
                    handle.name,
                    "ok",
                    result=wire_dict,
                    telemetry_meta=outcome.meta.to_safe_dict(),
                )
                journal.record_tool_started(
                    "s-o03-t13",
                    call_id=call_id,
                    name=handle.name,
                    args=args,
                    role=role,
                    turn_id=turn_id,
                    tool_class=expected_tool_class,
                    safe_input=safe_in,
                    parent_context=req.telemetry_parent,
                )
                fin_pos = journal.record_tool_finished(
                    "s-o03-t13",
                    call_id=call_id,
                    name=handle.name,
                    args=args,
                    outcome="ok",
                    result=wire_dict,
                    role=role,
                    turn_id=turn_id,
                    tool_class=expected_tool_class,
                    duration_ns=outcome.duration_ns,
                    wire_str=wire_str,
                    telemetry_meta=outcome.meta.to_safe_dict(),
                    safe_output=safe_out,
                    is_fixture=not is_real,
                    fixture_ref=None if is_real else f"fixture://cp-o1/h15/{handle.name}",
                    parent_context=req.telemetry_parent,
                )
                expected_fin_event_by_call[call_id] = (fin_pos.event_id, turn_id, expected_tool_class)

                # Build H15 ledger entry explicitly recording real vs marked_substitution provenance
                sample_wire = wire_str if is_real else None
                entries.append(
                    HandleVerificationEntry(
                        handle_name=handle.name,
                        kind=handle.kind,
                        tag=handle.tag_family,
                        actual_source=outcome.meta.source_kind,
                        input_origin="live_host_read" if is_real else "marked_substitution",
                        outcome_kind="observation",
                        verified=True,
                        summary_note="Verified live via FixtureHost"
                        if is_real
                        else "Verified via marked stub",
                        sample_wire=sample_wire,
                    )
                )

            journal.finish_request(req.request_id, outcome="answered")

            # Validate full 36-handle H15 ledger (14 A, 10 B, 12 inspection) + real-vs-fixture provenance!
            ledger = build_h15_ledger_for_36(entries)
            ledger.validate_complete_36()
            assert len(ledger.entries_by_origin("live_host_read")) == 3
            assert len(ledger.entries_by_origin("marked_substitution")) == 33

            # Verify exported TOOL spans for ALL 36 handles
            spans = list(exporter.get_finished_spans())
            tool_spans = {
                dict(s.attributes or {})["stackhand.call_id"]: dict(s.attributes or {})
                for s in spans
                if (s.attributes or {}).get("openinference.span.kind") == "TOOL"
            }
            assert len(tool_spans) == 36
            class_counts: dict[str, int] = {}
            for call_id, (fin_eid, expected_turn_id, expected_tc) in expected_fin_event_by_call.items():
                attrs = tool_spans[call_id]
                assert attrs["stackhand.tool_class"] == expected_tc
                class_counts[expected_tc] = class_counts.get(expected_tc, 0) + 1
                assert attrs["input.mime_type"] == "application/json"
                assert attrs["output.mime_type"] == "application/json"
                assert json.loads(str(attrs["input.value"]))["tool_class"] == expected_tc
                assert json.loads(str(attrs["output.value"]))["outcome"] == "ok"
                # STRICT O-03 #1 / T13 check (Finding 2): TOOL span carries outcome event_id & turn_id!
                assert attrs.get("stackhand.event_id") == fin_eid, (
                    f"O-03 #1 / T13 BUG (Finding 2): TOOL span {call_id} missing stackhand.event_id "
                    f"(expected {fin_eid!r})"
                )
                assert attrs.get("stackhand.turn_id") == expected_turn_id, (
                    f"O-03 #1 / T13 BUG (Finding 2): TOOL span {call_id} missing stackhand.turn_id "
                    f"(expected {expected_turn_id!r})"
                )

            assert class_counts == {"handle_a": 14, "handle_b": 10, "handle_insp": 12}
            assert canary_marker not in serialize_spans_for_leak_scan(spans)
            assert_span_tree_parity(journal, spans, trace_id=req.trace_id)
        finally:
            telemetry.shutdown()
            engine.dispose()


# ===========================================================================
# SECTION D — GATED LIVE PHOENIX STAND HOOK (STACKHAND_LIVE_STAND=1)
# ===========================================================================


@pytest.mark.skipif(
    os.environ.get("STACKHAND_LIVE_STAND") != "1",
    reason="Live Phoenix stand check runs with STACKHAND_LIVE_STAND=1 at 23:00 MSK",
)
def test_cp_o1_live_phoenix_tree_parity_when_stand_enabled(tmp_path: Path) -> None:
    """Live stand verification: export correlated request/turn/model/tool tree to 127.0.0.1:6006 and verify Phoenix parity."""
    phoenix_base = os.environ.get("STACKHAND_PHOENIX_URL", "http://127.0.0.1:6006").rstrip("/")
    otlp_endpoint = f"{phoenix_base}/v1/traces"
    db_file = tmp_path / "cp_o1_live_phoenix.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    telemetry = TelemetryRecorder(
        env="eval",
        enabled=True,
        service_name="stackhand-cp-o1-live",
        phoenix_otlp_endpoint=otlp_endpoint,
        use_simple_processor=True,
    )
    journal = JournalStore(engine, env="eval", telemetry=telemetry)

    try:
        journal.open_session("s-cp-o1-live", mode="work")
        req = journal.start_request(scope_kind="session", scope_id="s-cp-o1-live", request_kind="work_prompt")
        journal.record_turn_started(
            "session",
            "s-cp-o1-live",
            role="orchestrator",
            turn_id="live-turn-1",
            parent_context=req.telemetry_parent,
        )
        journal.record_model_started(
            "s-cp-o1-live",
            role="orchestrator",
            turn_id="live-turn-1",
            model_call_id="live-mc-1",
            attempt_no=1,
            model_input={"messages": []},
            sent_http_json={"model": "stackhand-qwen38-27b:q8"},
            model="stackhand-qwen38-27b:q8",
            parent_context=req.telemetry_parent,
        )
        journal.record_model_finished(
            "s-cp-o1-live",
            role="orchestrator",
            turn_id="live-turn-1",
            model_call_id="live-mc-1",
            attempt_no=1,
            status="ok",
            elapsed_ns=2_000_000,
            expected_tool=True,
            format_valid=True,
            prompt_eval_count=20,
            eval_count=8,
            parent_context=req.telemetry_parent,
        )
        journal.record_tool_started(
            "s-cp-o1-live",
            call_id="live-call-1",
            name="host.now_resources",
            args={},
            role="orchestrator",
            turn_id="live-turn-1",
            tool_class="handle_b",
            safe_input={"tool": "host.now_resources", "tool_class": "handle_b"},
            parent_context=req.telemetry_parent,
        )
        journal.record_tool_finished(
            "s-cp-o1-live",
            call_id="live-call-1",
            name="host.now_resources",
            args={},
            outcome="ok",
            result={
                "observed_at": "2026-10-27T10:00:00Z",
                "data": [{"cpu_pct": 15}],
                "warnings": [],
                "truncated": False,
            },
            role="orchestrator",
            turn_id="live-turn-1",
            tool_class="handle_b",
            safe_output={"tool": "host.now_resources", "outcome": "ok"},
            parent_context=req.telemetry_parent,
        )
        journal.record_turn_finished(
            "session",
            "s-cp-o1-live",
            role="orchestrator",
            turn_id="live-turn-1",
            outcome="ok",
            parent_context=req.telemetry_parent,
        )
        journal.finish_request(req.request_id, outcome="answered")
        assert telemetry.force_flush(timeout_millis=10_000) is True

        expected_triples = [
            SpanTriple(req.trace_id, req.root_span_id, None)  # type: ignore[arg-type]
        ]
        seen = {req.root_span_id}
        for ev in journal.list_events_by_trace_id(req.trace_id):
            if ev.span_id and ev.span_id not in seen:
                expected_triples.append(SpanTriple(req.trace_id, ev.span_id, ev.parent_span_id))
                seen.add(ev.span_id)

        # Poll Phoenix up to 10s for indexing, then verify BOTH phoenix_client & httpx modes!
        for mode_name in ("phoenix_client", "httpx"):
            verdict = None
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                fetched = fetch_phoenix_trace_spans(
                    phoenix_base,
                    trace_id=req.trace_id,
                    limit=100 if mode_name == "phoenix_client" else None,
                    mode=cast(Literal["phoenix_client", "httpx"], mode_name),
                )
                if fetched.ok and len(fetched.spans) >= len(expected_triples):
                    verdict = verify_span_tree(
                        expected_triples, fetched.spans, trace_id=req.trace_id, fetch_mode=fetched.mode
                    )
                    if verdict.ok:
                        break
                time.sleep(0.25)
            assert verdict is not None and verdict.ok is True, (
                f"Live Phoenix parity failed in {mode_name}: {verdict}"
            )
    finally:
        telemetry.shutdown()
        engine.dispose()

"""O-01 (T01..T09) & O-03 (Group U) observability, correlation, safe logging, and Phoenix parity tests."""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, TypedDict

import httpx
import langsmith
import pytest
import pytest_socket
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import text

from stackhand.app import (
    INTERNAL_ERROR_USER_MESSAGE,
    AddScriptConfig,
    AppRuntimeConfig,
    InstallCommitCoordinator,
    InstallReceipt,
    JournalStore,
    LangGraphSessionRunner,
    PreflightCheckResult,
    ReplaySentinelCredentials,
    RequiredSourceSpec,
    ServerRemovalResult,
    ServerRepository,
    SessionManager,
    TelemetryRecorder,
    TransportCredentials,
    WorkScriptStep,
    build_client_config,
    build_default_manifest_spec,
    build_scripted_add_graph,
    build_scripted_work_graph,
    build_uvicorn_log_config,
    close_logger_handlers,
    compute_sli_report,
    configure_json_file_logger,
    create_app,
    create_schema,
    create_sqlite_engine,
    ensure_schema,
    export_observations_bundle,
    lookup_trace,
    validate_install_receipt,
)
from stackhand.app.db import utc_now_iso
from stackhand.app.journal import EventConflictError, FeedbackConflictError
from stackhand.app.preflight import H04PreflightChecker
from stackhand.app.replay import BuildIdentity, ManifestIdentity
from stackhand.app.schemas import (
    CreateSessionRequest,
    PromptInput,
    SessionInputRequest,
    StopInput,
)


def _sample_obs_wire(data: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "observed_at": "2026-10-27T12:00:05.000000Z",
        "data": [data if data is not None else {"cpu_pct": 12.5}],
        "truncated": False,
        "warnings": [],
    }


_TEST_SSH_KEY = (
    "-----BEGIN OPENSSH PRIVATE KEY-----\n"
    "b3BlbnNzaC1rZXktdjEAAAAACm9wZW5zc2gtZzE=\n"
    "-----END OPENSSH PRIVATE KEY-----"
)


class _StepScenarioClock:
    """Deterministic 1-second scenario clock anchored in a past date for dual-clock verification."""

    def __init__(self, start: datetime) -> None:
        self._current = start

    def __call__(self) -> datetime:
        val = self._current
        self._current = self._current + timedelta(seconds=1)
        return val


class _ControllableMonotonic:
    """Controllable single-process monotonic nanosecond clock for exact timing tests."""

    def __init__(self, start_ns: int = 100_000_000_000) -> None:
        self.now_ns = start_ns

    def __call__(self) -> int:
        return self.now_ns

    def advance_s(self, seconds: int) -> None:
        self.now_ns += seconds * 1_000_000_000


class _ScriptedPreflightChecker:
    def __init__(self, results: list[PreflightCheckResult]) -> None:
        self._results = list(results)
        self.calls: int = 0

    async def check(
        self,
        credentials: TransportCredentials,
        *,
        description: str,
    ) -> PreflightCheckResult:
        _ = (credentials, description)
        self.calls += 1
        return self._results.pop(0)


class _GateToolkitInstaller:
    def __init__(self, entered: asyncio.Event, release: asyncio.Event) -> None:
        self._entered = entered
        self._release = release
        self.calls: list[tuple[str, str]] = []

    async def install(
        self,
        *,
        intent: Any,
        credentials: TransportCredentials,
    ) -> InstallReceipt:
        _ = credentials
        self.calls.append((intent.operation_id, intent.server_id))
        self._entered.set()
        await self._release.wait()
        return InstallReceipt(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            outcome="ready",
            records=(
                {
                    "profile": "host",
                    "src": "cpu",
                    "kind": "periodic",
                    "v": intent.manifest_version,
                    "observed": intent.created_at,
                    "new_write": True,
                },
            ),
            applied=("write_config", "start_service", "verify_ready"),
            residual=(),
        )

    async def compensate(
        self,
        *,
        intent: Any,
        credentials: TransportCredentials,
    ) -> tuple[str, tuple[str, ...]]:
        _ = (intent, credentials)
        return ("cleaned", ())


class _StaticRemover:
    def __init__(self, result: ServerRemovalResult | None = None) -> None:
        self._result = result or ServerRemovalResult(
            host_reachable=True,
            cleanup_outcome="cleaned",
            residual=(),
            warning=None,
        )
        self.calls: list[str] = []

    async def remove(
        self,
        *,
        server_id: str,
        operation_id: str,
        manifest_version: str,
        credentials: TransportCredentials,
        tags: tuple[str, ...],
    ) -> ServerRemovalResult:
        _ = (operation_id, manifest_version, credentials, tags)
        self.calls.append(server_id)
        return self._result


async def _wait_for_snapshot(
    client: httpx.AsyncClient,
    session_id: str,
    predicate: Any,
    *,
    timeout: float = 5.0,
) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        resp = await client.get(f"/sessions/{session_id}")
        assert resp.status_code == 200
        snap = resp.json()
        if predicate(snap):
            return snap
        await asyncio.sleep(0.02)
    raise AssertionError(f"Timed out waiting for snapshot condition on {session_id}")


# ---------------------------------------------------------------------------
# O-01-T01: Work request roots, SSE reconnect, dual clocks & wait boundary loss
# ---------------------------------------------------------------------------


async def test_o01_t01_work_request_roots_sse_reconnect_dual_clocks_and_wait_boundary_loss(
    tmp_path: Path,
) -> None:
    """O-01-T01: Empty work = 0 requests; 2 prompts = 2 roots; SSE reconnect keeps root; 10s/4s mono vs 1s scenario clock."""
    db_file = tmp_path / "t01.sqlite"
    log_file = tmp_path / "t01.jsonl"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    logger = configure_json_file_logger(log_file, logger_name="stackhand.test.o01.t01", env="client")

    mono = _ControllableMonotonic(start_ns=100_000_000_000)
    scenario_clock = _StepScenarioClock(datetime(2026, 1, 15, 8, 0, 0, tzinfo=UTC))

    q_entered = asyncio.Event()
    q_proceed = asyncio.Event()
    ans_entered = asyncio.Event()
    ans_proceed = asyncio.Event()

    steps = (
        WorkScriptStep(
            action="question",
            status_text="Уточняю область проверки…",
            text="Проверить все тома или только /var?",
            options=("Все тома", "Только /var"),
            on_entered=q_entered,
            wait_before_emit=q_proceed,
        ),
        WorkScriptStep(
            action="reply_wait_prompt",
            status_text="Собираю метрики…",
            text="Свободно 65% на всех томах.",
            on_entered=ans_entered,
            wait_before_emit=ans_proceed,
        ),
        WorkScriptStep(
            action="close",
            close_reason="answer_limit",
            text="Достигнут лимит ответов в одном чате.",
        ),
    )

    journal = JournalStore(
        engine,
        env="client",
        fallback_logger=logger,
        event_logger=logger,
        monotonic_ns_fn=mono,
    )
    repo = ServerRepository(engine)
    runner = LangGraphSessionRunner(work_graph=build_scripted_work_graph(steps))
    mgr = SessionManager(
        server_repo=repo,
        journal=journal,
        runner=runner,
        clock_fn=scenario_clock,
        clock_source="scenario_clock",
    )
    app = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        session_manager=mgr,
        env="client",
        app_logger=logger,
    )

    before_utc = utc_now_iso()
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # 1. Open empty work chat -> ZERO requests created!
            r_open = await client.post("/sessions", json={"mode": "work", "command_id": "t01-open"})
            assert r_open.status_code == 200
            sid = r_open.json()["session_id"]
            assert journal.list_request_records(session_id=sid) == []
            opened_evs = journal.list_events(scope_kind="session", scope_id=sid, kind="session.opened")
            assert len(opened_evs) == 1
            assert opened_evs[0].request_id is None
            assert opened_evs[0].trace_id is None

            snap0 = (await client.get(f"/sessions/{sid}")).json()
            wait_p1 = snap0["pending"]["id"]

            # 2. Send prompt 1 at mono=100s -> question presented at mono=102s
            r_p1 = await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "t01-p1",
                    "input": {"kind": "prompt", "wait_id": wait_p1, "text": "Проверь диски"},
                },
            )
            assert r_p1.status_code == 200
            await asyncio.wait_for(q_entered.wait(), timeout=3.0)
            mono.advance_s(2)  # 102s
            q_proceed.set()
            snap_q = await _wait_for_snapshot(
                client, sid, lambda s: s["pending"] and s["pending"]["kind"] == "question"
            )
            q_wait_id = snap_q["pending"]["id"]

            # 3. Simulate SSE drop & reconnect using subscribe_events / unsubscribe_events (NO new request!)
            backlog1, q_sub1 = await mgr.subscribe_events(sid, after_cursor=0)
            assert len(backlog1) >= 2
            assert q_sub1 is not None
            await mgr.unsubscribe_events(sid, q_sub1)
            backlog2, q_sub2 = await mgr.subscribe_events(sid, after_cursor=backlog1[0].seq)
            assert len(backlog2) >= 1
            assert q_sub2 is not None
            await mgr.unsubscribe_events(sid, q_sub2)
            assert len(journal.list_request_records(session_id=sid)) == 1

            # 4. Wait 4s in question wait (102s -> 106s), then reply; answer ready at 110s (total 10s!)
            mono.advance_s(4)  # 106s
            r_rep = await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "t01-rep1",
                    "input": {"kind": "reply", "wait_id": q_wait_id, "text": "Все тома"},
                },
            )
            assert r_rep.status_code == 200
            await asyncio.wait_for(ans_entered.wait(), timeout=3.0)
            mono.advance_s(4)  # 110s (110 - 100 = 10s total, 4s wait!)
            ans_proceed.set()
            snap_ans = await _wait_for_snapshot(
                client, sid, lambda s: s["pending"] and s["pending"]["kind"] == "prompt"
            )
            wait_p2 = snap_ans["pending"]["id"]

            # 5. Pause 50s between prompts (MUST NOT enter req1 or req2 duration/wait!)
            mono.advance_s(50)  # 160s

            # 6. Send prompt 2 -> closes session with answer_limit after 3s
            r_p2 = await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "t01-p2",
                    "input": {"kind": "prompt", "wait_id": wait_p2, "text": "Проверь ещё раз"},
                },
            )
            assert r_p2.status_code == 200
            mono.advance_s(3)  # 163s
            snap_closed = await _wait_for_snapshot(client, sid, lambda s: s["closed"] is not None)
            assert snap_closed["closed"]["reason"] == "answer_limit"

        # Verify 2 distinct roots in 1 session
        reqs = journal.list_request_records(session_id=sid)
        assert len(reqs) == 2
        req1, req2 = reqs[0], reqs[1]
        assert req1.request_id != req2.request_id
        assert req1.trace_id != req2.trace_id
        assert req1.trace_mode == "local_client"
        assert req1.root_span_id is None
        assert req1.outcome == "answered"
        assert req1.duration_ns == 10_000_000_000
        assert req1.wait_ns == 4_000_000_000
        assert req1.duration_reason is None
        assert req1.wait_reason is None
        assert req2.outcome == "answer_limit"
        assert req2.close_reason == "answer_limit"

        # Record sender minimal_e2e_ns separately on req1
        journal.record_minimal_e2e_measurement(
            request_id=req1.request_id,
            minimal_e2e_ns=10_120_000_000,
            method="sender_monotonic_ns",
        )
        req1_after_e2e = journal.get_request_record(req1.request_id)
        assert req1_after_e2e is not None
        assert req1_after_e2e.minimal_e2e_ns == 10_120_000_000
        assert req1_after_e2e.duration_ns == 10_000_000_000

        # Lookup by req1.trace_id restores ONLY request 1 events (zero req2 events!)
        close_logger_handlers(logger)
        report1 = lookup_trace(req1.trace_id, engine=engine, log_files=[log_file])
        assert report1.complete is True
        assert report1.correlation_status == "correlated"
        assert report1.request_id == req1.request_id
        assert report1.phoenix_verification is None
        assert report1.gaps == ()

        req1_events = journal.list_events_by_trace_id(req1.trace_id)
        req2_events = journal.list_events_by_trace_id(req2.trace_id)
        assert {e.event_id for e in req1_events}.isdisjoint({e.event_id for e in req2_events})
        req1_texts = [e.payload.get("text") for e in req1_events if e.kind == "message"]
        assert "Проверь диски" in req1_texts
        assert "Проверить все тома или только /var?" in req1_texts
        assert "Все тома" in req1_texts
        assert "Свободно 65% на всех томах." in req1_texts
        assert "Проверь ещё раз" not in req1_texts

        # Dual clocks: scenario ts preserved in 2026-01-15 with clock_source='scenario_clock',
        # while observed_at_utc falls within real UTC observation window [before_utc, after_utc]!
        after_e2e_utc = utc_now_iso()
        for ev in req1_events:
            if ev.kind != "add.step":
                assert ev.clock_source == "scenario_clock"
                assert ev.ts.startswith("2026-01-15T08:00:")
            assert ev.observed_at_utc is not None
            assert before_utc <= ev.observed_at_utc <= after_e2e_utc

        # Delete wait boundary in SQLite -> ONLY wait_ns becomes NULL (duration_ns & ts intact!)
        with engine.begin() as conn:
            conn.execute(
                text("DELETE FROM request_waits WHERE request_id = :rid"),
                {"rid": req1.request_id},
            )
        rechecked = journal.get_request_record(req1.request_id)
        assert rechecked is not None
        assert rechecked.wait_ns is None
        assert rechecked.wait_reason == "wait_boundary_lost"
        assert rechecked.duration_ns == 10_000_000_000
        assert rechecked.duration_reason is None
        # Scenario ts still preserved intact
        assert all(
            e.ts.startswith("2026-01-15T08:00:")
            for e in journal.list_events_by_trace_id(req1.trace_id)
            if e.kind != "add.step"
        )
    finally:
        await mgr.shutdown()
        close_logger_handlers(logger)
        engine.dispose()


# ---------------------------------------------------------------------------
# O-01-T02: Preflight fail/pass, add single root, dup confirm, protected Stop & delete
# ---------------------------------------------------------------------------


async def test_o01_t02_preflight_add_single_root_duplicate_confirm_protected_stop_and_delete(
    tmp_path: Path,
) -> None:
    """O-01-T02: Failed preflight (no session), passed preflight -> add single root, dup confirm, Stop 409, standalone delete."""
    db_file = tmp_path / "t02.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    pf_checker = _ScriptedPreflightChecker(
        [
            PreflightCheckResult(ok=False, code="ssh_unreachable", message="Хост недоступен."),
            PreflightCheckResult(ok=True, applicable_profiles=("host",)),
        ]
    )
    entered_install = asyncio.Event()
    release_install = asyncio.Event()
    installer = _GateToolkitInstaller(entered_install, release_install)
    remover = _StaticRemover()

    add_cfg = AddScriptConfig(
        server_name="srv-o01-t02",
        short_desc="Тестовый сервер T02",
        tags=("host",),
        tags_short_desc={"host": "Ubuntu Linux"},
        tags_full_desc={"host": "Ubuntu 24.04 Linux"},
        fixed_server_id="srv-o01-t02-id",
    )
    runner = LangGraphSessionRunner(add_graph=build_scripted_add_graph(add_cfg))
    app = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        runner=runner,
        preflight_checker=pf_checker,
        installer=installer,
        server_remover=remover,
        env="client",
    )

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            form_body = {
                "conn-ip": "10.10.2.15",
                "conn-user": "ops",
                "conn-ssh-key": _TEST_SSH_KEY,
                "description": "Сервер T02",
            }
            # 1. Failed preflight -> 422, ZERO sessions, standalone operation request!
            r_pf_fail = await client.post("/servers/preflight", json=form_body)
            assert r_pf_fail.status_code == 422
            assert (await client.get("/sessions")).json() == {"active_session_id": None, "sessions": []}
            pf_reqs_1 = journal.list_request_records(scope_kind="operation")
            assert len(pf_reqs_1) == 1
            assert pf_reqs_1[0].request_kind == "preflight"
            assert pf_reqs_1[0].outcome == "failed"

            # 2. Passed preflight -> 200, second standalone operation request
            r_pf_ok = await client.post("/servers/preflight", json=form_body)
            assert r_pf_ok.status_code == 200
            adm_id = r_pf_ok.json()["admission_id"]
            pf_ok_op_id = r_pf_ok.json()["operation_id"]

            # 3. Create add session -> 1 add_session root linked to pf_ok_op_id
            r_add = await client.post(
                "/sessions",
                json={"mode": "add", "command_id": "t02-add-open", "admission_id": adm_id},
            )
            assert r_add.status_code == 200
            sid = r_add.json()["session_id"]

            # 4. Card rev 1 -> remark edit -> card rev 2
            snap_c1 = await _wait_for_snapshot(
                client, sid, lambda s: s["pending"] and s["pending"]["kind"] == "card"
            )
            c1_wait = snap_c1["pending"]["id"]
            r_rem = await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "t02-remark",
                    "input": {"kind": "remark", "wait_id": c1_wait, "text": "Уточни роль БД"},
                },
            )
            assert r_rem.status_code == 200
            snap_c2 = await _wait_for_snapshot(
                client,
                sid,
                lambda s: s["pending"] and s["pending"]["kind"] == "card" and s["pending"]["id"] != c1_wait,
            )
            c2_wait = snap_c2["pending"]["id"]

            # 5. Double confirm with identical command_id -> single install!
            r_conf1 = await client.post(
                f"/sessions/{sid}/input",
                json={"command_id": "t02-confirm", "input": {"kind": "confirm", "wait_id": c2_wait}},
            )
            assert r_conf1.status_code == 200
            await asyncio.wait_for(entered_install.wait(), timeout=3.0)

            r_conf2 = await client.post(
                f"/sessions/{sid}/input",
                json={"command_id": "t02-confirm", "input": {"kind": "confirm", "wait_id": c2_wait}},
            )
            assert r_conf2.status_code == 200
            assert r_conf2.json() == r_conf1.json()

            # 6. Stop after confirm during protected phase -> 409!
            r_stop = await client.post(
                f"/sessions/{sid}/input",
                json={"command_id": "t02-stop-blocked", "input": {"kind": "stop"}},
            )
            assert r_stop.status_code == 409
            assert r_stop.json()["code"] == "protected_phase"

            release_install.set()
            snap_done = await _wait_for_snapshot(client, sid, lambda s: s["closed"] is not None)
            assert snap_done["closed"]["reason"] == "added"
            assert len(installer.calls) == 1

            # Verify single add root & preflight linkage (Finding 4 / O-01-T02: distinct install vs preflight IDs)
            add_reqs = journal.list_request_records(session_id=sid)
            assert len(add_reqs) == 1
            add_req = add_reqs[0]
            assert add_req.request_kind == "add_session"
            assert add_req.preflight_operation_id == pf_ok_op_id
            assert add_req.operation_id is not None
            assert add_req.operation_id.startswith("op-install-")
            assert add_req.operation_id != add_req.preflight_operation_id
            assert add_req.outcome == "added"
            assert installer.calls == [(add_req.operation_id, "srv-o01-t02-id")]
            stored_intent = repo.get_install_intent(add_req.operation_id)
            assert stored_intent.operation_id == add_req.operation_id
            assert stored_intent.operation_id != pf_ok_op_id
            pf_ok_req = next(
                r
                for r in journal.list_request_records(scope_kind="operation")
                if r.operation_id == pf_ok_op_id
            )
            assert add_req.request_id != pf_ok_req.request_id
            assert add_req.trace_id != pf_ok_req.trace_id
            # Every event in add session belongs to add_req's single root; session.opened links to preflight!
            add_evs = journal.list_events(scope_kind="session", scope_id=sid)
            assert all(e.request_id == add_req.request_id for e in add_evs)
            assert all(e.trace_id == add_req.trace_id for e in add_evs)
            opened_evs = [e for e in add_evs if e.kind == "session.opened"]
            assert len(opened_evs) == 1
            assert opened_evs[0].operation_id == pf_ok_op_id
            assert opened_evs[0].payload["operation_id"] == pf_ok_op_id

            # 7. Delete server -> standalone operation scope outside chat!
            r_del = await client.delete("/servers/srv-o01-t02-id")
            assert r_del.status_code == 200
            del_reqs = [
                r for r in journal.list_request_records(scope_kind="operation") if r.request_kind == "delete"
            ]
            assert len(del_reqs) == 1
            del_req = del_reqs[0]
            assert del_req.scope_kind == "operation"
            assert del_req.session_id is None
            assert del_req.trace_id != add_req.trace_id
            assert del_req.outcome == "cleaned"
            del_evs = journal.list_events(
                scope_kind="operation",
                scope_id=del_req.scope_id,
                kind="server.deleted",
            )
            assert len(del_evs) == 1
            assert del_evs[0].payload["db_deleted"] is True
            assert del_evs[0].payload["warning_shown"] is False
            assert del_evs[0].payload["delete_operation_id"] == del_req.scope_id
            assert del_evs[0].payload["install_operation_id"] == add_req.operation_id
            assert del_evs[0].payload["install_operation_id"] != pf_ok_op_id
    finally:
        await app.state.services.session_manager.shutdown()
        engine.dispose()


# ---------------------------------------------------------------------------
# O-01-T03: Idempotency v2, concurrent duplicates & conflict detection
# ---------------------------------------------------------------------------


def test_o01_t03_idempotency_v2_concurrent_duplicates_and_conflicts(tmp_path: Path) -> None:
    """O-01-T03: Concurrent duplicate tool.started (ts=None), dup tool.finished, mutated payload/ts conflicts, feedback & system_error."""
    db_file = tmp_path / "t03.sqlite"
    log_file = tmp_path / "t03.jsonl"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    logger = configure_json_file_logger(log_file, logger_name="stackhand.test.o01.t03", env="eval")
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(
        engine,
        env="eval",
        fallback_logger=logger,
        event_logger=logger,
        telemetry=telemetry,
    )

    try:
        journal.open_session("s-t03", mode="work")
        req = journal.start_request(
            scope_kind="session",
            scope_id="s-t03",
            request_kind="work_prompt",
            session_id="s-t03",
        )

        # 1. Concurrent duplicate delivery of tool.started with ts=None!
        barrier = threading.Barrier(2)

        def _deliver_start() -> Any:
            barrier.wait()
            return journal.record_tool_started(
                "s-t03",
                call_id="c-conc-1",
                name="host.now_resources",
                args={"window_s": 60},
                run_id="run-1",
                event_id="evt-t03-tool-start",
                ts=None,
                parent_context=req.telemetry_parent,
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_deliver_start)
            f2 = pool.submit(_deliver_start)
            p1 = f1.result()
            p2 = f2.result()

        assert p1 == p2
        assert p1.seq == p2.seq
        assert p1.observed_at_utc == p2.observed_at_utc
        assert p1.trace_id == p2.trace_id == req.trace_id
        assert p1.span_id == p2.span_id and p1.span_id is not None
        assert {p1.deduplicated, p2.deduplicated} == {False, True}

        # 2. Duplicate delivery of tool.finished with same event_id -> 1 row, 1 span!
        fin1 = journal.record_tool_finished(
            "s-t03",
            call_id="c-conc-1",
            name="host.now_resources",
            args={"window_s": 60},
            outcome="ok",
            result=_sample_obs_wire({"cpu_pct": 12.5}),
            run_id="run-1",
            event_id="evt-t03-tool-fin",
            ts="2026-10-27T12:00:05Z",
            parent_context=req.telemetry_parent,
        )
        fin2 = journal.record_tool_finished(
            "s-t03",
            call_id="c-conc-1",
            name="host.now_resources",
            args={"window_s": 60},
            outcome="ok",
            result=_sample_obs_wire({"cpu_pct": 12.5}),
            run_id="run-1",
            event_id="evt-t03-tool-fin",
            ts="2026-10-27T12:00:05.000000Z",
            parent_context=req.telemetry_parent,
        )
        assert fin1 == fin2
        assert fin1.observed_at_utc == fin2.observed_at_utc
        assert fin1.deduplicated is False and fin2.deduplicated is True

        # Only ONE tool span exported!
        tool_spans = [s for s in exporter.get_finished_spans() if s.name == "stackhand.tool.host.now_resources"]
        assert len(tool_spans) == 1

        # 3. Mutated payload with same event_id -> EventConflictError, 0 new spans, original untouched!
        with pytest.raises(EventConflictError):
            journal.record_tool_started(
                "s-t03",
                call_id="c-conc-1",
                name="host.now_resources",
                args={"window_s": 120},
                run_id="run-1",
                event_id="evt-t03-tool-start",
                ts=None,
                parent_context=req.telemetry_parent,
            )

        # 4. Mutated explicit ts with same event_id -> EventConflictError, 0 new spans!
        with pytest.raises(EventConflictError):
            journal.record_tool_finished(
                "s-t03",
                call_id="c-conc-1",
                name="host.now_resources",
                args={"window_s": 60},
                outcome="ok",
                result=_sample_obs_wire({"cpu_pct": 12.5}),
                run_id="run-1",
                event_id="evt-t03-tool-fin",
                ts="2026-10-27T12:00:09Z",
                parent_context=req.telemetry_parent,
            )
        assert len([s for s in exporter.get_finished_spans() if s.name == "stackhand.tool.host.now_resources"]) == 1

        # 5. record_feedback & record_system_error_safe idempotency + conflict
        ans_id, _ = journal.record_message(
            "s-t03",
            speaker="assistant",
            text="Ответ",
            parent_context=req.telemetry_parent,
        )
        fb1 = journal.record_feedback(
            "s-t03",
            command_id="cmd-fb-t03",
            message_id=ans_id,
            rating="up",
            event_id="evt-fb-t03",
            ts="2026-10-27T12:01:00Z",
        )
        fb2 = journal.record_feedback(
            "s-t03",
            command_id="cmd-fb-t03",
            message_id=ans_id,
            rating="up",
            event_id="evt-fb-t03",
            ts="2026-10-27T12:01:00Z",
        )
        assert fb1.deduplicated is False and fb2.deduplicated is True
        assert fb1.position.observed_at_utc == fb2.position.observed_at_utc
        with pytest.raises(FeedbackConflictError):
            journal.record_feedback(
                "s-t03",
                command_id="cmd-fb-t03",
                message_id=ans_id,
                rating="up",
                event_id="evt-fb-t03",
                ts="2026-10-27T12:01:05Z",
            )

        err1 = journal.record_system_error_safe(
            scope_kind="session",
            scope_id="s-t03",
            step="check_step",
            detail="transient_err",
            event_id="evt-syserr-t03",
            close_session=False,
            ts="2026-10-27T12:02:00Z",
            parent_context=req.telemetry_parent,
        )
        err2 = journal.record_system_error_safe(
            scope_kind="session",
            scope_id="s-t03",
            step="check_step",
            detail="transient_err",
            event_id="evt-syserr-t03",
            close_session=False,
            ts="2026-10-27T12:02:00Z",
            parent_context=req.telemetry_parent,
        )
        assert err1.persisted is True and err2.persisted is True
        assert err1.error_event_id == err2.error_event_id == "evt-syserr-t03"

        journal.finish_request(req.request_id, outcome="answered")

        # Verify exactly 1 primary JSON log line per unique event_id!
        close_logger_handlers(logger)
        log_entries = [json.loads(ln) for ln in log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        seen_eids = [e["event_id"] for e in log_entries if "event_id" in e]
        assert len(seen_eids) == len(set(seen_eids))
        assert seen_eids.count("evt-t03-tool-start") == 1
        assert seen_eids.count("evt-t03-tool-fin") == 1
        assert seen_eids.count("evt-fb-t03") == 1
        assert seen_eids.count("evt-syserr-t03") == 1
    finally:
        telemetry.shutdown()
        close_logger_handlers(logger)
        engine.dispose()


# ---------------------------------------------------------------------------
# O-01-T04: Stand span tree, ambient isolation, 101-span Phoenix both 01c paths & OTLP env firewall
# ---------------------------------------------------------------------------


def test_o01_t04_eval_span_tree_parent_isolation_and_phoenix_both_01c_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """O-01-T04: 2 model attempts + duplicate call_id across run_ids, ambient span isolation, 101-span 01c & OTLP firewall."""
    db_file = tmp_path / "t04.sqlite"
    log_file = tmp_path / "t04.jsonl"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    logger = configure_json_file_logger(log_file, logger_name="stackhand.test.o01.t04", env="eval")
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(
        engine,
        env="eval",
        fallback_logger=logger,
        event_logger=logger,
        telemetry=telemetry,
    )

    ambient_provider = TracerProvider()
    ambient_tracer = ambient_provider.get_tracer("ambient.http")

    try:
        journal.open_session("s-t04", mode="work")
        # Open request root UNDER an active ambient OTel span -> MUST detach via empty Context()!
        with ambient_tracer.start_as_current_span("ambient.http.request") as amb_span:
            amb_trace_id = f"{amb_span.get_span_context().trace_id:032x}"
            req = journal.start_request(
                scope_kind="session",
                scope_id="s-t04",
                request_kind="work_prompt",
                session_id="s-t04",
            )
            assert req.trace_mode == "otel_eval"
            assert req.trace_id != amb_trace_id
            assert req.root_span_id is not None

            # 2 model attempts for the SAME model_call_id
            m1_s = journal.record_model_started(
                "s-t04",
                role="orchestrator",
                turn_id="turn-1",
                model_call_id="mc-shared",
                attempt_no=1,
                model_input={"messages": []},
                sent_http_json={"model": "qwen3-27b"},
                model="qwen3-27b",
                parent_context=req.telemetry_parent,
            )
            m1_f = journal.record_model_finished(
                "s-t04",
                role="orchestrator",
                turn_id="turn-1",
                model_call_id="mc-shared",
                attempt_no=1,
                status="timeout",
                elapsed_ns=5_000_000,
                expected_tool=True,
                parent_context=req.telemetry_parent,
            )
            m2_s = journal.record_model_started(
                "s-t04",
                role="orchestrator",
                turn_id="turn-1",
                model_call_id="mc-shared",
                attempt_no=2,
                model_input={"messages": []},
                sent_http_json={"model": "qwen3-27b"},
                model="qwen3-27b",
                parent_context=req.telemetry_parent,
            )
            m2_f = journal.record_model_finished(
                "s-t04",
                role="orchestrator",
                turn_id="turn-1",
                model_call_id="mc-shared",
                attempt_no=2,
                status="ok",
                elapsed_ns=7_000_000,
                expected_tool=True,
                format_valid=True,
                prompt_eval_count=100,
                eval_count=20,
                parent_context=req.telemetry_parent,
            )
            assert m1_s.span_id == m1_f.span_id
            assert m2_s.span_id == m2_f.span_id
            assert m1_s.span_id != m2_s.span_id
            assert m1_s.parent_span_id == req.root_span_id
            assert m2_s.parent_span_id == req.root_span_id

            # 2 tool calls with IDENTICAL call_id='call-reused' in DIFFERENT run_ids!
            a1 = journal.record_agent_started(
                "s-t04",
                run_id="run-a",
                parent_call_id="del-1",
                server_id="srv-a",
                task="Check A",
                parent_context=req.telemetry_parent,
            )
            t1_s = journal.record_tool_started(
                "s-t04",
                call_id="call-reused",
                name="host.now_resources",
                args={},
                run_id="run-a",
                parent_context=req.telemetry_parent,
            )
            t1_f = journal.record_tool_finished(
                "s-t04",
                call_id="call-reused",
                name="host.now_resources",
                args={},
                outcome="ok",
                result=_sample_obs_wire({"ok": True}),
                run_id="run-a",
                parent_context=req.telemetry_parent,
            )
            journal.record_agent_finished(
                "s-t04",
                run_id="run-a",
                parent_call_id="del-1",
                server_id="srv-a",
                result={"answer": "A ok"},
                outcome="answer",
                parent_context=req.telemetry_parent,
            )

            a2 = journal.record_agent_started(
                "s-t04",
                run_id="run-b",
                parent_call_id="del-2",
                server_id="srv-b",
                task="Check B",
                parent_context=req.telemetry_parent,
            )
            t2_s = journal.record_tool_started(
                "s-t04",
                call_id="call-reused",
                name="host.now_resources",
                args={},
                run_id="run-b",
                parent_context=req.telemetry_parent,
            )
            t2_f = journal.record_tool_finished(
                "s-t04",
                call_id="call-reused",
                name="host.now_resources",
                args={},
                outcome="ok",
                result=_sample_obs_wire({"ok": True}),
                run_id="run-b",
                parent_context=req.telemetry_parent,
            )
            journal.record_agent_finished(
                "s-t04",
                run_id="run-b",
                parent_call_id="del-2",
                server_id="srv-b",
                result={"answer": "B ok"},
                outcome="answer",
                parent_context=req.telemetry_parent,
            )

            assert t1_s.span_id == t1_f.span_id
            assert t2_s.span_id == t2_f.span_id
            assert t1_s.span_id != t2_s.span_id
            assert t1_s.parent_span_id == a1.span_id
            assert t2_s.parent_span_id == a2.span_id

            journal.finish_request(req.request_id, outcome="answered")

        # Verify finished spans in InMemorySpanExporter match SQLite triples 1-to-1!
        finished = list(exporter.get_finished_spans())
        assert len(finished) == 7  # 1 root + 2 model + 2 agent + 2 tool
        roots = [s for s in finished if s.parent is None]
        assert len(roots) == 1
        root_ctx = roots[0].get_span_context()
        assert root_ctx is not None
        assert f"{root_ctx.trace_id:032x}" == req.trace_id
        assert roots[0].attributes is not None
        assert roots[0].attributes.get("session.id") == "s-t04"

        # Now build a synthetic 101-span Phoenix trace across 2 pages & verify BOTH 01c paths!
        # Poison ambient env vars to prove trust_env=False & header firewall!
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
        monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
        monkeypatch.setenv("PHOENIX_CLIENT_HEADERS", "x-env-leak=SHOULD_NOT_SEND")
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "x-otel-leak=SHOULD_NOT_SEND")

        eng_101 = create_sqlite_engine(f"sqlite:///{tmp_path / 't04_101.sqlite'}")
        create_schema(eng_101)
        exp_101 = InMemorySpanExporter()
        tel_101 = TelemetryRecorder(env="eval", enabled=True, span_exporter=exp_101)
        j_101 = JournalStore(eng_101, env="eval", telemetry=tel_101)
        j_101.open_session("s-101", mode="work")
        req_101 = j_101.start_request(
            scope_kind="session",
            scope_id="s-101",
            request_kind="work_prompt",
            session_id="s-101",
        )
        # 1 root + 100 tool spans = 101 total spans (forces page 2!)
        for idx in range(100):
            j_101.record_tool_started(
                "s-101",
                call_id=f"c-{idx}",
                name="host.now_resources",
                args={},
                parent_context=req_101.telemetry_parent,
            )
            j_101.record_tool_finished(
                "s-101",
                call_id=f"c-{idx}",
                name="host.now_resources",
                args={},
                outcome="ok",
                result=_sample_obs_wire({"i": idx}),
                parent_context=req_101.telemetry_parent,
            )
        j_101.finish_request(req_101.request_id, outcome="answered")
        spans_101 = list(exp_101.get_finished_spans())
        assert len(spans_101) == 101

        def _make_phoenix_transport(
            *,
            spoof_page2_parent: bool = False,
            add_extra_span: bool = False,
        ) -> tuple[httpx.MockTransport, list[dict[str, str]]]:
            seen_headers: list[dict[str, str]] = []
            # Build 101 raw Phoenix span dicts
            phoenix_rows: list[dict[str, Any]] = []
            for sp in spans_101:
                sc = sp.get_span_context()
                assert sc is not None
                par = sp.parent
                phoenix_rows.append(
                    {
                        "name": sp.name,
                        "context": {
                            "trace_id": f"{sc.trace_id:032x}",
                            "span_id": f"{sc.span_id:016x}",
                        },
                        "parent_id": f"{par.span_id:016x}" if par is not None else None,
                    }
                )
            if spoof_page2_parent:
                # Corrupt parent_id of span #101 (on page 2!) to another valid span in same trace
                phoenix_rows[100]["parent_id"] = phoenix_rows[5]["context"]["span_id"]
            if add_extra_span:
                phoenix_rows.append(
                    {
                        "name": "stackhand.extra.ghost",
                        "context": {
                            "trace_id": req_101.trace_id,
                            "span_id": "deadbeefcafe0102",
                        },
                        "parent_id": req_101.root_span_id,
                    }
                )

            def _handler(request: httpx.Request) -> httpx.Response:
                seen_headers.append(dict(request.headers))
                if request.url.path == "/arize_phoenix_version":
                    return httpx.Response(200, text="13.9.0")
                if request.url.path.endswith("/spans"):
                    cursor = request.url.params.get("cursor")
                    if cursor is None:
                        return httpx.Response(
                            200,
                            json={"data": phoenix_rows[:100], "next_cursor": "page-2"},
                        )
                    return httpx.Response(
                        200,
                        json={"data": phoenix_rows[100:], "next_cursor": None},
                    )
                return httpx.Response(404)

            return httpx.MockTransport(_handler), seen_headers

        for mode_name in ("phoenix_client", "httpx"):
            transport_ok, hdrs_ok = _make_phoenix_transport()
            rep_ok = lookup_trace(
                req_101.trace_id,
                engine=eng_101,
                phoenix_base_url="http://127.0.0.1:6006",
                phoenix_mode=mode_name,  # type: ignore[arg-type]
                transport=transport_ok,
            )
            assert rep_ok.complete is True
            assert rep_ok.phoenix_verification is not None
            assert rep_ok.phoenix_verification.ok is True
            assert rep_ok.phoenix_verification.expected_count == 101
            assert rep_ok.phoenix_verification.observed_count == 101
            assert hdrs_ok
            for hdr_map in hdrs_ok:
                lower_keys = {k.lower() for k in hdr_map}
                assert "x-env-leak" not in lower_keys
                assert "x-otel-leak" not in lower_keys

            # Spoofed parent on page 2 MUST be detected!
            transport_spoof, _ = _make_phoenix_transport(spoof_page2_parent=True)
            rep_spoof = lookup_trace(
                req_101.trace_id,
                engine=eng_101,
                phoenix_base_url="http://127.0.0.1:6006",
                phoenix_mode=mode_name,  # type: ignore[arg-type]
                transport=transport_spoof,
            )
            assert rep_spoof.complete is False
            assert rep_spoof.phoenix_verification is not None
            assert rep_spoof.phoenix_verification.ok is False
            assert len(rep_spoof.phoenix_verification.parent_mismatches) == 1

            # Extra N+1 span on page 2 MUST be detected!
            transport_extra, _ = _make_phoenix_transport(add_extra_span=True)
            rep_extra = lookup_trace(
                req_101.trace_id,
                engine=eng_101,
                phoenix_base_url="http://127.0.0.1:6006",
                phoenix_mode=mode_name,  # type: ignore[arg-type]
                transport=transport_extra,
            )
            assert rep_extra.complete is False
            assert rep_extra.phoenix_verification is not None
            assert rep_extra.phoenix_verification.ok is False
            assert "deadbeefcafe0102" in rep_extra.phoenix_verification.extra_span_ids

        tel_101.shutdown()
        eng_101.dispose()

        # Verify live loopback OTLP exporter env-leak firewall (Resource + headers + proxy)!
        monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "env_secret=LEAKED_RES_ATTR_99")
        monkeypatch.setenv("OTEL_SERVICE_NAME", "LEAKED_SVC_NAME_99")
        captured_otlp: list[tuple[dict[str, str], bytes]] = []

        class _OtlpHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                captured_otlp.append(({k.lower(): v for k, v in self.headers.items()}, body))
                self.send_response(200)
                self.end_headers()

            def log_message(self, format: str, *args: Any) -> None:
                _ = (format, args)

        server = HTTPServer(("127.0.0.1", 0), _OtlpHandler)
        srv_port = server.server_address[1]
        srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
        srv_thread.start()
        try:
            otlp_rec = TelemetryRecorder(
                env="eval",
                enabled=True,
                service_name="stackhand-firewall-test",
                phoenix_otlp_endpoint=f"http://127.0.0.1:{srv_port}/v1/traces",
                otlp_headers={"X-Allowed-Auth": "explicit-ok"},
                use_simple_processor=True,
            )
            try:
                sp = otlp_rec.start_request_root_span(
                    request_id="req-fw-1",
                    request_kind="work_prompt",
                    scope_kind="session",
                    scope_id="s-fw-1",
                    session_id="s-fw-1",
                )
                assert sp is not None
                sp.end()
                otlp_rec.force_flush()
            finally:
                otlp_rec.shutdown()
        finally:
            server.shutdown()
            server.server_close()

        assert len(captured_otlp) == 1
        rec_hdrs, rec_body = captured_otlp[0]
        assert rec_hdrs.get("x-allowed-auth") == "explicit-ok"
        assert "x-otel-leak" not in rec_hdrs
        assert b"LEAKED_RES_ATTR_99" not in rec_body
        assert b"LEAKED_SVC_NAME_99" not in rec_body
        assert b"stackhand-firewall-test" in rec_body
    finally:
        ambient_provider.shutdown()
        telemetry.shutdown()
        close_logger_handlers(logger)
        engine.dispose()


# ---------------------------------------------------------------------------
# O-01-T05: Stop active vs Stop idle wait_prompt + duplicate late feedback
# ---------------------------------------------------------------------------


async def test_o01_t05_stop_active_vs_idle_wait_prompt_and_duplicate_late_feedback(
    tmp_path: Path,
) -> None:
    """O-01-T05: Stop active interrupts request; Stop idle closes session only; duplicate late feedback links once."""
    db_file = tmp_path / "t05.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    mono = _ControllableMonotonic(start_ns=50_000_000_000)
    journal = JournalStore(engine, env="client", monotonic_ns_fn=mono)
    repo = ServerRepository(engine)

    # Chat 1: stop while active in question wait
    runner1 = LangGraphSessionRunner(
        work_graph=build_scripted_work_graph(
            (WorkScriptStep(action="question", text="Уточните сервер?"),)
        )
    )
    mgr1 = SessionManager(server_repo=repo, journal=journal, runner=runner1)
    try:
        r1 = await mgr1.create_session(CreateSessionRequest(command_id="t05-c1", mode="work"))
        sid1 = r1.session_id
        snap1_0 = await mgr1.get_snapshot(sid1)
        assert snap1_0.pending is not None
        await mgr1.submit_input(
            sid1,
            SessionInputRequest(
                command_id="t05-c1-p1",
                input=PromptInput(kind="prompt", wait_id=snap1_0.pending.id, text="Проверь nginx"),
            ),
        )
        await mgr1.wait_for_background_step(sid1)
        mono.advance_s(5)
        await mgr1.submit_input(
            sid1,
            SessionInputRequest(command_id="t05-c1-stop", input=StopInput(kind="stop")),
        )
        reqs1 = journal.list_request_records(session_id=sid1)
        assert len(reqs1) == 1
        assert reqs1[0].outcome == "stopped"
        assert reqs1[0].close_reason == "stopped"
        assert reqs1[0].duration_ns == 5_000_000_000
    finally:
        await mgr1.shutdown()

    # Chat 2: finish answer, wait 30s idle in wait_prompt, then Stop -> completed request untouched!
    runner2 = LangGraphSessionRunner(
        work_graph=build_scripted_work_graph(
            (WorkScriptStep(action="reply_wait_prompt", text="Все сервисы в норме."),)
        )
    )
    mgr2 = SessionManager(server_repo=repo, journal=journal, runner=runner2)
    try:
        r2 = await mgr2.create_session(CreateSessionRequest(command_id="t05-c2", mode="work"))
        sid2 = r2.session_id
        snap2_0 = await mgr2.get_snapshot(sid2)
        assert snap2_0.pending is not None
        mono.advance_s(10)  # 65s
        await mgr2.submit_input(
            sid2,
            SessionInputRequest(
                command_id="t05-c2-p1",
                input=PromptInput(kind="prompt", wait_id=snap2_0.pending.id, text="Статус сервисов"),
            ),
        )
        mono.advance_s(7)  # 72s
        await mgr2.wait_for_background_step(sid2)

        reqs2_before = journal.list_request_records(session_id=sid2)
        assert len(reqs2_before) == 1
        req2_before = reqs2_before[0]
        assert req2_before.outcome == "answered"
        assert req2_before.duration_ns is not None
        assert req2_before.response_message_id is not None
        saved_dur = req2_before.duration_ns
        ans_mid = req2_before.response_message_id

        # Wait 30s idle in wait_prompt, then Stop -> closes ONLY session!
        mono.advance_s(30)
        await mgr2.submit_input(
            sid2,
            SessionInputRequest(command_id="t05-c2-stop-idle", input=StopInput(kind="stop")),
        )
        reqs2_after = journal.list_request_records(session_id=sid2)
        assert len(reqs2_after) == 1
        assert reqs2_after[0].outcome == "answered"
        assert reqs2_after[0].close_reason is None
        assert reqs2_after[0].duration_ns == saved_dur

        # Deliver late feedback TWICE with identical command_id -> linked ONCE without altering duration!
        mono.advance_s(60)
        fb1 = journal.record_feedback(
            sid2,
            command_id="t05-late-fb",
            message_id=ans_mid,
            rating="up",
            comment="Отлично",
        )
        fb2 = journal.record_feedback(
            sid2,
            command_id="t05-late-fb",
            message_id=ans_mid,
            rating="up",
            comment="Отлично",
        )
        assert fb1.deduplicated is False and fb2.deduplicated is True
        assert fb1.position.request_id == req2_before.request_id
        assert fb1.position.trace_id == req2_before.trace_id
        fb_events = journal.list_events(scope_kind="session", scope_id=sid2, kind="feedback")
        assert len(fb_events) == 1
        req2_final = journal.get_request_record(req2_before.request_id)
        assert req2_final is not None
        assert req2_final.duration_ns == saved_dur
    finally:
        await mgr2.shutdown()
        engine.dispose()


# ---------------------------------------------------------------------------
# O-01-T06: Client zero-egress (pytest-socket), LangSmith off, import firewall & client guards
# ---------------------------------------------------------------------------


def _run_client_import_firewall_probe() -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys, stackhand.app as app; "
                "eng = app.create_sqlite_engine('sqlite://'); "
                "app.create_schema(eng); "
                "j = app.JournalStore(eng, env='client'); "
                "r = j.start_request(scope_kind='session', scope_id='s1', request_kind='work_prompt'); "
                "j.finish_request(r.request_id, outcome='answered'); "
                "bad = [m for m in sys.modules if m.startswith(('openinference', 'phoenix'))]; "
                "assert not bad, f'Forbidden modules imported in client mode: {bad}'"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )


async def test_o01_t06_client_local_correlation_zero_egress_langsmith_off_and_import_firewall(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """O-01-T06: Client work+add local trace lookup, zero sockets via pytest-socket, LangSmith disabled, no openinference import."""
    # 1. Subprocess import firewall: importing stackhand.app in client mode NEVER imports openinference/phoenix!
    probe = await asyncio.to_thread(_run_client_import_firewall_probe)
    assert probe.returncode == 0, probe.stderr

    # 2. Poison LangSmith & OTLP env vars
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2_canary_client_blocked")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:19999/v1/traces")

    # 3. Verify enabling tracing / injecting eval journal in client raises ValueError
    with pytest.raises(ValueError):
        AppRuntimeConfig(env="client", tracing_enabled=True)
    with pytest.raises(ValueError):
        TelemetryRecorder(env="client", enabled=True)

    eval_tel = TelemetryRecorder(env="eval", enabled=True, span_exporter=InMemorySpanExporter())
    try:
        eng_guard = create_sqlite_engine("sqlite://")
        create_schema(eng_guard)
        bad_eval_journal = JournalStore(eng_guard, env="eval", telemetry=eval_tel)
        with pytest.raises(ValueError):
            create_app(env="client", journal=bad_eval_journal)
        untraced_eval_journal = JournalStore(eng_guard, env="eval")
        with pytest.raises(ValueError):
            create_app(env="client", journal=untraced_eval_journal)
        eng_guard.dispose()
    finally:
        eval_tel.shutdown()

    # 4. Run BOTH work and add flows in env='client' with sockets HARD-DISABLED via pytest-socket!
    db_file = tmp_path / "t06_client.sqlite"
    log_file = tmp_path / "t06_client.jsonl"
    cfg = build_client_config(db_url=f"sqlite:///{db_file}", log_file=log_file)

    langsmith_states: list[bool | None] = []
    class _LsCheckState(TypedDict, total=False):
        next_action: str
        close_reason: str
        final_message: str
        final_speaker: str

    # Verify directly that inside LangGraph node execution langsmith tracing_context is disabled!
    def _record_ls_flag_node(state: _LsCheckState) -> _LsCheckState:
        _ = state
        ctx = langsmith.get_tracing_context()
        langsmith_states.append(ctx.get("enabled"))
        return {
            "next_action": "end",
            "close_reason": "answer_limit",
            "final_message": "Готово",
            "final_speaker": "assistant",
        }

    from langgraph.graph import END, START, StateGraph

    ls_graph: StateGraph[_LsCheckState, Any, _LsCheckState, _LsCheckState] = StateGraph(_LsCheckState)
    ls_graph.add_node("check_ls", _record_ls_flag_node)
    ls_graph.add_edge(START, "check_ls")
    ls_graph.add_edge("check_ls", END)
    runner_checked = LangGraphSessionRunner(
        work_graph=ls_graph,
        add_graph=build_scripted_add_graph(AddScriptConfig(fixed_server_id="srv-t06-client")),
    )

    app = create_app(config=cfg, runner=runner_checked)
    services = app.state.services
    assert services.telemetry is not None
    assert services.telemetry.is_enabled is False
    assert services.telemetry.exporter_count == 0

    pytest_socket.disable_socket()
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # Work path
            s_work = (await client.post("/sessions", json={"mode": "work", "command_id": "t06-w1"})).json()[
                "session_id"
            ]
            w_id = (await client.get(f"/sessions/{s_work}")).json()["pending"]["id"]
            await client.post(
                f"/sessions/{s_work}/input",
                json={"command_id": "t06-wp1", "input": {"kind": "prompt", "wait_id": w_id, "text": "Привет"}},
            )
            await _wait_for_snapshot(client, s_work, lambda s: s["closed"] is not None)
            assert langsmith_states == [False]

            # Add path
            pf = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "10.6.6.6",
                    "conn-user": "ops",
                    "conn-ssh-key": _TEST_SSH_KEY,
                    "description": "Локальный сервер",
                },
            )
            assert pf.status_code == 200
            s_add = (
                await client.post(
                    "/sessions",
                    json={
                        "mode": "add",
                        "command_id": "t06-a1",
                        "admission_id": pf.json()["admission_id"],
                    },
                )
            ).json()["session_id"]
            c_snap = await _wait_for_snapshot(
                client, s_add, lambda s: s["pending"] and s["pending"]["kind"] == "card"
            )
            await client.post(
                f"/sessions/{s_add}/input",
                json={
                    "command_id": "t06-ac1",
                    "input": {"kind": "confirm", "wait_id": c_snap["pending"]["id"]},
                },
            )
            await _wait_for_snapshot(client, s_add, lambda s: s["closed"] is not None)
    finally:
        pytest_socket.enable_socket()
        await services.session_manager.shutdown()
        if services.app_logger is not None:
            close_logger_handlers(services.app_logger)

    # Local trace lookup succeeds for BOTH work and add requests!
    w_reqs = services.journal.list_request_records(session_id=s_work)
    a_reqs = services.journal.list_request_records(session_id=s_add)
    assert len(w_reqs) == 1 and len(a_reqs) == 1
    assert w_reqs[0].trace_id.startswith("local-") and w_reqs[0].trace_mode == "local_client"
    assert a_reqs[0].trace_id.startswith("local-") and a_reqs[0].trace_mode == "local_client"
    assert w_reqs[0].root_span_id is None and a_reqs[0].root_span_id is None

    rep_w = lookup_trace(w_reqs[0].trace_id, engine=services.engine, log_files=[log_file])
    rep_a = lookup_trace(a_reqs[0].trace_id, engine=services.engine, log_files=[log_file])
    assert rep_w.complete is True and rep_w.correlation_status == "correlated"
    assert rep_a.complete is True and rep_a.correlation_status == "correlated"

    # Phoenix lookup on client trace is strictly forbidden!
    with pytest.raises(ValueError):
        lookup_trace(w_reqs[0].trace_id, engine=services.engine, phoenix_base_url="http://127.0.0.1:6006")
    services.engine.dispose()


# ---------------------------------------------------------------------------
# O-01-T07: Synthetic canary markers across logs, Uvicorn, OTel spans, 422 & archive
# ---------------------------------------------------------------------------


async def test_o01_t07_canary_markers_across_logs_uvicorn_spans_validation_and_archive(
    tmp_path: Path,
) -> None:
    """O-01-T07: Zero marker leaks in JSON logs, Uvicorn logs, OTel spans; SSH key absent everywhere; reply kept in archive."""
    m_ssh = "CANARY_SSH_KEY_MARKER_T07_A1"
    m_desc = "CANARY_DESC_MARKER_T07_B2"
    m_prompt = "CANARY_PROMPT_MARKER_T07_C3"
    m_exc = "CANARY_EXC_MARKER_T07_D4"
    m_query = "CANARY_QUERY_MARKER_T07_E5"
    m_errdet = "CANARY_ERRDETAIL_MARKER_T07_F6"
    m_comment = "CANARY_COMMENT_MARKER_T07_G7"
    m_fixref = "CANARY_FIXREF_MARKER_T07_H8"
    m_wire = "CANARY_WIRESTR_MARKER_T07_I9"
    m_rawtool = "CANARY_RAWTOOL_MARKER_T07_J0"
    m_ip = "10.23.45.67"
    m_user = "ops_secret_user_t07"
    ssh_pem = f"-----BEGIN OPENSSH PRIVATE KEY-----\n{m_ssh}\n-----END OPENSSH PRIVATE KEY-----"

    all_non_public_markers = (
        m_ssh,
        m_desc,
        m_prompt,
        m_exc,
        m_query,
        m_errdet,
        m_comment,
        m_fixref,
        m_wire,
        m_rawtool,
        m_ip,
        m_user,
    )

    db_file = tmp_path / "t07.sqlite"
    log_file = tmp_path / "t07_app.jsonl"
    uv_log_file = tmp_path / "t07_uvicorn.jsonl"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    logger = configure_json_file_logger(log_file, logger_name="stackhand.test.o01.t07", env="eval")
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
            (WorkScriptStep(action="reply_wait_prompt", text="Разрешённый ответ ассистента T07."),)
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
        ) as client:
            # 1. Trigger 422 validation error containing SSH key & description canary
            r_422 = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "not-an-ip",
                    "conn-user": m_user,
                    "conn-ssh-key": ssh_pem,
                    "description": m_desc,
                },
            )
            assert r_422.status_code == 422
            assert m_ssh not in r_422.text

            # 2. Normal work prompt + assistant reply (permitted reply stays in public archive!)
            sid = (await client.post("/sessions", json={"mode": "work", "command_id": "t07-w"})).json()[
                "session_id"
            ]
            w0 = (await client.get(f"/sessions/{sid}")).json()["pending"]["id"]
            await client.post(
                f"/sessions/{sid}/input",
                json={"command_id": "t07-p1", "input": {"kind": "prompt", "wait_id": w0, "text": m_prompt}},
            )
            snap_ans = await _wait_for_snapshot(
                client, sid, lambda s: s["pending"] and s["pending"]["kind"] == "prompt"
            )
            # Public archive preserves permitted assistant reply WITHOUT trace_id/request_id/span_id!
            pub_text = json.dumps(snap_ans, ensure_ascii=False)
            assert "Разрешённый ответ ассистента T07." in pub_text
            assert "trace_id" not in pub_text
            assert "request_id" not in pub_text
            assert "span_id" not in pub_text

            # 3. Record model + tool events carrying error_detail, comment, fixture_ref, wire_str, raw_ollama_tool_calls_json
            req = journal.start_request(
                scope_kind="session",
                scope_id=sid,
                request_kind="work_prompt",
                session_id=sid,
            )
            journal.record_model_started(
                sid,
                role="local",
                turn_id="t07-turn",
                model_call_id="t07-mc",
                attempt_no=1,
                model_input={"messages": [{"role": "user", "content": m_prompt}]},
                sent_http_json={"model": "qwen3-27b"},
                model="qwen3-27b",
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
                elapsed_ns=1_000_000,
                expected_tool=True,
                format_valid=True,
                output={"raw_ollama_tool_calls_json": m_rawtool, "text": m_desc},
                error_detail=m_errdet,
                is_fixture=True,
                fixture_ref=m_fixref,
                parent_context=req.telemetry_parent,
            )
            journal.record_tool_started(
                sid,
                call_id="t07-call",
                name="host.now_resources",
                args={"host": m_ip, "user": m_user, "desc": m_desc},
                parent_context=req.telemetry_parent,
            )
            journal.record_tool_finished(
                sid,
                call_id="t07-call",
                name="host.now_resources",
                args={"host": m_ip},
                outcome="error",
                error={
                    "code": "infra",
                    "subcode": "timeout",
                    "comment": m_comment,
                    "example": f"example_hint_{m_desc}",
                },
                wire_str=m_wire,
                is_fixture=True,
                fixture_ref=m_fixref,
                parent_context=req.telemetry_parent,
            )
            journal.finish_request(req.request_id, outcome="answered")

            # Export observations bundle -> SSH key MUST be absent!
            bundle = export_observations_bundle(
                journal,
                scope_keys=[("session", sid)],
                manifest=ManifestIdentity(
                    run_id="run-t07",
                    test_id="o01-t07",
                    test_hash="a" * 64,
                    variant="A",
                    repeat=1,
                    build=BuildIdentity(
                        ollama_version="0.40.21",
                        model_name="qwen3-27b",
                        model_digest="sha256:abc",
                        modelfile_hash="def",
                        prompt_hashes={"orchestrator": "p1"},
                        dataset_version="1",
                        dataset_hash="h1",
                    ),
                ),
                output_dir=tmp_path / "obs_t07",
            )
            obs_text = (tmp_path / "obs_t07" / "observations.jsonl").read_text(encoding="utf-8")
            assert m_ssh not in obs_text
            assert bundle.is_complete is True

        # 4. Exercise Uvicorn safe logging config (access log with client IP + query secret, error log with raw exception)
        import logging.config as log_cfg

        uv_cfg = build_uvicorn_log_config(env="eval", log_level="info", log_file=uv_log_file)
        log_cfg.dictConfig(uv_cfg)
        uv_access = logging.getLogger("uvicorn.access")
        uv_error = logging.getLogger("uvicorn.error")
        uv_access.info(
            '%s - "%s %s HTTP/%s" %d',
            f"{m_ip}:54321",
            "POST",
            f"/sessions/{sid}/input?token={m_query}",
            "1.1",
            200,
        )
        uv_error.error("Failed request for %s key=%s err=%s", m_user, ssh_pem, m_exc)
        for lg in (uv_access, uv_error, logging.getLogger("uvicorn")):
            close_logger_handlers(lg)

        # 5. Fallback log on SQLite outage carrying markers in detail/context
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE feedback_records"))
            conn.execute(text("DROP TABLE model_dispatch_validations"))
            conn.execute(text("DROP TABLE journal_events"))
        journal.record_system_error_safe(
            scope_kind="session",
            scope_id=sid,
            step="t07.fallback",
            detail=f"{m_exc} {ssh_pem} {m_ip} {m_user}",
            context={"description": m_desc, "comment": m_comment},
            request_id=req.request_id,
            parent_context=req.telemetry_parent,
        )

        close_logger_handlers(logger)

        app_log_text = log_file.read_text(encoding="utf-8")
        uv_log_text = uv_log_file.read_text(encoding="utf-8")
        spans_dump = json.dumps(
            [
                {
                    "name": s.name,
                    "status": s.status.description,
                    "attrs": dict(s.attributes or {}),
                    "events": [dict(e.attributes or {}) for e in s.events],
                }
                for s in exporter.get_finished_spans()
            ],
            ensure_ascii=False,
        )
        db_bytes = db_file.read_bytes()

        # ZERO markers in JSON logs, Uvicorn logs, or OTel spans!
        for marker in all_non_public_markers:
            assert marker not in app_log_text, f"Marker {marker} leaked into app JSON log!"
            assert marker not in uv_log_text, f"Marker {marker} leaked into Uvicorn JSON log!"
            assert marker not in spans_dump, f"Marker {marker} leaked into OTel spans!"

        # SSH key absent from SQLite bytes too!
        assert m_ssh.encode("utf-8") not in db_bytes

        # Confirm Uvicorn access log safely folded route template!
        uv_lines = [json.loads(ln) for ln in uv_log_text.splitlines() if ln.strip()]
        assert any(
            ln.get("event") == "http.access"
            and ln.get("http_route") == "/sessions/{session_id}/input"
            and ln.get("http_status") == 200
            for ln in uv_lines
        )
    finally:
        await app.state.services.session_manager.shutdown()
        telemetry.shutdown()
        close_logger_handlers(logger)
        engine.dispose()


# ---------------------------------------------------------------------------
# O-01-T08: Phoenix down, SQLite failure, mid-request crash & legacy v1 migration
# ---------------------------------------------------------------------------


async def test_o01_t08_phoenix_down_sqlite_failure_crash_and_legacy_v1_migration(
    tmp_path: Path,
) -> None:
    """O-01-T08: Phoenix unreachable gap, SQLite outage fallback without seq, crash no fabricated close, legacy v1 migration."""
    # (a) Phoenix unreachable -> gap reported while SQLite + JSON logs remain intact!
    db_a = tmp_path / "t08_a.sqlite"
    log_a = tmp_path / "t08_a.jsonl"
    eng_a = create_sqlite_engine(f"sqlite:///{db_a}")
    create_schema(eng_a)
    log_a_inst = configure_json_file_logger(log_a, logger_name="stackhand.test.o01.t08a", env="eval")
    tel_a = TelemetryRecorder(env="eval", enabled=True, span_exporter=InMemorySpanExporter())
    j_a = JournalStore(eng_a, env="eval", fallback_logger=log_a_inst, event_logger=log_a_inst, telemetry=tel_a)
    j_a.open_session("s-t08a", mode="work")
    req_a = j_a.start_request(scope_kind="session", scope_id="s-t08a", request_kind="work_prompt")
    j_a.finish_request(req_a.request_id, outcome="answered")
    close_logger_handlers(log_a_inst)

    def _unreachable_transport(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused")

    rep_down = lookup_trace(
        req_a.trace_id,
        engine=eng_a,
        log_files=[log_a],
        phoenix_base_url="http://127.0.0.1:6006",
        phoenix_mode="httpx",
        transport=httpx.MockTransport(_unreachable_transport),
    )
    assert rep_down.complete is False
    assert rep_down.correlation_status == "incomplete"
    assert rep_down.phoenix_verification is not None
    assert rep_down.phoenix_verification.ok is False
    assert any(g.code == "phoenix_fetch_failed" for g in rep_down.gaps)
    assert len(rep_down.sqlite_event_ids) >= 2
    assert len(rep_down.json_log_event_ids) >= 2
    tel_a.shutdown()
    eng_a.dispose()

    # (b) SQLite write failure -> technical message + safe fallback log with trace_id & seq=None!
    db_b = tmp_path / "t08_b.sqlite"
    log_b = tmp_path / "t08_b.jsonl"
    eng_b = create_sqlite_engine(f"sqlite:///{db_b}")
    create_schema(eng_b)
    log_b_inst = configure_json_file_logger(log_b, logger_name="stackhand.test.o01.t08b", env="client")
    j_b = JournalStore(eng_b, env="client", fallback_logger=log_b_inst, event_logger=log_b_inst)
    j_b.open_session("s-t08b", mode="work")
    req_b = j_b.start_request(scope_kind="session", scope_id="s-t08b", request_kind="work_prompt")
    with eng_b.begin() as conn:
        conn.execute(text("DROP TABLE journal_events"))
    out_b = j_b.record_system_error_safe(
        scope_kind="session",
        scope_id="s-t08b",
        step="persist_turn",
        detail="disk full",
        request_id=req_b.request_id,
        parent_context=req_b.telemetry_parent,
    )
    assert out_b.persisted is False
    assert out_b.logged_to_fallback is True
    assert out_b.user_message == INTERNAL_ERROR_USER_MESSAGE
    close_logger_handlers(log_b_inst)
    fb_lines = [json.loads(ln) for ln in log_b.read_text(encoding="utf-8").splitlines() if ln.strip()]
    fb_err = [ln for ln in fb_lines if ln.get("event") == "system.error.fallback"]
    assert len(fb_err) == 1
    assert fb_err[0]["trace_id"] == req_b.trace_id
    assert fb_err[0]["fallback"] is True
    assert "seq" not in fb_err[0]
    eng_b.dispose()

    # (c) Mid-request crash (shutdown) -> NO fabricated session.closed or request.finished!
    db_c = tmp_path / "t08_c.sqlite"
    eng_c = create_sqlite_engine(f"sqlite:///{db_c}")
    create_schema(eng_c)
    j_c = JournalStore(eng_c, env="client")
    entered = asyncio.Event()
    never_release = asyncio.Event()
    runner_c = LangGraphSessionRunner(
        work_graph=build_scripted_work_graph(
            (WorkScriptStep(action="reply_wait_prompt", on_entered=entered, wait_before_emit=never_release),)
        )
    )
    mgr_c = SessionManager(server_repo=ServerRepository(eng_c), journal=j_c, runner=runner_c)
    r_c = await mgr_c.create_session(CreateSessionRequest(command_id="t08-c", mode="work"))
    s_c = r_c.session_id
    w_c = (await mgr_c.get_snapshot(s_c)).pending
    assert w_c is not None
    await mgr_c.submit_input(
        s_c,
        SessionInputRequest(
            command_id="t08-cp1",
            input=PromptInput(kind="prompt", wait_id=w_c.id, text="Зависни"),
        ),
    )
    await asyncio.wait_for(entered.wait(), timeout=3.0)
    await mgr_c.shutdown()

    archive_c = j_c.get_session_archive(s_c)
    assert archive_c.closed is None
    reqs_c = j_c.list_request_records(session_id=s_c)
    assert len(reqs_c) == 1
    assert reqs_c[0].outcome is None
    assert reqs_c[0].duration_ns is None
    assert reqs_c[0].duration_reason == "unterminated"
    rep_c = lookup_trace(reqs_c[0].trace_id, engine=eng_c)
    assert rep_c.complete is False
    assert any(g.code == "missing_request_terminal" for g in rep_c.gaps)
    eng_c.dispose()

    # (d) Legacy v1 SQLite database -> idempotent ensure_schema migration + legacy_uncorrelated without guessing!
    db_v1 = tmp_path / "legacy_v1.sqlite"
    raw_conn = sqlite3.connect(db_v1)
    raw_conn.executescript(
        """
        CREATE TABLE journal_events (
            event_id TEXT PRIMARY KEY,
            schema_version INTEGER NOT NULL,
            env TEXT NOT NULL,
            series_id TEXT,
            scope_kind TEXT NOT NULL,
            scope_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            public_seq INTEGER,
            ts TEXT NOT NULL,
            kind TEXT NOT NULL,
            session_id TEXT,
            operation_id TEXT,
            server_id TEXT,
            role TEXT,
            turn_id TEXT,
            run_id TEXT,
            call_id TEXT,
            parent_call_id TEXT,
            model_call_id TEXT,
            attempt_no INTEGER,
            message_id TEXT,
            is_fixture INTEGER NOT NULL DEFAULT 0,
            fixture_ref TEXT,
            trace_id TEXT,
            span_id TEXT,
            payload TEXT NOT NULL,
            content_hash TEXT NOT NULL
        );
        INSERT INTO journal_events (
            event_id, schema_version, env, scope_kind, scope_id, seq, public_seq,
            ts, kind, session_id, trace_id, span_id, payload, content_hash
        ) VALUES
        ('evt-v1-open', 1, 'eval', 'session', 's-legacy', 1, NULL,
         '2026-09-01T10:00:00.000000Z', 'session.opened', 's-legacy', NULL, NULL,
         '{"mode":"work"}', 'legacyhash1'),
        ('evt-v1-model', 1, 'eval', 'session', 's-legacy', 2, NULL,
         '2026-09-01T10:00:01.000000Z', 'model.started', 's-legacy',
         '11111111111111111111111111111111', '2222222222222222',
         '{"model":"qwen3"}', 'legacyhash2');
        """
    )
    raw_conn.commit()
    raw_conn.close()

    # Read-only URL MUST refuse schema mutation!
    ro_eng = create_sqlite_engine(f"sqlite:///file:{db_v1}?mode=ro&uri=true")
    with pytest.raises(ValueError):
        ensure_schema(ro_eng)
    ro_eng.dispose()

    # Read-write ensure_schema migrates cleanly and is idempotent!
    rw_eng = create_sqlite_engine(f"sqlite:///{db_v1}")
    ensure_schema(rw_eng)
    ensure_schema(rw_eng)
    j_v1 = JournalStore(rw_eng, env="eval")
    v1_events = j_v1.list_events(scope_kind="session", scope_id="s-legacy")
    assert len(v1_events) == 2
    assert all(e.correlation_status == "legacy_uncorrelated" for e in v1_events)
    assert v1_events[0].request_id is None
    # lookup_trace on legacy trace_id flags legacy_uncorrelated and does NOT stitch evt-v1-open!
    rep_v1 = lookup_trace("11111111111111111111111111111111", engine=rw_eng)
    assert rep_v1.correlation_status == "legacy_uncorrelated"
    assert rep_v1.incomplete is True
    assert rep_v1.sqlite_event_ids == ("evt-v1-model",)
    rw_eng.dispose()


# ---------------------------------------------------------------------------
# O-01-T09: Direct non-REST technical requests, baseline_seq, fixture & SLI isolation
# ---------------------------------------------------------------------------


def test_o01_t09_non_rest_technical_requests_fixture_and_sli_isolation(tmp_path: Path) -> None:
    """O-01-T09: 2 direct node-isolate repeats with fixture handle & baseline_seq leave product SLIs unchanged."""
    db_file = tmp_path / "t09.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)

    try:
        # 1. Seed 1 normal product session (100% valid, 100% completed, 0 dislikes)
        journal.open_session("s-prod", mode="work", ts="2026-11-01T10:00:00Z")
        journal.record_model_finished(
            "s-prod",
            role="local",
            turn_id="t1",
            model_call_id="mc-prod-1",
            attempt_no=1,
            status="ok",
            elapsed_ns=1_000_000,
            expected_tool=True,
            format_valid=True,
            ts="2026-11-01T10:00:02Z",
        )
        journal.close_session("s-prod", reason="answer_limit", ts="2026-11-01T10:00:05Z")

        sli_before = compute_sli_report(
            engine,
            env="eval",
            from_utc="2026-11-01T00:00:00Z",
            to_utc="2026-11-02T00:00:00Z",
        )
        assert sli_before.valid_pct == pytest.approx(100.0)
        assert sli_before.completed_pct == pytest.approx(100.0)
        assert sli_before.dislikes == 0

        # 2. Execute 2 non-REST node-isolate repeats with prehistory (baseline_seq) + fixture override!
        eval_unit = "main/node-isolate/local/answer-from-return/01-disk-usage"
        roots: list[tuple[str, str, int]] = []
        for repeat_no in (1, 2):
            sid = f"eval-ni-r{repeat_no}"
            journal.open_session(sid, mode="work", ts="2026-11-01T11:00:00Z", sli_excluded=True)
            _, pre_pos = journal.record_message(
                sid,
                speaker="user",
                text="Предыстория шага",
                ts="2026-11-01T11:00:01Z",
                sli_excluded=True,
            )
            baseline_seq = pre_pos.seq

            with journal.open_technical_request(
                scope_kind="session",
                scope_id=sid,
                request_kind="eval_node_isolate",
                eval_unit_ref=eval_unit,
                repeat_no=repeat_no,
                ts="2026-11-01T11:00:02Z",
            ) as tech_req:
                journal.record_model_finished(
                    sid,
                    role="local",
                    turn_id="t-ni",
                    model_call_id=f"mc-ni-{repeat_no}",
                    attempt_no=1,
                    status="ok",
                    elapsed_ns=2_000_000,
                    expected_tool=True,
                    format_valid=False,  # Would drop valid_pct if NOT sli_excluded!
                    ts="2026-11-01T11:00:03Z",
                    parent_context=tech_req.telemetry_parent,
                )
                journal.record_tool_finished(
                    sid,
                    call_id=f"c-fix-{repeat_no}",
                    name="host.volumes_usage",
                    args={},
                    outcome="ok",
                    result=_sample_obs_wire({"used_pct": 85}),
                    is_fixture=True,
                    fixture_ref=f"fixture://{eval_unit}#r{repeat_no}",
                    ts="2026-11-01T11:00:04Z",
                    parent_context=tech_req.telemetry_parent,
                )
                journal.close_session(
                    sid,
                    reason="internal_error",  # Would drop completed_pct if NOT sli_excluded!
                    ts="2026-11-01T11:00:05Z",
                    parent_context=tech_req.telemetry_parent,
                )
                roots.append((tech_req.request_id, tech_req.trace_id, baseline_seq))

        assert roots[0][0] != roots[1][0]
        assert roots[0][1] != roots[1][1]

        for repeat_no, (rid, tid, b_seq) in enumerate(roots, start=1):
            rec = journal.get_request_record(rid)
            assert rec is not None
            assert rec.request_kind == "eval_node_isolate"
            assert rec.eval_unit_ref == eval_unit
            assert rec.repeat_no == repeat_no
            assert rec.sli_excluded is True

            # Prehistory (seq <= baseline_seq) is NOT inside executed request events!
            exec_evs = journal.list_events_by_trace_id(tid)
            assert all(e.seq > b_seq for e in exec_evs)
            fixture_evs = [e for e in exec_evs if e.is_fixture]
            assert len(fixture_evs) == 1
            assert fixture_evs[0].kind == "tool.finished"

        # Product SLIs remain BIT-FOR-BIT UNCHANGED!
        sli_after = compute_sli_report(
            engine,
            env="eval",
            from_utc="2026-11-01T00:00:00Z",
            to_utc="2026-11-02T00:00:00Z",
        )
        assert sli_after.valid_pct == sli_before.valid_pct == pytest.approx(100.0)
        assert sli_after.completed_pct == sli_before.completed_pct == pytest.approx(100.0)
        assert sli_after.dislikes == sli_before.dislikes == 0
    finally:
        telemetry.shutdown()
        engine.dispose()


# ---------------------------------------------------------------------------
# O-03 Group U: OpenInference LLM/TOOL attrs, ssh.attempt, interrupted delegate, mandatory_inputs & sentinel guard
# ---------------------------------------------------------------------------


async def test_o03_group_u_openinference_ssh_attempt_interrupted_delegate_mandatory_inputs_and_sentinel_guard(
    tmp_path: Path,
) -> None:
    """O-03 Group U: OpenInference token counts & tool attrs, ssh.attempt span event, interrupted tool span, mandatory_inputs, sentinel guard & OPERATIONS.md."""
    db_file = tmp_path / "o03_u.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    journal = JournalStore(engine, env="eval", telemetry=telemetry)

    try:
        journal.open_session("s-o03", mode="work")
        req = journal.start_request(scope_kind="session", scope_id="s-o03", request_kind="work_prompt")

        # 1. OpenInference LLM token counts: (0, 7), (12, None), (None, None)
        for idx, (p_tok, e_tok) in enumerate(((0, 7), (12, None), (None, None)), start=1):
            journal.record_model_started(
                "s-o03",
                role="orchestrator",
                turn_id=f"turn-{idx}",
                model_call_id=f"mc-{idx}",
                attempt_no=1,
                model_input={"messages": []},
                sent_http_json={"model": "stackhand-qwen38-27b:q8"},
                model="stackhand-qwen38-27b:q8",
                parent_context=req.telemetry_parent,
            )
            journal.record_model_finished(
                "s-o03",
                role="orchestrator",
                turn_id=f"turn-{idx}",
                model_call_id=f"mc-{idx}",
                attempt_no=1,
                status="ok",
                elapsed_ns=1_000_000,
                expected_tool=False,
                prompt_eval_count=p_tok,
                eval_count=e_tok,
                parent_context=req.telemetry_parent,
            )

        # 2. TOOL span with safe_input / safe_output / telemetry_meta + ssh.attempt span event (0 tool count bump)
        journal.record_tool_started(
            "s-o03",
            call_id="c-handle-1",
            name="host.volumes_usage",
            args={"window_s": 300},
            tool_class="handle_a",
            safe_input={"window_s": 300},
            parent_context=req.telemetry_parent,
        )
        journal.record_ssh_attempt(
            "session",
            "s-o03",
            attempt_no=1,
            outcome="timeout",
            duration_ns=2_500_000,
            terminates_retry=False,
            error_code="ssh_timeout",
            call_id="c-handle-1",
            parent_context=req.telemetry_parent,
        )
        journal.record_tool_finished(
            "s-o03",
            call_id="c-handle-1",
            name="host.volumes_usage",
            args={"window_s": 300},
            outcome="ok",
            result=_sample_obs_wire({"secret_path": "/var/log/raw"}),
            tool_class="handle_a",
            wire_str='{"raw_wire":"ONLY_IN_SQLITE"}',
            telemetry_meta={"source_kind": "periodic", "gap_count": 0, "truncated": False},
            safe_output={"volume_count": 2},
            parent_context=req.telemetry_parent,
        )

        # 3. Interrupted delegate tool span auto-closed on session.closed
        journal.record_tool_started(
            "s-o03",
            call_id="c-del-open",
            name="delegate",
            args={"server-name": "srv-1"},
            tool_class="delegate",
            parent_context=req.telemetry_parent,
        )
        close_pos = journal.close_session("s-o03", reason="stopped", parent_context=req.telemetry_parent)
        journal.finish_request(req.request_id, outcome="stopped", close_reason="stopped")

        spans = list(exporter.get_finished_spans())
        llm_spans = [s for s in spans if (s.attributes or {}).get("openinference.span.kind") == "LLM"]
        assert len(llm_spans) == 3
        a1 = dict(llm_spans[0].attributes or {})
        a2 = dict(llm_spans[1].attributes or {})
        a3 = dict(llm_spans[2].attributes or {})
        assert a1["llm.token_count.prompt"] == 0
        assert a1["llm.token_count.completion"] == 7
        assert a1["llm.token_count.total"] == 7
        assert a2["llm.token_count.prompt"] == 12
        assert "llm.token_count.completion" not in a2
        assert "llm.token_count.total" not in a2
        assert "llm.token_count.prompt" not in a3
        assert "llm.token_count.completion" not in a3
        assert "llm.token_count.total" not in a3

        # Parent CHAIN span NEVER copies llm.token_count.*!
        chain_span = next(s for s in spans if (s.attributes or {}).get("openinference.span.kind") == "CHAIN")
        assert not any(k.startswith("llm.token_count.") for k in (chain_span.attributes or {}))

        # TOOL span has OpenInference attrs + ssh.attempt event, ZERO raw wire_str!
        tool_span = next(s for s in spans if s.name == "stackhand.tool.host.volumes_usage")
        t_attrs = dict(tool_span.attributes or {})
        assert t_attrs["openinference.span.kind"] == "TOOL"
        assert t_attrs["tool.name"] == "host.volumes_usage"
        assert "ONLY_IN_SQLITE" not in json.dumps(t_attrs)
        assert "volume_count" in str(t_attrs.get("output.value", ""))
        ssh_ev = [e for e in tool_span.events if e.name == "ssh.attempt"]
        assert len(ssh_ev) == 1
        assert dict(ssh_ev[0].attributes or {})["outcome"] == "timeout"
        assert dict(ssh_ev[0].attributes or {})["attempt_no"] == 1
        # ssh.attempt did NOT bump tool call counts
        assert len(journal.list_events(scope_kind="session", scope_id="s-o03", kind="tool.finished")) == 1

        # Interrupted delegate span tagged cleanly!
        del_span = next(s for s in spans if s.name == "stackhand.tool.delegate")
        d_attrs = dict(del_span.attributes or {})
        assert d_attrs["stackhand.interrupted"] is True
        assert d_attrs["stackhand.close_reason"] == "stopped"
        assert d_attrs["stackhand.closed_event_id"] == close_pos.event_id

        # 4. InstallReceiptValidationResult.mandatory_inputs
        spec = build_default_manifest_spec(
            "1",
            ["host"],
            required_sources=(
                RequiredSourceSpec(profile="host", src="cpu", kind="periodic", v="1"),
                RequiredSourceSpec(profile="host", src="mem", kind="periodic", v="1"),
                RequiredSourceSpec(profile="host", src="disk", kind="periodic", v="1"),
            ),
        )
        partial_receipt = InstallReceipt(
            operation_id="op-mi",
            server_id="srv-mi",
            outcome="ready",
            records=(
                {
                    "profile": "host",
                    "src": "cpu",
                    "kind": "periodic",
                    "v": "1",
                    "observed": "2026-11-01T10:00:00Z",
                    "new_write": True,
                },
                {
                    "profile": "host",
                    "src": "mem",
                    "kind": "periodic",
                    "v": "1",
                    "observed": "2026-10-01T10:00:00Z",
                    "new_write": False,
                },
            ),
        )
        verdict = validate_install_receipt(
            partial_receipt,
            expected_operation_id="op-mi",
            expected_server_id="srv-mi",
            manifest_spec=spec,
        )
        assert verdict.valid is False
        assert len(verdict.mandatory_inputs) == 3
        assert verdict.mandatory_inputs[0]["src"] == "cpu" and verdict.mandatory_inputs[0]["matched"] is True
        assert verdict.mandatory_inputs[0]["new_write"] is True
        assert verdict.mandatory_inputs[1]["src"] == "mem" and verdict.mandatory_inputs[1]["matched"] is False
        assert verdict.mandatory_inputs[1]["new_write"] is False
        assert verdict.mandatory_inputs[2]["src"] == "disk" and verdict.mandatory_inputs[2]["matched"] is False
        assert verdict.mandatory_inputs[2]["observed"] is None
        assert verdict.mandatory_inputs[2]["new_write"] is None

        # 5. ReplaySentinelCredentials rejected on ALL live production boundaries!
        sentinel = ReplaySentinelCredentials()
        with pytest.raises(TypeError):
            TransportCredentials(ip="10.0.0.1", user="ops", _ssh_key=sentinel)  # type: ignore[arg-type]
        repo = ServerRepository(engine)
        with pytest.raises(TypeError):
            repo.create_install_intent(
                operation_id="op-sent",
                session_id="s-sent",
                card_revision=1,
                manifest_version="1",
                conn_ip="10.0.0.1",
                conn_user="ops",
                ssh_key=sentinel,  # type: ignore[arg-type]
                server_name="S",
                short_desc="D",
                full_desc="F",
                tags=["host"],
                tags_short_desc={"host": "H"},
                tags_full_desc={"host": "H"},
                inspected_on=date(2026, 11, 1),
            )
        checker = H04PreflightChecker(known_hosts=None)
        with pytest.raises(TypeError):
            await checker.check(sentinel, description="bad")  # type: ignore[arg-type]
        coord = InstallCommitCoordinator(
            servers=repo,
            journal=journal,
            installer=_GateToolkitInstaller(asyncio.Event(), asyncio.Event()),
        )
        with pytest.raises(TypeError):
            await coord.execute_confirmed_install(
                operation_id="op-sent",
                session_id="s-sent",
                card_revision=1,
                manifest_spec=spec,
                credentials=sentinel,  # type: ignore[arg-type]
                server_name="S",
                short_desc="D",
                full_desc="F",
                tags=["host"],
                tags_short_desc={"host": "H"},
                tags_full_desc={"host": "H"},
                inspected_on=date(2026, 11, 1),
            )

        # 6. OPERATIONS.md item 9 documentation check
        ops_md = (Path(__file__).resolve().parents[2] / "stackhand" / "app" / "OPERATIONS.md").read_text(
            encoding="utf-8"
        )
        assert "SafeJsonLoggingFilter" in ops_md
        assert "lookup_trace" in ops_md
        assert "request_records" in ops_md
        assert "legacy_uncorrelated" in ops_md
        assert "ClientDataExportForbiddenError" in ops_md
    finally:
        telemetry.shutdown()
        engine.dispose()


# ---------------------------------------------------------------------------
# CP-O1 Micro-Patch Regressions: Finding 5 (O-03-T12) & Finding 4 (O-01-T02)
# ---------------------------------------------------------------------------


def test_o03_t12_replay_tool_record_preserves_exact_wire_str_and_legacy_fallback(
    tmp_path: Path,
) -> None:
    """Finding 5 (O-03-T12 / 04.4): ReplayToolRecord returns exact verbatim wire_str while legacy v1 rows fall back to json.dumps."""
    db_file = tmp_path / "o03_t12_wire_str.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    journal = JournalStore(engine, env="eval")
    try:
        journal.open_session("s-wire", mode="work")

        # 1. Ok tool.finished with non-sorted key order & compact whitespace wire_str
        exact_ok_wire = '{"z_key":1,"a_key":2}'
        journal.record_tool_finished(
            "s-wire",
            call_id="c-wire-ok",
            name="host.cpu",
            args={"window_s": 60},
            outcome="ok",
            result=_sample_obs_wire({"z_key": 1, "a_key": 2}),
            run_id="run-1",
            wire_str=exact_ok_wire,
        )
        rec_ok = journal.extract_replay_tool_record(
            session_id="s-wire",
            run_id="run-1",
            call_id="c-wire-ok",
            expected_name="host.cpu",
            expected_args={"window_s": 60},
        )
        assert rec_ok.wire_str == exact_ok_wire
        assert rec_ok.wire_content() == exact_ok_wire
        assert rec_ok.wire_content() != json.dumps(rec_ok.observation, ensure_ascii=False)

        # 2. Error tool.finished with non-sorted key order wire_str
        exact_err_wire = '{"example":"Запросите период за последние 24ч","comment":"Нет данных","code":"no-data-for-period"}'
        journal.record_tool_finished(
            "s-wire",
            call_id="c-wire-err",
            name="host.cpu",
            args={"window_s": 120},
            outcome="error",
            error={
                "code": "no-data-for-period",
                "comment": "Нет данных",
                "example": "Запросите период за последние 24ч",
            },
            run_id="run-1",
            wire_str=exact_err_wire,
        )
        rec_err = journal.extract_replay_tool_record(
            session_id="s-wire",
            run_id="run-1",
            call_id="c-wire-err",
            expected_name="host.cpu",
            expected_args={"window_s": 120},
        )
        assert rec_err.wire_str == exact_err_wire
        assert rec_err.wire_content() == exact_err_wire
        assert rec_err.wire_content() != json.dumps(rec_err.error, ensure_ascii=False)

        # 3. Legacy v1 row recorded WITHOUT wire_str falls back cleanly to json.dumps(body, ensure_ascii=False)
        legacy_obs = _sample_obs_wire({"usage_pct": 42})
        journal.record_tool_finished(
            "s-wire",
            call_id="c-legacy-v1",
            name="host.cpu",
            args={"window_s": 300},
            outcome="ok",
            result=legacy_obs,
            run_id="run-1",
        )
        rec_legacy = journal.extract_replay_tool_record(
            session_id="s-wire",
            run_id="run-1",
            call_id="c-legacy-v1",
            expected_name="host.cpu",
            expected_args={"window_s": 300},
        )
        assert rec_legacy.wire_str is None
        assert rec_legacy.wire_content() == json.dumps(rec_legacy.observation, ensure_ascii=False)

        # 4. Non-string wire_str in raw SQLite payload is safely ignored (falls back to json.dumps)
        with engine.begin() as conn:
            raw_row = conn.execute(
                text(
                    "SELECT payload FROM journal_events WHERE scope_id = 's-wire' AND call_id = 'c-legacy-v1'"
                )
            ).scalar_one()
            mutated = json.loads(raw_row)
            mutated["wire_str"] = 12345
            conn.execute(
                text(
                    "UPDATE journal_events SET payload = :p WHERE scope_id = 's-wire' AND call_id = 'c-legacy-v1'"
                ),
                {"p": json.dumps(mutated, ensure_ascii=False)},
            )
        rec_bad_wire = journal.extract_replay_tool_record(
            session_id="s-wire",
            run_id="run-1",
            call_id="c-legacy-v1",
            expected_name="host.cpu",
            expected_args={"window_s": 300},
        )
        assert rec_bad_wire.wire_str is None
        assert rec_bad_wire.wire_content() == json.dumps(rec_bad_wire.observation, ensure_ascii=False)
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_o01_t02_add_session_runtime_context_initial_state_and_intent_distinct_from_preflight(
    tmp_path: Path,
) -> None:
    """Finding 4 (O-01-T02): add session mints distinct install operation_id across request_records, initial_state, SessionRuntimeContext, and InstallIntent while preserving preflight_operation_id link."""
    from collections.abc import Mapping as MappingABC

    from stackhand.app.graph_adapter import GraphStepResult, SessionRuntimeContext, ThreadExecutionStats

    db_file = tmp_path / "o01_t02_distinct_ops.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    captured_start: dict[str, Any] = {}
    captured_resumes: list[SessionRuntimeContext] = []

    add_cfg = AddScriptConfig(
        server_name="srv-distinct-op",
        short_desc="Проверка раздельных operation_id",
        tags=("host",),
        tags_short_desc={"host": "Ubuntu Linux"},
        tags_full_desc={"host": "Ubuntu 24.04 Linux"},
        fixed_server_id="srv-distinct-op-id",
    )
    inner_runner = LangGraphSessionRunner(add_graph=build_scripted_add_graph(add_cfg))

    class _CapturingRunner:
        async def start(
            self,
            *,
            session_id: str,
            mode: Any,
            initial_state: MappingABC[str, Any],
            runtime: SessionRuntimeContext,
        ) -> GraphStepResult:
            captured_start["initial_state"] = dict(initial_state)
            captured_start["runtime"] = runtime
            return await inner_runner.start(
                session_id=session_id,
                mode=mode,
                initial_state=initial_state,
                runtime=runtime,
            )

        async def resume(
            self,
            *,
            session_id: str,
            mode: Any,
            graph_input: MappingABC[str, Any],
            runtime: SessionRuntimeContext,
        ) -> GraphStepResult:
            captured_resumes.append(runtime)
            return await inner_runner.resume(
                session_id=session_id,
                mode=mode,
                graph_input=graph_input,
                runtime=runtime,
            )

        def get_thread_stats(self, session_id: str) -> ThreadExecutionStats:
            return inner_runner.get_thread_stats(session_id)

    entered = asyncio.Event()
    release = asyncio.Event()
    release.set()
    installer = _GateToolkitInstaller(entered, release)
    pf_checker = _ScriptedPreflightChecker([PreflightCheckResult(ok=True, applicable_profiles=("host",))])

    app = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        runner=_CapturingRunner(),  # type: ignore[arg-type]
        preflight_checker=pf_checker,
        installer=installer,
        env="client",
    )

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            r_pf = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "10.10.9.15",
                    "conn-user": "ops",
                    "conn-ssh-key": _TEST_SSH_KEY,
                    "description": "Сервер проверки distinct operation_id",
                },
            )
            assert r_pf.status_code == 200
            adm_id = r_pf.json()["admission_id"]
            pf_op_id = r_pf.json()["operation_id"]

            r_open = await client.post(
                "/sessions",
                json={"mode": "add", "command_id": "cmd-open-distinct", "admission_id": adm_id},
            )
            assert r_open.status_code == 200
            sid = r_open.json()["session_id"]

            snap_card = await _wait_for_snapshot(
                client, sid, lambda s: s["pending"] and s["pending"]["kind"] == "card"
            )
            r_conf = await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "cmd-confirm-distinct",
                    "input": {"kind": "confirm", "wait_id": snap_card["pending"]["id"]},
                },
            )
            assert r_conf.status_code == 200
            snap_done = await _wait_for_snapshot(client, sid, lambda s: s["closed"] is not None)
            assert snap_done["closed"]["reason"] == "added"

            # 1. RequestRecord has distinct install operation_id & preflight_operation_id == admission.operation_id
            add_reqs = journal.list_request_records(session_id=sid)
            assert len(add_reqs) == 1
            req_rec = add_reqs[0]
            assert req_rec.preflight_operation_id == pf_op_id
            assert req_rec.operation_id is not None
            assert req_rec.operation_id.startswith("op-install-")
            assert req_rec.operation_id != pf_op_id

            # 2. initial_state & SessionRuntimeContext (start + resume) carry both distinct IDs
            init_state = captured_start["initial_state"]
            start_rt: SessionRuntimeContext = captured_start["runtime"]
            assert init_state["operation_id"] == req_rec.operation_id
            assert init_state["preflight_operation_id"] == pf_op_id
            assert start_rt.operation_id == req_rec.operation_id
            assert start_rt.preflight_operation_id == pf_op_id
            assert start_rt.transport_credentials is not None
            assert start_rt.transport_credentials.operation_id == req_rec.operation_id
            assert len(captured_resumes) == 1
            assert captured_resumes[0].operation_id == req_rec.operation_id
            assert captured_resumes[0].preflight_operation_id == pf_op_id

            # 3. InstallIntent & committed server lifecycle use install_operation_id != preflight_operation_id
            assert installer.calls == [(req_rec.operation_id, "srv-distinct-op-id")]
            intent = repo.get_install_intent(req_rec.operation_id)
            assert intent.operation_id == req_rec.operation_id
            assert intent.operation_id != pf_op_id
            meta = repo.get_server_lifecycle_meta("srv-distinct-op-id")
            assert meta.operation_id == req_rec.operation_id
            assert meta.operation_id != pf_op_id

            # 4. session.opened links to successful preflight operation_id (contracts/journal.md:5)
            opened = journal.list_events(scope_kind="session", scope_id=sid, kind="session.opened")
            assert len(opened) == 1
            assert opened[0].operation_id == pf_op_id
            assert opened[0].payload["operation_id"] == pf_op_id
    finally:
        await app.state.services.session_manager.shutdown()
        engine.dispose()

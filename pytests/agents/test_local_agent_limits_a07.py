"""Phase A-04 tests for A07 quota boundaries, 100-send ceiling inside subgraph, strict msgpack, and errors.

Covers Check Rows & Invariants from `docs/plans/A/A-04.md`:
- Row 12a: 20/21 A/B reads within one local-agent run (20th executes, 21st rejected before execution
  with available actions `["answer","escalate"]`, both `answer` and `escalate` succeed outside quota,
  and a subsequent `delegate` opens a fresh run with 20 reads).
- Row 12b: 15/16 `delegate` attempts in one work session (15th executes, 16th rejected before
  execution with ZERO 16th SSH check and ZERO 16th `agent.started`, orchestrator then replies).
- Row 13: 100th physical send falls on a local-agent turn (tested for BOTH a proposed read AND a
  proposed terminal `answer`): `format_valid` recorded, proposed action NOT executed (0 handle calls,
  0 partial reply), parent `delegate` dispatch validation recorded, entire session closes `model_limit`.
- Additional hardening:
  - `LANGGRAPH_STRICT_MSGPACK=true` + `warnings.simplefilter("error")` across parent + per-invocation
    `local_agent` subgraph and isolated per-invocation checkpointer namespaces.
  - Unhandled Python exception in handle -> `system.error` + `internal_error` propagated up without
    leaking raw exception text.
  - 3 consecutive invalid turns -> `internal_error` and 10 consecutive quota refusals -> `tool_limit`
    propagated from inside the subgraph.
  - Stop (`asyncio.CancelledError`) mid-local-agent turn -> clean `stopped` closure without extra sends.
"""

from __future__ import annotations

import asyncio
import warnings
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from pytests.handles._ssh_fixture import FixtureHost
from stackhand.agents import (
    LOCAL_AGENT_EXEC_CONFIG_KEY,
    MODEL_LIMIT_USER_MESSAGE,
    ActionExecutionRequest,
    FixtureHandleOverride,
    InMemoryAgentRunSink,
    LocalAgentExecutionContext,
    LocalAgentSubgraphDeps,
    LocalHandleDispatcher,
    SessionBudgetRegistry,
    WorkGraphDeps,
    build_work_graph,
    compile_local_agent_subgraph,
    compile_work_graph,
    parse_local_agent_output,
)
from stackhand.app.graph_adapter import LangGraphSessionRunner
from stackhand.app.journal import INTERNAL_ERROR_USER_MESSAGE
from stackhand.app.schemas import SessionInputRequest, StopInput
from stackhand.app.sessions import SessionManager
from stackhand.handles import (
    Arguments,
    HandleError,
    HandleExecutor,
    HandleResult,
    HostReader,
    HostRuntimeContext,
    Observation,
    Window,
    get_handle,
)
from stackhand.inference import (
    ScriptedStep,
    SessionCallBudget,
    TurnRunner,
    make_scripted_failure,
    make_scripted_raw_reply,
    make_scripted_tool_reply,
)

from .helpers_a04 import (
    configure_host_now_resources,
    get_real_qwen38_gate,
    make_fixed_host_context,
    make_fixture_connection_factory,
    make_i06_client,
    make_sqlite_env,
    read_dispatch_validations,
    run_work_prompt,
    seed_server_for_fixture_host,
    snapshot_messages,
    step_utc_clock,
)


async def test_row12_local_agent_20_21_reads_and_both_terminals_outside_quota(
    tmp_path: Path,
) -> None:
    """Row 12a: 20th read executes, 21st rejected with `["answer","escalate"]`, both terminals work."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row12_reads.sqlite")
    async with FixtureHost() as host:
        try:
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-q20",
                session_id="sess-add-q20",
                server_id="srv-web-01",
                server_name="web-01",
                ip="192.0.2.10",
                short_desc="Веб-сервер",
                full_desc="Сервер web-01.",
                tags=("host",),
            )

            exec_count = [0]

            async def fast_now_override(
                args: Arguments,
                reader: HostReader,
                ctx: HostRuntimeContext,
                timeout_s: float,
            ) -> Observation:
                _ = (args, reader, timeout_s)
                exec_count[0] += 1
                return Observation(
                    data=[{"sample": exec_count[0], "cpu_pct": 15 + exec_count[0]}],
                    observed_at=ctx.now_iso(),
                    warnings=[],
                    truncated=False,
                )

            # Run 1: 20 valid reads -> 21st rejected -> answer succeeds!
            # Run 2: 20 valid reads -> 21st rejected -> escalate succeeds! (Proves BOTH terminals outside quota & fresh 20!)
            steps: list[Any] = [
                make_scripted_tool_reply(
                    "delegate",
                    {"server-name": "web-01", "prompt": "Серия из 20 замеров CPU (запуск 1)."},
                    call_id="del-run1",
                )
            ]
            for i in range(1, 22):  # 1..20 succeed, 21 rejected!
                steps.append(make_scripted_tool_reply("host.now_resources", {}, call_id=f"r1-read-{i}"))
            steps.append(
                make_scripted_tool_reply(
                    "answer",
                    {"text": "Выполнено 20 замеров CPU; 21-й отклонён по лимиту запуска."},
                    call_id="r1-ans",
                )
            )
            steps.append(
                make_scripted_tool_reply(
                    "delegate",
                    {"server-name": "web-01", "prompt": "Второй запуск с чистой квотой 20 чтений."},
                    call_id="del-run2",
                )
            )
            for i in range(1, 22):  # Fresh 20 reads -> 21st rejected!
                steps.append(make_scripted_tool_reply("host.now_resources", {}, call_id=f"r2-read-{i}"))
            steps.append(
                make_scripted_tool_reply(
                    "escalate",
                    {
                        "kind": "ambiguous",
                        "text": "Выполнено 20 проверок, требуется уточнение следующего объекта.",
                    },
                    call_id="r2-esc",
                )
            )
            steps.append(
                make_scripted_tool_reply(
                    "answer-user",
                    {"text": "Выполнены оба цикла проверок на web-01 (по 20 чтений в каждом)."},
                    call_id="user-q20",
                )
            )

            client = make_i06_client(steps, fixture_ref="row12-20-21-reads")
            clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                fixture_handle_overrides={"host.now_resources": fast_now_override},
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )

            sid = await run_work_prompt(mgr, "Проведи две серии замеров web-01")
            client.assert_complete()

            # Exactly 20 + 20 = 40 executions (the 21st in BOTH runs was rejected before execution!).
            assert exec_count[0] == 40

            # Verify both quota refusals recorded format_valid=True, executed=False, used=20, limit=20
            # and diagnostic listed exact available actions ["answer","escalate"]!
            rejected = journal.list_events(scope_kind="session", scope_id=sid, kind="tool.rejected")
            assert len(rejected) == 2
            for rej in rejected:
                assert rej.payload["reason"] == "quota_exceeded"
                assert rej.payload["format_valid"] is True
                assert rej.payload["executed"] is False
                assert rej.payload["used"] == 20 and rej.payload["limit"] == 20

            # Snapshot right after 21st attempt in Run 1 (index 22) contains diagnostic with ["answer","escalate"].
            diag_sys_r1 = str(client.snapshots[22].messages[0].content)
            assert 'Доступные действия — ["answer","escalate"]' in diag_sys_r1
            assert '{"read":0}' in diag_sys_r1

            # First turn of Run 2 (index 24) has fresh '{"read":20}' and empty history (len==2)!
            run2_start_snap = client.snapshots[24]
            assert len(run2_start_snap.messages) == 2
            assert '{"read":20}' in str(run2_start_snap.messages[0].content)
        finally:
            engine.dispose()


async def test_row12_work_session_15_16_delegates_boundary_zero_16th_ssh(tmp_path: Path) -> None:
    """Row 12b: 15th `delegate` executes, 16th rejected pre-SSH with 0 16th `agent.started`."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row12_delegates.sqlite")
    async with FixtureHost() as host:
        try:
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-d15",
                session_id="sess-add-d15",
                server_id="srv-web-01",
                server_name="web-01",
                ip="192.0.2.10",
                short_desc="Веб-сервер",
                full_desc="Сервер web-01.",
                tags=("host",),
            )

            steps: list[Any] = []
            for i in range(1, 16):  # 15 allowed delegates, each launches a real per-invocation subgraph
                steps.append(
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "web-01", "prompt": f"Проверка #{i}."},
                        call_id=f"del-{i}",
                    )
                )
                steps.append(
                    make_scripted_tool_reply(
                        "answer",
                        {"text": f"Итог проверки #{i} на web-01."},
                        call_id=f"ans-{i}",
                    )
                )
            # 16th delegate -> rejected by quota BEFORE SSH and BEFORE subgraph!
            steps.append(
                make_scripted_tool_reply(
                    "delegate",
                    {"server-name": "web-01", "prompt": "Лишняя проверка #16."},
                    call_id="del-16",
                )
            )
            steps.append(
                make_scripted_tool_reply(
                    "answer-user",
                    {"text": "Собраны результаты 15 проверок web-01; лимит поручений исчерпан."},
                    call_id="user-d15",
                )
            )

            client = make_i06_client(steps, fixture_ref="row12-15-16-delegates")
            clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            # Run end-to-end through real U-P4 LangGraphSessionRunner (default recursion_limit=1000,
            # closing DC-A03-03 for 15 sequential delegates = >32 parent supersteps without explicit override).
            runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
            assert runner.recursion_limit == 1000
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid = await run_work_prompt(mgr, "Выполни серию проверок web-01.")
            client.assert_complete()

            # Exactly 15 real SSH before_delegate handshakes and 15 distinct agent.started runs (0 for 16th!).
            assert len(host.auth_attempts) == 15
            ag_starts = journal.list_events(scope_kind="session", scope_id=sid, kind="agent.started")
            assert len(ag_starts) == 15
            assert len({ev.run_id for ev in ag_starts}) == 15

            # 16th delegate was rejected with quota_exceeded, used=15, limit=15!
            rejected = journal.list_events(scope_kind="session", scope_id=sid, kind="tool.rejected")
            assert len(rejected) == 1
            assert rejected[0].payload["name"] == "delegate"
            assert rejected[0].payload["reason"] == "quota_exceeded"
            assert rejected[0].payload["used"] == 15 and rejected[0].payload["limit"] == 15

            # Diagnostic on final orchestrator turn listed ["answer-user","ask-user","reject"] (no delegate).
            last_sys = str(client.snapshots[-1].messages[0].content)
            assert 'Доступные действия — ["answer-user","ask-user","reject"]' in last_sys

            snap = await mgr.get_snapshot(sid)
            assert snap.closed is None
            assert snap.pending is not None and snap.pending.kind == "prompt"
            assistant_msgs = snapshot_messages(snap, speaker="assistant")
            assert len(assistant_msgs) == 1 and "15 проверок" in assistant_msgs[0]
        finally:
            engine.dispose()


async def test_row13_100th_send_inside_local_agent_handle_not_executed_closes_model_limit(
    tmp_path: Path,
) -> None:
    """Row 13 (handle call on #100): format_valid recorded, 0 handle execution, 0 partial reply, `model_limit`."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row13_handle.sqlite")
    async with FixtureHost() as host:
        try:
            configure_host_now_resources(host)
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-c100",
                session_id="sess-add-c100",
                server_id="srv-web-01",
                server_name="web-01",
                ip="192.0.2.10",
                short_desc="Веб-сервер",
                full_desc="Сервер web-01.",
                tags=("host",),
            )

            # Pre-seed budget at 98 so: #99 = orchestrator delegate, #100 = local_agent host.now_resources!
            budget = SessionCallBudget.for_mode("work", used=98)
            registry = SessionBudgetRegistry()

            client = make_i06_client(
                [
                    # Send #99 (orchestrator)
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "web-01", "prompt": "Проверьте загрузку CPU сейчас."},
                        call_id="del-99",
                    ),
                    # Send #100 (local_agent) -> valid host.now_resources MUST NOT execute!
                    make_scripted_tool_reply(
                        "host.now_resources",
                        {},
                        call_id="read-100-blocked",
                    ),
                ],
                fixture_ref="row13-ceiling-handle",
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                budget_registry=registry,
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )

            from stackhand.app.schemas import CreateSessionRequest, PromptInput

            created = await mgr.create_session(CreateSessionRequest(command_id="cmd-o100", mode="work"))
            sid = created.session_id
            registry.register(sid, budget)
            snap0 = await mgr.get_snapshot(sid)
            assert snap0.pending is not None
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="cmd-p100",
                    input=PromptInput(
                        kind="prompt",
                        wait_id=snap0.pending.id,
                        text="Что грузит web-01?",
                    ),
                ),
            )
            await mgr.wait_for_background_step(sid)
            client.assert_complete()

            # 1. Exact physical POST count == 100 (no 101st send!).
            assert budget.used == 100

            # 2. Only 1 SSH auth (before_delegate); ZERO handle reads executed (0 sftp ops, 0 ps commands!).
            assert len(host.auth_attempts) == 1
            assert host.sftp_ops == []
            assert host.commands == []

            # 3. Local agent's 100th turn recorded format_valid=True, executed=False with reason='model_limit'.
            rejected = journal.list_events(scope_kind="session", scope_id=sid, kind="tool.rejected")
            assert len(rejected) == 1
            assert rejected[0].role == "local"
            assert rejected[0].payload["reason"] == "model_limit"
            assert rejected[0].payload["format_valid"] is True
            assert rejected[0].payload["fmt_json"] is True
            assert rejected[0].payload["fmt_schema"] is True
            assert rejected[0].payload["executed"] is False

            # 4. Both model calls (#99 delegate + #100 blocked read) have complete ModelDispatchValidationRow!
            validations = read_dispatch_validations(engine, sid)
            assert len(validations) == 2
            assert all(v.format_valid == 1 for v in validations)
            executed_flags = [v.executed for v in validations]
            assert all(flag is not None for flag in executed_flags)
            assert sorted(flag for flag in executed_flags if flag is not None) == [0, 1]

            # 5. Entire session closed immediately with `model_limit`, ZERO assistant messages published!
            snap_end = await mgr.get_snapshot(sid)
            assert snap_end.closed is not None and snap_end.closed.reason == "model_limit"
            assert snap_end.pending is None
            assert snapshot_messages(snap_end, speaker="assistant") == []
            assert MODEL_LIMIT_USER_MESSAGE in snapshot_messages(snap_end, speaker="system")
        finally:
            engine.dispose()


async def test_row13_100th_send_inside_local_agent_terminal_answer_not_published_closes_model_limit(
    tmp_path: Path,
) -> None:
    """Row 13 (terminal `answer` on #100): even terminal `answer` is NOT executed/published on send #100."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row13_answer.sqlite")
    async with FixtureHost() as host:
        try:
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-c100a",
                session_id="sess-add-c100a",
                server_id="srv-web-01",
                server_name="web-01",
                ip="192.0.2.10",
                short_desc="Веб-сервер",
                full_desc="Сервер web-01.",
                tags=("host",),
            )

            budget = SessionCallBudget.for_mode("work", used=98)
            registry = SessionBudgetRegistry()
            client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "web-01", "prompt": "Проверь состояние."},
                        call_id="del-99a",
                    ),
                    make_scripted_tool_reply(
                        "answer",
                        {"text": "ЧАСТИЧНЫЙ ОТВЕТ НЕ ДОЛЖЕН ПУБЛИКОВАТЬСЯ"},
                        call_id="ans-100-blocked",
                    ),
                ],
                fixture_ref="row13-ceiling-answer",
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                budget_registry=registry,
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )

            from stackhand.app.schemas import CreateSessionRequest, PromptInput

            created = await mgr.create_session(CreateSessionRequest(command_id="cmd-o100a", mode="work"))
            sid = created.session_id
            registry.register(sid, budget)
            snap0 = await mgr.get_snapshot(sid)
            assert snap0.pending is not None
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="cmd-p100a",
                    input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Проверь web-01"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            client.assert_complete()

            assert budget.used == 100
            snap_end = await mgr.get_snapshot(sid)
            assert snap_end.closed is not None and snap_end.closed.reason == "model_limit"
            assert all(
                "ЧАСТИЧНЫЙ ОТВЕТ" not in str(ev.data)
                for ev in snap_end.events
            )
        finally:
            engine.dispose()


async def test_per_invocation_subgraph_strict_msgpack_and_checkpointer_namespace_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inv 2: Parent + per-invocation `local_agent` subgraph pass `LANGGRAPH_STRICT_MSGPACK=true` with 0 warnings."""
    monkeypatch.setenv("LANGGRAPH_STRICT_MSGPACK", "true")
    engine, repo, journal = make_sqlite_env(tmp_path, "strict_msgpack.sqlite")
    async with FixtureHost() as host:
        try:
            configure_host_now_resources(host)
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-mp",
                session_id="sess-add-mp",
                server_id="srv-web-01",
                server_name="web-01",
                ip="192.0.2.10",
                short_desc="Веб-сервер",
                full_desc="Сервер web-01.",
                tags=("host",),
            )

            client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "web-01", "prompt": "Замер 1."},
                        call_id="del-mp-1",
                    ),
                    make_scripted_tool_reply("host.now_resources", {}, call_id="r-mp-1"),
                    make_scripted_tool_reply("answer", {"text": "Результат 1."}, call_id="a-mp-1"),
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "web-01", "prompt": "Замер 2."},
                        call_id="del-mp-2",
                    ),
                    make_scripted_tool_reply("host.now_resources", {}, call_id="r-mp-2"),
                    make_scripted_tool_reply("answer", {"text": "Результат 2."}, call_id="a-mp-2"),
                    make_scripted_tool_reply(
                        "answer-user",
                        {"text": "Оба замера выполнены."},
                        call_id="u-mp",
                    ),
                ],
                fixture_ref="strict-msgpack",
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))
            cp = InMemorySaver()
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                server_repo=repo,
                journal=journal,
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            app = compile_work_graph(deps, checkpointer=cp)
            sid = "sess-strict-mp"
            journal.open_session(sid, mode="work", ts=clock())

            with warnings.catch_warnings():
                warnings.simplefilter("error", UserWarning)
                await app.ainvoke(
                    {
                        "session_id": sid,
                        "initial_prompt": "Сделай два замера.",
                        "initial_prompt_received_at": "2026-12-07T10:00:00Z",
                    },
                    config={"configurable": {"thread_id": sid}},
                )
            client.assert_complete()

            # Parent checkpointer inherited by BOTH subgraph invocations under distinct checkpoint namespaces!
            namespaces = list(cp.storage[sid].keys())
            sub_namespaces = [ns for ns in namespaces if ns.startswith("execute_delegate:")]
            assert len(sub_namespaces) == 2
            assert sub_namespaces[0] != sub_namespaces[1]
        finally:
            engine.dispose()


async def test_unhandled_handle_exception_propagates_internal_error_without_leak(
    tmp_path: Path,
) -> None:
    """Inv 3: Unexpected Python exception inside handle -> `system.error` + `internal_error`, 0 leak to user."""
    engine, repo, journal = make_sqlite_env(tmp_path, "handle_exc.sqlite")
    async with FixtureHost() as host:
        try:
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-exc",
                session_id="sess-add-exc",
                server_id="srv-web-01",
                server_name="web-01",
                ip="192.0.2.10",
                short_desc="Веб-сервер",
                full_desc="Сервер web-01.",
                tags=("host",),
            )

            async def buggy_handle(
                args: Arguments,
                reader: HostReader,
                ctx: HostRuntimeContext,
                timeout_s: float,
            ) -> Observation:
                _ = (args, reader, ctx, timeout_s)
                raise RuntimeError("INTERNAL_BUG_TRACE_SECRET_XYZ")

            client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "web-01", "prompt": "Проверь CPU."},
                        call_id="del-exc",
                    ),
                    make_scripted_tool_reply("host.now_resources", {}, call_id="read-exc"),
                ],
                fixture_ref="handle-bug",
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                fixture_handle_overrides={"host.now_resources": buggy_handle},
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )

            sid = await run_work_prompt(mgr, "Проверь CPU на web-01")
            client.assert_complete()

            snap = await mgr.get_snapshot(sid)
            assert snap.closed is not None and snap.closed.reason == "internal_error"
            assert INTERNAL_ERROR_USER_MESSAGE in snapshot_messages(snap, speaker="system")
            assert all("INTERNAL_BUG_TRACE_SECRET_XYZ" not in str(ev.data) for ev in snap.events)

            sys_errors = journal.list_events(scope_kind="session", scope_id=sid, kind="system.error")
            assert len(sys_errors) == 1
            assert sys_errors[0].payload["step"] == "execute:host.now_resources"
            assert sys_errors[0].run_id is not None
        finally:
            engine.dispose()


async def test_three_consecutive_invalid_and_ten_quota_refusals_inside_subgraph(
    tmp_path: Path,
) -> None:
    """Inv 3: 3 consecutive invalid turns -> `internal_error`; 10 quota refusals -> `tool_limit` from subgraph."""
    engine, repo, journal = make_sqlite_env(tmp_path, "subgraph_streaks.sqlite")
    async with FixtureHost() as host:
        try:
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-str",
                session_id="sess-add-str",
                server_id="srv-web-01",
                server_name="web-01",
                ip="192.0.2.10",
                short_desc="Веб-сервер",
                full_desc="Сервер web-01.",
                tags=("host",),
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))

            # --- Case A: 3 consecutive invalid turns inside local_agent -> internal_error ---
            client_inv = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "web-01", "prompt": "Проверь CPU."},
                        call_id="del-inv",
                    ),
                    make_scripted_raw_reply(content="Свободный текст 1", tool_calls=[]),
                    make_scripted_raw_reply(content="Свободный текст 2", tool_calls=[]),
                    make_scripted_raw_reply(content="Свободный текст 3", tool_calls=[]),
                ],
                fixture_ref="subgraph-3-invalid",
            )
            deps_inv = WorkGraphDeps(
                turn_runner=TurnRunner(client_inv, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr_inv = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps_inv)),
            )
            sid_inv = await run_work_prompt(mgr_inv, "Проверь CPU", open_cmd="o-inv", prompt_cmd="p-inv")
            client_inv.assert_complete()
            snap_inv = await mgr_inv.get_snapshot(sid_inv)
            assert snap_inv.closed is not None and snap_inv.closed.reason == "internal_error"

            # --- Case B: 20 reads + 10 consecutive quota refusals inside local_agent -> tool_limit ---
            async def fast_now(
                args: Arguments,
                reader: HostReader,
                ctx: HostRuntimeContext,
                timeout_s: float,
            ) -> Observation:
                _ = (args, reader, timeout_s)
                return Observation(data=[{"cpu_pct": 10}], observed_at=ctx.now_iso(), warnings=[], truncated=False)

            steps_tl: list[Any] = [
                make_scripted_tool_reply(
                    "delegate",
                    {"server-name": "web-01", "prompt": "Проверь CPU."},
                    call_id="del-tl",
                )
            ]
            for i in range(1, 31):  # 20 executed + 10 quota refusals -> tool_limit!
                steps_tl.append(make_scripted_tool_reply("host.now_resources", {}, call_id=f"tl-r-{i}"))
            client_tl = make_i06_client(steps_tl, fixture_ref="subgraph-10-quota")
            deps_tl = WorkGraphDeps(
                turn_runner=TurnRunner(client_tl, get_real_qwen38_gate(), utc_now=clock),
                fixture_handle_overrides={"host.now_resources": fast_now},
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr_tl = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps_tl)),
            )
            sid_tl = await run_work_prompt(mgr_tl, "Проверь CPU", open_cmd="o-tl", prompt_cmd="p-tl")
            client_tl.assert_complete()
            snap_tl = await mgr_tl.get_snapshot(sid_tl)
            assert snap_tl.closed is not None and snap_tl.closed.reason == "tool_limit"
        finally:
            engine.dispose()


async def test_stop_cancelled_error_mid_local_agent_turn_closes_stopped(tmp_path: Path) -> None:
    """Inv 3: Stop (`asyncio.CancelledError`) mid-local-agent turn propagates cleanly and closes `stopped`."""
    engine, repo, journal = make_sqlite_env(tmp_path, "stop_mid_local.sqlite")
    async with FixtureHost() as host:
        try:
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-stop",
                session_id="sess-add-stop",
                server_id="srv-web-01",
                server_name="web-01",
                ip="192.0.2.10",
                short_desc="Веб-сервер",
                full_desc="Сервер web-01.",
                tags=("host",),
            )

            entered_local = asyncio.Event()
            release_local = asyncio.Event()

            client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "web-01", "prompt": "Проверь CPU."},
                        call_id="del-stop",
                    ),
                    ScriptedStep(
                        outcome=make_scripted_tool_reply("host.now_resources", {}, call_id="r-stop"),
                        on_started=entered_local,
                        wait_event=release_local,
                    ),
                ],
                fixture_ref="stop-mid-local",
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )

            from stackhand.app.schemas import CreateSessionRequest, PromptInput

            created = await mgr.create_session(CreateSessionRequest(command_id="cmd-o-stop", mode="work"))
            sid = created.session_id
            snap0 = await mgr.get_snapshot(sid)
            assert snap0.pending is not None
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="cmd-p-stop",
                    input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Проверь web-01"),
                ),
            )

            # Wait until local_agent model turn #1 is actually in flight!
            await asyncio.wait_for(entered_local.wait(), timeout=5.0)
            await mgr.submit_input(
                sid,
                SessionInputRequest(command_id="cmd-stop", input=StopInput(kind="stop")),
            )
            await mgr.wait_for_background_step(sid)
            client.assert_complete()

            snap_end = await mgr.get_snapshot(sid)
            assert snap_end.closed is not None and snap_end.closed.reason == "stopped"
            assert host.sftp_ops == [] and host.commands == []
            # No fabricated agent.finished after mid-turn cancellation!
            assert journal.list_events(scope_kind="session", scope_id=sid, kind="agent.finished") == []
        finally:
            engine.dispose()


async def test_standalone_local_agent_subgraph_with_inmemory_sink_and_explicit_fixture_ref(
    tmp_path: Path,
) -> None:
    """Standalone `compile_local_agent_subgraph` works with `InMemoryAgentRunSink` and explicit `FixtureHandleOverride`."""
    engine, _repo, journal = make_sqlite_env(tmp_path, "standalone_sub.sqlite")
    try:
        sid = "sess-standalone-local"
        clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))
        journal.open_session(sid, mode="work", ts=clock())

        async def mock_load_peaks(
            args: Arguments,
            reader: HostReader,
            ctx: HostRuntimeContext,
            timeout_s: float,
        ) -> Observation:
            _ = (args, reader, ctx, timeout_s)
            return Observation(
                data=[{"cpu_pct": 91}],
                observed_at="2026-12-07T10:00:00Z",
                warnings=[],
                truncated=False,
            )

        client = make_i06_client(
            [
                make_scripted_tool_reply("host.now_resources", {}, call_id="st-r1"),
                make_scripted_tool_reply(
                    "answer",
                    {"text": "На web-01 2026-12-07 в 10:00 UTC CPU составил 91 %."},
                    call_id="st-a1",
                ),
            ],
            fixture_ref="standalone-local",
        )
        sink = InMemoryAgentRunSink()
        dispatcher = LocalHandleDispatcher(
            fixture_handle_overrides={
                "host.now_resources": FixtureHandleOverride(
                    handler=mock_load_peaks,
                    fixture_ref="eval-fixture://host.now_resources#case1",
                )
            }
        )
        sub_deps = LocalAgentSubgraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            handle_dispatcher=dispatcher,
            journal=journal,
            agent_run_sink=sink,
            utc_now=clock,
        )
        sub_app = compile_local_agent_subgraph(sub_deps, checkpointer=InMemorySaver())
        raw_out = await sub_app.ainvoke(
            {
                "session_id": sid,
                "run_id": "run-standalone-1",
                "parent_call_id": "del-parent-1",
                "parent_turn_id": "turn-1",
                "server_id": "srv-web-01",
                "server_name": "web-01",
                "delegation_prompt": "Проверь CPU сейчас.",
                "server_projection": {
                    "full-desc": "Сервер web-01.",
                    "tags-full-desc": {"host": "Ubuntu 24.04"},
                },
                "server_tags": ["host"],
                "session_model_calls": 1,
                "consecutive_invalid": 0,
                "consecutive_quota_refusal": 0,
            },
            config={
                "configurable": {
                    "thread_id": sid,
                    LOCAL_AGENT_EXEC_CONFIG_KEY: LocalAgentExecutionContext(),
                }
            },
        )
        client.assert_complete()

        parsed = parse_local_agent_output(raw_out)
        assert parsed.outcome == "answer"
        assert parsed.run_id == "run-standalone-1"
        assert parsed.parent_call_id == "del-parent-1"
        assert parsed.session_model_calls == 3  # 1 initial + 2 local agent turns
        assert parsed.read_remaining == 19

        # Both InMemoryAgentRunSink and JournalStore received agent.started + agent.finished!
        assert len(sink.started) == 1 and len(sink.finished) == 1
        assert sink.started[0].run_id == "run-standalone-1"
        assert sink.finished[0].payload["result"]["action"] == "answer"

        replay = journal.extract_replay_tool_record(
            sid,
            run_id="run-standalone-1",
            call_id="st-r1",
            expected_name="host.now_resources",
            expected_args={},
        )
        assert replay.is_fixture is True
        assert replay.fixture_ref == "eval-fixture://host.now_resources#case1"
    finally:
        engine.dispose()


async def test_network_failure_twice_inside_local_agent_propagates_internal_error(
    tmp_path: Path,
) -> None:
    """Inv 3: Two consecutive network failures inside local_agent close the entire work session `internal_error`."""
    engine, repo, journal = make_sqlite_env(tmp_path, "net_fail_local.sqlite")
    async with FixtureHost() as host:
        try:
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-net",
                session_id="sess-add-net",
                server_id="srv-web-01",
                server_name="web-01",
                ip="192.0.2.10",
                short_desc="Веб-сервер",
                full_desc="Сервер web-01.",
                tags=("host",),
            )
            client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "web-01", "prompt": "Проверь CPU."},
                        call_id="del-net",
                    ),
                    make_scripted_failure("network", "TCP reset #1"),
                    make_scripted_failure("network", "TCP reset #2"),
                ],
                fixture_ref="local-net-fail",
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))
            registry = SessionBudgetRegistry()
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                budget_registry=registry,
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )

            sid = await run_work_prompt(mgr, "Проверь CPU на web-01")
            client.assert_complete()

            budget = registry.get(sid)
            assert budget is not None and budget.used == 3  # 1 orch + 2 network attempts
            snap = await mgr.get_snapshot(sid)
            assert snap.closed is not None and snap.closed.reason == "internal_error"
            assert INTERNAL_ERROR_USER_MESSAGE in snapshot_messages(snap, speaker="system")
        finally:
            engine.dispose()


async def test_local_handle_dispatcher_type_a_handler_precedence_and_validation() -> None:
    """Regression for H-P5: `type_a_handler` intercepts `kind='A'` after `validate_handle_arguments`
    even when `HandleExecutor.is_implemented(...)` is True, falls through to `HandleExecutor` when
    `type_a_handler is None`, and never intercepts `kind='B'`.
    """
    executor_calls: list[str] = []
    hook_calls: list[str] = []
    valid_window = {
        "start": "2026-12-06T00:00:00Z",
        "end": "2026-12-07T00:00:00Z",
    }

    async def real_type_a_impl(
        args: Arguments,
        reader: HostReader,
        ctx: HostRuntimeContext,
        timeout_s: float,
    ) -> HandleResult:
        _ = (args, reader, ctx, timeout_s)
        executor_calls.append("host.load_peaks")
        return Observation(
            data=[{"source": "executor", "cpu_pct": 77}],
            period=Window(**valid_window),
            warnings=[],
            truncated=False,
        )

    async def real_type_b_impl(
        args: Arguments,
        reader: HostReader,
        ctx: HostRuntimeContext,
        timeout_s: float,
    ) -> HandleResult:
        _ = (args, reader, timeout_s)
        executor_calls.append("host.now_resources")
        return Observation(
            data=[{"source": "executor", "cpu_pct": 12}],
            observed_at=ctx.now_iso(),
            warnings=[],
            truncated=False,
        )

    async def type_a_hook(
        name: str,
        args: Arguments,
        reader: HostReader | None,
        ctx: HostRuntimeContext,
        timeout_s: float,
    ) -> HandleResult | None:
        _ = (args, reader, ctx, timeout_s)
        hook_calls.append(name)
        return Observation(
            data=[{"source": "type_a_hook", "cpu_pct": 91}],
            period=Window(**valid_window),
            warnings=[],
            truncated=False,
        )

    executor = HandleExecutor()
    executor.register("host.load_peaks", real_type_a_impl)
    executor.register("host.now_resources", real_type_b_impl)

    assert get_handle("host.load_peaks").kind == "A"
    assert executor.is_implemented("host.load_peaks") is True
    assert get_handle("host.now_resources").kind == "B"
    assert executor.is_implemented("host.now_resources") is True

    ctx = HostRuntimeContext(
        clock=lambda: datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC),
        cpu_sample_interval_s=0.0,
    )
    dummy_reader = cast(HostReader, object())

    valid_type_a_req = ActionExecutionRequest(
        role="local_agent",
        name="host.load_peaks",
        call_id="c-a-valid",
        arguments={"resource": "cpu", "threshold_pct": 80, "window": valid_window},
        is_handle=True,
    )
    invalid_type_a_req = ActionExecutionRequest(
        role="local_agent",
        name="host.load_peaks",
        call_id="c-a-invalid",
        arguments={
            "resource": "cpu",
            "threshold_pct": 80,
            "window": {
                "start": "2026-12-07T10:00:00Z",
                "end": "2026-12-07T09:00:00Z",
            },
        },
        is_handle=True,
    )
    type_b_req = ActionExecutionRequest(
        role="local_agent",
        name="host.now_resources",
        call_id="c-b-valid",
        arguments={},
        is_handle=True,
    )

    dispatcher_with_hook = LocalHandleDispatcher(
        handle_executor=executor,
        type_a_handler=type_a_hook,
    )

    # (a1) With type_a_handler != None and kind == "A": hook wins over implemented HandleExecutor!
    out_hook = await dispatcher_with_hook.execute(
        valid_type_a_req,
        reader=dummy_reader,
        context=ctx,
        server_tags=("host",),
    )
    assert out_hook.is_fixture is True
    assert out_hook.fixture_ref == "fixture://handle/host.load_peaks"
    assert isinstance(out_hook.result, Observation)
    assert out_hook.result.data == [{"source": "type_a_hook", "cpu_pct": 91}]
    assert hook_calls == ["host.load_peaks"]
    assert executor_calls == []

    # (a2) Real validate_handle_arguments still runs strictly BEFORE type_a_handler!
    out_bad = await dispatcher_with_hook.execute(
        invalid_type_a_req,
        reader=dummy_reader,
        context=ctx,
        server_tags=("host",),
    )
    assert out_bad.is_fixture is False
    assert out_bad.fixture_ref is None
    assert isinstance(out_bad.result, HandleError)
    assert out_bad.result.code == "invalid-param"
    assert hook_calls == ["host.load_peaks"]
    assert executor_calls == []

    # (c) For kind == "B", type_a_handler NEVER intercepts HandleExecutor!
    out_b = await dispatcher_with_hook.execute(
        type_b_req,
        reader=dummy_reader,
        context=ctx,
        server_tags=("host",),
    )
    assert out_b.is_fixture is False
    assert out_b.fixture_ref is None
    assert isinstance(out_b.result, Observation)
    assert out_b.result.data == [{"source": "executor", "cpu_pct": 12}]
    assert hook_calls == ["host.load_peaks"]
    assert executor_calls == ["host.now_resources"]

    # (b) With type_a_handler is None, kind == "A" executes via real HandleExecutor.execute(...)!
    dispatcher_no_hook = LocalHandleDispatcher(
        handle_executor=executor,
        type_a_handler=None,
    )
    out_real_a = await dispatcher_no_hook.execute(
        valid_type_a_req,
        reader=dummy_reader,
        context=ctx,
        server_tags=("host",),
    )
    assert out_real_a.is_fixture is False
    assert out_real_a.fixture_ref is None
    assert isinstance(out_real_a.result, Observation)
    assert out_real_a.result.data == [{"source": "executor", "cpu_pct": 77}]
    assert hook_calls == ["host.load_peaks"]
    assert executor_calls == ["host.now_resources", "host.load_peaks"]
